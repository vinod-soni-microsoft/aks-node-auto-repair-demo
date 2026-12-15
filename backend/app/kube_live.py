"""Read-only Kubernetes collectors for live mode.

This module must only ever use list/read verbs. A unit test enforces that no write
method of the Kubernetes client is referenced here.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .config import SCENARIO_NAMESPACES, SYSTEM_NAMESPACES, TOOLS_NAMESPACE
from .events import categorize, derive_repair_state, is_aks_auto_repair, iso, severity_for, sort_events
from .models import ActiveRepair, AppReplicas, Event, Node, Pod

log = logging.getLogger("app.kube_live")

ZONE_LABEL = "topology.kubernetes.io/zone"
SKU_LABELS = ("node.kubernetes.io/instance-type", "beta.kubernetes.io/instance-type")
CACHE_TTL_SECONDS = 2.0


class LiveUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return iso(value if value.tzinfo else value.replace(tzinfo=UTC))


def format_taint(taint: Any) -> str:
    value = f"={taint.value}" if getattr(taint, "value", None) else ""
    return f"{taint.key}{value}:{taint.effect}"


def pod_scenario(namespace: str) -> str:
    for key, ns in SCENARIO_NAMESPACES.items():
        if namespace == ns:
            return key
    if namespace == TOOLS_NAMESPACE:
        return "tools"
    return "system"


def parse_event(raw: Any) -> Event:
    meta = raw.metadata
    involved = raw.involved_object
    source = getattr(raw, "source", None)
    component = (
        getattr(raw, "reporting_component", None) or (getattr(source, "component", None) if source else None) or "unknown"
    )
    count = getattr(raw, "count", None) or 1
    stamp = (
        getattr(raw, "last_timestamp", None)
        or getattr(raw, "event_time", None)
        or getattr(raw, "first_timestamp", None)
        or getattr(meta, "creation_timestamp", None)
    )
    kind = getattr(involved, "kind", None) or "Object"
    name = getattr(involved, "name", None) or ""
    node = name if kind == "Node" else (getattr(source, "host", None) if source else None) or None
    event_type = raw.type if raw.type in ("Normal", "Warning") else "Normal"
    reason = raw.reason or ""
    return Event(
        id=f"{meta.uid}:{count}",
        timestamp=_iso(stamp) or iso(datetime.now(UTC)),
        node=node,
        object=f"{kind}/{name}",
        namespace=getattr(involved, "namespace", None) or getattr(meta, "namespace", None) or "",
        reason=reason,
        message=(raw.message or "").strip(),
        type=event_type,
        severity=severity_for(reason, event_type),
        component=component,
        category=categorize(reason, component),
        isAksAutoRepair=is_aks_auto_repair(component),
        source="live",
    )


def parse_pod(raw: Any) -> Pod:
    statuses = getattr(raw.status, "container_statuses", None) or []
    phase = "Terminating" if raw.metadata.deletion_timestamp else (raw.status.phase or "Unknown")
    ready = phase == "Running" and bool(statuses) and all(s.ready for s in statuses)
    return Pod(
        name=raw.metadata.name,
        namespace=raw.metadata.namespace,
        scenario=pod_scenario(raw.metadata.namespace),
        node=getattr(raw.spec, "node_name", None),
        phase=phase,
        ready=ready,
        restarts=sum(s.restart_count or 0 for s in statuses),
        startedAt=_iso(getattr(raw.status, "start_time", None)),
        source="live",
    )


def _quantity(value: str) -> float:
    from kubernetes.utils import parse_quantity

    return float(parse_quantity(value))


class LiveCollector:
    """Wraps CoreV1Api/AppsV1Api/PolicyV1Api/CustomObjectsApi (any duck-typed fakes work)."""

    def __init__(self, core: Any, apps: Any, policy: Any, custom: Any | None = None):
        self.core = core
        self.apps = apps
        self.policy = policy
        self.custom = custom
        self._cache: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def _cached(self, key: str, fn: Callable[[], Any]) -> Any:
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < CACHE_TTL_SECONDS:
                return hit[1]
        value = fn()
        with self._lock:
            self._cache[key] = (time.monotonic(), value)
        return value

    def raw_nodes(self) -> list[Any]:
        return self._cached("nodes", lambda: self.core.list_node().items)

    def raw_pods(self) -> list[Any]:
        return self._cached("pods", lambda: self.core.list_pod_for_all_namespaces().items)

    def pods(self, namespace: str | None = None) -> list[Pod]:
        pods = [parse_pod(p) for p in self.raw_pods()]
        if namespace:
            pods = [p for p in pods if p.namespace == namespace]
        return sorted(pods, key=lambda p: (p.namespace, p.name))

    def events(self, limit: int = 500) -> list[Event]:
        raw = self._cached("events", lambda: self.core.list_event_for_all_namespaces(limit=limit).items)
        return sort_events([parse_event(e) for e in raw])

    def node_metrics(self) -> dict[str, tuple[float, float]]:
        """Maps node -> (cpu%, mem%) from metrics.k8s.io; empty when the API is unavailable."""
        if self.custom is None:
            return {}

        def fetch() -> dict[str, tuple[float, float]]:
            try:
                items = self.custom.list_cluster_custom_object("metrics.k8s.io", "v1beta1", "nodes").get("items", [])
            except Exception as exc:  # metrics-server missing / forbidden -> null metrics
                log.info("node metrics unavailable", extra={"error": str(exc)[:200]})
                return {}
            allocatable = {n.metadata.name: n.status.allocatable or {} for n in self.raw_nodes()}
            result: dict[str, tuple[float, float]] = {}
            for item in items:
                name = item["metadata"]["name"]
                alloc = allocatable.get(name)
                if not alloc or "cpu" not in alloc or "memory" not in alloc:
                    continue
                usage = item.get("usage", {})
                try:
                    cpu = _quantity(usage["cpu"]) / _quantity(alloc["cpu"]) * 100
                    mem = _quantity(usage["memory"]) / _quantity(alloc["memory"]) * 100
                except (KeyError, ValueError, ZeroDivisionError):
                    continue
                result[name] = (round(cpu, 1), round(mem, 1))
            return result

        return self._cached("node_metrics", fetch)

    def nodes(self, events: list[Event] | None = None, now: datetime | None = None) -> list[Node]:
        now = now or datetime.now(UTC)
        events = events if events is not None else self.events()
        pods = self.raw_pods()
        metrics = self.node_metrics()
        per_node: dict[str, dict[str, int]] = {}
        for pod in pods:
            node_name = getattr(pod.spec, "node_name", None)
            if not node_name or pod.metadata.deletion_timestamp or pod.status.phase in ("Succeeded", "Failed"):
                continue
            counts = per_node.setdefault(node_name, {"total": 0, "a": 0, "b": 0})
            counts["total"] += 1
            scenario = pod_scenario(pod.metadata.namespace)
            if scenario in ("a", "b"):
                counts[scenario] += 1

        result: list[Node] = []
        for raw in sorted(self.raw_nodes(), key=lambda n: n.metadata.name):
            name = raw.metadata.name
            labels = raw.metadata.labels or {}
            ready_cond = next((c for c in (raw.status.conditions or []) if c.type == "Ready"), None)
            if ready_cond is None:
                status = "Unknown"
            else:
                status = "Ready" if ready_cond.status == "True" else "NotReady"
            repair, recovered = derive_repair_state(events, name, now)
            if repair:
                status = "Repairing"
            elif recovered and status == "Ready":
                status = "Recovered"
            counts = per_node.get(name, {})
            cpu_mem = metrics.get(name)
            result.append(
                Node(
                    name=name,
                    zone=labels.get(ZONE_LABEL),
                    vmSku=next((labels[k] for k in SKU_LABELS if k in labels), None),
                    status=status,
                    kubeletVersion=getattr(raw.status.node_info, "kubelet_version", None) if raw.status.node_info else None,
                    cpuPct=cpu_mem[0] if cpu_mem else None,
                    memPct=cpu_mem[1] if cpu_mem else None,
                    podCount=counts.get("total", 0),
                    appReplicas=AppReplicas(a=counts.get("a", 0), b=counts.get("b", 0)),
                    readyTransitionTime=_iso(ready_cond.last_transition_time) if ready_cond else None,
                    unschedulable=bool(getattr(raw.spec, "unschedulable", False)),
                    taints=[format_taint(t) for t in (raw.spec.taints or [])],
                    activeRepair=ActiveRepair(**repair) if repair else None,
                    source="live",
                )
            )
        return result

    def kubernetes_version(self) -> str | None:
        versions = sorted(
            {n.status.node_info.kubelet_version for n in self.raw_nodes() if n.status.node_info}, reverse=True
        )
        return versions[0] if versions else None

    def replicas(self) -> dict[str, dict[str, int]]:
        """Desired/available replicas of deployment demo-app in each scenario namespace."""
        out: dict[str, dict[str, int]] = {}
        for key, ns in SCENARIO_NAMESPACES.items():
            desired = available = 0
            try:
                items = self._cached(f"deploy:{ns}", lambda ns=ns: self.apps.list_namespaced_deployment(ns).items)
            except Exception as exc:
                log.warning("deployment lookup failed", extra={"namespace": ns, "error": str(exc)[:200]})
                items = []
            for dep in items:
                if dep.metadata.name == "demo-app":
                    desired = dep.spec.replicas or 0
                    available = dep.status.available_replicas or 0
            out[key] = {"desired": desired, "available": available}
        return out

    def pdbs(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for key, ns in SCENARIO_NAMESPACES.items():
            try:
                items = self._cached(
                    f"pdb:{ns}", lambda ns=ns: self.policy.list_namespaced_pod_disruption_budget(ns).items
                )
            except Exception as exc:
                log.warning("pdb lookup failed", extra={"namespace": ns, "error": str(exc)[:200]})
                continue
            for pdb in items:
                out[key] = {
                    "name": pdb.metadata.name,
                    "minAvailable": getattr(pdb.spec, "min_available", None),
                    "disruptionsAllowed": getattr(pdb.status, "disruptions_allowed", None),
                    "currentHealthy": getattr(pdb.status, "current_healthy", None),
                    "desiredHealthy": getattr(pdb.status, "desired_healthy", None),
                }
        return out


def build_collector() -> LiveCollector:
    """Creates a collector from in-cluster or local kubeconfig; raises LiveUnavailable otherwise."""
    try:
        from kubernetes import client, config
    except ImportError as exc:  # pragma: no cover
        raise LiveUnavailable(f"kubernetes client not installed: {exc}") from exc
    try:
        try:
            config.load_incluster_config()
        except config.ConfigException:
            config.load_kube_config()
        api = client.ApiClient()
        collector = LiveCollector(
            client.CoreV1Api(api), client.AppsV1Api(api), client.PolicyV1Api(api), client.CustomObjectsApi(api)
        )
        collector.core.list_node(limit=1)  # connectivity + RBAC probe
        return collector
    except Exception as exc:
        raise LiveUnavailable(f"cannot reach Kubernetes API: {str(exc)[:200]}") from exc


__all__ = ["LiveCollector", "LiveUnavailable", "SYSTEM_NAMESPACES", "build_collector", "parse_event", "parse_pod"]
