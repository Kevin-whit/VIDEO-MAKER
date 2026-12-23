# Local Documentation & Media Studio

A unified local web studio combining **Interactive Capture Studio**, **Narrated Software Video Generator**, and **Standardized PAD Enterprise PDF & Markdown User Manual Generator** — all running locally on `http://127.0.0.1:8000`.

---

## Quick Start (1 Click)

1. **Windows:** Double-click **`start.bat`** in the project root.
2. **macOS / Linux:** Run **`chmod +x start.sh && ./start.sh`**.

On the first run, the launcher automatically creates `.venv` and `pdf_manual_generator/.venv`, installs all dependencies, synthesizes the built-in CC0 music library if missing, starts the FastAPI server at `http://127.0.0.1:8000`, and opens your browser. Subsequent launches start immediately.

> **Requirements & Auto-Detection:**
> - **Python 3.11+** (only needed for first-run setup).
> - **Google Chrome or Microsoft Edge** is auto-detected locally for **Capture Studio** and **PDF Manual Export** (no extra browser download required).
> - **FFmpeg** is bundled via `imageio-ffmpeg` (or auto-detected from `PATH`).
> - **No `.env` required:** Free `edge-tts` narration works out of the box. Optionally copy `.env.example` → `.env` to add an `ELEVENLABS_API_KEY`, or place local Piper `.onnx` models in `assets/models/piper/` for automatic offline TTS fallback.

---

## Studio Modules

1. **Video Generator (`/video`)**
   - Build 1080p narrated software demos with multi-engine TTS (`Edge-TTS`, `ElevenLabs`, `Kokoro`, `Piper` + automatic offline Piper fallback), EBU R128 broadcast loudness normalization, seamless CC0 background music, global motion/transition animations, optional subtitles (`.srt` + burned-in captions), 16:9 PowerPoint (`.pptx`) export, 2-pass email-size compression (`.zip`), project rename/delete, and orphaned asset cleanup.
2. **PDF Manual Generator (`/pdf-manual`)**
   - Produce standardized French enterprise manuals strictly branded with the **Port Autonome de Douala (PAD)** logo (`pdf_manual_generator/assets/pad_logo.png`), clickable **Sommaire** and **Table des figures**, click-to-annotate numbered badges & directional arrows, editable Video-to-PDF conversion, one-click **Markdown / Wiki.js (`.zip`)** export, and unused upload cleanup.
3. **Interactive Capture Studio (`/capture-studio`)**
   - Drive any web app in Chromium with hover-highlight screenshots (`F8` / Click-to-Capture), **Hover-to-Blur Privacy Guard (`F9`)**, synchronized video recording with step markers, auto-finalization on unexpected browser disconnect, and direct import pickers into both Video Generator and PDF Manual Generator.

---

## Repository Structure

```text
Video_Maker/
├── app.py                        # FastAPI server, health checks, Video Studio API & module mounts
├── build_video.py                # 1080p FFmpeg/MoviePy video renderer, TTS & EBU R128 loudnorm
├── export_pptx.py                # 16:9 PowerPoint (.pptx) exporter with speaker notes & audio
├── generate_music_pack.py        # Synthesizes 6 seamless-looping CC0 ambient tech tracks
├── requirements.txt              # Root Python dependencies
├── start.bat                     # 1-click Windows bootstrapper & launcher
├── start.sh                      # 1-click macOS/Linux bootstrapper & launcher
├── .env.example                  # Optional environment variable placeholders
├── .gitignore                    # Ignores secrets, venvs, caches & runtime media
├── README.md                     # Quick Start & repository overview
├── assets/
│   └── music/                    # Built-in CC0 ambient tech background tracks (.mp3)
├── static/
│   ├── launcher.html             # 3-module Home Selector with live /api/health check
│   └── index.html                # Video Studio web UI
├── capture_studio/
│   ├── annotator.py              # 4x supersampled callout badges & Pillow privacy blur
│   ├── browser_controller.py     # Threaded CDP browser controller & disconnect auto-finalize
│   ├── overlay.js                # Injected hover-highlight (F8) & privacy blur (F9) HUD
│   ├── router.py                 # FastAPI /capture-studio & /api/capture/* routes
│   ├── session_manager.py        # Manifest & session storage manager
│   ├── requirements.txt          # Capture Studio standalone dependencies
│   ├── ui/index.html             # Capture Studio web UI
│   └── sessions/.gitkeep         # Local capture sessions (gitignored)
├── pdf_manual_generator/
│   ├── generate.py               # Chromium CDP PDF renderer (file:/// URIs, clickable GoTo TOC)
│   ├── markdown_exporter.py      # Wiki.js-ready Markdown + images ZIP exporter
│   ├── screenshot_annotator.py   # Numbered badges & directional arrows annotator
│   ├── video_converter.py        # Video project -> editable manual draft & FFmpeg frame extractor
│   ├── router.py                 # FastAPI /pdf-manual & /api/pdf-manual/* routes
│   ├── create_sample_assets.py   # Sample asset generator
│   ├── manual_config.example.json# Example PAD manual schema
│   ├── requirements.txt          # Isolated PDF generator dependencies
│   ├── assets/pad_logo.png       # Official PAD logo
│   ├── samples/                  # Example screenshots
│   ├── templates/                # Jinja2 HTML + print CSS templates
│   ├── ui/index.html             # PDF Manual Studio web UI
│   ├── drafts/.gitkeep           # Saved manual drafts (gitignored)
│   ├── uploads/.gitkeep          # Uploaded screenshots (gitignored)
│   └── output/.gitkeep           # Generated PDFs & Markdown ZIPs (gitignored)
├── projects/.gitkeep             # Isolated per-project video folders (gitignored)
├── docs/
│   └── SOFTWARE_ARCHITECTURE_AND_FUNCTIONAL_SPEC.md
└── tests/
    ├── test_e2e_modules.py       # Cross-module functional & E2E tests
    ├── test_video_to_pdf_manual.py# Video-to-PDF conversion & clickable TOC tests
    └── test_hardening_p0_p3.py   # P0-P3 security, stability, privacy & cleanup test suite
```

---

## Running Automated Tests

```powershell
.\.venv\Scripts\python.exe tests\test_hardening_p0_p3.py
.\.venv\Scripts\python.exe tests\test_video_to_pdf_manual.py
.\.venv\Scripts\python.exe tests\test_e2e_modules.py
```
