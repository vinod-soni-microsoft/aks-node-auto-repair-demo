# Known limitations

* **Native auto-repair is best effort and slow by design.** Documented: unhealthy detection over a 10-minute window, >= 5 minutes unhealthy,
  reboot -> reimage -> redeploy, up to 3 attempts, up to ~1 hour. A live demonstration may exceed a meeting slot - use Replay/Simulation as the fallback.
* **Only one live fault is known to produce native auto-repair here, and it is experimental.** Pod deletion and drain keep the node Ready; Chaos Studio VMSS shutdown
  produces the `node.cloudprovider.kubernetes.io/shutdown` taint (documented exclusion). The opt-in kubelet-stop fault produced a real NotReady and AKS **did** emit
  `NodeRebootStart/End` (see [LIVE-EXPERIMENT-RESULTS.md](LIVE-EXPERIMENT-RESULTS.md)) - one run only; it is not a Microsoft-documented fault and repair remains best effort.
* Replay of a live capture derives node status over time from the recorded events (a live capture stores a single node/pod snapshot), so pod placement in Replay shows the
  state at capture time.
* Simulation is educational: it compresses time (10x), uses the real reason names with component `simulator`, and is always badged SIMULATED.
* The in-cluster event store is an `emptyDir` (lost if dashboard-api is rescheduled); Log Analytics `KubeEvents` is the durable store. Kubernetes keeps events ~1 hour.
* Node CPU/memory requires metrics-server (present on AKS); otherwise shown as n/a.
* Healthy-vs-unhealthy-nodes and restart charts are built from snapshots received in the browser session (no server-side history).
* `remediator-config` options are **preview** and not used by default. Free-tier AKS has no uptime SLA. The Chaos Studio classic experiments are being replaced by Workspaces.
* Container Insights is installed via the add-on with managed identity and an explicit DCR (the newer `azureMonitorProfile.containerInsights` API was not type-checkable with the installed Bicep).
* KQL queries were validated against the published table schemas; they are executed against live data only after deployment (see monitoring/README.md for the status).
* `AzureActivity` stays empty unless the optional subscription-scope diagnostic setting is deployed.
* Playwright tests cover the dashboard against the real backend in simulation/replay and a labelled fake runner; live-cluster behaviour is verified manually (see docs/IMPLEMENTATION-STATUS.md).
