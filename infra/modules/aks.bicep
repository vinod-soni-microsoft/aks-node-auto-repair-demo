// AKS cluster for the node auto-repair demo.
// Free tier, 3 x Standard_D2s_v7 system pool across zones 1-3, Azure CNI Overlay, workload identity.

@description('Azure region.')
param location string

@description('AKS cluster name.')
param clusterName string

@description('User-assigned managed identity used by the AKS control plane.')
param identityName string

@description('Optional Kubernetes version (e.g. 1.33). Empty = AKS default for the region.')
param kubernetesVersion string = ''

@description('System node pool VM size.')
param nodeVmSize string = 'Standard_D2s_v7'

@description('Node count (fixed unless enableAutoscaler is true).')
@minValue(1)
@maxValue(10)
param nodeCount int = 3

@description('Availability zones for the node pool.')
param availabilityZones array = [
  '1'
  '2'
  '3'
]

@description('Node OS. Ubuntu is the AKS Standard default; AzureLinux3 is also supported. Node auto-repair behaves the same (reboot, reimage, redeploy on Linux).')
@allowed([
  'Ubuntu'
  'AzureLinux3'
])
param osSku string = 'Ubuntu'

@description('OS disk type. Managed is the default here: D-series v7 VMs have no local temp disk, so a 64 GiB ephemeral OS disk is not an option.')
@allowed([
  'Managed'
  'Ephemeral'
])
param osDiskType string = 'Managed'

@description('OS disk size in GB.')
param osDiskSizeGB int = 64

@description('Enable the cluster autoscaler. Default false: nodes tainted ToBeDeletedByClusterAutoscaler are excluded from auto-repair and scale events would muddy the experiment.')
param enableAutoscaler bool = false

@description('Autoscaler min nodes (only when enableAutoscaler).')
param autoscalerMinCount int = 3

@description('Autoscaler max nodes (only when enableAutoscaler).')
param autoscalerMaxCount int = 4

@description('Pod network dataplane. cilium = Azure CNI Overlay powered by Cilium (eBPF); azure = Azure CNI Overlay with the classic dataplane.')
@allowed([
  'cilium'
  'azure'
])
param networkDataplane string = 'cilium'

@description('Network policy engine. Must be cilium when networkDataplane is cilium. With the azure dataplane use azure or calico.')
@allowed([
  'cilium'
  'azure'
  'calico'
  'none'
])
param networkPolicy string = 'cilium'

@description('Overlay pod CIDR.')
param podCidr string = '10.244.0.0/16'

@description('Service CIDR.')
param serviceCidr string = '10.0.0.0/16'

@description('Cluster DNS service IP (inside serviceCidr).')
param dnsServiceIP string = '10.0.0.10'

@description('Microsoft Entra integration with Azure RBAC for Kubernetes authorization.')
param enableAzureRbac bool = true

@description('Entra group object IDs that become cluster admins (optional).')
param adminGroupObjectIds array = []

@description('Disable Kubernetes local (certificate/admin kubeconfig) accounts. Default false for demo ease; set true for hardening.')
param disableLocalAccounts bool = false

@description('API server authorized IP ranges (CIDRs). Empty = public API server open to the internet (demo default; still requires authentication).')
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

@description('Node OS upgrade channel. None keeps nodes stable during the demo (no surprise reimages that look like repairs).')
@allowed([
  'None'
  'Unmanaged'
  'SecurityPatch'
  'NodeImage'
])
param nodeOSUpgradeChannel string = 'None'

@description('Enable Container Insights (omsagent add-on, managed identity auth).')
param enableContainerInsights bool = true

@description('Log Analytics workspace resource ID.')
param logAnalyticsWorkspaceId string

@description('Container Insights DCR resource ID.')
param containerInsightsDcrId string

@description('Enable Managed Prometheus.')
param enablePrometheus bool = false

@description('Prometheus DCR resource ID (required when enablePrometheus).')
param prometheusDcrId string = ''

@description('Control-plane log categories sent to Log Analytics (resource-specific tables). Empty array disables the diagnostic setting.')
param diagnosticLogCategories array = [
  'kube-audit-admin'
  'kube-controller-manager'
]

@description('Resource tags.')
param tags object

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: identityName
  location: location
  tags: tags
}

resource aks 'Microsoft.ContainerService/managedClusters@2025-09-01' = {
  name: clusterName
  location: location
  tags: tags
  sku: {
    name: 'Base'
    tier: 'Free'
  }
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identity.id}': {}
    }
  }
  properties: {
    dnsPrefix: clusterName
    kubernetesVersion: empty(kubernetesVersion) ? null : kubernetesVersion
    enableRBAC: true
    disableLocalAccounts: disableLocalAccounts
    supportPlan: 'KubernetesOfficial'
    agentPoolProfiles: [
      {
        name: 'nodepool1'
        mode: 'System'
        type: 'VirtualMachineScaleSets'
        osType: 'Linux'
        osSKU: osSku
        vmSize: nodeVmSize
        count: nodeCount
        osDiskType: osDiskType
        osDiskSizeGB: osDiskSizeGB
        availabilityZones: availabilityZones
        enableAutoScaling: enableAutoscaler
        minCount: enableAutoscaler ? autoscalerMinCount : null
        maxCount: enableAutoscaler ? autoscalerMaxCount : null
        enableNodePublicIP: false
        maxPods: 110
        upgradeSettings: {
          maxSurge: '33%'
        }
      }
    ]
    aadProfile: {
      managed: true
      enableAzureRBAC: enableAzureRbac
      adminGroupObjectIDs: adminGroupObjectIds
      tenantID: tenant().tenantId
    }
    networkProfile: {
      networkPlugin: 'azure'
      networkPluginMode: 'overlay'
      networkDataplane: networkDataplane
      networkPolicy: networkPolicy == 'none' ? null : networkPolicy
      podCidr: podCidr
      serviceCidr: serviceCidr
      dnsServiceIP: dnsServiceIP
      loadBalancerSku: 'standard'
      outboundType: 'loadBalancer'
    }
    apiServerAccessProfile: {
      enablePrivateCluster: false
      authorizedIPRanges: empty(authorizedIpRanges) ? null : authorizedIpRanges
    }
    oidcIssuerProfile: {
      enabled: true
    }
    securityProfile: {
      workloadIdentity: {
        enabled: true
      }
    }
    autoUpgradeProfile: {
      upgradeChannel: upgradeChannel
      nodeOSUpgradeChannel: nodeOSUpgradeChannel
    }
    addonProfiles: enableContainerInsights ? {
      omsagent: {
        enabled: true
        config: {
          logAnalyticsWorkspaceResourceID: logAnalyticsWorkspaceId
          useAADAuth: 'true'
        }
      }
    } : {}
    azureMonitorProfile: enablePrometheus ? {
      metrics: {
        enabled: true
        kubeStateMetrics: {
          metricLabelsAllowlist: ''
          metricAnnotationsAllowList: ''
        }
      }
    } : null
  }
}

resource containerInsightsDcra 'Microsoft.Insights/dataCollectionRuleAssociations@2024-03-11' = if (enableContainerInsights) {
  name: 'ContainerInsightsExtension'
  scope: aks
  properties: {
    description: 'Association of the Container Insights DCR. Deleting it stops log collection for this cluster.'
    dataCollectionRuleId: containerInsightsDcrId
  }
}

resource prometheusDcra 'Microsoft.Insights/dataCollectionRuleAssociations@2024-03-11' = if (enablePrometheus) {
  name: take('MSProm-${location}-${clusterName}', 64)
  scope: aks
  properties: {
    description: 'Association of the Managed Prometheus DCR.'
    dataCollectionRuleId: prometheusDcrId
  }
}

resource diagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (!empty(diagnosticLogCategories)) {
  name: 'diag-${clusterName}'
  scope: aks
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [for category in diagnosticLogCategories: {
      category: category
      enabled: true
    }]
  }
}

output aksId string = aks.id
output aksName string = aks.name
output nodeResourceGroup string = aks.properties.nodeResourceGroup
output oidcIssuerUrl string = aks.properties.oidcIssuerProfile.issuerURL
output kubeletIdentityObjectId string = aks.properties.identityProfile.kubeletidentity.objectId
output kubeletIdentityClientId string = aks.properties.identityProfile.kubeletidentity.clientId
output controlPlaneIdentityPrincipalId string = identity.properties.principalId
output fqdn string = aks.properties.fqdn
