<#
.SYNOPSIS
    JARVIS doctor (0.6.1): checks the installation, shows a repair plan, writes a debug package.
.EXAMPLE
    .\doctor.ps1                 # checks
    .\doctor.ps1 -Repair         # show what would be changed (nothing is modified)
    .\doctor.ps1 -Repair -Apply  # apply, asking before each action
    .\doctor.ps1 -Export         # data\jarvis-doctor-<time>.zip (sanitized) for VS Code / support
#>
param([switch]$Repair, [switch]$Apply, [switch]$Yes, [switch]$Export, [switch]$Json)
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root
$argsList = @('-m', 'app.doctor')
if ($Json) { $argsList += '--json' }
if ($Repair) { $argsList += '--repair' }
if ($Apply) { $argsList += '--apply' }
if ($Yes) { $argsList += '--yes' }
if ($Export) { $argsList += '--export' }

$Venv = Join-Path $Root '.venv\Scripts\python.exe'
$python = $null
if (Test-Path -LiteralPath $Venv) {
    & $Venv -c "import sys" 2>$null
    if ($LASTEXITCODE -eq 0) { $python = $Venv }
}
if (-not $python) {
    # The .venv is missing or broken: the doctor needs only the Python standard library.
    foreach ($candidate in @(@('py', '-3.12'), @('py', '-3'), @('python'))) {
        $cmd = Get-Command $candidate[0] -ErrorAction SilentlyContinue
        if ($cmd) {
            $extra = @($candidate | Select-Object -Skip 1)
            & $cmd.Source @extra -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) { $python = $cmd.Source; $argsList = $extra + $argsList; break }
        }
    }
    if (-not $python) {
        Write-Host 'No working Python 3.12 found. Install it: winget install -e --id Python.Python.3.12' -ForegroundColor Yellow
        exit 1
    }
    Write-Host "The .venv is missing or broken - running the doctor with $python" -ForegroundColor Yellow
}
& $python @argsList
exit $LASTEXITCODE
