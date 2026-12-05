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

# First in your user PATH, so another program called "vyasa" (an old pip install, say) can't answer instead.
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$parts = @(if ($userPath) { $userPath -split ";" | Where-Object { $_ -and $_ -ne $Bin } })
[Environment]::SetEnvironmentVariable("Path", (@($Bin) + $parts) -join ";", "User")
Write-Host "Put $Bin first in your user PATH."
$env:Path = "$Bin;" + (($env:Path -split ";" | Where-Object { $_ -and $_ -ne $Bin }) -join ";")     # this window too

# Warn about other "vyasa" commands. Windows checks the system PATH before your user PATH, so one there still wins.
$others = @(Get-Command vyasa -All -ErrorAction SilentlyContinue | Where-Object { $_.Source -and $_.Source -notlike "$Bin*" })
foreach ($o in $others) {
    Write-Host "Another 'vyasa' was found: $($o.Source)" -ForegroundColor Yellow
}
if ($others.Count -gt 0) {
    Write-Host "If typing vyasa runs the wrong program, remove those (pip uninstall vyasa in that Python," -ForegroundColor Yellow
    Write-Host "or delete the old vyasa.exe). Your project's own .venv\Scripts\vyasa.exe is fine: it runs the same launcher." -ForegroundColor Yellow
}

Write-Host "Done. Type  vyasa  to start (vyasa help for more)." -ForegroundColor Green
Write-Host "Windows that were already open need to be closed and reopened first."
