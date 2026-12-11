# install.ps1 — set up stt-wrapper on this machine.
# Usage:  .\install.ps1          (interactive)
#         .\install.ps1 -NoStartup   (skip the startup shortcut)
param(
    [switch]$NoStartup
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "== stt-wrapper installer ==" -ForegroundColor Cyan

# 1. Python check -------------------------------------------------------------
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) {
    Write-Host "ERROR: python not found on PATH. Install Python 3.10+ from python.org" -ForegroundColor Red
    exit 1
}
$ver = & python -c "import sys; print('%d.%d' % sys.version_info[:2])"
Write-Host "Found Python $ver"

# 2. Virtual environment ------------------------------------------------------
$venvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "Creating .venv ..."
    & python -m venv .venv
} else {
    Write-Host ".venv already exists, reusing it"
}

# 3. Profile selection --------------------------------------------------------
$answer = Read-Host "Do you have an NVIDIA GPU for the fast profile? [Y/n]"
$hasGpu = -not ($answer -match '^[nN]')
$profile = "gpu"
if (-not $hasGpu) { $profile = "cpu" }
$cfg = Join-Path $Root "config.ini"
(Get-Content $cfg) -replace '^\s*profile\s*=.*$', "profile = $profile" |
    Set-Content -Encoding ascii $cfg
Write-Host "config.ini: profile = $profile"

# 4. Dependencies -------------------------------------------------------------
$reqPath = Join-Path $Root "requirements.txt"
$tmpReq = $false
if (-not $hasGpu) {
    Write-Host "CPU-only install: skipping the NVIDIA CUDA wheels (~2 GB) ..." -ForegroundColor Yellow
    $reqPath = Join-Path $env:TEMP "stt-wrapper-requirements.txt"
    Get-Content (Join-Path $Root "requirements.txt") |
        Where-Object { $_ -notmatch '^\s*nvidia-' } |
        Set-Content -Encoding ascii $reqPath
    $tmpReq = $true
}
if ($hasGpu) {
    Write-Host "Installing requirements (this downloads ~2 GB for the GPU profile) ..."
} else {
    Write-Host "Installing requirements (a few hundred MB) ..."
}
& $venvPy -m pip install --upgrade pip
& $venvPy -m pip install -r $reqPath
$installFailed = $LASTEXITCODE -ne 0
if ($tmpReq) { Remove-Item $reqPath -ErrorAction SilentlyContinue }
if ($installFailed) {
    Write-Host "ERROR: pip install failed" -ForegroundColor Red
    exit 1
}

# 5. Point voice.ahk at the venv ---------------------------------------------
Write-Host ""
Write-Host "Next step: open voice.ahk and set" -ForegroundColor Yellow
Write-Host "    PYTHON_EXE := `"$venvPy`"" -ForegroundColor Yellow
Write-Host "(or leave it as 'python' if you installed the requirements globally)."

# 6. Optional startup shortcut ------------------------------------------------
if (-not $NoStartup) {
    $answer = Read-Host "Add voice.ahk to Startup so it runs at login? [y/N]"
    if ($answer -match '^[yY]') {
        $startup = [Environment]::GetFolderPath("Startup")
        $lnk = Join-Path $startup "voice.ahk.lnk"
        $ws = New-Object -ComObject WScript.Shell
        $sc = $ws.CreateShortcut($lnk)
        $sc.TargetPath = Join-Path $Root "voice.ahk"
        $sc.WorkingDirectory = $Root
        $sc.Save()
        Write-Host "Startup shortcut created: $lnk"
    }
}

Write-Host "Done. Run voice.ahk (double-click) and hold Right Ctrl to talk." -ForegroundColor Green