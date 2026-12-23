"""Functional & End-to-End (E2E) Test Suite for:
  1. Startup 3-Module Selector
  2. Interactive Capture Studio (annotator, manifest, live Chromium hover-capture & video recording)
  3. PDF Manual Generator (PAD-only branding, Sommaire, Table des figures, Capture Studio import)
  4. Video Generator (Capture Studio import + zero-regression check on existing gescie_v2 workflow)

Run with:
    .\\.venv\\Scripts\\python.exe tests\\test_e2e_modules.py
"""

from __future__ import annotations

import functools
import http.server
import json
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image, ImageChops

import app as studio_app
import build_video
from capture_studio import annotator, session_manager
from capture_studio.browser_controller import CaptureBrowserController
from capture_studio.router import (
    ImportIntoVideoRequest,
    ImportVideoItem,
    get_capture_session,
    import_into_video_project,
    list_capture_sessions,
)
from pdf_manual_generator.router import (
    ImportCaptureManualRequest,
    MODULE_DIR as PDF_MODULE_DIR,
    OUTPUT_DIR as PDF_OUTPUT_DIR,
    UPLOADS_DIR as PDF_UPLOADS_DIR,
    _isolated_python as pdf_isolated_python,
    generate_pdf_manual,
    get_example_config,
    import_capture_session_for_manual,
    list_capture_sessions_for_manual,
    serve_pdf_manual_ui,
)


TEST_HTML_PAGE = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8" />
  <title>GESCIE Test Portal</title>
  <style>
    body { font-family: Segoe UI, sans-serif; margin: 0; background: #f8fafc; color: #0f172a; }
    header { background: #0f2a4a; color: #fff; padding: 18px 28px; display: flex; justify-content: space-between; align-items: center; }
    main { padding: 36px; display: flex; gap: 24px; }
    .card { background: #fff; border: 1px solid #cbd5e1; border-radius: 12px; padding: 24px; width: 380px; }
    button { background: #1d4ed8; color: #fff; border: none; border-radius: 8px; padding: 12px 20px; font-size: 15px; font-weight: 600; cursor: pointer; }
    #nav-dashboard { background: #0f766e; }
    #status { margin-top: 16px; font-size: 14px; color: #334155; }
  </style>
</head>
<body>
  <header>
    <h1>GESCIE — Port Autonome de Douala (Page de Test)</h1>
    <button id="nav-dashboard" aria-label="Tableau de bord">Tableau de bord</button>
  </header>
  <main>
    <div class="card">
      <h2>Connexion Utilisateur</h2>
      <p>Interface de démonstration pour test automatisé Capture Studio.</p>
      <button id="btn-login" aria-label="Se connecter">Se connecter</button>
      <div id="status">Prêt</div>
    </div>
  </main>
  <script>
    document.getElementById('btn-login').addEventListener('click', () => {
      document.getElementById('status').textContent = 'Connexion validée';
    });
    document.getElementById('nav-dashboard').addEventListener('click', () => {
      document.getElementById('status').textContent = 'Tableau de bord ouvert';
    });
  </script>
</body>
</html>
"""


def _inspect_pdf_via_isolated_venv(pdf_path: Path) -> dict:
    """Use pdf_manual_generator/.venv pypdf to extract page count, text, and embedded image count."""
    code = (
        "import json, sys; from pypdf import PdfReader; "
        "r = PdfReader(sys.argv[1]); "
        "text = '\\n'.join((p.extract_text() or '') for p in r.pages); "
        "imgs = sum(len(list(p.images)) for p in r.pages); "
        "print(json.dumps({'pages': len(r.pages), 'images': imgs, 'text': text}))"
    )
    res = subprocess.run(
        [pdf_isolated_python(), "-c", code, str(pdf_path)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return json.loads(res.stdout)


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


class StudioModulesTestSuite(unittest.TestCase):
    """Functional and End-to-End test suite across all three Studio modules."""

    # ------------------------------------------------------------------
    # FUNCTIONAL TESTS
    # ------------------------------------------------------------------

    def test_func_01_annotator_draws_numbered_badges(self) -> None:
        """Capture Studio annotator draws crisp orange/red numbered callout badges & highlight boxes."""
        with tempfile.TemporaryDirectory(prefix="cs_annot_test_") as tmp:
            raw_png = Path(tmp) / "raw.png"
            ann_png = Path(tmp) / "annotated.png"
            Image.new("RGB", (960, 540), (240, 244, 248)).save(raw_png)

            callouts = [
                {"num": 1, "x": 220, "y": 160, "box": [120, 140, 260, 210]},
                {"num": 2, "x": 640, "y": 320, "box": [520, 300, 680, 370]},
            ]
            out = annotator.annotate_capture(raw_png, ann_png, callouts)
            self.assertTrue(out.exists())

            with Image.open(raw_png).convert("RGB") as im_raw, Image.open(ann_png).convert("RGB") as im_ann:
                self.assertEqual(im_raw.size, im_ann.size)
                diff = ImageChops.difference(im_raw, im_ann)
                self.assertIsNotNone(diff.getbbox(), "Annotated image should visually differ from raw image.")

                # Sample ring region of badge #1 (radius 18 -> offset 10px from center is solid #EA580C orange)
                r, g, b = im_ann.getpixel((230, 160))
                self.assertGreater(r, 180, f"Expected orange-red R channel in badge, got {(r, g, b)}")
                self.assertLess(b, 90, f"Expected low B channel in orange badge, got {(r, g, b)}")

    def test_func_02_manifest_written_and_parsed_by_both_pickers(self) -> None:
        """session_manifest.json is written and parsed cleanly by Video Generator & PDF Manual pickers."""
        sess_name = "test_manifest_roundtrip"
        try:
            session_manager.delete_session(sess_name)
            session_manager.create_or_load_session(sess_name, "http://127.0.0.1/demo")
            sdir = session_manager.session_dir(sess_name)

            raw_p = sdir / "screenshots" / "step_01_raw.png"
            ann_p = sdir / "screenshots" / "step_01_annotated.png"
            Image.new("RGB", (640, 360), (220, 230, 240)).save(raw_p)
            annotator.annotate_capture(raw_p, ann_p, [{"num": 1, "x": 320, "y": 180}])

            session_manager.add_screenshot_step(
                sess_name,
                title="Cliquer sur Connexion",
                description="Ouvre la session utilisateur.",
                element_label="Connexion",
                selector="#btn-login",
                bbox=[100, 100, 240, 150],
                callout={"num": 1, "x": 236, "y": 96},
                raw_rel="screenshots/step_01_raw.png",
                annotated_rel="screenshots/step_01_annotated.png",
            )

            # 1) Video Generator picker endpoint
            vid_list = list_capture_sessions()["sessions"]
            self.assertTrue(any(s["session_name"] == sess_name for s in vid_list))
            vid_detail = get_capture_session(sess_name)
            self.assertEqual(len(vid_detail["steps"]), 1)
            self.assertEqual(vid_detail["steps"][0]["title"], "Cliquer sur Connexion")
            self.assertIn("/api/capture/sessions/", vid_detail["steps"][0]["annotated_url"])

            # 2) PDF Manual Generator picker endpoint
            pdf_list = list_capture_sessions_for_manual()["sessions"]
            matched = [s for s in pdf_list if s["session_name"] == sess_name]
            self.assertEqual(len(matched), 1)
            self.assertEqual(len(matched[0]["steps"]), 1)
            self.assertEqual(matched[0]["steps"][0]["element_label"], "Connexion")
        finally:
            session_manager.delete_session(sess_name)

    def test_func_03_pdf_manual_pad_logo_toc_figures_and_no_vendor(self) -> None:
        """PDF Manual Generator produces valid PDF with PAD logo only, Sommaire, Table des figures & actions."""
        example_cfg = get_example_config()
        example_cfg["app_name"] = "TEST_FUNC_PAD_Manual"
        out_pdf_name = None
        try:
            res = generate_pdf_manual(example_cfg)
            out_pdf_name = res["filename"]
            pdf_path = PDF_OUTPUT_DIR / out_pdf_name
            self.assertTrue(pdf_path.exists())
            self.assertGreater(pdf_path.stat().st_size, 20_000)

            info = _inspect_pdf_via_isolated_venv(pdf_path)
            self.assertGreaterEqual(info["pages"], 4)
            self.assertGreaterEqual(info["images"], 2, "Expected PAD logo and embedded screenshots in PDF.")
            txt = info["text"]
            self.assertIn("Sommaire", txt)
            self.assertIn("Table des figures", txt)
            self.assertIn("PAD", txt)
            self.assertIn("Manuel utilisateur", txt)
            # Ensure zero third-party vendor watermarks
            for forbidden in ("Powered by", "Vendor Corp", "Acme Software", "Antigravity"):
                self.assertNotIn(forbidden.lower(), txt.lower())
        finally:
            if out_pdf_name:
                p = PDF_OUTPUT_DIR / out_pdf_name
                if p.exists():
                    p.unlink()

    # ------------------------------------------------------------------
    # END-TO-END (E2E) TESTS
    # ------------------------------------------------------------------

    def test_e2e_01_startup_launcher_renders_three_buttons(self) -> None:
        """Startup Module Selector renders all 3 module cards and every module has a Back to Home button."""
        launcher_resp = studio_app.serve_launcher()
        launcher_html = Path(launcher_resp.path).read_text(encoding="utf-8")
        self.assertIn('href="/video"', launcher_html)
        self.assertIn('href="/pdf-manual"', launcher_html)
        self.assertIn('href="/capture-studio"', launcher_html)
        self.assertIn("Video Generator", launcher_html)
        self.assertIn("PDF Manual Generator", launcher_html)
        self.assertIn("Capture Studio", launcher_html)

        # Verify each module's UI loads and includes a Back to Home link
        video_html = Path(studio_app.serve_video_studio().path).read_text(encoding="utf-8")
        pdf_html = Path(serve_pdf_manual_ui().path).read_text(encoding="utf-8")
        capture_html = (REPO_ROOT / "capture_studio" / "ui" / "index.html").read_text(encoding="utf-8")

        for name, html_src in (("video", video_html), ("pdf", pdf_html), ("capture", capture_html)):
            self.assertIn('href="/"', html_src, f"Module '{name}' missing Back to Home link.")

        # Verify both modules contain the Capture Studio picker button
        self.assertIn("Import from Capture Studio", pdf_html)
        self.assertIn("Import from Capture Studio", video_html)

    def test_e2e_02_full_capture_to_pdf_and_video_zero_regression(self) -> None:
        """Full E2E flow:
        1) Launch temporary local HTML page and drive Capture Studio (2 hover-annotated screenshots + 3.5s video with 2 markers)
        2) Import session into PDF Manual Generator and build complete PDF
        3) Import session into Video Generator (temp project) AND verify existing gescie_v2 workflow has zero regressions.
        """
        e2e_session = "e2e_capture_test"
        e2e_video_proj = "e2e_video_test"
        generated_pdf_path: Path | None = None
        copied_pdf_uploads: list[Path] = []
        ctrl = CaptureBrowserController()

        with tempfile.TemporaryDirectory(prefix="cs_e2e_web_") as web_tmp:
            (Path(web_tmp) / "index.html").write_text(TEST_HTML_PAGE, encoding="utf-8")
            handler = functools.partial(_QuietHandler, directory=web_tmp)
            httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
            port = httpd.server_address[1]
            srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            srv_thread.start()
            target_url = f"http://127.0.0.1:{port}/index.html"

            try:
                session_manager.delete_session(e2e_session)
                e2e_proj_dir = studio_app.PROJECTS_DIR / e2e_video_proj
                if e2e_proj_dir.exists():
                    shutil.rmtree(e2e_proj_dir, ignore_errors=True)

                # --- A) Capture Studio: Open local test page, hover + capture 2 annotated screenshots ---
                st = ctrl.open_url(e2e_session, target_url, hover_enabled=True, headless=True)
                self.assertTrue(st["browser_open"])

                hover1 = ctrl.hover_selector("#btn-login")
                self.assertIsNotNone(hover1)
                step1 = ctrl.capture_step(
                    title="Connexion à l'application",
                    description="Cliquer sur le bouton Se connecter pour ouvrir la session.",
                )

                hover2 = ctrl.hover_selector("#nav-dashboard")
                self.assertIsNotNone(hover2)
                step2 = ctrl.capture_step(
                    title="Ouvrir le tableau de bord",
                    description="Cliquer sur Tableau de bord dans le bandeau supérieur.",
                )

                sdir = session_manager.session_dir(e2e_session)
                for step in (step1, step2):
                    raw_f = sdir / step["raw_screenshot"]
                    ann_f = sdir / step["annotated_screenshot"]
                    self.assertTrue(raw_f.exists(), f"Missing raw screenshot: {raw_f}")
                    self.assertTrue(ann_f.exists(), f"Missing annotated screenshot: {ann_f}")
                    with Image.open(raw_f).convert("RGB") as a, Image.open(ann_f).convert("RGB") as b:
                        self.assertIsNotNone(ImageChops.difference(a, b).getbbox())

                # --- B) Capture Studio: Record 3.5s video clip with 2 synchronized step markers ---
                ctrl.start_recording()
                ctrl.mark_step("Étape 1 : Connexion", "Démonstration de l'écran de connexion.")
                time.sleep(1.7)
                ctrl.hover_selector("#nav-dashboard")
                ctrl.mark_step("Étape 2 : Tableau de bord", "Navigation vers le tableau de bord.")
                time.sleep(1.8)
                rec = ctrl.stop_recording()
                ctrl.close()

                self.assertGreaterEqual(rec["duration_sec"], 3.0)
                self.assertEqual(len(rec["markers"]), 2)
                full_mp4 = sdir / rec["full_clip"]
                self.assertTrue(full_mp4.exists() and full_mp4.stat().st_size > 2000)
                for mk in rec["markers"]:
                    self.assertIsNotNone(mk["start_sec"])
                    self.assertIsNotNone(mk["end_sec"])
                    self.assertGreater(mk["end_sec"], mk["start_sec"])
                    clip_file = sdir / mk["clip_path"]
                    self.assertTrue(clip_file.exists() and clip_file.stat().st_size > 1000)

                # --- C) PDF Manual Generator: Picker sees session -> Import -> Generate complete PDF ---
                pdf_sessions = list_capture_sessions_for_manual()["sessions"]
                self.assertTrue(any(s["session_name"] == e2e_session for s in pdf_sessions))

                imported_manual = import_capture_session_for_manual(
                    ImportCaptureManualRequest(
                        session_name=e2e_session,
                        step_numbers=[1, 2],
                        module_name="Parcours E2E Capture Studio",
                    )
                )
                self.assertEqual(imported_manual["logo_path"], "assets/pad_logo.png")
                self.assertEqual(len(imported_manual["module"]["actions"]), 2)
                for rel_up in imported_manual["copied_paths"]:
                    up_file = PDF_MODULE_DIR / rel_up
                    self.assertTrue(up_file.exists())
                    copied_pdf_uploads.append(up_file)

                manual_cfg = get_example_config()
                manual_cfg["app_name"] = "E2E_Capture_Test_App"
                manual_cfg["logo_path"] = "assets/pad_logo.png"
                manual_cfg["modules"] = [imported_manual["module"]]
                manual_cfg["user_profile_actions"] = [
                    {"module": imported_manual["module"]["name"], "submodule": "E2E", "action": a["title"]}
                    for a in imported_manual["module"]["actions"]
                ]

                pdf_res = generate_pdf_manual(manual_cfg)
                generated_pdf_path = PDF_OUTPUT_DIR / pdf_res["filename"]
                self.assertTrue(generated_pdf_path.exists())
                pdf_info = _inspect_pdf_via_isolated_venv(generated_pdf_path)
                self.assertGreaterEqual(pdf_info["pages"], 4)
                self.assertIn("Sommaire", pdf_info["text"])
                self.assertIn("Table des figures", pdf_info["text"])
                self.assertIn("Connexion à l'application", pdf_info["text"])
                self.assertIn("Ouvrir le tableau de bord", pdf_info["text"])
                self.assertIn("PAD", pdf_info["text"])

                # --- D) Video Generator: Picker sees session -> Import clips & screenshots ---
                vid_sessions = list_capture_sessions()["sessions"]
                self.assertTrue(any(s["session_name"] == e2e_session for s in vid_sessions))
                manifest = get_capture_session(e2e_session)

                studio_app.create_project(studio_app.CreateProjectRequest(name=e2e_video_proj))
                import_items = [
                    ImportVideoItem(
                        type="clip",
                        path=manifest["recording"]["markers"][0]["clip_path"],
                        title=manifest["recording"]["markers"][0]["title"],
                        description=manifest["recording"]["markers"][0]["description"],
                        start_sec=manifest["recording"]["markers"][0]["start_sec"],
                        end_sec=manifest["recording"]["markers"][0]["end_sec"],
                    ),
                    ImportVideoItem(
                        type="screenshot",
                        path=manifest["steps"][0]["annotated_screenshot"],
                        title=manifest["steps"][0]["title"],
                        description=manifest["steps"][0]["description"],
                    ),
                ]
                vid_import = import_into_video_project(
                    ImportIntoVideoRequest(
                        session_name=e2e_session,
                        project_name=e2e_video_proj,
                        items=import_items,
                    )
                )
                self.assertEqual(len(vid_import["slides"]), 2)
                self.assertEqual(vid_import["slides"][0]["capture_start_sec"], manifest["recording"]["markers"][0]["start_sec"])
                for fname in vid_import["copied_files"]:
                    self.assertTrue((studio_app.PROJECTS_DIR / e2e_video_proj / "media" / fname).exists())

                # --- E) Zero-Regression Check on Existing Video Generator Workflow (gescie_v2) ---
                proj_list = studio_app.list_projects()["projects"]
                self.assertTrue(any(p["name"] == "gescie_v2" for p in proj_list))
                gescie = studio_app.get_project("gescie_v2")
                self.assertGreaterEqual(len(gescie["config"]["slides"]), 1)
                gescie_media = studio_app.list_project_media("gescie_v2")["media"]
                self.assertGreater(len(gescie_media), 0)
                music_tracks = studio_app.list_music()["tracks"]
                self.assertGreaterEqual(len(music_tracks), 6)

                # Verify core build_video frame renderer still works cleanly on gescie_v2 media
                first_media = studio_app.PROJECTS_DIR / "gescie_v2" / "media" / gescie["config"]["slides"][0]["media"]
                with tempfile.TemporaryDirectory(prefix="bv_reg_") as reg_tmp:
                    rendered_frame = build_video.build_image_frame(
                        first_media if first_media.exists() else None,
                        gescie["config"]["slides"][0].get("title", "Bienvenue"),
                        None,
                        Path(reg_tmp) / "frame.png",
                        footer_link=gescie["config"]["slides"][0].get("footer_link", ""),
                    )
                    self.assertTrue(rendered_frame.exists())
                    with Image.open(rendered_frame) as fim:
                        self.assertEqual(fim.size, (build_video.WIDTH, build_video.HEIGHT))
            finally:
                ctrl.close()
                httpd.shutdown()
                httpd.server_close()
                session_manager.delete_session(e2e_session)
                e2e_proj_dir = studio_app.PROJECTS_DIR / e2e_video_proj
                if e2e_proj_dir.exists():
                    shutil.rmtree(e2e_proj_dir, ignore_errors=True)
                if generated_pdf_path and generated_pdf_path.exists():
                    generated_pdf_path.unlink()
                for f in copied_pdf_uploads:
                    if f.exists():
                        f.unlink()

    def test_e2e_03_full_page_and_click_capture_persists_across_navigation(self) -> None:
        """Full Web Page mode captures scrollable height beyond viewport and Click-to-Capture persists across navigation."""
        sess = "e2e_fullpage_nav_test"
        ctrl = CaptureBrowserController()
        tall_page_1 = """<!DOCTYPE html><html><body style="margin:0;height:1800px;background:#f1f5f9;">
          <a id="go-next" href="page2.html" style="display:inline-block;margin:40px;padding:14px 22px;background:#2563eb;color:#fff;">Next Page</a>
          <div style="margin-top:1400px;padding:20px;">Bottom Footer Marker</div>
        </body></html>"""
        tall_page_2 = """<!DOCTYPE html><html><body style="margin:0;height:1600px;background:#fff;">
          <button id="btn-page2" style="margin:60px;padding:16px 24px;background:#059669;color:#fff;">Action Page 2</button>
        </body></html>"""

        with tempfile.TemporaryDirectory(prefix="cs_fp_nav_") as web_tmp:
            (Path(web_tmp) / "page1.html").write_text(tall_page_1, encoding="utf-8")
            (Path(web_tmp) / "page2.html").write_text(tall_page_2, encoding="utf-8")
            handler = functools.partial(_QuietHandler, directory=web_tmp)
            httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()

            try:
                session_manager.delete_session(sess)
                ctrl.open_url(
                    sess,
                    f"http://127.0.0.1:{port}/page1.html",
                    hover_enabled=True,
                    click_to_capture=True,
                    full_page=True,
                    headless=True,
                    viewport=(1280, 720),
                )
                ctrl.hover_selector("#go-next")
                st1 = ctrl.capture_step(title="Page 1 Full")
                sdir = session_manager.session_dir(sess)
                with Image.open(sdir / st1["raw_screenshot"]) as im1:
                    self.assertGreaterEqual(im1.size[1], 1700, f"Expected full-page height >=1700px, got {im1.size}")

                # Navigate to page 2 and verify clickToCapture stays True in the new document!
                ctrl._cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{port}/page2.html"})
                time.sleep(0.8)
                still_click = ctrl._eval_js("window.__CS_STATE__ ? window.__CS_STATE__.clickToCapture : false")
                self.assertTrue(still_click, "clickToCapture must remain True after page navigation!")
            finally:
                ctrl.close()
                httpd.shutdown()
                httpd.server_close()
                session_manager.delete_session(sess)


if __name__ == "__main__":
    unittest.main(verbosity=2)
