@echo off
title TCI All-Branch CCTV Automated Monitor Server (ONLINE)
cd /d "%~dp0"

echo ==============================================================
echo   TCI ALL-BRANCH CCTV AUTOMATED MONITOR (24/7 ONLINE SERVER)
echo ==============================================================
echo.

set "PY_EXE=python"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY_EXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY_EXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"

echo [1/3] Memeriksa dan memasang library Python (hikconnect, requests)...
"%PY_EXE%" -m pip install -r requirements.txt

if not exist "cloudflared.exe" (
    echo.
    echo [2/3] Mengunduh modul Cloudflare Tunnel ^(cloudflared.exe^) untuk akses online tim...
    "%PY_EXE%" -c "import urllib.request; urllib.request.urlretrieve('https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe', 'cloudflared.exe'); print('Selesai mengunduh cloudflared.exe')"
) else (
    echo.
    echo [2/3] Modul Cloudflare Tunnel ^(cloudflared.exe^) sudah tersedia.
)

echo.
echo [3/3] Menjalankan Server Monitoring + Link Online Tim ...
"%PY_EXE%" app.py --host :: --port 8787 --online --open-browser
pause
