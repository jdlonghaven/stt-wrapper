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

# Helper: set one key inside one section of config.ini, leaving every other
# line (including [model:gpu]/[model:cpu] "device = ..." lines) untouched.
function Set-ConfigValue($path, $section, $key, $value) {
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.AddRange([string[]](Get-Content $path))
    $headerIdx = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^\s*\[(.+?)\]\s*$' -and $Matches[1] -eq $section) { $headerIdx = $i; break }
    }
    if ($headerIdx -lt 0) {
        $lines.Add("[$section]")
        $lines.Add("$key = $value")
    } else {
        $keyRx = "^\s*" + [regex]::Escape($key) + "\s*="
        $found = $false
        for ($i = $headerIdx + 1; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match '^\s*\[') { break }
            if ($lines[$i] -match $keyRx) { $lines[$i] = "$key = $value"; $found = $true; break }
        }
        if (-not $found) { $lines.Insert($headerIdx + 1, "$key = $value") }
    }
    [System.IO.File]::WriteAllLines($path, $lines)
}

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
Set-ConfigValue $cfg "model" "profile" $profile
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

# 5. Microphone selection -----------------------------------------------------
Write-Host ""
$mics = @()
$micListError = $false
try {
    $mics = @(& $venvPy (Join-Path $Root "list_mics.py") | Where-Object { $_.Trim() -ne "" })
} catch {
    $micListError = $true
}
if ($micListError) {
    Write-Host "Could not list microphones - leaving [audio] device as shipped." -ForegroundColor Yellow
} elseif ($mics.Count -gt 0) {
    Write-Host "Input devices (* = system default):"
    for ($i = 0; $i -lt $mics.Count; $i++) {
        Write-Host ("  {0,2}. {1}" -f ($i + 1), $mics[$i].Trim())
    }
    $answer = Read-Host "Which microphone? [1-$($mics.Count), Enter = system default]"
    if ($answer -match '^\d+$' -and [int]$answer -ge 1 -and [int]$answer -le $mics.Count) {
        $micName = $mics[[int]$answer - 1].Trim() -replace '^\*\s*', ''
    } else {
        $micName = "default"
    }
    Set-ConfigValue $cfg "audio" "device" $micName
    Write-Host "config.ini: device = $micName"
} else {
    Write-Host "No input devices detected - leaving [audio] device as shipped." -ForegroundColor Yellow
}

# 6. Point voice.ahk at the venv ---------------------------------------------
Write-Host ""
Write-Host "Next step: open voice.ahk and set" -ForegroundColor Yellow
Write-Host "    PYTHON_EXE := `"$venvPy`"" -ForegroundColor Yellow
Write-Host "(or leave it as 'python' if you installed the requirements globally)."

# 7. Desktop shortcut + optional startup shortcut ------------------------------
$desktop = [Environment]::GetFolderPath("Desktop")
$ws = New-Object -ComObject WScript.Shell
$lnk = Join-Path $desktop "Hold to Talk.lnk"
$sc = $ws.CreateShortcut($lnk)
$sc.TargetPath = Join-Path $Root "voice.ahk"
$sc.WorkingDirectory = $Root
$sc.Save()
Write-Host "Desktop shortcut created: $lnk"

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) {
    Write-Host "WARNING: running elevated - if this isn't your account, the shortcut" -ForegroundColor Yellow
    Write-Host "landed on the wrong desktop. Move 'Hold to Talk.lnk' manually if needed." -ForegroundColor Yellow
}

if (-not $NoStartup) {
    $answer = Read-Host "Also add voice.ahk to Startup so it runs at login? [y/N]"
    if ($answer -match '^[yY]') {
        $startup = [Environment]::GetFolderPath("Startup")
        $lnk = Join-Path $startup "voice.ahk.lnk"
        $sc = $ws.CreateShortcut($lnk)
        $sc.TargetPath = Join-Path $Root "voice.ahk"
        $sc.WorkingDirectory = $Root
        $sc.Save()
        Write-Host "Startup shortcut created: $lnk"
    }
}

Write-Host "Done. Run voice.ahk (double-click) and hold Right Ctrl to talk." -ForegroundColor Green