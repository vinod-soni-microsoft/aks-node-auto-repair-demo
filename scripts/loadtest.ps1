<#
.SYNOPSIS  Starts or stops continuous HTTP load against both demo applications using the in-cluster load generator.
.EXAMPLE   pwsh scripts/loadtest.ps1 -Action start -Rps 10
#>
[CmdletBinding()] param([ValidateSet('start', 'stop', 'status')][string]$Action = 'status', [int]$Rps = 5)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
Assert-DemoKubeContext $cfg
$port = Get-Random -Minimum 18000 -Maximum 18900
$pf = Start-Process kubectl -ArgumentList 'port-forward', '-n', 'aks-demo-tools', 'svc/loadgen', "${port}:8080" -PassThru -WindowStyle Hidden
try {
    $base = "http://localhost:$port"
    $ready = $false
    1..20 | ForEach-Object { if (-not $ready) { try { Invoke-RestMethod "$base/healthz" -TimeoutSec 2 | Out-Null; $ready = $true } catch { Start-Sleep 1 } } }
    if (-not $ready) { Stop-Demo 'Load generator not reachable. Is it deployed? (scripts/deploy-k8s.ps1)' $script:ExitCodes.Kube }
    switch ($Action) {
        'start'  { Invoke-RestMethod "$base/control/config" -Method Post -ContentType 'application/json' -Body (@{ rps = $Rps } | ConvertTo-Json) | Out-Null
                   Invoke-RestMethod "$base/control/start" -Method Post | Out-Null; Write-Ok "Load generator started at $Rps rps per target." }
        'stop'   { Invoke-RestMethod "$base/control/stop" -Method Post | Out-Null; Write-Ok 'Load generator stopped.' }
        'status' { (Invoke-RestMethod "$base/stats?window=60") | ConvertTo-Json -Depth 6 }
    }
} finally { if ($pf -and -not $pf.HasExited) { Stop-Process -Id $pf.Id -Force -ErrorAction SilentlyContinue } }
exit 0
