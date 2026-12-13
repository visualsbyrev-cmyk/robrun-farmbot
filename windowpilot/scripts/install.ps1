# Sets up WindowPilot on this PC:
#   1. Python environment for the engine in %USERPROFILE%\.windowpilot\venv
#      (short path on purpose: Python DLLs fail to load from very long paths)
#   2. Electron via npm
#   3. A "WindowPilot" Start Menu shortcut
# Connect it to Claude Code afterwards from the app: Settings > Connect to Claude Code.
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$home_ = Join-Path $env:USERPROFILE ".windowpilot"
$venv = Join-Path $home_ "venv"
$py = Join-Path $venv "Scripts\python.exe"

Write-Host "Python environment..."
if (-not (Test-Path $py)) { python -m venv $venv }
& $py -m pip install -q --upgrade pip
& $py -m pip install -q -r (Join-Path $root "engine\requirements.txt")

Write-Host "Electron..."
Push-Location $root
npm install --no-audit --no-fund
Pop-Location

Write-Host "Start Menu shortcut..."
$electron = Join-Path $root "node_modules\electron\dist\electron.exe"
$lnk = Join-Path ([Environment]::GetFolderPath("Programs")) "WindowPilot.lnk"
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($lnk)
$s.TargetPath = $electron
$s.Arguments = "`"$root`""
$s.WorkingDirectory = $root
$s.IconLocation = (Join-Path $root "assets\icon.ico")
$s.Description = "Let Claude control one window in the background"
$s.Save()

Write-Host "Done. Open WindowPilot from the Start Menu, then Settings > Connect to Claude Code."
