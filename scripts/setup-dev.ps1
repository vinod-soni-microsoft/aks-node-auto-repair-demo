<#
.SYNOPSIS  Sets up the local development environment (Python venv for the backend, npm packages for the frontend and tests).
#>
[CmdletBinding()] param([switch]$SkipPlaywrightBrowsers)
. "$PSScriptRoot/lib/common.ps1"
& "$PSScriptRoot/check-prereqs.ps1"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$root = $script:RepoRoot
$envFile = Join-Path $root '.env'
if (-not (Test-Path $envFile)) { Copy-Item (Join-Path $root '.env.example') $envFile; Write-Ok 'Created .env from .env.example' }

Write-Step 'Backend virtual environment'
$venv = Join-Path $root 'backend/.venv'
if (-not (Test-Path $venv)) { & python -m venv $venv }
$py = if ($IsWindows) { Join-Path $venv 'Scripts/python.exe' } else { Join-Path $venv 'bin/python' }
& $py -m pip install --quiet --upgrade pip
& $py -m pip install --quiet -r (Join-Path $root 'backend/requirements.txt') -r (Join-Path $root 'backend/requirements-dev.txt') -r (Join-Path $root 'load-testing/requirements-dev.txt')
if ($LASTEXITCODE -ne 0) { Stop-Demo 'Backend dependency installation failed.' $script:ExitCodes.Generic }
Write-Ok 'Backend dependencies installed'

foreach ($dir in 'frontend', 'tests') {
    $p = Join-Path $root $dir
    if (Test-Path (Join-Path $p 'package.json')) {
        Write-Step "npm install ($dir)"
        Push-Location $p; try { & npm install --no-audit --no-fund; if ($LASTEXITCODE -ne 0) { Stop-Demo "npm install failed in $dir" } } finally { Pop-Location }
    }
}
if (-not $SkipPlaywrightBrowsers -and (Test-Path (Join-Path $root 'tests/package.json'))) {
    Push-Location (Join-Path $root 'tests'); try { & npx playwright install chromium } finally { Pop-Location }
}
Write-Ok 'Development environment ready.'
exit 0
