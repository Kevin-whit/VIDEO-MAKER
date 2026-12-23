"""Self-contained FastAPI router for the isolated PDF Manual Generator module.

Uses ONLY Python stdlib + FastAPI (already installed in host app) and delegates
PDF generation to `pdf_manual_generator/.venv` so all PDF dependencies remain
strictly isolated inside `pdf_manual_generator/`.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from pdf_manual_generator import markdown_exporter, video_converter

MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parent
CAPTURE_SESSIONS_DIR = REPO_ROOT / "capture_studio" / "sessions"
PROJECTS_DIR = REPO_ROOT / "projects"
UI_DIR = MODULE_DIR / "ui"
ASSETS_DIR = MODULE_DIR / "assets"
SAMPLES_DIR = MODULE_DIR / "samples"
UPLOADS_DIR = MODULE_DIR / "uploads"
DRAFTS_DIR = MODULE_DIR / "drafts"
OUTPUT_DIR = MODULE_DIR / "output"
EXAMPLE_CONFIG = MODULE_DIR / "manual_config.example.json"

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
ALLOWED_FOLDERS = {
    "assets": ASSETS_DIR,
    "samples": SAMPLES_DIR,
    "uploads": UPLOADS_DIR,
}

for _d in (UI_DIR, ASSETS_DIR, SAMPLES_DIR, UPLOADS_DIR, DRAFTS_DIR, OUTPUT_DIR):
    _d.mkdir(parents=True, exist_ok=True)

router = APIRouter(tags=["pdf-manual"])


def _isolated_python() -> str:
    """Prefer pdf_manual_generator's own isolated .venv Python executable."""
    win_venv = MODULE_DIR / ".venv" / "Scripts" / "python.exe"
    if win_venv.exists():
        return str(win_venv)
    posix_venv = MODULE_DIR / ".venv" / "bin" / "python"
    if posix_venv.exists():
        return str(posix_venv)
    return sys.executable


def _safe_filename(name: str, fallback: str = "image.png") -> str:
    base = Path(name or fallback).name
    cleaned = re.sub(r"[^a-zA-Z0-9._ -]+", "_", base).strip()
    return cleaned or fallback


def _image_url(rel_path: str) -> str:
    parts = Path(rel_path).parts
    if len(parts) >= 2 and parts[0] in ALLOWED_FOLDERS:
        folder = parts[0]
        fname = "/".join(parts[1:])
        return f"/api/pdf-manual/file/{folder}/{quote(fname)}"
    return ""


# ---------------------------------------------------------------------------
# UI Entry Route
# ---------------------------------------------------------------------------


@router.get("/pdf-manual", response_class=HTMLResponse)
def serve_pdf_manual_ui() -> FileResponse:
    index_file = UI_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="pdf_manual_generator/ui/index.html not found.")
    return FileResponse(index_file)


# ---------------------------------------------------------------------------
# Config, Assets & Upload Routes
# ---------------------------------------------------------------------------


@router.get("/api/pdf-manual/example-config")
def get_example_config() -> dict[str, Any]:
    if not EXAMPLE_CONFIG.exists():
        raise HTTPException(status_code=404, detail="manual_config.example.json not found.")
    return json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))


@router.get("/api/pdf-manual/images")
def list_available_images() -> dict[str, Any]:
    images: list[dict[str, Any]] = []
    for folder_name, folder_path in (("uploads", UPLOADS_DIR), ("samples", SAMPLES_DIR)):
        if not folder_path.exists():
            continue
        for item in sorted(folder_path.iterdir(), key=lambda p: p.name.lower()):
            if not item.is_file() or item.suffix.lower() not in ALLOWED_IMAGE_EXTS:
                continue
            rel = f"{folder_name}/{item.name}"
            images.append(
                {
                    "name": item.name,
                    "folder": folder_name,
                    "path": rel,
                    "url": _image_url(rel),
                    "size_kb": round(item.stat().st_size / 1024.0, 1),
                }
            )
    return {"images": images}


@router.post("/api/pdf-manual/upload-screenshot")
async def upload_screenshot(file: UploadFile = File(...)) -> dict[str, Any]:
    safe_name = _safe_filename(file.filename or "screenshot.png")
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported image type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_IMAGE_EXTS))}",
        )
    dest = UPLOADS_DIR / safe_name
    content = await file.read()
    dest.write_bytes(content)
    rel = f"uploads/{dest.name}"
    return {
        "name": dest.name,
        "path": rel,
        "url": f"{_image_url(rel)}?t={int(time.time())}",
        "size_kb": round(len(content) / 1024.0, 1),
    }


@router.post("/api/pdf-manual/upload-logo")
async def upload_pad_logo(file: UploadFile = File(...)) -> dict[str, Any]:
    safe_name = _safe_filename(file.filename or "pad_logo.png")
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail="Upload a PNG, JPG, WEBP, or SVG logo.")
    dest = ASSETS_DIR / "pad_logo.png" if ext == ".png" else ASSETS_DIR / f"pad_logo{ext}"
    content = await file.read()
    dest.write_bytes(content)
    rel = f"assets/{dest.name}"
    return {
        "path": rel,
        "url": f"{_image_url(rel)}?t={int(time.time())}",
    }


@router.get("/api/pdf-manual/file/{folder}/{filename:path}")
def serve_module_file(folder: str, filename: str) -> FileResponse:
    base = ALLOWED_FOLDERS.get(folder)
    if base is None:
        raise HTTPException(status_code=404, detail="Unknown asset folder.")
    base_resolved = base.resolve()
    target = (base_resolved / filename).resolve()
    if not target.is_relative_to(base_resolved):
        raise HTTPException(status_code=403, detail="Access denied.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Asset file not found.")
    return FileResponse(target)


# ---------------------------------------------------------------------------
# PDF Generation & Download Routes
# ---------------------------------------------------------------------------


@router.post("/api/pdf-manual/generate")
def generate_pdf_manual(config: dict[str, Any]) -> dict[str, Any]:
    app_name = str(config.get("app_name") or "Application").strip()
    if not app_name:
        raise HTTPException(status_code=400, detail="app_name is required.")

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", app_name).strip("_") or "Manuel"
    out_filename = f"Manuel_Utilisateur_{slug}.pdf"
    out_pdf = (OUTPUT_DIR / out_filename).resolve()

    # Write incoming config into a temp JSON inside MODULE_DIR so relative paths resolve cleanly
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".json",
        prefix="_ui_config_",
        dir=str(MODULE_DIR),
        delete=False,
        encoding="utf-8",
    ) as tmp:
        json.dump(config, tmp, indent=2, ensure_ascii=False)
        tmp_cfg_path = Path(tmp.name)

    try:
        py_exe = _isolated_python()
        cmd = [
            py_exe,
            "-m",
            "pdf_manual_generator.generate",
            "--config",
            str(tmp_cfg_path),
            "--output",
            str(out_pdf),
        ]
        res = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=120,
        )
        if res.returncode != 0:
            err_detail = (res.stderr or res.stdout or "Unknown PDF generation error").strip()
            raise HTTPException(status_code=500, detail=err_detail[-1200:])

        if not out_pdf.exists():
            raise HTTPException(status_code=500, detail="PDF file was not created.")

        # Extract page count from stdout ("... (11 pages, 496.3 KB)")
        pages = None
        m = re.search(r"\((\d+)\s+pages", res.stdout or "")
        if m:
            pages = int(m.group(1))

        ts = int(time.time())
        return {
            "filename": out_filename,
            "pages": pages,
            "size_kb": round(out_pdf.stat().st_size / 1024.0, 1),
            "preview_url": f"/api/pdf-manual/output/{quote(out_filename)}?t={ts}",
            "download_url": f"/api/pdf-manual/output/{quote(out_filename)}?download=1&t={ts}",
        }
    finally:
        if tmp_cfg_path.exists():
            tmp_cfg_path.unlink()


@router.get("/api/pdf-manual/output/{filename}")
def serve_generated_pdf(filename: str, download: int = 0) -> FileResponse:
    base = OUTPUT_DIR.resolve()
    target = (base / Path(filename).name).resolve()
    if not target.is_relative_to(base):
        raise HTTPException(status_code=403, detail="Access denied.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Generated file not found.")
    is_zip = target.suffix.lower() == ".zip"
    media_type = "application/zip" if is_zip else "application/pdf"
    if download or is_zip:
        return FileResponse(target, media_type=media_type, filename=target.name)
    return FileResponse(
        target,
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{target.name}"'},
    )


@router.post("/api/pdf-manual/export-markdown")
def export_manual_markdown(config: dict[str, Any]) -> dict[str, Any]:
    """Export the current PAD manual config into a Wiki.js-ready Markdown + images `.zip`."""
    app_name = str(config.get("app_name") or "Application").strip()
    if not app_name:
        raise HTTPException(status_code=400, detail="app_name is required.")
    try:
        res = markdown_exporter.export_manual_markdown_zip(
            config,
            module_dir=MODULE_DIR,
            output_dir=OUTPUT_DIR,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Markdown export failed: {exc}") from exc

    ts = int(time.time())
    fname = res["filename"]
    return {
        "filename": fname,
        "size_kb": res["size_kb"],
        "images_count": res["images_count"],
        "figures_count": res["figures_count"],
        "download_url": f"/api/pdf-manual/output/{quote(fname)}?download=1&t={ts}",
    }


def _collect_referenced_upload_names(obj: Any, found: set[str]) -> None:
    if isinstance(obj, str):
        norm = obj.replace("\\", "/").strip()
        if norm.startswith("uploads/"):
            found.add(Path(norm).name)
        elif "/api/pdf-manual/file/uploads/" in norm:
            found.add(Path(norm.split("?")[0]).name)
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_referenced_upload_names(v, found)
    elif isinstance(obj, list):
        for item in obj:
            _collect_referenced_upload_names(item, found)


@router.post("/api/pdf-manual/cleanup-assets")
def cleanup_pdf_manual_assets(
    dry_run: bool = True,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Identify (dry_run=true) or remove (dry_run=false) unreferenced images in `uploads/`.

    Always inspects all saved `drafts/*.json` files plus optional `active_config` in the
    request body so active work is never deleted.
    """
    uploads_root = UPLOADS_DIR.resolve()
    uploads_root.mkdir(parents=True, exist_ok=True)
    DRAFTS_DIR.mkdir(parents=True, exist_ok=True)

    referenced: set[str] = set()
    for draft_file in DRAFTS_DIR.glob("*.json"):
        try:
            data = json.loads(draft_file.read_text(encoding="utf-8"))
            _collect_referenced_upload_names(data, referenced)
        except Exception:
            continue

    if isinstance(payload, dict) and payload.get("active_config"):
        _collect_referenced_upload_names(payload["active_config"], referenced)

    orphaned: list[dict[str, Any]] = []
    total_bytes = 0
    for f in sorted(uploads_root.iterdir(), key=lambda p: p.name.lower()):
        if not f.is_file():
            continue
        if f.name not in referenced:
            sz = f.stat().st_size
            total_bytes += sz
            orphaned.append({"name": f.name, "path": f"uploads/{f.name}", "size_kb": round(sz / 1024.0, 1)})

    deleted_count = 0
    if not dry_run:
        for item in orphaned:
            target = (uploads_root / item["name"]).resolve()
            if target.is_relative_to(uploads_root) and target.is_file():
                target.unlink()
                deleted_count += 1

    return {
        "dry_run": bool(dry_run),
        "referenced_count": len(referenced),
        "orphaned_files": orphaned,
        "count": len(orphaned),
        "total_kb": round(total_bytes / 1024.0, 1),
        "deleted_count": deleted_count,
    }


# ---------------------------------------------------------------------------
# Capture Studio Picker Integration (Read-Only Manifest + Annotated Import)
# ---------------------------------------------------------------------------


class ImportCaptureManualRequest(BaseModel):
    session_name: str
    step_numbers: list[int] | None = None
    module_name: str = ""
    actor: str = "Utilisateur habilité"


@router.get("/api/pdf-manual/capture-sessions")
def list_capture_sessions_for_manual() -> dict[str, Any]:
    """Read shared `capture_studio/sessions/*/session_manifest.json` files."""
    if not CAPTURE_SESSIONS_DIR.exists():
        return {"sessions": []}

    sessions: list[dict[str, Any]] = []
    for item in sorted(CAPTURE_SESSIONS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not item.is_dir():
            continue
        mpath = item / "session_manifest.json"
        if not mpath.exists():
            continue
        try:
            data = json.loads(mpath.read_text(encoding="utf-8"))
        except Exception:
            continue
        sname = data.get("session_name") or item.name
        steps_out = []
        for st in data.get("steps") or []:
            ann_rel = st.get("annotated_screenshot") or st.get("raw_screenshot") or ""
            steps_out.append(
                {
                    "step_number": st.get("step_number"),
                    "title": st.get("title") or "",
                    "description": st.get("description") or "",
                    "element_label": st.get("element_label") or "",
                    "annotated_screenshot": ann_rel,
                    "annotated_url": (
                        f"/api/capture/sessions/{quote(sname)}/file/{'/'.join(quote(p) for p in ann_rel.replace(chr(92), '/').split('/') if p)}"
                        if ann_rel
                        else ""
                    ),
                }
            )
        sessions.append(
            {
                "session_name": sname,
                "date": data.get("date") or "",
                "target_url": data.get("target_url") or "",
                "steps": steps_out,
            }
        )
    return {"sessions": sessions}


@router.post("/api/pdf-manual/import-capture-session")
def import_capture_session_for_manual(req: ImportCaptureManualRequest) -> dict[str, Any]:
    """Copy selected annotated screenshots from Capture Studio into `pdf_manual_generator/uploads/`
    and return a ready-to-insert Module + Actions block (PAD-only branding preserved)."""
    safe_sess = re.sub(r"[^a-zA-Z0-9_-]+", "_", (req.session_name or "").strip()).strip("_")
    sdir = (CAPTURE_SESSIONS_DIR / safe_sess).resolve()
    mpath = sdir / "session_manifest.json"
    if not safe_sess or not mpath.exists():
        raise HTTPException(status_code=404, detail=f"Capture session '{req.session_name}' not found.")

    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    all_steps = manifest.get("steps") or []
    wanted = set(req.step_numbers) if req.step_numbers else None

    selected = [
        st for st in all_steps
        if wanted is None or st.get("step_number") in wanted
    ]
    if not selected:
        raise HTTPException(status_code=400, detail="No matching screenshots selected from capture session.")

    actions: list[dict[str, Any]] = []
    copied_paths: list[str] = []

    for idx, st in enumerate(selected, start=1):
        rel_img = st.get("annotated_screenshot") or st.get("raw_screenshot") or ""
        if not rel_img:
            continue
        src = (sdir / rel_img).resolve()
        if not src.is_relative_to(sdir) or not src.is_file():
            continue

        dest_name = _safe_filename(f"cs_{safe_sess}_{src.name}")
        dest = UPLOADS_DIR / dest_name
        shutil.copy2(src, dest)
        rel_upload = f"uploads/{dest_name}"
        copied_paths.append(rel_upload)

        step_title = (st.get("title") or "").strip() or f"Action {idx}"
        step_desc = (st.get("description") or "").strip() or f"Exécuter l'étape « {step_title} »."
        actions.append(
            {
                "title": step_title,
                "actor": (req.actor or "Utilisateur habilité").strip(),
                "prerequisites": "Ø",
                "steps": [step_desc],
                "screenshots": [
                    {
                        "path": rel_upload,
                        "caption": step_title,
                        "callouts": [],
                    }
                ],
                "final_result": f"L'action « {step_title} » est effectuée avec succès.",
            }
        )

    mod_name = (req.module_name or "").strip() or f"Parcours capturé — {manifest.get('session_name', safe_sess)}"
    module_obj = {
        "name": mod_name,
        "context": f"Actions importées depuis la session Capture Studio « {safe_sess} » ({manifest.get('target_url') or 'application web'}).",
        "actors": [(req.actor or "Utilisateur habilité").strip()],
        "workflow_steps": [a["title"] for a in actions],
        "actions": actions,
    }
    return {
        "session_name": safe_sess,
        "logo_path": "assets/pad_logo.png",
        "copied_paths": copied_paths,
        "module": module_obj,
    }


# ---------------------------------------------------------------------------
# Draft Persistence & Video-to-Manual Conversion Routes
# ---------------------------------------------------------------------------


class ConvertFromVideoRequest(BaseModel):
    project_name: str
    draft_id: str = ""


class ExtractVideoFrameRequest(BaseModel):
    project_name: str
    media_name: str
    timestamp_sec: float = 0.5


def _safe_draft_id(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw or "").strip()).strip("_")
    return cleaned or f"manual_draft_{int(time.time())}"


@router.get("/api/pdf-manual/drafts")
def list_manual_drafts() -> dict[str, Any]:
    DRAFTS_DIR.mkdir(parents=True, exist_ok=True)
    drafts: list[dict[str, Any]] = []
    for p in sorted(DRAFTS_DIR.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        drafts.append(
            {
                "draft_id": p.stem,
                "app_name": data.get("app_name") or p.stem,
                "version": data.get("version") or "1.0",
                "source_video_project": data.get("source_video_project") or "",
                "modules_count": len(data.get("modules") or []),
                "updated_at": int(p.stat().st_mtime),
            }
        )
    return {"drafts": drafts}


@router.get("/api/pdf-manual/drafts/{draft_id}")
def get_manual_draft(draft_id: str) -> dict[str, Any]:
    safe_id = _safe_draft_id(draft_id)
    drafts_root = DRAFTS_DIR.resolve()
    target = (drafts_root / f"{safe_id}.json").resolve()
    if not target.is_relative_to(drafts_root):
        raise HTTPException(status_code=403, detail="Access denied.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Draft '{safe_id}' not found.")
    return {
        "draft_id": safe_id,
        "config": json.loads(target.read_text(encoding="utf-8")),
    }


@router.put("/api/pdf-manual/drafts/{draft_id}")
def save_manual_draft(draft_id: str, config: dict[str, Any]) -> dict[str, Any]:
    safe_id = _safe_draft_id(draft_id)
    if not config.get("logo_path"):
        config["logo_path"] = "assets/pad_logo.png"
    drafts_root = DRAFTS_DIR.resolve()
    target = (drafts_root / f"{safe_id}.json").resolve()
    if not target.is_relative_to(drafts_root):
        raise HTTPException(status_code=403, detail="Invalid draft_id.")
    target.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "draft_id": safe_id,
        "path": f"drafts/{safe_id}.json",
        "saved": True,
    }


@router.delete("/api/pdf-manual/drafts/{draft_id}")
def delete_manual_draft(draft_id: str) -> dict[str, Any]:
    safe_id = _safe_draft_id(draft_id)
    drafts_root = DRAFTS_DIR.resolve()
    target = (drafts_root / f"{safe_id}.json").resolve()
    if target.is_relative_to(drafts_root) and target.is_file():
        target.unlink()
    return {"draft_id": safe_id, "deleted": True}


@router.get("/api/pdf-manual/video-projects")
def list_video_projects_for_manual() -> dict[str, Any]:
    if not PROJECTS_DIR.exists():
        return {"projects": []}
    projects: list[dict[str, Any]] = []
    for item in sorted(PROJECTS_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_dir():
            continue
        cfg = item / f"{item.name}.json"
        if not cfg.is_file():
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except Exception:
            continue
        projects.append(
            {
                "name": item.name,
                "slides_count": len(data.get("slides") or []),
            }
        )
    return {"projects": projects}


@router.get("/api/pdf-manual/video-projects/{project_name}/clips")
def list_video_project_clips(project_name: str) -> dict[str, Any]:
    safe_proj = _safe_draft_id(project_name)
    media_dir = (PROJECTS_DIR / safe_proj / "media").resolve()
    if not media_dir.is_dir():
        return {"project_name": safe_proj, "clips": []}
    clips: list[dict[str, Any]] = []
    for f in sorted(media_dir.iterdir(), key=lambda p: p.name.lower()):
        if f.is_file() and f.suffix.lower() in video_converter.VIDEO_EXTS:
            try:
                dur = video_converter.probe_video_duration(f)
            except Exception:
                dur = 0.0
            clips.append(
                {
                    "name": f.name,
                    "duration_sec": dur,
                    "url": f"/api/pdf-manual/video-projects/{quote(safe_proj)}/media/{quote(f.name)}",
                }
            )
    return {"project_name": safe_proj, "clips": clips}


@router.get("/api/pdf-manual/video-projects/{project_name}/media/{filename:path}")
def serve_video_project_clip(project_name: str, filename: str) -> FileResponse:
    safe_proj = _safe_draft_id(project_name)
    media_dir = (PROJECTS_DIR / safe_proj / "media").resolve()
    target = (media_dir / Path(filename).name).resolve()
    if not target.is_relative_to(media_dir):
        raise HTTPException(status_code=403, detail="Access denied.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Video clip not found.")
    return FileResponse(target)


@router.post("/api/pdf-manual/convert-from-video")
def convert_video_project_to_manual(req: ConvertFromVideoRequest) -> dict[str, Any]:
    """Convert an existing Video Studio project into an editable draft manual_config.json."""
    try:
        config = video_converter.convert_video_project_to_manual_config(
            project_name=req.project_name,
            projects_dir=PROJECTS_DIR,
            uploads_dir=UPLOADS_DIR,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Video conversion failed: {exc}") from exc

    draft_id = _safe_draft_id(req.draft_id or f"{req.project_name}_manual")
    draft_path = DRAFTS_DIR / f"{draft_id}.json"
    draft_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "draft_id": draft_id,
        "draft_path": f"drafts/{draft_id}.json",
        "editor_url": f"/pdf-manual?draft={quote(draft_id)}",
        "config": config,
    }


@router.post("/api/pdf-manual/extract-video-frame")
def extract_frame_from_video_clip(req: ExtractVideoFrameRequest) -> dict[str, Any]:
    """Extract a crisp PNG frame at `timestamp_sec` from a Video Studio project clip."""
    try:
        result = video_converter.extract_video_frame(
            projects_dir=PROJECTS_DIR,
            project_name=req.project_name,
            media_name=req.media_name,
            timestamp_sec=req.timestamp_sec,
            uploads_dir=UPLOADS_DIR,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Frame extraction failed: {exc}") from exc

    result["url"] = f"{_image_url(result['path'])}?t={int(time.time())}"
    return result
