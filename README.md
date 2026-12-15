# AKS Node Auto-Repair and Application Resiliency Demo

A repeatable, enterprise-ready demonstration of how **AKS Node Auto-Repair**, **Kubernetes self-healing** and **application
resiliency patterns** behave when infrastructure fails - with a real-time dashboard that clearly separates
**Live AKS telemetry**, **Simulation** and **Replay** of captured events.

> **Honesty by design.** Every datum is labelled `live`, `simulation` or `replay`. Simulation never modifies Azure and never
> emits events that look like they came from the AKS platform. Availability is computed only from real request counters.
> AKS node auto-repair is *best effort*; documented timings are not an SLA.

| | |
|---|---|
| Dashboard | React + TypeScript + Vite + Tailwind + Recharts (`frontend/`) |
| Backend | Python FastAPI; read-only `dashboard-api` + separate privileged `experiment-runner` (`backend/`) |
| Workloads | Scenario A (single replica) vs Scenario B (resilient) (`sample-app/`, `kubernetes/`) |
| Traffic | Continuous HTTP load generator (`load-testing/`) |
| Infra | Bicep: AKS (Free tier, 3 x D2s_v7, zones 1-3, CNI Overlay), ACR Basic, Log Analytics, Container Insights, Managed Prometheus (`infra/`) |
| Observability | KQL queries, alerts, workbook (`monitoring/`) |
| Failure injection | Safety-gated experiments + Chaos Studio notes (`chaos/`) |
| Tests | Unit, integration, security, Playwright E2E (`tests/`) |

## Quick start - simulation (no Azure needed)

```powershell
pwsh scripts/setup-dev.ps1          # one time: backend venv + npm packages
pwsh scripts/start-simulation.ps1   # backend :8000 + dashboard :5173
```

Open <http://localhost:5173>, pick **Simulation**, go to **Demo Controls** and run *Simulate node failure*.

## Deploy to Azure (billable; asks for approval at each billable step)

```powershell
pwsh scripts/check-prereqs.ps1
pwsh scripts/azure-login.ps1                       # interactive sign-in only
pwsh scripts/validate-subscription.ps1             # RBAC, providers, quota, policy, RG state (read-only)
pwsh scripts/validate-subscription.ps1 -RegisterProviders   # only after you approve provider registration
pwsh scripts/estimate-cost.ps1
pwsh scripts/preview-infra.ps1                     # what-if, creates nothing
pwsh scripts/deploy-infra.ps1                      # type DEPLOY to confirm
pwsh scripts/build-images.ps1
pwsh scripts/deploy-k8s.ps1 -EnableExperiments     # experiments stay OFF unless you pass this
pwsh scripts/validate-deployment.ps1
pwsh scripts/start-dashboard.ps1                   # kubectl port-forward -> http://localhost:8080
```

or all at once: `pwsh scripts/deploy-all.ps1 -RegisterProviders -EnableExperiments`.
Details: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Demo, stop, clean up

| Goal | Command |
|---|---|
| Start/stop traffic | `pwsh scripts/loadtest.ps1 -Action start -Rps 10` / `-Action stop` |
| Watch AKS events | `pwsh scripts/observe-events.ps1` |
| Approved live experiment | dashboard **Demo Controls** (typed confirmation) or `pwsh scripts/run-experiment.ps1 ... -Execute` |
| Export report | dashboard **Export report** or `pwsh scripts/export-results.ps1 -Mode live -Format html` |
| Stop cluster (saves VM compute) | `pwsh scripts/stop-cluster.ps1` / `pwsh scripts/start-cluster.ps1` |
| Preview cleanup | `pwsh scripts/cleanup.ps1 -Preview` |
| **Delete everything** | `pwsh scripts/cleanup.ps1` (type `DELETE rg-aks-autorepair-demo`) |

VS Code: open `aks-node-auto-repair-demo.code-workspace`; all of the above are tasks (*Terminal > Run Task*) and
debug configurations exist for backend and frontend.

## Documentation

* [Architecture](docs/ARCHITECTURE.md) - diagrams, resource inventory, lifecycle, incident timeline
* [Deployment guide](docs/DEPLOYMENT.md)
* [Failure-injection safety](docs/FAILURE-INJECTION-SAFETY.md)
* [Security and RBAC](docs/SECURITY-RBAC.md), [SECURITY.md](SECURITY.md)
* [Cost](docs/COST.md), [Monitoring](monitoring/README.md), [Troubleshooting](docs/TROUBLESHOOTING.md)
* [Known limitations](docs/KNOWN-LIMITATIONS.md), [Implementation status](docs/IMPLEMENTATION-STATUS.md)
* **Customer-facing:** [Demonstration guide](docs/DEMO-GUIDE.md)
* [CI/CD with OIDC](docs/CI-CD-OIDC.md), [Microsoft references](docs/REFERENCES.md)
* [Design contract](docs/DESIGN-CONTRACT.md)

Prerequisites: PowerShell 7+, Azure CLI, kubectl, Node.js 20+, Python 3.11+ (Docker optional: images build with `az acr build`).
