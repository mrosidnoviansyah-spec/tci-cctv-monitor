# =============================================================================
# TCI CCTV Monitor - Installer & Konfigurasi Website Online 24 Jam (Windows)
# =============================================================================

param(
    [string]$TunnelToken = "",
    [string]$PublicUrl = "",
    [switch]$QuickTunnel,
    [switch]$NonInteractive,
    [switch]$PauseAtEnd
)

$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "Pasang TCI CCTV Monitor Online 24 Jam"

$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ParentDir = Split-Path -Parent $AppDir
$DataDir = Join-Path $AppDir "data"
$DbFile = Join-Path $DataDir "cctv_tci.db"
$EnvFile = Join-Path $AppDir ".env"
$WatchdogScript = Join-Path $AppDir "run_24jam_watchdog.ps1"
$CloudflaredExe = Join-Path $AppDir "cloudflared.exe"
$TaskName = "TCI-CCTV-Monitor-24Jam"
$StartupDir = [Environment]::GetFolderPath("Startup")
$StartupVbs = Join-Path $StartupDir "TCI-CCTV-Monitor-24Jam.vbs"

function Test-IsAdmin {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        $p = New-Object Security.Principal.WindowsPrincipal($id)
        return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

function Read-ExistingEnv {
    $map = @{}
    if (Test-Path $EnvFile) {
        Get-Content -Path $EnvFile -Encoding UTF8 | ForEach-Object {
            $line = $_.Trim()
            if ($line -and (-not $line.StartsWith("#")) -and $line.Contains("=")) {
                $idx = $line.IndexOf("=")
                $k = $line.Substring(0, $idx).Trim()
                $v = $line.Substring($idx + 1).Trim().Trim('"').Trim("'")
                if ($k) { $map[$k] = $v }
            }
        }
    }
    return $map
}

function Stop-ExistingMonitorProcesses {
    Write-Host "[INFO] Menghentikan proses lama (jika ada)..." -ForegroundColor Yellow
    try {
        $existingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($existingTask) {
            Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        }
    } catch {}

    # Stop watchdog powershell, python app.py, and cloudflared belonging to this folder
    $escapedAppDir = [regex]::Escape($AppDir)
    try {
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            ($_.CommandLine -and ($_.CommandLine -match $escapedAppDir)) -and
            ($_.Name -in @("powershell.exe", "python.exe", "pythonw.exe", "cloudflared.exe")) -and
            ($_.ProcessId -ne $PID)
        } | ForEach-Object {
            if ($_.CommandLine -notmatch "SETUP_ONLINE_24JAM\.ps1" -and $_.CommandLine -notmatch "KELOLA_ONLINE_24JAM\.ps1") {
                try {
                    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
                } catch {}
            }
        }
    } catch {}
    Start-Sleep -Seconds 2
}

Clear-Host
Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "   PASANG TCI CCTV MONITOR - WEBSITE ONLINE 24 JAM (WINDOWS)" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host ""

$isAdmin = Test-IsAdmin
if ($isAdmin) {
    Write-Host "[OK] Mode Administrator aktif (Auto-Start saat PC menyala / sebelum login)." -ForegroundColor Green
} else {
    Write-Host "[PERINGATAN] Tidak dijalankan sebagai Administrator." -ForegroundColor Yellow
    Write-Host "  Task akan dipasang untuk user saat ini (jalan saat login Windows)." -ForegroundColor Yellow
    Write-Host "  Disarankan Klik Kanan PASANG_ONLINE_24JAM.bat -> Run as administrator." -ForegroundColor Yellow
}
Write-Host ""

# 1. Cek Database Lama
if (Test-Path $DbFile) {
    $dbKb = [math]::Round((Get-Item $DbFile).Length / 1KB, 1)
    Write-Host "[OK] Database lama ditemukan : $DbFile ($dbKb KB)" -ForegroundColor Green
    Write-Host "     Semua riwayat offline, rekap mingguan, & pengaturan TETAP DIPERTAHANKAN." -ForegroundColor Green
} else {
    Write-Host "[INFO] Database belum ada di $DbFile (akan dibuat otomatis saat jalan)." -ForegroundColor Yellow
}

# 2. Cek cloudflared.exe
if (Test-Path $CloudflaredExe) {
    Write-Host "[OK] cloudflared.exe siap    : $CloudflaredExe" -ForegroundColor Green
} else {
    $cfCmd = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cfCmd) {
        Write-Host "[OK] cloudflared siap (PATH) : $($cfCmd.Source)" -ForegroundColor Green
    } else {
        Write-Host "[PERINGATAN] cloudflared.exe tidak ditemukan di $AppDir!" -ForegroundColor Red
    }
}

Write-Host ""
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "LANGKAH 1: PILIH MODE URL WEBSITE ONLINE" -ForegroundColor White
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "  [1] URL PERMANEN (Cloudflare Named Tunnel + Domain Sendiri)" -ForegroundColor Cyan
Write-Host "      Contoh: https://cctv.domainanda.com (tidak pernah berubah)"
Write-Host "  [2] Quick Tunnel Gratis (Tanpa Domain dulu)" -ForegroundColor Yellow
Write-Host "      Contoh: https://xxxx.trycloudflare.com (berubah jika PC restart)"
Write-Host ""

$oldEnv = Read-ExistingEnv
$cfToken = ""
$cfPublicUrl = ""

if ($TunnelToken) {
    $cleanTok = ($TunnelToken -replace "\r|\n", "").Trim()
    if ($cleanTok -match "(?:install|--token)\s+([A-Za-z0-9_\-=\.]{40,})") {
        $cleanTok = $Matches[1].Trim()
    }
    $cfToken = $cleanTok
    $rawUrl = $PublicUrl.Trim().TrimEnd("/")
    if ($rawUrl -and ($rawUrl -notmatch "^https?://")) {
        $rawUrl = "https://$rawUrl"
    }
    $cfPublicUrl = $rawUrl
    Write-Host "[AUTO] Mode URL Permanen Cloudflare dipakai dari parameter." -ForegroundColor Cyan
} elseif ($QuickTunnel -or $NonInteractive) {
    if ($oldEnv["CLOUDFLARE_TUNNEL_TOKEN"] -and (-not $QuickTunnel)) {
        $cfToken = $oldEnv["CLOUDFLARE_TUNNEL_TOKEN"]
        $cfPublicUrl = $oldEnv["CLOUDFLARE_PUBLIC_URL"]
        Write-Host "[AUTO] Mempertahankan konfigurasi URL Permanen yang sudah ada." -ForegroundColor Cyan
    } else {
        Write-Host "[AUTO] Mode Quick Tunnel Gratis (*.trycloudflare.com) aktif." -ForegroundColor Yellow
    }
} else {
    $defaultMode = "1"
    $modeChoice = Read-Host "Pilih mode [1 atau 2] (default: $defaultMode)"
    if (-not $modeChoice) { $modeChoice = $defaultMode }

    if ($modeChoice -eq "1") {
        Write-Host ""
        Write-Host "Tips: Anda bisa tempel Token saja (eyJh...) ATAU seluruh perintah" -ForegroundColor DarkGray
        Write-Host "'cloudflared.exe service install eyJh...' dari Cloudflare Zero Trust." -ForegroundColor DarkGray
        if ($oldEnv["CLOUDFLARE_TUNNEL_TOKEN"]) {
            Write-Host "(Tekan Enter langsung untuk mempertahankan token yang sudah tersimpan)" -ForegroundColor DarkGray
        }
        $rawToken = Read-Host "Masukkan Cloudflare Tunnel Token"
        if (-not $rawToken -and $oldEnv["CLOUDFLARE_TUNNEL_TOKEN"]) {
            $cfToken = $oldEnv["CLOUDFLARE_TUNNEL_TOKEN"]
        } else {
            $cleanTok = ($rawToken -replace "\r|\n", "").Trim()
            # Extract JWT/base64 token if user pasted full cloudflared command
            if ($cleanTok -match "(?:install|--token)\s+([A-Za-z0-9_\-=\.]{40,})") {
                $cleanTok = $Matches[1].Trim()
            }
            $cfToken = $cleanTok
        }

        if (-not $cfToken) {
            Write-Host "[PERINGATAN] Token kosong! Beralih sementara ke Quick Tunnel Gratis." -ForegroundColor Yellow
        } else {
            $prevUrl = $oldEnv["CLOUDFLARE_PUBLIC_URL"]
            $urlPrompt = if ($prevUrl) { "Masukkan URL Domain Publik Anda [default: $prevUrl]" } else { "Masukkan URL Domain Publik Anda (contoh: https://cctv.domainanda.com)" }
            $rawUrl = Read-Host $urlPrompt
            if (-not $rawUrl -and $prevUrl) {
                $rawUrl = $prevUrl
            }
            $rawUrl = $rawUrl.Trim().TrimEnd("/")
            if ($rawUrl -and ($rawUrl -notmatch "^https?://")) {
                $rawUrl = "https://$rawUrl"
            }
            $cfPublicUrl = $rawUrl
        }
    }
}

Write-Host ""
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "LANGKAH 2: PORT & KODE AKSES LOGIN TIM" -ForegroundColor White
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
$portVal = if ($oldEnv["PORT"]) { $oldEnv["PORT"] } else { "8787" }
Write-Host "Port lokal server ditetapkan ke: $portVal (harus cocok dengan Cloudflare: http://127.0.0.1:$portVal)" -ForegroundColor Gray

$existingCodeEnv = $oldEnv["TCI_TEAM_ACCESS_CODE"]
if ($NonInteractive) {
    $finalCode = if ($existingCodeEnv) { $existingCodeEnv } else { "" }
} else {
    Write-Host "Kode Akses Login Tim melindungi website dari orang luar." -ForegroundColor Gray
    Write-Host "(Tekan Enter untuk mempertahankan kode di database; pengisian di sini berlaku jika kode masih default tci2026)" -ForegroundColor DarkGray
    $newCode = Read-Host "Kode Akses Login Tim (opsional)"
    $finalCode = if ($newCode) { $newCode.Trim() } elseif ($existingCodeEnv) { $existingCodeEnv } else { "" }
}

# 3. Tulis file .env (UTF-8 tanpa BOM)
$envLines = @(
    "# Konfigurasi Otomatis TCI CCTV Monitor Online 24 Jam",
    "# Dibuat pada: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
    "HOST=::",
    "PORT=$portVal",
    "TCI_ONLINE=1",
    "CLOUDFLARE_TUNNEL_TOKEN=$cfToken",
    "CLOUDFLARE_PUBLIC_URL=$cfPublicUrl"
)
if ($finalCode) {
    $envLines += "TCI_TEAM_ACCESS_CODE=$finalCode"
}
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllLines($EnvFile, $envLines, $utf8NoBom)
Write-Host ""
Write-Host "[OK] Konfigurasi tersimpan di: $EnvFile" -ForegroundColor Green

# 4. Hentikan proses lama jika ada
Stop-ExistingMonitorProcesses

# 5. Daftarkan Auto-Start 24 Jam (Task Scheduler jika Admin, atau Startup VBS jika User standar)
Write-Host ""
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "LANGKAH 3: PASANG AUTO-START 24 JAM (WINDOWS)" -ForegroundColor White
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray

$useScheduledTask = $false

if ($isAdmin) {
    $taskAction = New-ScheduledTaskAction `
        -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$WatchdogScript`"" `
        -WorkingDirectory $AppDir

    $taskSettings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 999 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -Hidden

    $taskTrigger = New-ScheduledTaskTrigger -AtStartup
    $taskPrincipal = New-ScheduledTaskPrincipal -UserId "NT AUTHORITY\SYSTEM" -LogonType ServiceAccount -RunLevel Highest

    try {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
        Register-ScheduledTask `
            -TaskName $TaskName `
            -Action $taskAction `
            -Trigger $taskTrigger `
            -Settings $taskSettings `
            -Principal $taskPrincipal `
            -Description "Menjalankan website TCI CCTV Monitor secara otomatis 24 jam (auto-restart & Cloudflare Tunnel)." `
            -Force -ErrorAction Stop | Out-Null
        $useScheduledTask = $true
        if (Test-Path $StartupVbs) { Remove-Item $StartupVbs -Force -ErrorAction SilentlyContinue }
        Write-Host "[OK] Scheduled Task '$TaskName' (AtStartup/SYSTEM) berhasil dipasang!" -ForegroundColor Green
    } catch {
        Write-Host "[INFO] Scheduled Task tidak diizinkan ($($_.Exception.Message)), beralih ke Startup User..." -ForegroundColor Yellow
    }
}

if (-not $useScheduledTask) {
    try {
        if (-not (Test-Path $StartupDir)) {
            New-Item -ItemType Directory -Path $StartupDir -Force | Out-Null
        }
        $escapedWatchdog = $WatchdogScript.Replace('"', '""')
        $vbsContent = @(
            'Set WshShell = CreateObject("WScript.Shell")',
            "WshShell.Run ""powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """"$escapedWatchdog"""""", 0, False"
        )
        [System.IO.File]::WriteAllLines($StartupVbs, $vbsContent, [System.Text.Encoding]::ASCII)
        Write-Host "[OK] Auto-Start Startup Windows berhasil dipasang: $StartupVbs" -ForegroundColor Green
    } catch {
        Write-Host "[ERROR] Gagal memasang Auto-Start: $($_.Exception.Message)" -ForegroundColor Red
        if ((-not $NonInteractive) -or $PauseAtEnd) { Read-Host "Tekan Enter untuk keluar" }
        exit 1
    }
}

# 6. Firewall & Anti-Sleep (khusus Admin)
if ($isAdmin) {
    Write-Host ""
    Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
    Write-Host "LANGKAH 4: FIREWALL LAN & ANTI-SLEEP WINDOWS 24 JAM" -ForegroundColor White
    Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
    try {
        $fwRuleName = "TCI CCTV Monitor Port $portVal"
        $existingFw = Get-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue
        if (-not $existingFw) {
            New-NetFirewallRule -DisplayName $fwRuleName -Direction Inbound -Protocol TCP -LocalPort ([int]$portVal) -Action Allow | Out-Null
            Write-Host "[OK] Windows Firewall TCP Port $portVal dibuka untuk akses WiFi/LAN." -ForegroundColor Green
        } else {
            Write-Host "[OK] Windows Firewall TCP Port $portVal sudah aktif." -ForegroundColor Green
        }
    } catch {
        Write-Host "[INFO] Lewati aturan Firewall: $($_.Exception.Message)" -ForegroundColor Yellow
    }

    $antiSleep = if ($NonInteractive) { "Y" } else { Read-Host "Nonaktifkan Sleep/Hibernate saat PC dicolok listrik agar online 24 jam? [Y/n] (default: Y)" }
    if (-not $antiSleep -or $antiSleep -match "^[Yy]") {
        try {
            & powercfg /change standby-timeout-ac 0 | Out-Null
            & powercfg /change hibernate-timeout-ac 0 | Out-Null
            Write-Host "[OK] Sleep & Hibernate (AC) dinonaktifkan -> PC siap menyala 24 jam." -ForegroundColor Green
        } catch {
            Write-Host "[INFO] Gagal mengatur powercfg: $($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
}

# 7. Jalankan Task sekarang & Verifikasi Online
Write-Host ""
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "LANGKAH 5: MENJALANKAN SERVER & VERIFIKASI KONEKSI ONLINE" -ForegroundColor White
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray

if ($useScheduledTask) {
    Start-ScheduledTask -TaskName $TaskName
} else {
    Start-Process -FilePath "wscript.exe" -ArgumentList "`"$StartupVbs`"" -WindowStyle Hidden
}
Write-Host "Menunggu server web siap di http://127.0.0.1:$portVal/health ..." -ForegroundColor Gray

$healthy = $false
for ($i = 1; $i -le 30; $i++) {
    Start-Sleep -Seconds 1
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$portVal/health" -TimeoutSec 2 -ErrorAction Stop
        if ($resp.ok) {
            $healthy = $true
            break
        }
    } catch {}
}

if (-not $healthy) {
    Write-Host "[PERINGATAN] Server belum merespons dalam 30 detik." -ForegroundColor Red
    Write-Host "Cek log di: $DataDir\watchdog.log dan $DataDir\server.log" -ForegroundColor Yellow
    if ((-not $NonInteractive) -or $PauseAtEnd) { Read-Host "Tekan Enter untuk keluar" }
    exit 1
}

Write-Host "[OK] Server lokal AKTIF dan SEHAT!" -ForegroundColor Green
Write-Host "Menunggu Cloudflare Tunnel tersambung..." -ForegroundColor Gray

$onlineInfo = $null
for ($j = 1; $j -le 20; $j++) {
    try {
        $dash = Invoke-RestMethod -Uri "http://127.0.0.1:$portVal/api/dashboard" -TimeoutSec 4 -ErrorAction Stop
        $onlineInfo = $dash.online_info
        if ($onlineInfo -and $onlineInfo.status -eq "online" -and $onlineInfo.public_url) {
            break
        }
    } catch {}
    Start-Sleep -Seconds 1
}

Write-Host ""
Write-Host "=================================================================" -ForegroundColor Green
Write-Host "   TCI CCTV MONITOR ONLINE 24 JAM SUDAH AKTIF!" -ForegroundColor Green
Write-Host "=================================================================" -ForegroundColor Green
Write-Host "  Lokal PC Ini   : http://localhost:$portVal" -ForegroundColor White
if ($onlineInfo -and $onlineInfo.lan_url) {
    Write-Host "  WiFi/LAN Kantor: $($onlineInfo.lan_url)" -ForegroundColor White
}
if ($onlineInfo -and $onlineInfo.public_url) {
    Write-Host "  URL ONLINE 24J : $($onlineInfo.public_url)" -ForegroundColor Cyan
} elseif ($cfPublicUrl) {
    Write-Host "  URL ONLINE 24J : $cfPublicUrl" -ForegroundColor Cyan
} else {
    Write-Host "  URL ONLINE 24J : (sedang menyambung, cek lewat KELOLA_ONLINE_24JAM.bat)" -ForegroundColor Yellow
}
if ($onlineInfo) {
    Write-Host "  Status Tunnel  : $($onlineInfo.status) (Mode: $($onlineInfo.tunnel_mode))" -ForegroundColor White
    if ($onlineInfo.team_access_code) {
        Write-Host "  Kode Login Tim : $($onlineInfo.team_access_code)" -ForegroundColor Yellow
    }
    if ($onlineInfo.error) {
        Write-Host "  Catatan Tunnel : $($onlineInfo.error)" -ForegroundColor Yellow
    }
}
Write-Host "  Database Aktif : $DbFile" -ForegroundColor Gray
Write-Host "  Backup Harian  : $DataDir\backups\" -ForegroundColor Gray
Write-Host "  Log Server     : $DataDir\server.log" -ForegroundColor Gray
Write-Host "=================================================================" -ForegroundColor Green
Write-Host ""
Write-Host "Server sekarang berjalan di background 24 jam (otomatis hidup lagi" -ForegroundColor Gray
Write-Host "jika PC restart). Anda aman menutup jendela ini." -ForegroundColor Gray
Write-Host ""
if ((-not $NonInteractive) -or $PauseAtEnd) {
    Read-Host "Tekan Enter untuk menutup"
}
