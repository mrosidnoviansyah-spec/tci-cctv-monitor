# =============================================================================
# TCI CCTV Monitor - Installer & Aktivasi Website Online 24 Jam via Tailscale Funnel
# =============================================================================

param(
    [int]$Port = 8787,
    [switch]$NonInteractive,
    [switch]$PauseAtEnd
)

$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "Aktifkan TCI CCTV Monitor Online 24 Jam (Tailscale Funnel)"

$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $AppDir "data"
$DbFile = Join-Path $DataDir "cctv_tci.db"
$EnvFile = Join-Path $AppDir ".env"
$WatchdogScript = Join-Path $AppDir "run_24jam_watchdog.ps1"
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

function Find-TailscaleExe {
    $cmd = Get-Command tailscale -ErrorAction SilentlyContinue
    if ($cmd -and (Test-Path $cmd.Source)) { return $cmd.Source }
    foreach ($p in @(
        "C:\Program Files\Tailscale\tailscale.exe",
        "C:\Program Files (x86)\Tailscale\tailscale.exe"
    )) {
        if (Test-Path $p) { return $p }
    }
    return $null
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
    Write-Host "[INFO] Menghentikan proses lama (app.py / cloudflared.exe)..." -ForegroundColor Yellow
    try { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue } catch {}
    $escapedAppDir = [regex]::Escape($AppDir)
    try {
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            ($_.CommandLine -and ($_.CommandLine -match $escapedAppDir)) -and
            ($_.Name -in @("powershell.exe", "python.exe", "pythonw.exe", "cloudflared.exe")) -and
            ($_.ProcessId -ne $PID)
        } | ForEach-Object {
            if ($_.CommandLine -notmatch "SETUP_TAILSCALE_24JAM\.ps1" -and $_.CommandLine -notmatch "KELOLA_ONLINE_24JAM\.ps1") {
                try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch {}
            }
        }
    } catch {}
    Start-Sleep -Seconds 2
}

Clear-Host
Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  TCI CCTV MONITOR - WEBSITE ONLINE 24 JAM (TAILSCALE FUNNEL)" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host ""

$isAdmin = Test-IsAdmin
if ($isAdmin) {
    Write-Host "[OK] Mode Administrator aktif (Auto-Start saat PC menyala + Anti-Sleep)." -ForegroundColor Green
} else {
    Write-Host "[PERINGATAN] Tidak dijalankan sebagai Administrator." -ForegroundColor Yellow
    Write-Host "  Disarankan jalankan lewat AKTIFKAN_TAILSCALE_24JAM.bat (Run as Administrator)." -ForegroundColor Yellow
}

if (Test-Path $DbFile) {
    $dbKb = [math]::Round((Get-Item $DbFile).Length / 1KB, 1)
    Write-Host "[OK] Database aktif ditemukan : $DbFile ($dbKb KB)" -ForegroundColor Green
    Write-Host "     Semua data riwayat CCTV tetap utuh (tidak dihapus/ditimpa)." -ForegroundColor Green
}
Write-Host ""

# -----------------------------------------------------------------
# LANGKAH 1: Pastikan Tailscale terpasang
# -----------------------------------------------------------------
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "LANGKAH 1: PEMERIKSAAN & INSTALASI TAILSCALE" -ForegroundColor White
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray

$tsExe = Find-TailscaleExe
if (-not $tsExe) {
    Write-Host "[INFO] Tailscale belum terpasang. Menginstall Tailscale otomatis..." -ForegroundColor Yellow
    $installed = $false

    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "[INFO] Mencoba install lewat winget (Tailscale.Tailscale)..." -ForegroundColor Gray
        & winget install --id Tailscale.Tailscale --exact --source winget --accept-source-agreements --accept-package-agreements --silent
        Start-Sleep -Seconds 3
        $tsExe = Find-TailscaleExe
        if ($tsExe) { $installed = $true }
    }

    if (-not $installed) {
        Write-Host "[INFO] Mengunduh installer resmi Tailscale MSI..." -ForegroundColor Gray
        $msiPath = Join-Path $env:TEMP "tailscale-setup-latest-amd64.msi"
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri "https://pkgs.tailscale.com/stable/tailscale-setup-latest-amd64.msi" -OutFile $msiPath -UseBasicParsing
            Write-Host "[INFO] Menjalankan instalasi Tailscale MSI (mohon tunggu)..." -ForegroundColor Gray
            $proc = Start-Process -FilePath "msiexec.exe" -ArgumentList "/i `"$msiPath`" /qn /norestart" -Wait -PassThru
            Start-Sleep -Seconds 3
            $tsExe = Find-TailscaleExe
            if ($tsExe) { $installed = $true }
        } catch {
            Write-Host "[ERROR] Gagal mengunduh/install Tailscale: $($_.Exception.Message)" -ForegroundColor Red
        }
    }

    if (-not $tsExe) {
        Write-Host "[ERROR] Tailscale belum terdeteksi. Silakan install manual dari https://tailscale.com/download/windows lalu jalankan skrip ini lagi." -ForegroundColor Red
        if ((-not $NonInteractive) -or $PauseAtEnd) { Read-Host "Tekan Enter untuk keluar" }
        exit 1
    }
}
Write-Host "[OK] Tailscale ditemukan: $tsExe" -ForegroundColor Green

# Pastikan Windows Service Tailscale berjalan & Automatic (untuk 24 jam)
try {
    $svc = Get-Service -Name "Tailscale" -ErrorAction SilentlyContinue
    if ($svc) {
        if ($isAdmin) {
            Set-Service -Name "Tailscale" -StartupType Automatic -ErrorAction SilentlyContinue
        }
        if ($svc.Status -ne "Running") {
            Start-Service -Name "Tailscale" -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
        }
        Write-Host "[OK] Windows Service 'Tailscale' aktif (StartupType: Automatic)." -ForegroundColor Green
    }
} catch {}

# -----------------------------------------------------------------
# LANGKAH 2: Login Tailscale & Mode Unattended 24 Jam
# -----------------------------------------------------------------
Write-Host ""
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "LANGKAH 2: LOGIN TAILSCALE (MODE UNATTENDED 24 JAM)" -ForegroundColor White
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray

function Get-TailscaleStatusObj {
    try {
        $raw = & $tsExe status --json 2>$null
        if ($raw) { return ($raw | ConvertFrom-Json) }
    } catch {}
    return $null
}

$tsStatus = Get-TailscaleStatusObj
if (-not $tsStatus -or $tsStatus.BackendState -ne "Running") {
    Write-Host "[INFO] Tailscale belum login. Browser akan terbuka untuk login akun Tailscale Anda..." -ForegroundColor Yellow
    Write-Host "       (Mode --unattended diaktifkan agar Tailscale tetap hidup 24 jam walau PC terkunci/logout)" -ForegroundColor Gray
    & $tsExe up --unattended
    Start-Sleep -Seconds 2
    $tsStatus = Get-TailscaleStatusObj
} else {
    Write-Host "[OK] Tailscale sudah login & aktif. Memastikan mode --unattended aktif..." -ForegroundColor Green
    & $tsExe set --unattended 2>$null
}

if (-not $tsStatus -or $tsStatus.BackendState -ne "Running") {
    Write-Host "[ERROR] Tailscale masih belum berstatus Running. Silakan selesaikan login di browser lalu jalankan ulang skrip ini." -ForegroundColor Red
    if ((-not $NonInteractive) -or $PauseAtEnd) { Read-Host "Tekan Enter untuk keluar" }
    exit 1
}

$dnsName = ""
if ($tsStatus.Self -and $tsStatus.Self.DNSName) {
    $dnsName = ([string]$tsStatus.Self.DNSName).TrimEnd(".")
}
if (-not $dnsName) {
    Write-Host "[ERROR] MagicDNS belum aktif di akun Tailscale Anda!" -ForegroundColor Red
    Write-Host "  Buka https://login.tailscale.com/admin/dns -> aktifkan 'MagicDNS' dan 'HTTPS Certificates', lalu jalankan skrip ini lagi." -ForegroundColor Yellow
    if ((-not $NonInteractive) -or $PauseAtEnd) { Read-Host "Tekan Enter untuk keluar" }
    exit 1
}

$publicUrl = "https://$dnsName"
Write-Host "[OK] Hostname Tailscale permanen: $publicUrl" -ForegroundColor Cyan

# -----------------------------------------------------------------
# LANGKAH 3: Aktifkan Tailscale Funnel Permanen (Port 443 -> 127.0.0.1:8787)
# -----------------------------------------------------------------
Write-Host ""
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "LANGKAH 3: AKTIFKAN TAILSCALE FUNNEL (HTTPS PUBLIK 24 JAM)" -ForegroundColor White
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray

$oldEnv = Read-ExistingEnv
$portVal = if ($oldEnv["PORT"] -and $oldEnv["PORT"] -match "^\d+$") { [int]$oldEnv["PORT"] } else { $Port }

$funnelOk = $false
for ($attempt = 1; $attempt -le 2; $attempt++) {
    $funnelOut = (& $tsExe funnel --bg $portVal 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -eq 0) {
        $funnelOk = $true
        Write-Host "[OK] Tailscale Funnel AKTIF di background untuk port $portVal!" -ForegroundColor Green
        break
    }

    if ($funnelOut -match "(https://login\.tailscale\.com/\S+)") {
        $enableUrl = $Matches[1]
        Write-Host ""
        Write-Host "[PERLU 1 KLIK] Funnel belum diaktifkan di akun Tailscale Anda." -ForegroundColor Yellow
        Write-Host "  Link aktivasi: $enableUrl" -ForegroundColor Cyan
        Write-Host "  Membuka halaman aktivasi di browser..." -ForegroundColor Gray
        try { Start-Process $enableUrl } catch {}
        if (-not $NonInteractive) {
            Read-Host "Silakan klik 'Enable Funnel' di browser, lalu tekan Enter di sini untuk melanjutkan"
        } else {
            break
        }
    } else {
        Write-Host "[PERINGATAN] Output tailscale funnel: $funnelOut" -ForegroundColor Yellow
        break
    }
}

if (-not $funnelOk) {
    Write-Host "[PERINGATAN] Tailscale Funnel belum berhasil diaktifkan otomatis." -ForegroundColor Yellow
    Write-Host "  Pastikan MagicDNS, HTTPS Certificates, dan Funnel sudah aktif di https://login.tailscale.com/admin/dns" -ForegroundColor Yellow
}

# -----------------------------------------------------------------
# LANGKAH 4: Simpan Konfigurasi .env (Mode Tailscale Funnel)
# -----------------------------------------------------------------
Write-Host ""
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "LANGKAH 4: SIMPAN KONFIGURASI SERVER & AUTO-START 24 JAM" -ForegroundColor White
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray

$envLines = @(
    "# Konfigurasi Otomatis TCI CCTV Monitor Online 24 Jam (Tailscale Funnel)",
    "# Dibuat pada: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
    "HOST=::",
    "PORT=$portVal",
    "TCI_ONLINE=1",
    "TUNNEL_PROVIDER=tailscale_funnel",
    "TAILSCALE_PUBLIC_URL=$publicUrl",
    "PUBLIC_BASE_URL=$publicUrl",
    "CLOUDFLARE_TUNNEL_TOKEN=",
    "CLOUDFLARE_PUBLIC_URL="
)
if ($oldEnv["TCI_TEAM_ACCESS_CODE"]) {
    $envLines += "TCI_TEAM_ACCESS_CODE=$($oldEnv['TCI_TEAM_ACCESS_CODE'])"
}
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllLines($EnvFile, $envLines, $utf8NoBom)
Write-Host "[OK] Konfigurasi Tailscale Funnel tersimpan di: $EnvFile" -ForegroundColor Green

# Hentikan proses lama (termasuk cloudflared.exe)
Stop-ExistingMonitorProcesses

# Pasang/Perbarui Auto-Start 24 Jam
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
            -Description "Menjalankan website TCI CCTV Monitor secara otomatis 24 jam (auto-restart & Tailscale Funnel)." `
            -Force -ErrorAction Stop | Out-Null
        $useScheduledTask = $true
        if (Test-Path $StartupVbs) { Remove-Item $StartupVbs -Force -ErrorAction SilentlyContinue }
        Write-Host "[OK] Scheduled Task '$TaskName' (AtStartup/SYSTEM) terpasang!" -ForegroundColor Green
    } catch {
        Write-Host "[INFO] Scheduled Task gagal ($($_.Exception.Message)), beralih ke Startup User..." -ForegroundColor Yellow
    }

    # Firewall & Anti-Sleep
    try {
        $fwRuleName = "TCI CCTV Monitor Port $portVal"
        if (-not (Get-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue)) {
            New-NetFirewallRule -DisplayName $fwRuleName -Direction Inbound -Protocol TCP -LocalPort $portVal -Action Allow | Out-Null
        }
        & powercfg /change standby-timeout-ac 0 | Out-Null
        & powercfg /change hibernate-timeout-ac 0 | Out-Null
        Write-Host "[OK] Firewall Port $portVal & Anti-Sleep 24 Jam (AC) aktif." -ForegroundColor Green
    } catch {}
}

if (-not $useScheduledTask) {
    if (-not (Test-Path $StartupDir)) { New-Item -ItemType Directory -Path $StartupDir -Force | Out-Null }
    $escapedWatchdog = $WatchdogScript.Replace('"', '""')
    $vbsContent = @(
        'Set WshShell = CreateObject("WScript.Shell")',
        "WshShell.Run ""powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """"$escapedWatchdog"""""", 0, False"
    )
    [System.IO.File]::WriteAllLines($StartupVbs, $vbsContent, [System.Text.Encoding]::ASCII)
    Write-Host "[OK] Auto-Start Startup Windows terpasang: $StartupVbs" -ForegroundColor Green
}

# -----------------------------------------------------------------
# LANGKAH 5: Jalankan Server & Verifikasi End-to-End HTTPS
# -----------------------------------------------------------------
Write-Host ""
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "LANGKAH 5: VERIFIKASI SERVER LOKAL & HTTPS TAILSCALE FUNNEL" -ForegroundColor White
Write-Host "-----------------------------------------------------------------" -ForegroundColor DarkGray

if ($useScheduledTask) {
    Start-ScheduledTask -TaskName $TaskName
} else {
    Start-Process -FilePath "wscript.exe" -ArgumentList "`"$StartupVbs`"" -WindowStyle Hidden
}

Write-Host "Menunggu server lokal siap di http://127.0.0.1:$portVal/health ..." -ForegroundColor Gray
$localOk = $false
for ($i = 1; $i -le 30; $i++) {
    Start-Sleep -Seconds 1
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$portVal/health" -TimeoutSec 2 -ErrorAction Stop
        if ($resp.ok) { $localOk = $true; break }
    } catch {}
}

if (-not $localOk) {
    Write-Host "[PERINGATAN] Server lokal belum merespons dalam 30 detik. Cek $DataDir\server.log." -ForegroundColor Red
} else {
    Write-Host "[OK] Server lokal SEHAT (http://127.0.0.1:$portVal)." -ForegroundColor Green
}

$publicOk = $false
if ($funnelOk) {
    Write-Host "Memverifikasi akses publik HTTPS $publicUrl/health ..." -ForegroundColor Gray
    for ($j = 1; $j -le 12; $j++) {
        try {
            $pubResp = Invoke-RestMethod -Uri "$publicUrl/health" -TimeoutSec 5 -ErrorAction Stop
            if ($pubResp.ok) { $publicOk = $true; break }
        } catch {}
        Start-Sleep -Seconds 2
    }
}

$onlineInfo = $null
try {
    $dash = Invoke-RestMethod -Uri "http://127.0.0.1:$portVal/api/dashboard" -TimeoutSec 4 -ErrorAction Stop
    $onlineInfo = $dash.online_info
} catch {}

Write-Host ""
Write-Host "=================================================================" -ForegroundColor Green
Write-Host "   TCI CCTV MONITOR ONLINE 24 JAM (TAILSCALE FUNNEL) SIAP!" -ForegroundColor Green
Write-Host "=================================================================" -ForegroundColor Green
Write-Host "  URL PERMANEN 24J : $publicUrl" -ForegroundColor Cyan
Write-Host "  Status Publik    : $(if ($publicOk) { 'ONLINE & TERVERIFIKASI HTTPS' } else { 'Menunggu sertifikat HTTPS / aktivasi Funnel (tunggu 30-60 detik lalu buka link)' })" -ForegroundColor $(if ($publicOk) { "Green" } else { "Yellow" })
Write-Host "  Lokal PC Ini     : http://localhost:$portVal" -ForegroundColor White
if ($onlineInfo -and $onlineInfo.lan_url) {
    Write-Host "  WiFi/LAN Kantor  : $($onlineInfo.lan_url)" -ForegroundColor White
}
if ($onlineInfo -and $onlineInfo.team_access_code) {
    Write-Host "  Kode Login Tim   : $($onlineInfo.team_access_code)" -ForegroundColor Yellow
}
Write-Host "  Database Aktif   : $DbFile" -ForegroundColor Gray
Write-Host "  Backup Harian    : $DataDir\backups\" -ForegroundColor Gray
Write-Host "=================================================================" -ForegroundColor Green
Write-Host ""
Write-Host "URL di atas PERMANEN dan tetap aktif 24 jam walaupun PC restart." -ForegroundColor Gray
Write-Host "Tim bisa langsung buka dari HP/browser mana saja tanpa install Tailscale." -ForegroundColor Gray
Write-Host ""

if ((-not $NonInteractive) -or $PauseAtEnd) {
    Read-Host "Tekan Enter untuk menutup"
}
