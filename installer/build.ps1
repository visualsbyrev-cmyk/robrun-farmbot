# Builds installer\Output\RobRunFarmBot-Setup.exe from the committed repo (git archive, so nothing
# local like .venv, runs\ or learned.json gets in). Needs Inno Setup 6 (winget install JRSoftware.InnoSetup).
param([string]$Version = "1.4")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$stage = Join-Path $root "build\stage"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Force $stage | Out-Null
$zip = Join-Path $root "build\src.zip"
git -C $root archive --format=zip -o $zip HEAD
Expand-Archive $zip $stage -Force
Remove-Item $zip
# the installer itself and agent docs aren't needed on players' PCs
Remove-Item (Join-Path $stage "installer") -Recurse -Force -ErrorAction SilentlyContinue

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found: winget install JRSoftware.InnoSetup" }
& $iscc "/DAppVersion=$Version" "/DSourceDir=$stage" (Join-Path $PSScriptRoot "robrun-farmbot.iss")
if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }
Get-Item (Join-Path $PSScriptRoot "Output\RobRunFarmBot-Setup.exe")
