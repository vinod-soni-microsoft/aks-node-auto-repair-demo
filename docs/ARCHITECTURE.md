# Architecture

## 1. Executive overview

**Problem.** Healthcare and other mission-critical SaaS platforms run on AKS. When a worker node fails, customers ask:
*What does Azure do automatically? How long does it take? Will my users notice?* The honest answer has layers:
Kubernetes reschedules pods, AKS may repair the node (best effort, minutes), and the application's own design decides
whether users notice anything.

**Solution.** A small AKS environment, a real application pair (single replica vs resilient), continuous traffic, and a
dashboard that correlates node state, `aks-auto-repair` events and request success on one timeline - in Live, Simulation
and Replay modes that are never mixed.

## 2. High-level architecture

```mermaid
flowchart LR
  presenter([Presenter]) -->|kubectl port-forward| web
  subgraph AKS[AKS cluster - Free tier, 3 nodes, zones 1-3]
    subgraph tools[ns aks-demo-tools]
      web[dashboard-web nginx] --> api[dashboard-api<br/>READ-ONLY identity]
      api -->|X-Runner-Token| runner[experiment-runner<br/>privileged, off by default]
      api --> lg[loadgen]
    end
    subgraph a[ns aks-demo-a]
      appA[demo-app x1<br/>Scenario A]
    end
    subgraph b[ns aks-demo-b]
      appB[demo-app x3 + PDB + spread<br/>Scenario B]
    end
    lg --> appA
    lg --> appB
    api -. get/list/watch .-> kapi[(Kubernetes API)]
    runner -. scoped write .-> kapi
    ar[AKS platform: aks-auto-repair] -. emits events .-> kapi
  end
  api --> store[(Event store JSONL + recordings)]
  AKS --> ci[Container Insights / Prometheus]
  ci --> law[(Log Analytics)]
  law --> alerts[Alerts + KQL + Workbook]
  acr[(ACR Basic)] --> AKS
```

## 3. Technical architecture

* **Dashboard-api** (`backend/app`): read-only collectors (nodes, pods, events, deployments, PDB, metrics.k8s.io), SSE stream
  (`/api/stream`), timeline/lifecycle derivation, JSONL event store, recordings + replay, report generator, deterministic
  simulation engine. Live mode returns `503 live_unavailable` rather than falling back to simulation.
* **Experiment-runner** (`backend/runner`): separate Deployment and ServiceAccount; disabled unless `EXPERIMENTS_ENABLED=true`;
  token-protected; all safety checks, watchdog, rollback, audit log. The dashboard identity can never write.
* **Load generator**: asyncio client hitting both Services through ClusterIP, per-second buckets, real latency percentiles.
* **Sample app**: reports `pod`, `node`, `zone`, `version`, timestamp, request id, health.
* **Frontend**: eight views (Overview, Topology, Lifecycle, Events, Performance, Compare, Controls, Learn).

## 4. Azure resource inventory (resource group `rg-aks-autorepair-demo`, region East US 2)

| Resource | Notes |
|---|---|
| AKS `aks-autorepair-demo` | Free tier, 3 x `Standard_D2s_v7`, zones 1/2/3, Azure CNI Overlay + Cilium, OIDC + workload identity, Entra/Azure RBAC |
| User-assigned identity `id-aks-autorepair-demo` | control plane |
| ACR (Basic) | AcrPull to the kubelet identity only; admin user disabled |
| Log Analytics `log-aks-autorepair-demo` | 30 days, 2 GB/day cap |
| Azure Monitor workspace + DCR/DCE | Managed Prometheus (optional, default on) |
| Container Insights DCR | ContainerLogV2, KubeEvents, KubePodInventory, KubeNodeInventory, InsightsMetrics, Perf |
| Action group + 10 alert rules | see [monitoring/README.md](../monitoring/README.md) |
| AKS-managed `MC_*` resource group | VMSS, LB, public IP, disks - managed by AKS; **never edited manually** |

Tags on everything: `Project`, `Environment`, `Owner`, `Purpose`, `CostCenter`, `ExpirationDate` (+7 days).

## 5. Node auto-repair lifecycle (documented default behaviour)

```mermaid
stateDiagram-v2
  [*] --> Healthy
  Healthy --> Unhealthy: node NotReady / no status
  Unhealthy --> Detected: NotReady on consecutive checks within 10 min<br/>(or no status for 10 min)
  Detected --> DetectionPeriod: must stay unhealthy >= 5 min
  DetectionPeriod --> Reboot: NodeRebootStart
  Reboot --> Recovered: node Ready
  Reboot --> Reimage: still unhealthy (NodeReimageStart)
  Reimage --> Recovered
  Reimage --> Redeploy: still unhealthy, Linux (NodeRedeployStart)
  Redeploy --> Recovered
  Redeploy --> Retry: still unhealthy (max 3 sequences, up to ~1 hour)
  Retry --> Reboot
  Retry --> Manual: still unhealthy after retries
  Recovered --> Healthy
  Manual --> [*]: manual investigation / Microsoft Support
```

Not every stage always occurs: if the node recovers after the reboot, reimage and redeploy are skipped. Repair is best effort and
may not occur at all (e.g. shutdown taint, `ToBeDeletedByClusterAutoscaler`, upgrade annotations, status-reporting network error,
node never registered). Source: [Microsoft Learn](https://learn.microsoft.com/azure/aks/node-auto-repair).

## 6. Incident timeline and recovery sequence (what the dashboard correlates)

```mermaid
sequenceDiagram
  participant N as Node
  participant K as Kubernetes control plane
  participant AR as AKS auto-repair
  participant S as Scenario B pods
  participant LG as loadgen
  N->>K: stops reporting (kubelet down)
  K->>K: node-controller marks NotReady (~40 s), taints unreachable
  K->>S: pods evicted after tolerationSeconds (B: 30 s, A: 300 s default)
  S->>K: replacements scheduled on healthy nodes
  LG->>S: requests keep succeeding via remaining replicas (B)
  LG--xS: Scenario A: errors until its single pod is rescheduled
  AR->>K: (after sustained NotReady) NodeRebootStart ... NodeRebootEnd
  AR->>K: only if needed: NodeReimageStart/End, NodeRedeployStart/End
  N->>K: Ready again (NodeReady)
```

The dashboard keeps four things apart: **application recovery** (pod self-healing/rescheduling), **Kubernetes node lifecycle**
(NotReady, taints, eviction), **Azure infrastructure recovery** (VM operations) and **native AKS node auto-repair**
(`aks-auto-repair` events only).

## 7. Application resiliency features (Scenario B)

3 replicas, topology spread (hostname hard, zone soft), preferred anti-affinity, PDB `minAvailable: 2`, startup/readiness/liveness probes,
requests/limits, `maxUnavailable: 0` rolling updates, graceful termination (preStop + SIGTERM drain), explicit short
not-ready/unreachable tolerations, restricted Pod Security. **PDBs protect against applicable *voluntary* disruptions
(drains, upgrades via Eviction API). They do not guarantee availability during *involuntary* failures such as a node crash.**

## 8. Data stores

* Live events: Kubernetes API (retained ~1 h by the API server) -> dashboard-api JSONL store (`EVENT_STORE_DIR`; `emptyDir` in
  the cluster, i.e. lost if the pod is replaced - export or **record** an experiment to keep it) -> Log Analytics (`KubeEvents`, persistent).
* Recordings: JSON in `reports/recordings` (seed recording is a labelled simulation).
