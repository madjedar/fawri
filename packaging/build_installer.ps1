# Build standalone Fawri.exe (PyInstaller) + Fawri-Setup-v<version>.exe (NSIS Installer)
param(
    [string]$Version = "0.1.0"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { throw "Missing .venv python at $Py" }

$Makensis = (Get-Command makensis -ErrorAction SilentlyContinue).Source
if (-not $Makensis) {
    $fallback = "$env:USERPROFILE\.tools\w64devkit\bin\makensis.exe"
    if (Test-Path $fallback) { $Makensis = $fallback }
}

Write-Host "1) Cleaning old build artifacts..."
Remove-Item -Recurse -Force (Join-Path $Root "build"), (Join-Path $Root "dist\Fawri") -ErrorAction SilentlyContinue

Write-Host "2) Building standalone Fawri.exe via PyInstaller..."
& $Py -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --noconsole `
    --name "Fawri" `
    --icon "local_agent\static\fawri.ico" `
    --add-data "local_agent\static;local_agent\static" `
    --collect-data certifi `
    --collect-data arabic_reshaper `
    --collect-data bidi `
    --collect-submodules uvicorn `
    --hidden-import pystray._win32 `
    --hidden-import websockets.legacy `
    --hidden-import websockets.legacy.server `
    --hidden-import local_agent.tray `
    --hidden-import local_agent.server `
    --hidden-import local_agent.cli `
    --hidden-import local_agent.voice `
    --hidden-import local_agent.hotkey `
    --hidden-import local_agent.updater `
    --hidden-import local_agent.tools.pc_diagnostics `
    --hidden-import local_agent.tools.win_controls `
    --hidden-import local_agent.tools.win_power `
    --hidden-import local_agent.tools.media_pdf_tools `
    --hidden-import local_agent.tools.quick_utils `
    --exclude-module tkinter `
    --exclude-module pytest `
    --exclude-module _pytest `
    "fawri_launcher.py"

if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed ($LASTEXITCODE)" }

# Safety gate: never ship secrets inside dist\Fawri
$BadFiles = Get-ChildItem -Recurse -Force (Join-Path $Root "dist\Fawri") | Where-Object {
    -not $_.PSIsContainer -and $_.Name -match '^\.env($|\.(?!example))'
}
if ($BadFiles) { throw "ABORT: Found .env file inside dist\Fawri: $($BadFiles.FullName -join ', ')" }

$ExePath = Join-Path $Root "dist\Fawri\Fawri.exe"
if (-not (Test-Path $ExePath)) { throw "Expected EXE not found: $ExePath" }

if ($Makensis) {
    Write-Host "3) Building Windows installer Fawri-Setup-v$Version.exe via NSIS..."
    & $Makensis /DAPP_VERSION=$Version (Join-Path $PSScriptRoot "installer.nsi")
    if ($LASTEXITCODE -ne 0) { throw "NSIS build failed ($LASTEXITCODE)" }
    Get-Item (Join-Path $Root "dist\Fawri-Setup-v$Version.exe") | Select-Object FullName, @{N="SizeMB";E={[math]::Round($_.Length/1MB,2)}}
} else {
    Write-Warning "makensis.exe not found; skipped NSIS installer."
}
