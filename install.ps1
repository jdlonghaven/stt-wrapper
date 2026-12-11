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

# 3. Dependencies -------------------------------------------------------------
Write-Host "Installing requirements (this downloads ~2 GB for the GPU profile) ..."
& $venvPy -m pip install --upgrade pip
& $venvPy -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: pip install failed" -ForegroundColor Red
    exit 1
}

# 4. Point voice.ahk at the venv ---------------------------------------------
Write-Host ""
Write-Host "Next step: open voice.ahk and set" -ForegroundColor Yellow
Write-Host "    PYTHON_EXE := `"$venvPy`"" -ForegroundColor Yellow
Write-Host "(or leave it as 'python' if you installed the requirements globally)."

# 5. Optional startup shortcut ------------------------------------------------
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