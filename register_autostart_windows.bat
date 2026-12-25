@echo off
cd /d "%~dp0"

echo ==============================================================
echo   DAFTAR AUTO-START SERVER 24/7 CCTV TCI (WINDOWS)
echo ==============================================================
echo.
set "APP_DIR=%~dp0"
set "VBS_PATH=%APP_DIR%start_background_24x7.vbs"

rem 1) Daftarkan di Windows Startup Folder user saat ini (tanpa butuh Admin)
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; $sc = $ws.CreateShortcut('%STARTUP_DIR%\TCI_CCTV_Monitor_24x7.lnk'); $sc.TargetPath = 'wscript.exe'; $sc.Arguments = '\"%VBS_PATH%\"'; $sc.WorkingDirectory = '%APP_DIR%'; $sc.Description = 'TCI CCTV Monitor 24/7 Online Server'; $sc.Save()"

rem 2) Daftarkan juga di Task Scheduler user saat ini (tanpa butuh Admin, unlimited runtime)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$a = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '\"%VBS_PATH%\"' -WorkingDirectory '%APP_DIR%'; $t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; $s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1); Register-ScheduledTask -TaskName 'TCI_CCTV_Monitor_24x7' -Action $a -Trigger $t -Settings $s -Force | Out-Null"

echo [SUKSES] Auto-Start 24/7 telah aktif!
echo   - Startup Shortcut : %STARTUP_DIR%\TCI_CCTV_Monitor_24x7.lnk
echo   - Mode Background  : Watchdog + Auto-Reconnect Cloudflare Tunnel
echo   - URL Lokal        : http://localhost:8787
echo   - Cek Link Publik  : Klik 2x cek_link_online.bat
echo.
pause
