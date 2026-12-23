"""Standalone PDF User Manual Generator for Port Autonome de Douala (PAD).

Usage:
    python -m pdf_manual_generator.generate --config pdf_manual_generator/manual_config.example.json
    python -m pdf_manual_generator.generate --config my_app_manual.json --output output/my_manual.pdf
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import mimetypes
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject

from pdf_manual_generator.screenshot_annotator import annotate_screenshot

MODULE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = MODULE_DIR / "templates"

ANCHOR_RE = re.compile(r"@@([a-zA-Z0-9_-]+)@@")


def _file_to_data_uri(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    mime = mime or "image/png"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _resolve_asset(raw_path: str | None, config_dir: Path) -> Path | None:
    if not raw_path:
        return None
    p = Path(raw_path)
    candidates = [
        p if p.is_absolute() else (config_dir / p),
        MODULE_DIR / p,
    ]
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand.resolve()
    raise FileNotFoundError(f"Asset file not found: '{raw_path}' (searched relative to {config_dir} and {MODULE_DIR})")


def _load_config(config_path: Path) -> dict[str, Any]:
    text = config_path.read_text(encoding="utf-8")
    ext = config_path.suffix.lower()
    if ext in {".yaml", ".yml"}:
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Configuration root must be a JSON/YAML object.")
    return data


def _hex_to_rgb_tuple(hex_color: str, fallback: tuple[int, int, int] = (234, 88, 12)) -> tuple[int, int, int]:
    cleaned = (hex_color or "").strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(c * 2 for c in cleaned)
    if len(cleaned) != 6:
        return fallback
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return fallback


def _prepare_image_uri(
    spec: dict[str, Any] | str,
    config_dir: Path,
    tmp_dir: Path,
    fig_id: str,
    default_badge_color: str = "#EA580C",
    use_file_uri: bool = True,
) -> str:
    if isinstance(spec, str):
        raw_path = spec
        callouts = []
        arrows = []
        badge_color = default_badge_color
    else:
        raw_path = spec.get("path") or spec.get("image") or ""
        callouts = spec.get("callouts") or []
        arrows = spec.get("arrows") or []
        badge_color = spec.get("badge_color") or default_badge_color

    resolved = _resolve_asset(raw_path, config_dir)
    if resolved is None:
        raise ValueError(f"Missing image path for {fig_id}")

    target_path = resolved
    if callouts or arrows:
        annotated_path = tmp_dir / f"{fig_id}_annotated.png"
        kwargs: dict[str, Any] = {
            "input_path": resolved,
            "output_path": annotated_path,
            "callouts": callouts,
            "arrows": arrows,
        }
        if badge_color:
            kwargs["badge_color"] = badge_color
        annotate_screenshot(**kwargs)
        target_path = annotated_path

    if use_file_uri:
        return target_path.resolve().as_uri()
    return _file_to_data_uri(target_path)


def _normalize_document(
    raw: dict[str, Any],
    config_dir: Path,
    tmp_dir: Path,
    use_file_uris: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Normalize input schema, annotate screenshots, and build TOC & figure registries."""
    app_name = (raw.get("app_name") or "Application").strip()
    manual_title = (raw.get("manual_title") or f"Manuel utilisateur – {app_name}").strip()
    version = str(raw.get("version") or "1.0")
    date_str = str(raw.get("date") or "")
    recipient = str(raw.get("recipient") or "PAD")

    # Version history table (supports explicit version_history OR authors + version/date)
    raw_authors = raw.get("authors") or raw.get("author") or "Direction des Systèmes d'Information (PAD)"
    if isinstance(raw_authors, list):
        authors_str = ", ".join(str(a) for a in raw_authors)
    else:
        authors_str = str(raw_authors)

    version_history = raw.get("version_history") or [
        {
            "version": version,
            "date": date_str,
            "author": authors_str,
            "description": "Création initiale du manuel utilisateur.",
        }
    ]

    # PAD Logo (strictly PAD logo only)
    # Use file:/// URI in Cover/Body when Chromium CDP is active, and keep a small
    # data URI for Chromium's isolated headerTemplate (which blocks file:/// loads).
    logo_path_str = raw.get("logo_path") or "assets/pad_logo.png"
    logo_path = _resolve_asset(logo_path_str, config_dir)
    if logo_path:
        logo_uri = logo_path.resolve().as_uri() if use_file_uris else _file_to_data_uri(logo_path)
        header_logo_uri = _file_to_data_uri(logo_path)
    else:
        logo_uri = ""
        header_logo_uri = ""

    # Introduction
    intro_raw = raw.get("introduction", "")
    if isinstance(intro_raw, dict):
        intro_text = intro_raw.get("summary") or intro_raw.get("text") or ""
        intro_paragraphs = (
            intro_text if isinstance(intro_text, list) else [p.strip() for p in str(intro_text).split("\n\n") if p.strip()]
        )
        intro_objectives = intro_raw.get("objectives") or []
    elif isinstance(intro_raw, list):
        intro_paragraphs = [str(p).strip() for p in intro_raw if str(p).strip()]
        intro_objectives = []
    else:
        intro_paragraphs = [p.strip() for p in str(intro_raw).split("\n\n") if p.strip()]
        intro_objectives = raw.get("introduction_objectives") or []

    # Styling & Steps Highlighting preferences (font, size, highlight color)
    raw_style = raw.get("styling") or {}
    font_family = str(raw_style.get("font_family") or '"Segoe UI", "Calibri", "Helvetica Neue", Arial, sans-serif').strip()
    try:
        steps_font_size_pt = float(raw_style.get("steps_font_size_pt") or 12)
    except (TypeError, ValueError):
        steps_font_size_pt = 12.0
    steps_font_size_pt = max(10.0, min(18.0, steps_font_size_pt))
    steps_color = str(raw_style.get("steps_highlight_color") or "#EA580C").strip()
    steps_design = str(raw_style.get("steps_design") or "tinted_card").strip().lower()
    if steps_design not in ("tinted_card", "bold_banner", "minimal_stripe", "dark_contrast"):
        steps_design = "tinted_card"
    sr, sg, sb = _hex_to_rgb_tuple(steps_color)
    styling_norm = {
        "font_family": font_family,
        "steps_font_size_pt": round(steps_font_size_pt, 1),
        "steps_highlight_color": f"#{sr:02X}{sg:02X}{sb:02X}",
        "steps_design": steps_design,
        "steps_bg_rgba": f"rgba({sr}, {sg}, {sb}, 0.08)",
        "steps_border_rgba": f"rgba({sr}, {sg}, {sb}, 0.34)",
        "steps_item_bg_rgba": f"rgba({sr}, {sg}, {sb}, 0.04)",
    }

    include_general_features = raw.get("include_general_features")
    if include_general_features is None:
        include_general_features = True
    include_general_features = bool(include_general_features)

    raw_modules = raw.get("modules") or []
    single_flow = bool(raw.get("single_flow")) or (
        not include_general_features and len(raw_modules) == 1
    )

    modules_sec_num = 3 if include_general_features else 2
    annex_sec_num = 4 if include_general_features else 3
    modules_sec_title = str(
        raw.get("modules_section_title")
        or ("Modules et actions métier" if include_general_features else "Parcours applicatif")
    ).strip()

    figures: list[dict[str, Any]] = []
    toc_entries: list[dict[str, Any]] = []

    def register_figure(spec: dict[str, Any] | str, default_caption: str) -> dict[str, Any]:
        num = len(figures) + 1
        fig_id = f"fig-{num}"
        caption = (spec.get("caption") if isinstance(spec, dict) else None) or default_caption
        image_uri = _prepare_image_uri(
            spec,
            config_dir,
            tmp_dir,
            fig_id,
            default_badge_color=styling_norm["steps_highlight_color"],
            use_file_uri=use_file_uris,
        )
        entry = {"id": fig_id, "number": num, "caption": caption, "image_uri": image_uri}
        figures.append(entry)
        return entry

    # TOC: 1. Introduction
    toc_entries.append({"id": "sec-1", "level": 1, "label": "1. Introduction"})

    # Section 2 (optional): Fonctionnalités générales
    gf_raw = raw.get("general_features") or {}
    login_raw = gf_raw.get("login") or {}
    overview_raw = gf_raw.get("interface_overview") or {}
    login_fig = None
    overview_fig = None
    toolbar_legend = []

    if include_general_features:
        toc_entries.append({"id": "sec-2", "level": 1, "label": "2. Fonctionnalités générales"})
        toc_entries.append({"id": "sec-2-1", "level": 2, "label": "2.1 Accès et connexion à l'application"})
        if login_raw.get("screenshot") and (isinstance(login_raw["screenshot"], str) or login_raw["screenshot"].get("path")):
            login_fig = register_figure(login_raw["screenshot"], "Écran de connexion à l'application")

        toc_entries.append({"id": "sec-2-2", "level": 2, "label": "2.2 Présentation de l'interface principale"})
        if overview_raw.get("screenshot") and (isinstance(overview_raw["screenshot"], str) or overview_raw["screenshot"].get("path")):
            overview_fig = register_figure(overview_raw["screenshot"], "Interface principale de l'application")

        for tb in gf_raw.get("toolbar_legend") or []:
            icon_uri = ""
            if tb.get("icon_path"):
                resolved_icon = _resolve_asset(tb["icon_path"], config_dir)
                if resolved_icon:
                    icon_uri = _file_to_data_uri(resolved_icon)
            toolbar_legend.append(
                {
                    "symbol": tb.get("symbol") or "",
                    "icon_uri": icon_uri,
                    "label": tb.get("label") or tb.get("name") or "",
                    "description": tb.get("description") or "",
                }
            )
        if toolbar_legend:
            toc_entries.append({"id": "sec-2-3", "level": 2, "label": "2.3 Légende des icônes et barre d'outils"})

    # Section 2 (video streamlined) or Section 3 (full): Modules & Actions / Parcours applicatif
    toc_entries.append({"id": "sec-3", "level": 1, "label": f"{modules_sec_num}. {modules_sec_title}"})
    modules_norm = []
    for m_idx, mod_raw in enumerate(raw_modules, start=1):
        mod_id = f"mod-{m_idx}"
        mod_name = mod_raw.get("name") or f"Module {m_idx}"
        if not single_flow:
            toc_entries.append({"id": mod_id, "level": 2, "label": f"{modules_sec_num}.{m_idx} {mod_name}"})

        workflow_fig = None
        if mod_raw.get("workflow_diagram"):
            workflow_fig = register_figure(
                mod_raw["workflow_diagram"],
                f"Diagramme de flux — {mod_name}",
            )

        actions_norm = []
        for a_idx, act_raw in enumerate(mod_raw.get("actions") or [], start=1):
            act_id = f"act-{m_idx}-{a_idx}"
            act_title = act_raw.get("title") or f"Action {a_idx}"
            if single_flow:
                act_num_label = f"{modules_sec_num}.{a_idx}"
                toc_entries.append({"id": act_id, "level": 2, "label": f"{act_num_label} {act_title}"})
            else:
                act_num_label = f"{modules_sec_num}.{m_idx}.{a_idx}"
                toc_entries.append({"id": act_id, "level": 3, "label": f"{act_num_label} {act_title}"})

            prereq = (act_raw.get("prerequisites") or "").strip() or "Ø"
            content_mode = str(act_raw.get("content_mode") or "steps").strip().lower()
            if content_mode not in ("steps", "description"):
                content_mode = "steps"
            steps_list = [str(s).strip() for s in (act_raw.get("steps") or []) if str(s).strip()]
            desc_text = str(act_raw.get("description") or "").strip()
            if not desc_text and steps_list:
                desc_text = " ".join(steps_list)

            act_figs = []
            raw_shots = act_raw.get("screenshots") or []
            if not raw_shots and act_raw.get("screenshot"):
                raw_shots = [act_raw["screenshot"]]
            for s_idx, shot in enumerate(raw_shots, start=1):
                if isinstance(shot, dict) and not (shot.get("path") or shot.get("image")):
                    continue
                if isinstance(shot, str) and not shot.strip():
                    continue
                default_cap = f"{act_title}" if len(raw_shots) == 1 else f"{act_title} ({s_idx})"
                act_figs.append(register_figure(shot, default_cap))

            actions_norm.append(
                {
                    "id": act_id,
                    "num_label": act_num_label,
                    "title": act_title,
                    "actor": act_raw.get("actor") or "Utilisateur habilité",
                    "prerequisites": prereq,
                    "content_mode": content_mode,
                    "description": desc_text,
                    "url": str(act_raw.get("url") or "").strip(),
                    "steps": steps_list,
                    "figures": act_figs,
                    "final_result": (act_raw.get("final_result") or "").strip(),
                }
            )

        modules_norm.append(
            {
                "id": mod_id,
                "index": m_idx,
                "name": mod_name,
                "context": mod_raw.get("context") or "",
                "actors": mod_raw.get("actors") or [],
                "workflow_figure": workflow_fig,
                "workflow_steps": mod_raw.get("workflow_steps") or [],
                "actions": actions_norm,
            }
        )

    # Optional Annexe (off by default when include_annexe is False)
    include_annexe = raw.get("include_annexe")
    if include_annexe is None:
        include_annexe = bool(include_general_features and (raw.get("user_profile_actions") or []))
    include_annexe = bool(include_annexe)

    user_profile_actions = []
    if include_annexe:
        for row in raw.get("user_profile_actions") or []:
            user_profile_actions.append(
                {
                    "module": row.get("module") or "",
                    "sub_module": row.get("sub_module") or row.get("submodule") or "—",
                    "action": row.get("action") or "",
                }
            )
    if include_annexe and user_profile_actions:
        toc_entries.append({"id": "sec-4", "level": 1, "label": f"{annex_sec_num}. Annexe — Profil type d'utilisateur"})

    # Executive Closing Page ("Bonne compréhension & prise en main")
    raw_closing = raw.get("closing_page") if isinstance(raw.get("closing_page"), dict) else {}
    closing_enabled = raw_closing.get("enabled")
    if closing_enabled is None:
        closing_enabled = True
    closing_page = {
        "enabled": bool(closing_enabled),
        "badge": str(raw_closing.get("badge") or "Fin du manuel utilisateur").strip(),
        "title": str(raw_closing.get("title") or "Bonne compréhension et bonne prise en main !").strip(),
        "message": str(
            raw_closing.get("message")
            or f"Merci d'avoir consulté ce manuel utilisateur. Nous vous souhaitons une excellente prise en main et une utilisation optimale de {app_name} au quotidien."
        ).strip(),
        "support_note": str(
            raw_closing.get("support_note")
            or "Pour toute assistance ou suggestion d'amélioration, veuillez contacter la Direction des Systèmes d'Information (PAD)."
        ).strip(),
    }

    doc = {
        "app_name": app_name,
        "manual_title": manual_title,
        "subtitle": raw.get("subtitle") or "",
        "recipient": recipient,
        "version": version,
        "date": date_str,
        "logo_uri": logo_uri,
        "header_logo_uri": header_logo_uri,
        "version_history": version_history,
        "styling": styling_norm,
        "include_general_features": include_general_features,
        "include_annexe": include_annexe,
        "single_flow": single_flow,
        "modules_sec_num": modules_sec_num,
        "modules_sec_title": modules_sec_title,
        "annex_sec_num": annex_sec_num,
        "introduction_paragraphs": intro_paragraphs,
        "introduction_objectives": intro_objectives,
        "general_features": {
            "login": {
                "url": login_raw.get("url") or "",
                "description": login_raw.get("description") or "",
                "steps": login_raw.get("steps") or [],
                "figure": login_fig,
            },
            "interface_overview": {
                "intro": overview_raw.get("intro") or "",
                "general_info_header": overview_raw.get("general_info_header") or "",
                "main_menu": overview_raw.get("main_menu") or "",
                "quick_links": overview_raw.get("quick_links") or "",
                "figure": overview_fig,
            },
            "toolbar_legend": toolbar_legend,
        },
        "modules": modules_norm,
        "user_profile_actions": user_profile_actions,
        "closing_page": closing_page,
    }
    return doc, toc_entries, figures


def _find_system_browser() -> str | None:
    """Locate an already-installed Chrome or Edge binary on Windows/Linux/macOS."""
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    for exe in ("google-chrome", "chromium", "chromium-browser", "msedge"):
        found = shutil.which(exe)
        if found:
            return found
    return None


def _build_header_footer_templates(doc: dict[str, Any]) -> tuple[str, str]:
    """Build running header (PAD logo + manual title only) & footer (Page X) for Chromium PDF."""
    safe_title = html.escape(doc["manual_title"])
    hdr_logo = doc.get("header_logo_uri") or doc.get("logo_uri") or ""
    logo_html = (
        f'<img src="{hdr_logo}" style="height:26px;max-width:130px;object-fit:contain;" />'
        if hdr_logo
        else '<span style="font-weight:800;color:#0c2d5c;font-size:9px;">PORT AUTONOME DE DOUALA</span>'
    )

    header_tpl = f"""
    <div style="width:100%;padding:0 11.5mm 4px 11.5mm;font-family:'Segoe UI',Arial,sans-serif;box-sizing:border-box;">
      <div style="display:flex;align-items:center;justify-content:space-between;border-bottom:1.5px solid #0c2d5c;padding-bottom:5px;">
        <div style="display:flex;align-items:center;">{logo_html}</div>
        <div style="font-size:8.5px;font-weight:700;color:#0c2d5c;text-align:right;letter-spacing:0.02em;">{safe_title}</div>
      </div>
    </div>
    """

    footer_tpl = f"""
    <div style="width:100%;padding:4px 11.5mm 0 11.5mm;font-family:'Segoe UI',Arial,sans-serif;box-sizing:border-box;">
      <div style="display:flex;align-items:center;justify-content:space-between;border-top:1px solid #cbd5e1;padding-top:5px;font-size:8.5px;color:#475569;">
        <span>Port Autonome de Douala (PAD) · Manuel Utilisateur</span>
        <span style="font-weight:700;color:#0c2d5c;">Page <span class="pageNumber"></span> / <span class="totalPages"></span></span>
      </div>
    </div>
    """
    return header_tpl, footer_tpl


def _extract_anchor_pages(pdf_path: Path) -> dict[str, int]:
    """Read a rendered PDF and map each invisible @@anchor_id@@ token to its 1-based page number."""
    reader = PdfReader(str(pdf_path))
    mapping: dict[str, int] = {}
    for page_num, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        for match in ANCHOR_RE.finditer(text):
            anchor_id = match.group(1)
            mapping.setdefault(anchor_id, page_num)
    return mapping


def _merge_cover_and_body(
    cover_pdf: Path,
    full_pdf: Path,
    output_pdf: Path,
    toc_entries: list[dict[str, Any]],
    page_numbers: dict[str, int],
    doc: dict[str, Any] | None = None,
) -> None:
    """Replace page 1 of full_pdf with headerless cover_pdf, wire clickable internal GoTo links,
    attach PDF bookmarks, and embed clean PAD document metadata."""
    cover_reader = PdfReader(str(cover_pdf))
    full_reader = PdfReader(str(full_pdf))
    writer = PdfWriter()

    # Page 1: clean full-bleed cover with zero running header/footer
    writer.add_page(cover_reader.pages[0])
    # Pages 2..N: body pages with PAD running header and accurate 'Page 2 / N' footers
    for idx in range(1, len(full_reader.pages)):
        writer.add_page(full_reader.pages[idx])

    # Rewrite Chromium named-destination /Link annotations into direct page /GoTo actions
    # so clicking ANY row in Sommaire or Table des figures jumps reliably in EVERY PDF viewer!
    total_pages = len(writer.pages)
    for page in writer.pages:
        annots = page.get("/Annots")
        if not annots:
            continue
        annot_list = annots.get_object() if hasattr(annots, "get_object") else annots
        if not isinstance(annot_list, list):
            continue
        for annot_ref in annot_list:
            annot = annot_ref.get_object() if hasattr(annot_ref, "get_object") else annot_ref
            if not isinstance(annot, DictionaryObject) or annot.get("/Subtype") != "/Link":
                continue

            dest_name = None
            action = annot.get("/A")
            if action is not None:
                act_obj = action.get_object() if hasattr(action, "get_object") else action
                if isinstance(act_obj, DictionaryObject) and act_obj.get("/S") == "/GoTo":
                    d_val = act_obj.get("/D")
                    if isinstance(d_val, str):
                        dest_name = str(d_val).lstrip("/")
            if dest_name is None:
                d_direct = annot.get("/Dest")
                if isinstance(d_direct, str):
                    dest_name = str(d_direct).lstrip("/")

            if dest_name and dest_name in page_numbers:
                target_pg = int(page_numbers[dest_name])
                if 1 <= target_pg <= total_pages:
                    target_ref = writer.pages[target_pg - 1].indirect_reference
                    if target_ref is not None:
                        if "/Dest" in annot:
                            del annot[NameObject("/Dest")]
                        annot[NameObject("/A")] = DictionaryObject(
                            {
                                NameObject("/S"): NameObject("/GoTo"),
                                NameObject("/D"): ArrayObject([target_ref, NameObject("/Fit")]),
                            }
                        )

    # Add clickable PDF sidebar outline bookmarks
    level1_parent = None
    level2_parent = None
    for entry in toc_entries:
        pg = page_numbers.get(entry["id"])
        if not pg or pg < 1 or pg > total_pages:
            continue
        page_idx = pg - 1
        lvl = entry["level"]
        if lvl == 1:
            level1_parent = writer.add_outline_item(title=entry["label"], page_number=page_idx)
            level2_parent = None
        elif lvl == 2:
            level2_parent = writer.add_outline_item(
                title=entry["label"], page_number=page_idx, parent=level1_parent
            )
        else:
            writer.add_outline_item(
                title=entry["label"], page_number=page_idx, parent=level2_parent or level1_parent
            )

    # Embed clean PAD-only PDF document properties
    manual_title = (doc or {}).get("manual_title") or "Manuel utilisateur"
    writer.add_metadata(
        {
            "/Title": manual_title,
            "/Author": "Port Autonome de Douala (PAD)",
            "/Subject": f"Documentation applicative officielle — {manual_title}",
        }
    )

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    with open(output_pdf, "wb") as f:
        writer.write(f)


class _SimpleCDPClient:
    """Minimal pure-Python RFC 6455 WebSocket client for Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 60.0) -> None:
        parsed = urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._msg_id = 0

        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))

        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake failed: connection closed.")
            resp += chunk
        header_part, leftover = resp.split(b"\r\n\r\n", 1)
        if b"101" not in header_part.split(b"\r\n", 1)[0]:
            raise RuntimeError(f"WebSocket upgrade rejected: {header_part.decode('latin-1', errors='replace')}")
        self._buf = bytearray(leftover)

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("CDP WebSocket closed unexpectedly.")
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

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._msg_id += 1
        target_id = self._msg_id
        msg = {"id": target_id, "method": method, "params": params or {}}
        self._send_frame(json.dumps(msg).encode("utf-8"))
        while True:
            resp = self._recv_message()
            if resp.get("id") == target_id:
                if "error" in resp:
                    raise RuntimeError(f"CDP {method} failed: {resp['error']}")
                return resp.get("result") or {}

    def wait_for_event(self, event_name: str, timeout: float = 20.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self._recv_message()
            if msg.get("method") == event_name:
                return msg.get("params") or {}
        raise TimeoutError(f"Timed out waiting for CDP event '{event_name}'")

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def _render_with_chromium_cdp(
    env: Environment,
    inline_css: str,
    doc: dict[str, Any],
    toc_entries: list[dict[str, Any]],
    figures: list[dict[str, Any]],
    output_pdf: Path,
    tmp_dir: Path,
) -> None:
    """Render PDF directly via local Chrome/Edge headless CDP (zero extra browser downloads)."""
    browser_exe = _find_system_browser()
    if not browser_exe:
        raise RuntimeError(
            "No local Chrome or Edge installation found. Install Google Chrome/Microsoft Edge "
            "or run with `--engine playwright` / `--engine weasyprint`."
        )

    template = env.get_template("manual.html")
    header_tpl, footer_tpl = _build_header_footer_templates(doc)

    # Pick a free ephemeral localhost port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        debug_port = s.getsockname()[1]

    profile_dir = tmp_dir / "chrome_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)

    proc = subprocess.Popen(
        [
            browser_exe,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--allow-file-access-from-files",
            f"--remote-debugging-port={debug_port}",
            f"--user-data-dir={profile_dir}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    cdp: _SimpleCDPClient | None = None
    try:
        # Wait for DevTools page target to become ready
        page_ws_url = None
        deadline = time.time() + 20.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=2) as r:
                    targets = json.loads(r.read().decode("utf-8"))
                for t in targets:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        page_ws_url = t["webSocketDebuggerUrl"]
                        break
                if page_ws_url:
                    break
            except Exception:
                time.sleep(0.15)
        if not page_ws_url:
            raise RuntimeError("Headless Chrome/Edge DevTools endpoint did not start in time.")

        cdp = _SimpleCDPClient(page_ws_url)
        cdp.call("Page.enable")

        def print_html(html_text: str, name: str, with_chrome_hf: bool) -> Path:
            html_file = tmp_dir / f"{name}.html"
            pdf_file = tmp_dir / f"{name}.pdf"
            html_file.write_text(html_text, encoding="utf-8")

            cdp.call("Page.navigate", {"url": html_file.as_uri()})
            cdp.wait_for_event("Page.loadEventFired", timeout=30.0)
            # Allow embedded base64 images & fonts a brief tick to settle
            time.sleep(0.15)

            params: dict[str, Any] = {
                "paperWidth": 8.27,   # A4 width in inches
                "paperHeight": 11.69, # A4 height in inches
                "printBackground": True,
                "displayHeaderFooter": with_chrome_hf,
                "transferMode": "ReturnAsBase64",
            }
            if with_chrome_hf:
                params.update(
                    {
                        "headerTemplate": header_tpl,
                        "footerTemplate": footer_tpl,
                        "marginTop": 0.85,    # ~21.5mm
                        "marginBottom": 0.65, # ~16.5mm
                        "marginLeft": 0.45,   # ~11.5mm (wider, crisper screenshots)
                        "marginRight": 0.45,  # ~11.5mm
                    }
                )
            else:
                params.update(
                    {
                        "marginTop": 0.0,
                        "marginBottom": 0.0,
                        "marginLeft": 0.0,
                        "marginRight": 0.0,
                    }
                )

            res = cdp.call("Page.printToPDF", params)
            pdf_file.write_bytes(base64.b64decode(res["data"]))
            return pdf_file

        # 1. Headerless full-bleed cover page
        cover_html = template.render(
            doc=doc,
            toc_entries=toc_entries,
            figures=figures,
            page_numbers={},
            inline_css=inline_css,
            render_mode="cover",
            include_anchors=False,
        )
        cover_pdf = print_html(cover_html, "cover", with_chrome_hf=False)

        # 2. Pass 1: measure exact 1-based page numbers for every section & figure
        pass1_html = template.render(
            doc=doc,
            toc_entries=toc_entries,
            figures=figures,
            page_numbers={},
            inline_css=inline_css,
            render_mode="full",
            include_anchors=True,
        )
        pass1_pdf = print_html(pass1_html, "full_pass1", with_chrome_hf=True)
        page_numbers = _extract_anchor_pages(pass1_pdf)

        # 3. Pass 2: verify settled page numbers once digits are populated
        pass2_html = template.render(
            doc=doc,
            toc_entries=toc_entries,
            figures=figures,
            page_numbers=page_numbers,
            inline_css=inline_css,
            render_mode="full",
            include_anchors=True,
        )
        pass2_pdf = print_html(pass2_html, "full_pass2", with_chrome_hf=True)
        final_pages = _extract_anchor_pages(pass2_pdf)
        if final_pages:
            page_numbers = final_pages

        # 4. Final spotless pass (include_anchors=False -> zero @@id@@ tokens in output text!)
        clean_html = template.render(
            doc=doc,
            toc_entries=toc_entries,
            figures=figures,
            page_numbers=page_numbers,
            inline_css=inline_css,
            render_mode="full",
            include_anchors=False,
        )
        clean_pdf = print_html(clean_html, "full_clean", with_chrome_hf=True)
    finally:
        if cdp is not None:
            cdp.close()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    _merge_cover_and_body(cover_pdf, clean_pdf, output_pdf, toc_entries, page_numbers, doc=doc)


def _render_with_playwright(
    env: Environment,
    inline_css: str,
    doc: dict[str, Any],
    toc_entries: list[dict[str, Any]],
    figures: list[dict[str, Any]],
    output_pdf: Path,
    tmp_dir: Path,
) -> None:
    from playwright.sync_api import sync_playwright

    template = env.get_template("manual.html")
    header_tpl, footer_tpl = _build_header_footer_templates(doc)
    browser_exe = _find_system_browser()

    cover_html = template.render(
        doc=doc,
        toc_entries=toc_entries,
        figures=figures,
        page_numbers={},
        inline_css=inline_css,
        render_mode="cover",
    )

    cover_pdf = tmp_dir / "cover.pdf"
    pass1_pdf = tmp_dir / "full_pass1.pdf"
    pass2_pdf = tmp_dir / "full_pass2.pdf"
    clean_pdf = tmp_dir / "full_clean.pdf"

    launch_kwargs: dict[str, Any] = {"headless": True}
    if browser_exe:
        launch_kwargs["executable_path"] = browser_exe

    pdf_margins = {"top": "22mm", "bottom": "17mm", "left": "11.5mm", "right": "11.5mm"}

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        try:
            page = browser.new_page()

            # 1. Clean cover page (Page 1, zero header/footer)
            page.set_content(cover_html, wait_until="load")
            page.pdf(
                path=str(cover_pdf),
                format="A4",
                print_background=True,
                display_header_footer=False,
                margin={"top": "0mm", "bottom": "0mm", "left": "0mm", "right": "0mm"},
            )

            # 2. Pass 1: full document to compute exact page numbers of every heading & figure
            pass1_html = template.render(
                doc=doc,
                toc_entries=toc_entries,
                figures=figures,
                page_numbers={},
                inline_css=inline_css,
                render_mode="full",
                include_anchors=True,
            )
            page.set_content(pass1_html, wait_until="load")
            page.pdf(
                path=str(pass1_pdf),
                format="A4",
                print_background=True,
                display_header_footer=True,
                header_template=header_tpl,
                footer_template=footer_tpl,
                margin=pdf_margins,
            )

            page_numbers = _extract_anchor_pages(pass1_pdf)

            # 3. Pass 2: verify settled page numbers once digits are populated
            pass2_html = template.render(
                doc=doc,
                toc_entries=toc_entries,
                figures=figures,
                page_numbers=page_numbers,
                inline_css=inline_css,
                render_mode="full",
                include_anchors=True,
            )
            page.set_content(pass2_html, wait_until="load")
            page.pdf(
                path=str(pass2_pdf),
                format="A4",
                print_background=True,
                display_header_footer=True,
                header_template=header_tpl,
                footer_template=footer_tpl,
                margin=pdf_margins,
            )

            final_pages = _extract_anchor_pages(pass2_pdf)
            if final_pages:
                page_numbers = final_pages

            # 4. Final spotless pass (include_anchors=False -> zero @@id@@ tokens in output text)
            clean_html = template.render(
                doc=doc,
                toc_entries=toc_entries,
                figures=figures,
                page_numbers=page_numbers,
                inline_css=inline_css,
                render_mode="full",
                include_anchors=False,
            )
            page.set_content(clean_html, wait_until="load")
            page.pdf(
                path=str(clean_pdf),
                format="A4",
                print_background=True,
                display_header_footer=True,
                header_template=header_tpl,
                footer_template=footer_tpl,
                margin=pdf_margins,
            )
        finally:
            browser.close()

    _merge_cover_and_body(cover_pdf, clean_pdf, output_pdf, toc_entries, page_numbers, doc=doc)


def _render_with_weasyprint(
    env: Environment,
    inline_css: str,
    doc: dict[str, Any],
    toc_entries: list[dict[str, Any]],
    figures: list[dict[str, Any]],
    output_pdf: Path,
    tmp_dir: Path,
) -> None:
    import weasyprint  # type: ignore

    template = env.get_template("manual.html")
    pass1_pdf = tmp_dir / "wp_pass1.pdf"

    html1 = template.render(
        doc=doc,
        toc_entries=toc_entries,
        figures=figures,
        page_numbers={},
        inline_css=inline_css,
        render_mode="full",
    )
    weasyprint.HTML(string=html1, base_url=str(MODULE_DIR)).write_pdf(str(pass1_pdf))
    page_numbers = _extract_anchor_pages(pass1_pdf)

    html2 = template.render(
        doc=doc,
        toc_entries=toc_entries,
        figures=figures,
        page_numbers=page_numbers,
        inline_css=inline_css,
        render_mode="full",
    )
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    weasyprint.HTML(string=html2, base_url=str(MODULE_DIR)).write_pdf(str(output_pdf))


def generate_manual(
    config_path: str | Path,
    output_path: str | Path | None = None,
    engine: str = "auto",
    embed_base64: bool = False,
) -> Path:
    cfg_file = Path(config_path).resolve()
    if not cfg_file.exists():
        raise FileNotFoundError(f"Manual config file not found: {cfg_file}")

    raw_cfg = _load_config(cfg_file)
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw_cfg.get("app_name") or cfg_file.stem)).strip("_")
    out_pdf = (
        Path(output_path).resolve()
        if output_path
        else (MODULE_DIR / "output" / f"Manuel_Utilisateur_{safe_slug}.pdf").resolve()
    )

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    inline_css = (TEMPLATES_DIR / "style.css").read_text(encoding="utf-8")

    chosen = engine.lower().strip()
    if chosen == "auto":
        if _find_system_browser():
            chosen = "chromium"
        else:
            chosen = "playwright"

    # Use lightweight file:/// URIs on Chromium CDP (and WeasyPrint); auto-fallback to data URIs on Playwright set_content
    use_file_uris = (not embed_base64) and (chosen in {"chromium", "weasyprint"})

    with tempfile.TemporaryDirectory(prefix="pad_manual_") as tmp_str:
        tmp_dir = Path(tmp_str)
        doc, toc_entries, figures = _normalize_document(
            raw_cfg, cfg_file.parent, tmp_dir, use_file_uris=use_file_uris
        )

        if chosen == "chromium":
            _render_with_chromium_cdp(env, inline_css, doc, toc_entries, figures, out_pdf, tmp_dir)
        elif chosen == "playwright":
            _render_with_playwright(env, inline_css, doc, toc_entries, figures, out_pdf, tmp_dir)
        elif chosen == "weasyprint":
            _render_with_weasyprint(env, inline_css, doc, toc_entries, figures, out_pdf, tmp_dir)
        else:
            raise ValueError(
                f"Unknown engine '{engine}'. Choose 'auto', 'chromium', 'playwright', or 'weasyprint'."
            )

    reader = PdfReader(str(out_pdf))
    size_kb = out_pdf.stat().st_size / 1024.0
    print(f"PDF manual generated: {out_pdf} ({len(reader.pages)} pages, {size_kb:.1f} KB)")
    return out_pdf


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a standardized PAD French PDF user manual from manual_config.json/.yaml."
    )
    parser.add_argument(
        "--config",
        default=str(MODULE_DIR / "manual_config.example.json"),
        help="Path to manual_config.json or manual_config.yaml.",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output PDF file path (default: pdf_manual_generator/output/Manuel_Utilisateur_<app>.pdf).",
    )
    parser.add_argument(
        "--engine",
        default="auto",
        choices=["auto", "chromium", "playwright", "weasyprint"],
        help="PDF rendering engine (default: auto -> native Chrome/Edge CDP, fallback Playwright/WeasyPrint).",
    )
    args = parser.parse_args()
    generate_manual(config_path=args.config, output_path=args.output, engine=args.engine)


if __name__ == "__main__":
    main()
