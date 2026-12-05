# Vyasa one-time setup for Windows. Run from the repo root in PowerShell:
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

Write-Host "1/4  Creating virtual environment (.venv)" -ForegroundColor Green
if (-not (Test-Path ".venv")) { py -3.11 -m venv .venv 2>$null; if (-not $?) { python -m venv .venv } }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null

Write-Host "2/4  Installing packages (a few minutes the first time)" -ForegroundColor Green
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m pip install -e . | Out-Null
Write-Host "Downloading Vyasa's own browser (Chromium for Playwright, about 150 MB, once)..."
& .\.venv\Scripts\python.exe -m playwright install chromium

Write-Host "3/4  Downloading the Piper voice (en_GB alan, ~63 MB)" -ForegroundColor Green
$voiceDir = "models\piper"
New-Item -ItemType Directory -Force -Path $voiceDir | Out-Null
$base = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium"
foreach ($f in @("en_GB-alan-medium.onnx", "en_GB-alan-medium.onnx.json")) {
    $dest = Join-Path $voiceDir $f
    if (-not (Test-Path $dest)) { Invoke-WebRequest "$base/$f" -OutFile $dest }
}

Write-Host "4/4  Downloading whisper.cpp base.en (~141 MB) and openWakeWord base models" -ForegroundColor Green
& .\.venv\Scripts\python.exe -W ignore -c "from pywhispercpp.model import Model; Model('base.en', print_progress=False, redirect_whispercpp_logs_to=None)"
& .\.venv\Scripts\python.exe -W ignore -c "import openwakeword.utils as u; getattr(u, 'download_models', lambda *a: None)([])"

Write-Host ""
Write-Host "Done. Next:" -ForegroundColor Green
Write-Host "  1. Start llama-swap (see config\llama-swap.example.yaml for the two models)"
Write-Host "  2. .\.venv\Scripts\python.exe -m vyasa check"
Write-Host "  3. .\.venv\Scripts\python.exe -m vyasa --text      (type-only test)"
Write-Host "  4. .\.venv\Scripts\python.exe -m vyasa             (voice; press Ctrl+Space to talk)"
