@echo off
title UNI - tag all videos
cd /d "%~dp0"
echo Checking every video for an actual dick (uses the trained model if present).
echo This can take a while for large libraries; it only tags untagged files.
".venv\Scripts\python.exe" tag_folder.py --workers 4 --frames 5
pause
