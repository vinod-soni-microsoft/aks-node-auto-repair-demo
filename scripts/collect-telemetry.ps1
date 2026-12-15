<#
.SYNOPSIS  Collects telemetry into reports/telemetry: runs the KQL queries in monitoring/kql against the Log Analytics workspace
           (requires `az monitor log-analytics` extension) and saves current node/pod/event snapshots from the cluster.
#>
[CmdletBinding()] param([string]$Timespan = 'PT6H')
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
$null = Assert-DemoSubscription $cfg
$o = Get-InfraOutputs $cfg
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$out = Join-Path $script:RepoRoot "reports/telemetry/$stamp"
New-Item -ItemType Directory -Force -Path $out | Out-Null

Write-Step 'Cluster snapshots (read-only)'
if ((& kubectl config current-context 2>$null) -eq $cfg.AKS_CLUSTER_NAME) {
    & kubectl get nodes -o json | Set-Content (Join-Path $out 'nodes.json')
    & kubectl get pods -A -o json | Set-Content (Join-Path $out 'pods.json')
    & kubectl get events -A -o json | Set-Content (Join-Path $out 'events.json')
    Write-Ok 'nodes/pods/events saved'
} else { Write-Warn 'kubectl context is not the demo cluster; skipping snapshots.' }

Write-Step "Log Analytics queries (timespan $Timespan)"
$ws = Invoke-Az monitor log-analytics workspace show -g $cfg.AZ_RESOURCE_GROUP -n $o.logAnalyticsWorkspaceName --query customerId -Raw
foreach ($f in Get-ChildItem (Join-Path $script:RepoRoot 'monitoring/kql') -Filter '*.kql' | Sort-Object Name) {
    $q = (Get-Content $f.FullName | Where-Object { $_ -notmatch '^\s*//' }) -join "`n"
    $res = & az monitor log-analytics query -w $ws --analytics-query $q --timespan $Timespan -o json 2>$null
    if ($LASTEXITCODE -eq 0) { $res | Set-Content (Join-Path $out ($f.BaseName + '.json')); Write-Ok $f.Name }
    else { Write-Warn "$($f.Name) failed or returned an error (see docs; tables may be empty until data arrives)" }
}
Write-Ok "Saved to $out"
exit 0
