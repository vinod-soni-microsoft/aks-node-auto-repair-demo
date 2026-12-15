"""TEST DOUBLE: a LiveCollector fed by in-memory fake Kubernetes objects (never a real cluster)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any


def build_collector(fakes: Any, events: list[Any] | None = None, *, with_default_events: bool = True):
    from app.kube_live import LiveCollector

    n = fakes.NODES
    now = datetime.now(UTC)
    nodes = [fakes.k_node(n[i], zone=f"eastus2-{i + 1}", transition=now - timedelta(days=2)) for i in range(3)]
    pods = [
        fakes.k_pod("loadgen-x", "aks-demo-tools", n[0]),
        fakes.k_pod("demo-a-1", "aks-demo-a", n[1]),
        *[fakes.k_pod(f"demo-b-{i}", "aks-demo-b", n[i]) for i in range(3)],
    ]
    default_events = [
        fakes.k_event("ev-1", "Scheduled", "Pod", "demo-b-0", component="default-scheduler",
                      message="Successfully assigned aks-demo-b/demo-b-0 to fake node", ts=now - timedelta(minutes=30),
                      ns="aks-demo-b"),
        fakes.k_event("ev-2", "Started", "Pod", "demo-a-1", component="kubelet", message="Started container demo-app",
                      ts=now - timedelta(minutes=29), ns="aks-demo-a", host=n[1]),
    ] if with_default_events else []
    apps = fakes.FakeApps({"aks-demo-a": [fakes.k_deployment("demo-app", 1, 1)],
                           "aks-demo-b": [fakes.k_deployment("demo-app", 3, 3)]})
    policy = fakes.FakePolicy({"aks-demo-b": [fakes.k_pdb(allowed=1)]})
    return LiveCollector(fakes.FakeCore(nodes, pods, default_events + (events or [])), apps, policy, None)
