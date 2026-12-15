# Design Contract (shared by all components)

This file is the single source of truth for names, ports, namespaces, API shapes and
honesty rules. Every component (infra, backend, frontend, k8s, sample-app, load-testing,
chaos, monitoring, scripts) MUST follow it.

## 1. Honesty rules (non-negotiable)

* Every data item returned by the backend carries `source`: one of `live`, `simulation`, `replay`.
* The UI shows a persistent banner for the active mode and never mixes sources in a chart.
* Simulation never writes to Azure/Kubernetes and never emits events labelled as coming from
  `aks-auto-repair`. Simulated events use `source: "simulation"` and reporting component
  `simulator` (UI renders them with a "SIMULATED" badge).
* Availability = successful requests / total requests in the window, computed from real counters.
  If there are no requests, availability is `null` (UI shows "n/a"), never 100 %.
* Timing for AKS auto-repair is described as documented/best-effort, never an SLA.
* Documented behaviour (Microsoft Learn, node-auto-repair, verified Dec 2026):
  * Unhealthy = `NotReady` on consecutive checks within a 10-minute window, or no status for 10 min.
  * If unhealthy for at least 5 minutes, AKS: reboot -> (still unhealthy) reimage -> (still unhealthy,
    Linux) redeploy. Sequence retried up to 3 times; whole process can take up to ~1 hour.
  * Best effort. Not performed e.g. when node has taint `node.cloudprovider.kubernetes.io/shutdown`
    or `ToBeDeletedByClusterAutoscaler`, during upgrade with scale-down-disabled annotations,
    network error prevents status reporting, node never registered.
  * Events come from source `aks-auto-repair`: NodeRebootStart/End/Error, NodeReimageStart/End/Error,
    NodeRedeployStart/End/Error. Actions are performed by user `aks-remediator`.
  * Configuring repair actions via `remediator-config` ConfigMap in `kube-system` is PREVIEW.

## 2. Azure / cluster names

| Item | Value |
|---|---|
| Subscription name | `ME-MngEnvMCAP198341-vinodsoni-1` (id resolved at runtime, never hard-coded in customer docs) |
| Resource group | `rg-aks-autorepair-demo` (region `eastus2`) |
| AKS | `aks-autorepair-demo`, Free tier, 3 x `Standard_D2s_v7` (the contract's preferred `Standard_D2s_v5` is not offered in eastus2 for this subscription - verified 2026-12-15 - so the equivalent 2 vCPU/8 GiB v7 SKU is used), zones 1,2,3, Azure CNI Overlay, workload identity + OIDC issuer, managed identity |
| ACR | Basic, name `acrakshdemo<uniqueString(rg.id)>` (<=50 chars, alnum) |
| Log Analytics | `log-aks-autorepair-demo` (PerGB2018, 30 days) |
| Tags | `Project=AKSNodeAutoRepairDemo`, `Environment=Demo`, `Owner=VinodSoni`, `Purpose=CustomerDemonstration`, `CostCenter=MCAPS`, `ExpirationDate=<deploy date + 7d, yyyy-MM-dd>` |

## 3. Kubernetes layout

| Namespace | Contents |
|---|---|
| `aks-demo-a` | Scenario A, deployment `demo-app` (1 replica, no PDB, no spread), Service `demo-app` (80 -> 8080) |
| `aks-demo-b` | Scenario B, deployment `demo-app` (3 replicas, topology spread on `topology.kubernetes.io/zone` and `kubernetes.io/hostname`, PDB `minAvailable: 2`, startup/readiness/liveness probes, preStop + terminationGracePeriodSeconds), Service `demo-app` (80 -> 8080) |
| `aks-demo-tools` | `loadgen` (Deployment, 1 replica, Service port 8080 for `/stats`), `dashboard-api` (read-only backend, port 8000), `dashboard-web` (nginx static frontend, port 8080), `experiment-runner` (privileged, port 8001, ClusterIP only) |

Labels on everything we own: `app.kubernetes.io/part-of=aks-node-auto-repair-demo`.
Sample app pods label: `app=demo-app`, `scenario=a|b`.

Service accounts / RBAC:
* `dashboard-api` SA: ClusterRole read-only: get/list/watch on `nodes`, `pods`, `events`, `namespaces`, `deployments`/`replicasets` (apps), `poddisruptionbudgets` (policy), `configmaps` only in `kube-system` for `remediator-config` get. NOTHING else. No secrets.
* `experiment-runner` SA: separate identity. Pods: delete in `aks-demo-a`/`aks-demo-b` only; deployments scale/patch in those namespaces and `aks-demo-tools/loadgen`; nodes: get/list/patch (cordon) + `pods/eviction` create (drain) limited by backend-side checks; for the optional experimental kubelet fault: create pods in a dedicated namespace `aks-demo-chaos` (privileged PSA label on that namespace only), delete pods there.
* `loadgen` SA: no API permissions (automount disabled).
* Dashboard is never exposed publicly: Service type ClusterIP, accessed via `kubectl port-forward svc/dashboard-web 8080:8080 -n aks-demo-tools`.

## 4. Sample app (`sample-app/`, Python, port 8080)

`GET /` -> JSON `{ "pod": ..., "node": ..., "zone": ..., "version": ..., "timestamp": ISO8601, "requestId": uuid, "health": "healthy", "scenario": "a|b" }`
`GET /healthz` (liveness), `GET /readyz` (readiness), `GET /startupz` (startup). Env: `POD_NAME`, `NODE_NAME`, `NODE_ZONE` (via downward API/ node label lookup is not allowed; zone comes from env `NODE_ZONE` which may be empty), `APP_VERSION`, `SCENARIO`. Graceful SIGTERM handling (stop accepting, drain, exit).
Image: `<acr>.azurecr.io/demo-app:<tag>`; non-root; no secrets.

## 5. Load generator (`load-testing/`, Python asyncio/aiohttp, port 8080)

* Continuously calls both targets: `http://demo-app.aks-demo-a.svc.cluster.local/` and `http://demo-app.aks-demo-b.svc.cluster.local/` at configurable RPS (env `RPS`, default 5 per target), timeout 2 s.
* Controls: `POST /control/start`, `POST /control/stop`, `POST /control/config {rps, timeoutSeconds}`.
* `GET /stats?window=300` -> for each target `a`/`b`:
```json
{
  "running": true, "rps": 5, "timeoutSeconds": 2, "startedAt": "...", "generatedAt": "...",
  "targets": {
    "a": {
      "total": 0, "success": 0, "failed": 0, "availabilityPct": null,
      "avgLatencyMs": null, "p95LatencyMs": null,
      "statusCodes": {"200": 0, "503": 0, "timeout": 0, "error": 0},
      "podsSeen": {"pod-name": {"node": "...", "count": 0}},
      "series": [ {"t": "ISO8601 second bucket", "total": 0, "success": 0, "failed": 0, "avgLatencyMs": null, "p95LatencyMs": null} ]
    },
    "b": { ... }
  }
}
```
Series is per-second buckets (ring buffer up to 1 h). Window filters aggregates. Also writes JSONL request log summary optional. `GET /healthz`.

## 6. Backend API (`backend/`, FastAPI, prefix `/api`)

Two apps, separated identities:
* `app.main:app` — **dashboard-api** (read-only Kubernetes identity; NO write verbs ever). Port 8000.
* `runner.main:app` — **experiment-runner** (privileged). Port 8001. Disabled unless `EXPERIMENTS_ENABLED=true`. Requires header `X-Runner-Token` equal to env `RUNNER_TOKEN` (constant-time compare). Dashboard-api proxies `/api/experiments/*`, `/api/workloads/*`, `/api/traffic/*` (live mode) to it. If runner unreachable/disabled -> HTTP 503 `{ "detail": "experiments_disabled" }` and UI shows "read-only".

Mode is selected per request: query `mode=live|simulation` (default `simulation`). Live mode requires a working kube client; otherwise 503 `{ "detail": "live_unavailable", "reason": "..." }` (never silently falls back to simulation).

### Read endpoints (dashboard-api)
| Method/Path | Notes |
|---|---|
| `GET /api/health` | `{status, version}` |
| `GET /api/config` | `{ liveAvailable, liveReason, experimentsEnabled, readOnly, cluster: {subscriptionName, resourceGroup, clusterName, region}, version }` (cluster values from env `CLUSTER_SUBSCRIPTION_NAME`, `CLUSTER_RESOURCE_GROUP`, `CLUSTER_NAME`, `CLUSTER_REGION`; customer exports mask subscription) |
| `GET /api/overview?mode=` | see Overview |
| `GET /api/nodes?mode=` | list of Node |
| `GET /api/pods?mode=&namespace=` | list of Pod |
| `GET /api/events?mode=&limit=&reason=&node=&q=&severity=` | list of Event, newest first |
| `GET /api/events/export?mode=&format=json\|csv` | file download |
| `GET /api/metrics?mode=&window=300` | loadgen stats shape from section 5 + `replicas` series |
| `GET /api/timeline?mode=&window=1800` | merged, time-ordered markers for node transitions, repair events, availability dips, recovery |
| `GET /api/stream?mode=` | Server-Sent Events. Every 2 s event `snapshot` with `{overview,nodes,pods,events(last 50),metrics,timeline}`; heartbeat comment every 15 s. |
| `GET /api/lifecycle?mode=` | `{ stages:[{id,label,status:"not_observed|observed|in_progress|skipped",observedAt,evidence}], documented: true }` Only `observed`/`in_progress` when backed by actual `aks-auto-repair` events (live/replay) or labelled simulation. |
| `GET /api/recordings` , `GET /api/recordings/{id}` , `POST /api/recordings` | JSON files under `reports/recordings/` (events+nodes+metrics+timeline, `capturedFrom: live|simulation`). Pre-seeded example recording MUST be labelled with its true origin. |
| `POST /api/report` body `{mode, recordingId?, format: "html"\|"json"\|"md"}` | returns download; report labels each section live/replay/simulation |
| Simulation: `GET /api/simulation/state`, `POST /api/simulation/scenario {scenario}`, `POST /api/simulation/reset` | scenarios: `normal`, `pod_failure`, `cordon_drain`, `node_failure`, `auto_repair_success`, `auto_repair_failure` (simulated unsuccessful repair needing manual intervention). Deterministic given seed. |
| Replay: `POST /api/replay/start {recordingId, speed}`, `POST /api/replay/stop`, `GET /api/replay/state` | `mode=replay` accepted on read endpoints while a replay is active; `source: "replay"` |

### Schemas
```ts
type Source = "live" | "simulation" | "replay";
type NodeStatus = "Ready" | "NotReady" | "Repairing" | "Recovered" | "Unknown";
interface Node { name, zone, vmSku, status: NodeStatus, kubeletVersion, cpuPct: number|null, memPct: number|null,
  podCount, appReplicas: {a:number,b:number}, readyTransitionTime: string|null,
  unschedulable: boolean, taints: string[], activeRepair: { action: "reboot"|"reimage"|"redeploy", startedAt }|null,
  source: Source }
interface Pod { name, namespace, scenario: "a"|"b"|"tools"|"system", node, phase, ready: boolean, restarts: number, startedAt, source: Source }
interface Event { id, timestamp, node: string|null, object: string, namespace, reason, message, type: "Normal"|"Warning",
  severity: "info"|"warning"|"error", component: string /* e.g. aks-auto-repair, kubelet, node-controller, default-scheduler, simulator */,
  category: "auto-repair"|"node"|"pod"|"scheduling"|"eviction"|"container"|"other", isAksAutoRepair: boolean, source: Source }
interface Overview { subscriptionName, resourceGroup, clusterName, region, kubernetesVersion,
  totalNodes, readyNodes, notReadyNodes, repairingNodes, activeRepair: boolean, totalPods,
  replicas: { a:{desired,available}, b:{desired,available} },
  availability: { a: number|null, b: number|null }, // pct over window
  http: { successRatePct: number|null, failureRatePct: number|null, avgLatencyMs: number|null, p95LatencyMs: number|null, windowSeconds },
  refreshedAt, mode: "live"|"simulation"|"replay", source: Source }
```
Event categories/reasons the live collector must recognise: NodeNotReady, NodeReady, NodeRebootStart/End/Error, NodeReimageStart/End/Error, NodeRedeployStart/End/Error, Evicted/TaintManagerEviction/EvictionThresholdMet, Killing, Scheduled, FailedScheduling, BackOff, Pulled/Created/Started, Unhealthy (probe failures). `isAksAutoRepair` is true ONLY when `reportingComponent`/`source.component` == `aks-auto-repair`.
Events are persisted (append-only JSONL, de-duplicated by uid+count) in `reports/events/<yyyy-mm-dd>.jsonl` (path from `EVENT_STORE_DIR`).

### Privileged endpoints (experiment-runner; proxied by dashboard-api)
| Path | Notes |
|---|---|
| `POST /api/experiments/preflight {scenario, targetNode}` -> `{preflightId, ok, checks:[{id,label,ok,detail}], expiresAt}` | |
| `POST /api/experiments/start {scenario, targetNode, preflightId, confirmation}` | `confirmation` must equal `I CONFIRM <clusterName> <targetNode>` (exact). |
| `POST /api/experiments/stop` | emergency stop + rollback (uncordon, restore replicas, restart kubelet via recovery pod, delete chaos pods). Always allowed, idempotent. |
| `GET /api/experiments/current` | state, phase log, deadline, rollback status |
| `POST /api/workloads/{a\|b}/deploy`, `DELETE /api/workloads/{a\|b}` | applies manifests from the baked-in `kubernetes/workloads/` copies only |
| `POST /api/traffic/start`, `POST /api/traffic/stop` | proxy to loadgen control |
Live experiment scenarios: `pod_failure`, `cordon_drain`, `node_kubelet_stop` (EXPERIMENTAL, additionally requires env `ENABLE_EXPERIMENTAL_KUBELET_FAULT=true`; produces a real NotReady and is the only candidate that may trigger native auto-repair), `chaos_vmss_shutdown` (Chaos Studio, documented but *likely excluded* from native auto-repair because of the shutdown taint -> preflight returns a warning check).
Safety checks (all must pass): kube context cluster == expected `CLUSTER_NAME`; node exists in cluster and its `providerID` resource group (MC_*) belongs to expected cluster; subscription id == `EXPECTED_SUBSCRIPTION_ID`; exactly ONE target node; no other experiment running; >= 3 Ready nodes before start; scenario-B `available == desired` and PDB allows; target node hosts no `aks-demo-tools` pod (dashboard/loadgen) - otherwise abort; target node not already cordoned/NotReady; max duration `EXPERIMENT_MAX_MINUTES` (default 90 for kubelet fault, 15 others) enforced by a watchdog that triggers rollback; confirmation phrase.
Never create Kubernetes Events pretending to be from AKS. Never use shutdown/pod delete/drain as proof of native auto-repair: `isAksAutoRepair` events only.

## 7. Frontend (`frontend/`, React + TS + Vite + Tailwind + Recharts)

* Served by nginx on 8080 in cluster (proxy `/api` -> `dashboard-api:8000`, SSE-safe: `proxy_buffering off`); Vite dev server proxies `/api` to `http://localhost:8000`.
* `data-testid` attributes required for Playwright (see section 9).
* Views (tabs/routes): Overview, Topology, Auto-Repair Lifecycle, Events, Performance, Compare (A vs B), Demo Controls, Learn.
* Light/dark theme toggle persisted in localStorage, `data-theme` / `class="dark"` on `<html>`.
* Mode switch (`Live AKS` / `Simulation` / `Replay`) with persistent colored banner: live = blue "LIVE – real Azure/Kubernetes telemetry"; simulation = amber "SIMULATION – educational, not real AKS behaviour"; replay = purple "REPLAY – previously captured events".
* Node status colours: Ready green, NotReady red, Repairing orange, Recovered blue, Unknown gray.

## 8. Ports & local dev

| Component | Port |
|---|---|
| dashboard-api | 8000 |
| experiment-runner | 8001 |
| frontend dev | 5173 |
| loadgen | 8080 (in cluster) / 8090 local |
| sample-app | 8080 |

Env vars live in `.env.example`; real `.env`, kubeconfig, tokens are git-ignored.

## 9. Playwright `data-testid` contract

`mode-switch`, `mode-live`, `mode-simulation`, `mode-replay`, `mode-banner`, `theme-toggle`,
`nav-overview`, `nav-topology`, `nav-lifecycle`, `nav-events`, `nav-performance`, `nav-compare`, `nav-controls`, `nav-learn`,
`kpi-total-nodes`, `kpi-healthy-nodes`, `kpi-notready-nodes`, `kpi-availability`, `kpi-success-rate`, `kpi-p95`, `kpi-last-refresh`,
`node-card-<nodeName>`, `node-status-<nodeName>`, `lifecycle-stage-<id>` (ids: healthy, unhealthy, detected, detection_period, reboot, reimage, redeploy, retry, recovered_or_manual),
`events-table`, `events-search`, `events-filter-reason`, `events-export`,
`chart-availability`, `chart-rps`, `chart-latency`, `chart-replicas`, `chart-timeline`,
`ctl-start-traffic`, `ctl-stop-traffic`, `ctl-deploy-a`, `ctl-deploy-b`, `ctl-sim-pod-failure`, `ctl-sim-node-failure`, `ctl-live-experiment`, `ctl-observe-repair`, `ctl-compare`, `ctl-reset`, `ctl-stop-experiment`, `ctl-export-report`, `ctl-replay`,
`confirm-dialog`, `confirm-input`, `confirm-submit`, `confirm-cancel`, `safety-checks`, `readonly-notice`.
