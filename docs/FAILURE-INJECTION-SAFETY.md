# Failure-injection safety

Live experiments are **disabled by default** (`EXPERIMENTS_ENABLED=false`). The dashboard identity is read-only; only the separate
`experiment-runner` (own ServiceAccount, token-protected, ClusterIP only) can change anything.

## Supported scenarios

| Scenario | What it does | Node `NotReady`? | Native auto-repair evidence? |
|---|---|---|---|
| `pod_failure` | deletes one pod of the chosen scenario namespace | no | **No** (tests Deployment self-healing) |
| `cordon_drain` | cordon + Eviction API (respects PDB), auto-uncordon | no | **No** (voluntary disruption) |
| `node_kubelet_stop` (EXPERIMENTAL, opt-in) | stops the kubelet service on one demo node via a short-lived privileged pod in `aks-demo-chaos`; a host-level timer restarts it after `KUBELET_FAULT_AUTORESTORE_MINUTES` (45) | yes (real) | **Only** if AKS emits `aks-auto-repair` events - observed, never assumed |
| `chaos_vmss_shutdown` | Chaos Studio VMSS shutdown (see `chaos/`); not executed by the runner | yes | **No** - the shutdown taint is a documented exclusion; resiliency test only |
| Simulation (all) | in-memory only, never touches Azure/Kubernetes | simulated | never (labelled SIMULATED) |

`node_kubelet_stop` is **not a Microsoft-documented fault**. It does not modify Azure/AKS infrastructure resources, but it changes
the state of a node inside the dedicated demo cluster; it needs `ENABLE_EXPERIMENTAL_KUBELET_FAULT=true`.

## Safety checks (all must pass; shown in the confirmation dialog)

1. kubectl/in-cluster identity points at the expected cluster name; 2. Azure subscription id equals `EXPECTED_SUBSCRIPTION_ID`;
3. target node exists and its `providerID` resource group is this cluster's `MC_*`; 4. exactly one target node; 5. no other
experiment running; 6. at least 3 Ready nodes; 7. Scenario B `available == desired` and PDB allows disruption; 8. target node hosts no
`aks-demo-tools` pod (dashboard, load generator); 9. target not already cordoned/NotReady; 10. single-use, expiring preflight id;
11. exact typed phrase `I CONFIRM <cluster> <node>`; 12. maximum duration watchdog that triggers rollback (default 90 min for the
kubelet fault, 15 min others).

## Emergency stop and rollback

`POST /api/experiments/stop` (dashboard **Stop experiment**) is always allowed and idempotent: uncordon, restore replicas, remove chaos pods,
restart kubelet via the recovery path. Because a node with a stopped kubelet cannot start new pods, the fault pod also installs the
host-level restore timer first; if recovery cannot be confirmed the rollback is reported as `partial` and the manual fallback in
`chaos/README.md` applies (`az vmss restart`/reimage of **that one instance** in the `MC_*` group, with approval).

Standalone path: `chaos/scripts/preflight.ps1`, `run-experiment.ps1` (dry-run unless `-Execute`), `stop-experiment.ps1`.

## What we never do

* Never target production/customer resources or more than one node; never deploy outside the demo subscription/resource group.
* Never edit AKS-managed (`MC_*`) resources directly as a demo step.
* Never create Kubernetes Events that look like they came from AKS; never use shutdown, pod deletion or drain as proof of auto-repair.
* If native auto-repair cannot be triggered reliably, the limitation is reported and the clearly labelled simulation is used.
