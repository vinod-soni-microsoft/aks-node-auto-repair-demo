<#
.SYNOPSIS  Connects to the deployed dashboard through kubectl port-forward (no public exposure) and opens it.
           Port-forward binds to a single pod; the script re-establishes it if the pod is rescheduled.
#>
[CmdletBinding()] param([int]$LocalPort = 8080, [switch]$NoBrowser)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
Assert-DemoKubeContext $cfg
Write-Step "Port-forwarding svc/dashboard-web -> http://localhost:$LocalPort (Ctrl+C to stop)"
if (-not $NoBrowser) { Start-Job -ScriptBlock { param($u) Start-Sleep 3; Start-Process $u } -ArgumentList "http://localhost:$LocalPort" | Out-Null }
while ($true) {
    & kubectl port-forward -n aks-demo-tools svc/dashboard-web "${LocalPort}:8080"
    Write-Warn 'Port-forward ended (pod restarted or node failure?). Reconnecting in 3 s...'
    Start-Sleep 3
}
