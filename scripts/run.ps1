# Start Vyasa in voice mode and open the face in your browser.
#   powershell -ExecutionPolicy Bypass -File scripts\run.ps1          voice
#   powershell -ExecutionPolicy Bypass -File scripts\run.ps1 --text   typing only
Set-Location (Split-Path $PSScriptRoot -Parent)
Start-Job { Start-Sleep 4; Start-Process "http://127.0.0.1:8765" } | Out-Null
& .\.venv\Scripts\python.exe -m vyasa @args
