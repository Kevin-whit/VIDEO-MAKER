"""One-Click Markdown / Wiki.js ZIP Exporter for PAD User Manuals.

Generates a clean, self-contained `.zip` bundle containing:
  - `manual.md` (Wiki.js-ready Markdown with YAML frontmatter, Sommaire anchor links,
    Table des figures, metadata/version table, modules/actions, and relative image links)
  - `images/` (all referenced annotated/clean PNGs plus `pad_logo.png`)

Strictly enforces PAD-only branding (zero third-party vendor names or watermarks).
"""

from __future__ import annotations

import re
import shutil
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from typing import Any

from pdf_manual_generator.screenshot_annotator import annotate_screenshot


def _slugify_anchor(text: str) -> str:
    """Create a Wiki.js / GitHub-compatible lowercase ASCII heading anchor."""
    norm = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9\s-]", "", norm).strip().lower()
    slug = re.sub(r"[\s_-]+", "-", slug)
    return slug or "section"


def _safe_filename(name: str, fallback: str = "image.png") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", (name or "").strip()).strip("_")
    return cleaned or fallback


def _resolve_asset(raw_path: str | None, module_dir: Path) -> Path | None:
    if not raw_path:
        return None
    p = Path(raw_path)
    candidates = [p if p.is_absolute() else (module_dir / p), module_dir / p]
    for cand in candidates:
        resolved = cand.resolve()
        if resolved.is_file():
            return resolved
    return None


def _md_escape_cell(val: Any) -> str:
    return str(val or "").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def export_manual_markdown_zip(
    config: dict[str, Any],
    *,
    module_dir: Path,
    output_dir: Path,
) -> dict[str, Any]:
    """Export a PAD manual configuration into a Wiki.js-ready Markdown + images ZIP archive."""
    app_name = str(config.get("app_name") or "Application").strip() or "Application"
    manual_title = str(config.get("manual_title") or f"Manuel utilisateur – {app_name}").strip()
    subtitle = str(config.get("subtitle") or "").strip()
    recipient = str(config.get("recipient") or "PAD").strip() or "PAD"
    version = str(config.get("version") or "1.0").strip()
    date_str = str(config.get("date") or "").strip()
    styling = config.get("styling") or {}
    default_badge_color = str(styling.get("steps_highlight_color") or "#EA580C").strip()

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", app_name).strip("_") or "Manuel"
    output_dir.mkdir(parents=True, exist_ok=True)
    zip_filename = f"Manuel_Utilisateur_{slug}_wiki.zip"
    zip_path = (output_dir / zip_filename).resolve()

    include_general = config.get("include_general_features")
    if include_general is None:
        include_general = True
    include_general = bool(include_general)

    raw_modules = config.get("modules") or []
    single_flow = bool(config.get("single_flow")) or (not include_general and len(raw_modules) == 1)
    modules_sec_num = 3 if include_general else 2
    annex_sec_num = 4 if include_general else 3
    modules_sec_title = str(
        config.get("modules_section_title")
        or ("Modules et actions métier" if include_general else "Parcours applicatif")
    ).strip()

    include_annexe = config.get("include_annexe")
    if include_annexe is None:
        include_annexe = bool(config.get("user_profile_actions")) and not single_flow
    include_annexe = bool(include_annexe)

    with tempfile.TemporaryDirectory(prefix="pad_md_export_") as tmp_str:
        tmp_dir = Path(tmp_str)
        img_out_dir = tmp_dir / "images"
        img_out_dir.mkdir(parents=True, exist_ok=True)

        exported_images: dict[str, Path] = {}
        figures: list[dict[str, Any]] = []
        toc_lines: list[str] = []

        # 1. PAD Logo (strictly PAD logo only)
        logo_rel = ""
        logo_src = _resolve_asset(config.get("logo_path") or "assets/pad_logo.png", module_dir)
        if logo_src and logo_src.is_file():
            logo_name = "pad_logo" + (logo_src.suffix.lower() or ".png")
            logo_dst = img_out_dir / logo_name
            shutil.copy2(logo_src, logo_dst)
            exported_images[f"images/{logo_name}"] = logo_dst
            logo_rel = f"images/{logo_name}"

        def register_image(spec: dict[str, Any] | str | None, default_caption: str) -> dict[str, Any] | None:
            if not spec:
                return None
            if isinstance(spec, str):
                raw_p = spec
                caption = default_caption
                callouts: list[dict[str, Any]] = []
                arrows: list[dict[str, Any]] = []
                badge_color = default_badge_color
            else:
                raw_p = str(spec.get("path") or spec.get("image") or "").strip()
                caption = str(spec.get("caption") or default_caption).strip()
                callouts = spec.get("callouts") or []
                arrows = spec.get("arrows") or []
                badge_color = str(spec.get("badge_color") or default_badge_color).strip()

            src = _resolve_asset(raw_p, module_dir)
            if not src or not src.is_file():
                return None

            num = len(figures) + 1
            ext = ".png" if (callouts or arrows) else (src.suffix.lower() or ".png")
            base_stem = _safe_filename(src.stem, f"figure_{num:02d}")[:48]
            out_name = f"fig_{num:02d}_{base_stem}{ext}"
            dst = img_out_dir / out_name

            if callouts or arrows:
                annotate_screenshot(
                    input_path=src,
                    output_path=dst,
                    callouts=callouts,
                    arrows=arrows,
                    badge_color=badge_color or "#EA580C",
                )
            else:
                shutil.copy2(src, dst)

            rel_img = f"images/{out_name}"
            exported_images[rel_img] = dst
            fig = {"number": num, "caption": caption, "rel_path": rel_img}
            figures.append(fig)
            return fig

        # Build body sections first so Sommaire & Table des figures are 100% populated
        body_sections: list[str] = []

        # --- Section 1: Introduction ---
        h1_intro = "1. Introduction"
        toc_lines.append(f"- [{h1_intro}](#{_slugify_anchor(h1_intro)})")
        intro_raw = config.get("introduction") or ""
        if isinstance(intro_raw, dict):
            intro_text = intro_raw.get("summary") or intro_raw.get("text") or ""
            intro_paras = (
                intro_text if isinstance(intro_text, list) else [p.strip() for p in str(intro_text).split("\n\n") if p.strip()]
            )
            intro_objs = intro_raw.get("objectives") or []
        elif isinstance(intro_raw, list):
            intro_paras = [str(p).strip() for p in intro_raw if str(p).strip()]
            intro_objs = []
        else:
            intro_paras = [p.strip() for p in str(intro_raw).split("\n\n") if p.strip()]
            intro_objs = config.get("introduction_objectives") or []

        sec1_lines = [f"## {h1_intro}", ""]
        for p in intro_paras:
            sec1_lines.append(p)
            sec1_lines.append("")
        if intro_objs:
            sec1_lines.append("**Objectifs :**")
            sec1_lines.append("")
            for obj in intro_objs:
                sec1_lines.append(f"- {obj}")
            sec1_lines.append("")
        body_sections.append("\n".join(sec1_lines).rstrip())

        # --- Section 2 (optional): Fonctionnalités générales ---
        if include_general:
            gf = config.get("general_features") or {}
            login = gf.get("login") or {}
            overview = gf.get("interface_overview") or {}
            toolbar = gf.get("toolbar_legend") or []

            h_gf = "2. Fonctionnalités générales"
            toc_lines.append(f"- [{h_gf}](#{_slugify_anchor(h_gf)})")
            gf_lines = [f"## {h_gf}", ""]

            h_login = "2.1 Accès et connexion à l'application"
            toc_lines.append(f"  - [{h_login}](#{_slugify_anchor(h_login)})")
            gf_lines.append(f"### {h_login}")
            gf_lines.append("")
            if login.get("url"):
                gf_lines.append(f"**Accès web :** `{login['url']}`")
                gf_lines.append("")
            if login.get("description"):
                gf_lines.append(str(login["description"]).strip())
                gf_lines.append("")
            for idx_s, st in enumerate(login.get("steps") or [], start=1):
                gf_lines.append(f"{idx_s}. {st}")
            if login.get("steps"):
                gf_lines.append("")
            login_fig = register_image(login.get("screenshot"), "Écran de connexion à l'application")
            if login_fig:
                gf_lines.append(f"![Figure {login_fig['number']} : {login_fig['caption']}]({login_fig['rel_path']})")
                gf_lines.append(f"*Figure {login_fig['number']} : {login_fig['caption']}*")
                gf_lines.append("")

            h_ov = "2.2 Présentation de l'interface principale"
            toc_lines.append(f"  - [{h_ov}](#{_slugify_anchor(h_ov)})")
            gf_lines.append(f"### {h_ov}")
            gf_lines.append("")
            if overview.get("intro"):
                gf_lines.append(str(overview["intro"]).strip())
                gf_lines.append("")
            for lbl, key in (
                ("En-tête d'informations générales", "general_info_header"),
                ("Menu principal", "main_menu"),
                ("Accès rapides", "quick_links"),
            ):
                if overview.get(key):
                    gf_lines.append(f"- **{lbl} :** {overview[key]}")
            gf_lines.append("")
            ov_fig = register_image(overview.get("screenshot"), "Interface principale de l'application")
            if ov_fig:
                gf_lines.append(f"![Figure {ov_fig['number']} : {ov_fig['caption']}]({ov_fig['rel_path']})")
                gf_lines.append(f"*Figure {ov_fig['number']} : {ov_fig['caption']}*")
                gf_lines.append("")

            if toolbar:
                h_tb = "2.3 Légende des icônes et outils"
                toc_lines.append(f"  - [{h_tb}](#{_slugify_anchor(h_tb)})")
                gf_lines.append(f"### {h_tb}")
                gf_lines.append("")
                gf_lines.append("| Icône / Bouton | Description |")
                gf_lines.append("|---|---|")
                for row in toolbar:
                    gf_lines.append(f"| {_md_escape_cell(row.get('icon') or row.get('label'))} | {_md_escape_cell(row.get('description'))} |")
                gf_lines.append("")

            body_sections.append("\n".join(gf_lines).rstrip())

        # --- Modules / Parcours applicatif ---
        h_mods = f"{modules_sec_num}. {modules_sec_title}"
        toc_lines.append(f"- [{h_mods}](#{_slugify_anchor(h_mods)})")
        mod_lines = [f"## {h_mods}", ""]

        for m_idx, mod in enumerate(raw_modules, start=1):
            mod_name = str(mod.get("name") or f"Module {m_idx}").strip()
            if not single_flow:
                h_mod = f"{modules_sec_num}.{m_idx} {mod_name}"
                toc_lines.append(f"  - [{h_mod}](#{_slugify_anchor(h_mod)})")
                mod_lines.append(f"### {h_mod}")
                mod_lines.append("")

            if mod.get("context"):
                mod_lines.append(f"> {str(mod['context']).strip()}")
                mod_lines.append("")
            actors = mod.get("actors") or []
            if actors:
                mod_lines.append(f"**Acteurs impliqués :** {', '.join(str(a) for a in actors)}")
                mod_lines.append("")
            wf = mod.get("workflow_steps") or []
            if wf:
                mod_lines.append("**Étapes du parcours :** " + " → ".join(f"`{w}`" for w in wf))
                mod_lines.append("")

            for a_idx, act in enumerate(mod.get("actions") or [], start=1):
                act_title = str(act.get("title") or f"Action {a_idx}").strip()
                act_num = f"{modules_sec_num}.{a_idx}" if single_flow else f"{modules_sec_num}.{m_idx}.{a_idx}"
                h_act = f"{act_num} {act_title}"
                indent = "  " if single_flow else "    "
                toc_lines.append(f"{indent}- [{h_act}](#{_slugify_anchor(h_act)})")
                hashes = "###" if single_flow else "####"
                mod_lines.append(f"{hashes} {h_act}")
                mod_lines.append("")

                meta_bits: list[str] = []
                if act.get("actor"):
                    meta_bits.append(f"**Acteur :** {act['actor']}")
                prereq = str(act.get("prerequisites") or "Ø").strip() or "Ø"
                meta_bits.append(f"**Prérequis :** {prereq}")
                mod_lines.append(" · ".join(meta_bits))
                mod_lines.append("")

                if act.get("url"):
                    mod_lines.append(f"**Accès web :** `{act['url']}`")
                    mod_lines.append("")

                content_mode = str(act.get("content_mode") or "steps").strip().lower()
                if content_mode == "description":
                    desc_txt = str(act.get("description") or " ".join(act.get("steps") or [])).strip()
                    if desc_txt:
                        mod_lines.append(desc_txt)
                        mod_lines.append("")
                else:
                    steps = [str(s).strip() for s in (act.get("steps") or []) if str(s).strip()]
                    if steps:
                        mod_lines.append("**Étapes à suivre :**")
                        mod_lines.append("")
                        for s_idx, st in enumerate(steps, start=1):
                            mod_lines.append(f"{s_idx}. {st}")
                        mod_lines.append("")

                for shot in act.get("screenshots") or []:
                    fig = register_image(shot, act_title)
                    if fig:
                        mod_lines.append(f"![Figure {fig['number']} : {fig['caption']}]({fig['rel_path']})")
                        mod_lines.append(f"*Figure {fig['number']} : {fig['caption']}*")
                        mod_lines.append("")

                if act.get("final_result"):
                    mod_lines.append(f"> **Résultat final :** {str(act['final_result']).strip()}")
                    mod_lines.append("")

        body_sections.append("\n".join(mod_lines).rstrip())

        # --- Optional Annexe ---
        profile_rows = config.get("user_profile_actions") or []
        if include_annexe and profile_rows:
            h_ann = f"{annex_sec_num}. Annexe — Profil type d'utilisateur"
            toc_lines.append(f"- [{h_ann}](#{_slugify_anchor(h_ann)})")
            ann_lines = [
                f"## {h_ann}",
                "",
                "| Module | Sous-module | Action |",
                "|---|---|---|",
            ]
            for row in profile_rows:
                ann_lines.append(
                    f"| {_md_escape_cell(row.get('module'))} | {_md_escape_cell(row.get('sub_module') or row.get('submodule'))} | {_md_escape_cell(row.get('action'))} |"
                )
            body_sections.append("\n".join(ann_lines))

        # --- Closing Note ---
        closing = config.get("closing_page") or {}
        if closing.get("enabled", True):
            closing_title = str(closing.get("title") or "Bonne compréhension et bonne prise en main !").strip()
            closing_msg = str(
                closing.get("message")
                or f"Merci d'avoir consulté ce manuel utilisateur. Nous vous souhaitons une excellente prise en main de {app_name}."
            ).strip()
            closing_support = str(
                closing.get("support_note")
                or "Pour toute assistance, veuillez contacter la Direction des Systèmes d'Information (PAD)."
            ).strip()
            body_sections.append(
                "\n".join(
                    [
                        "---",
                        "",
                        f"### {closing_title}",
                        "",
                        closing_msg,
                        "",
                        f"*{closing_support}*",
                    ]
                )
            )

        # Assemble final Wiki.js-ready manual.md
        version_history = config.get("version_history") or [
            {
                "version": version,
                "date": date_str,
                "author": "Direction des Systèmes d'Information (PAD)",
                "description": "Création du manuel utilisateur.",
            }
        ]

        header_lines: list[str] = [
            "---",
            f'title: "{manual_title.replace(chr(34), chr(39))}"',
            f'description: "{(subtitle or manual_title).replace(chr(34), chr(39))}"',
            "published: true",
            f"tags: pad, manuel-utilisateur, {slug.lower()}",
            "---",
            "",
        ]
        if logo_rel:
            header_lines.append(f"![Port Autonome de Douala (PAD)]({logo_rel})")
            header_lines.append("")
        header_lines.append(f"# {manual_title}")
        if subtitle:
            header_lines.append(f"*{subtitle}*")
        header_lines.extend(
            [
                "",
                f"- **Adressé à :** {recipient}",
                f"- **Version :** {version}",
                f"- **Date :** {date_str or '—'}",
                "",
                "### Historique des versions",
                "",
                "| Version n° | Date | Auteur | Description |",
                "|---|---|---|---|",
            ]
        )
        for vh in version_history:
            header_lines.append(
                f"| {_md_escape_cell(vh.get('version'))} | {_md_escape_cell(vh.get('date'))} | {_md_escape_cell(vh.get('author'))} | {_md_escape_cell(vh.get('description'))} |"
            )

        header_lines.extend(["", "## Sommaire", ""])
        header_lines.extend(toc_lines)

        if figures:
            header_lines.extend(["", "## Table des figures", ""])
            for fig in figures:
                header_lines.append(f"- **Figure {fig['number']}** — {fig['caption']} (`{fig['rel_path']}`)")

        header_lines.extend(["", "---", ""])

        md_content = "\n".join(header_lines) + "\n\n".join(body_sections) + "\n"
        md_file = tmp_dir / "manual.md"
        md_file.write_text(md_content, encoding="utf-8")

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.write(md_file, arcname="manual.md")
            for arc_rel, src_file in exported_images.items():
                zf.write(src_file, arcname=arc_rel)

    return {
        "filename": zip_filename,
        "zip_path": str(zip_path),
        "size_kb": round(zip_path.stat().st_size / 1024.0, 1),
        "images_count": len(exported_images),
        "figures_count": len(figures),
    }
