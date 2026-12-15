// Alerting: action group, log (scheduled query) alerts, platform metric alerts and an activity-log alert.
// All KQL is written against the tables that the Container Insights DCR collects
// (KubeNodeInventory, KubePodInventory, KubeEvents, ContainerLogV2). Rules are created with
// skipQueryValidation because those tables only exist after the first data arrives.
// NOTE: Normal-type Kubernetes events (NodeNotReady, NodeRebootStart/End, ...) are only
// collected when monitoring/agent-config/container-azm-ms-agentconfig.yaml is applied.

@description('Resource tags.')
param tags object

@description('Region for the scheduled query rules (must match the workspace region).')
param location string

@description('Log Analytics workspace resource ID the log alerts query.')
param logAnalyticsWorkspaceId string

@description('AKS cluster resource ID (metric alerts scope).')
param aksId string

@description('AKS node resource group name (MC_*), scope of the VMSS operation activity-log alert.')
param nodeResourceGroupName string

@description('Action group name.')
param actionGroupName string = 'ag-aks-autorepair-demo'

@description('Email address that receives notifications. Empty = action group without receivers (alerts still fire and are visible in the portal).')
param alertEmailAddress string = ''

@description('Create the alert rules (the action group is always created).')
param enableAlertRules bool = true

@description('Expected replicas of scenario A (aks-demo-a/demo-app).')
param expectedReplicasA int = 1

@description('Expected replicas of scenario B (aks-demo-b/demo-app).')
param expectedReplicasB int = 3

@description('Failure-rate alert threshold in percent (failed/total over the window, per target).')
param httpFailureRateThresholdPct int = 5

@description('Minimum requests in the window before the failure-rate alert may fire (avoids noise at low volume).')
param httpMinRequests int = 20

@description('p95 latency threshold in milliseconds (average of the loadgen 10 s window p95 values).')
param p95LatencyThresholdMs int = 1000

@description('Node CPU / memory metric alert threshold in percent.')
param nodeUtilisationThresholdPct int = 90

@description('Number of distinct Ready->NotReady transitions per node within 1 h that counts as repeated failure.')
param repeatedFailureCount int = 2

var readyRegex = '@\'(^|,)Ready(,|$)\''

var logAlertDefinitions = [
  {
    key: 'node-notready'
    displayName: 'AKS node NotReady'
    description: 'A node reports NotReady in the latest KubeNodeInventory snapshot. Auto-repair starts only after the node is unhealthy for several minutes.'
    severity: 1
    frequency: 'PT5M'
    window: 'PT10M'
    dimension: 'Computer'
    query: '''
KubeNodeInventory
| where TimeGenerated > ago(10m)
| summarize arg_max(TimeGenerated, Status, LastTransitionTimeReady) by Computer
| where not(Status matches regex __READY_REGEX__)
| project Computer, Status, LastTransitionTimeReady
'''
  }
  {
    key: 'node-repeated-failures'
    displayName: 'AKS node repeatedly NotReady (1 h)'
    description: 'A node went from Ready to NotReady at least the configured number of times within one hour.'
    severity: 2
    frequency: 'PT10M'
    window: 'PT1H'
    dimension: 'Computer'
    query: '''
KubeNodeInventory
| where TimeGenerated > ago(1h)
| extend IsReady = Status matches regex __READY_REGEX__
| project TimeGenerated, Computer, IsReady
| sort by Computer asc, TimeGenerated asc
| extend PrevReady = iff(prev(Computer) == Computer, prev(IsReady), bool(null))
| where PrevReady == true and IsReady == false
| summarize NotReadyTransitions = count() by Computer
| where NotReadyTransitions >= __REPEATED_FAILURES__
'''
  }
  {
    key: 'node-auto-repair-error'
    displayName: 'AKS node auto-repair action failed'
    description: 'aks-auto-repair reported NodeRebootError, NodeReimageError or NodeRedeployError.'
    severity: 1
    frequency: 'PT5M'
    window: 'PT15M'
    dimension: 'Name'
    query: '''
KubeEvents
| where TimeGenerated > ago(15m)
| where Reason in ('NodeRebootError', 'NodeReimageError', 'NodeRedeployError')
| project TimeGenerated, Name, Reason, Message, SourceComponent, KubeEventType
'''
  }
  {
    key: 'node-auto-repair-started'
    displayName: 'AKS node auto-repair action started'
    description: 'Informational: aks-auto-repair started a reboot, reimage or redeploy (Normal events require the agent ConfigMap collect_all_kube_events).'
    severity: 3
    frequency: 'PT5M'
    window: 'PT15M'
    dimension: 'Name'
    query: '''
KubeEvents
| where TimeGenerated > ago(15m)
| where Reason in ('NodeRebootStart', 'NodeReimageStart', 'NodeRedeployStart')
| project TimeGenerated, Name, Reason, Message, SourceComponent, KubeEventType
'''
  }
  {
    key: 'app-replicas-unavailable'
    displayName: 'Demo application replicas unavailable'
    description: 'Fewer Running pods on Ready nodes than expected in aks-demo-a (scenario A) or aks-demo-b (scenario B).'
    severity: 2
    frequency: 'PT5M'
    window: 'PT10M'
    dimension: 'Namespace'
    query: '''
let expected = datatable(Namespace:string, Expected:long) ['aks-demo-a', __REPLICAS_A__, 'aks-demo-b', __REPLICAS_B__];
let lastPodSnap = toscalar(KubePodInventory | where TimeGenerated > ago(10m) | summarize max(TimeGenerated));
let readyNodes = KubeNodeInventory
    | where TimeGenerated > ago(10m)
    | summarize arg_max(TimeGenerated, Status) by Computer
    | where Status matches regex __READY_REGEX__
    | project Computer;
let running = KubePodInventory
    | where TimeGenerated >= lastPodSnap - 30s
    | where Namespace in ('aks-demo-a', 'aks-demo-b') and Name startswith 'demo-app'
    | where PodStatus == 'Running'
    | join kind=inner readyNodes on Computer
    | summarize Running = dcount(PodUid) by Namespace;
expected
| where isnotnull(lastPodSnap)
| join kind=leftouter running on Namespace
| extend Running = coalesce(Running, 0)
| where Running < Expected
| project Namespace, Expected, Running
'''
  }
  {
    key: 'http-failure-rate'
    displayName: 'Demo application HTTP failure rate elevated'
    description: 'Failed/total requests reported by the load generator exceeded the threshold in the last 5 minutes (per target a|b). Silent when the load generator is not running.'
    severity: 2
    frequency: 'PT5M'
    window: 'PT5M'
    dimension: 'Target'
    query: '''
ContainerLogV2
| where TimeGenerated > ago(5m)
| where PodNamespace == 'aks-demo-tools' and PodName startswith 'loadgen'
| where tostring(LogMessage) has 'loadgen_window'
| extend m = parse_json(tostring(LogMessage))
| where tostring(m.msg) == 'loadgen_window'
| extend Target = tostring(m.target), TotalReq = tolong(m.total), FailedReq = tolong(m.failed)
| summarize TotalReq = sum(TotalReq), FailedReq = sum(FailedReq) by Target
| where TotalReq >= __MIN_REQUESTS__
| extend FailurePct = round(100.0 * FailedReq / TotalReq, 2)
| where FailurePct > __FAILURE_PCT__
'''
  }
  {
    key: 'http-high-latency'
    displayName: 'Demo application p95 latency high'
    description: 'Average of the load generator 10 s p95 latency exceeded the threshold in the last 5 minutes (per target a|b).'
    severity: 3
    frequency: 'PT5M'
    window: 'PT5M'
    dimension: 'Target'
    query: '''
ContainerLogV2
| where TimeGenerated > ago(5m)
| where PodNamespace == 'aks-demo-tools' and PodName startswith 'loadgen'
| where tostring(LogMessage) has 'loadgen_window'
| extend m = parse_json(tostring(LogMessage))
| where tostring(m.msg) == 'loadgen_window'
| extend Target = tostring(m.target), TotalReq = tolong(m.total), P95 = todouble(m.p95LatencyMs)
| where TotalReq > 0 and isnotnull(P95)
| summarize AvgP95Ms = avg(P95), MaxP95Ms = max(P95) by Target
| where AvgP95Ms > __LATENCY_MS__
'''
  }
]

var nodeMetricAlerts = [
  {
    key: 'node-cpu-high'
    displayName: 'AKS node CPU high'
    metricName: 'node_cpu_usage_percentage'
  }
  {
    key: 'node-memory-high'
    displayName: 'AKS node memory (working set) high'
    metricName: 'node_memory_working_set_percentage'
  }
]

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: actionGroupName
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'aksautorep'
    enabled: true
    emailReceivers: empty(alertEmailAddress) ? [] : [
      {
        name: 'demo-operator-email'
        emailAddress: alertEmailAddress
        useCommonAlertSchema: true
      }
    ]
  }
}

resource logAlerts 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = [for alert in logAlertDefinitions: if (enableAlertRules) {
  name: 'alert-aks-autorepair-${alert.key}'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: alert.displayName
    description: alert.description
    severity: alert.severity
    enabled: true
    scopes: [
      logAnalyticsWorkspaceId
    ]
    evaluationFrequency: alert.frequency
    windowSize: alert.window
    skipQueryValidation: true
    autoMitigate: false // required to be false when muteActionsDuration is set
    muteActionsDuration: 'PT15M'
    criteria: {
      allOf: [
        {
          query: replace(replace(replace(replace(replace(replace(replace(replace(alert.query, '__READY_REGEX__', readyRegex), '__REPEATED_FAILURES__', string(repeatedFailureCount)), '__REPLICAS_A__', string(expectedReplicasA)), '__REPLICAS_B__', string(expectedReplicasB)), '__MIN_REQUESTS__', string(httpMinRequests)), '__FAILURE_PCT__', string(httpFailureRateThresholdPct)), '__LATENCY_MS__', string(p95LatencyThresholdMs)), '\r', '')
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
          dimensions: [
            {
              name: alert.dimension
              operator: 'Include'
              values: [
                '*'
              ]
            }
          ]
        }
      ]
    }
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
}]

resource metricAlerts 'Microsoft.Insights/metricAlerts@2018-03-01' = [for alert in nodeMetricAlerts: if (enableAlertRules) {
  name: 'alert-aks-autorepair-${alert.key}'
  location: 'global'
  tags: tags
  properties: {
    description: '${alert.displayName} (platform metric; node-level metrics are a preview metric category).'
    severity: 3
    enabled: true
    scopes: [
      aksId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    autoMitigate: true
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'Metric1'
          criterionType: 'StaticThresholdCriterion'
          metricNamespace: 'Microsoft.ContainerService/managedClusters'
          metricName: alert.metricName
          operator: 'GreaterThan'
          threshold: nodeUtilisationThresholdPct
          timeAggregation: 'Average'
          dimensions: [
            {
              name: 'node'
              operator: 'Include'
              values: [
                '*'
              ]
            }
          ]
        }
      ]
    }
    actions: [
      {
        actionGroupId: actionGroup.id
      }
    ]
  }
}]

// Independent of container telemetry: fires when someone/something reboots, reimages or redeploys a
// node VM (including AKS auto-repair, user aks-remediator) in the node resource group.
resource vmssOperationAlert 'Microsoft.Insights/activityLogAlerts@2020-10-01' = if (enableAlertRules) {
  name: 'alert-aks-autorepair-node-vm-operation'
  location: 'global'
  tags: tags
  properties: {
    description: 'Node VM reboot/reimage/redeploy operation in the AKS node resource group (Activity Log).'
    enabled: true
    scopes: [
      '/subscriptions/${subscription().subscriptionId}/resourceGroups/${nodeResourceGroupName}'
    ]
    condition: {
      allOf: [
        {
          field: 'category'
          equals: 'Administrative'
        }
        {
          anyOf: [
            {
              field: 'operationName'
              equals: 'Microsoft.Compute/virtualMachineScaleSets/virtualMachines/restart/action'
            }
            {
              field: 'operationName'
              equals: 'Microsoft.Compute/virtualMachineScaleSets/virtualMachines/reimage/action'
            }
            {
              field: 'operationName'
              equals: 'Microsoft.Compute/virtualMachineScaleSets/virtualMachines/redeploy/action'
            }
          ]
        }
      ]
    }
    actions: {
      actionGroups: [
        {
          actionGroupId: actionGroup.id
        }
      ]
    }
  }
}

output actionGroupId string = actionGroup.id
output actionGroupName string = actionGroup.name
output logAlertNames array = [for alert in logAlertDefinitions: 'alert-aks-autorepair-${alert.key}']
