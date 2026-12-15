<#
.SYNOPSIS  Runs test suites.
.PARAMETER Suite  unit | integration | e2e | security | all
#>
[CmdletBinding()] param([ValidateSet('unit', 'integration', 'e2e', 'security', 'all')][string]$Suite = 'unit')
. "$PSScriptRoot/lib/common.ps1"
$root = $script:RepoRoot
$py = if ($IsWindows) { Join-Path $root 'backend/.venv/Scripts/python.exe' } else { Join-Path $root 'backend/.venv/bin/python' }
$fail = 0
function Run([string]$Title, [string]$Dir, [scriptblock]$Cmd) {
    Write-Step $Title
    Push-Location $Dir; try { & $Cmd; if ($LASTEXITCODE -ne 0) { Write-Fail "$Title failed"; $script:fail++ } else { Write-Ok "$Title passed" } } finally { Pop-Location }
}
if ($Suite -in 'unit', 'all') {
    Run 'Backend unit tests' (Join-Path $root 'backend') { & $py -m pytest -q }
    Run 'Sample app unit tests' (Join-Path $root 'sample-app') { & $py -m pytest -q }
    Run 'Load generator unit tests' (Join-Path $root 'load-testing') { & $py -m pytest -q }
    Run 'Frontend unit tests' (Join-Path $root 'frontend') { & npm test --silent }
    Run 'Kubernetes manifest validation' (Join-Path $root 'kubernetes') { & $py validate.py }
}
if ($Suite -in 'integration', 'all') {
    Run 'Integration tests (pytest)' (Join-Path $root 'tests') { & $py -m pytest -q integration }
}
if ($Suite -in 'security', 'all') {
    Run 'Security tests (pytest)' (Join-Path $root 'tests') { & $py -m pytest -q security }
}
if ($Suite -in 'e2e', 'all') {
    $tests = Join-Path $root 'tests'
    if (-not (Test-Path (Join-Path $tests 'node_modules'))) {
        Run 'Install Playwright test dependencies' $tests { & npm install --no-audit --no-fund; if ($LASTEXITCODE -eq 0) { & npx playwright install chromium } }
    }
    Run 'Playwright end-to-end tests' $tests { & npx playwright test }
}
if ($fail) { Stop-Demo "$fail suite(s) failed." $script:ExitCodes.Generic }
Write-Ok 'All requested suites passed.'
exit 0
