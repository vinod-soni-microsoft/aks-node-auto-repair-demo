// AKS node auto-repair demo - resource-group scoped infrastructure.
// The resource group (rg-aks-autorepair-demo) is created by the deployment script; this template never
// references a subscription ID.
targetScope = 'resourceGroup'

// ---------- general ----------
@description('Azure region. Defaults to the resource group location.')
param location string = resourceGroup().location

@description('AKS cluster name.')
param clusterName string = 'aks-autorepair-demo'

@description('Name of the user-assigned managed identity used by the AKS control plane.')
param identityName string = 'id-aks-autorepair-demo'

@description('Container registry name (Basic SKU, 5-50 alphanumeric chars, globally unique).')
param acrName string = 'acrakshdemo${uniqueString(resourceGroup().id)}'

@description('Log Analytics workspace name.')
param logAnalyticsName string = 'log-aks-autorepair-demo'

@description('Azure Monitor workspace name (Managed Prometheus).')
param azureMonitorWorkspaceName string = 'amw-aks-autorepair-demo'

@description('Managed Grafana name (2-23 chars).')
param grafanaName string = 'amg-aks-autorepair-demo'

// ---------- tags ----------
@description('Required tags other than ExpirationDate. Project, Environment, Owner, Purpose and CostCenter must be present (enforced by modules/tagGuard.bicep).')
param commonTags object = {
  Project: 'AKSNodeAutoRepairDemo'
  Environment: 'Demo'
  Owner: 'VinodSoni'
  Purpose: 'CustomerDemonstration'
  CostCenter: 'MCAPS'
}

@description('ExpirationDate tag (yyyy-MM-dd). Empty = deployment date + 7 days. The deployment script normally supplies it.')
param expirationDate string = ''

@description('Deployment timestamp, used only to default the expiration date. Do not set.')
param deploymentTimestamp string = utcNow()

// ---------- cluster ----------
@description('Kubernetes version. Empty = AKS default for the region.')
param kubernetesVersion string = ''

@description('Node VM size.')
param nodeVmSize string = 'Standard_D2s_v7'

@description('Node count.')
param nodeCount int = 3

@description('Availability zones.')
param availabilityZones array = [
  '1'
  '2'
  '3'
]

@description('Node OS SKU.')
@allowed([
  'Ubuntu'
  'AzureLinux3'
])
param osSku string = 'Ubuntu'

@description('OS disk type (Managed or Ephemeral).')
@allowed([
  'Managed'
  'Ephemeral'
])
param osDiskType string = 'Managed'

@description('OS disk size in GB.')
param osDiskSizeGB int = 64

@description('Enable the cluster autoscaler (default false; see README for the interplay with node auto-repair).')
param enableAutoscaler bool = false

@description('Autoscaler minimum node count.')
param autoscalerMinCount int = 3

@description('Autoscaler maximum node count.')
param autoscalerMaxCount int = 4

@description('Network dataplane: cilium or azure.')
@allowed([
  'cilium'
  'azure'
])
param networkDataplane string = 'cilium'

@description('Network policy: cilium (requires cilium dataplane), azure, calico, none.')
@allowed([
  'cilium'
  'azure'
  'calico'
  'none'
])
param networkPolicy string = 'cilium'

@description('Entra integration + Azure RBAC for Kubernetes authorization.')
param enableAzureRbac bool = true

@description('Entra group object IDs with cluster-admin (optional).')
param adminGroupObjectIds array = []

@description('Disable local Kubernetes accounts (default false for demo ease).')
param disableLocalAccounts bool = false

@description('API server authorized IP ranges. Empty = public API server open to all (authenticated).')
param authorizedIpRanges array = []

@description('Cluster auto-upgrade channel.')
@allowed([
  'none'
  'patch'
  'stable'
  'rapid'
  'node-image'
])
param upgradeChannel string = 'none'

@description('Node OS upgrade channel.')
@allowed([
  'None'
  'Unmanaged'
  'SecurityPatch'
  'NodeImage'
])
param nodeOSUpgradeChannel string = 'None'

// ---------- monitoring ----------
@description('Log Analytics retention in days.')
param logRetentionDays int = 30

@description('Log Analytics daily ingestion cap in GB (-1 = unlimited).')
param logDailyQuotaGb int = 2

@description('Container Insights collection interval (1m-30m).')
param containerInsightsInterval string = '1m'

@description('Container Insights streams.')
param containerInsightsStreams array = [
  'Microsoft-ContainerLogV2'
  'Microsoft-KubeEvents'
  'Microsoft-KubePodInventory'
  'Microsoft-KubeNodeInventory'
  'Microsoft-InsightsMetrics'
  'Microsoft-Perf'
]

@description('Enable Container Insights on the cluster.')
param enableContainerInsights bool = true

@description('Enable Managed Prometheus (Azure Monitor workspace + DCE/DCR/DCRA).')
param enablePrometheus bool = true

@description('Enable Azure Managed Grafana (billed per instance/user).')
param enableGrafana bool = false

@description('AKS control-plane log categories sent to Log Analytics. Empty = none.')
param diagnosticLogCategories array = [
  'kube-audit-admin'
  'kube-controller-manager'
]

// ---------- alerts / RBAC ----------
@description('Create alert rules.')
param enableAlertRules bool = true

@description('Email for the action group (empty = no email receiver).')
param alertEmailAddress string = ''

@description('Expected replicas scenario A.')
param expectedReplicasA int = 1

@description('Expected replicas scenario B.')
param expectedReplicasB int = 3

@description('HTTP failure rate alert threshold (%).')
param httpFailureRateThresholdPct int = 5

@description('p95 latency alert threshold (ms).')
param p95LatencyThresholdMs int = 1000

@description('Object ID of the demo operator (user/group) that gets AKS RBAC Cluster Admin. Empty = none.')
param operatorPrincipalId string = ''

@description('Principal type of operatorPrincipalId.')
@allowed([
  'User'
  'Group'
  'ServicePrincipal'
])
param operatorPrincipalType string = 'User'

var effectiveExpirationDate = empty(expirationDate) ? dateTimeAdd(deploymentTimestamp, 'P7D', 'yyyy-MM-dd') : expirationDate
var requiredTagKeys = [
  'Project'
  'Environment'
  'Owner'
  'Purpose'
  'CostCenter'
]
var tags = union(commonTags, {
  ExpirationDate: effectiveExpirationDate
})

module tagGuard 'modules/tagGuard.bicep' = {
  name: 'tagGuard'
  params: {
    // intentionally can be < 5 when a required tag is missing; the guard then fails the deployment
    #disable-next-line BCP329
    presentRequiredTagCount: length(filter(requiredTagKeys, key => contains(commonTags, key)))
    expirationDate: effectiveExpirationDate
  }
}

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  dependsOn: [
    tagGuard
  ]
  params: {
    location: location
    logAnalyticsName: logAnalyticsName
    retentionInDays: logRetentionDays
    dailyQuotaGb: logDailyQuotaGb
    azureMonitorWorkspaceName: azureMonitorWorkspaceName
    enablePrometheus: enablePrometheus
    enableGrafana: enableGrafana
    grafanaName: grafanaName
    clusterName: clusterName
    containerInsightsInterval: containerInsightsInterval
    containerInsightsStreams: containerInsightsStreams
    tags: tags
  }
}

module aks 'modules/aks.bicep' = {
  name: 'aks'
  dependsOn: [
    tagGuard
  ]
  params: {
    location: location
    clusterName: clusterName
    identityName: identityName
    kubernetesVersion: kubernetesVersion
    nodeVmSize: nodeVmSize
    nodeCount: nodeCount
    availabilityZones: availabilityZones
    osSku: osSku
    osDiskType: osDiskType
    osDiskSizeGB: osDiskSizeGB
    enableAutoscaler: enableAutoscaler
    autoscalerMinCount: autoscalerMinCount
    autoscalerMaxCount: autoscalerMaxCount
    networkDataplane: networkDataplane
    networkPolicy: networkPolicy
    enableAzureRbac: enableAzureRbac
    adminGroupObjectIds: adminGroupObjectIds
    disableLocalAccounts: disableLocalAccounts
    authorizedIpRanges: authorizedIpRanges
    upgradeChannel: upgradeChannel
    nodeOSUpgradeChannel: nodeOSUpgradeChannel
    enableContainerInsights: enableContainerInsights
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    containerInsightsDcrId: monitoring.outputs.containerInsightsDcrId
    enablePrometheus: enablePrometheus
    prometheusDcrId: monitoring.outputs.prometheusDcrId
    diagnosticLogCategories: diagnosticLogCategories
    tags: tags
  }
}

module acr 'modules/acr.bicep' = {
  name: 'acr'
  params: {
    location: location
    acrName: acrName
    aksName: clusterName
    kubeletIdentityObjectId: aks.outputs.kubeletIdentityObjectId
    tags: tags
  }
}

module alerts 'modules/alerts.bicep' = {
  name: 'alerts'
  params: {
    location: location
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    aksId: aks.outputs.aksId
    nodeResourceGroupName: aks.outputs.nodeResourceGroup
    alertEmailAddress: alertEmailAddress
    enableAlertRules: enableAlertRules
    expectedReplicasA: expectedReplicasA
    expectedReplicasB: expectedReplicasB
    httpFailureRateThresholdPct: httpFailureRateThresholdPct
    p95LatencyThresholdMs: p95LatencyThresholdMs
    tags: tags
  }
}

module rbac 'modules/rbac.bicep' = {
  name: 'rbac'
  params: {
    aksName: aks.outputs.aksName
    operatorPrincipalId: operatorPrincipalId
    operatorPrincipalType: operatorPrincipalType
    azureMonitorWorkspaceName: monitoring.outputs.azureMonitorWorkspaceName
    grafanaName: monitoring.outputs.grafanaName
    grafanaPrincipalId: monitoring.outputs.grafanaPrincipalId
  }
}

output acrName string = acr.outputs.acrName
output acrLoginServer string = acr.outputs.acrLoginServer
output aksName string = aks.outputs.aksName
output aksResourceId string = aks.outputs.aksId
output nodeResourceGroup string = aks.outputs.nodeResourceGroup
output oidcIssuerUrl string = aks.outputs.oidcIssuerUrl
output logAnalyticsWorkspaceId string = monitoring.outputs.logAnalyticsWorkspaceId
output logAnalyticsWorkspaceName string = monitoring.outputs.logAnalyticsWorkspaceName
output azureMonitorWorkspaceId string = monitoring.outputs.azureMonitorWorkspaceId
output kubeletIdentityObjectId string = aks.outputs.kubeletIdentityObjectId
output actionGroupId string = alerts.outputs.actionGroupId
output expirationDate string = effectiveExpirationDate
