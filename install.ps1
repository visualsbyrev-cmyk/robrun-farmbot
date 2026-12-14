# ROB RUN Farm Bot setup: Python (installed if missing), the bot's packages, a desktop shortcut.
# Run by install.bat. Safe to run again (it just updates).
param([switch]$NoShortcut)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
Write-Host "=== ROB RUN Farm Bot setup ===" -ForegroundColor Cyan

function Test-Py($cmd, $extra) {
    try {
        $out = & $cmd @extra -c "import sys; print(int(sys.version_info >= (3, 10)))" 2>$null
        return ($LASTEXITCODE -eq 0 -and "$out".Trim() -eq "1")
    } catch { return $false }
}

function Find-Python {
    foreach ($c in @(@("py", @("-3")), @("python", @()))) {
        if (Test-Py $c[0] $c[1]) { return ,@($c[0], $c[1]) }
    }
    foreach ($v in @("312", "311", "310", "313")) {
        $p = Join-Path $env:LOCALAPPDATA "Programs\Python\Python$v\python.exe"
        if ((Test-Path $p) -and (Test-Py $p @())) { return ,@($p, @()) }
    }
    return $null
}

$py = Find-Python
if (-not $py) {
    Write-Host "Python 3.10+ not found: installing Python 3.12 (winget)..."
    winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements --silent
    $py = Find-Python
    if (-not $py) {
        Write-Host "Couldn't install Python automatically. Install Python 3.12 from https://www.python.org/downloads/ (tick 'Add to PATH'), then run install.bat again." -ForegroundColor Red
        exit 1
    }
}
Write-Host "Python: $($py[0]) $($py[1])"

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating the bot's Python environment..."
    & $py[0] @($py[1]) -m venv .venv
}
$vpy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
Write-Host "Installing packages (a few minutes the first time)..."
& $vpy -m pip install -q --upgrade pip
& $vpy -m pip install -q -r requirements.txt -r windowpilot\engine\requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host "Package install failed (see above)." -ForegroundColor Red; exit 1 }

if (-not $NoShortcut) {
Write-Host "Desktop shortcut..."
$lnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "ROB RUN Farm Bot.lnk"
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($lnk)
$s.TargetPath = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
$s.Arguments = '"' + (Join-Path $PSScriptRoot "app.py") + '"'
$s.WorkingDirectory = $PSScriptRoot
$s.IconLocation = Join-Path $PSScriptRoot "ui\icon.ico"
$s.Description = "Open the ROB RUN farm bot app"
$s.Save()
}

Write-Host ""
Write-Host "Done! Double-click 'ROB RUN Farm Bot' on your desktop to open the app." -ForegroundColor Green
Write-Host "Before starting: open ROB RUN in a 16:9 resolution, stand in your grow room."
