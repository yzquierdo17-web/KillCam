# Killcam setup for Windows
# Right-click > Run with PowerShell, or:  powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "== Killcam setup ==" -ForegroundColor Red

# 1. Python
$py = Get-Command py -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue }
if (-not $py) {
    Write-Host "Python not found. Installing Python 3.12 with winget..." -ForegroundColor Yellow
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    Write-Host "Close this window and run setup.ps1 again." -ForegroundColor Yellow
    exit 1
}

# 2. Virtual environment + packages
if (-not (Test-Path ".venv")) { & $py.Source -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. FFmpeg (bundled into .\bin so the app always finds it)
if (-not (Test-Path "bin\ffmpeg.exe")) {
    Write-Host "Downloading FFmpeg (gyan.dev essentials build)..." -ForegroundColor Cyan
    New-Item -ItemType Directory -Force bin | Out-Null
    $zip = "$env:TEMP\ffmpeg-essentials.zip"
    Invoke-WebRequest "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $zip
    $tmp = "$env:TEMP\ffmpeg-killcam"
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
    Expand-Archive $zip $tmp
    Get-ChildItem $tmp -Recurse -Include ffmpeg.exe, ffprobe.exe | Copy-Item -Destination bin
    Remove-Item $zip, $tmp -Recurse -Force
}

Write-Host "`nDone! Start Killcam with run.bat" -ForegroundColor Green
