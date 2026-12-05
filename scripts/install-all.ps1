# Vyasa: install everything in one go (Windows PowerShell).
# Run from the vyasa folder:
#   powershell -ExecutionPolicy Bypass -File scripts\install-all.ps1
# Installs: Python 3.11, Python packages, Piper voice, whisper model, Qwen 3B + 0.5B models,
#           llama.cpp (CPU build) and llama-swap. Safe to re-run: done steps are skipped.

$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root
$ModelDir = "C:\models"

function Step($n, $text) { Write-Host "`n[$n/6] $text" -ForegroundColor Green }
function Have($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

# 1. Python 3.11 -----------------------------------------------------------------
Step 1 "Python 3.11"
$hasPy = $false
try { & py -3.11 --version *> $null; $hasPy = ($LASTEXITCODE -eq 0) } catch {}
if (-not $hasPy) {
    Write-Host "  Installing Python 3.11 with winget..."
    winget install -e --id Python.Python.3.11 --accept-source-agreements --accept-package-agreements
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
} else { Write-Host "  Already installed." }

# 2. Python packages, Piper voice, whisper model ----------------------------------
Step 2 "Vyasa packages and voice models (runs scripts\setup.ps1)"
& powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "setup.ps1")

# 3. Qwen models for the brain ---------------------------------------------------
Step 3 "Qwen language models into $ModelDir (about 2.6 GB, once)"
New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null
$models = @{
    "qwen2.5-3b-instruct-q4_k_m.gguf"   = "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf"
    "qwen2.5-0.5b-instruct-q4_k_m.gguf" = "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf"
}
foreach ($name in $models.Keys) {
    $dest = Join-Path $ModelDir $name
    if (Test-Path $dest) { Write-Host "  $name already downloaded."; continue }
    Write-Host "  Downloading $name ..."
    # curl.exe ships with Windows 10/11, resumes (-C -) and is much faster than Invoke-WebRequest
    & curl.exe -L -C - --fail -o $dest $models[$name]
    if ($LASTEXITCODE -ne 0) { throw "Download failed for $name. Re-run this script to resume." }
}

# 4. llama.cpp + llama-swap (downloaded into vyasa\tools if not already on PATH) --------
Step 4 "llama.cpp and llama-swap"
$Tools = Join-Path $Root "tools"
New-Item -ItemType Directory -Force -Path $Tools | Out-Null

function Get-ReleaseAsset($repo, $pattern) {
    # Look through recent releases for the first file whose name matches $pattern
    $rels = Invoke-RestMethod "https://api.github.com/repos/$repo/releases?per_page=15" -Headers @{ "User-Agent" = "vyasa-installer" }
    foreach ($r in $rels) {
        $a = $r.assets | Where-Object { $_.name -match $pattern } | Select-Object -First 1
        if ($a) { return $a }
    }
    return $null
}

function Install-Tool($label, $exe, $repo, $pattern, $dir) {
    $onPath = Get-Command $exe -ErrorAction SilentlyContinue
    if ($onPath) { Write-Host "  $label found: $($onPath.Source)"; return $onPath.Source }
    $local = Get-ChildItem $dir -Recurse -Filter "$exe.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($local) { Write-Host "  $label already in $dir"; return $local.FullName }
    Write-Host "  Downloading $label from github.com/$repo ..."
    $asset = Get-ReleaseAsset $repo $pattern
    if (-not $asset) { throw "Couldn't find a Windows download for $label. Install it manually and re-run." }
    $zip = Join-Path $env:TEMP $asset.name
    & curl.exe -L --fail -o $zip $asset.browser_download_url
    if ($LASTEXITCODE -ne 0) { throw "Download failed for $label." }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    Expand-Archive $zip -DestinationPath $dir -Force
    Remove-Item $zip
    $found = Get-ChildItem $dir -Recurse -Filter "$exe.exe" | Select-Object -First 1
    if (-not $found) { throw "$exe.exe not found after unzipping $($asset.name)." }
    Write-Host "  Installed $($asset.name)"
    return $found.FullName
}

# Visual C++ runtime that llama.cpp needs (skipped if present)
winget install -e --id Microsoft.VCRedist.2015+.x64 --accept-source-agreements --accept-package-agreements *> $null

$LlamaServer = Install-Tool "llama.cpp (CPU build)" "llama-server" "ggml-org/llama.cpp" 'llama-.*-bin-win-cpu-x64\.zip$' (Join-Path $Tools "llama.cpp")
$LlamaSwap   = Install-Tool "llama-swap" "llama-swap" "mostlygeek/llama-swap" 'windows.*amd64.*\.zip$' (Join-Path $Tools "llama-swap")

# 5. llama-swap config ------------------------------------------------------------
Step 5 "llama-swap config (config\llama-swap.yaml)"
$srv = $LlamaServer -replace '\\', '/'
$cfg = @"
models:
  "qwen-3b":
    cmd: |
      "$srv" --port `${PORT} -m $ModelDir/qwen2.5-3b-instruct-q4_k_m.gguf -c 4096 -t 4 --jinja
  "qwen-0.5b":
    cmd: |
      "$srv" --port `${PORT} -m $ModelDir/qwen2.5-0.5b-instruct-q4_k_m.gguf -c 2048 -t 2 --jinja
groups:
  "vyasa":
    swap: false
    exclusive: true
    members: ["qwen-3b", "qwen-0.5b"]
"@
$cfg = $cfg -replace 'C:\\models', 'C:/models'
[IO.File]::WriteAllText((Join-Path $Root "config\llama-swap.yaml"), $cfg)   # UTF-8 without BOM
Set-Content -Path "config\llama-swap.path" -Value $LlamaSwap -Encoding UTF8
Write-Host "  Written."

# 6. Final check ------------------------------------------------------------------
Step 6 "Checking everything"
Start-Process $LlamaSwap -ArgumentList "--config", "`"$Root\config\llama-swap.yaml`"", "--listen", "127.0.0.1:8080" -WindowStyle Minimized
Write-Host "  Started llama-swap; waiting for it..."
Start-Sleep 5
& .\.venv\Scripts\python.exe -m vyasa check

Write-Host "`nInstall finished." -ForegroundColor Green
Write-Host "Every time you use Vyasa:"
Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\start.ps1"
