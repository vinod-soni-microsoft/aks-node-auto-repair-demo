# infra/ - Bicep infrastructure for the AKS node auto-repair demo

Resource-group scoped Bicep (`main.bicep`) that creates everything the demo needs in the resource group
`rg-aks-autorepair-demo` (created by the deployment script, region `eastus2`). Nothing in here is deployed by
itself and no subscription ID is hard-coded.

```
infra/
  main.bicep                      orchestrates the modules, tags, outputs
  main.bicepparam                 demo defaults (env-var driven optional values)
  subscription-activity-log.bicep OPTIONAL subscription-scope Activity Log -> Log Analytics export (not deployed by default)
  modules/
    monitoring.bicep   Log Analytics, Azure Monitor workspace, Container Insights DCR, Prometheus DCE+DCR, optional Grafana
    aks.bicep          user-assigned identity, AKS cluster, DCR associations, control-plane diagnostic setting
    acr.bicep          Container Registry (Basic) + AcrPull for the kubelet identity
    alerts.bicep       action group, scheduled-query alerts, metric alerts, activity-log alert
    rbac.bicep         optional operator / Grafana role assignments
    tagGuard.bicep     fails fast when a required tag is missing / ExpirationDate is malformed
  parameters/
    dev-eastus2-lowcost.bicepparam  eastus2, 5 min collection, no Prometheus, 1 GB/day cap
    dev-eastus.bicepparam           alternative region
    dev-centralus.bicepparam        alternative region
```

## Resources created (defaults)

| Resource | Name | Notes |
|---|---|---|
| AKS | `aks-autorepair-demo` | Free tier (no uptime SLA), 3 x `Standard_D2s_v7` system pool `nodepool1`, zones 1/2/3, Ubuntu, 64 GB managed OS disk, Azure CNI Overlay + Cilium dataplane/policy, OIDC issuer + workload identity, Entra ID + Azure RBAC, no autoscaler, auto-upgrade off |
| Managed identity | `id-aks-autorepair-demo` | control-plane identity (user-assigned). The kubelet identity is created by AKS in the node resource group (`MC_*`) and exported as `kubeletIdentityObjectId` |
| ACR | `acrakshdemo<uniqueString(rg.id)>` | Basic, admin user disabled, anonymous pull off, `AcrPull` for the kubelet identity |
| Log Analytics | `log-aks-autorepair-demo` | PerGB2018, 30 d retention, 2 GB/day cap |
| Azure Monitor workspace | `amw-aks-autorepair-demo` | Managed Prometheus (`enablePrometheus`, default true) |
| DCR / DCE / DCRA | `MSCI-<region>-<cluster>`, `MSProm-<region>-<cluster>` | Container Insights and Prometheus collection |
| Grafana | `amg-aks-autorepair-demo` | optional, default **false** |
| Action group | `ag-aks-autorepair-demo` | e-mail receiver only when `alertEmailAddress` is set |
| Alerts | `alert-aks-autorepair-*` | 7 log alerts, 2 metric alerts, 1 activity-log alert (see `monitoring/README.md`) |
| Diagnostic setting | `diag-aks-autorepair-demo` | `kube-audit-admin` + `kube-controller-manager` -> Log Analytics (resource-specific tables) |

All resources carry the tags `Project`, `Environment`, `Owner`, `Purpose`, `CostCenter` (`commonTags`) and
`ExpirationDate` (`expirationDate`, empty = deployment date + 7 days). `modules/tagGuard.bicep` makes the
deployment fail before anything is created if one of the five keys is missing from `commonTags` or the
expiration date is not 10 characters. Tags on child resources that do not support tags (DCRA, diagnostic
settings, role assignments) are naturally omitted.

## Parameters (main.bicep)

| Parameter | Default | Notes |
|---|---|---|
| `location` | resource group location | |
| `clusterName`, `identityName`, `acrName`, `logAnalyticsName`, `azureMonitorWorkspaceName`, `grafanaName` | contract names | |
| `commonTags` | the 5 contract tags | all 5 keys required |
| `expirationDate` | `''` -> now + 7 days | `yyyy-MM-dd`; script sets `EXPIRATION_DATE` |
| `kubernetesVersion` | `''` (AKS default) | e.g. `1.33`; Cilium needs a supported Kubernetes/Cilium pair |
| `nodeVmSize` / `nodeCount` / `availabilityZones` | `Standard_D2s_v7` / 3 / `1,2,3` | `Standard_D2s_v5` is not offered in eastus2 for the target subscription (checked 2026-12-15) |
| `osSku` | `Ubuntu` | see "Design choices" |
| `osDiskType` / `osDiskSizeGB` | `Managed` / 64 | `Ephemeral` only works if the VM cache/temp disk >= disk size |
| `enableAutoscaler`, `autoscalerMinCount`, `autoscalerMaxCount` | `false`, 3, 4 | see "Autoscaler vs auto-repair" |
| `networkDataplane` | `cilium` | `cilium` or `azure` |
| `networkPolicy` | `cilium` | must be `cilium` with the cilium dataplane; `azure`/`calico`/`none` with the `azure` dataplane |
| `enableAzureRbac`, `adminGroupObjectIds`, `disableLocalAccounts` | `true`, `[]`, `false` | see "Security notes" |
| `authorizedIpRanges` | `[]` | empty = public API server reachable from anywhere (authenticated) |
| `upgradeChannel` / `nodeOSUpgradeChannel` | `none` / `None` | keeps nodes stable during the demo |
| `logRetentionDays` / `logDailyQuotaGb` | 30 / 2 | `-1` = no cap |
| `containerInsightsInterval` / `containerInsightsStreams` | `1m` / ContainerLogV2, KubeEvents, KubePodInventory, KubeNodeInventory, InsightsMetrics, Perf | |
| `enableContainerInsights` / `enablePrometheus` / `enableGrafana` | true / true / false | |
| `diagnosticLogCategories` | `kube-audit-admin`, `kube-controller-manager` | `[]` disables the diagnostic setting |
| `enableAlertRules`, `alertEmailAddress` | true, `''` | |
| `expectedReplicasA/B`, `httpFailureRateThresholdPct`, `p95LatencyThresholdMs` | 1 / 3 / 5 / 1000 | alert tuning |
| `operatorPrincipalId`, `operatorPrincipalType` | `''`, `User` | grants *Azure Kubernetes Service RBAC Cluster Admin* + *Cluster User Role* on this cluster only (and Grafana Admin if Grafana is on) |

`main.bicepparam` reads optional values from environment variables so the script can drive a `.bicepparam`
deployment (az CLI cannot mix a `.bicepparam` file with inline `--parameters`):

```powershell
$env:EXPIRATION_DATE   = (Get-Date).AddDays(7).ToString('yyyy-MM-dd')
$env:OPERATOR_OBJECT_ID = az ad signed-in-user show --query id -o tsv   # optional
$env:ALERT_EMAIL        = 'someone@example.com'                         # optional
```

## Outputs

`acrName`, `acrLoginServer`, `aksName`, `aksResourceId`, `nodeResourceGroup`, `oidcIssuerUrl`,
`logAnalyticsWorkspaceId`, `logAnalyticsWorkspaceName`, `azureMonitorWorkspaceId` (empty when Prometheus is off),
`kubeletIdentityObjectId`, plus `actionGroupId` and `expirationDate`.

## Validate / what-if / deploy (run by the parent after approval)

```powershell
# local, no Azure calls
az bicep build  --file infra/main.bicep --stdout > $null
az bicep lint   --file infra/main.bicep

# prerequisites (subscription state seen on 2026-12-15, see Known limitations)
az provider register -n Microsoft.ContainerService --wait
az provider register -n Microsoft.Compute          --wait
az provider register -n Microsoft.AlertsManagement --wait   # required by the Managed Prometheus add-on
# az provider register -n Microsoft.Dashboard --wait        # only when enableGrafana = true

# resource group is created by the deployment script
az group create -n rg-aks-autorepair-demo -l eastus2 --tags Project=AKSNodeAutoRepairDemo Environment=Demo Owner=VinodSoni Purpose=CustomerDemonstration CostCenter=MCAPS ExpirationDate=$env:EXPIRATION_DATE

az deployment group what-if -g rg-aks-autorepair-demo --parameters infra/main.bicepparam
az deployment group create  -g rg-aks-autorepair-demo -n aks-autorepair-infra --parameters infra/main.bicepparam
az deployment group show    -g rg-aks-autorepair-demo -n aks-autorepair-infra --query properties.outputs
```

Region variants: `--parameters infra/parameters/dev-eastus.bicepparam` (create the resource group in that region).
Optional Activity Log export (subscription scope, off by default):
`az deployment sub create -l eastus2 -f infra/subscription-activity-log.bicep -p workspaceResourceId=<LAW id>`.

After the cluster exists, apply the agent ConfigMap so Normal-type node events are collected:
`kubectl apply -f monitoring/agent-config/container-azm-ms-agentconfig.yaml`.

## Verified on 2026-12-15

API versions were checked with `az provider show -n <ns>` (versions the provider offers), by compiling with
Bicep CLI 0.39.26 (a version without type definitions raises BCP081 - those were not used), and against
Microsoft Learn. Preview API versions are not used.

| Resource | API version used | Newest stable the provider lists | Source / reason |
|---|---|---|---|
| Microsoft.ContainerService/managedClusters | 2025-09-01 | 2026-10-01 | provider; Bicep 0.39.26 has no types for >= 2025-10-01 (BCP081). Learn Bicep sample uses 2026-07-01 - bump after `az bicep upgrade` |
| Microsoft.ContainerRegistry/registries | 2025-11-01 | 2026-11-01 | provider; types available up to 2025-11-01 |
| Microsoft.OperationalInsights/workspaces | 2025-07-01 | 2026-03-01 | provider; types available |
| Microsoft.Insights/dataCollectionRules | 2024-03-11 | 2025-05-11 | provider; no types for 2025-05-11 |
| Microsoft.Insights/dataCollectionEndpoints | 2024-03-11 | 2024-03-11 | provider |
| Microsoft.Insights/dataCollectionRuleAssociations | 2024-03-11 | - | Bicep types |
| Microsoft.Monitor/accounts | 2023-04-03 | 2025-10-03 | provider; no types for 2025-10-03 |
| Microsoft.Dashboard/grafana | 2025-08-01 | 2026-09-01 | provider; types available |
| Microsoft.ManagedIdentity/userAssignedIdentities | 2024-11-30 | 2024-11-30 | provider (newer are preview) |
| Microsoft.Authorization/roleAssignments | 2022-04-01 | 2025-10-01-preview | latest stable |
| Microsoft.Insights/scheduledQueryRules | 2023-12-01 | - | Bicep types / Learn (`az provider show` does not list this type) |
| Microsoft.Insights/actionGroups | 2023-01-01 | - | Bicep types / Learn |
| Microsoft.Insights/metricAlerts | 2018-03-01 | - | only GA version |
| Microsoft.Insights/activityLogAlerts | 2020-10-01 | - | latest stable |
| Microsoft.Insights/diagnosticSettings | 2021-05-01-preview | 2021-05-01-preview | the only current version of this type (no GA version exists) |

Feature checks against Learn (pages updated 2026-08 .. 2026-12):
* Node auto-repair (`aks/node-auto-repair`, updated 2026-12-02): behaviour in `docs/DESIGN-CONTRACT.md` section 1 confirmed; configurable repair actions are preview and **not used**.
* Azure CNI Powered by Cilium (`aks/azure-cni-powered-by-cilium`, updated 2026-08-24): supported with the Overlay IPAM; Cilium also provides network policy.
* AKS Standard default OS is Ubuntu (`aks/cluster-configuration`); Azure Linux 2.0 is retired (only `AzureLinux3` is offered here).
* Container Insights / Prometheus onboarding (`azure-monitor/containers/kubernetes-monitoring-enable`, updated 2026-12-01) and the Docker-Provider/prometheus-collector Bicep templates for the DCR/DCE/DCRA shapes and stream names.
* Prerequisite providers for monitoring: Microsoft.ContainerService, Microsoft.Insights, Microsoft.AlertsManagement, Microsoft.Monitor (+ Microsoft.Dashboard for Grafana).

## Design choices

* **OS: Ubuntu.** AKS Standard default; node auto-repair (reboot -> reimage -> redeploy) is identical on Azure Linux 3 (`osSku=AzureLinux3`).
* **OS disk: managed 64 GB.** `Standard_D2s_v7` has no local temp disk, so a 64 GiB ephemeral OS disk is not possible (verify the cache/temp size of your SKU before choosing `Ephemeral`).
* **Network: Azure CNI Overlay + Cilium.** The documented supported combination; `networkDataplane=azure` + `networkPolicy=azure|calico` is the alternative.
* **Identity:** user-assigned control-plane identity `id-aks-autorepair-demo`. The kubelet identity is the AKS-managed default (`<cluster>-agentpool` in the `MC_*` resource group) and receives `AcrPull`; a custom kubelet identity is deliberately not used (needs extra Managed Identity Operator permissions). Role assignment propagation can take a few minutes - an `ImagePullBackOff` right after deployment usually resolves itself.
* **Container Insights via the `omsagent` add-on with managed-identity auth (`useAADAuth`) + our own DCR/DCRA** so the streams, interval and ContainerLogV2 are controlled. The current Learn templates set `azureMonitorProfile.containerInsights` instead; that property is only in API versions without Bicep types in this toolchain, so the broadly supported add-on profile is used. DCR/DCRA resources are identical for both.
* **Control-plane diagnostics, cost-conscious:** `kube-audit-admin` (state-changing API calls only; shows actions of `aks-remediator`, cordon/drain, deletes) and `kube-controller-manager` (node lifecycle controller: NotReady, taints, eviction decisions). Not enabled: `kube-apiserver`, `kube-audit` (very high volume), `guard`, `cluster-autoscaler` (no autoscaler by default), CSI controllers. Add them via `diagnosticLogCategories`.
* **Alert rules** are created with `skipQueryValidation` because the tables only exist after the first record arrives.

## Cost-relevant options (estimates, list prices, verify with the Azure pricing calculator)

| Item | Approx. cost | Control |
|---|---|---|
| 3 x D2s_v7 (Linux) | ~US$0.13/h each, ~US$9.5/day for all three (~US$67 for 7 days) | `nodeCount`, `nodeVmSize` - the dominant cost; delete the resource group after the demo |
| Managed disks 3 x 64 GB | a few US$ per month | |
| Standard load balancer + public IP | ~US$0.6/day | |
| AKS Free tier / ACR Basic | US$0 / ~US$0.17/day | |
| Log Analytics ingestion | ~US$2.3/GB (first 5 GB/month per billing account free) | `logDailyQuotaGb`, `containerInsightsInterval`, `containerInsightsStreams`, `diagnosticLogCategories` |
| Managed Prometheus | ingestion priced per 10 M samples; for a 3-node cluster typically low single-digit US$ per month | `enablePrometheus` (default true; set false for the cheapest setup - the demo KQL does not need it) |
| Managed Grafana | billed per instance and active user | `enableGrafana` default false |
| Alerts | log alert rules ~US$1.5/month each at 5-10 min frequency | `enableAlertRules` |

The `ExpirationDate` tag is informational; nothing deletes the resources automatically.

## Autoscaler vs auto-repair

`enableAutoscaler` is off. Nodes marked with the taint `ToBeDeletedByClusterAutoscaler` are skipped by auto-repair, and
scale-in/out events would blur the failure timeline. If enabled, keep min = node count so a failed node is never simply "scaled away".

## Security notes

* Public API server by default for demo ease; set `authorizedIpRanges` to your egress IP(s) to restrict it. Private cluster was not chosen because the dashboard/port-forward workflow needs a reachable API server.
* `disableLocalAccounts=false` so `az aks get-credentials --admin` works as a fallback; with Entra + Azure RBAC enabled the normal path is `az aks get-credentials` + `kubelogin` and the operator needs *Azure Kubernetes Service RBAC Cluster Admin* (assigned when `operatorPrincipalId` is set). Set `disableLocalAccounts=true` to harden.
* ACR admin user and anonymous pull are disabled; AKS pulls with the kubelet identity.
* The deploying principal needs rights to create role assignments (Owner or User Access Administrator) when `operatorPrincipalId` is set, for the `AcrPull` assignment, or for Grafana.
* No secrets are stored in the templates.

## Known limitations / risks

* On 2026-12-15 the subscription showed `Microsoft.ContainerService`, `Microsoft.Compute`, `Microsoft.AlertsManagement`, `Microsoft.Dashboard`, `Microsoft.Kubernetes`, `Microsoft.KubernetesConfiguration` as **NotRegistered** (Network, Storage, ContainerRegistry, OperationalInsights, Insights, Monitor, ManagedIdentity, Authorization were registered). Register ContainerService, Compute and AlertsManagement before deploying. VM SKU / quota could not be checked read-only because Microsoft.Compute is unregistered - check vCPU quota (3 x 2 vCPU of DSv5) before deploying.
* The Bicep was compiled and linted but **not deployed or what-if'd**; property-level behaviour of API 2025-09-01 against the live service is untested.
* Node-level platform metric alerts (`node_cpu_usage_percentage`, `node_memory_working_set_percentage`) belong to a preview metric category and may not be available in every region.
* Kubernetes Normal events (NodeNotReady, NodeReady, NodeReboot*/Reimage*/Redeploy* Start/End) are only collected with the agent ConfigMap in `monitoring/agent-config/`.
* `AzureActivity` is empty unless `subscription-activity-log.bicep` is deployed (a resource-group template cannot create the export). The activity-log alert on VMSS reboot/reimage/redeploy works without it.
* Alert `alert-aks-autorepair-node-vm-operation` scopes the node resource group (`MC_*`), which exists only after the cluster is created (module ordering handles this).
* `what-if` cannot fully preview extension resources (DCRA, diagnostic settings) on a cluster that does not exist yet.
* Auto-repair is best-effort and not triggered by e.g. node shutdown (taint `node.cloudprovider.kubernetes.io/shutdown`); see `docs/DESIGN-CONTRACT.md` section 1.
