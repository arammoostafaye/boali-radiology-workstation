@echo off
chcp 65001 >nul
echo.
echo ========================================================
echo   Boali 3D CT — High Quality VTK Engine Installer
echo ========================================================
echo.
echo [*] Downloading and installing official VTK 3D Engine for Windows...

if exist runtime\python\python.exe (
    runtime\python\python.exe -m pip install vtk -i https://pypi.tuna.tsinghua.edu.cn/simple --timeout 60
    if %ERRORLEVEL% neq 0 (
        runtime\python\python.exe -m pip install vtk
    )
) else (
    python -m pip install vtk
)

echo.
echo [*] Testing VTK 3D Engine...
if exist runtime\python\python.exe (
    runtime\python\python.exe -c "import vtk; print('[✓] SUCCESS: VTK 3D Ray-Casting Engine is ready!')"
) else (
    python -c "import vtk; print('[✓] SUCCESS: VTK 3D Ray-Casting Engine is ready!')"
)

echo.
pause
