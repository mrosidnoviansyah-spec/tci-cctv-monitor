$ErrorActionPreference = "Continue"
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $AppDir

# Prevent duplicate watchdog instances
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "Local\TCI_CCTV_Monitor_24x7_Watchdog", [ref]$createdNew)
if (-not $createdNew) {
    exit 0
}

$DataDir = Join-Path $AppDir "data"
if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
}
$LogFile = Join-Path $DataDir "server_24x7.log"

function Find-PythonExe {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"),
        "C:\Program Files\Python312\python.exe",
        "C:\Program Files\Python311\python.exe"
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and ($cmd.Source -notlike "*WindowsApps*")) {
        return $cmd.Source
    }
    return $null
}

try {
    while ($true) {
        $py = Find-PythonExe
        $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        if (-not $py) {
            Add-Content -Path $LogFile -Value "[$ts] [ERROR] Python tidak ditemukan. Mencoba lagi dalam 30 detik..."
            Start-Sleep -Seconds 30
            continue
        }

        Add-Content -Path $LogFile -Value "[$ts] [INFO] Menjalankan TCI CCTV Monitor Server 24/7 ($py)..."
        $p = Start-Process -FilePath $py `
            -ArgumentList @("app.py", "--host", "::", "--port", "8787", "--online") `
            -WorkingDirectory $AppDir `
            -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $DataDir "server_stdout.log") `
            -RedirectStandardError (Join-Path $DataDir "server_stderr.log") `
            -PassThru
        $p.WaitForExit()

        $tsEnd = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Add-Content -Path $LogFile -Value "[$tsEnd] [WARN] Server berhenti (ExitCode=$($p.ExitCode)). Restart otomatis dalam 5 detik..."
        Start-Sleep -Seconds 5
    }
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
