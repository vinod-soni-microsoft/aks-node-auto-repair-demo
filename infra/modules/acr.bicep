// Azure Container Registry (Basic, admin user disabled) + AcrPull for the AKS kubelet identity.

@description('Azure region.')
param location string

@description('Registry name (5-50 chars, alphanumeric, globally unique).')
@minLength(5)
@maxLength(50)
param acrName string

@description('Object ID of the AKS kubelet identity that receives AcrPull. Empty = skip the assignment.')
param kubeletIdentityObjectId string = ''

@description('Name of the AKS cluster; only used to derive a stable role assignment name.')
param aksName string

@description('Resource tags.')
param tags object

var acrPullRoleId = '7f951dda-4ed3-4680-a7ca-43fe172d538d'

resource acr 'Microsoft.ContainerRegistry/registries@2025-11-01' = {
  name: acrName
  location: location
  tags: tags
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false
    anonymousPullEnabled: false
    publicNetworkAccess: 'Enabled'
  }
}

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(kubeletIdentityObjectId)) {
  name: guid(acr.id, aksName, acrPullRoleId)
  scope: acr
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPullRoleId)
    principalId: kubeletIdentityObjectId
    principalType: 'ServicePrincipal'
    description: 'AKS kubelet identity can pull images from this registry.'
  }
}

output acrName string = acr.name
output acrId string = acr.id
output acrLoginServer string = acr.properties.loginServer
