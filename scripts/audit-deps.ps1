# Checks Vyasa's installed Python packages for known vulnerabilities (pip-audit, PyPI advisory data).
#   powershell -ExecutionPolicy Bypass -File scripts\audit-deps.ps1
# Run it before each release and after updating packages. Exit code 0 = nothing known.
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root
$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host "No .venv found: run scripts\install-all.ps1 first." -ForegroundColor Red; exit 2 }
& $py -m pip install --quiet --disable-pip-version-check pip-audit
if ($LASTEXITCODE -ne 0) { Write-Host "Couldn't install pip-audit." -ForegroundColor Red; exit 2 }
Write-Host "Auditing the packages installed in .venv ..." -ForegroundColor Green
& $py -m pip_audit --progress-spinner off
$code = $LASTEXITCODE
if ($code -eq 0) { Write-Host "No known vulnerabilities." -ForegroundColor Green }
else { Write-Host "Vulnerabilities found: update the packages listed above (pip install -U <name>) and run the tests." -ForegroundColor Yellow }
exit $code
