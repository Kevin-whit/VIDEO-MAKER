"""Shared session storage and manifest management for Capture Studio.

All sessions live strictly inside `capture_studio/sessions/{session_name}/`:
  - screenshots/  (raw PNG + annotated PNG with numbered callout badges)
  - clips/        (recorded MP4/WebM + per-step trimmed clips)
  - session_manifest.json
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MODULE_DIR = Path(__file__).resolve().parent
SESSIONS_DIR = MODULE_DIR / "sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)


def sanitize_session_name(raw_name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw_name or "").strip()).strip("_")
    if not cleaned:
        cleaned = f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    return cleaned[:80]


def session_dir(session_name: str) -> Path:
    safe = sanitize_session_name(session_name)
    return SESSIONS_DIR / safe


def manifest_path(session_name: str) -> Path:
    return session_dir(session_name) / "session_manifest.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def create_or_load_session(session_name: str, target_url: str = "") -> dict[str, Any]:
    safe = sanitize_session_name(session_name)
    sdir = SESSIONS_DIR / safe
    (sdir / "screenshots").mkdir(parents=True, exist_ok=True)
    (sdir / "clips").mkdir(parents=True, exist_ok=True)

    mpath = sdir / "session_manifest.json"
    if mpath.exists():
        data = json.loads(mpath.read_text(encoding="utf-8"))
        if target_url:
            data["target_url"] = target_url
        data["updated_at"] = _utc_now()
        save_manifest(safe, data)
        return data

    now = _utc_now()
    data: dict[str, Any] = {
        "session_name": safe,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "created_at": now,
        "updated_at": now,
        "target_url": target_url,
        "steps": [],
        "recording": {
            "full_clip": "",
            "duration_sec": 0.0,
            "fps": 15,
            "markers": [],
        },
    }
    save_manifest(safe, data)
    return data


def load_manifest(session_name: str) -> dict[str, Any]:
    safe = sanitize_session_name(session_name)
    mpath = SESSIONS_DIR / safe / "session_manifest.json"
    if not mpath.exists():
        raise FileNotFoundError(f"Capture session '{safe}' not found.")
    return json.loads(mpath.read_text(encoding="utf-8"))


def save_manifest(session_name: str, data: dict[str, Any]) -> Path:
    safe = sanitize_session_name(session_name)
    sdir = SESSIONS_DIR / safe
    sdir.mkdir(parents=True, exist_ok=True)
    data["session_name"] = safe
    data["updated_at"] = _utc_now()
    mpath = sdir / "session_manifest.json"
    mpath.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return mpath


def add_screenshot_step(
    session_name: str,
    *,
    title: str,
    description: str,
    element_label: str,
    selector: str,
    bbox: list[float] | None,
    callout: dict[str, Any] | None,
    raw_rel: str,
    annotated_rel: str,
    start_sec: float | None = None,
    end_sec: float | None = None,
    blurred_regions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    manifest = load_manifest(session_name)
    steps = manifest.setdefault("steps", [])
    step_num = len(steps) + 1
    entry: dict[str, Any] = {
        "step_number": step_num,
        "title": title.strip() or f"Étape {step_num}",
        "description": description.strip() or (f"Cliquer sur « {element_label} »." if element_label else f"Action sur l'écran (étape {step_num})."),
        "element_label": element_label,
        "selector": selector,
        "bbox": bbox,
        "callout": callout,
        "blurred_regions": blurred_regions or [],
        "raw_screenshot": raw_rel.replace("\\", "/"),
        "annotated_screenshot": annotated_rel.replace("\\", "/"),
        "start_sec": start_sec,
        "end_sec": end_sec,
        "captured_at": _utc_now(),
    }
    if blurred_regions:
        existing = manifest.setdefault("blurred_regions", [])
        existing.extend(blurred_regions)
    steps.append(entry)
    save_manifest(session_name, manifest)
    return entry


def set_recording_result(
    session_name: str,
    *,
    full_clip_rel: str,
    duration_sec: float,
    fps: int,
    markers: list[dict[str, Any]],
) -> dict[str, Any]:
    manifest = load_manifest(session_name)
    manifest["recording"] = {
        "full_clip": full_clip_rel.replace("\\", "/"),
        "duration_sec": round(float(duration_sec), 3),
        "fps": int(fps),
        "markers": markers,
    }
    save_manifest(session_name, manifest)
    return manifest


def list_sessions() -> list[dict[str, Any]]:
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    sessions: list[dict[str, Any]] = []
    for item in sorted(SESSIONS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not item.is_dir():
            continue
        mpath = item / "session_manifest.json"
        if not mpath.exists():
            continue
        try:
            data = json.loads(mpath.read_text(encoding="utf-8"))
        except Exception:
            continue
        steps = data.get("steps") or []
        rec = data.get("recording") or {}
        markers = rec.get("markers") or []
        clip_count = (1 if rec.get("full_clip") else 0) + sum(1 for m in markers if m.get("clip_path"))
        sessions.append(
            {
                "session_name": data.get("session_name") or item.name,
                "date": data.get("date") or "",
                "created_at": data.get("created_at") or "",
                "updated_at": data.get("updated_at") or "",
                "target_url": data.get("target_url") or "",
                "screenshot_count": len(steps),
                "clip_count": clip_count,
                "duration_sec": rec.get("duration_sec") or 0.0,
                "has_video": bool(rec.get("full_clip")),
            }
        )
    return sessions


def delete_session(session_name: str) -> None:
    sdir = session_dir(session_name)
    if sdir.exists() and sdir.is_dir():
        shutil.rmtree(sdir, ignore_errors=True)
