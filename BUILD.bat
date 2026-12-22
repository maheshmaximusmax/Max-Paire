@echo off
setlocal enabledelayedexpansion

echo ========================================================
echo   Max Paire v2.0 — Reproducible Windows Build Script
echo ========================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.12 x64 not found in PATH.
    echo Download it from https://www.python.org/downloads/
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/6] Creating virtual environment...
    python -m venv .venv
)

call .venv\Scripts\activate.bat

echo [2/6] Installing dependencies...
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
if errorlevel 1 exit /b 1

echo [3/6] Generating multi-size app icon...
python scripts\make_icon.py
if errorlevel 1 exit /b 1

echo [4/6] Running automated test suite...
pytest -q
if errorlevel 1 exit /b 1

echo [5/6] Building onedir bundle (for installer)...
set MAXPAIRE_MODE=onedir
pyinstaller --clean --noconfirm packaging\max_paire.spec
if errorlevel 1 exit /b 1

echo [5b/6] Building single-file portable executable...
set MAXPAIRE_MODE=onefile
pyinstaller --clean --noconfirm packaging\max_paire.spec
if errorlevel 1 exit /b 1

echo [6/6] Running smoke test on built executable...
dist\MaxPaire\MaxPaire.exe --diag
if errorlevel 1 (
    echo [ERROR] Smoke test failed!
    exit /b 1
)

where iscc >nul 2>&1
if not errorlevel 1 (
    echo [BONUS] Building one-click installer MaxPaire-Setup.exe...
    iscc packaging\installer.iss
) else if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" (
    echo [BONUS] Building one-click installer MaxPaire-Setup.exe...
    "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" packaging\installer.iss
) else (
    echo [INFO] Inno Setup 6 not found — skipping installer build.
    echo        Install from https://jrsoftware.org/isinfo.php to build MaxPaire-Setup.exe
)

echo.
echo Done! Outputs in dist\:
dir /b dist
pause
