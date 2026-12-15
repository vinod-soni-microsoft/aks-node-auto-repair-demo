<#
.SYNOPSIS  Starts the dashboard locally in SIMULATION mode (no Azure needed): backend on :8000 and Vite dev server on :5173.
           Press Ctrl+C to stop both.
#>
[CmdletBinding()] param([switch]$NoBrowser, [int]$BackendPort = 8000, [int]$FrontendPort = 5173)
. "$PSScriptRoot/lib/common.ps1"
$root = $script:RepoRoot
$py = if ($IsWindows) { Join-Path $root 'backend/.venv/Scripts/python.exe' } else { Join-Path $root 'backend/.venv/bin/python' }
if (-not (Test-Path $py)) { Stop-Demo 'Backend venv missing. Run scripts/setup-dev.ps1 first.' $script:ExitCodes.Prereq }
if (-not (Test-Path (Join-Path $root 'frontend/node_modules'))) { Stop-Demo 'Frontend packages missing. Run scripts/setup-dev.ps1 first.' $script:ExitCodes.Prereq }

$env:EXPERIMENTS_ENABLED = 'false'
$env:EVENT_STORE_DIR = Join-Path $root 'reports/events'
Write-Step "Starting backend (simulation) on http://localhost:$BackendPort"
$be = Start-Process -FilePath $py -ArgumentList '-m', 'uvicorn', 'app.main:app', '--port', $BackendPort -WorkingDirectory (Join-Path $root 'backend') -PassThru -NoNewWindow
Write-Step "Starting frontend on http://localhost:$FrontendPort"
$npm = if ($IsWindows) { 'npm.cmd' } else { 'npm' }
$fe = Start-Process -FilePath $npm -ArgumentList 'run', 'dev', '--', '--port', $FrontendPort, '--strictPort' -WorkingDirectory (Join-Path $root 'frontend') -PassThru -NoNewWindow
try {
    Start-Sleep 6
    if (-not $NoBrowser) { Start-Process "http://localhost:$FrontendPort" }
    Write-Ok "Dashboard running: http://localhost:$FrontendPort (Simulation mode). Ctrl+C to stop."
    while (-not $be.HasExited -and -not $fe.HasExited) { Start-Sleep 2 }
} finally {
    foreach ($p in $be, $fe) { if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } }
    Write-Info 'Stopped.'
}
