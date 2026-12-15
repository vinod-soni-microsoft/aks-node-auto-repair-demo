"""Thin Kubernetes operations layer used by the runner (privileged identity).

Everything returns small dataclasses so the safety checks and the experiment engine can be
tested with an in-memory fake that implements the same methods.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("runner.kube")
CORDON_ANNOTATION = "aks-demo.experiment/cordoned-by"


@dataclass
class NodeInfo:
    name: str
    provider_id: str = ""
    ready: bool | None = None
    unschedulable: bool = False
    taints: list[str] = field(default_factory=list)
    annotations: dict[str, str] = field(default_factory=dict)


@dataclass
class PodInfo:
    name: str
    namespace: str
    node: str | None = None
    phase: str = "Running"
    ready: bool = True
    terminating: bool = False
    owner_kind: str | None = None
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class DeploymentInfo:
    desired: int
    available: int


@dataclass
class PdbInfo:
    name: str
    disruptions_allowed: int


@dataclass
class NodeEvent:
    reason: str
    component: str
    message: str
    timestamp: str
    uid: str


class EvictionBlocked(Exception):
    """The eviction API refused (HTTP 429), typically because a PodDisruptionBudget does not allow it."""


class KubeOps:
    def __init__(self, core: Any, apps: Any, policy: Any, api_client: Any = None, context_cluster: str | None = None):
        self.core = core
        self.apps = apps
        self.policy = policy
        self.api_client = api_client
        self._context_cluster = context_cluster

    @classmethod
    def from_environment(cls) -> KubeOps:
        from kubernetes import client, config

        context_cluster = None
        try:
            config.load_incluster_config()
        except config.ConfigException:
            config.load_kube_config()
            _, active = config.list_kube_config_contexts()
            context_cluster = (active or {}).get("context", {}).get("cluster")
        api = client.ApiClient()
        return cls(client.CoreV1Api(api), client.AppsV1Api(api), client.PolicyV1Api(api), api, context_cluster)

    def context_cluster(self) -> str | None:
        """Cluster name from the active kubeconfig context; None when running in-cluster."""
        return self._context_cluster

    # -- reads ---------------------------------------------------------------------------
    @staticmethod
    def _node(raw: Any) -> NodeInfo:
        ready = next((c.status == "True" for c in (raw.status.conditions or []) if c.type == "Ready"), None)
        return NodeInfo(
            name=raw.metadata.name,
            provider_id=getattr(raw.spec, "provider_id", None) or "",
            ready=ready,
            unschedulable=bool(getattr(raw.spec, "unschedulable", False)),
            taints=[f"{t.key}:{t.effect}" for t in (raw.spec.taints or [])],
            annotations=dict(raw.metadata.annotations or {}),
        )

    def list_nodes(self) -> list[NodeInfo]:
        return [self._node(n) for n in self.core.list_node().items]

    def get_node(self, name: str) -> NodeInfo | None:
        for node in self.list_nodes():
            if node.name == name:
                return node
        return None

    def list_pods(self, namespace: str | None = None, node: str | None = None, label_selector: str | None = None) -> list[PodInfo]:
        kwargs: dict[str, Any] = {}
        if node:
            kwargs["field_selector"] = f"spec.nodeName={node}"
        if label_selector:
            kwargs["label_selector"] = label_selector
        raw = (
            self.core.list_namespaced_pod(namespace, **kwargs) if namespace else self.core.list_pod_for_all_namespaces(**kwargs)
        ).items
        pods = []
        for p in raw:
            statuses = p.status.container_statuses or []
            owners = p.metadata.owner_references or []
            pods.append(PodInfo(
                name=p.metadata.name, namespace=p.metadata.namespace, node=p.spec.node_name, phase=p.status.phase or "Unknown",
                ready=bool(statuses) and all(s.ready for s in statuses), terminating=p.metadata.deletion_timestamp is not None,
                owner_kind=owners[0].kind if owners else None, labels=dict(p.metadata.labels or {}),
            ))
        return pods

    def get_deployment(self, namespace: str, name: str) -> DeploymentInfo | None:
        for dep in self.apps.list_namespaced_deployment(namespace).items:
            if dep.metadata.name == name:
                return DeploymentInfo(dep.spec.replicas or 0, dep.status.available_replicas or 0)
        return None

    def get_pdbs(self, namespace: str) -> list[PdbInfo]:
        return [
            PdbInfo(p.metadata.name, getattr(p.status, "disruptions_allowed", 0) or 0)
            for p in self.policy.list_namespaced_pod_disruption_budget(namespace).items
        ]

    def get_pod_phase(self, namespace: str, name: str) -> str | None:
        for pod in self.list_pods(namespace):
            if pod.name == name:
                return pod.phase
        return None

    def node_events(self, node: str) -> list[NodeEvent]:
        """Real events about a node whose reporting component is aks-auto-repair."""
        raw = self.core.list_event_for_all_namespaces(field_selector=f"involvedObject.name={node},involvedObject.kind=Node").items
        events = []
        for e in raw:
            component = getattr(e, "reporting_component", None) or (e.source.component if e.source else "") or ""
            stamp = e.last_timestamp or e.event_time or e.first_timestamp
            events.append(NodeEvent(e.reason or "", component, e.message or "", stamp.isoformat() if stamp else "", e.metadata.uid))
        return events

    # -- writes (every call is audited by the engine) ------------------------------------
    def set_unschedulable(self, node: str, value: bool) -> None:
        body: dict[str, Any] = {"spec": {"unschedulable": value}}
        body["metadata"] = {"annotations": {CORDON_ANNOTATION: "experiment-runner" if value else None}}
        self.core.patch_node(node, body)

    def evict_pod(self, namespace: str, name: str) -> str:
        from kubernetes import client
        from kubernetes.client.rest import ApiException

        body = client.V1Eviction(metadata=client.V1ObjectMeta(name=name, namespace=namespace))
        try:
            self.core.create_namespaced_pod_eviction(name, namespace, body)
            return "evicted"
        except ApiException as exc:
            if exc.status == 429:
                raise EvictionBlocked(str(exc.reason)) from exc
            if exc.status == 404:
                return "gone"
            raise

    def delete_pod(self, namespace: str, name: str) -> None:
        from kubernetes.client.rest import ApiException

        try:
            self.core.delete_namespaced_pod(name, namespace)
        except ApiException as exc:
            if exc.status != 404:
                raise

    def create_pod(self, namespace: str, manifest: dict[str, Any]) -> None:
        self.core.create_namespaced_pod(namespace, manifest)

    def delete_pods(self, namespace: str, label_selector: str) -> int:
        count = 0
        for pod in self.list_pods(namespace, label_selector=label_selector):
            self.delete_pod(namespace, pod.name)
            count += 1
        return count

    def scale_deployment(self, namespace: str, name: str, replicas: int) -> None:
        self.apps.patch_namespaced_deployment_scale(name, namespace, {"spec": {"replicas": replicas}})

    def apply_manifest(self, doc: dict[str, Any]) -> str:
        from kubernetes.dynamic import DynamicClient

        dyn = DynamicClient(self.api_client)
        resource = dyn.resources.get(api_version=doc["apiVersion"], kind=doc["kind"])
        namespace = doc.get("metadata", {}).get("namespace")
        dyn.server_side_apply(resource, body=doc, namespace=namespace, force_conflicts=True, field_manager="experiment-runner")
        return f"{doc['kind']}/{doc['metadata']['name']}"

    def delete_manifest(self, doc: dict[str, Any]) -> str:
        from kubernetes.client.rest import ApiException
        from kubernetes.dynamic import DynamicClient

        dyn = DynamicClient(self.api_client)
        resource = dyn.resources.get(api_version=doc["apiVersion"], kind=doc["kind"])
        try:
            dyn.delete(resource, name=doc["metadata"]["name"], namespace=doc.get("metadata", {}).get("namespace"))
        except ApiException as exc:
            if exc.status != 404:
                raise
        return f"{doc['kind']}/{doc['metadata']['name']}"
