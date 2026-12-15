// Subscription-scope wrapper: creates the dedicated, tagged resource group and deploys main.bicep into it.
// Lets `az deployment sub what-if` preview everything before the resource group exists.
// Only the named resource group is touched. No subscription id is hard-coded.
targetScope = 'subscription'

param location string = 'eastus2'
param resourceGroupName string = 'rg-aks-autorepair-demo'
param clusterName string = 'aks-autorepair-demo'
param nodeVmSize string = 'Standard_D2s_v7'
param nodeCount int = 3
param availabilityZones array = ['1', '2', '3']
param enablePrometheus bool = true
param alertEmail string = ''
param operatorPrincipalId string = ''

@description('Tags incl. Project, Environment, Owner, Purpose, CostCenter, ExpirationDate.')
param tags object

var expirationDate = tags.ExpirationDate
var commonTags = reduce(filter(items(tags), t => t.key != 'ExpirationDate'), {}, (acc, t) => union(acc, { '${t.key}': t.value }))

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
  tags: tags
}

module main 'main.bicep' = {
  scope: rg
  name: 'main'
  params: {
    location: location
    clusterName: clusterName
    nodeVmSize: nodeVmSize
    nodeCount: nodeCount
    availabilityZones: availabilityZones
    enablePrometheus: enablePrometheus
    alertEmailAddress: alertEmail
    operatorPrincipalId: operatorPrincipalId
    commonTags: commonTags
    expirationDate: expirationDate
  }
}

output acrName string = main.outputs.acrName
output acrLoginServer string = main.outputs.acrLoginServer
output aksName string = main.outputs.aksName
output nodeResourceGroup string = main.outputs.nodeResourceGroup
output logAnalyticsWorkspaceName string = main.outputs.logAnalyticsWorkspaceName
