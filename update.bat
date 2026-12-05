@echo off
chcp 65001 >nul
echo.
echo ========================================================
echo   Boali Radiology Workstation — Instant Code Update
echo ========================================================
echo.
echo [*] Downloading latest files directly from GitHub...

if exist runtime\python\python.exe (
    runtime\python\python.exe -c "import urllib.request, json, os; r=urllib.request.urlopen('https://raw.githubusercontent.com/arammoostafaye/boali-radiology-workstation/main/CHANGES.json'); data=json.loads(r.read()); [os.makedirs(os.path.dirname(f), exist_ok=True) or open(f, 'wb').write(urllib.request.urlopen('https://raw.githubusercontent.com/arammoostafaye/boali-radiology-workstation/main/' + f).read()) for f in data['files'] if f]; print('[✓] Updated successfully!')"
) else (
    python -c "import urllib.request, json, os; r=urllib.request.urlopen('https://raw.githubusercontent.com/arammoostafaye/boali-radiology-workstation/main/CHANGES.json'); data=json.loads(r.read()); [os.makedirs(os.path.dirname(f), exist_ok=True) or open(f, 'wb').write(urllib.request.urlopen('https://raw.githubusercontent.com/arammoostafaye/boali-radiology-workstation/main/' + f).read()) for f in data['files'] if f]; print('[✓] Updated successfully!')"
)

echo.
echo [✓] Done! Please restart services or refresh localhost:3000
echo.
pause
