@echo off
title Build Universal Downloader EXE
cd /d "%~dp0"

echo ============================================================
echo  Rebuilding Universal_Downloader.exe from source\
echo ============================================================
echo.
echo Installing pinned dependencies + build tools from requirements-dev.txt...
py -3.14 -m pip install -r "..\requirements-dev.txt"
if errorlevel 1 (
    echo pip install failed. Scroll up for the error.
    if not "%~1"=="auto" pause
    exit /b 1
)

echo.
if exist "make_icon.py" (
    echo Refreshing the app icon...
    py -3.14 make_icon.py
) else (
    echo make_icon.py not found - using the committed icon.ico as-is.
)

echo.
echo Building... this can take a few minutes.
py -3.14 -m PyInstaller --clean --noconfirm --onefile --windowed --name "Universal_Downloader" ^
    --icon "icon.ico" ^
    --add-data "static;static" ^
    --add-data "icon.ico;." ^
    --collect-all yt_dlp ^
    --collect-all curl_cffi ^
    --collect-all telethon ^
    --collect-all waitress ^
    "launcher.py"

echo.
echo Stopping any running instance so the exe can be replaced...
taskkill /F /IM Universal_Downloader.exe >nul 2>&1
ping -n 3 127.0.0.1 >nul

if exist "dist\Universal_Downloader.exe" (
    move /Y "dist\Universal_Downloader.exe" "..\Universal_Downloader.exe" >nul
    rmdir /s /q build dist 2>nul
    del /q "Universal_Downloader.spec" 2>nul
    echo ============================================================
    echo  DONE. Updated  ..\Universal_Downloader.exe
    echo ============================================================
) else (
    echo Build did not produce an exe. Scroll up for the error.
)

rem  pause only for a normal double-click; "Build EXE.bat auto" skips it for scripts
if not "%~1"=="auto" pause
