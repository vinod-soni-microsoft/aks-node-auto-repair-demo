#requires -Version 7.0
<#
.SYNOPSIS
  Emergency stop + rollback for chaos experiments started with run-experiment.ps1. Idempotent.
.DESCRIPTION
  Cancels the Chaos Studio experiment (restarts the VMSS instance), uncordons the node, restores replica counts
  recorded at start, deletes chaos pods in aks-demo-chaos and - for the experimental kubelet fault - starts a
  recovery pod that runs `systemctl start kubelet` (it can only be scheduled once the kubelet is back; the systemd
  timer armed at start is the primary safety net). Only restores state, so it acts by default; use -WhatIf to
  preview. Never touches a kube context that differs from the expected cluster name.
.EXAMPLE
  ./stop-experiment.ps1
  ./stop-experiment.ps1 -TargetNode aks-nodepool1-12345678-vmss000001 -WhatIf
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$TargetNode,
    [string]$ClusterName,
    [string]$ExpectedSubscriptionId,
    [string]$ExperimentName,
    [string]$ExperimentResourceGroup,
    [string]$ResourceGroup
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/common.ps1"

$ClusterName = Get-Setting $ClusterName 'AKS_CLUSTER_NAME' 'aks-autorepair-demo'
$ResourceGroup = Get-Setting $ResourceGroup 'AZ_RESOURCE_GROUP' 'rg-aks-autorepair-demo'
$ExpectedSubscriptionId = Get-Setting $ExpectedSubscriptionId 'EXPECTED_SUBSCRIPTION_ID'
$ExperimentName = Get-Setting $ExperimentName 'CHAOS_EXPERIMENT_NAME' ''
$ExperimentResourceGroup = Get-Setting $ExperimentResourceGroup 'CHAOS_EXPERIMENT_RESOURCE_GROUP' $ResourceGroup

if ($ExpectedSubscriptionId) {
    $sub = (& az account show --query id -o tsv 2>$null)
    if ($sub -and $sub.Trim() -ine $ExpectedSubscriptionId) {
        throw "Active az subscription ($($sub.Trim())) != EXPECTED_SUBSCRIPTION_ID - refusing to run."
    }
}

Write-Host "Emergency stop for cluster '$ClusterName'$($WhatIfPreference ? ' (WhatIf)' : '')" -ForegroundColor Yellow
$ok = Invoke-Rollback -ClusterName $ClusterName -TargetNode $TargetNode -ExpectedSubscriptionId $ExpectedSubscriptionId `
    -ExperimentName $ExperimentName -ExperimentResourceGroup $ExperimentResourceGroup -WhatIf:$WhatIfPreference
if ($ok) { Write-Host 'Rollback steps issued. Verify: kubectl get nodes; kubectl get pods -A -o wide' -ForegroundColor Green; exit 0 }
Write-Host 'Kubernetes rollback was skipped (context mismatch). Switch context with: az aks get-credentials ... then re-run.' -ForegroundColor Red
exit 1
