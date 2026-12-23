"""Self-contained FastAPI router for the Interactive Capture Studio module.

Lives strictly inside `capture_studio/` and exposes:
  - `/capture-studio` UI
  - `/api/capture/*` interactive browser launch, hover capture, video recording,
    session listing, asset serving, and non-breaking Video Generator import.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from capture_studio import session_manager
from capture_studio.browser_controller import controller

MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parent
UI_DIR = MODULE_DIR / "ui"
PROJECTS_DIR = REPO_ROOT / "projects"

router = APIRouter(tags=["capture-studio"])


class OpenAppRequest(BaseModel):
    session_name: str
    target_url: str
    hover_enabled: bool = True
    click_to_capture: bool = False
    full_page: bool = True
    headless: bool = False


class HoverModeRequest(BaseModel):
    enabled: bool | None = None
    click_to_capture: bool | None = None
    full_page: bool | None = None
    blur_mode: bool | None = None


class CaptureStepRequest(BaseModel):
    title: str = ""
    description: str = ""


class MarkStepRequest(BaseModel):
    title: str = ""
    description: str = ""


class ImportVideoItem(BaseModel):
    type: str  # "screenshot" | "clip"
    path: str
    title: str = ""
    description: str = ""
    start_sec: float | None = None
    end_sec: float | None = None


class ImportIntoVideoRequest(BaseModel):
    session_name: str
    project_name: str
    items: list[ImportVideoItem]


def _asset_url(session_name: str, rel_path: str) -> str:
    if not rel_path:
        return ""
    safe_sess = quote(session_name)
    parts = [quote(p) for p in rel_path.replace("\\", "/").split("/") if p]
    return f"/api/capture/sessions/{safe_sess}/file/{'/'.join(parts)}"


def _enrich_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    sname = manifest["session_name"]
    enriched = dict(manifest)
    steps_out = []
    for st in manifest.get("steps") or []:
        s = dict(st)
        s["raw_url"] = _asset_url(sname, s.get("raw_screenshot", ""))
        s["annotated_url"] = _asset_url(sname, s.get("annotated_screenshot", ""))
        steps_out.append(s)
    enriched["steps"] = steps_out

    rec = dict(manifest.get("recording") or {})
    rec["full_clip_url"] = _asset_url(sname, rec.get("full_clip", ""))
    markers_out = []
    for mk in rec.get("markers") or []:
        m = dict(mk)
        m["clip_url"] = _asset_url(sname, m.get("clip_path", ""))
        markers_out.append(m)
    rec["markers"] = markers_out
    enriched["recording"] = rec
    return enriched


# ---------------------------------------------------------------------------
# UI Entry Route
# ---------------------------------------------------------------------------


@router.get("/capture-studio", response_class=HTMLResponse)
def serve_capture_studio_ui() -> FileResponse:
    index_file = UI_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="capture_studio/ui/index.html not found.")
    return FileResponse(index_file)


# ---------------------------------------------------------------------------
# Interactive Browser & Recording Controls
# ---------------------------------------------------------------------------


@router.get("/api/capture/status")
def get_capture_status() -> dict[str, Any]:
    return controller.status()


@router.post("/api/capture/open")
def open_capture_target(req: OpenAppRequest) -> dict[str, Any]:
    try:
        status = controller.open_url(
            session_name=req.session_name,
            target_url=req.target_url,
            hover_enabled=req.hover_enabled,
            click_to_capture=req.click_to_capture,
            full_page=req.full_page,
            headless=req.headless,
        )
        manifest = _enrich_manifest(session_manager.load_manifest(status["session_name"]))
        return {"status": status, "session": manifest}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/capture/hover-mode")
def update_hover_mode(req: HoverModeRequest) -> dict[str, Any]:
    return controller.set_hover_mode(
        enabled=req.enabled,
        click_to_capture=req.click_to_capture,
        full_page=req.full_page,
        blur_mode=req.blur_mode,
    )


@router.post("/api/capture/blur/clear")
def clear_privacy_blurs() -> dict[str, Any]:
    return controller.clear_blurs()


@router.post("/api/capture/capture-step")
def capture_current_step(req: CaptureStepRequest) -> dict[str, Any]:
    try:
        step = controller.capture_step(title=req.title, description=req.description)
        sname = controller.session_name
        step["raw_url"] = _asset_url(sname, step.get("raw_screenshot", ""))
        step["annotated_url"] = _asset_url(sname, step.get("annotated_screenshot", ""))
        return {"step": step, "status": controller.status()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/capture/record/start")
def start_video_recording() -> dict[str, Any]:
    try:
        return controller.start_recording()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/capture/record/pause")
def pause_video_recording() -> dict[str, Any]:
    return controller.pause_recording()


@router.post("/api/capture/record/resume")
def resume_video_recording() -> dict[str, Any]:
    return controller.resume_recording()


@router.post("/api/capture/record/mark-step")
def mark_recording_step(req: MarkStepRequest) -> dict[str, Any]:
    try:
        marker = controller.mark_step(title=req.title, description=req.description)
        return {"marker": marker, "status": controller.status()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/capture/record/stop")
def stop_video_recording() -> dict[str, Any]:
    try:
        rec = controller.stop_recording()
        manifest = _enrich_manifest(session_manager.load_manifest(controller.session_name))
        return {"recording": manifest["recording"], "session": manifest, "status": controller.status()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/capture/close")
def close_capture_browser() -> dict[str, Any]:
    controller.close()
    return controller.status()


# ---------------------------------------------------------------------------
# Shared Sessions Listing, Manifest & Media Serving
# ---------------------------------------------------------------------------


@router.get("/api/capture/sessions")
def list_capture_sessions() -> dict[str, Any]:
    return {"sessions": session_manager.list_sessions()}


@router.get("/api/capture/sessions/{session_name}")
def get_capture_session(session_name: str) -> dict[str, Any]:
    try:
        manifest = session_manager.load_manifest(session_name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _enrich_manifest(manifest)


@router.get("/api/capture/sessions/{session_name}/file/{subpath:path}")
def serve_capture_session_file(session_name: str, subpath: str) -> FileResponse:
    base = session_manager.session_dir(session_name).resolve()
    target = (base / subpath).resolve()
    if not target.is_relative_to(base):
        raise HTTPException(status_code=403, detail="Access denied.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Capture session asset not found.")
    return FileResponse(target)


# ---------------------------------------------------------------------------
# Non-Breaking Bridge: Import Capture Studio Media into a Video Project
# ---------------------------------------------------------------------------


@router.post("/api/capture/import-into-video-project")
def import_into_video_project(req: ImportIntoVideoRequest) -> dict[str, Any]:
    """Copy selected Capture Studio screenshots/clips into projects/{project_name}/media/
    and return ready-to-append Video Studio slide objects without touching existing routes."""
    safe_project = re.sub(r"[^a-zA-Z0-9_-]+", "_", (req.project_name or "").strip()).strip("_")
    projects_root = PROJECTS_DIR.resolve()
    proj_dir = (projects_root / safe_project).resolve()
    if not safe_project or not proj_dir.is_relative_to(projects_root) or not proj_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Video project '{req.project_name}' not found.")

    try:
        manifest = session_manager.load_manifest(req.session_name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    sdir = session_manager.session_dir(manifest["session_name"]).resolve()
    media_dir = proj_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    imported_slides: list[dict[str, Any]] = []
    copied_files: list[str] = []

    for idx, item in enumerate(req.items, start=1):
        src = (sdir / item.path).resolve()
        if not src.is_relative_to(sdir):
            raise HTTPException(status_code=403, detail=f"Invalid capture asset path: {item.path}")
        if not src.is_file():
            raise HTTPException(status_code=404, detail=f"Capture asset not found: {item.path}")

        dest_name = f"cs_{manifest['session_name']}_{src.name}"
        dest_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", dest_name)
        dest = media_dir / dest_name
        shutil.copy2(src, dest)
        copied_files.append(dest_name)

        slide_obj: dict[str, Any] = {
            "title": (item.title or "").strip() or f"Capture {idx}",
            "media": dest_name,
            "script": (item.description or "").strip()
            or f"Présentation de l'étape : {(item.title or dest_name).strip()}.",
            "footer_link": "",
        }
        if item.type == "clip":
            slide_obj["video_fit"] = "freeze_end"
            if item.start_sec is not None:
                slide_obj["capture_start_sec"] = item.start_sec
            if item.end_sec is not None:
                slide_obj["capture_end_sec"] = item.end_sec

        imported_slides.append(slide_obj)

    return {
        "session_name": manifest["session_name"],
        "project_name": safe_project,
        "copied_files": copied_files,
        "slides": imported_slides,
    }
