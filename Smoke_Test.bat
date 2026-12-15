@echo off
rem Checks this PC: UI Automation, screen capture, input, encrypted key store, local server, desktop window.
cd /d "%~dp0"
set "EXE=dist\video-ai.exe"
if not exist "%EXE%" set "EXE=video-ai.exe"
if exist "%EXE%" ( "%EXE%" --smoke --report smoke_report.txt ) else ( ".venv\Scripts\python.exe" -I app\main.py --smoke --report smoke_report.txt )
type smoke_report.txt
pause
