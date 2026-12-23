# PAD PDF User Manual Generator (`pdf_manual_generator`)

Standalone, completely isolated Python module for generating standardized French enterprise PDF user manuals for the **Port Autonome de Douala (PAD)** from structured JSON/YAML documentation and UI screenshots.

- **Strict Isolation:** All code, templates, assets, dependencies, and virtual environment live exclusively inside `pdf_manual_generator/`. Nothing in the parent video generator pipeline is modified or shared.
- **PAD-Only Branding:** Uses only `assets/pad_logo.png` (cover & running headers). Zero third-party/vendor names or watermarks anywhere in the output.
- **Accurate Auto-Indexing:** Two-pass rendering calculates exact page numbers for both **Sommaire** (Table of Contents) and **Table des figures** (List of Figures), plus clickable PDF outline bookmarks.
- **Built-In Screenshot Annotator:** Automatically draws crisp, anti-aliased numbered orange/red callout badges (`1, 2, 3...`) and optional highlight boxes directly onto raw screenshots.

---

## Directory Structure

```text
pdf_manual_generator/
├── __init__.py
├── router.py                    # Self-contained FastAPI router (/pdf-manual & /api/pdf-manual/*)
├── generate.py                  # Main CLI & Python entry point (2-pass PDF builder)
├── screenshot_annotator.py      # Pillow helper for numbered callout badges & highlight boxes
├── create_sample_assets.py      # Creates sample PAD placeholder logo & UI screenshots
├── manual_config.example.json   # Complete 2-module example configuration
├── requirements.txt             # Isolated dependencies for this module only
├── README.md
├── ui/
│   └── index.html               # Dark-mode Web UI with click-to-annotate callouts & PDF viewer
├── assets/
│   └── pad_logo.png             # Replace with official Port Autonome de Douala logo
├── templates/
│   ├── manual.html              # Jinja2 HTML template
│   └── style.css                # Enterprise print layout & pagination CSS
├── samples/                     # Self-contained sample screenshots for testing
├── uploads/                     # Screenshots uploaded via the Web UI
└── output/                      # Generated PDF manuals
```

---

## Launch via the Web Studio (Recommended)

Start the unified studio server from the repository root (`Video_Maker\`):

```powershell
.\.venv\Scripts\python.exe -m uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

Then open **http://127.0.0.1:8000** and choose:
- **Video Generator** (`/video`) — existing Video Studio workflow.
- **PDF Manual Generator** (`/pdf-manual`) — interactive PAD PDF manual builder with screenshot uploads, click-to-place callout annotator, JSON import/export, and inline PDF preview/download.

---

## Setup on Windows (Isolated Virtual Environment)

Run these commands from the repository root (`Video_Maker\`):

```powershell
# 1. Create an isolated virtual environment inside pdf_manual_generator/
python -m venv pdf_manual_generator\.venv

# 2. Install module dependencies strictly inside pdf_manual_generator/.venv
.\pdf_manual_generator\.venv\Scripts\pip.exe install -r pdf_manual_generator\requirements.txt
```

> **Browser Engine Note:** `generate.py` automatically uses your existing Windows **Google Chrome** or **Microsoft Edge** installation via headless Chrome DevTools Protocol (`--engine auto` / `--engine chromium`)—zero extra browser or GTK downloads required! Optional `--engine playwright` and `--engine weasyprint` backends are also supported if installed.

---

## Quick Start — Generate the Test PDF

```powershell
# Generate the sample PAD logo and sample screenshots (if not already present)
.\pdf_manual_generator\.venv\Scripts\python.exe -m pdf_manual_generator.create_sample_assets

# Generate the example PDF manual
.\pdf_manual_generator\.venv\Scripts\python.exe -m pdf_manual_generator.generate --config pdf_manual_generator\manual_config.example.json
```

The test PDF is written to:
`pdf_manual_generator\output\Manuel_Utilisateur_GESCIE_v2.0.pdf`

To specify a custom output path:

```powershell
.\pdf_manual_generator\.venv\Scripts\python.exe -m pdf_manual_generator.generate `
    --config path\to\manual_config.json `
    --output pdf_manual_generator\output\Mon_Manuel.pdf
```

---

## Replacing the PAD Logo & Creating a Manual for Any App

1. **Official PAD Logo:** Replace `pdf_manual_generator/assets/pad_logo.png` with your official transparent PNG Port Autonome de Douala logo (or point `logo_path` in your config to your logo file).
2. **Copy Example Config:** Duplicate `manual_config.example.json` (JSON or YAML `.yaml` both work) and update:
   - `app_name`, `subtitle`, `version`, `date`, `authors`, `version_history`
   - `introduction` (`summary` + optional `objectives`)
   - `general_features` (`login`, `interface_overview`, `toolbar_legend`)
   - `modules` (each with `name`, `context`, `actors`, optional `workflow_steps` or `workflow_diagram`, and repeating `actions`)
   - `user_profile_actions` (`module`, `sub_module`, `action`)
3. **Annotate Screenshots Automatically:** Add a `callouts` array to any screenshot object in your config:
   ```json
   {
     "path": "samples/03_courrier_arrivee.png",
     "caption": "Formulaire de création d'un nouveau courrier arrivée",
     "callouts": [
       { "number": 1, "x": 575, "y": 178, "box": [482, 158, 678, 198] },
       { "number": 2, "x": 510, "y": 338 }
     ]
   }
   ```
   Or annotate a single image standalone via CLI:
   ```powershell
   .\pdf_manual_generator\.venv\Scripts\python.exe -m pdf_manual_generator.screenshot_annotator `
       --input pdf_manual_generator\samples\01_login.png `
       --output pdf_manual_generator\output\login_annotated.png `
       --callouts "1:420:308,2:420:402,3:420:486"
   ```
