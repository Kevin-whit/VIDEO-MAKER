"""Interactive Browser Controller for Capture Studio.

Drives a local Chromium (Google Chrome / Microsoft Edge) instance via Chrome
DevTools Protocol (CDP) — with optional Playwright auto-detection — providing:
  - Target URL launcher (headed for live users, optional headless for E2E tests)
  - Lightweight injected CSS/JS hover-highlight overlay with element label tooltips
  - Instant step screenshot capture (F8 shortcut, click-to-capture, or UI button)
    producing spotless `raw.png` + Pillow-annotated `annotated.png`
  - Synchronized video recording (Record / Pause / Resume / Stop) + Mark Step
    timestamps + automatic FFmpeg encoding and per-step clip trimming.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import imageio_ffmpeg
from PIL import Image

from capture_studio import annotator, session_manager


def find_local_chromium() -> str | None:
    """Locate an installed Google Chrome or Microsoft Edge binary on Windows/POSIX."""
    candidates = [
        os.environ.get("CAPTURE_STUDIO_BROWSER", ""),
        os.environ.get("CHROME_PATH", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome") or "",
        shutil.which("google-chrome") or "",
        shutil.which("msedge") or "",
        shutil.which("chromium") or "",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


class _ThreadedCDPClient:
    """Minimal, thread-safe RFC 6455 WebSocket client for Chrome DevTools Protocol."""

    def __init__(
        self,
        ws_url: str,
        timeout: float = 20.0,
        on_disconnect: Callable[[], None] | None = None,
    ) -> None:
        parsed = urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")

        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))

        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP WebSocket handshake closed unexpectedly.")
            buf.extend(chunk)
        header_end = buf.index(b"\r\n\r\n") + 4
        header = bytes(buf[:header_end]).decode("latin1")
        if "101" not in header.splitlines()[0]:
            raise RuntimeError(f"CDP handshake rejected: {header.splitlines()[0]}")

        expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if expected not in header:
            raise RuntimeError("Invalid WebSocket Sec-WebSocket-Accept from Chrome.")

        self._buf = bytearray(buf[header_end:])
        self.sock.settimeout(None)

        self._send_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._msg_id = 0
        self._pending: dict[int, tuple[threading.Event, list[dict[str, Any]]]] = {}
        self._event_handlers: dict[str, list[Callable[[dict[str, Any]], None]]] = {}
        self._closed = False
        self._intentional_close = False
        self._on_disconnect = on_disconnect

        self._reader = threading.Thread(target=self._reader_loop, daemon=True)
        self._reader.start()

    def on(self, event_name: str, callback: Callable[[dict[str, Any]], None]) -> None:
        self._event_handlers.setdefault(event_name, []).append(callback)

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("CDP WebSocket stream closed.")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, payload: bytes, opcode: int = 0x1) -> None:
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self._send_lock:
            if self._closed:
                return
            self.sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> dict[str, Any]:
        chunks: list[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else None
            data = self._recv_exact(length)
            if mask is not None:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))

            if opcode == 0x9:  # Ping -> Pong
                self._send_frame(data, opcode=0xA)
                continue
            if opcode == 0x8:  # Close
                raise RuntimeError("CDP WebSocket closed by browser.")
            if opcode in (0x0, 0x1, 0x2):
                chunks.append(data)
                if fin:
                    return json.loads(b"".join(chunks).decode("utf-8"))

    def _reader_loop(self) -> None:
        try:
            while not self._closed:
                msg = self._recv_message()
                if "id" in msg:
                    mid = msg["id"]
                    with self._pending_lock:
                        slot = self._pending.get(mid)
                    if slot is not None:
                        ev, holder = slot
                        holder.append(msg)
                        ev.set()
                elif "method" in msg:
                    method = msg["method"]
                    params = msg.get("params") or {}
                    handlers = list(self._event_handlers.get(method, []))
                    for h in handlers:
                        try:
                            h(params)
                        except Exception:
                            pass
        except Exception:
            was_intentional = self._intentional_close
            self._closed = True
            with self._pending_lock:
                for ev, holder in self._pending.values():
                    holder.append({"error": {"message": "Browser connection closed."}})
                    ev.set()
            if not was_intentional and self._on_disconnect is not None:
                cb = self._on_disconnect
                threading.Thread(target=cb, daemon=True).start()

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
        if self._closed:
            raise RuntimeError("Browser CDP connection is closed.")
        ev = threading.Event()
        holder: list[dict[str, Any]] = []
        with self._pending_lock:
            self._msg_id += 1
            mid = self._msg_id
            self._pending[mid] = (ev, holder)
        try:
            payload = json.dumps({"id": mid, "method": method, "params": params or {}}).encode("utf-8")
            self._send_frame(payload)
            if not ev.wait(timeout=timeout):
                raise TimeoutError(f"CDP call '{method}' timed out after {timeout}s.")
            resp = holder[0] if holder else {}
            if "error" in resp:
                raise RuntimeError(f"CDP {method} failed: {resp['error']}")
            return resp.get("result") or {}
        finally:
            with self._pending_lock:
                self._pending.pop(mid, None)

    def send_async(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Fire-and-forget CDP command (ideal for Page.screencastFrameAck)."""
        if self._closed:
            return
        with self._pending_lock:
            self._msg_id += 1
            mid = self._msg_id
        payload = json.dumps({"id": mid, "method": method, "params": params or {}}).encode("utf-8")
        try:
            self._send_frame(payload)
        except Exception:
            pass

    @property
    def is_alive(self) -> bool:
        return not self._closed

    def close(self) -> None:
        self._intentional_close = True
        self._closed = True
        try:
            self.sock.close()
        except Exception:
            pass


OVERLAY_JS_PATH = Path(__file__).resolve().parent / "overlay.js"


def _build_overlay_js(
    hover_enabled: bool,
    click_to_capture: bool,
    recording_state: str = "idle",
    blur_mode: bool = False,
) -> str:
    template = OVERLAY_JS_PATH.read_text(encoding="utf-8")
    init_json = json.dumps(
        {
            "hoverEnabled": bool(hover_enabled),
            "clickToCapture": bool(click_to_capture),
            "blurMode": bool(blur_mode),
            "recordingState": recording_state,
        }
    )
    return template.replace("__CS_INIT_JSON__", init_json)


class CaptureBrowserController:
    """Manages an active Chromium session for hover-screenshot capture & video recording."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[Any] | None = None
        self._cdp: _ThreadedCDPClient | None = None
        self._profile_dir: Path | None = None

        self.session_name: str = ""
        self.target_url: str = ""
        self.hover_enabled: bool = True
        self.click_to_capture: bool = False
        self.blur_mode: bool = False
        self.full_page: bool = True
        self.headless: bool = False
        self._overlay_script_id: str | None = None

        # Recording state
        self._recording: bool = False
        self._paused: bool = False
        self._rec_started_at: float = 0.0
        self._pause_started_at: float = 0.0
        self._paused_total_sec: float = 0.0
        self._frames: list[tuple[float, bytes]] = []
        self._markers: list[dict[str, Any]] = []
        self._frames_lock = threading.Lock()
        self._heartbeat_stop = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._last_auto_finalize: dict[str, Any] | None = None

    @property
    def is_open(self) -> bool:
        return (
            self._proc is not None
            and self._proc.poll() is None
            and self._cdp is not None
            and self._cdp.is_alive
        )

    def get_recording_elapsed(self) -> float:
        if not self._recording:
            return 0.0
        now = self._pause_started_at if self._paused else time.monotonic()
        return max(0.0, now - self._rec_started_at - self._paused_total_sec)

    def status(self) -> dict[str, Any]:
        with self._lock:
            step_count = 0
            if self.session_name:
                try:
                    m = session_manager.load_manifest(self.session_name)
                    step_count = len(m.get("steps") or [])
                except Exception:
                    step_count = 0
            return {
                "browser_open": self.is_open,
                "session_name": self.session_name,
                "target_url": self.target_url,
                "hover_enabled": self.hover_enabled,
                "click_to_capture": self.click_to_capture,
                "blur_mode": self.blur_mode,
                "full_page": self.full_page,
                "recording": self._recording,
                "paused": self._paused,
                "elapsed_sec": round(self.get_recording_elapsed(), 2),
                "markers": list(self._markers),
                "step_count": step_count,
                "browser_binary": find_local_chromium() or "",
                "last_auto_finalize": self._last_auto_finalize,
            }

    def _eval_js(self, expression: str, return_by_value: bool = True) -> Any:
        if not self._cdp:
            return None
        res = self._cdp.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": return_by_value,
                "awaitPromise": False,
            },
        )
        return (res.get("result") or {}).get("value")

    def open_url(
        self,
        session_name: str,
        target_url: str,
        *,
        hover_enabled: bool = True,
        click_to_capture: bool = False,
        full_page: bool = True,
        headless: bool = False,
        viewport: tuple[int, int] = (1440, 900),
    ) -> dict[str, Any]:
        url = (target_url or "").strip()
        if not url:
            raise ValueError("Target URL is required.")
        if not url.startswith(("http://", "https://", "file://")):
            url = "http://" + url

        browser_exe = find_local_chromium()
        if not browser_exe:
            raise RuntimeError(
                "No local Chrome or Microsoft Edge browser found. "
                "Install Google Chrome/Edge or set CAPTURE_STUDIO_BROWSER."
            )

        with self._lock:
            self.close()
            manifest = session_manager.create_or_load_session(session_name, url)
            self.session_name = manifest["session_name"]
            self.target_url = url
            self.hover_enabled = bool(hover_enabled)
            self.click_to_capture = bool(click_to_capture)
            self.full_page = bool(full_page)
            self.headless = bool(headless)

            # Pick free ephemeral localhost debug port
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                debug_port = s.getsockname()[1]

            self._profile_dir = Path(tempfile.mkdtemp(prefix="capture_studio_profile_"))

            args = [
                browser_exe,
                f"--remote-debugging-port={debug_port}",
                f"--user-data-dir={self._profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-infobars",
            ]
            if headless:
                args.extend([f"--window-size={viewport[0]},{viewport[1]}", "--headless=new", "--disable-gpu"])
            else:
                # Let the web app naturally fill the full maximized browser viewport (no artificial 1366px cropping)
                args.append("--start-maximized")
            args.append("about:blank")

            self._proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            # Wait for DevTools page WebSocket URL
            ws_url = None
            deadline = time.time() + 20.0
            while time.time() < deadline:
                if self._proc.poll() is not None:
                    raise RuntimeError("Chromium exited immediately on launch.")
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=2) as r:
                        targets = json.loads(r.read().decode("utf-8"))
                    for t in targets:
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                            ws_url = t["webSocketDebuggerUrl"]
                            break
                    if ws_url:
                        break
                except Exception:
                    time.sleep(0.15)
            if not ws_url:
                self.close()
                raise RuntimeError("Chromium DevTools endpoint did not become ready in time.")

            self._cdp = _ThreadedCDPClient(ws_url, on_disconnect=self._handle_unexpected_disconnect)
            self._cdp.call("Page.enable")
            self._cdp.call("Runtime.enable")
            if headless:
                self._cdp.call(
                    "Emulation.setDeviceMetricsOverride",
                    {
                        "width": viewport[0],
                        "height": viewport[1],
                        "deviceScaleFactor": 1,
                        "mobile": False,
                    },
                )
            self._cdp.call("Runtime.addBinding", {"name": "__csCaptureTrigger"})
            self._register_persistent_overlay()

            self._cdp.on("Runtime.bindingCalled", self._on_binding_called)
            self._cdp.on("Page.screencastFrame", self._on_screencast_frame)

            load_event = threading.Event()

            def _on_page_loaded(_params: dict[str, Any]) -> None:
                load_event.set()
                threading.Thread(target=self._sync_overlay_settings, daemon=True).start()

            self._cdp.on("Page.loadEventFired", _on_page_loaded)
            self._cdp.on(
                "Page.navigatedWithinDocument",
                lambda _p: threading.Thread(target=self._sync_overlay_settings, daemon=True).start(),
            )

            self._cdp.call("Page.navigate", {"url": url})
            load_event.wait(timeout=15.0)
            time.sleep(0.25)

            self._sync_overlay_settings()
            return self.status()

    def _current_rec_state(self) -> str:
        return "paused" if self._paused else ("recording" if self._recording else "idle")

    def _register_persistent_overlay(self) -> None:
        """Keep `Page.addScriptToEvaluateOnNewDocument` updated with the live hover/click settings
        so Click-to-Capture NEVER resets after form submissions or page navigations."""
        if not self._cdp or not self._cdp.is_alive:
            return
        if self._overlay_script_id:
            try:
                self._cdp.call(
                    "Page.removeScriptToEvaluateOnNewDocument",
                    {"identifier": self._overlay_script_id},
                )
            except Exception:
                pass
            self._overlay_script_id = None
        script = _build_overlay_js(
            self.hover_enabled,
            self.click_to_capture,
            self._current_rec_state(),
            blur_mode=self.blur_mode,
        )
        res = self._cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": script})
        self._overlay_script_id = res.get("identifier")

    def _sync_overlay_settings(self) -> None:
        with self._lock:
            if not self.is_open:
                return
            try:
                self._register_persistent_overlay()
                script = _build_overlay_js(
                    self.hover_enabled,
                    self.click_to_capture,
                    self._current_rec_state(),
                    blur_mode=self.blur_mode,
                )
                self._eval_js(script)
            except Exception:
                pass

    def set_hover_mode(
        self,
        *,
        enabled: bool | None = None,
        click_to_capture: bool | None = None,
        full_page: bool | None = None,
        blur_mode: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if enabled is not None:
                self.hover_enabled = bool(enabled)
            if click_to_capture is not None:
                self.click_to_capture = bool(click_to_capture)
            if full_page is not None:
                self.full_page = bool(full_page)
            if blur_mode is not None:
                self.blur_mode = bool(blur_mode)
            self._sync_overlay_settings()
            return self.status()

    def blur_selector(self, selector: str) -> dict[str, Any] | None:
        """Programmatically toggle privacy blur on an element by CSS selector (used by UI / tests)."""
        with self._lock:
            if not self.is_open:
                raise RuntimeError("Capture browser is not open.")
            self._eval_js(
                _build_overlay_js(
                    self.hover_enabled,
                    self.click_to_capture,
                    self._current_rec_state(),
                    blur_mode=self.blur_mode,
                )
            )
            res = self._eval_js(f"window.__CS_API__ && window.__CS_API__.blurSelector({json.dumps(selector)})")
            return res if isinstance(res, dict) else None

    def clear_blurs(self) -> dict[str, Any]:
        """Remove all active privacy blurs in the open page."""
        with self._lock:
            if self.is_open:
                try:
                    self._eval_js("window.__CS_API__ && window.__CS_API__.clearBlurs()")
                except Exception:
                    pass
            return self.status()

    def hover_selector(self, selector: str) -> dict[str, Any] | None:
        """Programmatically highlight an element by CSS selector (used by UI / automated tests)."""
        with self._lock:
            if not self.is_open:
                raise RuntimeError("Capture browser is not open.")
            self._eval_js(
                _build_overlay_js(
                    self.hover_enabled,
                    self.click_to_capture,
                    self._current_rec_state(),
                    blur_mode=self.blur_mode,
                )
            )
            info = self._eval_js(f"window.__CS_API__ && window.__CS_API__.hoverSelector({json.dumps(selector)})")
            return info if isinstance(info, dict) else None

    def _on_binding_called(self, params: dict[str, Any]) -> None:
        if params.get("name") != "__csCaptureTrigger":
            return
        raw_payload = params.get("payload") or "{}"

        def _worker() -> None:
            try:
                data = json.loads(raw_payload)
                hover = data.get("hover") if isinstance(data, dict) else None
                self.capture_step(hover_override=hover)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def capture_step(
        self,
        *,
        title: str = "",
        description: str = "",
        hover_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Capture current viewport as raw PNG + numbered annotated PNG and log to session_manifest.json."""
        with self._lock:
            if not self.is_open or not self._cdp:
                raise RuntimeError("Capture browser is not open. Launch a target URL first.")

            hover = hover_override
            if hover is None:
                hover = self._eval_js("window.__CS_API__ ? window.__CS_API__.getLastHover() : null")
            raw_blurs = self._eval_js("window.__CS_API__ ? window.__CS_API__.getBlurredRegions() : []")
            if not isinstance(raw_blurs, list):
                raw_blurs = []

            # Hide overlay briefly so raw.png is completely spotless (web page content only, zero Chrome UI)
            self._eval_js("window.__CS_API__ && window.__CS_API__.setOverlayVisible(false)")
            time.sleep(0.05)
            captured_full_page = False
            capture_css_w = 0.0
            capture_css_h = 0.0
            try:
                shot_params: dict[str, Any] = {"format": "png", "fromSurface": True}
                if self.full_page:
                    try:
                        metrics = self._cdp.call("Page.getLayoutMetrics")
                        content = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
                        vis_vp = metrics.get("cssVisualViewport") or metrics.get("visualViewport") or {}
                        full_w = max(float(content.get("width") or 0), float(vis_vp.get("clientWidth") or 0))
                        full_h = max(float(content.get("height") or 0), float(vis_vp.get("clientHeight") or 0))
                        # Clamp safely to prevent OOM on infinite-scroll pages
                        full_w = min(max(full_w, 320.0), 4096.0)
                        full_h = min(max(full_h, 240.0), 8000.0)
                        shot_params["captureBeyondViewport"] = True
                        shot_params["clip"] = {
                            "x": 0,
                            "y": 0,
                            "width": full_w,
                            "height": full_h,
                            "scale": 1,
                        }
                        captured_full_page = True
                        capture_css_w = full_w
                        capture_css_h = full_h
                    except Exception:
                        captured_full_page = False

                shot = self._cdp.call("Page.captureScreenshot", shot_params)
            finally:
                self._eval_js("window.__CS_API__ && window.__CS_API__.setOverlayVisible(true)")

            png_bytes = base64.b64decode(shot["data"])

            manifest = session_manager.load_manifest(self.session_name)
            step_num = len(manifest.get("steps") or []) + 1
            sdir = session_manager.session_dir(self.session_name)
            raw_rel = f"screenshots/step_{step_num:02d}_raw.png"
            ann_rel = f"screenshots/step_{step_num:02d}_annotated.png"
            raw_path = sdir / raw_rel
            ann_path = sdir / ann_rel
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            raw_path.write_bytes(png_bytes)

            with Image.open(raw_path) as im:
                img_w, img_h = im.size

            element_label = ""
            selector = ""
            bbox: list[float] | None = None
            callout: dict[str, Any] | None = None

            if isinstance(hover, dict) and isinstance(hover.get("rect"), dict):
                r = hover["pageRect"] if (captured_full_page and isinstance(hover.get("pageRect"), dict)) else hover["rect"]
                dpr = float(hover.get("dpr") or 1.0)
                if captured_full_page and capture_css_w > 0 and capture_css_h > 0:
                    sx = img_w / capture_css_w
                    sy = img_h / capture_css_h
                else:
                    vp = hover.get("viewport") or {}
                    sx = (img_w / float(vp["width"])) if vp.get("width") else dpr
                    sy = (img_h / float(vp["height"])) if vp.get("height") else dpr

                x1 = max(0.0, float(r.get("x", 0.0)) * sx)
                y1 = max(0.0, float(r.get("y", 0.0)) * sy)
                x2 = min(float(img_w), (float(r.get("x", 0.0)) + float(r.get("width", 0.0))) * sx)
                y2 = min(float(img_h), (float(r.get("y", 0.0)) + float(r.get("height", 0.0))) * sy)

                element_label = str(hover.get("label") or "").strip()
                selector = str(hover.get("selector") or "").strip()
                if x2 > x1 and y2 > y1:
                    bbox = [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)]
                    # Place callout badge cleanly at top-right corner of hovered control
                    cx = min(img_w - 24.0, max(24.0, x2 - 4.0))
                    cy = max(24.0, y1 - 4.0)
                    callout = {
                        "num": step_num,
                        "x": round(cx, 1),
                        "y": round(cy, 1),
                        "box": bbox,
                    }

            if callout is None:
                # Fallback badge near center-top if nothing was hovered
                callout = {"num": step_num, "x": round(img_w * 0.5, 1), "y": round(img_h * 0.2, 1)}

            # Compute & reinforce privacy-blurred bounding boxes on raw.png
            blurred_regions: list[dict[str, Any]] = []
            for rb in raw_blurs:
                if not isinstance(rb, dict) or not isinstance(rb.get("rect"), dict):
                    continue
                br = rb["pageRect"] if (captured_full_page and isinstance(rb.get("pageRect"), dict)) else rb["rect"]
                bdpr = float(rb.get("dpr") or 1.0)
                if captured_full_page and capture_css_w > 0 and capture_css_h > 0:
                    bsx = img_w / capture_css_w
                    bsy = img_h / capture_css_h
                else:
                    bvp = rb.get("viewport") or {}
                    bsx = (img_w / float(bvp["width"])) if bvp.get("width") else bdpr
                    bsy = (img_h / float(bvp["height"])) if bvp.get("height") else bdpr
                bx1 = max(0.0, float(br.get("x", 0.0)) * bsx)
                by1 = max(0.0, float(br.get("y", 0.0)) * bsy)
                bx2 = min(float(img_w), (float(br.get("x", 0.0)) + float(br.get("width", 0.0))) * bsx)
                by2 = min(float(img_h), (float(br.get("y", 0.0)) + float(br.get("height", 0.0))) * bsy)
                if bx2 > bx1 and by2 > by1:
                    blurred_regions.append(
                        {
                            "selector": str(rb.get("selector") or ""),
                            "label": str(rb.get("label") or ""),
                            "box": [round(bx1, 1), round(by1, 1), round(bx2, 1), round(by2, 1)],
                        }
                    )

            if blurred_regions:
                annotator.apply_privacy_blur(raw_path, blurred_regions, radius=10.0)

            annotator.annotate_capture(raw_path, ann_path, [callout])

            # Show non-intrusive on-page confirmation badge after capture completes
            try:
                self._eval_js(
                    f"window.__CS_API__ && window.__CS_API__.showCaptureToast({json.dumps(f'✓ Step {step_num} captured')})"
                )
            except Exception:
                pass

            step_title = (title or "").strip() or (
                f"Cliquer sur « {element_label} »" if element_label else f"Capture étape {step_num}"
            )
            step_desc = (description or "").strip() or (
                f"Sélectionner l'élément « {element_label} » sur l'interface."
                if element_label
                else f"Écran capturé à l'étape {step_num}."
            )

            elapsed = round(self.get_recording_elapsed(), 2) if self._recording else None
            entry = session_manager.add_screenshot_step(
                self.session_name,
                title=step_title,
                description=step_desc,
                element_label=element_label,
                selector=selector,
                bbox=bbox,
                callout=callout,
                raw_rel=raw_rel,
                annotated_rel=ann_rel,
                start_sec=elapsed,
                end_sec=elapsed,
                blurred_regions=blurred_regions,
            )
            return entry

    # ------------------------------------------------------------------
    # Synchronized Video Recording (Record / Pause / Resume / Mark / Stop)
    # ------------------------------------------------------------------

    def _on_screencast_frame(self, params: dict[str, Any]) -> None:
        sid = params.get("sessionId")
        if self._cdp and sid is not None:
            self._cdp.send_async("Page.screencastFrameAck", {"sessionId": sid})
        if not self._recording or self._paused:
            return
        data_b64 = params.get("data")
        if not data_b64:
            return
        try:
            jpg = base64.b64decode(data_b64)
            ts = self.get_recording_elapsed()
            with self._frames_lock:
                self._frames.append((ts, jpg))
        except Exception:
            pass

    def _recording_heartbeat(self) -> None:
        """Ensure continuous frames even when the target web page has no animations."""
        while not self._heartbeat_stop.is_set():
            if self._recording and not self._paused and self.is_open:
                with self._frames_lock:
                    has_frames = bool(self._frames)
                    last_bytes = self._frames[-1][1] if has_frames else None
                if last_bytes is not None:
                    with self._frames_lock:
                        self._frames.append((self.get_recording_elapsed(), last_bytes))
                else:
                    try:
                        if self._cdp:
                            shot = self._cdp.call(
                                "Page.captureScreenshot",
                                {"format": "jpeg", "quality": 80, "fromSurface": True},
                                timeout=5.0,
                            )
                            jpg = base64.b64decode(shot["data"])
                            with self._frames_lock:
                                self._frames.append((self.get_recording_elapsed(), jpg))
                    except Exception:
                        pass
            self._heartbeat_stop.wait(0.20)

    def start_recording(self) -> dict[str, Any]:
        with self._lock:
            if not self.is_open or not self._cdp:
                raise RuntimeError("Open a target web URL before starting video recording.")
            if self._recording:
                return self.status()

            with self._frames_lock:
                self._frames = []
            self._markers = []
            self._recording = True
            self._paused = False
            self._paused_total_sec = 0.0
            self._rec_started_at = time.monotonic()

            self._sync_overlay_settings()

            # Grab immediate first frame so t=0 is never empty
            try:
                shot = self._cdp.call(
                    "Page.captureScreenshot",
                    {"format": "jpeg", "quality": 82, "fromSurface": True},
                    timeout=5.0,
                )
                with self._frames_lock:
                    self._frames.append((0.0, base64.b64decode(shot["data"])))
            except Exception:
                pass

            self._cdp.call(
                "Page.startScreencast",
                {
                    "format": "jpeg",
                    "quality": 82,
                    "maxWidth": 1280,
                    "maxHeight": 720,
                    "everyNthFrame": 1,
                },
            )

            self._heartbeat_stop.clear()
            self._heartbeat_thread = threading.Thread(target=self._recording_heartbeat, daemon=True)
            self._heartbeat_thread.start()
            return self.status()

    def pause_recording(self) -> dict[str, Any]:
        with self._lock:
            if not self._recording or self._paused:
                return self.status()
            self._paused = True
            self._pause_started_at = time.monotonic()
            self._sync_overlay_settings()
            return self.status()

    def resume_recording(self) -> dict[str, Any]:
        with self._lock:
            if not self._recording or not self._paused:
                return self.status()
            self._paused_total_sec += max(0.0, time.monotonic() - self._pause_started_at)
            self._paused = False
            self._sync_overlay_settings()
            return self.status()

    def mark_step(self, title: str = "", description: str = "") -> dict[str, Any]:
        with self._lock:
            if not self._recording:
                raise RuntimeError("Start video recording before marking a step.")
            elapsed = round(self.get_recording_elapsed(), 3)
            if self._markers and self._markers[-1]["end_sec"] is None:
                self._markers[-1]["end_sec"] = elapsed

            num = len(self._markers) + 1
            marker = {
                "step_number": num,
                "title": (title or "").strip() or f"Séquence {num}",
                "description": (description or "").strip() or f"Étape vidéo {num} (à {elapsed:.1f}s).",
                "start_sec": elapsed,
                "end_sec": None,
                "clip_path": "",
            }
            self._markers.append(marker)
            return marker

    def _finalize_frames_to_disk(
        self,
        frames: list[tuple[float, bytes]],
        duration_sec: float,
        markers: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Encode buffered screencast frames into `clips/recording.mp4`, trim any marked
        step clips, and persist results to `session_manifest.json`."""
        sdir = session_manager.session_dir(self.session_name)
        clips_dir = sdir / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        full_clip = clips_dir / "recording.mp4"

        fps = 15
        self._encode_frames_to_mp4(frames, duration_sec, fps, full_clip)

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        for idx, m in enumerate(markers, start=1):
            start = max(0.0, float(m.get("start_sec") or 0.0))
            end = float(m.get("end_sec") if m.get("end_sec") is not None else duration_sec)
            if end <= start + 0.15:
                end = min(duration_sec, start + 0.5)
            clip_dur = max(0.25, end - start)
            m["start_sec"] = round(start, 3)
            m["end_sec"] = round(min(duration_sec, start + clip_dur), 3)

            step_clip_rel = f"clips/step_{idx:02d}.mp4"
            step_clip_abs = sdir / step_clip_rel
            cmd = [
                ffmpeg_exe,
                "-y",
                "-ss",
                f"{start:.3f}",
                "-i",
                str(full_clip),
                "-t",
                f"{clip_dur:.3f}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "veryfast",
                "-crf",
                "22",
                "-movflags",
                "+faststart",
                str(step_clip_abs),
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            m["clip_path"] = step_clip_rel

        manifest = session_manager.set_recording_result(
            self.session_name,
            full_clip_rel="clips/recording.mp4",
            duration_sec=duration_sec,
            fps=fps,
            markers=markers,
        )
        return manifest["recording"]

    def _handle_unexpected_disconnect(self) -> None:
        """Auto-finalize an active video recording if Chrome closes unexpectedly.

        Runs in a background daemon thread spawned from `_ThreadedCDPClient._reader_loop`
        so it never deadlocks and gracefully handles `< 2` frames without raising.
        """
        try:
            with self._lock:
                if not self._recording:
                    return
                if self._paused:
                    self._paused_total_sec += max(0.0, time.monotonic() - self._pause_started_at)
                    self._paused = False
                duration_sec = max(self.get_recording_elapsed(), 0.5)
                self._recording = False
                self._heartbeat_stop.set()
                hb = self._heartbeat_thread

                with self._frames_lock:
                    frames = list(self._frames)
                    self._frames = []

                markers = [dict(m) for m in self._markers]
                if markers and markers[-1]["end_sec"] is None:
                    markers[-1]["end_sec"] = round(duration_sec, 3)
                self._markers = []
                session_name = self.session_name

            # Join heartbeat outside self._lock to guarantee zero deadlock
            if hb and hb.is_alive():
                hb.join(timeout=2.0)

            if not session_name or len(frames) < 2:
                self._last_auto_finalize = {
                    "status": "skipped_insufficient_frames",
                    "frames_captured": len(frames),
                    "session_name": session_name,
                }
                return

            rec = self._finalize_frames_to_disk(frames, duration_sec, markers)
            self._last_auto_finalize = {
                "status": "saved",
                "frames_captured": len(frames),
                "session_name": session_name,
                "full_clip": rec.get("full_clip", "clips/recording.mp4"),
                "duration_sec": rec.get("duration_sec", round(duration_sec, 3)),
            }
        except Exception as exc:
            self._last_auto_finalize = {
                "status": "error",
                "error": str(exc),
            }

    def stop_recording(self) -> dict[str, Any]:
        with self._lock:
            if not self._recording:
                raise RuntimeError("No active video recording to stop.")

            if self._paused:
                self._paused_total_sec += max(0.0, time.monotonic() - self._pause_started_at)
                self._paused = False

            duration_sec = max(self.get_recording_elapsed(), 0.5)
            self._recording = False
            self._heartbeat_stop.set()
            if self._heartbeat_thread and self._heartbeat_thread.is_alive():
                self._heartbeat_thread.join(timeout=2.0)

            if self._cdp and self._cdp.is_alive:
                try:
                    self._cdp.call("Page.stopScreencast")
                except Exception:
                    pass
                self._sync_overlay_settings()

            with self._frames_lock:
                frames = list(self._frames)
                self._frames = []

            if not frames:
                raise RuntimeError("No video frames were captured during recording.")

            # Close any open marker at final duration
            markers = [dict(m) for m in self._markers]
            if markers and markers[-1]["end_sec"] is None:
                markers[-1]["end_sec"] = round(duration_sec, 3)

            result = self._finalize_frames_to_disk(frames, duration_sec, markers)
            self._markers = []
            return result

    def _encode_frames_to_mp4(
        self,
        frames: list[tuple[float, bytes]],
        duration_sec: float,
        fps: int,
        output_mp4: Path,
    ) -> None:
        frames.sort(key=lambda pair: pair[0])
        total_frames = max(fps, int(round(duration_sec * fps)))
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

        with tempfile.TemporaryDirectory(prefix="cs_frames_") as tmp:
            tmp_dir = Path(tmp)
            frame_idx = 0
            for i in range(total_frames):
                t = i / float(fps)
                while frame_idx + 1 < len(frames) and frames[frame_idx + 1][0] <= t:
                    frame_idx += 1
                (tmp_dir / f"frame_{i:05d}.jpg").write_bytes(frames[frame_idx][1])

            cmd = [
                ffmpeg_exe,
                "-y",
                "-framerate",
                str(fps),
                "-i",
                str(tmp_dir / "frame_%05d.jpg"),
                "-vf",
                "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "veryfast",
                "-crf",
                "22",
                "-movflags",
                "+faststart",
                str(output_mp4),
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def close(self) -> None:
        with self._lock:
            self._recording = False
            self._paused = False
            self._overlay_script_id = None
            self._heartbeat_stop.set()
            if self._cdp:
                self._cdp.close()
                self._cdp = None
            if self._proc:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=3)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                self._proc = None
            if self._profile_dir and self._profile_dir.exists():
                shutil.rmtree(self._profile_dir, ignore_errors=True)
                self._profile_dir = None


# Shared singleton controller for the FastAPI studio server
controller = CaptureBrowserController()
