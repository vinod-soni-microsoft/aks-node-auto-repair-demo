// Least-privilege role assignments (all optional / conditional).
//  * demo operator: AKS RBAC Cluster Admin + Cluster User role on the cluster only
//  * Managed Grafana identity: Monitoring Data Reader on the Azure Monitor workspace
//  * demo operator: Grafana Admin on the Grafana instance
// AcrPull for the kubelet identity lives in acr.bicep.

@description('AKS cluster name.')
param aksName string

@description('Object ID of the demo operator (user or group). Empty = no assignment.')
param operatorPrincipalId string = ''

@description('Principal type of the operator.')
@allowed([
  'User'
  'Group'
  'ServicePrincipal'
])
param operatorPrincipalType string = 'User'

@description('Azure Monitor workspace name ("" when Prometheus is disabled).')
param azureMonitorWorkspaceName string = ''

@description('Grafana name ("" when Grafana is disabled).')
param grafanaName string = ''

@description('Grafana system-assigned identity principal ID ("" when Grafana is disabled).')
param grafanaPrincipalId string = ''

var roles = {
  aksRbacClusterAdmin: 'b1ff04bb-8a4e-4dc4-8eb5-8693973ce19b'
  aksClusterUser: '4abbcc35-e782-43d8-92c5-2d3f1bd2253f'
  monitoringDataReader: 'b0d8363b-8ddd-447d-831f-62ca05bff136'
  grafanaAdmin: '22926164-76b3-42b3-bc55-97df8dab3e41'
}

resource aks 'Microsoft.ContainerService/managedClusters@2025-09-01' existing = {
  name: aksName
}

resource amw 'Microsoft.Monitor/accounts@2023-04-03' existing = if (!empty(azureMonitorWorkspaceName)) {
  name: azureMonitorWorkspaceName
}

resource grafana 'Microsoft.Dashboard/grafana@2025-08-01' existing = if (!empty(grafanaName)) {
  name: grafanaName
}

resource operatorClusterAdmin 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(operatorPrincipalId)) {
  name: guid(aks.id, operatorPrincipalId, roles.aksRbacClusterAdmin)
  scope: aks
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.aksRbacClusterAdmin)
    principalId: operatorPrincipalId
    principalType: operatorPrincipalType
    description: 'Demo operator: Kubernetes data-plane admin on this cluster only.'
  }
}

resource operatorClusterUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(operatorPrincipalId)) {
  name: guid(aks.id, operatorPrincipalId, roles.aksClusterUser)
  scope: aks
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.aksClusterUser)
    principalId: operatorPrincipalId
    principalType: operatorPrincipalType
    description: 'Demo operator: allows az aks get-credentials.'
  }
}

resource grafanaMonitoringReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(azureMonitorWorkspaceName) && !empty(grafanaPrincipalId)) {
  name: guid(amw.id, grafanaPrincipalId, roles.monitoringDataReader)
  scope: amw
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.monitoringDataReader)
    principalId: grafanaPrincipalId
    principalType: 'ServicePrincipal'
    description: 'Managed Grafana can query Prometheus metrics in the Azure Monitor workspace.'
  }
}

resource operatorGrafanaAdmin 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(operatorPrincipalId) && !empty(grafanaName)) {
  name: guid(grafana.id, operatorPrincipalId, roles.grafanaAdmin)
  scope: grafana
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.grafanaAdmin)
    principalId: operatorPrincipalId
    principalType: operatorPrincipalType
    description: 'Demo operator: Grafana admin.'
  }
}
