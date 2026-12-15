#requires -Version 7.0
<#
.SYNOPSIS
  Read-only safety checks before a chaos experiment (contract section 6, standalone CLI path).
.DESCRIPTION
  Verifies: az subscription id == EXPECTED_SUBSCRIPTION_ID, kubectl context == cluster name, exactly one target
  node that belongs to this cluster, >= 3 Ready nodes, scenario B available == desired and PDB allows a
  disruption, no aks-demo-tools pod on the target node, node Ready/not cordoned, no other experiment running,
  and (chaos_vmss_shutdown) that the Chaos Studio experiment targets exactly this node's VMSS/zone.
  Nothing is modified. Exit code 0 = all checks passed, 1 = at least one failed.
.EXAMPLE
  ./preflight.ps1 -TargetNode aks-nodepool1-12345678-vmss000001 -Scenario chaos_vmss_shutdown
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$TargetNode,
    [ValidateSet('pod_failure', 'cordon_drain', 'node_kubelet_stop', 'chaos_vmss_shutdown')][string]$Scenario = 'chaos_vmss_shutdown',
    [string]$ClusterName,
    [string]$ResourceGroup,
    [string]$ExpectedSubscriptionId,
    [string]$ExperimentName,
    [string]$ExperimentResourceGroup,
    [switch]$Json
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/common.ps1"

$ClusterName = Get-Setting $ClusterName 'AKS_CLUSTER_NAME' 'aks-autorepair-demo'
$ResourceGroup = Get-Setting $ResourceGroup 'AZ_RESOURCE_GROUP' 'rg-aks-autorepair-demo'
$ExpectedSubscriptionId = Get-Setting $ExpectedSubscriptionId 'EXPECTED_SUBSCRIPTION_ID'
$ExperimentName = Get-Setting $ExperimentName 'CHAOS_EXPERIMENT_NAME' 'exp-aks-autorepair-demo-vmss-shutdown'
$ExperimentResourceGroup = Get-Setting $ExperimentResourceGroup 'CHAOS_EXPERIMENT_RESOURCE_GROUP' $ResourceGroup

$result = Invoke-Preflight -ClusterName $ClusterName -ResourceGroup $ResourceGroup -TargetNode $TargetNode `
    -ExpectedSubscriptionId $ExpectedSubscriptionId -Scenario $Scenario `
    -ExperimentName $ExperimentName -ExperimentResourceGroup $ExperimentResourceGroup

if ($Json) { $result | ConvertTo-Json -Depth 8 } else { Write-PreflightReport $result }
exit ($result.ok ? 0 : 1)
