# =============================================================================
# TCI CCTV Monitor - 24/7 Background Watchdog & Auto-Backup Runner
# Runs app.py --online continuously, auto-restarts on crash, and keeps daily
# consistent SQLite backups of data\cctv_tci.db without touching old history.
# =============================================================================

$ErrorActionPreference = "Continue"

$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ParentDir = Split-Path -Parent $AppDir
$DataDir = Join-Path $AppDir "data"
$BackupDir = Join-Path $DataDir "backups"
$LogFile = Join-Path $DataDir "watchdog.log"

if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
}
if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
}

function Write-WatchdogLog {
    param([string]$Message)
    try {
        if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -gt 2MB)) {
            $oldLog = "$LogFile.old"
            if (Test-Path $oldLog) { Remove-Item $oldLog -Force -ErrorAction SilentlyContinue }
            Rename-Item -Path $LogFile -NewName "watchdog.log.old" -Force -ErrorAction SilentlyContinue
        }
        $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Add-Content -Path $LogFile -Value "$ts [WATCHDOG] $Message" -Encoding UTF8
    } catch {}
}

# Single-instance mutex so Windows never runs duplicate watchdog instances
$mutex = $null
$hasHandle = $false
foreach ($mutexName in @("Global\TCI_CCTV_Monitor_24Jam_Mutex", "Local\TCI_CCTV_Monitor_24Jam_Mutex")) {
    try {
        $m = New-Object System.Threading.Mutex($false, $mutexName)
        if ($m.WaitOne(0, $false)) {
            $mutex = $m
            $hasHandle = $true
            break
        } else {
            Write-WatchdogLog "Instance TCI CCTV Monitor 24 Jam sudah berjalan ($mutexName). Keluar."
            $m.Dispose()
            exit 0
        }
    } catch [System.Threading.AbandonedMutexException] {
        $mutex = $m
        $hasHandle = $true
        break
    } catch {
        continue
    }
}

function Test-PythonHasDeps {
    param([string]$PyPath)
    if (-not (Test-Path $PyPath)) { return $false }
    try {
        $null = & $PyPath -c "import hikconnect, requests, httpx" 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Find-TCIPython {
    $candidates = New-Object System.Collections.Generic.List[string]

    $explicit = @(
        (Join-Path $AppDir ".venv\Scripts\python.exe"),
        (Join-Path $AppDir "venv\Scripts\python.exe"),
        (Join-Path $ParentDir "python\python.exe"),
        (Join-Path $ParentDir "python-portable\python.exe"),
        (Join-Path $ParentDir "python312\python.exe"),
        (Join-Path $ParentDir "runtime\python\python.exe"),
        (Join-Path $ParentDir "runtime\python.exe")
    )
    foreach ($c in $explicit) {
        if ((Test-Path $c) -and (-not $candidates.Contains($c))) {
            $candidates.Add($c)
        }
    }

    # Search portable python folders under ParentDir (max depth 3)
    try {
        Get-ChildItem -Path $ParentDir -Filter "python.exe" -Recurse -Depth 3 -ErrorAction SilentlyContinue | ForEach-Object {
            if (-not $candidates.Contains($_.FullName)) {
                $candidates.Add($_.FullName)
            }
        }
    } catch {}

    # System PATH python
    try {
        $cmdPy = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($cmdPy -and (Test-Path $cmdPy.Source) -and (-not $candidates.Contains($cmdPy.Source))) {
            $candidates.Add($cmdPy.Source)
        }
    } catch {}

    # Common Windows Python install locations
    foreach ($pattern in @(
        "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe",
        "C:\Python3*\python.exe",
        "C:\Program Files\Python3*\python.exe"
    )) {
        try {
            Get-ChildItem -Path $pattern -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object {
                if (-not $candidates.Contains($_.FullName)) {
                    $candidates.Add($_.FullName)
                }
            }
        } catch {}
    }

    foreach ($py in $candidates) {
        if (Test-PythonHasDeps -PyPath $py) {
            return $py
        }
    }

    if ($candidates.Count -gt 0) {
        return $candidates[0]
    }
    return $null
}

function Invoke-SafeDbBackup {
    param([string]$PyPath)
    $dbFile = Join-Path $DataDir "cctv_tci.db"
    if (-not (Test-Path $dbFile)) { return }

    $today = Get-Date -Format "yyyy-MM-dd"
    $destFile = Join-Path $BackupDir "cctv_tci_$today.db"
    if (Test-Path $destFile) { return }

    $pyOneLiner = "import sqlite3,sys; s=sqlite3.connect(sys.argv[1],timeout=15); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()"
    try {
        $null = & $PyPath -c $pyOneLiner $dbFile $destFile 2>$null
        if ($LASTEXITCODE -eq 0) {
            Write-WatchdogLog "Backup harian database berhasil: $destFile"
        } else {
            Write-WatchdogLog "Backup harian database gagal (exit $LASTEXITCODE)."
        }
        # Keep only the latest 14 daily backups
        Get-ChildItem -Path $BackupDir -Filter "cctv_tci_*.db" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending |
            Select-Object -Skip 14 |
            Remove-Item -Force -ErrorAction SilentlyContinue
    } catch {
        Write-WatchdogLog "Error backup database: $($_.Exception.Message)"
    }
}

try {
    Set-Location -Path $AppDir
    $pythonExe = Find-TCIPython
    if (-not $pythonExe) {
        Write-WatchdogLog "FATAL: python.exe tidak ditemukan di folder portable maupun sistem."
        exit 1
    }

    $dbFile = Join-Path $DataDir "cctv_tci.db"
    $dbInfo = if (Test-Path $dbFile) {
        $kb = [math]::Round((Get-Item $dbFile).Length / 1KB, 1)
        "ADA ($kb KB)"
    } else {
        "Belum ada (akan dibuat baru)"
    }

    Write-WatchdogLog "============================================================"
    Write-WatchdogLog "Memulai TCI CCTV Monitor 24/7 Watchdog"
    Write-WatchdogLog "AppDir   : $AppDir"
    Write-WatchdogLog "Python   : $pythonExe"
    Write-WatchdogLog "Database : $dbFile [$dbInfo]"
    Write-WatchdogLog "============================================================"

    $env:PYTHONIOENCODING = "utf-8"
    $env:PYTHONUNBUFFERED = "1"
    if (-not $env:TCI_ONLINE) {
        $env:TCI_ONLINE = "1"
    }

    $rapidFailures = 0

    while ($true) {
        Invoke-SafeDbBackup -PyPath $pythonExe

        $startTime = Get-Date
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $pythonExe
        $psi.Arguments = "`"$(Join-Path $AppDir 'app.py')`" --online"
        $psi.WorkingDirectory = $AppDir
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true

        $proc = [System.Diagnostics.Process]::Start($psi)
        Write-WatchdogLog "app.py dimulai (PID $($proc.Id))."
        $proc.WaitForExit()
        $exitCode = $proc.ExitCode
        $uptimeSec = ((Get-Date) - $startTime).TotalSeconds

        if ($uptimeSec -lt 15) {
            $rapidFailures++
        } else {
            $rapidFailures = 0
        }

        $delaySec = if ($rapidFailures -ge 3) { 20 } else { 5 }
        Write-WatchdogLog "app.py berhenti (ExitCode=$exitCode, Uptime=$([math]::Round($uptimeSec,1))s). Restart otomatis dalam $delaySec detik..."
        Start-Sleep -Seconds $delaySec
    }
} finally {
    if ($hasHandle -and $mutex) {
        try { $mutex.ReleaseMutex() } catch {}
        try { $mutex.Dispose() } catch {}
    }
}
