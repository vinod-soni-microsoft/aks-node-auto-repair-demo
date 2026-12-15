"""Test doubles: fake Kubernetes client objects (dashboard) and an in-memory KubeOps (runner)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS
from typing import Any

from runner.kube import DeploymentInfo, EvictionBlocked, NodeEvent, NodeInfo, PdbInfo, PodInfo

SUB = "11111111-2222-3333-4444-555555555555"
RG = "rg-aks-autorepair-demo"
CLUSTER = "aks-autorepair-demo"
REGION = "eastus2"
NODES = [f"aks-nodepool1-123-vmss00000{i}" for i in range(3)]


# ---------------------------------------------------------------- dashboard (kubernetes client shapes)
def k_node(name: str, ready: str = "True", zone: str | None = "eastus2-1", sku: str | None = "Standard_D2s_v5",
           taints: list[tuple[str, str, str | None]] | None = None, unschedulable: bool = False, transition: datetime | None = None,
           cpu: str = "2", memory: str = "8Gi") -> Any:
    return NS(
        metadata=NS(name=name, labels={k: v for k, v in {"topology.kubernetes.io/zone": zone, "node.kubernetes.io/instance-type": sku}.items() if v},
                    annotations={}),
        spec=NS(unschedulable=unschedulable, provider_id=None,
                taints=[NS(key=k, effect=e, value=v) for k, e, v in (taints or [])]),
        status=NS(conditions=[NS(type="Ready", status=ready, last_transition_time=transition or datetime(2026, 12, 1, tzinfo=UTC))],
                  node_info=NS(kubelet_version="v1.33.1"), allocatable={"cpu": cpu, "memory": memory}),
    )


def k_pod(name: str, ns: str, node: str | None, phase: str = "Running", ready: bool = True, restarts: int = 0,
          deleting: bool = False) -> Any:
    return NS(
        metadata=NS(name=name, namespace=ns, deletion_timestamp=datetime.now(UTC) if deleting else None),
        spec=NS(node_name=node),
        status=NS(phase=phase, start_time=datetime(2026, 12, 1, tzinfo=UTC),
                  container_statuses=[NS(ready=ready, restart_count=restarts)]),
    )


def k_event(uid: str, reason: str, kind: str = "Node", name: str = "n0", component: str | None = None,
            source_component: str | None = None, type_: str = "Normal", count: int | None = 1, ts: datetime | None = None,
            message: str = "msg", ns: str = "", host: str | None = None) -> Any:
    return NS(
        metadata=NS(uid=uid, namespace=ns, creation_timestamp=ts or datetime(2026, 12, 1, tzinfo=UTC)),
        involved_object=NS(kind=kind, name=name, namespace=ns), reason=reason, message=message, type=type_, count=count,
        reporting_component=component, source=NS(component=source_component, host=host),
        last_timestamp=ts, event_time=None, first_timestamp=None,
    )


class FakeCore:
    def __init__(self, nodes: list[Any], pods: list[Any], events: list[Any]):
        self._nodes, self._pods, self._events = nodes, pods, events
        self.calls: list[str] = []

    def list_node(self, **_: Any) -> Any:
        self.calls.append("list_node")
        return NS(items=self._nodes)

    def list_pod_for_all_namespaces(self, **_: Any) -> Any:
        self.calls.append("list_pod_for_all_namespaces")
        return NS(items=self._pods)

    def list_event_for_all_namespaces(self, **_: Any) -> Any:
        self.calls.append("list_event_for_all_namespaces")
        return NS(items=self._events)


class FakeApps:
    def __init__(self, deployments: dict[str, list[Any]]):
        self.deployments = deployments

    def list_namespaced_deployment(self, ns: str, **_: Any) -> Any:
        return NS(items=self.deployments.get(ns, []))


class FakePolicy:
    def __init__(self, pdbs: dict[str, list[Any]] | None = None):
        self.pdbs = pdbs or {}

    def list_namespaced_pod_disruption_budget(self, ns: str, **_: Any) -> Any:
        return NS(items=self.pdbs.get(ns, []))


class FakeCustom:
    def __init__(self, items: list[dict[str, Any]] | None = None, fail: bool = False):
        self.items, self.fail = items or [], fail

    def list_cluster_custom_object(self, group: str, version: str, plural: str) -> dict[str, Any]:
        if self.fail:
            raise RuntimeError("metrics.k8s.io unavailable")
        return {"items": self.items}


def k_deployment(name: str, desired: int, available: int | None) -> Any:
    return NS(metadata=NS(name=name), spec=NS(replicas=desired), status=NS(available_replicas=available))


def k_pdb(name: str = "demo-app", allowed: int = 1) -> Any:
    return NS(metadata=NS(name=name), spec=NS(min_available=2),
              status=NS(disruptions_allowed=allowed, current_healthy=3, desired_healthy=2))


# ---------------------------------------------------------------- runner (KubeOps double)
class FakeKube:
    def __init__(self, sub: str = SUB, ready_nodes: int = 3):
        self.context: str | None = None
        self.nodes: dict[str, NodeInfo] = {}
        for i, name in enumerate(NODES[:ready_nodes] if ready_nodes < 3 else NODES):
            pid = (f"azure:///subscriptions/{sub}/resourceGroups/MC_{RG}_{CLUSTER}_{REGION}/providers/Microsoft.Compute/"
                   f"virtualMachineScaleSets/aks-nodepool1-123-vmss/virtualMachines/{i}")
            self.nodes[name] = NodeInfo(name=name, provider_id=pid, ready=True)
        self.pods: list[PodInfo] = [PodInfo("loadgen-x", "aks-demo-tools", NODES[0], labels={"app": "loadgen"})]
        self.pods.append(PodInfo("demo-a-1", "aks-demo-a", NODES[1], labels={"app": "demo-app"}))
        for i, name in enumerate(NODES[:3]):
            self.pods.append(PodInfo(f"demo-b-{i}", "aks-demo-b", name, labels={"app": "demo-app"}))
        self.pods.append(PodInfo("kube-proxy-1", "kube-system", NODES[1], owner_kind="DaemonSet"))
        self.deployments = {("aks-demo-a", "demo-app"): DeploymentInfo(1, 1), ("aks-demo-b", "demo-app"): DeploymentInfo(3, 3)}
        self.pdbs = {"aks-demo-b": [PdbInfo("demo-app", 1)]}
        self.actions: list[tuple[Any, ...]] = []
        self.block_evictions = 0
        self.events: dict[str, list[NodeEvent]] = {}
        self.fault_pod_stops_kubelet = True
        self.recovery_works = True
        self.chaos_pods: dict[str, str] = {}

    def context_cluster(self) -> str | None:
        return self.context

    def list_nodes(self) -> list[NodeInfo]:
        return list(self.nodes.values())

    def get_node(self, name: str) -> NodeInfo | None:
        return self.nodes.get(name)

    def list_pods(self, namespace: str | None = None, node: str | None = None, label_selector: str | None = None) -> list[PodInfo]:
        pods = [p for p in self.pods if (not namespace or p.namespace == namespace) and (not node or p.node == node)]
        if label_selector:
            key, _, value = label_selector.partition("=")
            pods = [p for p in pods if p.labels.get(key) == value]
        return pods

    def get_deployment(self, namespace: str, name: str) -> DeploymentInfo | None:
        return self.deployments.get((namespace, name))

    def get_pdbs(self, namespace: str) -> list[PdbInfo]:
        return self.pdbs.get(namespace, [])

    def get_pod_phase(self, namespace: str, name: str) -> str | None:
        if namespace == "aks-demo-chaos":
            return self.chaos_pods.get(name)
        return next((p.phase for p in self.pods if p.name == name and p.namespace == namespace), None)

    def node_events(self, node: str) -> list[NodeEvent]:
        return self.events.get(node, [])

    def set_unschedulable(self, node: str, value: bool) -> None:
        self.actions.append(("cordon" if value else "uncordon", node))
        self.nodes[node].unschedulable = value
        self.nodes[node].annotations = {"aks-demo.experiment/cordoned-by": "experiment-runner"} if value else {}

    def evict_pod(self, namespace: str, name: str) -> str:
        if self.block_evictions > 0:
            self.block_evictions -= 1
            self.actions.append(("evict-blocked", namespace, name))
            raise EvictionBlocked("pdb")
        self.actions.append(("evict", namespace, name))
        self.pods = [p for p in self.pods if not (p.name == name and p.namespace == namespace)]
        return "evicted"

    def delete_pod(self, namespace: str, name: str) -> None:
        self.actions.append(("delete_pod", namespace, name))
        if namespace == "aks-demo-chaos":
            self.chaos_pods.pop(name, None)
            return
        self.pods = [p for p in self.pods if not (p.name == name and p.namespace == namespace)]
        self.pods.append(PodInfo(f"{name}-new", namespace, NODES[0], labels={"app": "demo-app"}))

    def create_pod(self, namespace: str, manifest: dict[str, Any]) -> None:
        name = manifest["metadata"]["name"]
        node = manifest["spec"]["nodeName"]
        self.actions.append(("create_pod", namespace, name, node))
        if "fault" in name:
            self.chaos_pods[name] = "Running"
            if self.fault_pod_stops_kubelet:
                self.nodes[node].ready = False
        else:
            if self.recovery_works:
                self.chaos_pods[name] = "Succeeded"
                self.nodes[node].ready = True
            else:
                self.chaos_pods[name] = "Pending"

    def scale_deployment(self, namespace: str, name: str, replicas: int) -> None:
        self.actions.append(("scale", namespace, name, replicas))
        self.deployments[(namespace, name)] = DeploymentInfo(replicas, replicas)

    def apply_manifest(self, doc: dict[str, Any]) -> str:
        self.actions.append(("apply", doc["kind"], doc["metadata"]["name"], doc["metadata"].get("namespace")))
        return f"{doc['kind']}/{doc['metadata']['name']}"

    def delete_manifest(self, doc: dict[str, Any]) -> str:
        self.actions.append(("delete_manifest", doc["kind"], doc["metadata"]["name"]))
        return f"{doc['kind']}/{doc['metadata']['name']}"


def repair_event(uid: str, reason: str, node: str, minutes: int, component: str = "aks-auto-repair") -> Any:
    return k_event(uid, reason, "Node", node, component=component, ts=datetime.now(UTC) - timedelta(minutes=minutes),
                   type_="Warning" if reason.endswith("Error") else "Normal")
