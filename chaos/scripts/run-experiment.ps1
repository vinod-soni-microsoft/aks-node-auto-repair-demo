#requires -Version 7.0
<#
.SYNOPSIS
  Runs ONE chaos experiment against ONE node - dry-run by default.
.DESCRIPTION
  Without -Execute (or with -WhatIf) the script runs the read-only preflight and prints what it WOULD do; nothing
  is changed. With -Execute it additionally requires the typed confirmation `I CONFIRM <cluster> <node>`,
  enforces a maximum duration (watchdog) and rolls back automatically on timeout, error or Ctrl+C.
  Emergency stop at any time: ./stop-experiment.ps1

  Scenarios
    pod_failure          delete ONE scenario-B pod on the target node (not node auto-repair)
    cordon_drain         cordon the node and evict ONLY demo-app pods (not node auto-repair)
    chaos_vmss_shutdown  start the Chaos Studio experiment deployed from chaos/experiments/vmss-shutdown.bicep
                         (VM shutdown adds the node.cloudprovider.kubernetes.io/shutdown taint, a documented
                         auto-repair exclusion - this is a resilience test only)
    node_kubelet_stop    EXPERIMENTAL, opt-in (-EnableExperimentalKubeletFault or env
                         ENABLE_EXPERIMENTAL_KUBELET_FAULT=true): stops the kubelet service on the node through a
                         privileged pod in aks-demo-chaos and arms a systemd timer that starts it again.
.EXAMPLE
  ./run-experiment.ps1 -TargetNode aks-nodepool1-12345678-vmss000001 -Scenario cordon_drain            # dry-run
  ./run-experiment.ps1 -TargetNode aks-nodepool1-12345678-vmss000001 -Scenario cordon_drain -Execute    # real
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)][string]$TargetNode,
    [Parameter(Mandatory)][ValidateSet('pod_failure', 'cordon_drain', 'node_kubelet_stop', 'chaos_vmss_shutdown')][string]$Scenario,
    [switch]$Execute,
    [string]$Confirmation,
    [string]$ClusterName,
    [string]$ResourceGroup,
    [string]$ExpectedSubscriptionId,
    [string]$ExperimentName,
    [string]$ExperimentResourceGroup,
    [switch]$EnableExperimentalKubeletFault,
    [ValidateRange(1, 90)][int]$DurationMinutes = 10,
    [ValidateRange(1, 90)][int]$MaxMinutes,
    [string]$KubeletFaultImage = 'mcr.microsoft.com/cbl-mariner/busybox:2.0'
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/common.ps1"

$ClusterName = Get-Setting $ClusterName 'AKS_CLUSTER_NAME' 'aks-autorepair-demo'
$ResourceGroup = Get-Setting $ResourceGroup 'AZ_RESOURCE_GROUP' 'rg-aks-autorepair-demo'
$ExpectedSubscriptionId = Get-Setting $ExpectedSubscriptionId 'EXPECTED_SUBSCRIPTION_ID'
$ExperimentName = Get-Setting $ExperimentName 'CHAOS_EXPERIMENT_NAME' 'exp-aks-autorepair-demo-vmss-shutdown'
$ExperimentResourceGroup = Get-Setting $ExperimentResourceGroup 'CHAOS_EXPERIMENT_RESOURCE_GROUP' $ResourceGroup
if (-not $MaxMinutes) { $MaxMinutes = if ($Scenario -eq 'node_kubelet_stop') { 90 } else { 15 } }

$dryRun = (-not $Execute) -or $WhatIfPreference
$mode = if ($dryRun) { 'DRY-RUN (nothing will be changed)' } else { 'EXECUTE' }
Write-Host "== $Scenario on '$TargetNode' in '$ClusterName' - $mode ==" -ForegroundColor Cyan

if ($Scenario -eq 'node_kubelet_stop') {
    $optIn = $EnableExperimentalKubeletFault -or ((Get-Setting '' 'ENABLE_EXPERIMENTAL_KUBELET_FAULT') -eq 'true')
    if (-not $optIn) { throw 'node_kubelet_stop is EXPERIMENTAL and opt-in: pass -EnableExperimentalKubeletFault or set ENABLE_EXPERIMENTAL_KUBELET_FAULT=true.' }
    if ($DurationMinutes -gt $MaxMinutes) { throw "DurationMinutes ($DurationMinutes) must not exceed MaxMinutes ($MaxMinutes)." }
}
if ($DurationMinutes -gt $MaxMinutes) { $DurationMinutes = $MaxMinutes }

# 1. preflight (read-only) - all checks must pass
$pre = Invoke-Preflight -ClusterName $ClusterName -ResourceGroup $ResourceGroup -TargetNode $TargetNode `
    -ExpectedSubscriptionId $ExpectedSubscriptionId -Scenario $Scenario `
    -ExperimentName $ExperimentName -ExperimentResourceGroup $ExperimentResourceGroup
Write-PreflightReport $pre
if (-not $pre.ok) { exit 1 }

# 2. plan
$plan = switch ($Scenario) {
    'pod_failure' { @("kubectl delete ONE aks-demo-b/demo-app pod running on $TargetNode") }
    'cordon_drain' { @("kubectl cordon $TargetNode", "kubectl drain $TargetNode --pod-selector=app=demo-app --ignore-daemonsets (demo pods only)", "wait up to $DurationMinutes min, then kubectl uncordon $TargetNode") }
    'chaos_vmss_shutdown' { @("az rest POST Microsoft.Chaos/experiments/$ExperimentName/start (shuts down VMSS instance(s) for the experiment's configured duration; Chaos Studio restarts it afterwards)") }
    'node_kubelet_stop' { @("create privileged pod chaos-kubelet-stop in aks-demo-chaos pinned to $TargetNode", "arm systemd timer chaos-kubelet-restore (starts kubelet again after $DurationMinutes min)", "systemctl stop kubelet on the node (node turns NotReady after ~40 s)") }
}
Write-Host "Plan (max $MaxMinutes min, watchdog rolls back automatically):" -ForegroundColor Cyan
$plan | ForEach-Object { Write-Host "  * $_" }
Write-Host "Rollback: uncordon, restore replicas, cancel experiment, delete chaos pods, kubelet recovery. Emergency stop: ./stop-experiment.ps1" -ForegroundColor DarkGray

if ($dryRun) {
    Write-Host 'Dry-run finished. Re-run with -Execute to perform the plan.' -ForegroundColor Yellow
    exit 0
}

# 3. typed confirmation
$expected = "I CONFIRM $ClusterName $TargetNode"
if (-not $Confirmation) { $Confirmation = Read-Host "Type exactly '$expected' to continue" }
if ($Confirmation -cne $expected) { Write-Host 'Confirmation mismatch - aborting, nothing changed.' -ForegroundColor Red; exit 2 }

# 4. record state BEFORE changing anything so stop-experiment.ps1 can always roll back
$replicas = @{}
foreach ($d in @('aks-demo-b/demo-app', 'aks-demo-a/demo-app', 'aks-demo-tools/loadgen')) {
    $ns, $n = $d -split '/'
    $r = (Invoke-Kube -Context $ClusterName get deployment $n -n $ns -o jsonpath='{.spec.replicas}')
    if ($LASTEXITCODE -eq 0 -and $r -match '^\d+$') { $replicas[$d] = [int]$r }
}
$started = Get-Date
$state = @{
    scenario = $Scenario; cluster = $ClusterName; node = $TargetNode
    startedAt = $started.ToUniversalTime().ToString('o'); deadline = $started.AddMinutes($MaxMinutes).ToUniversalTime().ToString('o')
    originalReplicas = $replicas; experimentName = $ExperimentName; experimentResourceGroup = $ExperimentResourceGroup
    image = $KubeletFaultImage
}
Save-State $state

$deadline = $started.AddMinutes($MaxMinutes)
function Get-NodeStatusText {
    $n = Get-KubeJson -Context $ClusterName -KubeArgs @('get', 'node', $TargetNode)
    $unsched = [bool](Get-Prop $n.spec 'unschedulable')
    $ready = $null
    $c = @($n.status.conditions | Where-Object { $_.type -eq 'Ready' })
    if ($c.Count) { $ready = $c[0].status }
    [pscustomobject]@{ Ready = $ready; Unschedulable = $unsched }
}

$rollbackDone = $false
try {
    switch ($Scenario) {
        'pod_failure' {
            $pods = Get-KubeJson -Context $ClusterName -KubeArgs @('get', 'pods', '-n', 'aks-demo-b', '-l', 'app=demo-app')
            $victim = @($pods.items | Where-Object { $_.spec.nodeName -eq $TargetNode }) | Select-Object -First 1
            if (-not $victim) { throw "no scenario-B pod on $TargetNode" }
            Write-Host "Deleting pod $($victim.metadata.name)"
            Invoke-Kube -Context $ClusterName delete pod $victim.metadata.name -n aks-demo-b | Out-Null
            Invoke-Kube -Context $ClusterName rollout status deployment/demo-app -n aks-demo-b --timeout=120s
        }
        'cordon_drain' {
            Invoke-Kube -Context $ClusterName cordon $TargetNode | Out-Null
            Invoke-Kube -Context $ClusterName drain $TargetNode --pod-selector=app=demo-app --ignore-daemonsets --delete-emptydir-data --timeout=120s
            $end = (Get-Date).AddMinutes($DurationMinutes)
            while ((Get-Date) -lt $end -and (Get-Date) -lt $deadline) {
                $s = Get-NodeStatusText; Write-Host ("[{0:HH:mm:ss}] node Ready={1} unschedulable={2}" -f (Get-Date), $s.Ready, $s.Unschedulable); Start-Sleep -Seconds 10
            }
        }
        'chaos_vmss_shutdown' {
            $uri = "https://management.azure.com/subscriptions/$ExpectedSubscriptionId/resourceGroups/$ExperimentResourceGroup/providers/Microsoft.Chaos/experiments/$ExperimentName/start?api-version=$script:ChaosApiVersion"
            $resp = (& az rest --method post --uri $uri -o json) | ConvertFrom-Json
            if ($LASTEXITCODE -ne 0) { throw 'starting the Chaos Studio experiment failed' }
            $statusUrl = Get-Prop $resp 'statusUrl'
            Write-Host "Experiment started. Status: $statusUrl"
            $sawDown = $false
            while ((Get-Date) -lt $deadline) {
                Start-Sleep -Seconds 15
                $exec = if ($statusUrl) { (& az rest --method get --url $statusUrl -o json 2>$null) | ConvertFrom-Json } else { $null }
                $st = Get-Prop (Get-Prop $exec 'properties') 'status'
                if (-not $st) { $st = Get-Prop $exec 'status' }
                $s = try { Get-NodeStatusText } catch { [pscustomobject]@{ Ready = 'unknown'; Unschedulable = $null } }
                Write-Host ("[{0:HH:mm:ss}] experiment={1} node Ready={2}" -f (Get-Date), $st, $s.Ready)
                if ($s.Ready -ne 'True') { $sawDown = $true }
                if ($st -in @('Success', 'Failed', 'Cancelled') -and ($sawDown ? $s.Ready -eq 'True' : $true)) { break }
            }
        }
        'node_kubelet_stop' {
            $sec = $DurationMinutes * 60
            $cmd = "systemd-run --unit=chaos-kubelet-restore --on-active=${sec}s /bin/systemctl start kubelet && systemctl stop kubelet"
            New-KubeletPodYaml -Name 'chaos-kubelet-stop' -Node $TargetNode -Image $KubeletFaultImage -Command $cmd |
                & kubectl --context $ClusterName apply -f -
            $end = (Get-Date).AddMinutes($DurationMinutes + 3)
            while ((Get-Date) -lt $end -and (Get-Date) -lt $deadline) {
                $s = try { Get-NodeStatusText } catch { [pscustomobject]@{ Ready = 'unknown'; Unschedulable = $null } }
                Write-Host ("[{0:HH:mm:ss}] node Ready={1}  (observe AKS events: kubectl get events -A --field-selector source=aks-auto-repair)" -f (Get-Date), $s.Ready)
                Start-Sleep -Seconds 15
            }
        }
    }
    Write-Host 'Experiment window finished.' -ForegroundColor Green
}
catch {
    Write-Host "ERROR: $($_.Exception.Message) - rolling back" -ForegroundColor Red
}
finally {
    if (-not $rollbackDone) {
        Write-Host 'Rolling back ...' -ForegroundColor Yellow
        Invoke-Rollback -ClusterName $ClusterName -TargetNode $TargetNode -ExpectedSubscriptionId $ExpectedSubscriptionId `
            -ExperimentName $ExperimentName -ExperimentResourceGroup $ExperimentResourceGroup | Out-Null
        $rollbackDone = $true
        $s = try { Get-NodeStatusText } catch { $null }
        if ($s -and $s.Ready -ne 'True') {
            Write-Warning "Node $TargetNode is still not Ready. If it does not recover: check 'kubectl describe node', Azure portal VMSS instance power state, and see chaos/README.md (recovery)."
        }
    }
}
