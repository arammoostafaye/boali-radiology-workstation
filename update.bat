@echo off
chcp 65001 >nul
echo.
echo ========================================================
echo   Boali Radiology Workstation — Fast Direct Updater
echo ========================================================
echo.
echo [*] Downloading latest files directly from GitHub...

if exist runtime\python\python.exe (
    runtime\python\python.exe tools\fast_update.py
) else (
    python tools\fast_update.py
)

if %ERRORLEVEL% equ 0 (
    echo.
    echo [✓] Update completed successfully in 3 seconds!
    echo [*] Please restart the workstation or reload localhost:3000
) else (
    echo.
    echo [!] Update failed. Please check internet connection.
)
echo.
pause
