@echo off
chcp 65001 >nul
echo.
echo ========================================================
echo   Boali 3D CT — Installing VTK into App Runtime
echo ========================================================
echo.

if exist runtime\python\python.exe (
    echo [*] Installing VTK into runtime\python ...
    runtime\python\python.exe -m pip install vtk -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn --default-timeout 180
) else (
    echo [*] Installing VTK into system python ...
    python -m pip install vtk -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn --default-timeout 180
)

echo.
pause
