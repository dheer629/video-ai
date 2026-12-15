@echo off
rem Builds dist\video-ai.exe (one file, nothing to install on the target PC) and self-tests it.
rem Needs Python 3.12 (x64) on the build PC only.
setlocal
cd /d "%~dp0"
title video-ai - build EXE
where py >nul 2>nul && (set "PY=py -3.12") || (set "PY=python")
if not exist ".venv\Scripts\python.exe" (
  echo [1/4] Creating .venv ...
  %PY% -m venv .venv || ( echo Python 3.12 x64 is needed to build: https://www.python.org/downloads/ & pause & exit /b 1 )
)
echo [2/4] Installing build requirements ...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || ( echo pip failed & pause & exit /b 1 )
echo [3/4] Building ...
".venv\Scripts\python.exe" -I -m PyInstaller --noconfirm --clean video-ai.spec || ( echo BUILD FAILED & pause & exit /b 1 )
echo [4/4] Self-test of the built exe ...
start "" /wait "dist\video-ai.exe" --selftest --user-dir "%TEMP%\video-ai-selftest"
echo.
echo  Built: dist\video-ai.exe   - double-click it, or run Smoke_Test.bat to check this PC.
pause
