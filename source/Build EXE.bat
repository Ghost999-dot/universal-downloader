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
    if errorlevel 1 (
        echo make_icon.py failed. Check the script output.
        if not "%~1"=="auto" pause
        exit /b 1
    )
) else (
    echo make_icon.py not found - using the committed icon.ico as-is.
)
if not exist "icon.ico" (
    echo icon.ico not found. Cannot build without an icon.
    if not "%~1"=="auto" pause
    exit /b 1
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
    --collect-all cryptg ^
    --collect-all waitress ^
    "launcher.py"
if errorlevel 1 goto build_failed
if not exist "dist\Universal_Downloader.exe" goto build_failed

echo.
echo Stopping any running instance so the exe can be replaced...
taskkill /F /IM Universal_Downloader.exe >nul 2>&1
setlocal
set /a attempts=0
:try_replace
set /a attempts+=1
move /Y "dist\Universal_Downloader.exe" "..\Universal_Downloader.exe" >nul
if not errorlevel 1 goto replaced
if %attempts% GEQ 5 goto replace_failed
ping -n 2 127.0.0.1 >nul
goto try_replace

:replaced
rmdir /s /q build dist 2>nul
del /q "Universal_Downloader.spec" 2>nul
echo DONE. Updated ..\Universal_Downloader.exe
rem  pause only for a normal double-click; "Build EXE.bat auto" skips it for scripts
if not "%~1"=="auto" pause
exit /b 0

:build_failed
echo Build failed. Check the PyInstaller output.
goto failed

:replace_failed
echo Could not replace the EXE. The build was kept in dist.
:failed
if not "%~1"=="auto" pause
exit /b 1
