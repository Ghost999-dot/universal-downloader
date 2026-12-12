@echo off
title UNI - label crops
cd /d "%~dp0"
echo Opening the crop labeller at http://127.0.0.1:9899
echo Keys: 1=dick  2=dildo  3=neither  space=skip  u=undo.  Click "Train now" when done.
start "" http://127.0.0.1:9899
".venv\Scripts\python.exe" review.py
pause
