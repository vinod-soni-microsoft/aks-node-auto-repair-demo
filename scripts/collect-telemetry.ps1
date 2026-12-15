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
    # A file may hold several queries separated by "// ----" marker lines; run each one separately.
    $chunks = [regex]::Split((Get-Content $f.FullName -Raw), '(?m)^// -{4,}.*$')
    $n = 0
    foreach ($chunk in $chunks) {
        $q = ((($chunk -split "`r?`n") | Where-Object { $_ -notmatch '^\s*//' }) -join ' ')   # az.cmd truncates arguments at a newline
        if (-not $q.Trim()) { continue }
        $n++
        $name = "$($f.BaseName)-$n"
        $res = & az monitor log-analytics query -w $ws --analytics-query $q --timespan $Timespan -o json 2>&1
        if ($LASTEXITCODE -eq 0) {
            ($res -join "`n") | Set-Content (Join-Path $out ($name + '.json')); Write-Ok "$name ($(@(($res -join "`n") | ConvertFrom-Json).Count) rows)"
        } else {
            $msg = (($res | Where-Object { $_ -match 'Message|message|ERROR' } | Select-Object -First 2) -join ' ')
            Write-Warn "$name failed: $msg"
        }
    }
}
Write-Ok "Saved to $out"
exit 0
