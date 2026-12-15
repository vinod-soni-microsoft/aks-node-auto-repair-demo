// Least-privilege role assignment: lets the experiment's managed identity shut down/start the VMSS.
// Scope = the single VMSS resource (NOT the resource group, NOT the subscription).
targetScope = 'resourceGroup'

param vmssName string
param principalId string

@description('Virtual Machine Contributor (built-in) - the role Microsoft documents for the VMSS Shutdown fault.')
param roleDefinitionId string = '9980e02c-c2be-4d73-94e8-173b1dc7cf3c'

resource vmss 'Microsoft.Compute/virtualMachineScaleSets@2024-07-01' existing = {
  name: vmssName
}

resource assignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vmss.id, principalId, roleDefinitionId)
  scope: vmss
  properties: {
    principalId: principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleDefinitionId)
  }
}
