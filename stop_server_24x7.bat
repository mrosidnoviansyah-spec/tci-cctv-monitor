@echo off
title Hentikan Server 24/7 CCTV TCI
echo Menghentikan watchdog, Python server, dan Cloudflare Tunnel TCI CCTV Monitor...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Get-CimInstance Win32_Process | Where-Object { ($_.Name -match 'powershell' -and $_.CommandLine -match 'run_server_24x7.ps1') -or ($_.Name -match 'python' -and $_.CommandLine -match 'app\.py') -or ($_.Name -match 'cloudflared') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Write-Host 'Stopped PID' $_.ProcessId $_.Name }"
echo Selesai.
pause
