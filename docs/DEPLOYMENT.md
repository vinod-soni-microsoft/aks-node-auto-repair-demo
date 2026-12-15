# Deployment guide

## Prerequisites

| Tool | Notes |
|---|---|
| PowerShell 7+ (`pwsh`) | all scripts are cross-platform PowerShell (Windows, macOS, Linux) |
| Azure CLI 2.60+ | signed in interactively (`pwsh scripts/azure-login.ps1`); MFA is never automated |
| kubectl | `az aks install-cli` (also installs `kubelogin`; without it the script falls back to local admin credentials) |
| Node.js 20+, Python 3.11+ | local dev, tests |
| Docker | optional; images are built with `az acr build` by default (`-UseLocalDocker` as fallback) |
| Azure permissions | Owner (or Contributor + User Access Administrator) on the target subscription |
| Resource providers | ContainerService, Compute, AlertsManagement, Monitor, OperationalInsights, Insights, ContainerRegistry, Network, ManagedIdentity (Chaos / Dashboard only if used) |

Configuration lives in `.env` (copy from `.env.example`). The subscription is selected by **exact name** and its ID is resolved at runtime.

## Infrastructure

1. `pwsh scripts/validate-subscription.ps1` - checks subscription/tenant, RBAC, providers, regional SKU + quota, policy, resource-group state.
   Registering providers is a subscription-level (non-billable) change: `-RegisterProviders` after you approve it.
2. `pwsh scripts/estimate-cost.ps1` - estimate from the Azure Retail Prices API.
3. `pwsh scripts/preview-infra.ps1` - `az deployment sub what-if` on `infra/subscription.bicep` (creates the resource group + all resources). Nothing is created.
4. `pwsh scripts/deploy-infra.ps1` - type `DEPLOY`. The script refuses to touch an existing resource group that is not tagged `Project=AKSNodeAutoRepairDemo`.

Alternative regions (`eastus`, `centralus`): `-Location eastus` or `AZ_LOCATION` in `.env`; see `infra/parameters/`.

## Applications

1. `pwsh scripts/build-images.ps1` - builds `demo-app`, `loadgen`, `dashboard-web`, `backend` in ACR.
2. `pwsh scripts/deploy-k8s.ps1 [-EnableExperiments] [-EnableKubeletFault]` - namespaces, RBAC, tools, runner-token secret (generated, never committed), scenario A/B, Container Insights agent config (enables Normal-type events such as `NodeNotReady`/`NodeReboot*`).
3. `pwsh scripts/validate-deployment.ps1` - cluster, nodes, zones, deployments, PDB, dashboard API live overview.
4. `pwsh scripts/start-dashboard.ps1` - `kubectl port-forward`, no public exposure.

## Operating

* Traffic: `scripts/loadtest.ps1` or the dashboard Controls tab.
* Events: `scripts/observe-events.ps1`; KQL in `monitoring/kql` (run in the portal: *Log Analytics workspace `log-aks-autorepair-demo` > Logs*).
* Telemetry snapshot: `scripts/collect-telemetry.ps1`; report: `scripts/export-results.ps1`.
* Save money between sessions: `scripts/stop-cluster.ps1` (nodes stop billing compute; disks/ACR/LB/monitoring continue), `scripts/start-cluster.ps1`.

## Cleanup

`pwsh scripts/cleanup.ps1 -Preview` lists what would be deleted. `pwsh scripts/cleanup.ps1` verifies subscription, resource group name and
ownership tags, stops experiments (uncordon, remove chaos pods), asks you to type `DELETE rg-aks-autorepair-demo`, deletes only that
resource group (AKS removes its `MC_*` group), and verifies nothing tagged for the demo remains. Never deletes the subscription or other resources.
