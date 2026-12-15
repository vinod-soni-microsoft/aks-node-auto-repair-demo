"""Builds recordings from the current view of a provider."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from .config import Settings
from .events import iso
from .lifecycle import build_lifecycle
from .providers import SimulationProvider
from .recordings import build_recording, slugify
from .simulation import SIM_LABEL, SimulationEngine
from .timeline import build_timeline

MAX_HISTORY_ENTRIES = 600


def _history_entry(t: datetime, nodes: list[Any], pods: list[Any], replicas: dict[str, Any]) -> dict[str, Any]:
    return {"t": iso(t), "nodes": [n.model_dump() for n in nodes], "pods": [p.model_dump() for p in pods], "replicas": replicas}


def sample_simulation_history(engine: SimulationEngine, start: datetime, end: datetime, step: int = 2) -> list[dict[str, Any]]:
    history = []
    t = start
    while t <= end and len(history) < MAX_HISTORY_ENTRIES:
        history.append(_history_entry(t, engine.nodes(t), engine.pods(None, t), engine.replicas(t)))
        t += timedelta(seconds=step)
    return history


def capture(provider: Any, settings: Settings, name: str, description: str, recording_id: str | None = None,
            window: int = 3600) -> dict[str, Any]:
    now = provider.now()
    events = provider.events()[:2000]
    nodes = provider.nodes(events)
    pods = provider.pods()
    stats = provider.metrics(window)
    timeline = build_timeline(events, nodes, stats, window, provider.mode, now)
    lifecycle = build_lifecycle(events, nodes, provider.mode, provider.simulated).model_dump()
    if isinstance(provider, SimulationProvider):
        engine = provider.engine
        history = sample_simulation_history(engine, engine.scenario_started - timedelta(seconds=10), now)
        label = SIM_LABEL
    else:
        history = [_history_entry(now, nodes, pods, provider.replicas())]
        label = "LIVE capture of real Azure/Kubernetes telemetry"
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    return build_recording(
        recording_id=recording_id or f"{slugify(name)}-{stamp}", name=name, description=description,
        captured_from=provider.mode, label=label, events=events, nodes=nodes, pods=pods, stats=stats,
        timeline=timeline, lifecycle=lifecycle, node_history=history,
        cluster={"clusterName": settings.cluster_name, "resourceGroup": settings.resource_group, "region": settings.region},
        captured_at=now,
    )
