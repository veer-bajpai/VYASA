# Adds Vyasa to the Start menu and the desktop, with the hive icon.
#   powershell -ExecutionPolicy Bypass -File scripts\install-shortcut.ps1
# Creates "Vyasa" (desktop app window) and "Vyasa Terminal" (the animated face in a terminal).
# Run scripts\uninstall.ps1 to remove them. Nothing here needs admin rights.
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
$Icon = Join-Path $Root "assets\vyasa.ico"
$Start = Join-Path $Root "scripts\start.ps1"
if (-not (Test-Path (Join-Path $Root ".venv\Scripts\python.exe"))) {
    Write-Host "Install Vyasa first: powershell -ExecutionPolicy Bypass -File scripts\install-all.ps1" -ForegroundColor Red
    exit 1
}
$ps = (Get-Command powershell.exe).Source
$shell = New-Object -ComObject WScript.Shell
$places = @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))

function New-Link($folder, $name, $target, $arguments, $style) {
    $path = Join-Path $folder "$name.lnk"
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $target
    $link.Arguments = $arguments
    $link.WorkingDirectory = $Root
    $link.IconLocation = "$Icon,0"
    $link.WindowStyle = $style            # 1 normal, 7 minimised
    $link.Description = "Vyasa, your local voice agent"
    $link.Save()
    Write-Host "  $path" -ForegroundColor Green
}

$wt = Get-Command wt.exe -ErrorAction SilentlyContinue
Write-Host "Creating shortcuts:"
foreach ($folder in $places) {
    New-Link $folder "Vyasa" $ps "-NoProfile -ExecutionPolicy Bypass -File `"$Start`" --desktop" 7
    if ($wt) {
        New-Link $folder "Vyasa Terminal" $wt.Source "-w new --title Vyasa --size 132,42 $ps -NoProfile -ExecutionPolicy Bypass -File `"$Start`" --tui" 1
    } else {
        New-Link $folder "Vyasa Terminal" $ps "-NoProfile -ExecutionPolicy Bypass -File `"$Start`" --tui" 1
    }
}
Write-Host "Done. Search for Vyasa in the Start menu." -ForegroundColor Green
