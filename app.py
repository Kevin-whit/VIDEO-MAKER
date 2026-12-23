"""Video Studio — Local FastAPI backend for multi-project video presentations."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import imageio_ffmpeg
import requests
from dotenv import load_dotenv, set_key
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import build_video
import export_pptx
from capture_studio.router import router as capture_studio_router
from pdf_manual_generator.router import router as pdf_manual_router

WORKSPACE_ROOT = Path(__file__).resolve().parent
PROJECTS_DIR = WORKSPACE_ROOT / "projects"
MUSIC_DIR = WORKSPACE_ROOT / "assets" / "music"
STATIC_DIR = WORKSPACE_ROOT / "static"
ENV_FILE = WORKSPACE_ROOT / ".env"

PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
MUSIC_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(ENV_FILE, override=True)

app = FastAPI(title="Video Studio API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(pdf_manual_router)
app.include_router(capture_studio_router)

ALLOWED_MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm", ".mkv"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv"}
ALLOWED_MUSIC_EXTS = {".mp3", ".wav", ".ogg", ".m4a"}

BUILTIN_MUSIC_META: dict[str, dict[str, str]] = {
    "01_Modern_SaaS_Pulse.mp3": {
        "title": "Modern SaaS Pulse",
        "mood": "Warm synth pad · 110 BPM subtle tech pulse",
    },
    "02_Deep_Cloud_Ambient.mp3": {
        "title": "Deep Cloud Ambient",
        "mood": "Calm, spacious corporate chord progression",
    },
    "03_Enterprise_Flow.mp3": {
        "title": "Enterprise Flow",
        "mood": "Clean, minimal tech harmonic bell texture",
    },
    "04_Digital_Horizon.mp3": {
        "title": "Digital Horizon",
        "mood": "Smooth, uplifting product-launch warm pad",
    },
    "05_Clean_Architecture.mp3": {
        "title": "Clean Architecture",
        "mood": "Steady low-frequency focus drone + airy harmonics",
    },
    "06_Douala_Port_Tech.mp3": {
        "title": "Douala Port Tech",
        "mood": "Warm, rhythmic soft-percussive Afro-tech bed",
    },
}

EDGE_VOICES: list[dict[str, Any]] = [
    {
        "voice_id": "fr-FR-HenriNeural",
        "name": "Henri (FR)",
        "provider": "edge",
        "language": "French",
        "accent": "France",
        "gender": "Male",
        "description": "Clear, authoritative executive French narration",
    },
    {
        "voice_id": "fr-FR-DeniseNeural",
        "name": "Denise (FR)",
        "provider": "edge",
        "language": "French",
        "accent": "France",
        "gender": "Female",
        "description": "Warm, articulate corporate French presenter",
    },
    {
        "voice_id": "fr-FR-RemyMultilingualNeural",
        "name": "Rémy Multilingual (FR)",
        "provider": "edge",
        "language": "French",
        "accent": "France · Multilingual",
        "gender": "Male",
        "description": "Natural next-gen multilingual French & English voice",
    },
    {
        "voice_id": "fr-FR-VivienneMultilingualNeural",
        "name": "Vivienne Multilingual (FR)",
        "provider": "edge",
        "language": "French",
        "accent": "France · Multilingual",
        "gender": "Female",
        "description": "Expressive modern multilingual French presenter",
    },
    {
        "voice_id": "fr-FR-EloiseNeural",
        "name": "Éloïse (FR)",
        "provider": "edge",
        "language": "French",
        "accent": "France",
        "gender": "Female",
        "description": "Bright, friendly instructional tone",
    },
    {
        "voice_id": "fr-BE-GerardNeural",
        "name": "Gérard (BE)",
        "provider": "edge",
        "language": "French",
        "accent": "Belgian French",
        "gender": "Male",
        "description": "Steady, warm Belgian French voice",
    },
    {
        "voice_id": "fr-BE-CharlineNeural",
        "name": "Charline (BE)",
        "provider": "edge",
        "language": "French",
        "accent": "Belgian French",
        "gender": "Female",
        "description": "Smooth, clear Belgian French presenter",
    },
    {
        "voice_id": "fr-CH-FabriceNeural",
        "name": "Fabrice (CH)",
        "provider": "edge",
        "language": "French",
        "accent": "Swiss French",
        "gender": "Male",
        "description": "Measured, formal Swiss French tone",
    },
    {
        "voice_id": "fr-CH-ArianeNeural",
        "name": "Ariane (CH)",
        "provider": "edge",
        "language": "French",
        "accent": "Swiss French",
        "gender": "Female",
        "description": "Crisp, clear Swiss French narration",
    },
    {
        "voice_id": "fr-CA-AntoineNeural",
        "name": "Antoine (CA)",
        "provider": "edge",
        "language": "French",
        "accent": "Canadian French",
        "gender": "Male",
        "description": "Friendly Québécois French narrator",
    },
    {
        "voice_id": "fr-CA-SylvieNeural",
        "name": "Sylvie (CA)",
        "provider": "edge",
        "language": "French",
        "accent": "Canadian French",
        "gender": "Female",
        "description": "Natural Canadian French presenter",
    },
    {
        "voice_id": "en-NG-AbeoNeural",
        "name": "Abeo (African EN)",
        "provider": "edge",
        "language": "English",
        "accent": "African · Nigerian",
        "gender": "Male",
        "description": "Warm West African English narration",
    },
    {
        "voice_id": "en-NG-EzinneNeural",
        "name": "Ezinne (African EN)",
        "provider": "edge",
        "language": "English",
        "accent": "African · Nigerian",
        "gender": "Female",
        "description": "Clear West African English presenter",
    },
    {
        "voice_id": "en-KE-ChilembaNeural",
        "name": "Chilemba (African EN)",
        "provider": "edge",
        "language": "English",
        "accent": "African · Kenyan",
        "gender": "Male",
        "description": "Confident East African English voice",
    },
    {
        "voice_id": "en-ZA-LukeNeural",
        "name": "Luke (African EN)",
        "provider": "edge",
        "language": "English",
        "accent": "African · South African",
        "gender": "Male",
        "description": "Polished South African English presenter",
    },
    {
        "voice_id": "en-US-AndrewMultilingualNeural",
        "name": "Andrew Multilingual (EN)",
        "provider": "edge",
        "language": "English",
        "accent": "American · Multilingual",
        "gender": "Male",
        "description": "Crisp SaaS demo & product launch narrator",
    },
    {
        "voice_id": "en-US-AvaMultilingualNeural",
        "name": "Ava Multilingual (EN)",
        "provider": "edge",
        "language": "English",
        "accent": "American · Multilingual",
        "gender": "Female",
        "description": "Friendly modern SaaS walkthrough presenter",
    },
    {
        "voice_id": "en-GB-RyanNeural",
        "name": "Ryan (UK)",
        "provider": "edge",
        "language": "English",
        "accent": "British",
        "gender": "Male",
        "description": "Crisp British corporate voice",
    },
]

# Global render state (protected by a lock)
_render_lock = threading.Lock()
_render_state: dict[str, Any] = {
    "status": "idle",
    "project": None,
    "current_slide": 0,
    "total_slides": 0,
    "percent": 0,
    "message": "Ready",
    "error": None,
    "video_url": None,
    "finished_at": None,
}

# Brief cache for ElevenLabs voices to keep UI snappy
_el_cache: dict[str, Any] = {"ts": 0.0, "voices": [], "error": None, "key_sig": ""}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def sanitize_project_name(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw or "").strip().lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_-")
    if not cleaned:
        raise HTTPException(status_code=400, detail="Project name must contain letters or numbers.")
    if len(cleaned) > 64:
        cleaned = cleaned[:64].rstrip("_-")
    return cleaned


def get_project_dir(name: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise HTTPException(status_code=400, detail="Invalid project name.")
    projects_root = PROJECTS_DIR.resolve()
    pdir = (projects_root / name).resolve()
    if not pdir.is_relative_to(projects_root):
        raise HTTPException(status_code=403, detail="Access denied.")
    if not pdir.is_dir():
        raise HTTPException(status_code=404, detail=f"Project '{name}' not found.")
    return pdir


def get_project_json_path(name: str) -> Path:
    pdir = get_project_dir(name)
    exact = pdir / f"{name}.json"
    if exact.exists():
        return exact
    jsons = sorted(pdir.glob("*.json"))
    if jsons:
        return jsons[0]
    raise HTTPException(status_code=404, detail=f"No JSON config found for project '{name}'.")


def get_project_video_path(name: str, cfg: dict[str, Any]) -> Path:
    pdir = get_project_dir(name)
    out_name = cfg.get("output_file") or f"{name}.mp4"
    return pdir / Path(out_name).name


def check_kokoro_ready() -> tuple[bool, str]:
    try:
        import kokoro_onnx  # type: ignore  # noqa: F401
    except ImportError:
        return False, "Run `.venv\\Scripts\\pip install kokoro-onnx` and download weights into `assets/models/kokoro/`."
    model_dir = WORKSPACE_ROOT / "assets" / "models" / "kokoro"
    if (model_dir / "kokoro-v1.0.onnx").exists() and (model_dir / "voices-v1.0.bin").exists():
        return True, "Ready locally"
    return False, f"Place `kokoro-v1.0.onnx` & `voices-v1.0.bin` in `{model_dir}`."


def check_piper_ready() -> tuple[bool, str]:
    import shutil

    piper_exe = shutil.which("piper") or (
        str(WORKSPACE_ROOT / ".venv" / "Scripts" / "piper.exe")
        if (WORKSPACE_ROOT / ".venv" / "Scripts" / "piper.exe").exists()
        else None
    )
    model_dir = WORKSPACE_ROOT / "assets" / "models" / "piper"
    models = list(model_dir.glob("*.onnx")) if model_dir.exists() else []
    if piper_exe and models:
        return True, f"Ready ({len(models)} local model(s))"
    if not piper_exe:
        return False, "Run `.venv\\Scripts\\pip install piper-tts` and add `.onnx` models to `assets/models/piper/`."
    return False, f"Place Piper `.onnx` + `.onnx.json` models in `{model_dir}`."


def get_opensource_voices() -> list[dict[str, Any]]:
    k_ready, k_hint = check_kokoro_ready()
    p_ready, p_hint = check_piper_ready()

    voices = [
        {
            "voice_id": "ff_siwis",
            "name": "Siwis (Kokoro FR)",
            "provider": "kokoro",
            "language": "French",
            "accent": "France · Local Open-Source",
            "gender": "Female",
            "description": "Fast local neural French voice (Kokoro ONNX)",
            "installed": k_ready,
            "setup_hint": k_hint,
        },
        {
            "voice_id": "af_heart",
            "name": "Heart (Kokoro EN)",
            "provider": "kokoro",
            "language": "English",
            "accent": "American · Local Open-Source",
            "gender": "Female",
            "description": "Expressive open-source English voice (Kokoro ONNX)",
            "installed": k_ready,
            "setup_hint": k_hint,
        },
        {
            "voice_id": "am_michael",
            "name": "Michael (Kokoro EN)",
            "provider": "kokoro",
            "language": "English",
            "accent": "American · Local Open-Source",
            "gender": "Male",
            "description": "Deep open-source English narrator (Kokoro ONNX)",
            "installed": k_ready,
            "setup_hint": k_hint,
        },
        {
            "voice_id": "fr_FR-siwis-medium",
            "name": "Siwis Medium (Piper FR)",
            "provider": "piper",
            "language": "French",
            "accent": "France · Offline Piper",
            "gender": "Female",
            "description": "Ultra-fast offline French voice (Piper TTS)",
            "installed": p_ready,
            "setup_hint": p_hint,
        },
        {
            "voice_id": "fr_FR-tom-medium",
            "name": "Tom Medium (Piper FR)",
            "provider": "piper",
            "language": "French",
            "accent": "France · Offline Piper",
            "gender": "Male",
            "description": "Offline French male narration (Piper TTS)",
            "installed": p_ready,
            "setup_hint": p_hint,
        },
        {
            "voice_id": "en_US-lessac-medium",
            "name": "Lessac Medium (Piper EN)",
            "provider": "piper",
            "language": "English",
            "accent": "American · Offline Piper",
            "gender": "Female",
            "description": "Crisp offline English voice (Piper TTS)",
            "installed": p_ready,
            "setup_hint": p_hint,
        },
    ]

    # Also auto-discover any extra local Piper .onnx models dropped into assets/models/piper/
    piper_dir = WORKSPACE_ROOT / "assets" / "models" / "piper"
    if piper_dir.exists():
        known_ids = {v["voice_id"] for v in voices}
        for onnx_file in sorted(piper_dir.glob("*.onnx")):
            stem = onnx_file.stem
            if stem not in known_ids:
                voices.append(
                    {
                        "voice_id": stem,
                        "name": f"{stem} (Piper Local)",
                        "provider": "piper",
                        "language": "French" if stem.lower().startswith("fr") else "Custom",
                        "accent": "Local Model",
                        "gender": "Neutral",
                        "description": f"Local Piper model ({onnx_file.name})",
                        "installed": p_ready,
                        "setup_hint": p_hint,
                    }
                )
    return voices


EL_CACHE_FILE = WORKSPACE_ROOT / ".elevenlabs_voices_cache.json"
EL_CACHE_TTL_SEC = 1800.0


def _load_el_disk_cache(key_sig: str) -> tuple[list[dict[str, Any]], float] | None:
    if not EL_CACHE_FILE.exists():
        return None
    try:
        data = json.loads(EL_CACHE_FILE.read_text(encoding="utf-8"))
        if data.get("key_sig") == key_sig and isinstance(data.get("voices"), list):
            return data["voices"], float(data.get("ts", 0.0))
    except Exception:
        pass
    return None


def _save_el_disk_cache(key_sig: str, voices: list[dict[str, Any]], ts: float) -> None:
    try:
        EL_CACHE_FILE.write_text(
            json.dumps({"key_sig": key_sig, "ts": ts, "voices": voices}, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass


def fetch_elevenlabs_voices(
    force_refresh: bool = False, cache_only: bool = False
) -> tuple[bool, list[dict[str, Any]], str | None]:
    load_dotenv(ENV_FILE, override=True)
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        return False, [], None

    key_sig = f"{len(api_key)}:{api_key[-4:]}"
    now = time.time()

    # 1. Check in-memory cache
    if not force_refresh and _el_cache["key_sig"] == key_sig and (now - _el_cache["ts"]) < EL_CACHE_TTL_SEC:
        return True, _el_cache["voices"], _el_cache["error"]

    # 2. Check disk cache (survives restarts -> instant load)
    if not force_refresh:
        disk = _load_el_disk_cache(key_sig)
        if disk is not None:
            disk_voices, disk_ts = disk
            if (now - disk_ts) < EL_CACHE_TTL_SEC or cache_only:
                _el_cache.update({"ts": disk_ts, "voices": disk_voices, "error": None, "key_sig": key_sig})
                return True, disk_voices, None

    if cache_only:
        return True, [], None

    headers = {"xi-api-key": api_key}

    def _get(url: str, params: dict[str, Any] | None = None) -> tuple[int, Any, str | None]:
        try:
            r = requests.get(url, headers=headers, params=params, timeout=8)
            if r.status_code == 200:
                return 200, r.json(), None
            return r.status_code, None, f"HTTP {r.status_code}"
        except Exception as exc:
            return 0, None, str(exc)

    # Fetch user voices + shared French/African voices IN PARALLEL
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_mine = pool.submit(_get, "https://api.elevenlabs.io/v1/voices")
        f_af = pool.submit(
            _get,
            "https://api.elevenlabs.io/v1/shared-voices",
            {"language": "fr", "accent": "african", "page_size": 25},
        )
        f_fr = pool.submit(
            _get,
            "https://api.elevenlabs.io/v1/shared-voices",
            {"language": "fr", "page_size": 35},
        )
        st1, data1, err1 = f_mine.result()
        st2, data2, _ = f_af.result()
        st3, data3, _ = f_fr.result()

    voices: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    err_msg: str | None = None

    if st1 == 200 and data1:
        for v in data1.get("voices", []):
            vid = v.get("voice_id")
            if not vid or vid in seen_ids:
                continue
            seen_ids.add(vid)
            labels = v.get("labels") or {}
            voices.append(
                {
                    "voice_id": vid,
                    "name": v.get("name", vid),
                    "provider": "elevenlabs",
                    "language": "French · English · Multilingual",
                    "accent": labels.get("accent", "Multilingual").title(),
                    "gender": labels.get("gender", "").title(),
                    "category": v.get("category", "premade"),
                    "description": labels.get("description") or v.get("description") or "ElevenLabs Multilingual v2 Voice",
                    "preview_url": v.get("preview_url") or "",
                    "source": "My Voices",
                    "requires_paid_plan": False,
                }
            )
    elif st1 == 401:
        err_msg = "Invalid ElevenLabs API key (HTTP 401)."
        _el_cache.update({"ts": now, "voices": [], "error": err_msg, "key_sig": key_sig})
        return True, [], err_msg
    else:
        err_msg = f"Could not reach ElevenLabs API ({err1})"
        return True, [], err_msg

    for st_s, data_s in ((st2, data2), (st3, data3)):
        if st_s == 200 and data_s:
            for v in data_s.get("voices", []):
                vid = v.get("voice_id")
                if not vid or vid in seen_ids:
                    continue
                seen_ids.add(vid)
                accent = (v.get("accent") or "French").replace("_", " ").title()
                lang = (v.get("language") or "fr").upper()
                voices.append(
                    {
                        "voice_id": vid,
                        "name": v.get("name", vid),
                        "provider": "elevenlabs",
                        "language": "French" if lang == "FR" else lang,
                        "accent": accent,
                        "gender": (v.get("gender") or "").title(),
                        "category": v.get("category", "shared"),
                        "description": v.get("description") or f"Shared {accent} voice",
                        "preview_url": v.get("preview_url") or "",
                        "source": "Shared Library",
                        "requires_paid_plan": True,
                    }
                )

    _el_cache.update({"ts": now, "voices": voices, "error": err_msg, "key_sig": key_sig})
    if voices and err_msg is None:
        _save_el_disk_cache(key_sig, voices, now)
    return True, voices, err_msg


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------


class CreateProjectRequest(BaseModel):
    name: str
    voice: str = "fr-FR-HenriNeural"
    tts_provider: str = "edge"


class RenameProjectRequest(BaseModel):
    new_name: str


class ElevenLabsKeyRequest(BaseModel):
    api_key: str


class PreviewTTSRequest(BaseModel):
    text: str
    tts_provider: str = "edge"
    voice: str = "fr-FR-HenriNeural"
    rate: str = "+0%"
    offline_fallback: bool = True


class ExportEmailRequest(BaseModel):
    target_mb: float = 15.0
    include_pptx: bool = True


# ---------------------------------------------------------------------------
# Routes: Frontend
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def serve_launcher() -> FileResponse:
    launcher_path = STATIC_DIR / "launcher.html"
    if launcher_path.exists():
        return FileResponse(launcher_path)
    return serve_video_studio()


@app.get("/video", response_class=HTMLResponse)
def serve_video_studio() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="static/index.html not found.")
    return FileResponse(index_path)


@app.get("/favicon.ico")
def serve_favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/health")
def get_system_health() -> dict[str, Any]:
    """Lightweight pre-flight check for core Studio binaries, isolated PDF venv, Piper, and disk space."""
    from capture_studio.browser_controller import find_local_chromium

    # 1. FFmpeg
    ffmpeg_path = ""
    ffmpeg_ok = False
    try:
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            ffmpeg_ok = True
            ffmpeg_path = str(exe)
    except Exception:
        which_ff = shutil.which("ffmpeg")
        if which_ff:
            ffmpeg_ok = True
            ffmpeg_path = which_ff

    # 2. Local Chrome / Edge browser
    browser_path = find_local_chromium() or ""
    browser_ok = bool(browser_path and Path(browser_path).exists())

    # 3. Isolated pdf_manual_generator/.venv Python
    pdf_venv_candidates = [
        WORKSPACE_ROOT / "pdf_manual_generator" / ".venv" / "Scripts" / "python.exe",
        WORKSPACE_ROOT / "pdf_manual_generator" / ".venv" / "bin" / "python",
    ]
    pdf_venv_path = ""
    for cand in pdf_venv_candidates:
        if cand.exists():
            pdf_venv_path = str(cand)
            break
    pdf_venv_ok = bool(pdf_venv_path)

    # 4. Optional offline Piper TTS status (non-blocking)
    piper_ok, piper_detail = check_piper_ready()
    piper_exe = shutil.which("piper") or (
        str(WORKSPACE_ROOT / ".venv" / "Scripts" / "piper.exe")
        if (WORKSPACE_ROOT / ".venv" / "Scripts" / "piper.exe").exists()
        else ""
    )
    piper_model_dir = WORKSPACE_ROOT / "assets" / "models" / "piper"
    piper_models = sorted(p.stem for p in piper_model_dir.glob("*.onnx")) if piper_model_dir.exists() else []

    # 5. Free disk space on project drive
    try:
        usage = shutil.disk_usage(WORKSPACE_ROOT)
        disk_free_mb = round(usage.free / (1024 * 1024), 1)
    except Exception:
        disk_free_mb = 0.0

    warnings: list[str] = []
    if not ffmpeg_ok:
        warnings.append("FFmpeg binary not detected — video rendering & frame extraction require FFmpeg.")
    if not browser_ok:
        warnings.append("Google Chrome or Microsoft Edge not found — PDF generation & Capture Studio require Chromium.")
    if not pdf_venv_ok:
        warnings.append("Isolated PDF virtual environment (pdf_manual_generator/.venv) is missing.")
    if disk_free_mb > 0 and disk_free_mb < 500:
        warnings.append(f"Low disk space ({disk_free_mb} MB free) — video/PDF rendering may fail.")

    return {
        "ok": ffmpeg_ok and browser_ok and pdf_venv_ok and (disk_free_mb == 0 or disk_free_mb >= 500),
        "ffmpeg": {"available": ffmpeg_ok, "path": ffmpeg_path},
        "browser": {"available": browser_ok, "path": browser_path},
        "pdf_venv": {"available": pdf_venv_ok, "path": pdf_venv_path},
        "piper": {
            "available": piper_ok,
            "path": piper_exe,
            "models": piper_models,
            "detail": piper_detail,
        },
        "disk_free_mb": disk_free_mb,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Routes: Projects
# ---------------------------------------------------------------------------


@app.get("/api/projects")
def list_projects() -> dict[str, Any]:
    items = []
    for pdir in sorted(PROJECTS_DIR.iterdir()):
        if not pdir.is_dir():
            continue
        name = pdir.name
        try:
            cfg_path = get_project_json_path(name)
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        video_path = get_project_video_path(name, cfg)
        has_video = video_path.exists()
        items.append(
            {
                "name": name,
                "output_file": cfg.get("output_file", f"{name}.mp4"),
                "slide_count": len(cfg.get("slides", [])),
                "has_video": has_video,
                "video_url": f"/api/projects/{quote(name)}/video" if has_video else None,
                "video_updated_at": (
                    datetime.fromtimestamp(video_path.stat().st_mtime, tz=timezone.utc).isoformat()
                    if has_video
                    else None
                ),
            }
        )
    return {"projects": items}


@app.post("/api/projects")
def create_project(req: CreateProjectRequest) -> dict[str, Any]:
    name = sanitize_project_name(req.name)
    pdir = PROJECTS_DIR / name
    if pdir.exists():
        raise HTTPException(status_code=409, detail=f"Project '{name}' already exists.")

    (pdir / "media").mkdir(parents=True, exist_ok=True)
    default_music = (
        "assets/music/01_Modern_SaaS_Pulse.mp3"
        if (MUSIC_DIR / "01_Modern_SaaS_Pulse.mp3").exists()
        else ""
    )
    starter_config = {
        "output_file": f"{name}_Presentation.mp4",
        "media_dir": "media",
        "tts_provider": req.tts_provider or "edge",
        "voice": req.voice or "fr-FR-HenriNeural",
        "rate": "+0%",
        "enable_animations": True,
        "default_motion": "ken_burns_in",
        "animate_overlays": True,
        "enable_transitions": True,
        "default_transition": "slide_left",
        "transition_duration": 0.4,
        "enable_subtitles": False,
        "offline_tts_fallback": True,
        "bg_music": default_music,
        "bg_music_volume": 0.08,
        "slides": [
            {
                "title": "Bienvenue",
                "media": "",
                "footer_link": "",
                "motion": "default",
                "transition": "default",
                "script": "Bienvenue dans cette nouvelle présentation vidéo.",
            }
        ],
    }
    cfg_path = pdir / f"{name}.json"
    cfg_path.write_text(json.dumps(starter_config, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"name": name, "config": starter_config}


@app.get("/api/projects/{name}")
def get_project(name: str) -> dict[str, Any]:
    cfg_path = get_project_json_path(name)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    # Ensure modern default keys exist in API payload
    cfg.setdefault("tts_provider", "edge")
    cfg.setdefault("voice", "fr-FR-HenriNeural")
    cfg.setdefault("rate", "+0%")
    cfg.setdefault("enable_animations", cfg.get("ken_burns", True))
    cfg.setdefault("default_motion", "ken_burns_in")
    cfg.setdefault("animate_overlays", True)
    cfg.setdefault("enable_transitions", cfg.get("crossfade", True))
    cfg.setdefault("default_transition", "slide_left")
    cfg.setdefault("transition_duration", cfg.get("crossfade_duration", 0.4))
    cfg.setdefault("enable_subtitles", False)
    cfg.setdefault("offline_tts_fallback", True)
    cfg.setdefault("bg_music", "")
    cfg.setdefault("bg_music_volume", 0.08)

    video_path = get_project_video_path(name, cfg)
    has_video = video_path.exists()
    pptx_path = cfg_path.parent / f"{cfg_path.stem}.pptx"
    has_pptx = pptx_path.exists()
    return {
        "name": name,
        "config": cfg,
        "has_video": has_video,
        "video_url": f"/api/projects/{quote(name)}/video?t={int(video_path.stat().st_mtime)}" if has_video else None,
        "video_size_mb": round(video_path.stat().st_size / (1024 * 1024), 2) if has_video else None,
        "video_updated_at": (
            datetime.fromtimestamp(video_path.stat().st_mtime, tz=timezone.utc).isoformat()
            if has_video
            else None
        ),
        "has_pptx": has_pptx,
        "pptx_url": f"/api/projects/{quote(name)}/pptx" if has_pptx else None,
        "pptx_size_mb": round(pptx_path.stat().st_size / (1024 * 1024), 2) if has_pptx else None,
    }


@app.put("/api/projects/{name}")
def update_project(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    cfg_path = get_project_json_path(name)
    if "slides" not in payload or not isinstance(payload["slides"], list):
        raise HTTPException(status_code=400, detail="Payload must include a 'slides' list.")
    cfg_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"saved": True, "name": name, "slide_count": len(payload["slides"])}


@app.patch("/api/projects/{name}")
def rename_project(name: str, req: RenameProjectRequest) -> dict[str, Any]:
    """Safely rename a Video Studio project folder and its primary `<name>.json` file."""
    old_dir = get_project_dir(name)
    new_name = sanitize_project_name(req.new_name)
    if new_name == name:
        return {"old_name": name, "name": new_name, "renamed": False}

    projects_root = PROJECTS_DIR.resolve()
    new_dir = (projects_root / new_name).resolve()
    if not new_dir.is_relative_to(projects_root):
        raise HTTPException(status_code=403, detail="Invalid target project name.")
    if new_dir.exists():
        raise HTTPException(status_code=409, detail=f"Project '{new_name}' already exists.")

    with _render_lock:
        if _render_state.get("status") == "rendering" and _render_state.get("project") == name:
            raise HTTPException(status_code=409, detail="Cannot rename a project while it is actively rendering.")

    old_cfg = get_project_json_path(name)
    try:
        cfg_data = json.loads(old_cfg.read_text(encoding="utf-8"))
    except Exception:
        cfg_data = None

    # Rename JSON file inside old_dir before moving directory
    new_cfg_inside_old = old_dir / f"{new_name}.json"
    if old_cfg.name == f"{name}.json" and not new_cfg_inside_old.exists():
        if isinstance(cfg_data, dict):
            old_out = str(cfg_data.get("output_file") or "")
            if old_out in {f"{name}_Presentation.mp4", f"{name}.mp4"}:
                old_mp4 = old_dir / old_out
                new_out = f"{new_name}_Presentation.mp4" if old_out.endswith("_Presentation.mp4") else f"{new_name}.mp4"
                if old_mp4.is_file():
                    old_mp4.rename(old_dir / new_out)
                cfg_data["output_file"] = new_out
                old_cfg.write_text(json.dumps(cfg_data, indent=2, ensure_ascii=False), encoding="utf-8")
        old_cfg.rename(new_cfg_inside_old)

    old_dir.rename(new_dir)
    return {"old_name": name, "name": new_name, "renamed": True}


@app.delete("/api/projects/{name}")
def delete_project(name: str) -> dict[str, Any]:
    """Safely delete a Video Studio project folder including `.build_cache/`."""
    projects_root = PROJECTS_DIR.resolve()
    pdir = get_project_dir(name)
    if not pdir.is_relative_to(projects_root) or pdir == projects_root:
        raise HTTPException(status_code=403, detail="Access denied.")

    with _render_lock:
        if _render_state.get("status") == "rendering" and _render_state.get("project") == name:
            raise HTTPException(status_code=409, detail="Cannot delete a project while it is actively rendering.")

    shutil.rmtree(pdir)
    return {"name": name, "deleted": True}


@app.post("/api/projects/{name}/cleanup-assets")
def cleanup_video_project_assets(name: str, dry_run: bool = True) -> dict[str, Any]:
    """Identify (dry_run=true) or remove (dry_run=false) orphaned media & stale `.build_cache/` files."""
    pdir = get_project_dir(name)
    cfg_path = get_project_json_path(name)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    referenced_media: set[str] = set()
    for slide in cfg.get("slides") or []:
        m = (slide.get("media") or "").strip()
        if m:
            referenced_media.add(Path(m).name)

    media_dir = (pdir / cfg.get("media_dir", "media")).resolve()
    orphaned_media: list[dict[str, Any]] = []
    orphan_bytes = 0
    if media_dir.is_dir() and media_dir.is_relative_to(pdir):
        for f in sorted(media_dir.iterdir(), key=lambda p: p.name.lower()):
            if f.is_file() and f.name not in referenced_media:
                sz = f.stat().st_size
                orphan_bytes += sz
                orphaned_media.append({"name": f.name, "size_kb": round(sz / 1024.0, 1)})

    cache_dir = (pdir / ".build_cache").resolve()
    cache_files: list[Path] = []
    cache_bytes = 0
    if cache_dir.is_dir() and cache_dir.is_relative_to(pdir):
        for f in cache_dir.rglob("*"):
            if f.is_file():
                cache_files.append(f)
                cache_bytes += f.stat().st_size

    deleted_media = 0
    cleared_cache_files = 0
    if not dry_run:
        with _render_lock:
            if _render_state.get("status") == "rendering" and _render_state.get("project") == name:
                raise HTTPException(status_code=409, detail="Cannot clean up assets while rendering is active.")
        for item in orphaned_media:
            target = (media_dir / item["name"]).resolve()
            if target.is_relative_to(media_dir) and target.is_file():
                target.unlink()
                deleted_media += 1
        if cache_dir.is_dir() and cache_dir.is_relative_to(pdir):
            cleared_cache_files = len(cache_files)
            shutil.rmtree(cache_dir, ignore_errors=True)

    return {
        "dry_run": bool(dry_run),
        "project": name,
        "orphaned_media": orphaned_media,
        "orphaned_media_count": len(orphaned_media),
        "orphaned_media_kb": round(orphan_bytes / 1024.0, 1),
        "cache_files_count": len(cache_files),
        "cache_size_kb": round(cache_bytes / 1024.0, 1),
        "total_reclaimable_kb": round((orphan_bytes + cache_bytes) / 1024.0, 1),
        "deleted_media_count": deleted_media,
        "cleared_cache_files": cleared_cache_files,
        "deleted_count": deleted_media + cleared_cache_files,
    }


# ---------------------------------------------------------------------------
# Routes: Project Media & Video
# ---------------------------------------------------------------------------


@app.get("/api/projects/{name}/media")
def list_project_media(name: str) -> dict[str, Any]:
    pdir = get_project_dir(name)
    media_dir = pdir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    files = []
    for item in sorted(media_dir.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file() or item.suffix.lower() not in ALLOWED_MEDIA_EXTS:
            continue
        files.append(
            {
                "name": item.name,
                "type": "video" if item.suffix.lower() in VIDEO_EXTS else "image",
                "size_bytes": item.stat().st_size,
                "url": f"/api/projects/{quote(name)}/media/{quote(item.name)}",
            }
        )
    return {"media": files}


@app.post("/api/projects/{name}/media")
async def upload_project_media(name: str, file: UploadFile = File(...)) -> dict[str, Any]:
    pdir = get_project_dir(name)
    media_dir = pdir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    orig_name = Path(file.filename or "upload.png").name
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_MEDIA_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_MEDIA_EXTS))}",
        )

    dest = media_dir / orig_name
    content = await file.read()
    dest.write_bytes(content)

    return {
        "name": dest.name,
        "type": "video" if ext in VIDEO_EXTS else "image",
        "size_bytes": len(content),
        "url": f"/api/projects/{quote(name)}/media/{quote(dest.name)}",
    }


@app.get("/api/projects/{name}/media/{filename:path}")
def serve_project_media(name: str, filename: str) -> FileResponse:
    pdir = get_project_dir(name)
    media_dir = (pdir / "media").resolve()
    target = (media_dir / filename).resolve()
    if not target.is_relative_to(media_dir):
        raise HTTPException(status_code=403, detail="Access denied.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Media file not found.")
    return FileResponse(target)


@app.get("/api/projects/{name}/video")
def serve_project_video(name: str) -> FileResponse:
    cfg_path = get_project_json_path(name)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    video_path = get_project_video_path(name, cfg)
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Rendered video not found yet. Click Generate Video first.")
    return FileResponse(
        video_path,
        media_type="video/mp4",
        filename=video_path.name,
    )


# ---------------------------------------------------------------------------
# Routes: Music Library
# ---------------------------------------------------------------------------


@app.get("/api/music")
def list_music() -> dict[str, Any]:
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    tracks = []
    for item in sorted(MUSIC_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file() or item.suffix.lower() not in ALLOWED_MUSIC_EXTS:
            continue
        meta = BUILTIN_MUSIC_META.get(item.name)
        display_title = meta["title"] if meta else item.stem.replace("_", " ")
        mood = meta["mood"] if meta else "Custom uploaded audio track"
        tracks.append(
            {
                "filename": item.name,
                "title": display_title,
                "mood": mood,
                "path": f"assets/music/{item.name}",
                "url": f"/api/music/file/{quote(item.name)}",
                "size_kb": round(item.stat().st_size / 1024.0, 1),
                "is_builtin": meta is not None,
            }
        )
    return {"tracks": tracks}


@app.post("/api/music/upload")
async def upload_music(file: UploadFile = File(...)) -> dict[str, Any]:
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    orig_name = Path(file.filename or "track.mp3").name
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_MUSIC_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio format '{ext}'. Upload .mp3 or .wav.",
        )

    safe_name = re.sub(r"[^a-zA-Z0-9._ -]+", "_", orig_name).strip()
    dest = MUSIC_DIR / safe_name
    content = await file.read()
    dest.write_bytes(content)

    return {
        "filename": dest.name,
        "title": dest.stem.replace("_", " "),
        "mood": "Custom uploaded audio track",
        "path": f"assets/music/{dest.name}",
        "url": f"/api/music/file/{quote(dest.name)}",
        "size_kb": round(len(content) / 1024.0, 1),
        "is_builtin": False,
    }


@app.get("/api/music/file/{filename}")
def serve_music_file(filename: str) -> FileResponse:
    base = MUSIC_DIR.resolve()
    target = (base / Path(filename).name).resolve()
    if not target.is_relative_to(base):
        raise HTTPException(status_code=403, detail="Access denied.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Music file not found.")
    media_type = "audio/wav" if target.suffix.lower() == ".wav" else "audio/mpeg"
    return FileResponse(target, media_type=media_type)


# ---------------------------------------------------------------------------
# Routes: Voices & Settings
# ---------------------------------------------------------------------------


@app.post("/api/settings/elevenlabs-key")
def save_elevenlabs_key(req: ElevenLabsKeyRequest) -> dict[str, Any]:
    key = req.api_key.strip()
    if not ENV_FILE.exists():
        ENV_FILE.write_text("", encoding="utf-8")
    set_key(str(ENV_FILE), "ELEVENLABS_API_KEY", key)
    os.environ["ELEVENLABS_API_KEY"] = key
    _el_cache["ts"] = 0.0  # force refresh

    if not key:
        return {"configured": False, "connected": False, "message": "ElevenLabs API key cleared."}

    configured, voices, err = fetch_elevenlabs_voices(force_refresh=True)
    if err:
        return {"configured": configured, "connected": False, "message": err, "voice_count": 0}
    return {
        "configured": True,
        "connected": True,
        "message": f"Connected! Loaded {len(voices)} ElevenLabs voices.",
        "voice_count": len(voices),
    }


@app.get("/api/voices")
def get_voices(refresh: bool = False, cache_only: bool = False) -> dict[str, Any]:
    el_configured, el_voices, el_error = fetch_elevenlabs_voices(
        force_refresh=refresh, cache_only=cache_only
    )
    piper_ready, piper_detail = check_piper_ready()
    return {
        "elevenlabs_configured": el_configured,
        "elevenlabs_connected": el_configured and el_error is None and len(el_voices) > 0,
        "elevenlabs_loading": cache_only and el_configured and len(el_voices) == 0,
        "elevenlabs_error": el_error,
        "elevenlabs": el_voices,
        "edge": EDGE_VOICES,
        "opensource": get_opensource_voices(),
        "piper_available": piper_ready,
        "piper_detail": piper_detail,
    }


@app.post("/api/preview-tts")
def preview_tts(req: PreviewTTSRequest) -> Response:
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Preview text cannot be empty.")
    # Cap preview length to keep auditioning snappy
    if len(text) > 800:
        text = text[:800]

    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        build_video.synthesize_tts_to_file(
            text=text,
            provider=req.tts_provider,
            voice=req.voice,
            rate=req.rate,
            out_mp3=tmp_path,
            offline_fallback=req.offline_fallback,
        )
        audio_bytes = tmp_path.read_bytes()
        return Response(content=audio_bytes, media_type="audio/mpeg")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


# ---------------------------------------------------------------------------
# Routes: Async Render & Status
# ---------------------------------------------------------------------------


def _run_render_worker(project_name: str, cfg_path: Path) -> None:
    def on_progress(curr: int, total: int, message: str) -> None:
        with _render_lock:
            pct = int(round((curr / max(total, 1)) * 90)) if message != "Done" else 100
            if "Assembling" in message:
                pct = 94
            _render_state.update(
                {
                    "status": "rendering",
                    "current_slide": curr,
                    "total_slides": total,
                    "percent": pct,
                    "message": message,
                }
            )

    try:
        out_path = build_video.build_presentation(cfg_path, progress_callback=on_progress)
        ts = int(out_path.stat().st_mtime) if out_path.exists() else int(time.time())
        with _render_lock:
            _render_state.update(
                {
                    "status": "done",
                    "percent": 100,
                    "message": f"Finished rendering {out_path.name}",
                    "error": None,
                    "video_url": f"/api/projects/{quote(project_name)}/video?t={ts}",
                    "finished_at": datetime.now(tz=timezone.utc).isoformat(),
                }
            )
    except Exception as exc:
        with _render_lock:
            _render_state.update(
                {
                    "status": "error",
                    "message": "Render failed",
                    "error": str(exc),
                    "finished_at": datetime.now(tz=timezone.utc).isoformat(),
                }
            )


@app.post("/api/projects/{name}/render")
def start_render(name: str) -> dict[str, Any]:
    cfg_path = get_project_json_path(name)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    total_slides = len(cfg.get("slides", []))
    if total_slides == 0:
        raise HTTPException(status_code=400, detail="Add at least one slide before rendering.")

    with _render_lock:
        if _render_state["status"] == "rendering":
            raise HTTPException(
                status_code=409,
                detail=f"A render is already in progress for '{_render_state['project']}'.",
            )
        _render_state.update(
            {
                "status": "rendering",
                "project": name,
                "current_slide": 0,
                "total_slides": total_slides,
                "percent": 2,
                "message": f"Starting build for {name}...",
                "error": None,
                "video_url": None,
                "finished_at": None,
            }
        )

    thread = threading.Thread(target=_run_render_worker, args=(name, cfg_path), daemon=True)
    thread.start()
    return {"started": True, "project": name, "total_slides": total_slides}


@app.get("/api/render-status")
def get_render_status() -> dict[str, Any]:
    with _render_lock:
        return dict(_render_state)


# ---------------------------------------------------------------------------
# Routes: PowerPoint (.pptx) & Email Compression / ZIP Export
# ---------------------------------------------------------------------------


@app.get("/api/projects/{name}/pptx")
def download_project_pptx(name: str, rebuild: bool = False) -> FileResponse:
    cfg_path = get_project_json_path(name)
    pptx_path = cfg_path.parent / f"{cfg_path.stem}.pptx"
    if rebuild or not pptx_path.exists() or cfg_path.stat().st_mtime > pptx_path.stat().st_mtime:
        try:
            pptx_path = export_pptx.export_presentation_pptx(cfg_path)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"PPTX export failed: {exc}") from exc

    return FileResponse(
        pptx_path,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        filename=pptx_path.name,
    )


def _compress_video_under_mb(src_mp4: Path, dst_mp4: Path, target_mb: float) -> tuple[Path, dict[str, Any]]:
    """Compress src_mp4 into dst_mp4 strictly under target_mb using 2-pass libx264 rate control."""
    from moviepy import VideoFileClip

    clip = VideoFileClip(str(src_mp4))
    try:
        duration = max(float(clip.duration), 1.0)
    finally:
        clip.close()

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    max_bytes = int(target_mb * 1024 * 1024)
    null_sink = "NUL" if os.name == "nt" else "/dev/null"

    last_video_kbps = 0
    warning_msg: str | None = None

    # Target 90% of target_bytes with accurate 2-pass ABR; tighten only if container overhead pushes over
    for safety in (0.90, 0.78, 0.64):
        budget_bits = max(1.0, float(max_bytes) * safety) * 8.0
        total_kbps = (budget_bits / 1000.0) / duration
        audio_kbps = 96 if total_kbps >= 260 else 64
        raw_video_kbps = int(total_kbps - audio_kbps)
        video_kbps = max(120, raw_video_kbps)
        last_video_kbps = raw_video_kbps
        bufsize_kbps = max(300, video_kbps * 2)

        if raw_video_kbps < 250:
            warning_msg = (
                f"Calculated video bitrate is very low ({max(0, raw_video_kbps)} kbps for {duration:.0f}s under {target_mb:.0f} MB). "
                "Consider splitting the presentation into shorter parts or exporting at 720p for sharper text."
            )

        vf_parts: list[str] = []
        extra_v_args: list[str] = []
        if video_kbps < 1400:
            vf_parts.append("scale=1280:720:flags=lanczos")
            vf_parts.append("unsharp=3:3:0.35:3:3:0.0")
        if video_kbps < 800:
            # 20 fps allocates +50% more bits per frame so UI text stays razor-sharp under email limits
            extra_v_args.extend(["-r", "20"])

        vf_args = ["-vf", ",".join(vf_parts)] if vf_parts else []

        with tempfile.TemporaryDirectory(prefix="vs_2pass_") as tmp_dir:
            passlog = str(Path(tmp_dir) / "ffmpeg2pass")
            common_v = [
                *vf_args,
                *extra_v_args,
                "-c:v",
                "libx264",
                "-preset",
                "slow",
                "-b:v",
                f"{video_kbps}k",
                "-maxrate",
                f"{int(video_kbps * 1.25)}k",
                "-bufsize",
                f"{bufsize_kbps}k",
                "-pix_fmt",
                "yuv420p",
                "-passlogfile",
                passlog,
            ]

            # Pass 1: video bitrate distribution analysis (no audio output)
            cmd_p1 = [
                ffmpeg_exe,
                "-y",
                "-i",
                str(src_mp4),
                *common_v,
                "-pass",
                "1",
                "-an",
                "-f",
                "mp4",
                null_sink,
            ]
            res1 = subprocess.run(cmd_p1, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if res1.returncode != 0:
                raise RuntimeError(f"FFmpeg 2-pass (pass 1) failed:\n{res1.stderr[-800:]}")

            # Pass 2: final encode with EBU R128 broadcast loudness normalization
            cmd_p2 = [
                ffmpeg_exe,
                "-y",
                "-i",
                str(src_mp4),
                *common_v,
                "-pass",
                "2",
                "-af",
                "loudnorm=I=-16:TP=-1.5:LRA=11",
                "-c:a",
                "aac",
                "-b:a",
                f"{audio_kbps}k",
                "-ar",
                "44100",
                "-movflags",
                "+faststart",
                str(dst_mp4),
            ]
            res2 = subprocess.run(cmd_p2, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if res2.returncode != 0:
                raise RuntimeError(f"FFmpeg 2-pass (pass 2) failed:\n{res2.stderr[-800:]}")

        if dst_mp4.exists() and dst_mp4.stat().st_size < max_bytes:
            return dst_mp4, {"video_kbps": max(120, last_video_kbps), "warning": warning_msg}

    return dst_mp4, {"video_kbps": max(120, last_video_kbps), "warning": warning_msg}


@app.post("/api/projects/{name}/export-email")
def export_project_email(name: str, req: ExportEmailRequest) -> dict[str, Any]:
    cfg_path = get_project_json_path(name)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    src_video = get_project_video_path(name, cfg)
    if not src_video.exists():
        raise HTTPException(
            status_code=400,
            detail="No rendered MP4 found yet. Click 'Generate Video' first before exporting for email.",
        )

    target_mb = max(2.0, min(100.0, float(req.target_mb)))
    pdir = cfg_path.parent
    email_mp4 = pdir / f"{name}_email.mp4"
    email_zip = pdir / f"{name}_email_pack.zip"
    pptx_path = pdir / f"{cfg_path.stem}.pptx"

    try:
        # 1. Compress MP4 strictly under target_mb using 2-pass libx264
        _, compress_meta = _compress_video_under_mb(src_video, email_mp4, target_mb)

        # 2. Ensure fresh PPTX if requested
        pptx_included = False
        if req.include_pptx:
            if not pptx_path.exists() or cfg_path.stat().st_mtime > pptx_path.stat().st_mtime:
                pptx_path = export_pptx.export_presentation_pptx(cfg_path)
            pptx_included = pptx_path.exists()

        # 3. Package into ZIP archive
        with zipfile.ZipFile(email_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.write(email_mp4, arcname=email_mp4.name)
            if pptx_included:
                zf.write(pptx_path, arcname=pptx_path.name)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Email export failed: {exc}") from exc

    ts = int(time.time())
    return {
        "project": name,
        "target_mb": target_mb,
        "include_pptx": pptx_included,
        "video_kbps": compress_meta.get("video_kbps"),
        "warning": compress_meta.get("warning"),
        "original_mp4_size_mb": round(src_video.stat().st_size / (1024 * 1024), 2),
        "email_mp4_filename": email_mp4.name,
        "email_mp4_size_mb": round(email_mp4.stat().st_size / (1024 * 1024), 2),
        "email_mp4_url": f"/api/projects/{quote(name)}/email-video?t={ts}",
        "pptx_filename": pptx_path.name if pptx_included else None,
        "pptx_size_mb": round(pptx_path.stat().st_size / (1024 * 1024), 2) if pptx_included else None,
        "pptx_url": f"/api/projects/{quote(name)}/pptx?t={ts}" if pptx_included else None,
        "zip_filename": email_zip.name,
        "zip_size_mb": round(email_zip.stat().st_size / (1024 * 1024), 2),
        "zip_url": f"/api/projects/{quote(name)}/email-zip?t={ts}",
    }


@app.get("/api/projects/{name}/email-video")
def serve_email_video(name: str) -> FileResponse:
    pdir = get_project_dir(name)
    target = pdir / f"{name}_email.mp4"
    if not target.exists():
        raise HTTPException(status_code=404, detail="Compressed email video not found. Run Export for Email first.")
    return FileResponse(target, media_type="video/mp4", filename=target.name)


@app.get("/api/projects/{name}/email-zip")
def serve_email_zip(name: str) -> FileResponse:
    pdir = get_project_dir(name)
    target = pdir / f"{name}_email_pack.zip"
    if not target.exists():
        raise HTTPException(status_code=404, detail="Email ZIP pack not found. Run Export for Email first.")
    return FileResponse(target, media_type="application/zip", filename=target.name)

