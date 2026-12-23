"""Convert a Video Studio project into an editable PAD PDF Manual draft.

Lives strictly inside `pdf_manual_generator/` so the Video Generator pipeline
remains untouched. Reads `projects/{project_name}/{project_name}.json` and its
media assets, copies screenshots into `pdf_manual_generator/uploads/`, extracts
representative PNG frames from video clips via FFmpeg, and outputs a clean
`manual_config.json` draft enforcing PAD-only branding (`assets/pad_logo.png`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}


def find_ffmpeg() -> str:
    """Locate FFmpeg binary via imageio_ffmpeg (if installed in host env) or PATH."""
    env_bin = os.environ.get("FFMPEG_BINARY") or os.environ.get("FFMPEG_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    which = shutil.which("ffmpeg")
    if which:
        return which
    raise RuntimeError("FFmpeg binary not found. Install ffmpeg or run inside the studio .venv.")


def probe_video_duration(video_path: Path) -> float:
    """Return video duration in seconds using FFmpeg stderr metadata."""
    ffmpeg_exe = find_ffmpeg()
    res = subprocess.run(
        [ffmpeg_exe, "-i", str(video_path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
    if not m:
        return 0.0
    hrs, mins, secs = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return round(hrs * 3600 + mins * 60 + secs, 3)


def _safe_slug(name: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", (name or "").strip()).strip("_")
    return cleaned or fallback


def extract_video_frame(
    *,
    projects_dir: Path,
    project_name: str,
    media_name: str,
    timestamp_sec: float,
    uploads_dir: Path,
) -> dict[str, Any]:
    """Extract a single PNG frame from `projects/{project_name}/media/{media_name}` at `timestamp_sec`."""
    safe_proj = _safe_slug(project_name)
    media_dir = (projects_dir / safe_proj / "media").resolve()
    src = (media_dir / Path(media_name).name).resolve()
    if not src.is_relative_to(media_dir) or not src.is_file():
        raise FileNotFoundError(f"Video clip not found: {project_name}/media/{media_name}")

    duration = probe_video_duration(src)
    ts = max(0.0, float(timestamp_sec))
    if duration > 0.15:
        ts = min(ts, max(0.0, duration - 0.1))

    uploads_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_slug(src.stem, "clip")
    ms = int(round(ts * 1000))
    out_name = f"vf_{safe_proj}_{stem}_t{ms}.png"
    out_path = uploads_dir / out_name

    ffmpeg_exe = find_ffmpeg()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-ss",
        f"{ts:.3f}",
        "-i",
        str(src),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)

    if not out_path.exists() or out_path.stat().st_size == 0:
        # Fallback to frame 0 if timestamp seek landed past EOF
        cmd[3] = "0.000"
        ts = 0.0
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)

    if not out_path.exists():
        raise RuntimeError(f"Failed to extract video frame from {media_name}")

    return {
        "name": out_name,
        "path": f"uploads/{out_name}",
        "timestamp_sec": round(ts, 2),
        "duration_sec": round(duration, 2),
        "source_video": {
            "project_name": safe_proj,
            "media_name": src.name,
            "timestamp_sec": round(ts, 2),
            "duration_sec": round(duration, 2),
        },
    }


def _split_script_to_steps(script: str, fallback_title: str) -> list[str]:
    text = re.sub(r"\s+", " ", (script or "").strip())
    if not text:
        return [f"Effectuer l'action « {fallback_title} » depuis l'interface."]
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    return parts if parts else [text]


def _clean_truncate(text: str, max_len: int = 95) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    if len(t) <= max_len:
        return t
    cut = t[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (cut or t[:max_len]).rstrip(".") + "…"


def _extract_url(text: str) -> str:
    m = re.search(r"https?://[^\s]+", text or "")
    return m.group(0).rstrip(".,;)") if m else (text or "").strip()


def _humanize_app_name(project_name: str, slides: list[dict[str, Any]]) -> str:
    for sl in slides:
        blocks = sl.get("card_blocks") or []
        if blocks and isinstance(blocks[0], str) and blocks[0].strip():
            return blocks[0].strip()
    cleaned = re.sub(r"[_-]+", " ", project_name).strip()
    return cleaned.upper() if len(cleaned) <= 12 else cleaned.title()


def convert_video_project_to_manual_config(
    *,
    project_name: str,
    projects_dir: Path,
    uploads_dir: Path,
) -> dict[str, Any]:
    """Read a Video Studio project and produce a complete editable PAD manual_config dict."""
    safe_proj = _safe_slug(project_name)
    proj_dir = (projects_dir / safe_proj).resolve()
    cfg_path = proj_dir / f"{safe_proj}.json"
    if not cfg_path.is_file():
        raise FileNotFoundError(f"Video project '{project_name}' not found at {cfg_path}")

    raw_proj = json.loads(cfg_path.read_text(encoding="utf-8"))
    media_dir = proj_dir / raw_proj.get("media_dir", "media")
    slides = raw_proj.get("slides") or []

    uploads_dir.mkdir(parents=True, exist_ok=True)
    today_str = datetime.now().strftime("%d/%m/%Y")
    app_name = _humanize_app_name(safe_proj, slides)

    def resolve_slide_screenshot(slide: dict[str, Any], slide_idx: int) -> dict[str, Any] | None:
        media_name = (slide.get("media") or "").strip()
        if not media_name:
            return None
        src = media_dir / media_name
        if not src.is_file():
            return None

        title = (slide.get("title") or f"Écran {slide_idx}").strip()
        ext = src.suffix.lower()

        if ext in IMAGE_EXTS:
            dest_name = _safe_slug(f"vp_{safe_proj}_{slide_idx:02d}_{src.name}")
            dest = uploads_dir / dest_name
            shutil.copy2(src, dest)
            return {
                "path": f"uploads/{dest_name}",
                "caption": title,
                "callouts": [],
                "arrows": [],
            }

        if ext in VIDEO_EXTS:
            dur = probe_video_duration(src)
            default_ts = round(min(1.0, dur * 0.35), 2) if dur > 0 else 0.0
            extracted = extract_video_frame(
                projects_dir=projects_dir,
                project_name=safe_proj,
                media_name=src.name,
                timestamp_sec=default_ts,
                uploads_dir=uploads_dir,
            )
            return {
                "path": extracted["path"],
                "caption": title,
                "callouts": [],
                "arrows": [],
                "source_video": extracted["source_video"],
            }
        return None

    intro_summary = f"Ce manuel utilisateur présente les principales fonctionnalités et procédures opérationnelles de l'application {app_name} au sein du Port Autonome de Douala (PAD)."
    if slides and (slides[0].get("script") or "").strip():
        intro_summary = slides[0]["script"].strip()

    # Map ALL video slides in exact chronological video order into ONE unified Parcours applicatif
    single_mod_name = f"Parcours applicatif — {app_name}"
    actions_list: list[dict[str, Any]] = []
    workflow_steps: list[str] = []
    profile_rows: list[dict[str, str]] = []

    for idx, sl in enumerate(slides):
        title = (sl.get("title") or f"Étape {idx + 1}").strip()
        script = (sl.get("script") or "").strip()
        t_low = title.lower()
        s_low = script.lower()

        # Skip closing / thank-you slides (e.g. "CONCLUSION", "Clôture", "Merci pour votre attention")
        if any(k in t_low for k in ("clôture", "conclusion", "merci")) or (
            "merci pour votre attention" in s_low and len(script) < 160
        ):
            continue

        shot = resolve_slide_screenshot(sl, idx + 1)

        # Infer default content_mode: overview/welcome slides -> "description", action slides -> "steps"
        is_overview = any(
            k in t_low
            for k in ("bienvenue", "tableau de bord", "navigation", "interface", "présentation", "accueil", "overview")
        )
        content_mode = "description" if is_overview else "steps"

        workflow_steps.append(title)
        steps_list = _split_script_to_steps(script, title)
        url_val = _extract_url(sl.get("footer_link") or "") if sl.get("footer_link") else ""

        actions_list.append(
            {
                "title": title,
                "actor": "Utilisateur habilité",
                "prerequisites": "Ø",
                "content_mode": content_mode,
                "description": script or f"Présentation de l'écran « {title} ».",
                "url": url_val,
                "steps": steps_list,
                "screenshots": [shot] if shot else [],
                "final_result": f"L'opération « {title} » est effectuée avec succès." if content_mode == "steps" else "",
            }
        )

        # Clean sub-module label for Annexe table without breaking video order
        if ":" in title:
            annex_mod, annex_sub = [p.strip() for p in title.split(":", 1)]
        else:
            annex_mod, annex_sub = app_name, title
        profile_rows.append(
            {
                "module": annex_mod or app_name,
                "sub_module": annex_sub or title,
                "action": _clean_truncate(steps_list[0] if steps_list else title, 95),
            }
        )

    if not actions_list:
        actions_list.append(
            {
                "title": "Action principale",
                "actor": "Utilisateur habilité",
                "prerequisites": "Ø",
                "content_mode": "steps",
                "description": "Description de l'écran principal.",
                "url": "",
                "steps": ["Décrire ici les étapes numérotées de l'action."],
                "screenshots": [],
                "final_result": "L'action est validée avec succès.",
            }
        )
        workflow_steps.append("Action principale")

    ordered_modules = [
        {
            "name": single_mod_name,
            "context": f"Parcours complet suivi dans l'ordre exact de la présentation vidéo « {safe_proj} ».",
            "actors": ["Utilisateur habilité"],
            "workflow_steps": workflow_steps,
            "actions": actions_list,
        }
    ]

    return {
        "app_name": app_name,
        "subtitle": f"Guide pratique d'utilisation — {app_name}",
        "recipient": "PAD",
        "version": "1.0",
        "date": today_str,
        "logo_path": "assets/pad_logo.png",  # Strictly PAD logo only
        "source_video_project": safe_proj,
        "include_general_features": False,
        "include_annexe": False,
        "single_flow": True,
        "modules_section_title": "Parcours applicatif",
        "styling": {
            "font_family": '"Segoe UI", "Calibri", "Helvetica Neue", Arial, sans-serif',
            "steps_font_size_pt": 12,
            "steps_highlight_color": "#EA580C",
            "steps_design": "tinted_card",
        },
        "version_history": [
            {
                "version": "1.0",
                "date": today_str,
                "author": "Direction des Systèmes d'Information (PAD)",
                "description": f"Brouillon généré depuis le projet vidéo « {safe_proj} ».",
            }
        ],
        "introduction": {
            "summary": intro_summary,
            "objectives": [
                f"Faciliter la prise en main quotidienne de {app_name}.",
                "Documenter chaque écran et procédure métier avec des captures annotées.",
            ],
        },
        "general_features": {
            "login": {"url": "", "description": "", "steps": [], "screenshot": {"path": "", "caption": "", "callouts": [], "arrows": []}},
            "interface_overview": {"intro": "", "general_info_header": "", "main_menu": "", "quick_links": "", "screenshot": {"path": "", "caption": "", "callouts": [], "arrows": []}},
            "toolbar_legend": [],
        },
        "modules": ordered_modules,
        "user_profile_actions": [],
        "closing_page": {
            "enabled": True,
            "badge": "Fin du manuel utilisateur",
            "title": "Bonne compréhension et bonne prise en main !",
            "message": f"Merci d'avoir consulté ce manuel utilisateur. Nous vous souhaitons une excellente maîtrise et une utilisation efficace de {app_name} au quotidien.",
            "support_note": "Besoin d'accompagnement ? Contactez la Direction des Systèmes d'Information (PAD).",
        },
    }
