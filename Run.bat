@echo off
rem Runs video-ai from source (development). Normal use: dist\video-ai.exe
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" call Build_EXE.bat
".venv\Scripts\python.exe" -I app\main.py %*
