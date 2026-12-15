// Azure Chaos Studio experiment (classic "Experiments" resource model) that shuts down AKS node VMs.
//
// NOT DEPLOYED BY DEFAULT. Nothing in this repository deploys this file; run it manually only after reading
// chaos/README.md. Deploying it creates a Chaos Studio target/capability on one node VMSS and an experiment;
// it does NOT start the experiment (starting is a separate, explicit POST .../start - see scripts/run-experiment.ps1).
//
// IMPORTANT: shutting down a node VM adds the `node.cloudprovider.kubernetes.io/shutdown` taint, which is a
// documented exclusion for AKS node auto-repair. This experiment tests workload resilience to node loss
// (Scenario A vs B); it is NOT a way to trigger native auto-repair.
//
// Deploy (resource group scope, example):
//   az deployment group what-if -g rg-aks-autorepair-demo -f chaos/experiments/vmss-shutdown.bicep -p nodeResourceGroup=MC_... vmssName=... targetZone=1
//
// Permissions needed by the DEPLOYING user: Contributor on both resource groups (+ Role Based Access Control
// Administrator / Owner on the VMSS if assignRole = true).
// Permissions of the EXPERIMENT identity (system-assigned): Virtual Machine Contributor on the single VMSS only.
targetScope = 'resourceGroup'

@description('Experiment name.')
param experimentName string = 'exp-aks-autorepair-demo-vmss-shutdown'

@description('Region of the experiment resource (same as the cluster).')
param location string = resourceGroup().location

@description('AKS node (infrastructure) resource group, e.g. MC_rg-aks-autorepair-demo_aks-autorepair-demo_eastus2.')
param nodeResourceGroup string

@description('Name of the node pool VMSS in the node resource group.')
param vmssName string

@description('Fault version. 2.0 (default) filters by availability zone; 1.0 targets explicit instance ids.')
@allowed([
  '1.0'
  '2.0'
])
param faultVersion string = '2.0'

@description('Fault 2.0: availability zone whose VMSS instances are shut down. With one node per zone this affects exactly ONE node; verify first (scripts/preflight.ps1).')
@allowed([
  '1'
  '2'
  '3'
])
param targetZone string = '1'

@description('Fault 1.0 only: VMSS instance ids to shut down (exactly one for the demo), e.g. ["0"].')
param instanceIds array = []

@description('Minutes the node stays down. The fault restarts the VM when the duration ends or the experiment is cancelled.')
@minValue(1)
@maxValue(15)
param durationMinutes int = 10

@description('false = graceful OS shutdown, true = abrupt power-off (destructive).')
param abruptShutdown bool = false

@description('Grant the experiment identity Virtual Machine Contributor on the VMSS. If false, assign the role manually or the experiment fails with an authorization error.')
param assignRole bool = true

@description('Tags (the demo standard tags).')
param tags object = {
  Project: 'AKSNodeAutoRepairDemo'
  Environment: 'Demo'
  Owner: 'VinodSoni'
  Purpose: 'CustomerDemonstration'
  CostCenter: 'MCAPS'
}

var isV2 = faultVersion == '2.0'
var selectorId = 'Selector1'
var targetResourceId = '${resourceId(subscription().subscriptionId, nodeResourceGroup, 'Microsoft.Compute/virtualMachineScaleSets', vmssName)}/providers/Microsoft.Chaos/targets/Microsoft-VirtualMachineScaleSet'

module target 'vmss-target.bicep' = {
  name: 'chaos-target-${vmssName}'
  scope: resourceGroup(nodeResourceGroup)
  params: {
    vmssName: vmssName
    faultVersion: faultVersion
  }
}

var faultParameters = isV2
  ? [
      {
        key: 'abruptShutdown'
        value: string(abruptShutdown)
      }
    ]
  : [
      {
        key: 'abruptShutdown'
        value: string(abruptShutdown)
      }
      {
        key: 'instances'
        value: string(instanceIds)
      }
    ]

resource experiment 'Microsoft.Chaos/experiments@2023-11-01' = {
  name: experimentName
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    selectors: [
      {
        type: 'List'
        id: selectorId
        targets: [
          {
            id: target.outputs.targetId
            type: 'ChaosTarget'
          }
        ]
        // Fault 2.0 supports dynamic filtering by availability zone only.
        filter: isV2
          ? {
              type: 'Simple'
              parameters: {
                zones: [
                  targetZone
                ]
              }
            }
          : null
      }
    ]
    steps: [
      {
        name: 'Step1'
        branches: [
          {
            name: 'Branch1'
            actions: [
              {
                type: 'continuous'
                name: 'urn:csci:microsoft:virtualMachineScaleSet:shutdown/${faultVersion}'
                selectorId: selectorId
                duration: 'PT${durationMinutes}M'
                parameters: faultParameters
              }
            ]
          }
        ]
      }
    ]
  }
}

module role 'vmss-role.bicep' = if (assignRole) {
  name: 'chaos-role-${vmssName}'
  scope: resourceGroup(nodeResourceGroup)
  params: {
    vmssName: vmssName
    principalId: experiment.identity.principalId
  }
}

output experimentId string = experiment.id
output experimentPrincipalId string = experiment.identity.principalId
output chaosTargetId string = targetResourceId
