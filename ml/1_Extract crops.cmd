@echo off
title UNI - extract training crops
cd /d "%~dp0"
echo Harvesting candidate crops to label (from KushLove999 by default)...
".venv\Scripts\python.exe" extract_crops.py --max-videos 1500 --frames 10
echo.
echo Done. Next: run  "2_Label crops.cmd"
pause
