<#
.SYNOPSIS
    Installs JARVIS for the current Windows user. No administrator rights are needed.

.DESCRIPTION
    Checks Windows, Python 3.12, free disk space and Microsoft Edge; creates the private virtual environment
    (.venv) in this folder; installs the pinned dependencies; creates your private .env file; optionally helps
    with Tesseract OCR; runs the first-run setup wizard (AI provider, API key, first folder) and the
    environment check. Nothing outside this folder is changed except what you agree to (Tesseract via winget,
    a Start-menu shortcut).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -Embeddings -Shortcut
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -NonInteractive -Dev     # CI / scripted
#>
[CmdletBinding()]
param(
    [switch]$Dev,          # also install the test tools (pytest)
    [switch]$Embeddings,   # multilingual search (Arabic/German/English) with a local model (~200 MB packages)
    [switch]$Voice,        # local Whisper speech recognition (large download on first use)
    [switch]$HandsFree,    # 0.6: "Hey JARVIS" wake word (onnxruntime, ~3 MB models from GitHub), offline voice
                           #      output (eSpeak NG) and the tray icon
    [switch]$Tray,         # 0.6: only the tray icon (pystray, small)
    [switch]$NoWizard,     # (kept for compatibility) the setup now runs in the browser after start.ps1
    [switch]$ConsoleWizard, # run the old console questions instead of the browser setup page
    [switch]$NonInteractive, # never ask anything (CI, scripted installs): optional parts are skipped
    [switch]$Shortcut      # create a "JARVIS" entry in your Start menu
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

function Write-Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host "    OK  $Text" -ForegroundColor Green }
function Write-Note([string]$Text) { Write-Host "    !!  $Text" -ForegroundColor Yellow }
function Stop-Install([string]$Text) { Write-Host "    XX  $Text" -ForegroundColor Red; exit 1 }
# Windows PowerShell 5.1 turns stderr output of programs into errors when $ErrorActionPreference is 'Stop'.
# Probing commands (which may legitimately print to stderr) therefore run with 'Continue'.
function Invoke-Probe([scriptblock]$Block) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $Block } finally { $ErrorActionPreference = $previous }
}
function Ask-Yes([string]$Question) {
    if ($NonInteractive) { return $false }
    $answer = Read-Host "$Question [y/N]"
    return ($answer -match '^(y|yes|j|ja)$')
}

# ------------------------------------------------------------------ 1. Windows
Write-Step 'Checking Windows'
$version = [Environment]::OSVersion.Version
if ($version.Major -lt 10) { Stop-Install 'Windows 10 or 11 is required.' }
Write-Ok ("Windows {0}.{1} build {2}, PowerShell {3}" -f $version.Major, $version.Minor, $version.Build, $PSVersionTable.PSVersion)
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$isAdmin = ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) { Write-Note 'You are running as administrator. That is not needed - JARVIS installs for your user only.' }

$drive = Get-PSDrive -Name ($Root.Substring(0, 1)) -ErrorAction SilentlyContinue
if ($drive -and $drive.Free -lt 2GB) { Stop-Install ("Only {0:N1} GB free on drive {1}: - at least 2 GB are needed." -f ($drive.Free / 1GB), $drive.Name) }

# ------------------------------------------------------------------ 2. Python 3.12
Write-Step 'Checking Python 3.12'
$PyExe = $null
$PyArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    Invoke-Probe { & py -3.12 -c "import sys" 2>$null | Out-Null }
    if ($LASTEXITCODE -eq 0) { $PyExe = 'py'; $PyArgs = @('-3.12') }
}
if (-not $PyExe -and (Get-Command python -ErrorAction SilentlyContinue)) {
    $found = Invoke-Probe { & python -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null }
    if ($LASTEXITCODE -eq 0 -and "$found" -match '^3\.(1[2-9])$') { $PyExe = 'python' }
}
if (-not $PyExe) {
    Write-Note 'Python 3.12 was not found.'
    Write-Host '    Install it for your user (no administrator rights needed), then open a NEW PowerShell window:'
    Write-Host '        winget install -e --id Python.Python.3.12 --scope user'
    Write-Host '    or download it from https://www.python.org/downloads/windows/ (tick "Add python.exe to PATH").'
    Stop-Install 'Install Python 3.12 and run install.ps1 again.'
}
Write-Ok ("Python: {0} {1}" -f $PyExe, ($PyArgs -join ' '))

# ------------------------------------------------------------------ 3. virtual environment + packages
$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Step 'Creating the private Python environment (.venv)'
    Invoke-Probe { & $PyExe @PyArgs -m venv .venv }
    if ($LASTEXITCODE -ne 0) { Stop-Install 'Could not create .venv.' }
}
Write-Ok '.venv ready'

$extras = @('browser', 'windows')
if ($Dev) { $extras += 'dev' }
if ($Embeddings) { $extras += 'embeddings' }
if ($Voice) { $extras += 'voice' }
if ($HandsFree) { $extras += @('wakeword', 'tts', 'desktop') }
elseif ($Tray) { $extras += 'desktop' }
Write-Step ("Installing JARVIS and its pinned dependencies ({0})" -f ($extras -join ', '))
Invoke-Probe { & $VenvPython -m pip install --disable-pip-version-check --upgrade pip }
if ($LASTEXITCODE -ne 0) { Stop-Install 'pip could not be updated (check your internet connection or proxy).' }
$spec = ".[{0}]" -f ($extras -join ',')
Invoke-Probe { & $VenvPython -m pip install --disable-pip-version-check -e $spec -c constraints.txt }
if ($LASTEXITCODE -ne 0) { Stop-Install 'Installing the dependencies failed. Run diagnose.ps1 and see docs/TROUBLESHOOTING.md.' }
Write-Ok 'Dependencies installed'
if ($HandsFree) {
    Write-Step 'Downloading the "Hey JARVIS" wake-word models (openWakeWord, CC BY-NC-SA 4.0, checksums pinned)'
    Invoke-Probe { & $VenvPython scripts\wakeword_model.py fetch }
    if ($LASTEXITCODE -ne 0) { Write-Note 'The wake-word models could not be downloaded - later: .venv\Scripts\python scripts\wakeword_model.py fetch' }
    else { Write-Ok 'Wake-word models verified' }
}

# ------------------------------------------------------------------ 4. browser (Edge, no download)
Write-Step 'Checking Microsoft Edge for the controlled browser'
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") |
    Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if ($edge) { Write-Ok "Edge found: $edge" }
else { Write-Note 'Edge not found. Either install Edge, or run: .venv\Scripts\python -m playwright install chromium (then set JARVIS_BROWSER_CHANNEL= empty in .env).' }

# ------------------------------------------------------------------ 5. OCR (optional)
Write-Step 'Checking Tesseract OCR (scanned PDFs, images, screenshots)'
$tesseract = @("$env:ProgramFiles\Tesseract-OCR\tesseract.exe", "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe") |
    Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $tesseract -and (Get-Command tesseract -ErrorAction SilentlyContinue)) { $tesseract = (Get-Command tesseract).Source }
if ($tesseract) {
    Write-Ok "Tesseract found: $tesseract"
    $langs = Invoke-Probe { & $tesseract --list-langs 2>$null }
    foreach ($lang in @('deu', 'ara')) {
        if (-not ($langs -contains $lang)) { Write-Note "Tesseract language '$lang' is missing - re-run the Tesseract installer and tick it under 'Additional language data'." }
    }
} else {
    Write-Note 'Tesseract is not installed. JARVIS works without it, but cannot read scans and screenshots.'
    if ((Get-Command winget -ErrorAction SilentlyContinue) -and (Ask-Yes '    Install Tesseract now with winget? (opens the installer; tick German and Arabic language data; may ask for Windows permission)')) {
        Invoke-Probe { & winget install -e --id UB-Mannheim.TesseractOCR --interactive --accept-package-agreements --accept-source-agreements }
        if ($LASTEXITCODE -ne 0) { Write-Note 'winget did not finish - you can install Tesseract later (docs/WINDOWS_SETUP.md).' }
    } else {
        Write-Host '    Later: winget install -e --id UB-Mannheim.TesseractOCR --interactive   (tick German + Arabic)'
    }
}

# ------------------------------------------------------------------ 6. private configuration
$envFile = Join-Path $Root '.env'
if (-not (Test-Path -LiteralPath $envFile)) {
    Copy-Item -LiteralPath (Join-Path $Root '.env.example') -Destination $envFile
    Write-Ok 'Created your private .env from .env.example (never share or commit it)'
}

if ($ConsoleWizard -and -not $NonInteractive) {
    Write-Step 'First-run setup in this window (AI provider, API key, first folder)'
    Invoke-Probe { & $VenvPython -m app.setup }
    if ($LASTEXITCODE -ne 0) { Write-Note 'Setup wizard did not finish; you can run configure.ps1 any time.' }
} else {
    Write-Ok 'Setup: start JARVIS with start.ps1 - the setup page opens in your browser (AI, microphone, folders).'
}

# ------------------------------------------------------------------ 7. checks
Write-Step 'Checking the installation'
Invoke-Probe { & $VenvPython scripts\check_env.py }
if ($LASTEXITCODE -ne 0) { Write-Note 'Some optional parts are missing - see the lines above and docs/WINDOWS_SETUP.md.' }

# ------------------------------------------------------------------ 8. Start-menu shortcut (optional)
if ($Shortcut) {
    $programs = [Environment]::GetFolderPath('Programs')
    $link = Join-Path $programs 'JARVIS.lnk'
    $shell = New-Object -ComObject WScript.Shell
    $sc = $shell.CreateShortcut($link)
    $sc.TargetPath = (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe')
    $sc.Arguments = ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}"' -f (Join-Path $Root 'start.ps1'))
    $sc.WorkingDirectory = $Root
    $sc.Description = 'Start JARVIS (local assistant)'
    $sc.Save()
    Write-Ok "Start-menu shortcut created: $link"
}

Write-Host ''
Write-Host 'JARVIS is installed.' -ForegroundColor Green
Write-Host '  Start:        powershell -ExecutionPolicy Bypass -File .\start.ps1'
Write-Host '  Stop:         powershell -ExecutionPolicy Bypass -File .\stop.ps1'
Write-Host '  Settings:     powershell -ExecutionPolicy Bypass -File .\configure.ps1'
Write-Host '  Problems:     powershell -ExecutionPolicy Bypass -File .\diagnose.ps1'
Write-Host '  Windows test: .venv\Scripts\python scripts\windows_acceptance.py'
