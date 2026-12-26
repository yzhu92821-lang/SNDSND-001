@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if errorlevel 1 (
    start "" python video_converter.py
) else (
    start "" pythonw video_converter.py
)
