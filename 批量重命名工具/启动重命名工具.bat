@echo off
title File Renamer Tool
cd /d "%~dp0"
python main.py
if errorlevel 1 (
  echo.
  echo Program failed to start, see message above. Press any key to close.
  pause
)
