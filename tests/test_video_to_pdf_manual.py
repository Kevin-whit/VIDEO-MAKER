"""End-to-End Test Suite for 'Convert Video Project to Editable PDF Manual'.

Verifies:
  1. Trigger button in Video Studio UI & editable staging controls in PDF Manual UI.
  2. Converting a sample video project (with both still PNGs and an MP4 video clip)
     into an editable PAD manual draft (`manual_config.json`) with automatic FFmpeg
     frame extraction and PAD-only logo branding.
  3. Editing the draft on the staging screen: replacing an image via a different video
     frame timestamp, swapping another image with a custom upload, adding an extra step
     & action, saving and reloading the draft.
  4. Generating the final PDF and confirming it contains the updated metadata, replaced
     images, added step, Sommaire, Table des figures, and PAD-only branding.
  5. Real-project smoke test on `gescie_v2` with zero regressions.

Run with:
    .\\.venv\\Scripts\\python.exe tests\\test_video_to_pdf_manual.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image, ImageChops

import app as studio_app
from pdf_manual_generator import screenshot_annotator, video_converter
from pdf_manual_generator.router import (
    DRAFTS_DIR,
    MODULE_DIR as PDF_MODULE_DIR,
    OUTPUT_DIR as PDF_OUTPUT_DIR,
    UPLOADS_DIR as PDF_UPLOADS_DIR,
    ConvertFromVideoRequest,
    ExtractVideoFrameRequest,
    _isolated_python as pdf_isolated_python,
    convert_video_project_to_manual,
    delete_manual_draft,
    extract_frame_from_video_clip,
    generate_pdf_manual,
    get_manual_draft,
    list_manual_drafts,
    list_video_project_clips,
    save_manual_draft,
)


def _make_two_phase_test_mp4(out_mp4: Path) -> None:
    """Create a 3-second MP4: blue frame for 0..1.5s, green frame for 1.5..3.0s."""
    ffmpeg = video_converter.find_ffmpeg()
    with tempfile.TemporaryDirectory(prefix="v2pdf_vid_") as tmp:
        tdir = Path(tmp)
        blue = Image.new("RGB", (640, 360), (30, 80, 200))
        green = Image.new("RGB", (640, 360), (20, 170, 90))
        # 10 fps -> 30 frames (frames 0..14 blue, frames 15..29 green)
        for i in range(30):
            (blue if i < 15 else green).save(tdir / f"f_{i:03d}.png")
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-framerate",
                "10",
                "-i",
                str(tdir / "f_%03d.png"),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "veryfast",
                str(out_mp4),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def _inspect_pdf(pdf_path: Path) -> dict:
    code = """
import json, sys
from pypdf import PdfReader

r = PdfReader(sys.argv[1])
text = "\\n".join((p.extract_text() or "") for p in r.pages)
imgs = sum(len(list(p.images)) for p in r.pages)
pmap = {p.indirect_reference.idnum: i + 1 for i, p in enumerate(r.pages)}
goto_targets = []
for pi in (1, 2):
    if pi < len(r.pages):
        for a in (r.pages[pi].get("/Annots") or []):
            ao = a.get_object()
            act = ao.get("/A")
            if act and act.get("/S") == "/GoTo" and isinstance(act.get("/D"), list):
                tgt = pmap.get(act["/D"][0].idnum)
                if tgt:
                    goto_targets.append(tgt)
print(json.dumps({"pages": len(r.pages), "images": imgs, "text": text, "goto_targets": goto_targets}))
""".strip()
    res = subprocess.run(
        [pdf_isolated_python(), "-c", code, str(pdf_path)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return json.loads(res.stdout)


class VideoToPdfManualE2ETest(unittest.TestCase):
    def test_01_ui_trigger_and_staging_controls_present(self) -> None:
        video_html = (REPO_ROOT / "static" / "index.html").read_text(encoding="utf-8")
        pdf_html = (PDF_MODULE_DIR / "ui" / "index.html").read_text(encoding="utf-8")

        self.assertIn("btnCreatePdfManual", video_html)
        self.assertIn("Create PDF Manual from Video", video_html)
        self.assertIn("/api/pdf-manual/convert-from-video", video_html)

        self.assertIn("btnSaveDraft", pdf_html)
        self.assertIn("draftSelect", pdf_html)
        self.assertIn("videoStagingBanner", pdf_html)
        self.assertIn("modalVideoFramePicker", pdf_html)
        self.assertIn("data-shot-video-frame", pdf_html)
        self.assertIn("data-shot-capture-swap", pdf_html)
        self.assertIn("data-move-mod-up", pdf_html)
        self.assertIn("data-move-act-up-m", pdf_html)
        self.assertIn("fStyleFont", pdf_html)
        self.assertIn("fStyleStepSize", pdf_html)
        self.assertIn("fStyleStepColor", pdf_html)
        self.assertIn("fStyleStepDesign", pdf_html)
        self.assertIn("liveStepsPreviewBox", pdf_html)
        self.assertIn("btnToolArrow", pdf_html)
        self.assertIn("data-act-mode-val", pdf_html)

    def test_01b_arrow_annotator_renders_colored_arrow(self) -> None:
        """screenshot_annotator draws directional arrows in the chosen color onto PNG screenshots."""
        with tempfile.TemporaryDirectory(prefix="v2pdf_arrow_") as tmp:
            raw_p = Path(tmp) / "raw.png"
            out_p = Path(tmp) / "ann.png"
            Image.new("RGB", (800, 450), (245, 248, 252)).save(raw_p)

            screenshot_annotator.annotate_screenshot(
                raw_p,
                out_p,
                callouts=[{"number": 1, "x": 150, "y": 120, "color": "#2563EB"}],
                arrows=[{"x1": 200, "y1": 200, "x2": 500, "y2": 200, "color": "#2563EB"}],
            )
            self.assertTrue(out_p.is_file())
            with Image.open(raw_p).convert("RGB") as a, Image.open(out_p).convert("RGB") as b:
                self.assertIsNotNone(ImageChops.difference(a, b).getbbox())
                # Midpoint of horizontal arrow shaft at (350, 200) should be blue (#2563EB)
                r, g, bl = b.getpixel((350, 200))
                self.assertGreater(bl, 180, f"Expected royal-blue arrow shaft at (350,200), got {(r, g, bl)}")
                self.assertLess(r, 90, f"Expected low R channel in royal-blue arrow, got {(r, g, bl)}")

    def test_02_e2e_convert_edit_replace_image_add_step_and_export_pdf(self) -> None:
        proj_name = "e2e_v2pdf_sample"
        draft_id = "e2e_v2pdf_sample_manual"
        proj_dir = studio_app.PROJECTS_DIR / proj_name
        created_uploads: list[Path] = []
        generated_pdf: Path | None = None

        try:
            if proj_dir.exists():
                shutil.rmtree(proj_dir, ignore_errors=True)
            delete_manual_draft(draft_id)

            # 1) Create sample Video Studio project with still PNGs + real MP4 clip
            (proj_dir / "media").mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (960, 540), (245, 247, 250)).save(proj_dir / "media" / "login_screen.png")
            Image.new("RGB", (960, 540), (230, 240, 252)).save(proj_dir / "media" / "dashboard.png")
            _make_two_phase_test_mp4(proj_dir / "media" / "courrier_demo.mp4")

            sample_project_json = {
                "output_file": "Sample_Demo.mp4",
                "media_dir": "media",
                "voice": "fr-FR-HenriNeural",
                "slides": [
                    {
                        "title": "Bienvenue sur PortDoc",
                        "media": "login_screen.png",
                        "footer_link": "Accès web : http://portdoc.pad.cm",
                        "script": "Bienvenue sur PortDoc, l'application de suivi documentaire du Port Autonome de Douala. Saisissez vos identifiants puis cliquez sur Connexion.",
                    },
                    {
                        "title": "Tableau de bord principal",
                        "media": "dashboard.png",
                        "script": "Le tableau de bord affiche les dossiers en cours, les alertes de délai et le menu latéral.",
                    },
                    {
                        "title": "Courrier : Enregistrement vidéo",
                        "media": "courrier_demo.mp4",
                        "script": "Ouvrez le module Courrier. Renseignez la référence et validez l'enregistrement.",
                    },
                    {
                        "title": "Clôture",
                        "card_blocks": ["PORTDOC v2", "Port Autonome de Douala"],
                        "script": "Merci pour votre attention.",
                    },
                ],
            }
            (proj_dir / f"{proj_name}.json").write_text(
                json.dumps(sample_project_json, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

            # 2) Trigger "Create PDF Manual from Video"
            conv = convert_video_project_to_manual(
                ConvertFromVideoRequest(project_name=proj_name, draft_id=draft_id)
            )
            self.assertEqual(conv["draft_id"], draft_id)
            self.assertEqual(conv["editor_url"], f"/pdf-manual?draft={draft_id}")
            self.assertTrue((DRAFTS_DIR / f"{draft_id}.json").is_file())

            cfg = conv["config"]
            self.assertEqual(cfg["logo_path"], "assets/pad_logo.png")
            self.assertEqual(cfg["recipient"], "PAD")
            self.assertEqual(cfg["source_video_project"], proj_name)
            self.assertFalse(cfg["include_general_features"])
            self.assertTrue(cfg["single_flow"])
            self.assertEqual(cfg["modules_section_title"], "Parcours applicatif")
            self.assertEqual(cfg["styling"]["steps_font_size_pt"], 12)
            self.assertEqual(cfg["styling"]["steps_design"], "tinted_card")

            # ONE single chronological module keeping ALL 3 content slides in exact video order!
            self.assertEqual(len(cfg["modules"]), 1)
            flow_mod = cfg["modules"][0]
            self.assertEqual(len(flow_mod["actions"]), 3)
            self.assertEqual(flow_mod["actions"][0]["title"], "Bienvenue sur PortDoc")
            self.assertEqual(flow_mod["actions"][0]["content_mode"], "description")
            self.assertEqual(flow_mod["actions"][0]["url"], "http://portdoc.pad.cm")
            self.assertEqual(flow_mod["actions"][1]["title"], "Tableau de bord principal")
            self.assertEqual(flow_mod["actions"][1]["content_mode"], "description")

            for act in flow_mod["actions"][:2]:
                for s in act["screenshots"]:
                    if s.get("path"):
                        created_uploads.append(PDF_MODULE_DIR / s["path"])

            # Slide 3 (MP4 video clip) stays cleanly at index 2 in exact order and defaults to steps mode
            vid_action = flow_mod["actions"][2]
            self.assertEqual(vid_action["title"], "Courrier : Enregistrement vidéo")
            self.assertEqual(vid_action["content_mode"], "steps")
            self.assertEqual(len(vid_action["screenshots"]), 1)
            initial_frame_rel = vid_action["screenshots"][0]["path"]
            initial_frame_abs = PDF_MODULE_DIR / initial_frame_rel
            self.assertTrue(initial_frame_abs.is_file())
            created_uploads.append(initial_frame_abs)
            self.assertEqual(vid_action["screenshots"][0]["source_video"]["media_name"], "courrier_demo.mp4")

            # Verify video clips listing API sees the clip
            clips_resp = list_video_project_clips(proj_name)
            self.assertEqual(len(clips_resp["clips"]), 1)
            self.assertEqual(clips_resp["clips"][0]["name"], "courrier_demo.mp4")

            # 3) Staging Editor Edits:
            #    a) Grab a different frame timestamp (t=2.2s, green phase vs t=1.0s blue phase)
            new_frame = extract_frame_from_video_clip(
                ExtractVideoFrameRequest(
                    project_name=proj_name,
                    media_name="courrier_demo.mp4",
                    timestamp_sec=2.2,
                )
            )
            new_frame_abs = PDF_MODULE_DIR / new_frame["path"]
            self.assertTrue(new_frame_abs.is_file())
            created_uploads.append(new_frame_abs)

            # Confirm the two extracted frames from different timestamps visually differ!
            with Image.open(initial_frame_abs).convert("RGB") as im_a, Image.open(new_frame_abs).convert("RGB") as im_b:
                self.assertIsNotNone(ImageChops.difference(im_a, im_b).getbbox())

            #    b) Customize font, step size, highlight color, design style, add arrow & callout, replace image, add step
            replacement_img = PDF_UPLOADS_DIR / "e2e_v2pdf_replacement.png"
            Image.new("RGB", (800, 450), (255, 240, 220)).save(replacement_img)
            created_uploads.append(replacement_img)

            cfg["app_name"] = "PORTDOC_E2E_EDITED"
            cfg["version"] = "2.1"
            cfg["styling"] = {
                "font_family": 'Verdana, Geneva, sans-serif',
                "steps_font_size_pt": 13,
                "steps_highlight_color": "#2563EB",
                "steps_design": "bold_banner",
            }
            vid_action["screenshots"][0]["path"] = new_frame["path"]
            vid_action["screenshots"][0]["caption"] = "Capture remplacée à 2.2s depuis la vidéo"
            vid_action["screenshots"][0]["arrows"] = [{"x1": 120, "y1": 100, "x2": 320, "y2": 180, "color": "#2563EB"}]
            vid_action["steps"].append("Étape supplémentaire ajoutée sur l'écran de prévisualisation : vérifier l'accusé de réception.")

            # Add an extra action using the replacement image
            flow_mod["actions"].append(
                {
                    "title": "Action ajoutée manuellement : Exporter le bordereau",
                    "actor": "Chef de Service",
                    "prerequisites": "Courrier validé",
                    "content_mode": "steps",
                    "description": "",
                    "steps": ["Cliquer sur Imprimer le bordereau de transmission."],
                    "screenshots": [
                        {
                            "path": "uploads/e2e_v2pdf_replacement.png",
                            "caption": "Image de remplacement personnalisée",
                            "callouts": [{"number": 1, "x": 400, "y": 225}],
                            "arrows": [{"x1": 220, "y1": 140, "x2": 370, "y2": 210}],
                        }
                    ],
                    "final_result": "Le bordereau PDF est téléchargé.",
                }
            )

            # 4) Save Draft & Verify Reload Round-Trip
            save_res = save_manual_draft(draft_id, cfg)
            self.assertTrue(save_res["saved"])
            drafts = list_manual_drafts()["drafts"]
            self.assertTrue(any(d["draft_id"] == draft_id for d in drafts))
            reloaded = get_manual_draft(draft_id)["config"]
            self.assertEqual(reloaded["app_name"], "PORTDOC_E2E_EDITED")
            self.assertEqual(len(reloaded["modules"][0]["actions"]), 4)

            # 5) Generate Final PDF & Verify Streamlined Single-Flow Structure + All Edits Present
            pdf_res = generate_pdf_manual(reloaded)
            generated_pdf = PDF_OUTPUT_DIR / pdf_res["filename"]
            self.assertTrue(generated_pdf.is_file())

            info = _inspect_pdf(generated_pdf)
            self.assertGreaterEqual(info["pages"], 4)
            self.assertGreaterEqual(info["images"], 4)
            txt = info["text"]
            self.assertIn("PORTDOC_E2E_EDITED", txt)
            self.assertIn("Sommaire", txt)
            self.assertIn("Table des figures", txt)
            self.assertIn("1. Introduction", txt)
            self.assertIn("2. Parcours applicatif", txt)
            self.assertIn("2.1 Bienvenue sur PortDoc", txt)
            self.assertIn("2.3 Courrier : Enregistrement vidéo", txt)
            self.assertNotIn("2.1 Parcours applicatif", txt)
            self.assertNotIn("Annexe — Profil type d'utilisateur", txt)
            self.assertNotIn("Fonctionnalités générales", txt)
            self.assertIn("Bonne compréhension et bonne prise en main", " ".join(txt.split()))
            self.assertIn("description de l'écran", txt.lower())
            self.assertIn("étapes à suivre", txt.lower())
            self.assertIn("Capture remplacée à 2.2s depuis la vidéo", txt)
            self.assertIn("Étape supplémentaire ajoutée sur l'écran de prévisualisation", txt)
            self.assertIn("Action ajoutée manuellement : Exporter le bordereau", txt)
            self.assertIn("Image de remplacement personnalisée", txt)
            self.assertIn("PAD", txt)
            self.assertNotIn("@@", txt, "Final PDF must contain zero @@anchor@@ text tokens.")
            self.assertGreaterEqual(
                len(info["goto_targets"]),
                8,
                f"Expected clickable GoTo links in Sommaire & Table des figures, got {info['goto_targets']}",
            )
            for forbidden in ("Powered by", "Vendor Corp", "Antigravity"):
                self.assertNotIn(forbidden.lower(), txt.lower())
        finally:
            delete_manual_draft(draft_id)
            if proj_dir.exists():
                shutil.rmtree(proj_dir, ignore_errors=True)
            if generated_pdf and generated_pdf.exists():
                generated_pdf.unlink()
            for up in created_uploads:
                if up.exists():
                    up.unlink()

    def test_03_smoke_convert_existing_gescie_v2_project(self) -> None:
        """Smoke-test converting the real existing `gescie_v2` video project with zero regressions."""
        with tempfile.TemporaryDirectory(prefix="smoke_gescie_uploads_") as tmp_uploads:
            cfg = video_converter.convert_video_project_to_manual_config(
                project_name="gescie_v2",
                projects_dir=REPO_ROOT / "projects",
                uploads_dir=Path(tmp_uploads),
            )
            self.assertEqual(cfg["logo_path"], "assets/pad_logo.png")
            self.assertEqual(cfg["recipient"], "PAD")
            self.assertFalse(cfg["include_general_features"])
            self.assertTrue(cfg["single_flow"])
            self.assertEqual(len(cfg["modules"]), 1)
            self.assertIn("pad.cm", cfg["modules"][0]["actions"][0]["url"])
            # Confirm converted images were materialized in the isolated temp dir
            for a in cfg["modules"][0]["actions"]:
                for s in a["screenshots"]:
                    if s.get("path"):
                        fname = Path(s["path"]).name
                        self.assertTrue((Path(tmp_uploads) / fname).is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
