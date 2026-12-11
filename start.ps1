<#
.SYNOPSIS
    Starts JARVIS in the background and opens it in your browser (http://127.0.0.1:8000 by default).
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\start.ps1
    powershell -ExecutionPolicy Bypass -File .\start.ps1 -Foreground     # see the log in this window
#>
[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [switch]$Foreground,
    [int]$WaitSeconds = 60
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    Write-Host 'JARVIS is not installed yet. Run: powershell -ExecutionPolicy Bypass -File .\install.ps1' -ForegroundColor Red
    exit 1
}
$DataDir = Join-Path $Root 'data'
$LogDir = Join-Path $DataDir 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$PidFile = Join-Path $DataDir 'jarvis.pid'

$Port = 8000
$EnvFile = Join-Path $Root '.env'
if (Test-Path -LiteralPath $EnvFile) {
    foreach ($line in Get-Content -LiteralPath $EnvFile) {
        if ($line -match '^\s*JARVIS_PORT\s*=\s*(\d{4,5})\s*$') { $Port = [int]$Matches[1] }
    }
}
$Url = "http://127.0.0.1:$Port"
# 0.5: until the first-run setup is finished, the browser opens the setup page
$OpenUrl = if (Test-Path -LiteralPath (Join-Path $DataDir '.setup-done')) { $Url } else { "$Url/setup" }

function Test-Health {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "$Url/health" -TimeoutSec 2
        return ($response.StatusCode -eq 200 -and $response.Content -match '"version"')
    } catch { return $false }
}

if (Test-Path -LiteralPath $PidFile) {
    $old = Get-Content -LiteralPath $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($old -and (Get-Process -Id ([int]$old) -ErrorAction SilentlyContinue) -and (Test-Health)) {
        Write-Host "JARVIS is already running: $Url" -ForegroundColor Green
        if (-not $NoBrowser) { Start-Process $OpenUrl }
        exit 0
    }
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
}
if (Test-Health) {
    Write-Host "Something already answers on $Url (another JARVIS started without start.ps1?). Stop it first." -ForegroundColor Yellow
    exit 1
}

if ($Foreground) {
    Write-Host "JARVIS runs in this window - press Ctrl+C to stop. Open $Url"
    & $Python -m app
    exit $LASTEXITCODE
}

# keep the 10 newest log pairs
Get-ChildItem -LiteralPath $LogDir -Filter 'jarvis-*.log' -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -Skip 20 | Remove-Item -Force -ErrorAction SilentlyContinue
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$OutLog = Join-Path $LogDir "jarvis-$stamp.out.log"
$ErrLog = Join-Path $LogDir "jarvis-$stamp.err.log"
$proc = Start-Process -FilePath $Python -ArgumentList @('-m', 'app') -WorkingDirectory $Root -WindowStyle Hidden `
    -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog -PassThru
Set-Content -LiteralPath $PidFile -Value $proc.Id -Encoding Ascii
Write-Host "Starting JARVIS (process $($proc.Id)) ..."

$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
    if ($proc.HasExited) {
        Write-Host 'JARVIS stopped during start-up. Last log lines:' -ForegroundColor Red
        Get-Content -LiteralPath $ErrLog -Tail 25 -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
        Write-Host 'Run diagnose.ps1 for a full report.'
        exit 1
    }
    if (Test-Health) {
        Write-Host "JARVIS is running: $Url   (stop with stop.ps1, logs in data\logs)" -ForegroundColor Green
        if (-not $NoBrowser) { Start-Process $OpenUrl }
        exit 0
    }
    Start-Sleep -Milliseconds 500
}
Write-Host "JARVIS did not answer within $WaitSeconds s. Log: $ErrLog" -ForegroundColor Yellow
exit 1
