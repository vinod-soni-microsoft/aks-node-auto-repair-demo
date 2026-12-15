# Kubernetes manifests

Plain YAML + Kustomize (`kubectl kustomize` is enough, no extra tooling). Nothing here is applied automatically and no
cluster is required to validate it (`python kubernetes/validate.py`).

## Layout

| Path | Content |
|---|---|
| `namespaces.yaml` | `aks-demo-a`, `aks-demo-b`, `aks-demo-tools` (Pod Security Admission **restricted**, enforce/audit/warn) and `aks-demo-chaos` (**privileged**, the only one; empty by default, ResourceQuota max 3 pods) |
| `workloads/scenario-a/` | `demo-app` Deployment (1 replica, basic) + Service `demo-app` 80 -> 8080 |
| `workloads/scenario-b/` | `demo-app` Deployment (3 replicas, resilient) + Service + PodDisruptionBudget |
| `tools/` | `loadgen`, `dashboard-api`, `dashboard-web`, `experiment-runner` (ServiceAccount + Deployment + ClusterIP Service each) and ConfigMap `demo-config` |
| `rbac/` | read-only ClusterRole for `dashboard-api`; separate least-privilege roles for `experiment-runner`; nothing for `loadgen`/`dashboard-web` |
| `network-policies/` | OPTIONAL default-deny + allows (also reachable as `optional-network-policies/`) |
| `kustomization.yaml` | base = namespaces + rbac + tools. Workloads and network policies are separate on purpose |
| `validate.py` | offline sanity checks of all of the above |

Labels: everything carries `app.kubernetes.io/part-of=aks-node-auto-repair-demo`; sample pods are `app=demo-app`, `scenario=a|b`.

## Image placeholders (documented choice: plain substitution)

Image fields are `__ACR__/<name>:__TAG__` where `__ACR__` is the **ACR login server** (e.g. `acrakshdemoxxxx.azurecr.io`).
Scripts replace the two tokens as text; no `images:` transformer / `kustomize edit set image` is configured (the same raw YAML
is baked into the experiment-runner image, which also does plain substitution).

Images: `demo-app` (sample-app), `loadgen` (load-testing), `dashboard-web` (frontend), and `backend` - one image containing both
FastAPI apps; the container args select `app.main:app` (dashboard-api) or `runner.main:app` (experiment-runner).

```powershell
$acr = 'acrakshdemoxxxx.azurecr.io'; $tag = 'latest'
function Apply($path) { kubectl kustomize $path | ForEach-Object { $_ -replace '__ACR__', $acr -replace '__TAG__', $tag } | kubectl apply -f - }
Apply kubernetes                    # namespaces, RBAC, tools
Apply kubernetes/workloads          # scenario A + B   (or kubernetes/workloads/scenario-a | scenario-b)
Apply kubernetes/optional-network-policies   # optional, see below
```

Always check `kubectl config current-context` first; these manifests must only go to the demo cluster.

## `runner-token` Secret (NOT committed)

`dashboard-api` and `experiment-runner` read `RUNNER_TOKEN` from Secret `runner-token`, key `token` (`optional: true`, so without it the
dashboard simply stays read-only). The Secret is generated at deploy time (scripts do this); manual equivalent:

```powershell
$b = [byte[]]::new(32); [Security.Cryptography.RandomNumberGenerator]::Fill($b)
$token = [Convert]::ToBase64String($b)
kubectl create secret generic runner-token -n aks-demo-tools --from-literal=token=$token --dry-run=client -o yaml | kubectl apply -f -
kubectl rollout restart deployment/dashboard-api deployment/experiment-runner -n aks-demo-tools
```

No ServiceAccount in this repo can read Secrets (the kubelet injects the value as an env var).

Enable experiments (off by default) and set the subscription id the runner must match (`EXPECTED_SUBSCRIPTION_ID` is empty in git):

```powershell
kubectl patch configmap demo-config -n aks-demo-tools --type merge -p '{"data":{"EXPERIMENTS_ENABLED":"true","EXPECTED_SUBSCRIPTION_ID":"<guid>"}}'
kubectl rollout restart deployment/experiment-runner deployment/dashboard-api -n aks-demo-tools
```

`loadgen` starts **idle** (`AUTOSTART=false`; deviation from the loadgen default) so the stats window is not filled with failures before
the scenarios exist; start traffic via the dashboard or `POST /control/start`. Access the dashboard only via
`kubectl port-forward svc/dashboard-web 8080:8080 -n aks-demo-tools` (all Services are ClusterIP).

## Scenario A vs B

| Feature | A (`aks-demo-a`) | B (`aks-demo-b`) |
|---|---|---|
| Replicas | 1 | 3 |
| Probes | readiness + liveness | startup + readiness + liveness (tuned) |
| Topology spread | none | zone `ScheduleAnyway` + hostname `DoNotSchedule` (maxSkew 1, `nodeTaintsPolicy: Honor`, `matchLabelKeys: pod-template-hash`) |
| Pod anti-affinity | none | preferred, hostname |
| PodDisruptionBudget | none | `minAvailable: 2` |
| Rollout | default 25 % / 25 % | `maxUnavailable: 0`, `maxSurge: 1` |
| Graceful shutdown | default | `preStop: sleep 5`, `terminationGracePeriodSeconds: 30`, app drains 3 s after SIGTERM |
| Node-failure eviction | default tolerations (300 s) | explicit `tolerationSeconds: 30` for `node.kubernetes.io/not-ready` and `unreachable` |
| Resources | 50m/64Mi req, 200m/128Mi limit | same |
| Security | restricted PSA compliant: non-root uid 10001, seccomp RuntimeDefault, read-only root FS, no capabilities, no service-account token | same |

Why these choices for B: the hostname constraint is hard so replicas never pile onto one node while others are free; the zone
constraint is soft so a lost zone/node never leaves a replacement Pending. With the default `nodeTaintsPolicy: Ignore` a dead node would
count as an empty domain and the hard hostname constraint could block rescheduling on the survivors, hence `Honor` (a Kubernetes feature
that is beta/enabled by default in current AKS versions; on older versions the field is dropped and that edge case returns).

The 30 s toleration only shortens the time until pods on an already-tainted node are evicted. Detection is unchanged (the node controller
still waits the node-monitor grace period, ~40 s, before tainting) and it has **nothing to do with AKS node auto-repair**, which acts at the
VM level after the node has been unhealthy for minutes.

### PodDisruptionBudgets do NOT protect against node failures

A PDB only limits **voluntary** disruptions that go through the Eviction API: `kubectl drain`, node upgrades/image upgrades, cluster-autoscaler
scale-down, and similar. It does **not** protect against **involuntary** disruptions - a crashed or powered-off VM, a stopped kubelet, a kernel
panic, a hardware/host failure or zone outage. In those cases pods disappear regardless of the PDB, and what keeps the service available is
replica count, spread across nodes/zones, readiness probes and fast rescheduling. This is exactly what the A-vs-B comparison shows, and also
why auto-repair and PDBs are complementary rather than substitutes (AKS recommends PDBs so that repair/maintenance actions behave well).

## RBAC summary (`rbac/`)

* `dashboard-api` - ClusterRole `aks-demo-dashboard-api-readonly`: `get/list/watch` on nodes, pods, events (core + `events.k8s.io`), namespaces,
  deployments, replicasets, poddisruptionbudgets; plus a Role in `kube-system` that can `get` only the ConfigMap `remediator-config`. No Secrets, no write verbs.
* `experiment-runner` - ClusterRole `aks-demo-experiment-runner-nodes` (nodes get/list/watch/**patch** for cordon); Roles in `aks-demo-a`/`aks-demo-b`
  (delete pods, **create pods/eviction**, manage deployments/scale/services/PDBs of the sample workload); Role in `aks-demo-tools` (read pods/deployments, write only the
  deployment named `loadgen`); Role in `aks-demo-chaos` (create/delete pods for the optional kubelet fault). Deviation from "ClusterRole for pods/eviction":
  eviction is namespaced, so it is granted only in the two demo namespaces; the runner therefore cannot evict system pods and drains are demo-pod-only.
* `loadgen`, `dashboard-web` - no bindings, token not mounted. `validate.py` fails if any role grants `secrets` or wildcards.

## Optional NetworkPolicies

`network-policies/` = default-deny (ingress + egress) in `aks-demo-tools` with the required allows (web -> api -> loadgen/runner/kube-API,
loadgen -> demo apps, DNS) and ingress-from-loadgen in the two app namespaces. They are **enforced only if the cluster runs a network policy
engine**: with Azure CNI Overlay that must be chosen at cluster creation (`--network-policy cilium` with the Cilium dataplane, or `--network-policy azure`).
Otherwise the objects are accepted but ignored. They are therefore a separate kustomization (`optional-network-policies/`), not part of the base. Egress to the
API server is `tcp/443` to any address (a standard NetworkPolicy cannot select the API server entity).

## Validation

* `python kubernetes/validate.py` - renders every kustomization with `kubectl kustomize` (client-side) and asserts: probes, PDB, spread constraints,
  tolerations, securityContext, resources, PSA labels, label/selector consistency, RBAC rules (no secrets, no wildcards, read-only dashboard role,
  loadgen write limited to its deployment), no committed Secret, NetworkPolicies kept out of the base. 284 checks pass.
* `kubectl apply --dry-run=client` was **not** used: it can trigger API discovery against whatever context is active, and the only reachable
  context on the authoring machine was not the demo cluster.
* Assumptions to confirm when the backend/frontend images exist: backend image `WORKDIR=/app`, `/app/kubernetes/workloads` baked in, runner env
  names (`RUNNER_URL`, `LOADGEN_URL`, `WORKLOADS_DIR`), `/api/health` on dashboard-api, frontend image based on nginx-unprivileged (uid 101, port 8080).
