# Local Documentation & Media Studio — Software Architecture & Functional Specification

> **Document Type:** Technical Architecture, Functional Specification & Expert Review Packet  
> **Target Audience:** Senior Software Engineers, Solution Architects, Application Analysts, Security & QA Reviewers  
> **Organization Context:** Port Autonome de Douala (PAD) — Internal Application Documentation & Demo Suite  
> **Version:** 3.0 (Unified 3-Module Suite + Video-to-PDF Staging Pipeline)  
> **Date:** December 2026  

---

## 1. Executive Summary

The **Local Documentation & Media Studio** is a local-first, modular web application built on **Python / FastAPI** that streamlines the end-to-end creation of enterprise software training materials—combining **live browser capture**, **narrated 1080p presentation video & PowerPoint generation**, and **standardized French enterprise PDF user manual publishing** under one unified interface (`http://127.0.0.1:8000`).

### Core Design Principles
1. **Strict Module Isolation & Zero Regression:** The original Video Generator engine sits at the workspace root, while **PDF Manual Generator** (`pdf_manual_generator/`) and **Interactive Capture Studio** (`capture_studio/`) are strictly isolated packages mounted onto FastAPI via minimal `APIRouter` hooks (`app.include_router(...)`).
2. **Shared File-Based Interoperability:** Modules communicate through clean, inspectable JSON manifests and asset directories (`projects/`, `capture_studio/sessions/`, `pdf_manual_generator/drafts/`) rather than tight in-memory coupling or external databases.
3. **Zero Heavy Browser Downloads on Restricted Networks:** Both PDF rendering and interactive browser capture drive locally installed **Google Chrome** or **Microsoft Edge** via a pure-Python **Chrome DevTools Protocol (CDP)** RFC 6455 WebSocket client—eliminating multi-hundred-megabyte Playwright binary downloads on slow corporate connections.
4. **Enterprise Branding Governance:** All generated PDF manuals strictly enforce **Port Autonome de Douala (PAD) branding only** (`pdf_manual_generator/assets/pad_logo.png`), with zero third-party vendor names or watermarks.

---

## 2. High-Level System Architecture

### 2.1 Component & Data-Flow Architecture

```mermaid
flowchart TB
    User["User Browser (http://127.0.0.1:8000)"]

    subgraph Host["FastAPI Unified Host (app.py · Root .venv)"]
        Launcher["Startup Module Selector<br/>GET / → static/launcher.html"]
        VideoAPI["Video Generator Routes<br/>/video · /api/projects/*<br/>/api/voices · /api/music/*"]
        CaptureRouter["Capture Studio Router<br/>capture_studio/router.py<br/>/capture-studio · /api/capture/*"]
        PdfRouter["PDF Manual Router<br/>pdf_manual_generator/router.py<br/>/pdf-manual · /api/pdf-manual/*"]
    end

    subgraph Engines["Execution & Rendering Engines"]
        VideoEngine["build_video.py + export_pptx.py<br/>MoviePy · FFmpeg · Pillow · python-pptx"]
        MusicGen["generate_music_pack.py<br/>NumPy Stereo Synth → assets/music/*.mp3"]
        TTS["Multi-TTS Layer<br/>Edge-TTS · ElevenLabs API · Kokoro · Piper"]
        CDPBrowser["CaptureBrowserController<br/>Threaded CDP WebSocket + JS Overlay<br/>Chrome/Edge Headed + FFmpeg"]
        PdfSubproc["Isolated PDF Subprocess<br/>pdf_manual_generator/.venv<br/>Jinja2 + 2-Pass Chrome CDP + pypdf + Pillow"]
    end

    subgraph Storage["Local Filesystem Storage"]
        ProjStore["projects/<name>/<br/>media/ · .build_cache/ · <name>.json · .mp4 · .pptx · .zip"]
        SessionStore["capture_studio/sessions/<name>/<br/>screenshots/ (raw + annotated) · clips/ · session_manifest.json"]
        PdfStore["pdf_manual_generator/<br/>assets/ · uploads/ · drafts/ · output/"]
    end

    User --> Launcher
    Launcher --> VideoAPI
    Launcher --> PdfRouter
    Launcher --> CaptureRouter

    VideoAPI --> VideoEngine
    VideoEngine --> TTS
    VideoEngine --> MusicGen
    VideoEngine <--> ProjStore

    CaptureRouter --> CDPBrowser
    CDPBrowser <--> SessionStore
    CaptureRouter -- "Import clips & shots" --> ProjStore

    PdfRouter --> PdfSubproc
    PdfRouter -- "Read capture manifest" --> SessionStore
    PdfRouter -- "Convert video project + FFmpeg frame grab" --> ProjStore
    PdfSubproc <--> PdfStore
```

### 2.2 Repository Layout & Isolation Boundaries

| Path | Ownership | Purpose |
| :--- | :--- | :--- |
| `app.py` | Shared Host / Video Studio | FastAPI entrypoint, Video Generator APIs, static hosting, mounts `pdf_manual_router` & `capture_studio_router` |
| `build_video.py` | Video Generator | 1080p video rendering engine, multi-TTS synthesis, slide hash cache, motion, transitions, subtitles, audio mixing |
| `export_pptx.py` | Video Generator | 16:9 PowerPoint `.pptx` builder with formatted screenshots, URL badges, Speaker Notes, and embedded TTS `.mp3` |
| `generate_music_pack.py` | Video Generator | Synthesizes 6 seamless-looping CC0 ambient tech tracks into `assets/music/` |
| `static/launcher.html` | Shared Host | 3-card Startup Module Selector (`/video`, `/pdf-manual`, `/capture-studio`) |
| `static/index.html` | Video Generator | Dark-mode single-page Video Studio UI (Tailwind CDN + vanilla JS) |
| `projects/<project_name>/` | Video Generator | Isolated per-presentation folder (`<name>.json`, `media/`, `.build_cache/`, `.mp4`, `.pptx`, `_email.mp4`, `_email_pack.zip`) |
| `capture_studio/` | Capture Studio | Isolated module: `browser_controller.py`, `annotator.py`, `session_manager.py`, `router.py`, `ui/index.html`, `sessions/`, `requirements.txt` |
| `pdf_manual_generator/` | PDF Manual Generator | Isolated module + dedicated `.venv`: `generate.py`, `screenshot_annotator.py`, `video_converter.py`, `router.py`, `templates/`, `ui/index.html`, `assets/`, `uploads/`, `drafts/`, `output/`, `requirements.txt` |
| `tests/` | QA Suite | `test_e2e_modules.py` (6 tests) & `test_video_to_pdf_manual.py` (4 tests) |

### 2.3 Technology Stack & Runtime Environments

| Layer | Technology | Notes |
| :--- | :--- | :--- |
| **Backend Web Framework** | FastAPI + Uvicorn (`--reload`) + Pydantic | Bound to `127.0.0.1:8000` |
| **Frontend UI** | HTML5 + Tailwind CSS (CDN) + Vanilla JavaScript | Dark-mode Studio theme; zero build step |
| **Video & Audio Processing** | MoviePy, `imageio-ffmpeg` (bundled FFmpeg), NumPy, Pillow | 1920×1080 @ 30fps H.264 / AAC 44.1 kHz |
| **Text-to-Speech (TTS)** | `edge-tts` (free neural), ElevenLabs REST API (`eleven_multilingual_v2`), optional local Kokoro-ONNX & Piper | Project-level or per-slide override |
| **PowerPoint Generation** | `python-pptx` | Reuses cached TTS MP3s or synthesizes on demand |
| **PDF Rendering** | Isolated `pdf_manual_generator/.venv`: Jinja2, PyYAML, Pillow, `pypdf`, local Chrome/Edge CDP (`Page.printToPDF`) | Supports `--engine playwright` / `weasyprint` fallback |
| **Interactive Capture** | Pure-Python threaded RFC 6455 WebSocket CDP client over local Chrome/Edge + Pillow + FFmpeg | No Playwright binary download required |

---

## 3. Detailed Functional Specification by Module

### 3.0 Module 0 — Startup Module Selector (`/`)
- Serves a centered 3-card launcher (`static/launcher.html`) offering direct entry into:
  1. **Video Generator** (`/video`)
  2. **PDF Manual Generator** (`/pdf-manual`)
  3. **Capture Studio** (`/capture-studio`)
- Every module includes a persistent **`← Back to Home`** (`href="/"`) button so users switch workflows without restarting the server.

---

### 3.1 Module 1 — Video Generator Studio (`/video`)

#### Functional Capabilities
1. **Per-Project Folder Isolation:**
   - Creating a presentation (`POST /api/projects`) sanitizes the name and initializes `projects/<name>/`, `projects/<name>/media/`, and `projects/<name>/<name>.json` with a starter slide.
   - Switching projects reloads configuration, media inventory, rendered video status, and export artifacts cleanly.
2. **Multi-Engine Voice Library & Auditioning:**
   - **Edge-TTS** (default, free neural voices including French & multilingual voices).
   - **ElevenLabs** (authenticated via `ELEVENLABS_API_KEY` saved to `.env`; loads personal + shared French/African voices via background hydration & local `.elevenlabs_voices_cache.json` to prevent slow project loads).
   - **Open-Source (Kokoro / Piper)** with graceful dependency/model-weights checks.
   - **Voice Search, Accent Filter** (*All, French, African, English*), **Play Sample** preview (`POST /api/preview-tts`), **Apply Voice to All Slides**, and per-slide voice overrides.
3. **Built-In CC0 Tech Background Music Library (`assets/music/`):**
   - 6 pre-synthesized 30-second stereo ambient tech tracks (`01_Modern_SaaS_Pulse.mp3` through `06_Douala_Port_Tech.mp3`) plus custom `.mp3`/`.wav`/`.ogg`/`.m4a` uploads.
   - Play/pause browser auditioning and configurable background volume slider (`0%–30%`, default `8%`).
   - Seamlessly loops across full video duration with `1.5s` fade-in and `2.0s` fade-out mixed underneath narration.
4. **Visual Presentation Polish & Live Preview:**
   - **Global Motion Setting:** `none`, `ken_burns_in`, `ken_burns_out`, `pan_right`, `float_pulse`.
   - **Global Slide Transitions:** `none`, `crossfade`, `slide_left`, `slide_right`, `slide_up`, `zoom_fade` with selectable duration (`0.3s`, `0.5s`, `0.8s`), rendered via FFmpeg `xfade` filtergraphs.
   - **Visual Framing:** Screenshots rendered inside rounded-corner elevated cards with drop shadow over a luminous midnight-navy/indigo tech gradient backdrop.
   - **Bottom Web Link Pill (`footer_link`):** Optional high-contrast URL banner cleanly positioned without obscuring application UI content.
   - **Optional Subtitles (`enable_subtitles`):** Toggleable burned-in transcription captions synced to narration.
   - **Dedicated Live Motion & Transition Preview** directly in the sidebar and expandable modal before rendering.
5. **Anti-Crackle Audio & Incremental Render Caching:**
   - Prepends `0.15s` lead silence + `0.03s` `AudioFadeIn` + `0.6s` end padding on every slide to eliminate AAC decoder startup popping between slides.
   - SHA-256 hashing of slide content, media mtime/size, voice, rate, motion, overlays, and subtitles (`RENDER_VERSION = "v7"`) caches unchanged slide segments in `projects/<name>/.build_cache/`.
   - Asynchronous background render thread with live progress polling (`GET /api/render-status`).
6. **Multi-Format Exports & Cross-Module Bridges:**
   - **Watch & Download MP4** (`GET /api/projects/{name}/video`).
   - **PowerPoint `.pptx` Export** (`GET /api/projects/{name}/pptx`): 16:9 widescreen deck with styled screenshots, URL pills, French narration in Speaker Notes, and embedded slide narration `.mp3` audio.
   - **Email-Ready Compression & ZIP Pack** (`POST /api/projects/{name}/export-email`): Calculates target video bitrate via FFmpeg to guarantee `_email.mp4` fits strictly under `10 MB`, `15 MB`, or `25 MB`, optionally bundled with `.pptx` into `_email_pack.zip`.
   - **Import from Capture Studio:** Non-intrusive modal to append recorded step clips (with `capture_start_sec` / `capture_end_sec`) and annotated screenshots into the storyboard.
   - **Create PDF Manual from Video:** One-click bridge converting the project into an editable PAD PDF Manual staging draft.

---

### 3.2 Module 2 — PDF Manual Generator (`/pdf-manual`)

#### Functional Capabilities
1. **Strict PAD-Only Enterprise Branding:**
   - Uses exclusively `pdf_manual_generator/assets/pad_logo.png` across the Cover Page, running page headers, and Executive Closing Page.
   - Supports **Replace Logo** (file upload), **Paste Logo** (Clipboard API + `Ctrl+V`), and **Drag & Drop**.
2. **Two Document Structures (Automatic or User-Toggleable):**
   - **Streamlined Video-to-Manual Layout (`include_general_features: false`, `single_flow: true`):**
     1. **Cover Page & Document Metadata** (Title, PAD logo, `Adressé à: PAD`, version, date, `Version du document` revision table)
     2. **Sommaire** (auto-numbered Table of Contents) & **Table des figures** (auto-numbered figure index)
     3. **1. Introduction** (summary + objectives)
     4. **2. Parcours applicatif** (single chronological sequence `2.1 → 2.N` matching exact video explanation order, with auto-wrapping workflow diagram)
     5. **Executive Closing Page** (*"Bonne compréhension et bonne prise en main !"* with PAD logo, customizable message, and DSI support note)
   - **Full Enterprise Manual Layout (`include_general_features: true`):**
     - Adds **2. Fonctionnalités générales** (Login/Access screen, Main Interface Overview cards, Toolbar/Icon legend) before Modules & Actions.
3. **Per-Screen Content Mode (`📋 Étapes` vs `📝 Description`):**
   - Every screen card can be switched between:
     - **`steps`:** Renders a highlighted **ÉTAPES À SUIVRE** block with large numbered badges, actor, prerequisites (`Ø` default), enlarged full-width screenshot(s), and final result banner.
     - **`description`:** Renders a clean **DESCRIPTION DE L'ÉCRAN** prose card + optional access URL banner + enlarged full-width screenshot(s).
4. **Customizable Typography, Color & 4 Étapes Designs (with Live Preview):**
   - Dedicated **`🎨 Font, Couleur & Design des Étapes`** panel with instant live visual preview:
     - **Design Styles:** `tinted_card` (Encadré teinté + Pastille), `bold_banner` (Bandeau titre coloré), `minimal_stripe` (Barre latérale épurée), `dark_contrast` (En-tête Bleu Marine PAD).
     - **Font Families:** Segoe UI, Calibri, Arial, Verdana, Georgia.
     - **Steps Font Size:** `11pt`–`15pt` (default `12pt`).
     - **Highlight & Arrow Color:** Custom color picker + 5 corporate presets.
5. **Interactive Screenshot Annotator (4× Supersampled Badges & Arrows):**
   - Dual-tool modal (`① Badge` click-to-place numbered circles + `➔ Arrow` click-and-drag directional arrows) with live SVG preview, custom color picker, Undo Last, Clear All, and high-DPI Pillow rendering (`screenshot_annotator.py`) with white halo outlines for contrast on both light and dark UIs.
6. **Flexible Image Swapping & Draft Staging:**
   - Every screenshot slot supports: existing library select, **↑ Upload**, **📷 Capture Studio swap**, **🎬 Video Frame scrubber** (seeks any project `.mp4` clip and extracts an exact PNG frame via FFmpeg), and **🎯 Badges / Arrows**.
   - **Draft Persistence (`pdf_manual_generator/drafts/*.json`):** Save, resume, switch drafts, import/export raw `manual_config.json`, reorder modules/actions (`↑`/`↓`), and preview/download rendered PDFs inline.
7. **2-Pass Exact Pagination PDF Engine (`generate.py`):**
   - Runs inside isolated `pdf_manual_generator/.venv` subprocess.
   - Injects invisible `@@anchor@@` tokens into headings and figures, runs Pass 1 via headless Chrome/Edge CDP `Page.printToPDF`, parses exact 1-based page numbers using `pypdf`, runs Pass 2 (and Pass 3 safeguard if multi-digit page numbers shift a break), merges the full-bleed headerless Cover Page with the running-header/footer Body, and embeds PDF outline bookmarks.

---

### 3.3 Module 3 — Interactive Capture Studio (`/capture-studio`)

#### Functional Capabilities
1. **Target Web Application Launcher:**
   - Launches an isolated Chromium (Chrome/Edge) instance (`--user-data-dir=<temp>`, `--remote-debugging-port=<ephemeral>`, `--start-maximized` in headed mode) against any local or internal enterprise URL (e.g., `http://192.168.x.x/...` or `http://localhost:...`).
2. **Mouse-Hover Highlight & Full Web Page Screenshot Mode:**
   - Injects a lightweight overlay (`window.__CS_API__`) via `Page.addScriptToEvaluateOnNewDocument` + `Page.loadEventFired` / `Page.navigatedWithinDocument` hooks so settings (**Hover Highlight**, **Click to Capture**, **Recording Badge**) persist across login redirects and full-page navigations (including legacy WebDev/JSP/ASP apps).
   - Highlights hovered elements with a `#EA580C` outline and label tooltip (`TAG · label [Click or F8]`).
   - Triggers capture via **`F8` shortcut**, **Click-to-Capture** (on `mousedown` with `280ms` debounce), or **Capture Step** button in the Studio UI.
   - Temporarily hides the overlay before `Page.captureScreenshot` so `raw.png` is spotless, captures **Full Web Page** (`captureBeyondViewport: true` via `Page.getLayoutMetrics`, strictly excluding Chrome tabs/toolbar/OS window chrome) or **Visible Viewport**, adjusts bounding boxes by `(scrollX, scrollY)`, generates 4× supersampled `annotated.png` via `annotator.py`, displays a brief post-capture `✓ Step N captured` toast on the target page, and logs full metadata into `session_manifest.json`.
3. **Synchronized Video Recording & Step Clip Trimming:**
   - **Record / Pause / Resume / Stop** controls using CDP `Page.startScreencast` (JPEG frames with monotonic timestamps excluding paused intervals) plus a `0.20s` heartbeat fallback so static screens still record smooth video timelines.
   - **Mark Step** records exact `start_sec` / `end_sec` timestamps during live walkthroughs.
   - On **Stop**, resamples frames to a uniform 15 fps H.264 `yuv420p` MP4 (`clips/recording.mp4`) via FFmpeg and automatically trims per-step clips (`clips/step_01.mp4`, `clips/step_02.mp4`, …) saved to `session_manifest.json`.

---

## 4. End-to-End Application Workflows

### 4.1 Workflow A: Live Web App Capture → Video & PDF Manual

```mermaid
sequenceDiagram
    actor Analyst as Application Analyst
    participant CS as Capture Studio (/capture-studio)
    participant Chrome as Target Web App (Chromium CDP)
    participant Store as capture_studio/sessions/<name>/
    participant PDF as PDF Manual Studio (/pdf-manual)
    participant VID as Video Studio (/video)

    Analyst->>CS: Enter session name + Target URL, click "Open App"
    CS->>Chrome: Launch maximized Chromium + inject hover/click overlay
    loop For each key UI interaction
        Analyst->>Chrome: Hover button/field + Click (or press F8)
        Chrome-->>CS: __csCaptureTrigger(element bbox, scroll, label)
        CS->>Chrome: Hide overlay → Page.captureScreenshot(fullPage) → Show toast
        CS->>Store: Save step_NN_raw.png + step_NN_annotated.png + update session_manifest.json
    end
    Analyst->>CS: Start Recording → Mark Step 1 → Mark Step 2 → Stop
    CS->>Store: Encode clips/recording.mp4 + trim clips/step_NN.mp4 + update manifest

    par Build PDF User Manual
        Analyst->>PDF: Click "Import from Capture Studio" → Select screenshots
        PDF->>Store: Read session_manifest.json & copy annotated PNGs
        Analyst->>PDF: Edit steps/descriptions, style & arrows → Click "Generate PDF"
    and Build Demo Video
        Analyst->>VID: Click "Import from Capture Studio" → Select clips/shots
        VID->>Store: Copy clips & PNGs into projects/<name>/media/
        Analyst->>VID: Add voiceover & music → Click "Generate Video"
    end
```

### 4.2 Workflow B: Video Presentation Authoring & Multi-Format Distribution

```mermaid
flowchart LR
    A["Create / Open Project<br/>projects/<name>/"] --> B["Upload Media or Import<br/>from Capture Studio"]
    B --> C["Write Narration Scripts<br/>+ Optional Footer Links"]
    C --> D["Select TTS Engine & Voice<br/>(Edge / ElevenLabs / Local)<br/>+ Audition Slide Audio"]
    D --> E["Pick Ambient Music Track<br/>+ Motion / Transition / Subtitles<br/>+ Live Preview"]
    E --> F["Save Project &<br/>Generate 1080p MP4<br/>(Hash-Cached Segments)"]
    F --> G1["Watch / Download MP4"]
    F --> G2["Download 16:9 PPTX<br/>(Notes + Embedded Audio)"]
    F --> G3["Export for Email<br/>(10 / 15 / 25 MB MP4 + ZIP)"]
    F --> G4["Create PDF Manual<br/>from Video → Staging Editor"]
```

### 4.3 Workflow C: Video Project → Editable PDF Manual Staging Pipeline

```mermaid
flowchart TD
    V["Video Studio: Click 'Create PDF Manual from Video'"] --> S["Auto-save dirty project if needed"]
    S --> C["POST /api/pdf-manual/convert-from-video"]
    C --> M1["Copy PNG/JPG slides → pdf_manual_generator/uploads/"]
    C --> M2["Extract PNG frame via FFmpeg for MP4/WebM slides<br/>(save source_video metadata)"]
    C --> M3["Build single chronological Parcours applicatif<br/>(auto-skip Conclusion cards, enforce PAD logo)"]
    M1 & M2 & M3 --> D["Save draft: pdf_manual_generator/drafts/<name>_manual.json"]
    D --> E["Redirect to /pdf-manual?draft=<id> (Staging Editor)"]
    E --> Ed1["Toggle per screen: 📋 Étapes vs 📝 Description"]
    E --> Ed2["Customize Font, Size, Color & Étapes Design (Live Preview)"]
    E --> Ed3["Swap any image: Upload / Capture Studio / Video Frame Scrubber"]
    E --> Ed4["Annotate screenshots with ① Badges & ➔ Arrows"]
    E --> Ed5["Edit Closing Page ('Bonne compréhension') & Save Draft"]
    Ed1 & Ed2 & Ed3 & Ed4 & Ed5 --> Gen["POST /api/pdf-manual/generate<br/>2-Pass Chromium CDP + pypdf"]
    Gen --> Out["Inline PDF Viewer + Downloadable PAD Manual PDF"]
```

---

## 5. Comprehensive Scenario & Edge-Case Catalog

Below are all operational, integration, and edge-case scenarios that Developers and Application Analysts should evaluate.

### 5.1 Video Generator Scenarios

| ID | Scenario | System Behavior | Potential Risk / Review Point |
| :--- | :--- | :--- | :--- |
| **S01** | **New Project Creation** | Sanitizes name (`[^a-zA-Z0-9_-]`), creates isolated `projects/<slug>/media/` and starter `<slug>.json`. | No project deletion or rename UI yet; slug collisions return HTTP 409. |
| **S02** | **Offline / Restricted Network TTS** | Edge-TTS & ElevenLabs require internet; Kokoro/Piper run locally if weights installed. | Corporate firewalls blocking WebSockets (`wss://speech.platform.bing.com`) break Edge-TTS; local Piper/Kokoro fallback should be pre-packaged for offline deployment. |
| **S03** | **ElevenLabs API Key Configuration** | Saved to root `.env`; `/api/voices?quick=true` avoids blocking project load while hydrating remote voices asynchronously into `.elevenlabs_voices_cache.json`. | API key is stored in plaintext `.env` at workspace root; ensure `.env` is excluded from VCS/backups. |
| **S04** | **Incremental Cache Invalidation** | Changing slide script, voice, rate, media file, motion, transition, or subtitles alters SHA-256 hash and rebuilds only affected slides. | Old cache files for deleted slides are cleaned per index, but orphaned `.build_cache/` folders persist if a project is deleted manually. |
| **S05** | **Audio Popping / Volume Balance** | `0.15s` lead silence + `0.03s` fade-in eliminates AAC crackle; imported video audio normalized vs narration; background music ducked (`8%` default). | Very quiet or clipped source screen recordings with system audio may still require dynamic loudness normalization (`loudnorm` EBU R128). |
| **S06** | **Video Slide Longer/Shorter than Narration** | `video_fit`: `"freeze_end"` holds last frame if clip < audio, or extends slide duration if clip > audio; `"speed_adjust"` time-stretches video to match narration. | Extreme `speed_adjust` ratios (e.g., 3s clip stretched over 25s narration) can look choppy. |
| **S07** | **Email Size Compression (`10/15/25 MB`)** | Computes target bitrate from duration and runs FFmpeg compression; bundles `.mp4` + `.pptx` into `_email_pack.zip`. | Single-pass VBR/CBR estimation can slightly overshoot on very long (>15 min) presentations; 2-pass encoding or minimum bitrate floor warning could improve accuracy. |
| **S08** | **Concurrent Video Render Requests** | Global `render_state` lock prevents overlapping renders on the single local server. | Adequate for single local workstation; would require a persistent job queue (Redis/RQ/Celery) for multi-user server deployment. |

### 5.2 Capture Studio Scenarios

| ID | Scenario | System Behavior | Potential Risk / Review Point |
| :--- | :--- | :--- | :--- |
| **S09** | **Multi-Page App Navigation with Click-to-Capture ON (e.g., WebDev / GESCIE Login → Dashboard)** | `_register_persistent_overlay()` updates `Page.addScriptToEvaluateOnNewDocument` with live booleans and hooks `Page.loadEventFired` + `Page.navigatedWithinDocument` so `clickToCapture` persists across redirects. | Cross-origin `<iframe>` content cannot be inspected by the top-document overlay script without CDP `Target.setAutoAttach` per-frame injection. |
| **S10** | **Wide or Vertically Scrollable Web App Pages** | Headed Chrome launches `--start-maximized` without fixed `Emulation.setDeviceMetricsOverride`; `Full Web Page` mode uses `Page.getLayoutMetrics` + `captureBeyondViewport: true` (clamped to `4096×8000px`), strictly excluding browser chrome. | Pages with `position: fixed` sticky headers/sidebars may repeat or shift during tall `captureBeyondViewport` captures; toggling **Full Web Page** OFF switches to visible viewport. |
| **S11** | **Fast Double-Click or Form Submit Race** | `280ms` debounce on `mousedown` prevents double captures; `mousedown` fires before `click` navigation so the clicked screen is captured before page unload. | Very fast AJAX modals opening *after* `click` require pressing `F8` once the modal finishes rendering. |
| **S12** | **Static Screen During Video Recording** | `Page.startScreencast` only emits frames on compositor repaint; a `0.20s` heartbeat duplicates the last frame (or captures an initial JPEG) so static periods still maintain real wall-clock duration. | High-motion 60fps animations are captured at `15fps` (`maxWidth=1280, maxHeight=720`), optimized for software demos rather than high-FPS gaming/video. |
| **S13** | **Browser Closed Manually by User Mid-Session** | `_ThreadedCDPClient._reader_loop()` detects socket EOF, marks `_closed = True`, unblocks any pending calls, and `/api/capture/status` reports `browser_open: false`. | Unstopped active recording frames are discarded if user kills Chrome before clicking **Stop**. |

### 5.3 PDF Manual Generator & Video-to-PDF Conversion Scenarios

| ID | Scenario | System Behavior | Potential Risk / Review Point |
| :--- | :--- | :--- | :--- |
| **S14** | **Converting Video Project with Mixed PNGs + MP4 Clips** | Copies still images to `uploads/`, auto-extracts a representative frame from each `.mp4`/`.mov`/`.webm` via FFmpeg at `min(1.0s, 35% duration)`, preserves `source_video` metadata for later frame re-picking. | Slides with missing/deleted media files degrade gracefully to text-only cards without crashing conversion. |
| **S15** | **Closing / Thank-You Slide Filtering** | Automatically skips slides titled `Clôture`, `CONCLUSION`, `Merci` (or short *"Merci pour votre attention"* scripts) during Video → PDF conversion so thank-you slides don't pollute `Parcours applicatif`. | User can still manually add a custom screen card if a conclusion screen is desired. |
| **S16** | **Swapping an Image via Video Frame Scrubber** | User opens **🎬 Video Frame** on any screenshot, scrubs `<video>`, clicks **Extract & Use Frame** (`POST /api/pdf-manual/extract-video-frame`), and swaps the image immediately. | Extracted frames accumulate in `pdf_manual_generator/uploads/`; a periodic "Clean unused uploads" utility would help keep disk usage tidy. |
| **S17** | **Annotating Screenshots with Badges & Arrows** | User switches between `① Badge` and `➔ Arrow` tools, draws colored badges & arrows previewed via SVG, and `screenshot_annotator.py` composites 4× supersampled graphics with white halos onto the PNG at PDF build time. | Original clean image is never overwritten (`generate.py` writes annotated PNGs into a temp build directory), making annotations 100% non-destructive and editable. |
| **S18** | **Exact Sommaire & Table des Figures Page Numbers** | 2-pass (with Pass 3 safeguard) Chromium CDP rendering extracts invisible `@@id@@` anchor pages via `pypdf` and re-renders exact page numbers + PDF bookmarks. | Very large manuals (50+ high-res PNGs embedded as base64 data URIs) can increase HTML size & Chromium memory usage; local `file://` image references could optimize memory for huge manuals. |
| **S19** | **Clipboard Logo Paste & Branding Compliance** | Supports File Upload, Clipboard API (`navigator.clipboard.read()`), direct `Ctrl+V`, and Drag & Drop; no third-party vendor name exists anywhere in HTML/CSS/header/footer templates. | `navigator.clipboard.read()` may prompt for browser permission on `http://127.0.0.1`; fallback instructs direct `Ctrl+V` which always works. |
| **S20** | **Path Traversal & Filename Sanitization** | Every file-serving endpoint resolves canonical paths (`Path.resolve()`) and asserts `str(target).startswith(str(base_resolved))` before returning `FileResponse`. | Good baseline protection; Windows case-insensitive path checks should ideally use `Path.is_relative_to(base_resolved)` (Python 3.9+) instead of `str.startswith()` for stricter prefix safety (e.g., `uploads` vs `uploads2`). |

---

## 6. Complete REST API & Data Contract Reference

### 6.1 Video Generator & Host API (`app.py` — 23 routes)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/` | Serve 3-Module Startup Launcher (`static/launcher.html`) |
| `GET` | `/video` | Serve Video Generator Studio UI (`static/index.html`) |
| `GET` | `/favicon.ico` | Return empty/studio favicon without 404 console noise |
| `GET` | `/api/projects` | List all isolated projects in `projects/` with slide counts & render status |
| `POST` | `/api/projects` | Create new isolated project folder, `media/`, and starter `<name>.json` |
| `GET` | `/api/projects/{name}` | Load project JSON config, video availability, PPTX & email pack status |
| `PUT` | `/api/projects/{name}` | Save updated project JSON configuration |
| `GET` | `/api/projects/{name}/media` | List screenshots and video clips in `projects/{name}/media/` |
| `POST` | `/api/projects/{name}/media` | Upload image/video asset into `projects/{name}/media/` |
| `GET` | `/api/projects/{name}/media/{filename}` | Serve project media file |
| `GET` | `/api/projects/{name}/video` | Stream or download rendered presentation `.mp4` |
| `GET` | `/api/music` | List built-in & uploaded background music tracks in `assets/music/` |
| `POST` | `/api/music/upload` | Upload custom background music track (`.mp3`/`.wav`/`.ogg`/`.m4a`) |
| `GET` | `/api/music/file/{filename}` | Serve audio track for preview |
| `POST` | `/api/settings/elevenlabs-key` | Validate and persist `ELEVENLABS_API_KEY` to `.env` |
| `GET` | `/api/voices` | Unified voice catalog across Edge-TTS, ElevenLabs (`?quick=true`), and Open-Source |
| `POST` | `/api/preview-tts` | Synthesize and stream 1-slide voiceover preview sample |
| `POST` | `/api/projects/{name}/render` | Trigger asynchronous 1080p MP4 build via `build_video.py` |
| `GET` | `/api/render-status` | Poll live render status, current slide, percent complete, and errors |
| `GET` | `/api/projects/{name}/pptx` | Build/download 16:9 PowerPoint deck (`export_pptx.py`) |
| `POST` | `/api/projects/{name}/export-email` | Compress MP4 under `10/15/25 MB` and optionally bundle `.pptx` into `.zip` |
| `GET` | `/api/projects/{name}/email-video` | Download compressed email-sized `.mp4` |
| `GET` | `/api/projects/{name}/email-zip` | Download email bundle `.zip` |

### 6.2 PDF Manual Generator API (`pdf_manual_generator/router.py` — 19 routes)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/pdf-manual` | Serve PDF Manual Editor UI (`pdf_manual_generator/ui/index.html`) |
| `GET` | `/api/pdf-manual/example-config` | Load `manual_config.example.json` |
| `GET` | `/api/pdf-manual/images` | List available images in `uploads/` and `samples/` |
| `POST` | `/api/pdf-manual/upload-screenshot` | Upload screenshot into `pdf_manual_generator/uploads/` |
| `POST` | `/api/pdf-manual/upload-logo` | Replace PAD logo (`assets/pad_logo.<ext>`) via file upload or clipboard paste |
| `GET` | `/api/pdf-manual/file/{folder}/{filename}` | Serve module image asset (`assets`, `samples`, `uploads`) |
| `POST` | `/api/pdf-manual/generate` | Render PDF via isolated `.venv` subprocess (`generate.py`) and return preview/download URLs |
| `GET` | `/api/pdf-manual/output/{filename}` | Serve generated PDF inline or as attachment (`?download=1`) |
| `GET` | `/api/pdf-manual/capture-sessions` | Read `capture_studio/sessions/*/session_manifest.json` for picker modal |
| `POST` | `/api/pdf-manual/import-capture-session` | Copy selected annotated screenshots into `uploads/` and return action objects |
| `GET` | `/api/pdf-manual/drafts` | List saved manual drafts in `pdf_manual_generator/drafts/` |
| `GET` | `/api/pdf-manual/drafts/{draft_id}` | Load a saved draft `manual_config.json` |
| `PUT` | `/api/pdf-manual/drafts/{draft_id}` | Save/update an edited draft `manual_config.json` |
| `DELETE` | `/api/pdf-manual/drafts/{draft_id}` | Delete a saved draft |
| `GET` | `/api/pdf-manual/video-projects` | List Video Studio projects available for conversion or frame picking |
| `GET` | `/api/pdf-manual/video-projects/{name}/clips` | List video clips & durations in a Video Studio project |
| `GET` | `/api/pdf-manual/video-projects/{name}/media/{filename}` | Serve a project video clip to the Frame Picker `<video>` player |
| `POST` | `/api/pdf-manual/convert-from-video` | Convert Video Studio project → editable PAD manual draft + FFmpeg clip frames |
| `POST` | `/api/pdf-manual/extract-video-frame` | Extract crisp PNG frame at `timestamp_sec` from a project video clip |

### 6.3 Interactive Capture Studio API (`capture_studio/router.py` — 15 routes)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/capture-studio` | Serve Capture Studio UI (`capture_studio/ui/index.html`) |
| `GET` | `/api/capture/status` | Live browser connection, hover/click/full-page flags, recording timer & markers |
| `POST` | `/api/capture/open` | Create/open session and launch Chromium to `target_url` with injected overlay |
| `POST` | `/api/capture/hover-mode` | Live toggle `hover_enabled`, `click_to_capture`, and `full_page` |
| `POST` | `/api/capture/capture-step` | Capture current page (`raw.png` + Pillow `annotated.png`) and append to manifest |
| `POST` | `/api/capture/record/start` | Start CDP screencast recording + elapsed timer |
| `POST` | `/api/capture/record/pause` | Pause frame recording and freeze elapsed clock |
| `POST` | `/api/capture/record/resume` | Resume recording cleanly without timestamp drift |
| `POST` | `/api/capture/record/mark-step` | Record synchronized `start_sec` / `end_sec` step marker |
| `POST` | `/api/capture/record/stop` | Encode `clips/recording.mp4`, trim per-step `clips/step_NN.mp4`, persist manifest |
| `POST` | `/api/capture/close` | Terminate Chromium process and clean temporary profile directory |
| `GET` | `/api/capture/sessions` | List all saved sessions in `capture_studio/sessions/` |
| `GET` | `/api/capture/sessions/{name}` | Return full enriched `session_manifest.json` with asset URLs |
| `GET` | `/api/capture/sessions/{name}/file/{subpath}` | Serve captured PNG screenshots and MP4 clips |
| `POST` | `/api/capture/import-into-video-project` | Copy selected screenshots/clips into `projects/{name}/media/` and return slide payloads |

### 6.4 Key JSON Data Contracts

#### A. `session_manifest.json` (`capture_studio/sessions/{name}/session_manifest.json`)
```json
{
  "session_name": "gescie_walkthrough",
  "date": "2026-12-23",
  "target_url": "http://192.168.200.13:806/gescie2026/",
  "steps": [
    {
      "step_number": 1,
      "title": "Cliquer sur « CONNEXION »",
      "description": "Valide l'authentification utilisateur.",
      "element_label": "CONNEXION",
      "selector": "#A4",
      "bbox": [625.0, 248.4, 819.0, 284.4],
      "callout": { "num": 1, "x": 815.0, "y": 244.4, "box": [625.0, 248.4, 819.0, 284.4] },
      "raw_screenshot": "screenshots/step_01_raw.png",
      "annotated_screenshot": "screenshots/step_01_annotated.png"
    }
  ],
  "recording": {
    "full_clip": "clips/recording.mp4",
    "duration_sec": 12.4,
    "fps": 15,
    "markers": [
      { "step_number": 1, "title": "Connexion", "start_sec": 0.0, "end_sec": 5.2, "clip_path": "clips/step_01.mp4" }
    ]
  }
}
```

#### B. `manual_config.json` (`pdf_manual_generator/drafts/{id}.json`)
```json
{
  "app_name": "GESCIE V2",
  "recipient": "PAD",
  "version": "1.0",
  "date": "23/12/2026",
  "logo_path": "assets/pad_logo.png",
  "source_video_project": "gescie_v2",
  "include_general_features": false,
  "include_annexe": false,
  "single_flow": true,
  "modules_section_title": "Parcours applicatif",
  "styling": {
    "font_family": "\"Segoe UI\", \"Calibri\", \"Helvetica Neue\", Arial, sans-serif",
    "steps_font_size_pt": 12,
    "steps_highlight_color": "#EA580C",
    "steps_design": "tinted_card"
  },
  "modules": [
    {
      "name": "Parcours applicatif — GESCIE V2",
      "actions": [
        {
          "title": "Nouvel enregistrement courrier",
          "content_mode": "steps",
          "actor": "Utilisateur habilité",
          "prerequisites": "Ø",
          "steps": ["Confirmer la réception.", "Cliquer sur Nouveau et remplir les champs."],
          "screenshots": [
            {
              "path": "uploads/vp_gescie_v2_05_screen.png",
              "caption": "Nouvel enregistrement courrier",
              "callouts": [{ "number": 1, "x": 420, "y": 210, "color": "#EA580C" }],
              "arrows": [{ "x1": 200, "y1": 120, "x2": 390, "y2": 200, "color": "#EA580C" }],
              "source_video": { "project_name": "gescie_v2", "media_name": "clip.mp4", "timestamp_sec": 1.2, "duration_sec": 4.5 }
            }
          ],
          "final_result": "Le courrier est enregistré avec succès."
        }
      ]
    }
  ],
  "closing_page": {
    "enabled": true,
    "badge": "Fin du manuel utilisateur",
    "title": "Bonne compréhension et bonne prise en main !",
    "message": "Merci d'avoir consulté ce manuel utilisateur...",
    "support_note": "Besoin d'accompagnement ? Contactez la Direction des Systèmes d'Information (PAD)."
  }
}
```

---

## 7. Automated Test Coverage

The repository includes **10 automated Functional & End-to-End tests** runnable without external test runners (`unittest`):

| Test Suite | Tests | Verified Scope |
| :--- | :---: | :--- |
| `tests/test_e2e_modules.py` | 6 | Annotator badge pixels; `session_manifest.json` cross-picker round-trip; PAD-only PDF with `Sommaire`/`Table des figures`/zero vendor names; 3-button Startup Launcher & Back-to-Home navigation; real headless Chromium Capture Studio (2 hover-annotated screenshots + 3.5s MP4 recording with 2 trimmed step clips) imported into both PDF Manual and Video Generator; full-page scrollable height & Click-to-Capture persistence across page navigation; zero-regression check on existing `gescie_v2` project & `build_video.build_image_frame`. |
| `tests/test_video_to_pdf_manual.py` | 4 | UI trigger & staging controls presence; directional arrow pixel rendering (`screenshot_annotator.py`); full E2E conversion of a mixed PNG + 2-phase MP4 project → FFmpeg frame extraction at two timestamps (pixel-diff verified) → image swap → custom font/size/color/design → extra step & action → draft save/reload → PDF inspection (`1. Introduction`, `2. Parcours applicatif` single-flow without duplicate heading, `Bonne compréhension` closing page, zero Annexe/vendor names); real `gescie_v2` conversion smoke test. |

**Execution Commands:**
```powershell
# Launch application
.\.venv\Scripts\python.exe -m uvicorn app:app --reload --host 127.0.0.1 --port 8000

# Run full test suite (10/10 tests)
.\.venv\Scripts\python.exe tests\test_video_to_pdf_manual.py
.\.venv\Scripts\python.exe tests\test_e2e_modules.py
```

---

## 8. Engineering Self-Audit & Review Questions for Expert Developers & Analysts

This section intentionally surfaces architectural trade-offs and open technical questions to accelerate high-impact review and critique.

### 8.1 Identified Technical Debt & Enhancement Candidates
1. **Air-Gapped / Offline Intranet Frontend:** All 4 HTML pages load Tailwind CSS (`cdn.tailwindcss.com`) and Google Fonts from public CDNs. For offline corporate deployment inside PAD's intranet, Tailwind CSS and local fonts should be vendored into `static/vendor/`.
2. **Single-User In-Process State:** `CaptureBrowserController` and `render_state` are process-global singletons. If promoted from a desktop local studio to a shared multi-user intranet server, session/render state must move to a database (SQLite/PostgreSQL) + task queue (Celery/ARQ) with per-user browser containers.
3. **Path Containment Check Hardening:** Replace `str(target).startswith(str(base_resolved))` with `target.is_relative_to(base_resolved)` across all file-serving routes to eliminate sibling-prefix edge cases on Windows/Linux.
4. **Pillow 13 Forward Compatibility:** `build_video.py:103` emits a `DeprecationWarning` on `Image.fromarray(arr, mode="RGB")` (scheduled for removal in Pillow 13); drop the explicit `mode` argument.
5. **Large PDF Memory Efficiency:** Embedding high-resolution PNG screenshots as base64 data URIs inside the HTML template works cleanly for 10–25 page manuals, but 60+ page manuals would benefit from `file://` image references in `generate.py` and optional lossless PNG optimization.
6. **Cross-Origin `<iframe>` Capture:** Legacy enterprise apps that embed modules inside cross-origin iframes will not receive top-window mouse listeners unless CDP attaches to child frame targets (`Target.setAutoAttach`).
7. **Media Garbage Collection:** Extracted video frames and uploaded images accumulate in `pdf_manual_generator/uploads/`. Adding a "Prune unused uploads" maintenance endpoint/button would prevent long-term disk bloat.
8. **Project & Session Lifecycle Management:** Add UI actions to rename, duplicate, or safely delete Video Projects, Capture Sessions, and PDF Drafts (with confirmation modal).

### 8.2 Targeted Critique Prompts for Reviewers

#### For Software Architects & Backend Developers
1. **Deployment Model:** Should this remain a local desktop studio (`127.0.0.1` packaged via PyInstaller/Docker Desktop) or evolve into a shared intranet web service with authentication (LDAP/AD/SSO) and queued background workers?
2. **Storage & Versioning:** Is file-based JSON storage (`projects/`, `drafts/`, `sessions/`) sufficient for auditability and backup, or should manifests/revisions be tracked in SQLite + Git-style version snapshots?
3. **CDP vs. Playwright:** Does maintaining our zero-dependency threaded CDP client offer the best trade-off for restricted Windows environments, or would an offline Playwright bundle be preferable for long-term maintainability (frames, shadow DOM, popup windows)?
4. **Video Pipeline Optimization:** Would migrating frame composition from MoviePy to direct FFmpeg filtergraphs (`zoompan` + `overlay` + `xfade` + `loudnorm`) meaningfully cut render times and memory usage?

#### For Application Analysts & Functional Reviewers
5. **Documentation Completeness:** Does the streamlined PDF structure (*Cover → Sommaire / Table des figures → 1. Introduction → 2. Parcours applicatif → Executive Closing Page*) meet PAD's internal DSI standards for both operational staff and auditors, or should optional sections (e.g., *Prérequis techniques*, *Glossaire*, *Matrice des profils/habilitations*) be selectable via checkboxes?
6. **Smart Step Authoring:** When converting spoken video narration into manual steps, should an optional local/cloud AI text refiner turn conversational voiceover phrasing (*"Ensuite, cliquez ici..."*) into formal imperative manual steps (*"Cliquer sur le bouton Nouveau"*)?
7. **Accessibility & Localization:** Should the suite support bilingual French/English manuals (PAD official bilingualism: *Port Autonome de Douala / Port Authority of Douala*) with side-by-side or switchable template labels?
8. **Governance & Review Workflow:** Would analysts benefit from a "Draft → Under Review → Approved (Locked)" status badge on PDF manuals, with optional approval signatures on the Cover/Revision table?
