@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "NO_BROWSER=0"
if /I "%~1"=="--no-browser" set "NO_BROWSER=1"

echo ========================================================================
echo   Local Documentation ^& Media Studio - One-Click Launcher (Windows)
echo ========================================================================

REM 1. Locate system Python (used only during first-run setup)
set "SYS_PY="
where py >nul 2>&1
if !errorlevel! equ 0 (
    set "SYS_PY=py -3"
) else (
    where python >nul 2>&1
    if !errorlevel! equ 0 (
        set "SYS_PY=python"
    )
)

REM 2. Bootstrap root virtual environment on first run
if not exist ".venv\Scripts\python.exe" (
    if "!SYS_PY!"=="" (
        echo [ERROR] Python 3.11+ was not found on PATH. Please install Python 3 and re-run start.bat.
        pause
        exit /b 1
    )
    echo [Setup 1/3] Creating root virtual environment ^(.venv^)...
    !SYS_PY! -m venv .venv
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to create root .venv.
        pause
        exit /b 1
    )
    echo [Setup 1/3] Installing root studio dependencies...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to install root requirements.txt.
        pause
        exit /b 1
    )
)

REM 3. Bootstrap isolated PDF Manual Generator virtual environment on first run
if not exist "pdf_manual_generator\.venv\Scripts\python.exe" (
    if "!SYS_PY!"=="" (
        echo [ERROR] Python 3.11+ was not found on PATH.
        pause
        exit /b 1
    )
    echo [Setup 2/3] Creating isolated PDF virtual environment ^(pdf_manual_generator\.venv^)...
    !SYS_PY! -m venv pdf_manual_generator\.venv
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to create pdf_manual_generator\.venv.
        pause
        exit /b 1
    )
    echo [Setup 2/3] Installing PDF manual generator dependencies...
    "pdf_manual_generator\.venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    "pdf_manual_generator\.venv\Scripts\python.exe" -m pip install -r pdf_manual_generator\requirements.txt
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to install pdf_manual_generator\requirements.txt.
        pause
        exit /b 1
    )
)

REM 4. Generate CC0 ambient tech music pack if assets\music\ is empty
if not exist "assets\music\*.mp3" (
    echo [Setup 3/3] Generating built-in CC0 ambient music pack...
    ".venv\Scripts\python.exe" generate_music_pack.py
)

echo.
echo Starting Local Documentation ^& Media Studio at http://127.0.0.1:8000 ...
echo Press Ctrl+C in this window to stop the server.
echo.

if "%NO_BROWSER%"=="0" (
    start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"
)

".venv\Scripts\python.exe" -m uvicorn app:app --host 127.0.0.1 --port 8000
endlocal
