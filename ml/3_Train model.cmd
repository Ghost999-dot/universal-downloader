@echo off
title UNI - train dick-vs-dildo model
cd /d "%~dp0"
".venv\Scripts\python.exe" train.py
echo.
echo If it trained, re-tag so the model is applied:  "Tag all videos.cmd"
pause
