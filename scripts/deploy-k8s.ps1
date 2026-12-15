<#
.SYNOPSIS  Deploys the Kubernetes workloads and dashboard tooling to the demo cluster (context is verified first).
.PARAMETER EnableExperiments  Turns on the privileged experiment-runner (otherwise the dashboard stays read-only).
.PARAMETER EnableKubeletFault Allows the EXPERIMENTAL kubelet-stop fault scenario (requires -EnableExperiments).
#>
[CmdletBinding()] param([string]$Tag, [switch]$SkipWorkloads, [switch]$EnableExperiments, [switch]$EnableKubeletFault, [switch]$NetworkPolicies)
. "$PSScriptRoot/lib/common.ps1"
$cfg = Get-DemoConfig
if (-not $Tag) { $Tag = $cfg.IMAGE_TAG }
$sub = Assert-DemoSubscription $cfg
Assert-DemoKubeContext $cfg
$o = Get-InfraOutputs $cfg
$server = $o.acrLoginServer
$k8s = Join-Path $script:RepoRoot 'kubernetes'

function Invoke-Apply([string]$Path) {
    $yaml = & kubectl kustomize $Path
    if ($LASTEXITCODE -ne 0) { throw "kustomize failed for $Path" }
    ($yaml -replace '__ACR__', $server -replace '__TAG__', $Tag) | & kubectl apply -f -
    if ($LASTEXITCODE -ne 0) { throw "kubectl apply failed for $Path" }
}

try {
    Write-Step 'Dedicating one node to the dashboard tools (label aks-demo/role=tools)'
    $labeled = @(& kubectl get nodes -l aks-demo/role=tools -o name)
    if ($labeled.Count -eq 0) {
        $first = (& kubectl get nodes -o name | Sort-Object | Select-Object -First 1)
        & kubectl label $first aks-demo/role=tools --overwrite | Out-Null
        Write-Ok "Tools node: $first (the other nodes remain valid experiment targets)"
    } else { Write-Ok "Tools node already labelled: $($labeled -join ', ')" }

    Write-Step 'Applying namespaces, RBAC and tools'
    Invoke-WithRetry -Description 'apply base' -Action { Invoke-Apply $k8s }

    Write-Step 'Runner token secret (generated once, never committed)'
    & kubectl get secret runner-token -n aks-demo-tools 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        $b = [byte[]]::new(32); [Security.Cryptography.RandomNumberGenerator]::Fill($b)
        $token = [Convert]::ToBase64String($b)
        & kubectl create secret generic runner-token -n aks-demo-tools --from-literal=token=$token
        if ($LASTEXITCODE -ne 0) { throw 'secret creation failed' }
        Write-Ok 'Created secret runner-token'
    } else { Write-Ok 'Secret runner-token already exists' }

    Write-Step 'Configuring dashboard (ConfigMap demo-config)'
    $patch = @{ data = @{
        EXPECTED_SUBSCRIPTION_ID = $sub.id
        EXPERIMENTS_ENABLED = ($EnableExperiments.IsPresent.ToString().ToLower())
        ENABLE_EXPERIMENTAL_KUBELET_FAULT = (($EnableExperiments -and $EnableKubeletFault).ToString().ToLower())
    } } | ConvertTo-Json -Compress
    $tmp = New-TemporaryFile; Set-Content $tmp $patch
    & kubectl patch configmap demo-config -n aks-demo-tools --type merge --patch-file $tmp
    Remove-Item $tmp -Force
    & kubectl rollout restart deployment/dashboard-api deployment/experiment-runner -n aks-demo-tools | Out-Null

    if (-not $SkipWorkloads) {
        Write-Step 'Applying demo workloads (scenario A and B)'
        Invoke-WithRetry -Description 'apply workloads' -Action { Invoke-Apply (Join-Path $k8s 'workloads') }
    }
    if ($NetworkPolicies) { Write-Step 'Applying optional network policies'; Invoke-Apply (Join-Path $k8s 'optional-network-policies') }

    Write-Step 'Container Insights agent config (collect Normal-type Kubernetes events, e.g. NodeNotReady/NodeReady/Reboot*)'
    $cm = Join-Path $script:RepoRoot 'monitoring/agent-config/container-azm-ms-agentconfig.yaml'
    if (Test-Path $cm) { & kubectl apply -f $cm } else { Write-Warn 'agent config not found; skipping' }

    Write-Step 'Waiting for rollouts'
    foreach ($d in 'loadgen', 'dashboard-api', 'dashboard-web', 'experiment-runner') {
        & kubectl rollout status deployment/$d -n aks-demo-tools --timeout=300s
        if ($LASTEXITCODE -ne 0) { Write-Warn "$d not ready yet" }
    }
    if (-not $SkipWorkloads) {
        & kubectl rollout status deployment/demo-app -n aks-demo-a --timeout=300s
        & kubectl rollout status deployment/demo-app -n aks-demo-b --timeout=300s
    }
} catch { Stop-Demo "Kubernetes deployment failed: $($_.Exception.Message)" $script:ExitCodes.Kube }
Write-Ok 'Kubernetes deployment complete. Open the dashboard with scripts/start-dashboard.ps1'
exit 0
