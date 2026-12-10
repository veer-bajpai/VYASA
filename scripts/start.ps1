# Start Vyasa: launches llama-swap if it isn't running, then Vyasa in voice mode with the face.
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1          voice
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1 --text   typing only
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1 --desktop          the desktop app (add --text to type)
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1 --tui              the animated face in this terminal
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1 --island           the island at the top of the screen
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

$up = $false
try { Invoke-RestMethod "http://127.0.0.1:8080/v1/models" -TimeoutSec 2 | Out-Null; $up = $true } catch {}
if (-not $up) {
    $swap = (Get-Command llama-swap -ErrorAction SilentlyContinue).Source
    if (-not $swap -and (Test-Path "config\llama-swap.path")) { $swap = (Get-Content "config\llama-swap.path" -Raw).Trim() }
    if ($swap -and (Test-Path $swap)) {
        Write-Host "Starting llama-swap..." -ForegroundColor Green
        Start-Process $swap -ArgumentList "--config", "`"$Root\config\llama-swap.yaml`"", "--listen", "127.0.0.1:8080" -WindowStyle Minimized
        Start-Sleep 3
    } else {
        Write-Host "llama-swap not found: run scripts\install-all.ps1. Rule commands still work; chat won't." -ForegroundColor Yellow
    }
}

if ($args -contains "--tui") {
    $rest = @($args | Where-Object { $_ -ne "--tui" })
    & .\.venv\Scripts\python.exe -m vyasa tui @rest
    exit $LASTEXITCODE
}
if ($args -contains "--island") {
    $rest = @($args | Where-Object { $_ -ne "--island" })
    & .\.venv\Scripts\python.exe -m vyasa island @rest
    exit $LASTEXITCODE
}
if ($args -contains "--desktop") {
    $rest = @($args | Where-Object { $_ -ne "--desktop" })
    & .\.venv\Scripts\python.exe -m vyasa desktop @rest
    exit $LASTEXITCODE
}
if ($args -notcontains "--text") {
    Start-Job { Start-Sleep 5; Start-Process "http://127.0.0.1:8765/app" } | Out-Null
}
& .\.venv\Scripts\python.exe -m vyasa @args
