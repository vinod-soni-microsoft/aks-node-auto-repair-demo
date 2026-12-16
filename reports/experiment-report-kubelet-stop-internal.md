# AKS Node Auto-Repair Demo Report

- Generated: 2026-12-16T04:07:23Z
- Source: **replay (captured from live)**
- Notice: REPLAY of recording 'live-kubelet-stop-native-auto-repair-2026-12-16' captured from live
- Recording: live-kubelet-stop-native-auto-repair-2026-12-16 (captured from live)

## Cluster
_Source: replay (captured from live)_

- subscriptionName: ME-MngEnvMCAP198341-vinodsoni-1
- resourceGroup: rg-aks-autorepair-demo
- clusterName: aks-autorepair-demo
- region: eastus2
- kubernetesVersion: v1.36.6
- totalNodes: 3
- readyNodes: 3
- notReadyNodes: 0
- repairingNodes: 0
- totalPods: 49

## Nodes
_Source: replay (captured from live)_

| Node | Zone | SKU | Status | Pods | Ready since |
|---|---|---|---|---|---|
| aks-nodepool1-30492942-vmss000000 | eastus2-1 | Standard_D2s_v7 | Ready | 21 | 2026-12-15T21:12:11Z |
| aks-nodepool1-30492942-vmss000001 | eastus2-2 | Standard_D2s_v7 | Ready | 19 | 2026-12-15T21:11:37Z |
| aks-nodepool1-30492942-vmss000002 | eastus2-3 | Standard_D2s_v7 | Recovered | 9 | 2026-12-16T04:03:10Z |

## Auto-repair lifecycle (documented stages vs. observed events)
_Source: replay (captured from live)_

Documented behaviour (Microsoft Learn, node auto-repair): best effort, not an SLA. Unhealthy = NotReady on consecutive checks within 10 minutes; after >= 5 minutes AKS tries reboot, then reimage, then redeploy (Linux), retrying up to 3 times; the whole process can take up to about 1 hour. Stages are marked only from observed events.

- **Healthy**: observed - 3 of 3 nodes report Ready
- **Node unhealthy (NotReady)**: observed - node-controller: Node aks-nodepool1-30492942-vmss000002 status is now: NodeNotReady
- **Repair detected (aks-auto-repair event)**: observed - NodeRebootStart reported by aks-auto-repair for aks-nodepool1-30492942-vmss000002
- **Detection period (documented: unhealthy >= 5 min)**: observed - 342s between NotReady and the first repair event (documented: node must be unhealthy for at least 5 minutes first)
- **Reboot**: observed - NodeRebootStart at 2026-12-16T03:59:56Z, NodeRebootEnd at 2026-12-16T04:03:09Z (193s)
- **Reimage**: skipped - node recovered before this stage was needed
- **Redeploy (Linux)**: skipped - node recovered before this stage was needed
- **Retry of the sequence (documented: up to 3 times)**: skipped - node recovered before this stage was needed
- **Recovered or manual intervention**: observed - NodeReady at 2026-12-16T04:03:10Z after repair events

## Auto-repair events
_Source: replay (captured from live)_

2 repair-related events, 2 from aks-auto-repair.
- 2026-12-16T04:03:09Z NodeRebootEnd (aks-auto-repair) aks-nodepool1-30492942-vmss000002: Reboot action from node auto-repair has completed. Operation ID: 01a27d01-8c3d-7dd3-8f23-e9ab10d51c1a. Learn more: aka.ms/aks/node-auto-repair
- 2026-12-16T03:59:56Z NodeRebootStart (aks-auto-repair) aks-nodepool1-30492942-vmss000002: Node remediation is initiating a reboot action due to NotReady status persisting >5 minutes. Operation ID: 01a27d01-8c3d-7dd3-8f23-e9ab10d51c1a. Learn more: aka.ms/aks/node-auto-repair

## Availability (window 3600s, from request counters)
_Source: replay (captured from live)_

| Scenario | Total | Success | Failed | Availability % | p95 ms |
|---|---|---|---|---|---|
| A | 17997 | 16442 | 1555 | 91.36 | 203.69 |
| B | 17997 | 17997 | 0 | 100.0 | 126.34 |

## Availability before / during / after the observed node outage (request counters)
_Source: replay (captured from live)_

Outage observed on aks-nodepool1-30492942-vmss000002: 2026-12-16T03:54:14Z -> 2026-12-16T04:03:10Z (536s, NotReady to Ready).

| Scenario | Phase | Total | Success | Failed | Availability % |
|---|---|---|---|---|---|
| A | before | 14770 | 14770 | 0 | 100.0 |
| A | during | 2685 | 1130 | 1555 | 42.086 |
| A | after | 542 | 542 | 0 | 100.0 |
| B | before | 14770 | 14770 | 0 | 100.0 |
| B | during | 2685 | 2685 | 0 | 100.0 |
| B | after | 542 | 542 | 0 | 100.0 |

## Recovery times (computed from event timestamps only)
_Source: replay (captured from live)_

- aks-nodepool1-30492942-vmss000002: reboot completed = 193s (2026-12-16T03:59:56Z -> 2026-12-16T04:03:09Z)
- aks-nodepool1-30492942-vmss000002: NotReady to Ready = 536s (2026-12-16T03:54:14Z -> 2026-12-16T04:03:10Z)

## Timeline
_Source: replay (captured from live)_

- 2026-12-15T21:11:37Z [node_transition] aks-nodepool1-30492942-vmss000001: Ready condition last transition (now Ready)
- 2026-12-15T21:12:11Z [node_transition] aks-nodepool1-30492942-vmss000000: Ready condition last transition (now Ready)
- 2026-12-16T03:54:14Z [availability_dip] Scenario A: availability dip - 1555 of 1560 requests failed over ~312s (from request counters)
- 2026-12-16T03:54:14Z [node_transition] NodeNotReady - node-controller: Node aks-nodepool1-30492942-vmss000002 status is now: NodeNotReady
- 2026-12-16T03:54:14Z [node_transition] NodeNotReady - node-controller: Node is not ready
- 2026-12-16T03:54:44Z [event] TaintManagerEviction - taint-eviction-controller: Marking for deletion Pod kube-system/coredns-7d77df4df6-8f4tr
- 2026-12-16T03:54:44Z [event] TaintManagerEviction - taint-eviction-controller: Marking for deletion Pod kube-system/metrics-server-7d4795ffb5-qhwtl
- 2026-12-16T03:54:44Z [event] TaintManagerEviction - taint-eviction-controller: Marking for deletion Pod kube-system/metrics-server-7d4795ffb5-m9chr
- 2026-12-16T03:54:44Z [event] TaintManagerEviction - taint-eviction-controller: Marking for deletion Pod aks-demo-b/demo-app-6bbc7b4f56-w4bht
- 2026-12-16T03:54:44Z [event] TaintManagerEviction - taint-eviction-controller: Marking for deletion Pod kube-system/konnectivity-agent-74c8676f-ttbf7
- 2026-12-16T03:59:14Z [event] TaintManagerEviction - taint-eviction-controller: Marking for deletion Pod aks-demo-a/demo-app-676944f46-9rz9g
- 2026-12-16T03:59:14Z [event] TaintManagerEviction - taint-eviction-controller: Marking for deletion Pod kube-system/ama-logs-rs-55fbc8c55b-bf8gt
- 2026-12-16T03:59:26Z [recovery] Scenario A: requests succeeding again - first one-second bucket without failures after the dip
- 2026-12-16T03:59:56Z [repair] NodeRebootStart - aks-auto-repair: Node remediation is initiating a reboot action due to NotReady status persisting >5 minutes. Operation ID: 01a27d01-8c3d-7dd3-8f23-e9ab10d51c1a. Learn more: aka.ms/aks/node-auto-repair
- 2026-12-16T04:03:09Z [repair] NodeRebootEnd - aks-auto-repair: Reboot action from node auto-repair has completed. Operation ID: 01a27d01-8c3d-7dd3-8f23-e9ab10d51c1a. Learn more: aka.ms/aks/node-auto-repair
- 2026-12-16T04:03:10Z [node_transition] NodeReady - kubelet: Node aks-nodepool1-30492942-vmss000002 status is now: NodeReady
- 2026-12-16T04:03:10Z [node_transition] aks-nodepool1-30492942-vmss000002: Ready condition last transition (now Recovered)

## References

- [Node auto-repair in AKS (Microsoft Learn)](https://learn.microsoft.com/azure/aks/node-auto-repair)
- [AKS best practices: scheduler, resource quotas and pod disruption budgets (Microsoft Learn)](https://learn.microsoft.com/azure/aks/operator-best-practices-scheduler)
- [Azure Chaos Studio fault library (Microsoft Learn)](https://learn.microsoft.com/azure/chaos-studio/chaos-studio-fault-library)
- [Kubernetes: Specifying a Disruption Budget](https://kubernetes.io/docs/tasks/run-application/configure-pdb/)
- [Kubernetes: Pod Topology Spread Constraints](https://kubernetes.io/docs/concepts/scheduling-eviction/topology-spread-constraints/)

## Limitations

- AKS node auto-repair is best effort and not an SLA; timings in this report are observations, not guarantees.
- Availability is successful requests / total requests from the load generator counters in the selected window; it is n/a when no requests were made.
- Recovery durations are computed only from timestamps of events that were observed; missing events mean no value.
- Simulation data is educational and compressed in time; it is not evidence of real AKS behaviour.
- Pod deletion, cordon/drain and VM shutdown do not prove native auto-repair; only events from the 'aks-auto-repair' component do.
- Repair actions can be skipped by AKS (for example nodes with the shutdown taint or never registered).
