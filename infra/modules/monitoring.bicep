// Monitoring back-end: Log Analytics, Azure Monitor workspace (Managed Prometheus),
// optional Managed Grafana and the Data Collection Rules/Endpoint used by the AKS agents.
// The Data Collection Rule Associations (DCRA) are created in aks.bicep because they are
// extension resources of the cluster.

@description('Azure region.')
param location string

@description('Log Analytics workspace name.')
param logAnalyticsName string

@description('Log Analytics retention in days (30 is included in the PerGB2018 price).')
@minValue(30)
@maxValue(730)
param retentionInDays int = 30

@description('Log Analytics daily ingestion cap in GB. Use -1 for no cap. Protects the demo budget; when reached, ingestion stops until the next UTC day.')
param dailyQuotaGb int = 2

@description('Azure Monitor workspace (Managed Prometheus) name.')
param azureMonitorWorkspaceName string

@description('Create the Azure Monitor workspace + Prometheus DCE/DCR.')
param enablePrometheus bool = true

@description('Create an Azure Managed Grafana instance linked to the Azure Monitor workspace (requires enablePrometheus). Standard SKU is billed per instance and per active user.')
param enableGrafana bool = false

@description('Azure Managed Grafana name (2-23 chars).')
@minLength(2)
@maxLength(23)
param grafanaName string

@description('AKS cluster name. Only used to build the DCR/DCE names that the monitoring add-ons expect.')
param clusterName string

@description('Container Insights collection interval (1m-30m). Larger values reduce ingestion cost.')
param containerInsightsInterval string = '1m'

@description('Container Insights streams to collect (see README for the cost trade-offs).')
param containerInsightsStreams array = [
  'Microsoft-ContainerLogV2'
  'Microsoft-KubeEvents'
  'Microsoft-KubePodInventory'
  'Microsoft-KubeNodeInventory'
  'Microsoft-InsightsMetrics'
  'Microsoft-Perf'
]

@description('Namespace filtering mode for inventory/perf data.')
@allowed([
  'Off'
  'Include'
  'Exclude'
])
param namespaceFilteringMode string = 'Off'

@description('Namespaces used by namespaceFilteringMode.')
param filteredNamespaces array = []

@description('Resource tags.')
param tags object

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2025-07-01' = {
  name: logAnalyticsName
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: retentionInDays
    workspaceCapping: {
      dailyQuotaGb: dailyQuotaGb
    }
    features: {
      enableLogAccessUsingOnlyResourcePermissions: true
    }
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

resource azureMonitorWorkspace 'Microsoft.Monitor/accounts@2023-04-03' = if (enablePrometheus) {
  name: azureMonitorWorkspaceName
  location: location
  tags: tags
  properties: {
    publicNetworkAccess: 'Enabled'
  }
}

// Container Insights DCR. The name MSCI-<region>-<cluster> is the convention used by the AKS monitoring add-on.
resource containerInsightsDcr 'Microsoft.Insights/dataCollectionRules@2024-03-11' = {
  name: take('MSCI-${location}-${clusterName}', 64)
  location: location
  tags: tags
  kind: 'Linux'
  properties: {
    dataSources: {
      extensions: [
        {
          name: 'ContainerInsightsExtension'
          extensionName: 'ContainerInsights'
          streams: containerInsightsStreams
          extensionSettings: {
            dataCollectionSettings: {
              interval: containerInsightsInterval
              namespaceFilteringMode: namespaceFilteringMode
              namespaces: filteredNamespaces
              enableContainerLogV2: true
            }
          }
        }
      ]
    }
    destinations: {
      logAnalytics: [
        {
          name: 'ciworkspace'
          workspaceResourceId: logAnalytics.id
        }
      ]
    }
    dataFlows: [
      {
        streams: containerInsightsStreams
        destinations: [
          'ciworkspace'
        ]
      }
    ]
  }
}

// Managed Prometheus ingestion path: DCE + DCR (name convention MSProm-<region>-<cluster>).
resource prometheusDce 'Microsoft.Insights/dataCollectionEndpoints@2024-03-11' = if (enablePrometheus) {
  name: take('MSProm-${location}-${clusterName}', 44)
  location: location
  tags: tags
  kind: 'Linux'
  properties: {
    networkAcls: {
      publicNetworkAccess: 'Enabled'
    }
  }
}

resource prometheusDcr 'Microsoft.Insights/dataCollectionRules@2024-03-11' = if (enablePrometheus) {
  name: take('MSProm-${location}-${clusterName}', 64)
  location: location
  tags: tags
  kind: 'Linux'
  properties: {
    dataCollectionEndpointId: prometheusDce.id
    dataSources: {
      prometheusForwarder: [
        {
          name: 'PrometheusDataSource'
          streams: [
            'Microsoft-PrometheusMetrics'
          ]
          labelIncludeFilter: {}
        }
      ]
    }
    destinations: {
      monitoringAccounts: [
        {
          name: 'MonitoringAccount1'
          accountResourceId: azureMonitorWorkspace.id
        }
      ]
    }
    dataFlows: [
      {
        streams: [
          'Microsoft-PrometheusMetrics'
        ]
        destinations: [
          'MonitoringAccount1'
        ]
      }
    ]
  }
}

resource grafana 'Microsoft.Dashboard/grafana@2025-08-01' = if (enableGrafana && enablePrometheus) {
  name: grafanaName
  location: location
  tags: tags
  sku: {
    name: 'Standard'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    publicNetworkAccess: 'Enabled'
    zoneRedundancy: 'Disabled'
    apiKey: 'Disabled'
    deterministicOutboundIP: 'Disabled'
    grafanaIntegrations: {
      azureMonitorWorkspaceIntegrations: [
        {
          azureMonitorWorkspaceResourceId: azureMonitorWorkspace.id
        }
      ]
    }
  }
}

output logAnalyticsWorkspaceId string = logAnalytics.id
output logAnalyticsWorkspaceName string = logAnalytics.name
output logAnalyticsCustomerId string = logAnalytics.properties.customerId
output azureMonitorWorkspaceId string = enablePrometheus ? azureMonitorWorkspace.id : ''
output azureMonitorWorkspaceName string = enablePrometheus ? azureMonitorWorkspace.name : ''
output containerInsightsDcrId string = containerInsightsDcr.id
output prometheusDcrId string = enablePrometheus ? prometheusDcr.id : ''
output grafanaName string = (enableGrafana && enablePrometheus) ? grafanaName : ''
output grafanaPrincipalId string = (enableGrafana && enablePrometheus) ? grafana!.identity.principalId : ''
