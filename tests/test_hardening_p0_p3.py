"""Comprehensive Automated Verification Suite for the P0 -> P3 Hardening & Feature Roadmap.

Verifies every item across all 4 phases:
  P0-1: Strict Path Traversal Protection (`Path.is_relative_to`) including Windows sibling-prefix attacks.
  P0-2: Auto-Finalize Active Recording on Unexpected Chrome Disconnect (both >=2 frames & <2 frames, zero deadlock).
  P1-3: PDF Image Embedding via `file:///` URIs (Chromium CDP) with Cover/Header logos & screenshots intact.
  P1-4: System Health Endpoint (`GET /api/health`) & Launcher status banner wiring.
  P1-5: Broadcast EBU R128 Audio Normalization (`loudnorm=I=-16:TP=-1.5:LRA=11`) & 2-Pass Email Compression + bitrate warning.
  P1-6: Safe Project Rename (`PATCH /api/projects/{name}`) & Delete (`DELETE /api/projects/{name}`).
  P2-7: Hover-to-Blur Privacy Guard (`F9` / `blur_selector`) masking sensitive regions in `raw.png` + `session_manifest.json`.
  P2-8: Offline Piper TTS Fallback graceful reporting & simulated Edge-TTS failure fallback trigger.
  P3-9: One-Click Markdown / Wiki.js `.zip` export (`manual.md` + `images/` + PAD logo only).
  P3-10: Orphaned Asset Cleanup Utility (`dry_run=true` lists only unreferenced files & deletes nothing; `dry_run=false` cleans safely).

Run with:
    .\\.venv\\Scripts\\python.exe tests\\test_hardening_p0_p3.py
"""

from __future__ import annotations

import functools
import http.server
import io
import json
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi import HTTPException
from PIL import Image

import app as studio_app
import build_video
from capture_studio import browser_controller, router as cs_router, session_manager as cs_sessions
from pdf_manual_generator import router as pdf_router


def _make_sample_jpg_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 180), color).save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def _make_test_mp4(out_mp4: Path, duration_sec: float = 2.0) -> None:
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x1e3a8a:s=640x360:d={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class RoadmapP0ToP3Tests(unittest.TestCase):
    # ------------------------------------------------------------------
    # P0-1: Strict Path Traversal Protection (Sibling-Prefix Attack)
    # ------------------------------------------------------------------
    def test_p0_01_sibling_prefix_path_traversal_blocked(self) -> None:
        sibling_dir = (pdf_router.UPLOADS_DIR.parent / "uploads_other").resolve()
        sibling_dir.mkdir(parents=True, exist_ok=True)
        secret_file = sibling_dir / "secret.txt"
        secret_file.write_text("TOP_SECRET", encoding="utf-8")

        try:
            # 1) PDF manual file endpoint sibling-prefix attack (`../uploads_other/secret.txt`)
            with self.assertRaises(HTTPException) as ctx1:
                pdf_router.serve_module_file("uploads", "../uploads_other/secret.txt")
            self.assertIn(ctx1.exception.status_code, (403, 404))

            # 2) Video Studio media endpoint sibling-prefix attack
            proj_name = "_test_p0_traversal_proj"
            proj_dir = (studio_app.PROJECTS_DIR / proj_name).resolve()
            (proj_dir / "media").mkdir(parents=True, exist_ok=True)
            (proj_dir / "media_other").mkdir(parents=True, exist_ok=True)
            (proj_dir / "media_other" / "leak.png").write_bytes(b"SECRET")
            try:
                with self.assertRaises(HTTPException) as ctx2:
                    studio_app.serve_project_media(proj_name, "../media_other/leak.png")
                self.assertIn(ctx2.exception.status_code, (403, 404))
            finally:
                shutil.rmtree(proj_dir, ignore_errors=True)

            # 3) Capture Studio session file sibling-prefix attack
            sess_a = "_test_p0_sess"
            sess_b = "_test_p0_sess_other"
            dir_a = cs_sessions.session_dir(sess_a)
            dir_b = cs_sessions.session_dir(sess_b)
            dir_a.mkdir(parents=True, exist_ok=True)
            dir_b.mkdir(parents=True, exist_ok=True)
            (dir_b / "private.png").write_bytes(b"SECRET")
            try:
                with self.assertRaises(HTTPException) as ctx3:
                    cs_router.serve_capture_session_file(sess_a, f"../{sess_b}/private.png")
                self.assertIn(ctx3.exception.status_code, (403, 404))
            finally:
                shutil.rmtree(dir_a, ignore_errors=True)
                shutil.rmtree(dir_b, ignore_errors=True)
        finally:
            shutil.rmtree(sibling_dir, ignore_errors=True)

    # ------------------------------------------------------------------
    # P0-2: Auto-Finalize Recording on Unexpected Browser Disconnect
    # ------------------------------------------------------------------
    def test_p0_02_auto_finalize_on_disconnect_and_few_frames_safety(self) -> None:
        sess_name = "_test_p0_autofinalize"
        sdir = cs_sessions.session_dir(sess_name)
        if sdir.exists():
            shutil.rmtree(sdir, ignore_errors=True)

        try:
            cs_sessions.create_or_load_session(sess_name, "http://127.0.0.1/test")
            ctrl = browser_controller.CaptureBrowserController()
            ctrl.session_name = sess_name

            # Case A: Fewer than 2 frames -> must NOT raise or deadlock
            ctrl._recording = True
            ctrl._rec_started_at = time.monotonic() - 0.5
            ctrl._frames = [(0.0, _make_sample_jpg_bytes((20, 40, 80)))]
            ctrl._markers = []
            ctrl._handle_unexpected_disconnect()
            self.assertFalse(ctrl._recording)
            self.assertEqual((ctrl._last_auto_finalize or {}).get("status"), "skipped_insufficient_frames")

            # Case B: >= 2 frames + 1 marker -> must encode clips/recording.mp4 + step_01.mp4 cleanly
            ctrl._recording = True
            ctrl._rec_started_at = time.monotonic() - 1.5
            ctrl._frames = [
                (0.0, _make_sample_jpg_bytes((20, 80, 180))),
                (0.5, _make_sample_jpg_bytes((30, 140, 90))),
                (1.0, _make_sample_jpg_bytes((180, 90, 20))),
            ]
            ctrl._markers = [
                {
                    "step_number": 1,
                    "title": "Auto-saved Step",
                    "description": "Captured before browser disconnect",
                    "start_sec": 0.1,
                    "end_sec": None,
                    "clip_path": "",
                }
            ]
            ctrl._handle_unexpected_disconnect()
            self.assertFalse(ctrl._recording)
            self.assertEqual((ctrl._last_auto_finalize or {}).get("status"), "saved")
            self.assertTrue((sdir / "clips" / "recording.mp4").is_file())
            self.assertTrue((sdir / "clips" / "step_01.mp4").is_file())
            manifest = cs_sessions.load_manifest(sess_name)
            self.assertEqual(manifest["recording"]["full_clip"], "clips/recording.mp4")
            self.assertEqual(len(manifest["recording"]["markers"]), 1)
        finally:
            shutil.rmtree(sdir, ignore_errors=True)

    # ------------------------------------------------------------------
    # P1-3: PDF Renders Cleanly Using `file:///` URIs with Zero Broken Images
    # ------------------------------------------------------------------
    def test_p1_03_pdf_uses_file_uris_and_embeds_images(self) -> None:
        with tempfile.TemporaryDirectory(prefix="p1_pdf_uri_") as tmp_str:
            out_pdf = Path(tmp_str) / "file_uri_manual.pdf"
            example_cfg = pdf_router.MODULE_DIR / "manual_config.example.json"

            # Verify _normalize_document produces file:/// URIs for logo & screenshots
            check_code = f"""
import json
from pathlib import Path
import tempfile
from pypdf import PdfReader
from pdf_manual_generator import generate as g

cfg = json.loads(Path({json.dumps(str(example_cfg))}).read_text(encoding='utf-8'))
with tempfile.TemporaryDirectory() as td:
    doc, tocs, figs = g._normalize_document(cfg, Path({json.dumps(str(example_cfg.parent))}), Path(td), use_file_uris=True)
    assert doc['logo_uri'].startswith('file:///'), f"Expected file:/// logo_uri, got {{doc['logo_uri'][:40]}}"
    assert doc['header_logo_uri'].startswith('data:image/'), "Expected data URI for Chrome headerTemplate"
    assert figs and all(f['image_uri'].startswith('file:///') for f in figs), "All figures must use file:/// URIs"

out = g.generate_manual({json.dumps(str(example_cfg))}, output_path={json.dumps(str(out_pdf))}, engine='chromium')
r = PdfReader(str(out))
img_count = sum(len(list(p.images)) for p in r.pages)
full_text = "\\n".join((p.extract_text() or "") for p in r.pages)
print(json.dumps({{'pages': len(r.pages), 'images': img_count, 'text': full_text}}))
"""
            res = subprocess.run(
                [pdf_router._isolated_python(), "-c", check_code],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=True,
                timeout=60,
            )
            last_line = [ln for ln in res.stdout.strip().splitlines() if ln.strip().startswith("{")][-1]
            info = json.loads(last_line)
            self.assertGreaterEqual(info["pages"], 4)
            self.assertGreaterEqual(info["images"], 3)
            self.assertIn("PAD", info["text"])
            for forbidden in ("Powered by", "Vendor Corp", "Antigravity"):
                self.assertNotIn(forbidden.lower(), info["text"].lower())

    # ------------------------------------------------------------------
    # P1-4: GET /api/health & Launcher Status Banner
    # ------------------------------------------------------------------
    def test_p1_04_health_endpoint_and_launcher_banner(self) -> None:
        health = studio_app.get_system_health()
        for key in ("ok", "ffmpeg", "browser", "pdf_venv", "piper", "disk_free_mb", "warnings"):
            self.assertIn(key, health)
        self.assertTrue(health["ffmpeg"]["available"])
        self.assertTrue(health["browser"]["available"])
        self.assertTrue(health["pdf_venv"]["available"])
        self.assertGreater(health["disk_free_mb"], 0)
        self.assertTrue(health["ok"])

        launcher_html = (REPO_ROOT / "static" / "launcher.html").read_text(encoding="utf-8")
        self.assertIn("/api/health", launcher_html)
        self.assertIn("healthWarningBanner", launcher_html)

    # ------------------------------------------------------------------
    # P1-5: 2-Pass Email Compression + Low-Bitrate Warning & Loudnorm
    # ------------------------------------------------------------------
    def test_p1_05_two_pass_email_compression_and_loudnorm(self) -> None:
        with tempfile.TemporaryDirectory(prefix="p1_2pass_") as tmp_str:
            tdir = Path(tmp_str)
            src = tdir / "src.mp4"
            dst = tdir / "dst_email.mp4"
            _make_test_mp4(src, duration_sec=2.0)

            out_path, meta = studio_app._compress_video_under_mb(src, dst, target_mb=5.0)
            self.assertTrue(out_path.is_file())
            self.assertLess(out_path.stat().st_size, 5 * 1024 * 1024)
            self.assertIsNone(meta["warning"])

            # Also verify low-bitrate warning triggers when calculated bitrate < 250 kbps
            with mock.patch("moviepy.VideoFileClip") as mock_vfc:
                mock_clip = mock.MagicMock()
                mock_clip.duration = 600.0  # 10-min video under 2 MB -> ~20 kbps (< 250 kbps)
                mock_vfc.return_value = mock_clip
                with mock.patch("subprocess.run") as mock_sub:
                    mock_sub.return_value = mock.MagicMock(returncode=0, stderr="")
                    dst_low = tdir / "dst_low.mp4"
                    dst_low.write_bytes(b"0" * 100)
                    _, low_meta = studio_app._compress_video_under_mb(src, dst_low, target_mb=2.0)
                    self.assertIsNotNone(low_meta["warning"])
                    self.assertIn("720p", low_meta["warning"])

            # Verify build_video contains broadcast EBU R128 loudnorm target
            bv_src = (REPO_ROOT / "build_video.py").read_text(encoding="utf-8")
            self.assertIn("loudnorm=I=-16:TP=-1.5:LRA=11", bv_src)

    # ------------------------------------------------------------------
    # P1-6: Safe Project Rename & Delete Without Affecting Siblings
    # ------------------------------------------------------------------
    def test_p1_06_project_rename_and_delete(self) -> None:
        p1 = "test_p1_proj_orig"
        p2 = "test_p1_proj_renamed"
        sibling = "test_p1_proj_orig_sibling"
        for name in (p1, p2, sibling):
            d = studio_app.PROJECTS_DIR / name
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)

        try:
            studio_app.create_project(studio_app.CreateProjectRequest(name=p1))
            studio_app.create_project(studio_app.CreateProjectRequest(name=sibling))
            (studio_app.PROJECTS_DIR / p1 / ".build_cache").mkdir(parents=True, exist_ok=True)
            (studio_app.PROJECTS_DIR / p1 / ".build_cache" / "dummy.tmp").write_bytes(b"cache")

            # Rename p1 -> p2
            res_ren = studio_app.rename_project(p1, studio_app.RenameProjectRequest(new_name=p2))
            self.assertTrue(res_ren["renamed"])
            self.assertEqual(res_ren["name"], p2)
            self.assertFalse((studio_app.PROJECTS_DIR / p1).exists())
            self.assertTrue((studio_app.PROJECTS_DIR / p2 / f"{p2}.json").is_file())
            self.assertTrue((studio_app.PROJECTS_DIR / sibling / f"{sibling}.json").is_file())

            # Delete p2 -> sibling untouched
            res_del = studio_app.delete_project(p2)
            self.assertTrue(res_del["deleted"])
            self.assertFalse((studio_app.PROJECTS_DIR / p2).exists())
            self.assertTrue((studio_app.PROJECTS_DIR / sibling / f"{sibling}.json").is_file())
        finally:
            for name in (p1, p2, sibling):
                d = studio_app.PROJECTS_DIR / name
                if d.exists():
                    shutil.rmtree(d, ignore_errors=True)

    # ------------------------------------------------------------------
    # P2-7: Hover-to-Blur Privacy Guard (F9) Masks Pixels & Logs Manifest
    # ------------------------------------------------------------------
    def test_p2_07_f9_privacy_blur_masks_pixels_and_logs_manifest(self) -> None:
        sess_name = "_test_p2_privacy_blur"
        sdir = cs_sessions.session_dir(sess_name)
        if sdir.exists():
            shutil.rmtree(sdir, ignore_errors=True)

        html_doc = """<!doctype html>
<html><body style="margin:0;padding:40px;font-family:Arial;background:#fff;">
  <h1 id="hdr">Portal Dashboard</h1>
  <div id="secret-email" style="display:inline-block;padding:14px 20px;background:#111;color:#0f0;font-size:24px;font-weight:bold;">
    admin.secret@pad.cm | 10.22.14.99
  </div>
  <div style="margin-top:24px;">
    <button id="btn-ok" style="padding:12px 24px;font-size:18px;">Valider</button>
  </div>
</body></html>"""

        with tempfile.TemporaryDirectory(prefix="p2_blur_site_") as site_dir:
            (Path(site_dir) / "index.html").write_text(html_doc, encoding="utf-8")
            handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=site_dir)

            class QuietTCPServer(socketserver.TCPServer):
                allow_reuse_address = True

            httpd = QuietTCPServer(("127.0.0.1", 0), handler)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()

            ctrl = browser_controller.CaptureBrowserController()
            try:
                ctrl.open_url(
                    session_name=sess_name,
                    target_url=f"http://127.0.0.1:{port}/index.html",
                    hover_enabled=True,
                    full_page=True,
                    headless=True,
                )
                # Capture unblurred baseline first
                ctrl.hover_selector("#btn-ok")
                step_clean = ctrl.capture_step(title="Unblurred Baseline")

                # Blur sensitive element (same path triggered by F9) and capture again
                blur_res = ctrl.blur_selector("#secret-email")
                self.assertIsNotNone(blur_res)
                self.assertEqual(blur_res["action"], "blurred")

                ctrl.hover_selector("#btn-ok")
                step_masked = ctrl.capture_step(title="Privacy Blurred Capture")
                self.assertTrue(step_masked.get("blurred_regions"))
                box = step_masked["blurred_regions"][0]["box"]
                self.assertEqual(len(box), 4)

                # Confirm manifest stores blurred_regions AND pixels inside the sensitive box changed
                manifest = cs_sessions.load_manifest(sess_name)
                self.assertTrue(manifest.get("blurred_regions"))
                im_clean = Image.open(sdir / step_clean["raw_screenshot"]).convert("RGB")
                im_masked = Image.open(sdir / step_masked["raw_screenshot"]).convert("RGB")
                crop_a = im_clean.crop(tuple(int(v) for v in box))
                crop_b = im_masked.crop(tuple(int(v) for v in box))
                self.assertNotEqual(crop_a.tobytes(), crop_b.tobytes(), "Blurred region pixels must differ from unblurred!")

                # Confirm clear_blurs works cleanly
                ctrl.clear_blurs()
                remaining = ctrl._eval_js("window.__CS_API__.getBlurredRegions()")
                self.assertEqual(remaining, [])
            finally:
                ctrl.close()
                httpd.shutdown()
                httpd.server_close()
                shutil.rmtree(sdir, ignore_errors=True)

    # ------------------------------------------------------------------
    # P2-8: Offline Piper TTS Fallback
    # ------------------------------------------------------------------
    def test_p2_08_offline_piper_fallback(self) -> None:
        # 1) /api/voices reports piper status cleanly without crashing
        vdata = studio_app.get_voices(cache_only=True)
        self.assertIn("piper_available", vdata)
        self.assertIn("piper_detail", vdata)

        # 2) Simulate Edge-TTS failure with a mocked local Piper model -> fallback must fire cleanly
        with tempfile.TemporaryDirectory(prefix="p2_piper_") as tmp_str:
            out_mp3 = Path(tmp_str) / "fallback.mp3"
            fake_model = Path(tmp_str) / "fr_FR-siwis-medium.onnx"
            fake_model.write_bytes(b"fake")
            status_msgs: list[str] = []

            def fake_piper(text: str, voice: str, out_path: Path) -> None:
                out_path.write_bytes(b"ID3_FAKE_PIPER_MP3")

            with (
                mock.patch.object(build_video, "_synthesize_edge_tts", side_effect=ConnectionError("Firewall blocked wss")),
                mock.patch.object(build_video, "find_available_piper_voice", return_value=("piper.exe", fake_model)),
                mock.patch.object(build_video, "_synthesize_piper_tts", side_effect=fake_piper) as m_piper,
            ):
                res = build_video.synthesize_tts_to_file(
                    "Bonjour PAD",
                    "edge",
                    "fr-FR-HenriNeural",
                    "+0%",
                    out_mp3,
                    offline_fallback=True,
                    status_callback=status_msgs.append,
                )
                self.assertEqual(res, out_mp3)
                self.assertTrue(out_mp3.is_file())
                m_piper.assert_called_once()
                self.assertTrue(any("offline Piper" in m for m in status_msgs))

    # ------------------------------------------------------------------
    # P3-9: One-Click Markdown / Wiki.js ZIP Export
    # ------------------------------------------------------------------
    def test_p3_09_markdown_wiki_zip_export(self) -> None:
        example_cfg = json.loads((pdf_router.MODULE_DIR / "manual_config.example.json").read_text(encoding="utf-8"))
        example_cfg["app_name"] = "PAD_WIKI_TEST"
        res = pdf_router.export_manual_markdown(example_cfg)
        zip_path = (pdf_router.OUTPUT_DIR / res["filename"]).resolve()
        try:
            self.assertTrue(zip_path.is_file())
            self.assertGreaterEqual(res["images_count"], 2)
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = zf.namelist()
                self.assertIn("manual.md", names)
                self.assertTrue(any(n.startswith("images/pad_logo") for n in names))
                self.assertTrue(any(n.startswith("images/fig_") for n in names))
                md_text = zf.read("manual.md").decode("utf-8")
                self.assertIn("## Sommaire", md_text)
                self.assertIn("## Table des figures", md_text)
                self.assertIn("PAD_WIKI_TEST", md_text)
                self.assertIn("](images/", md_text)
                for forbidden in ("Powered by", "Vendor Corp", "Antigravity"):
                    self.assertNotIn(forbidden.lower(), md_text.lower())
        finally:
            if zip_path.exists():
                zip_path.unlink()

    # ------------------------------------------------------------------
    # P3-10: Orphaned Asset Cleanup Utility (Dry-Run First + Safe Delete)
    # ------------------------------------------------------------------
    def test_p3_10_cleanup_dry_run_and_execute(self) -> None:
        # 1) PDF Manual Generator cleanup
        orphan_up = pdf_router.UPLOADS_DIR / "_test_p3_orphan_unused.png"
        used_up = pdf_router.UPLOADS_DIR / "_test_p3_referenced_used.png"
        test_draft = pdf_router.DRAFTS_DIR / "_test_p3_cleanup_draft.json"
        orphan_up.write_bytes(b"PNG_ORPHAN_BYTES")
        used_up.write_bytes(b"PNG_USED_BYTES")
        test_draft.write_text(
            json.dumps({"app_name": "CleanupTest", "modules": [{"actions": [{"screenshots": [{"path": f"uploads/{used_up.name}"}]}]}]}),
            encoding="utf-8",
        )
        try:
            dry = pdf_router.cleanup_pdf_manual_assets(dry_run=True)
            dry_names = {f["name"] for f in dry["orphaned_files"]}
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["deleted_count"], 0)
            self.assertIn(orphan_up.name, dry_names)
            self.assertNotIn(used_up.name, dry_names)
            self.assertTrue(orphan_up.is_file(), "dry_run=true must NEVER delete files")

            # Verify active_config protection keeps even an unsaved image safe
            dry_active = pdf_router.cleanup_pdf_manual_assets(
                dry_run=True,
                payload={"active_config": {"modules": [{"actions": [{"screenshots": [{"path": f"uploads/{orphan_up.name}"}]}]}]}},
            )
            self.assertNotIn(orphan_up.name, {f["name"] for f in dry_active["orphaned_files"]})
        finally:
            if orphan_up.exists():
                orphan_up.unlink()
            if used_up.exists():
                used_up.unlink()
            if test_draft.exists():
                test_draft.unlink()

        # 2) Video Generator cleanup
        proj = "test_p3_video_cleanup"
        pdir = studio_app.PROJECTS_DIR / proj
        if pdir.exists():
            shutil.rmtree(pdir, ignore_errors=True)
        try:
            studio_app.create_project(studio_app.CreateProjectRequest(name=proj))
            cfg_p = pdir / f"{proj}.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg["slides"][0]["media"] = "used.png"
            cfg_p.write_text(json.dumps(cfg), encoding="utf-8")
            (pdir / "media" / "used.png").write_bytes(b"KEEP")
            (pdir / "media" / "orphan.png").write_bytes(b"DELETE_ME")
            (pdir / ".build_cache").mkdir(parents=True, exist_ok=True)
            (pdir / ".build_cache" / "stale.mp4").write_bytes(b"STALE_CACHE")

            dry_v = studio_app.cleanup_video_project_assets(proj, dry_run=True)
            self.assertTrue(dry_v["dry_run"])
            self.assertEqual(dry_v["deleted_count"], 0)
            self.assertEqual([m["name"] for m in dry_v["orphaned_media"]], ["orphan.png"])
            self.assertEqual(dry_v["cache_files_count"], 1)
            self.assertTrue((pdir / "media" / "orphan.png").is_file())

            exec_v = studio_app.cleanup_video_project_assets(proj, dry_run=False)
            self.assertFalse(exec_v["dry_run"])
            self.assertEqual(exec_v["deleted_media_count"], 1)
            self.assertEqual(exec_v["cleared_cache_files"], 1)
            self.assertFalse((pdir / "media" / "orphan.png").exists())
            self.assertTrue((pdir / "media" / "used.png").is_file())
            self.assertFalse((pdir / ".build_cache").exists())
        finally:
            if pdir.exists():
                shutil.rmtree(pdir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
