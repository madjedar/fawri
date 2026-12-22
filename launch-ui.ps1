param(
    [int]$Port = 8765,
    [switch]$NoHotkey
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    Write-Host "إنشاء البيئة الافتراضية وتثبيت الحزم..." -ForegroundColor Cyan
    python -m venv (Join-Path $Root ".venv")
    & $PythonExe -m pip install -e $Root
}

if ($NoHotkey) {
    & $PythonExe -m local_agent ui --port $Port --no-hotkey
} else {
    & $PythonExe -m local_agent ui --port $Port
}
