<#
.SYNOPSIS
    Runs the setup wizard again: AI provider, API key (hidden input, stored only in .env), first folder.
#>
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) { Write-Host 'Run install.ps1 first.' -ForegroundColor Red; exit 1 }
Set-Location -LiteralPath $Root
& $Python -m app.setup
Write-Host 'Restart JARVIS (stop.ps1, then start.ps1) so the new settings are used.'
