# Removes Vyasa's shortcuts, its Python environment and downloaded tools.
#   powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1                 keeps your data and models
#   powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1 -RemoveData     also deletes memories, notes, logs
#   powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1 -RemoveModels   also deletes downloaded models
# Your data (data\: memories, to-dos, notes, audit log) and models are KEPT unless you ask, and
# deleting them asks you to type DELETE first. The Vyasa folder itself is left for you to delete.
param([switch]$RemoveData, [switch]$RemoveModels)
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root

# Stop a running Vyasa (only processes started from this folder's .venv)
$py = Join-Path $Root ".venv\Scripts\python.exe"
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -eq $py -and $_.CommandLine -match "-m vyasa" } |
    ForEach-Object { Write-Host "Stopping Vyasa (pid $($_.ProcessId))"; Stop-Process -Id $_.ProcessId -Force }

foreach ($folder in @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))) {
    foreach ($name in @("Vyasa.lnk", "Vyasa Terminal.lnk")) {
        $p = Join-Path $folder $name
        if (Test-Path $p) { Remove-Item $p -Force; Write-Host "Removed $p" }
    }
}
# The `vyasa` command (install-command.ps1): its folder and its user PATH entry
$bin = Join-Path $env:LOCALAPPDATA "Vyasa\bin"
if (Test-Path $bin) { Remove-Item $bin -Recurse -Force; Write-Host "Removed $bin" }
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($userPath -and (($userPath -split ";") -contains $bin)) {
    [Environment]::SetEnvironmentVariable("Path", (($userPath -split ";") | Where-Object { $_ -and $_ -ne $bin }) -join ";", "User")
    Write-Host "Removed $bin from your user PATH"
}
foreach ($dir in @(".venv", "tools")) {
    if (Test-Path $dir) { Remove-Item $dir -Recurse -Force; Write-Host "Removed $dir\" }
}
if (Test-Path "config\settings.local.yaml") { Remove-Item "config\settings.local.yaml" -Force }

function Confirm-Delete($what) {
    $answer = Read-Host "Type DELETE to permanently delete $what (anything else keeps it)"
    return $answer -ceq "DELETE"
}
if ($RemoveData -and (Test-Path "data")) {
    if (Confirm-Delete "data\ (memories, to-dos, notes, audit log)") { Remove-Item "data" -Recurse -Force; Write-Host "Removed data\" }
    else { Write-Host "Kept data\" }
}
if ($RemoveModels -and (Test-Path "models")) {
    if (Confirm-Delete "models\ (wake word and voice models)") { Remove-Item "models" -Recurse -Force; Write-Host "Removed models\" }
    else { Write-Host "Kept models\" }
}
Write-Host "Vyasa is uninstalled. The Qwen models in C:\models and this folder are untouched; delete them yourself if you want." -ForegroundColor Green
