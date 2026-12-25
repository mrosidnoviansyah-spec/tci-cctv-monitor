# =============================================================================
# TCI CCTV Monitor - Panel Kelola Server Online 24 Jam
# =============================================================================

$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "Kelola TCI CCTV Monitor Online 24 Jam"

$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = Join-Path $AppDir "data"
$DbFile = Join-Path $DataDir "cctv_tci.db"
$BackupDir = Join-Path $DataDir "backups"
$EnvFile = Join-Path $AppDir ".env"
$ServerLog = Join-Path $DataDir "server.log"
$WatchdogLog = Join-Path $DataDir "watchdog.log"
$SetupScript = Join-Path $AppDir "SETUP_ONLINE_24JAM.ps1"
$TailscaleSetupScript = Join-Path $AppDir "SETUP_TAILSCALE_24JAM.ps1"
$TaskName = "TCI-CCTV-Monitor-24Jam"
$StartupDir = [Environment]::GetFolderPath("Startup")
$StartupVbs = Join-Path $StartupDir "TCI-CCTV-Monitor-24Jam.vbs"

function Get-ConfiguredPort {
    $port = 8787
    if (Test-Path $EnvFile) {
        Get-Content -Path $EnvFile -Encoding UTF8 | ForEach-Object {
            if ($_ -match "^\s*PORT\s*=\s*(\d+)") {
                $port = [int]$Matches[1]
            }
        }
    }
    return $port
}

function Stop-AllMonitorProcesses {
    try { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue } catch {}
    $escapedAppDir = [regex]::Escape($AppDir)
    try {
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            ($_.CommandLine -and ($_.CommandLine -match $escapedAppDir)) -and
            ($_.Name -in @("powershell.exe", "python.exe", "pythonw.exe", "cloudflared.exe")) -and
            ($_.ProcessId -ne $PID)
        } | ForEach-Object {
            if ($_.CommandLine -notmatch "KELOLA_ONLINE_24JAM\.ps1" -and $_.CommandLine -notmatch "SETUP_ONLINE_24JAM\.ps1") {
                try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch {}
            }
        }
    } catch {}
}

function Show-Status {
    $port = Get-ConfiguredPort
    Write-Host ""
    Write-Host "================ STATUS TCI CCTV MONITOR 24 JAM ================" -ForegroundColor Cyan

    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        Write-Host "  Task Auto-Start : TERPASANG (Task Scheduler - $($task.State))" -ForegroundColor Green
    } elseif (Test-Path $StartupVbs) {
        Write-Host "  Task Auto-Start : TERPASANG (Windows Startup User)" -ForegroundColor Green
    } else {
        Write-Host "  Task Auto-Start : BELUM TERPASANG" -ForegroundColor Yellow
    }

    if (Test-Path $DbFile) {
        $kb = [math]::Round((Get-Item $DbFile).Length / 1KB, 1)
        $mod = (Get-Item $DbFile).LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss")
        Write-Host "  Database SQLite : ADA ($kb KB, update: $mod)" -ForegroundColor Green
    } else {
        Write-Host "  Database SQLite : Belum ada" -ForegroundColor Yellow
    }

    try {
        $dash = Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/dashboard" -TimeoutSec 4 -ErrorAction Stop
        $oi = $dash.online_info
        Write-Host "  Web Server      : ONLINE (http://localhost:$port)" -ForegroundColor Green
        Write-Host "  URL LAN Kantor  : $($oi.lan_url)" -ForegroundColor White
        Write-Host "  Mode Tunnel     : $($oi.tunnel_mode)" -ForegroundColor White
        Write-Host "  Status Tunnel   : $($oi.status)" -ForegroundColor $(if ($oi.status -eq "online") { "Green" } else { "Yellow" })
        if ($oi.public_url) {
            Write-Host "  URL ONLINE 24J  : $($oi.public_url)" -ForegroundColor Cyan
        } else {
            Write-Host "  URL ONLINE 24J  : (belum aktif)" -ForegroundColor Yellow
        }
        if ($oi.team_access_code) {
            Write-Host "  Kode Login Tim  : $($oi.team_access_code)" -ForegroundColor Yellow
        }
        if ($oi.error) {
            Write-Host "  Pesan Tunnel    : $($oi.error)" -ForegroundColor Red
        }
    } catch {
        Write-Host "  Web Server      : OFFLINE / tidak merespons di port $port" -ForegroundColor Red
    }
    Write-Host "================================================================" -ForegroundColor Cyan
}

while ($true) {
    Clear-Host
    Show-Status
    Write-Host ""
    Write-Host "  [1] Refresh Status & URL Online"
    Write-Host "  [2] Restart Server 24 Jam"
    Write-Host "  [3] Stop Server Sementara"
    Write-Host "  [4] Lihat Log Server (40 baris terakhir)"
    Write-Host "  [5] Setup / Perbaiki Tailscale Funnel Online 24 Jam"
    Write-Host "  [6] Backup Database Sekarang (data\backups\)"
    Write-Host "  [7] Uninstall Auto-Start 24 Jam (database tetap aman)"
    Write-Host "  [8] Beralih ke Cloudflare Tunnel (opsional)"
    Write-Host "  [0] Keluar"
    Write-Host ""

    $choice = Read-Host "Pilih menu [0-8]"
    switch ($choice) {
        "1" {
            continue
        }
        "2" {
            Write-Host "`nMerestart server 24 jam..." -ForegroundColor Yellow
            Stop-AllMonitorProcesses
            Start-Sleep -Seconds 2
            $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
            if ($task) {
                Start-ScheduledTask -TaskName $TaskName
                Write-Host "Menunggu server menyala kembali..." -ForegroundColor Gray
                Start-Sleep -Seconds 5
            } elseif (Test-Path $StartupVbs) {
                Start-Process -FilePath "wscript.exe" -ArgumentList "`"$StartupVbs`"" -WindowStyle Hidden
                Write-Host "Menunggu server menyala kembali..." -ForegroundColor Gray
                Start-Sleep -Seconds 5
            } else {
                Write-Host "Auto-Start belum terpasang. Pilih menu [5] untuk memasang." -ForegroundColor Red
            }
            Read-Host "Tekan Enter untuk kembali"
        }
        "3" {
            Write-Host "`nMenghentikan server sementara..." -ForegroundColor Yellow
            Stop-AllMonitorProcesses
            Write-Host "[OK] Server dihentikan. Pilih menu [2] untuk menyalakan lagi." -ForegroundColor Green
            Read-Host "Tekan Enter untuk kembali"
        }
        "4" {
            Write-Host "`n--- LOG SERVER ($ServerLog) ---" -ForegroundColor Cyan
            if (Test-Path $ServerLog) {
                Get-Content -Path $ServerLog -Tail 40 -Encoding UTF8
            } else {
                Write-Host "(Belum ada server.log)" -ForegroundColor Yellow
            }
            Write-Host "`n--- LOG WATCHDOG ($WatchdogLog) ---" -ForegroundColor Cyan
            if (Test-Path $WatchdogLog) {
                Get-Content -Path $WatchdogLog -Tail 15 -Encoding UTF8
            } else {
                Write-Host "(Belum ada watchdog.log)" -ForegroundColor Yellow
            }
            Write-Host ""
            Read-Host "Tekan Enter untuk kembali"
        }
        "5" {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $TailscaleSetupScript
        }
        "8" {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $SetupScript
        }
        "6" {
            if (-not (Test-Path $DbFile)) {
                Write-Host "`nDatabase belum ditemukan di $DbFile" -ForegroundColor Yellow
            } else {
                if (-not (Test-Path $BackupDir)) { New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null }
                $ts = Get-Date -Format "yyyy-MM-dd_HHmmss"
                $dest = Join-Path $BackupDir "cctv_tci_manual_$ts.db"
                $pyCmd = Get-ChildItem -Path (Split-Path -Parent $AppDir) -Filter "python.exe" -Recurse -Depth 3 -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
                if (-not $pyCmd) {
                    $c = Get-Command python.exe -ErrorAction SilentlyContinue
                    if ($c) { $pyCmd = $c.Source }
                }
                $backedUp = $false
                if ($pyCmd) {
                    $pyOne = "import sqlite3,sys; s=sqlite3.connect(sys.argv[1],timeout=15); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()"
                    $null = & $pyCmd -c $pyOne $DbFile $dest 2>$null
                    if ($LASTEXITCODE -eq 0) { $backedUp = $true }
                }
                if (-not $backedUp) {
                    Copy-Item -Path $DbFile -Destination $dest -Force
                }
                Write-Host "`n[OK] Backup tersimpan di: $dest" -ForegroundColor Green
            }
            Read-Host "Tekan Enter untuk kembali"
        }
        "7" {
            $confirm = Read-Host "`nYakin ingin menghapus auto-start '$TaskName'? (Database tetap aman) [y/N]"
            if ($confirm -match "^[Yy]") {
                Stop-AllMonitorProcesses
                Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
                if (Test-Path $StartupVbs) { Remove-Item $StartupVbs -Force -ErrorAction SilentlyContinue }
                Write-Host "[OK] Auto-start 24 jam dihapus. Database Anda di $DbFile tetap utuh." -ForegroundColor Green
            }
            Read-Host "Tekan Enter untuk kembali"
        }
        "0" {
            exit 0
        }
        default {
            Start-Sleep -Milliseconds 500
        }
    }
}
