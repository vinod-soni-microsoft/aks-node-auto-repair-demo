// Enables Azure Chaos Studio on ONE existing AKS node-pool VMSS (target + Shutdown capability).
// Deployed into the AKS node (infrastructure, MC_*) resource group by ../vmss-shutdown.bicep.
targetScope = 'resourceGroup'

@description('Name of the node pool VMSS inside the MC_ resource group (for example aks-nodepool1-12345678-vmss).')
param vmssName string

@description('Shutdown fault version whose capability is enabled: 1.0 (instance ids) or 2.0 (zone filter).')
@allowed([
  '1.0'
  '2.0'
])
param faultVersion string = '2.0'

resource vmss 'Microsoft.Compute/virtualMachineScaleSets@2024-07-01' existing = {
  name: vmssName
}

// Chaos Studio target + capability are extension resources on the VMSS; they do not modify the VMSS itself.
resource chaosTarget 'Microsoft.Chaos/targets@2023-11-01' = {
  name: 'Microsoft-VirtualMachineScaleSet'
  scope: vmss
  properties: {}
}

resource shutdownCapability 'Microsoft.Chaos/targets/capabilities@2023-11-01' = {
  name: 'Shutdown-${faultVersion}'
  parent: chaosTarget
}

output targetId string = chaosTarget.id
