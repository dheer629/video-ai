@echo off
rem Runs the 10 benchmark tasks on this PC (it WILL open apps and type - do not touch the mouse/keyboard meanwhile).
rem Results: bench_results\bench_<time>.md and .json. One task only: Benchmark.bat --only 2
cd /d "%~dp0"
set "EXE=dist\video-ai.exe"
if not exist "%EXE%" set "EXE=video-ai.exe"
if exist "%EXE%" ( "%EXE%" --bench %* ) else ( ".venv\Scripts\python.exe" -I app\main.py --bench %* )
pause
