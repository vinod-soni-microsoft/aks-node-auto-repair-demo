<#
.SYNOPSIS  Starts (restarts) a stopped AKS cluster and waits for all nodes to be Ready. Idempotent.
#>
[CmdletBinding()] param()
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
$null = Assert-DemoSubscription $cfg
$state = Invoke-Az aks show -g $cfg.AZ_RESOURCE_GROUP -n $cfg.AKS_CLUSTER_NAME --query powerState.code -Raw
if ($state -ne 'Running') {
    Write-Step "Starting cluster $($cfg.AKS_CLUSTER_NAME)"
    & az aks start -g $cfg.AZ_RESOURCE_GROUP -n $cfg.AKS_CLUSTER_NAME 2>&1 | Where-Object { $_ -notmatch 'SyntaxWarning|pattern=' }
    if ($LASTEXITCODE -ne 0) { Stop-Demo 'az aks start failed.' $script:ExitCodes.Azure }
} else { Write-Ok 'Cluster already running.' }
& "$PSScriptRoot/get-credentials.ps1" | Out-Null
Write-Step 'Waiting for nodes to be Ready'
& kubectl wait --for=condition=Ready nodes --all --timeout=600s
if ($LASTEXITCODE -ne 0) { Stop-Demo 'Nodes did not become Ready in time.' $script:ExitCodes.Kube }
Write-Ok 'Cluster is running and all nodes are Ready.'

# Node instances are re-created on start, so the tools-node label is lost and the tool pods (nodeSelector) would stay Pending.
if (@(& kubectl get nodes -l aks-demo/role=tools -o name).Count -eq 0) {
    $first = (& kubectl get nodes -o name | Sort-Object | Select-Object -First 1)
    & kubectl label $first aks-demo/role=tools --overwrite | Out-Null
    Write-Ok "Re-labelled tools node: $first"
}
exit 0
