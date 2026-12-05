# Lets you start Vyasa by typing `vyasa` in any PowerShell or Command Prompt window.
#   powershell -ExecutionPolicy Bypass -File scripts\install-command.ps1
# It writes one small file, %LOCALAPPDATA%\Vyasa\bin\vyasa.cmd, and adds that folder to YOUR user PATH
# (not the system PATH; no administrator rights needed). uninstall.ps1 removes both.
# If you move the Vyasa folder, run this again.
$Root = Split-Path $PSScriptRoot -Parent
$Bin = Join-Path $env:LOCALAPPDATA "Vyasa\bin"
$Launcher = Join-Path $PSScriptRoot "vyasa.ps1"

New-Item -ItemType Directory -Force -Path $Bin | Out-Null
$cmd = @"
@echo off
rem Starts Vyasa from $Root (written by scripts\install-command.ps1)
powershell -NoProfile -ExecutionPolicy Bypass -File "$Launcher" %*
"@
Set-Content -Path (Join-Path $Bin "vyasa.cmd") -Value $cmd -Encoding Ascii

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$parts = @(if ($userPath) { $userPath -split ";" | Where-Object { $_ } })
if ($parts -notcontains $Bin) {
    [Environment]::SetEnvironmentVariable("Path", (@($parts) + $Bin) -join ";", "User")
    Write-Host "Added $Bin to your user PATH."
}
if (($env:Path -split ";") -notcontains $Bin) { $env:Path = "$env:Path;$Bin" }     # this window too

Write-Host "Done. Type  vyasa  to start (vyasa help for more)." -ForegroundColor Green
Write-Host "Windows that were already open need to be closed and reopened first."
