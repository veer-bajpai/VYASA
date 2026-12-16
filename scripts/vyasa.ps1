# The `vyasa` command. install-command.ps1 puts a small vyasa.cmd on your PATH that runs this file.
# Every voice command wakes on "Hey Vyasa" (and Ctrl+Space) and chimes when it starts listening.
#   vyasa              the Kali terminal screen with the hive, in this window (voice + typing)
#   vyasa text         the same, typing only (no microphone)
#   vyasa app          the desktop app window (Ghostty)
#   vyasa island       the island: a small bar at the top of the screen (voice + typing)
#   vyasa web          voice mode, opens the app in your browser
#   vyasa check        check models, microphone and tools
#   vyasa wake-test    say "Hey Vyasa" to test the wake word and hear the chime
#   vyasa setup-listening   download the listening models once (Silero VAD, Smart Turn)
#   vyasa bench        speed test
#   vyasa help         this list
# Extra options pass through, e.g.  vyasa app --text   or   vyasa -v
$Root = Split-Path $PSScriptRoot -Parent
$Start = Join-Path $PSScriptRoot "start.ps1"
$Python = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
    Write-Host "Vyasa isn't set up in $Root yet. Run:" -ForegroundColor Yellow
    Write-Host "  powershell -ExecutionPolicy Bypass -File `"$Root\scripts\setup.ps1`""
    exit 1
}

$first = if ($args.Count -gt 0) { [string]$args[0] } else { "" }
$rest = @($args | Select-Object -Skip 1)

switch ($first.ToLower()) {
    { $_ -in @("", "tui", "terminal") } { & $Start --tui @rest; break }
    { $_ -like "-*" }                    { & $Start --tui @args; break }      # vyasa --text, vyasa -v
    "text"                               { & $Start --tui --text @rest; break }
    { $_ -in @("app", "desktop") }       { & $Start --desktop @rest; break }
    { $_ -in @("island", "bar") }        { & $Start --island @rest; break }
    { $_ -in @("web", "voice") }         { & $Start @rest; break }
    { $_ -in @("check", "bench", "latency", "wake-test", "setup-listening") } {
        Set-Location $Root
        & $Python -m vyasa $first @rest
        break
    }
    { $_ -in @("help", "/?", "-h", "--help") } {
        Get-Content $PSCommandPath | Select-Object -Skip 1 -First 12 | ForEach-Object { $_.TrimStart("#") }
        break
    }
    default {
        Write-Host "Unknown: vyasa $first. Try: vyasa help" -ForegroundColor Yellow
        exit 2
    }
}
exit $LASTEXITCODE
