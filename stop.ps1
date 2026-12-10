<#
.SYNOPSIS
    Stops the JARVIS process started by start.ps1 (and its child processes such as the controlled browser).
.DESCRIPTION
    Only a process recorded in data\jarvis.pid that is this installation's Python running "-m app" is stopped.
    Windows has no gentle stop signal for a hidden process; this is safe: the database is transactional and
    running tasks are checkpointed - after the next start they appear as "paused (interrupted)" and can be
    continued from the timeline.
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PidFile = Join-Path $Root 'data\jarvis.pid'
if (-not (Test-Path -LiteralPath $PidFile)) {
    Write-Host 'JARVIS is not running (no data\jarvis.pid). If it runs in a window, press Ctrl+C there.'
    exit 0
}
$id = [int](Get-Content -LiteralPath $PidFile | Select-Object -First 1)
$proc = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $id" -ErrorAction SilentlyContinue
if (-not $proc) {
    Remove-Item -LiteralPath $PidFile -Force
    Write-Host 'JARVIS was not running any more (stale PID file removed).'
    exit 0
}
$expected = Join-Path $Root '.venv\Scripts\python.exe'
if (($proc.ExecutablePath -ne $expected) -or ($proc.CommandLine -notmatch '-m\s+app(\s|$)')) {
    Write-Host "Process $id is not this JARVIS installation - it is NOT stopped." -ForegroundColor Yellow
    Remove-Item -LiteralPath $PidFile -Force
    exit 1
}
# The venv launcher starts the real interpreter as a child process: stop the whole tree.
& taskkill.exe /PID $id /T /F | Out-Null
$deadline = (Get-Date).AddSeconds(10)
while ((Get-Process -Id $id -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $deadline)) { Start-Sleep -Milliseconds 300 }
Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
Write-Host 'JARVIS stopped.' -ForegroundColor Green
