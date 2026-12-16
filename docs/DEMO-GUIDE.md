# Customer demonstration guide

Audience: customer architects, platform/SRE teams and executives. This guide contains no internal subscription details, credentials or resource identifiers.

**Ground rules for the presenter**
1. Always show the mode banner. *Live* = real telemetry, *Simulation* = educational, *Replay* = previously captured.
2. Say "documented, best effort" - never promise a repair time or availability number.
3. Distinguish four things: application recovery, Kubernetes node lifecycle, Azure infrastructure recovery, **native AKS node auto-repair** (events from `aks-auto-repair`).

## A. 5-minute executive overview (Simulation or Replay)

| Min | Show | Say |
|---|---|---|
| 0-1 | Overview, mode banner | "Nodes fail. The question is what happens automatically and what your application must handle itself." |
| 1-2 | Learn tab: lifecycle | "AKS watches node health; a node unhealthy for a sustained period is rebooted, then reimaged, then redeployed. It is best effort." |
| 2-4 | Controls: *Simulate node failure*, then Compare | "Single replica: users see errors. Three replicas with spread and probes: users barely notice." (simulation, labelled) |
| 4-5 | Takeaways | "Auto-repair heals the *node*; resiliency design protects the *user experience*." |

## B. 15-minute technical demonstration

1. **Topology** - three nodes across zones, where Scenario A (1 pod) and B (3 pods) run (2 min).
2. **Start traffic** (Controls). Show live request success, P95, pod names/nodes (2 min).
3. **Pod failure** - delete a pod; ReplicaSet heals; A blips, B does not (3 min). *This is Kubernetes self-healing, not node auto-repair.*
4. **Cordon and drain** - voluntary disruption; PDB `minAvailable: 2` keeps B available; A has no protection (3 min).
5. **Lifecycle tab and Learn** - explain detection window, reboot/reimage/redeploy, retries, exclusions (3 min).
6. **Replay** a captured experiment (or the labelled simulation) to see NotReady -> pod rescheduling -> repair events -> recovery on one timeline (2 min).

## C. 30-minute hands-on demonstration

Everything in B, plus: run `scripts/observe-events.ps1` side by side, show KQL (`monitoring/kql`) and alerts in the portal, then - **only with explicit approval and the
safety dialog** - run the live experiment against the dedicated demo node and narrate the correlated timeline. Native auto-repair needs a sustained NotReady period, so
plan for it to complete *after* the session; keep the recording for follow-up. Stop experiment at any time (rollback is automatic).

## Expected behaviour per scenario

| Scenario | Expected | Not expected |
|---|---|---|
| Normal operation | both apps 100 % of requests succeed | - |
| Pod failure | A: short error burst; B: none/negligible | node status change |
| Cordon + drain | B stays available (PDB); A re-created elsewhere with a gap | `aks-auto-repair` events |
| Node failure (live, experimental) | node NotReady, pods rescheduled after the toleration/eviction period; A has a longer gap | guaranteed repair timing |
| Native auto-repair | events `NodeRebootStart/End`, possibly reimage/redeploy; node Ready again | repair on every failure type |
| Unsuccessful repair (simulation) | shows `...Error` events and manual intervention steps | - |

## Questions customers ask

| Question | Response (based on Microsoft Learn) |
|---|---|
| How does AKS know a node is unhealthy? | NotReady on consecutive checks within 10 minutes, or no status for 10 minutes. |
| How long until it is fixed? | If unhealthy for >= 5 minutes AKS reboots, then reimages, then (Linux) redeploys; sequence up to 3 times; overall up to about an hour. Best effort, not an SLA. |
| Will my users notice? | That depends on your design: replicas, spread, probes, PDBs. Auto-repair does not replace those. |
| Does it work with the cluster autoscaler? | They are different: autoscaler adds/removes nodes for capacity; auto-repair fixes unhealthy nodes. Nodes tainted `ToBeDeletedByClusterAutoscaler` are not repaired. |
| Is this the same as Azure VM platform recovery? | No. The VM platform handles host/maintenance issues; AKS auto-repair acts on Kubernetes node health. They complement each other. |
| Can I change the repair actions? | Preview configuration via the `remediator-config` ConfigMap exists; previews are not for production and not covered by SLA. |
| When do I call Microsoft Support? | Repeated NotReady on the same node/pool, repair error events (`Node*Error`), or nodes that remain unhealthy after the sequence. Collect the node events and times. |
| Do PDBs protect us from node crashes? | PDBs protect against voluntary disruptions (drain, upgrade). Node crashes are involuntary; rely on replicas, spread and fast failover. |
| Can we run this in production? | The dashboard and failure injection are demo tools. Use the resiliency patterns, monitoring and alerts. |

## Fallback if live auto-repair is slower than the meeting

Switch to **Replay** and pick the recording `live-kubelet-stop-native-auto-repair-demo-window` - a **real** capture of a live run on this environment
(native `NodeRebootStart/End` observed; results in [LIVE-EXPERIMENT-RESULTS.md](LIVE-EXPERIMENT-RESULTS.md)). Play it at 6x (about 2.5 minutes). The
`sample-simulation-auto-repair` recording is a labelled simulation - say so if you use it.
Export the live report afterwards (Controls > Export report) and share the customer version (subscription details masked).
