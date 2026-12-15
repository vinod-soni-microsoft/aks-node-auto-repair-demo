# Chaos investigation notes and tooling

Everything here is **opt-in and disabled by default**. Nothing in this repository deploys the Bicep file or runs
an experiment automatically; the scripts are dry-run unless `-Execute` is passed.

> Verified against Microsoft Learn and kubernetes.io on **2026-12-15** (sources at the end). Chaos Studio and AKS
> change frequently - re-check fault names, versions and API versions before relying on this.

## 1. What can (and cannot) trigger AKS node auto-repair

AKS node auto-repair (documented behaviour, best effort, not an SLA):

* unhealthy = node reports `NotReady` on consecutive checks within 10 minutes, or reports no status for 10 minutes;
* unhealthy for >= 5 minutes -> reboot -> reimage -> (Linux) redeploy; retried up to 3 times; the whole process
  can take up to ~1 hour; events come from source `aks-auto-repair`, actions are performed by user `aks-remediator`;
* **not** performed e.g. when the node has the taint `node.cloudprovider.kubernetes.io/shutdown` or
  `ToBeDeletedByClusterAutoscaler`, during an upgrade with the scale-down-disabled annotations, when a network
  error prevents status reporting, or when the node never registered.

| Mechanism | Makes the node `NotReady`? | Can trigger native auto-repair? | Notes |
|---|---|---|---|
| Delete a pod | no (node stays Ready) | **no** | tests Deployment self-healing only |
| `kubectl cordon` / `drain` / eviction | no (node stays Ready, `SchedulingDisabled`) | **no** | voluntary disruption; PDB applies; not a failure |
| Chaos Studio **VMSS Shutdown** (1.0/2.0) | yes (VM is off) | **No - documented as excluded in practice** | see 2. |
| Chaos Studio **AKS Chaos Mesh** pod/network/stress/IO/time/kernel/DNS/HTTP chaos | only if the fault disturbs the kubelet/node, which these faults do not aim at | no (not a supported way to cause node failure) | workload-level chaos, needs Chaos Mesh installed |
| Stop the `kubelet` service in the guest (**experimental**, 4.) | yes, after ~40 s | **candidate** - the only mechanism here that produces a real `NotReady` on a running VM without the shutdown taint | not a Microsoft-documented fault; opt-in |

The dashboard and every script follow the honesty rule: only events whose source is `aks-auto-repair` are
evidence of native auto-repair. A pod delete, drain or VM shutdown is never presented as proof of it.

## 2. Azure Chaos Studio - VMSS Shutdown

Current model note: Microsoft states that **Experiments (classic) is being replaced by Chaos Studio Workspaces**;
no new features are added to classic and new resilience tests should use Workspaces. The Bicep file in this folder
uses the classic `Microsoft.Chaos/experiments` resource because it is explicit, reviewable infrastructure-as-code and
is what the fault-library tutorials document. For Workspaces, AKS node tests use the **Compute Zone Down** scenario
scoped to the cluster's `MC_` resource group (see the "Test AKS resilience with Chaos Studio Workspaces" article).

Fault (classic fault library, "Virtual Machine Scale Set Shutdown"):

| Item | v1.0 | v2.0 (default in `vmss-shutdown.bicep`) |
|---|---|---|
| Capability name | `Shutdown-1.0` | `Shutdown-2.0` |
| URN | `urn:csci:microsoft:virtualMachineScaleSet:shutdown/1.0` | `urn:csci:microsoft:virtualMachineScaleSet:shutdown/2.0` |
| Target type | `Microsoft-VirtualMachineScaleSet` | same |
| Parameters | `abruptShutdown` (optional bool), `instances` (JSON array of instance ids) | `abruptShutdown` (optional bool) |
| Targeting | explicit instance ids | selector `filter` of type `Simple` with `zones` (dynamic targeting); no filter = **all** instances |
| Fault type | continuous; VM is restarted when the duration ends or the experiment is cancelled | same |

Limitations stated by Microsoft: v2.0 supports only VMSS in **Uniform** orchestration (Flexible: use the VM
shutdown fault); VM-extension errors during the restart are ignored; the fault may fail if the VMSS is updating
(scaling, OS update). AKS manages the node-pool VMSS - AKS reconciliation or the autoscaler can change capacity during
a run.

Permissions: the experiment gets a system-assigned managed identity that needs the **Virtual Machine Contributor**
role on the target (Microsoft's recommended role for the Shutdown action). `vmss-shutdown.bicep` assigns it scoped to
the **single VMSS resource** (not the resource group or subscription) via `vmss-role.bicep`. The deploying user needs
Contributor on both resource groups and permission to create role assignments (Owner / User Access Administrator /
RBAC Administrator) on that VMSS; set `assignRole=false` to do the assignment manually.

API version: `2023-11-01` is used (the version shown in the Microsoft Learn classic tutorials). `az bicep build`
(Bicep 0.39.26) compiles all three templates without warnings; they were **not deployed** (no cluster/subscription use).

### Why VM shutdown is not a native auto-repair demo

When the cloud provider reports a node VM as shut down, the Kubernetes cloud-node-lifecycle controller taints the node
`node.cloudprovider.kubernetes.io/shutdown:NoSchedule` (kubernetes.io, well-known taints). AKS lists exactly that taint
as a case where it **might not** perform automatic repair. So the Chaos Studio VMSS Shutdown fault is a useful
*workload resilience* test (Scenario A vs B under node loss) but **must not be presented as an auto-repair demo**.
Preflight prints a warning for this scenario. The conclusion about "excluded" is derived from the documented taint
exclusion; whether the taint appears in your cluster should be confirmed with `kubectl describe node` during a run.

Targeting caution: with one node per zone, `targetZone` selects exactly one node. If a zone has two nodes in that VMSS
the zone filter would shut down both - preflight check `one-node-in-zone` blocks that. For other layouts use fault 1.0 with
exactly one entry in `instanceIds`.

### Deploy / run (manual)

```powershell
# 1) review only (no changes)
az deployment group what-if -g rg-aks-autorepair-demo -f chaos/experiments/vmss-shutdown.bicep `
  -p nodeResourceGroup=<MC_...> vmssName=<aks-nodepool1-...-vmss> targetZone=1
# 2) deploy target + capability + experiment (creates, does NOT start anything)
az deployment group create -g rg-aks-autorepair-demo -f chaos/experiments/vmss-shutdown.bicep -p ...
# 3) dry-run the run, then execute
pwsh chaos/scripts/run-experiment.ps1 -TargetNode <node> -Scenario chaos_vmss_shutdown
pwsh chaos/scripts/run-experiment.ps1 -TargetNode <node> -Scenario chaos_vmss_shutdown -Execute
```

Clean-up: delete the experiment and the role assignment (`az role assignment delete`), then the Chaos target on the VMSS
(`az rest --method delete .../providers/Microsoft.Chaos/targets/Microsoft-VirtualMachineScaleSet?api-version=2023-11-01`).

## 3. Azure Chaos Studio - AKS Chaos Mesh faults

Service-direct faults against the AKS cluster resource (`Microsoft.ContainerService/managedClusters`, target type
`Microsoft-AzureKubernetesServiceChaosMesh`, Linux node pools). Faults in the library: **DNS Chaos, HTTP Chaos, IO Chaos,
Kernel Chaos, Network Chaos, Pod Chaos, Stress Chaos, Time Chaos**. Each takes a single `jsonSpec` parameter (the Chaos
Mesh spec without metadata/kind) and the URNs follow `urn:csci:microsoft:azureKubernetesServiceChaosMesh:<kind>/2.2`
(e.g. `podChaos/2.2`, `networkChaos/2.2`, `stressChaos/2.2`). Prerequisite: Chaos Mesh installed in the cluster
(`helm install chaos-mesh chaos-mesh/chaos-mesh -n chaos-testing --set chaosDaemon.runtime=containerd --set
chaosDaemon.socketPath=/run/containerd/containerd.sock`). In the portal tutorial the experiment identity is granted
**Azure Kubernetes Service Cluster Admin Role** on the cluster - a very broad permission; use only on a disposable demo
cluster. Chaos Mesh's daemon is privileged, so install it in its own namespace; it is **not** part of this demo.
These faults disturb pods/containers/network/IO, not the node's Ready condition, so they do not exercise node
auto-repair. (In Workspaces, in-cluster faults use the "Chaos Studio extension for AKS (preview)".)

## 4. Experimental: stop the kubelet in the guest (`node_kubelet_stop`)

*Not a Microsoft-documented fault.* Opt-in with `-EnableExperimentalKubeletFault` or `ENABLE_EXPERIMENTAL_KUBELET_FAULT=true`.

How it works (scripts and, per contract, the experiment-runner):
1. preflight (all safety checks, one node, no tools pods on it);
2. a privileged pod `chaos-kubelet-stop` is created **only in `aks-demo-chaos`** (the only namespace with a privileged Pod
   Security level; ResourceQuota allows at most 3 pods), pinned to the target node, with `hostPath: /` and `chroot /host`;
3. it runs `systemd-run --unit=chaos-kubelet-restore --on-active=<N>s systemctl start kubelet` **first** (a transient timer
   in the guest that restarts the kubelet by itself even if the control plane, the runner or your laptop is gone) and then
   `systemctl stop kubelet`;
4. the node turns `NotReady` after the node-monitor grace period (~40 s); containers keep running, but Endpoints drop the
   pods and pods are evicted after the tolerations (30 s for scenario B, 300 s default for scenario A).

What it does **not** do: it does not touch any Azure resource (no VMSS/VM/disk/network/AKS API call), does not use run-command,
and creates no Kubernetes Events.

Timing: native auto-repair needs the node unhealthy for the detection window and >= 5 minutes. A restore timer shorter than
that will usually restore the node first, so no repair is observed - use `-DurationMinutes 20..30` (max 90, enforced by a
watchdog) if the goal is to observe `aks-auto-repair` events, and accept that AKS may then reboot/reimage the node.

Risks and caveats:
* in-guest changes to AKS-managed nodes are outside documented AKS fault mechanisms; use only on the disposable demo cluster;
* a reimage destroys node-local data (emptyDir, container images, logs); a reboot/redeploy interrupts everything on the node;
* the privileged pod with a host root mount is a powerful primitive; the runner's RBAC for `aks-demo-chaos` is the only place
  where it can be created, and experiments are disabled unless `EXPERIMENTS_ENABLED=true`;
* the recovery pod (`kubelet-recovery`) can only be scheduled once the kubelet is back - **the systemd timer is the primary
  safety net**. If the node stays `NotReady` beyond the deadline: let AKS auto-repair act, reboot the instance from the
  portal, or as a last resort `az vmss run-command invoke -g <MC_rg> -n <vmss> --instance-id <n> --command-id RunShellScript --scripts "systemctl start kubelet"`;
* a stopped kubelet can also make `kubectl drain/exec/logs` on that node fail while the fault is active (expected);
* results are labelled as the real, experimental fault they are - never as proof of native auto-repair unless `aks-auto-repair` events exist.

## 5. Standalone safety-checked CLI (PowerShell 7)

| Script | Purpose |
|---|---|
| `scripts/preflight.ps1 -TargetNode <n> [-Scenario ...]` | read-only checks, exit 0/1 |
| `scripts/run-experiment.ps1 -TargetNode <n> -Scenario ... [-Execute]` | dry-run by default; `-Execute` needs the typed confirmation |
| `scripts/stop-experiment.ps1` | emergency stop / rollback, idempotent |
| `scripts/test-preflight.mock.ps1` | offline test of the preflight logic with fake `kubectl`/`az` |

Preflight checks (contract section 6): `az` subscription id equals `EXPECTED_SUBSCRIPTION_ID`; kube context name equals the
cluster name (otherwise **no** cluster query is made); AKS cluster exists/Succeeded; exactly one target node whose `providerID`
resource group is the cluster's `MC_` group; >= 3 Ready nodes; scenario B `available == desired` and the PDB allows a disruption;
target node Ready and not cordoned; no `aks-demo-tools` pod on the target node; no other experiment (state file / leftover chaos
pods); for `chaos_vmss_shutdown`: exactly one node in the zone of that pool and the Chaos Studio experiment targets this VMSS and
zone (or instance); warnings for the shutdown-taint exclusion and for the experimental fault.

`-Execute` additionally: typed `I CONFIRM <cluster> <node>` (`-Confirmation` for non-interactive use), maximum duration
(`-MaxMinutes`, default 15; 90 for the kubelet fault) enforced by a watchdog, state saved **before** the first change, and automatic
rollback (cancel experiment, uncordon, restore recorded replica counts, delete chaos pods, kubelet recovery pod) on completion,
error or Ctrl+C. Environment: `EXPECTED_SUBSCRIPTION_ID`, `AKS_CLUSTER_NAME`, `AZ_RESOURCE_GROUP`, `CHAOS_EXPERIMENT_NAME`,
`CHAOS_EXPERIMENT_RESOURCE_GROUP`. Local state: `chaos/.state/run.json` (git-ignored).

Deviation: the CLI's `cordon_drain` evicts only pods labelled `app=demo-app` (`kubectl drain --pod-selector`), matching the
runner RBAC which can only evict in the two demo namespaces.

## Sources (all accessed 2026-12-15)

* Chaos Studio fault library (classic): https://learn.microsoft.com/azure/chaos-studio/chaos-studio-fault-library
* Create AKS Chaos Mesh faults in the portal (classic): https://learn.microsoft.com/azure/chaos-studio/chaos-studio-tutorial-aks-portal
  (the URL `.../chaos-studio-aks-tutorial` in the task description returns 404; this is the current page)
* Configure dynamic targets with Azure CLI (classic, VMSS Shutdown 2.0, API `2023-11-01`): https://learn.microsoft.com/azure/chaos-studio/chaos-studio-tutorial-dynamic-target-cli
* Test AKS resilience with Chaos Studio Workspaces: https://learn.microsoft.com/azure/chaos-studio/chaos-studio-aks-guidance
* Supported resources and Actions for Workspaces (recommended roles): https://learn.microsoft.com/azure/chaos-studio/chaos-studio-workspaces-supported-resources
* AKS node auto-repair: https://learn.microsoft.com/azure/aks/node-auto-repair
* Kubernetes well-known taints (`node.cloudprovider.kubernetes.io/shutdown`): https://kubernetes.io/docs/reference/labels-annotations-taints/
