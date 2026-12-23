#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

NO_BROWSER=0
if [[ "${1:-}" == "--no-browser" ]]; then
  NO_BROWSER=1
fi

echo "========================================================================"
echo "  Local Documentation & Media Studio — One-Click Launcher (macOS/Linux)"
echo "========================================================================"

SYS_PY=""
if command -v python3 >/dev/null 2>&1; then
  SYS_PY="python3"
elif command -v python >/dev/null 2>&1; then
  SYS_PY="python"
fi

# 1. Bootstrap root virtual environment on first run
if [[ ! -x ".venv/bin/python" ]]; then
  if [[ -z "$SYS_PY" ]]; then
    echo "[ERROR] Python 3.11+ was not found on PATH. Please install Python 3 and re-run ./start.sh."
    exit 1
  fi
  echo "[Setup 1/3] Creating root virtual environment (.venv)..."
  "$SYS_PY" -m venv .venv
  echo "[Setup 1/3] Installing root studio dependencies..."
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -r requirements.txt
fi

# 2. Bootstrap isolated PDF Manual Generator virtual environment on first run
if [[ ! -x "pdf_manual_generator/.venv/bin/python" ]]; then
  if [[ -z "$SYS_PY" ]]; then
    echo "[ERROR] Python 3.11+ was not found on PATH."
    exit 1
  fi
  echo "[Setup 2/3] Creating isolated PDF virtual environment (pdf_manual_generator/.venv)..."
  "$SYS_PY" -m venv pdf_manual_generator/.venv
  echo "[Setup 2/3] Installing PDF manual generator dependencies..."
  pdf_manual_generator/.venv/bin/python -m pip install --upgrade pip >/dev/null
  pdf_manual_generator/.venv/bin/python -m pip install -r pdf_manual_generator/requirements.txt
fi

# 3. Generate CC0 ambient tech music pack if assets/music/ is empty
if ! ls assets/music/*.mp3 >/dev/null 2>&1; then
  echo "[Setup 3/3] Generating built-in CC0 ambient music pack..."
  .venv/bin/python generate_music_pack.py
fi

echo ""
echo "Starting Local Documentation & Media Studio at http://127.0.0.1:8000 ..."
echo "Press Ctrl+C to stop the server."
echo ""

if [[ "$NO_BROWSER" -eq 0 ]]; then
  (
    sleep 2
    if command -v open >/dev/null 2>&1; then
      open "http://127.0.0.1:8000" >/dev/null 2>&1 || true
    elif command -v xdg-open >/dev/null 2>&1; then
      xdg-open "http://127.0.0.1:8000" >/dev/null 2>&1 || true
    fi
  ) &
fi

exec .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
