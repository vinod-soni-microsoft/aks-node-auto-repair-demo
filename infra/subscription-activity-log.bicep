// OPTIONAL, subscription-scope template. NOT deployed by default.
// Exports the subscription Activity Log to the demo Log Analytics workspace so that the
// AzureActivity table can be queried (monitoring/kql/azure-resource-operations.kql).
// A resource-group scoped template cannot create this export.
//
//   az deployment sub create --location eastus2 --name aks-autorepair-activitylog `
//     --template-file infra/subscription-activity-log.bicep `
//     --parameters workspaceResourceId=<LAW resource id>
//
// WARNING: this exports the Administrative/ServiceHealth/ResourceHealth/Alert activity of the WHOLE
// subscription (other teams' resources too). Filter in KQL on the cluster / node resource group,
// and remove the setting after the demo:
//   az monitor diagnostic-settings subscription delete --name <name> --yes
targetScope = 'subscription'

@description('Resource ID of the Log Analytics workspace (log-aks-autorepair-demo).')
param workspaceResourceId string

@description('Diagnostic setting name. A subscription supports at most 5 settings.')
param settingName string = 'ds-activitylog-to-log-aks-autorepair-demo'

@description('Activity Log categories to export. Administrative is required to see VMSS reboot/reimage/redeploy operations.')
param categories array = [
  'Administrative'
  'ServiceHealth'
  'ResourceHealth'
  'Alert'
]

resource activityLogExport 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: settingName
  properties: {
    workspaceId: workspaceResourceId
    logs: [for category in categories: {
      category: category
      enabled: true
    }]
  }
}
