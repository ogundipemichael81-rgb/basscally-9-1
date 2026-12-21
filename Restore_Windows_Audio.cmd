@echo off
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" restore_windows_audio.py
) else (
    python restore_windows_audio.py
)
if errorlevel 1 pause
