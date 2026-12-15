<#
.SYNOPSIS  Verifies cluster and application health after deployment. Exit code 0 only if everything is healthy.
#>
[CmdletBinding()] param()
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
$null = Assert-DemoSubscription $cfg
Assert-DemoKubeContext $cfg
$fail = 0
function Check([string]$Name, [bool]$Ok, [string]$Detail = '') { if ($Ok) { Write-Ok "$Name $Detail" } else { Write-Fail "$Name $Detail"; $script:fail++ } }

Write-Step 'AKS cluster'
$aks = Invoke-Az aks show -g $cfg.AZ_RESOURCE_GROUP -n $cfg.AKS_CLUSTER_NAME
Check 'provisioningState Succeeded' ($aks.provisioningState -eq 'Succeeded') $aks.provisioningState
Check 'power state Running' ($aks.powerState.code -eq 'Running')
Check 'Free tier' ($aks.sku.tier -eq 'Free') $aks.sku.tier
Check 'Kubernetes version' $true $aks.kubernetesVersion

Write-Step 'Nodes'
$nodes = (& kubectl get nodes -o json | ConvertFrom-Json).items
Check "node count = $($cfg.AKS_NODE_COUNT)" ($nodes.Count -eq [int]$cfg.AKS_NODE_COUNT) "(found $($nodes.Count))"
$ready = @($nodes | Where-Object { ($_.status.conditions | Where-Object type -eq 'Ready').status -eq 'True' })
Check 'all nodes Ready' ($ready.Count -eq $nodes.Count)
$zones = @($nodes | ForEach-Object { $_.metadata.labels.'topology.kubernetes.io/zone' } | Sort-Object -Unique)
Check 'nodes spread across zones' ($zones.Count -ge 2) ($zones -join ',')

Write-Step 'Workloads'
foreach ($d in @(@('aks-demo-tools', 'loadgen'), @('aks-demo-tools', 'dashboard-api'), @('aks-demo-tools', 'dashboard-web'), @('aks-demo-tools', 'experiment-runner'),
                 @('aks-demo-a', 'demo-app'), @('aks-demo-b', 'demo-app'))) {
    $dep = & kubectl get deployment $d[1] -n $d[0] -o json 2>$null | ConvertFrom-Json
    if (-not $dep) { Check "$($d[0])/$($d[1])" $false 'not found'; continue }
    $desired = [int]$dep.spec.replicas; $avail = [int]($dep.status.availableReplicas)
    Check "$($d[0])/$($d[1])" ($avail -eq $desired -and $desired -gt 0 -or ($d[1] -eq 'experiment-runner')) "$avail/$desired available"
}
$pdb = & kubectl get pdb -n aks-demo-b -o name 2>$null
Check 'PDB present in scenario B' ([bool]$pdb)

Write-Step 'Dashboard API (via temporary port-forward)'
$port = Get-Random -Minimum 19000 -Maximum 19900
$pf = Start-Process kubectl -ArgumentList 'port-forward', '-n', 'aks-demo-tools', 'svc/dashboard-api', "${port}:8000" -PassThru -WindowStyle Hidden
try {
    $ok = $false; 1..15 | ForEach-Object { if (-not $ok) { try { Invoke-RestMethod "http://localhost:$port/api/health" -TimeoutSec 2 | Out-Null; $ok = $true } catch { Start-Sleep 1 } } }
    Check 'dashboard-api /api/health' $ok
    if ($ok) {
        $ov = Invoke-RestMethod "http://localhost:$port/api/overview?mode=live" -TimeoutSec 15
        Check 'live overview returns real nodes' ($ov.totalNodes -eq $nodes.Count) "(totalNodes=$($ov.totalNodes), source=$($ov.source))"
    }
} finally { if ($pf -and -not $pf.HasExited) { Stop-Process -Id $pf.Id -Force -ErrorAction SilentlyContinue } }

if ($fail) { Stop-Demo "$fail check(s) failed." $script:ExitCodes.Validation }
Write-Ok 'Deployment is healthy.'
exit 0
