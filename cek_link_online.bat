@echo off
title Cek Status & Link Online Website CCTV TCI (24/7)
cd /d "%~dp0"

echo ==============================================================
echo   STATUS WEBSITE ONLINE 24 JAM — TCI CCTV MONITOR
echo ==============================================================
echo.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "try { $h = Invoke-RestMethod 'http://127.0.0.1:8787/health' -TimeoutSec 3; Write-Host '[ONLINE] Server lokal aktif! Waktu server:' $h.server_time -ForegroundColor Green } catch { Write-Host '[OFFLINE] Server belum berjalan. Jalankan start_background_24x7.vbs terlebih dahulu.' -ForegroundColor Red };" ^
  "if (Test-Path 'data\current_online_url.txt') { Write-Host ''; Write-Host '--- LINK INTERNET PUBLIK (CLOUDFLARE HTTPS) ---' -ForegroundColor Cyan; Get-Content 'data\current_online_url.txt' } else { Write-Host 'Link Cloudflare belum tercatat (tunggu 5-10 detik setelah server mulai).' -ForegroundColor Yellow };" ^
  "Write-Host ''; Write-Host 'Dashboard Lokal: http://localhost:8787' -ForegroundColor White"

echo.
set /p OPEN_NOW="Buka Dashboard di browser sekarang? (Y/N): "
if /i "%OPEN_NOW%"=="Y" start "" "http://localhost:8787"
