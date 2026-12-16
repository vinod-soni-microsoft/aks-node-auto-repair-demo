# Live experiment results - kubelet stop on one node (2026-12-16)

**Source: measured in the live environment** (AKS `aks-autorepair-demo`, 3 x `Standard_D2s_v7`, zones 1-3). One run (n = 1);
AKS node auto-repair is best effort, so these are observations, not guarantees. Raw data: `reports/recordings/` (full and trimmed
recording), `reports/experiment-report-kubelet-stop-*.{html,md,json}` (internal and customer versions), `reports/experiments/`
(kubectl watch log).

## What was done
* Approved experiment `node_kubelet_stop` (experimental, opt-in) against exactly one worker node, `vmss000002`, which hosted the only
  Scenario A pod and one of the three Scenario B pods. All 13 preflight safety checks passed; typed confirmation was required.
* The runner stopped the kubelet service on that node from a short-lived privileged pod (namespace `aks-demo-chaos`, deleted afterwards).
  The VM itself was **not** shut down, deallocated or modified. Continuous load: 5 requests/s to each scenario.
* A first attempt (03:47 UTC) had no effect on the node: the chosen image had no `nsenter`, and the runner lacked read access to events.
  Rollback ran correctly and the node stayed Ready. Both defects were fixed (image `ubuntu:24.04` mirror, read-only events on the runner role).

## Observed timeline (UTC, second attempt)
| Time | Event | Source |
|---|---|---|
| 03:53:01 | experiment accepted | experiment-runner |
| 03:53:39 | `KubeletIsDown` node condition | kubelet-custom-plugin-monitor |
| 03:54:14 | `NodeNotReady` | node-controller |
| 03:54:14 - 03:59:25 | Scenario A requests failing (single pod on the dead node) | load generator counters |
| 03:59:56 | **`NodeRebootStart`** "NotReady status persisting >5 minutes" | **aks-auto-repair** |
| 04:03:09 | **`NodeRebootEnd`** | **aks-auto-repair** |
| 04:03:10 | `NodeReady` (kubelet started, node rebooted) | kubelet |
| 04:03:18 | experiment finished, rollback `done` (no chaos pods left) | experiment-runner |

* Reimage and redeploy were **not needed**: the node recovered after the reboot.
* Computed from event timestamps only: NotReady -> first repair event **342 s**; reboot **193 s**; NotReady -> Ready **536 s (about 9 minutes)**.

## Application impact (request counters, 5 req/s per scenario)
| Scenario | Phase | Total | Failed | Availability |
|---|---|---|---|---|
| A (1 replica) | before | 14,770 | 0 | 100 % |
| A | during (536 s NotReady period) | 2,685 | 1,555 | **42.09 %** |
| A | after | 542 | 0 | 100 % |
| B (3 replicas, spread, PDB) | before / during / after | 14,770 / 2,685 / 542 | 0 / 0 / 0 | **100 %** in all phases |

## How to read this (important for customers)
* Native **auto-repair was observed**: `aks-auto-repair` emitted `NodeRebootStart/End` after the documented detection period, and the node became
  Ready again. This was triggered by an **artificially injected** kubelet failure (not a Microsoft-documented fault), so it shows the mechanism, not a
  statistic about real failures.
* Scenario A's outage ended at **03:59:25, before auto-repair began (03:59:56)**: its pod was evicted and rescheduled by Kubernetes
  (default 300 s not-ready toleration). Auto-repair healed the **node**; it did not shorten the application outage. Scenario B had explicit 30 s tolerations,
  three replicas across nodes/zones, and saw no failures. PDBs did not play a role here (involuntary failure).
* Timings are from a single run and are best effort; do not present them as an SLA.

## Reproduce
`deploy-k8s.ps1 -EnableExperiments -EnableKubeletFault`, start traffic, then Demo Controls -> live experiment (or
`scripts/run-experiment.ps1 -Scenario node_kubelet_stop -TargetNode <node> -Execute`). Plan for 10-15 minutes; the host-level restore timer
(45 min) and the **Stop experiment** button are the safety nets.
