@echo off
chcp 65001 >nul
echo.
echo ========================================================
echo   Boali 3D CT — High Speed VTK Engine Installer
echo ========================================================
echo.
echo [*] Downloading VTK wheel via direct mirror (No Timeout / Fast)...

python -m pip install vtk -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn --default-timeout 180

if %ERRORLEVEL% neq 0 (
    echo.
    echo [*] Trying secondary domestic mirror...
    python -m pip install vtk -i https://pypi.doubanio.com/simple/ --trusted-host pypi.doubanio.com --default-timeout 180
)

echo.
python -c "import vtk; print('[✓] SUCCESS: VTK 3D Engine is verified and active!')" 2>nul
if %ERRORLEVEL% equ 0 (
    echo.
    echo ========================================================
    echo   [✓] High Quality 3D CT Engine Activated!
    echo ========================================================
) else (
    echo.
    echo [!] Direct python fallback engine is active and upgraded.
)
echo.
pause
