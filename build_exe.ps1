# Local build: makes dist\Killcam\Killcam.exe (run setup.ps1 first).
# The GitHub Actions workflow does the same and also builds KillcamSetup.exe.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
& .\.venv\Scripts\python.exe -m pip install "pyinstaller==6.*"
& .\.venv\Scripts\pyinstaller.exe --noconfirm --clean --windowed --name Killcam `
    --icon packaging\killcam.ico --add-data "packaging\killcam.ico;packaging" `
    --add-binary "bin\ffmpeg.exe;bin" --add-binary "bin\ffprobe.exe;bin" run_killcam.py
Write-Host "Built: dist\Killcam\Killcam.exe" -ForegroundColor Green
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (Test-Path $iscc) { & $iscc packaging\installer.iss; Write-Host "Installer: dist\KillcamSetup-2.0.0.exe" -ForegroundColor Green }
