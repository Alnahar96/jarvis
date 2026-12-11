<#
.SYNOPSIS
    Writes a sanitized diagnostics report (no keys, names, paths or contents) to data\diagnostics-<time>.zip.
#>
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root
Write-Host ("PowerShell {0} on Windows {1}" -f $PSVersionTable.PSVersion, [Environment]::OSVersion.Version)
$Python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    Write-Host 'No .venv found - JARVIS is not installed. Run install.ps1.' -ForegroundColor Yellow
    foreach ($cmd in @('py', 'python', 'winget', 'tesseract')) {
        $c = Get-Command $cmd -ErrorAction SilentlyContinue
        Write-Host ("  {0,-10} {1}" -f $cmd, $(if ($c) { $c.Source } else { 'not found' }))
    }
    exit 1
}
& $Python -m app.diagnose
& $Python scripts\check_env.py
