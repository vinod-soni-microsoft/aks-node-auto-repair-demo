"""Data providers (live / simulation / replay) behind one interface, plus snapshot assembly."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from datetime import UTC, datetime
from typing import Any

from .config import Settings
from .event_store import EventStore
from .events import derive_repair_state, iso, parse_ts, sort_events
from .kube_live import LiveCollector, LiveUnavailable, build_collector
from .lifecycle import build_lifecycle
from .metrics import (
    LoadgenUnavailable,
    build_overview,
    empty_stats,
    fetch_loadgen_stats,
    normalize_stats,
)
from .models import ActiveRepair, Event, Node, Overview, Pod
from .recordings import RecordingStore, ReplayEngine
from .simulation import SIM_LABEL, SimulationEngine
from .timeline import build_timeline

log = logging.getLogger("app.providers")
RETRY_CONNECT_SECONDS = 10


class ReplicaHistory:
    """Samples of desired/available replicas collected while live views are requested."""

    def __init__(self, maxlen: int = 3600):
        self._items: deque[tuple[str, dict[str, Any]]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def record(self, replicas: dict[str, dict[str, int]]) -> None:
        stamp = iso(datetime.now(UTC))
        with self._lock:
            if self._items and self._items[-1][0] == stamp:
                return
            self._items.append((stamp, {"a": dict(replicas["a"]), "b": dict(replicas["b"])}))

    def series(self, window: int) -> list[dict[str, Any]]:
        cutoff = time.time() - window
        with self._lock:
            return [{"t": t, **v} for t, v in self._items if (parse_ts(t) or datetime.now(UTC)).timestamp() >= cutoff]


class AppContext:
    """Process-wide state of the dashboard-api."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.events = EventStore(settings.event_store_dir)
        self.recordings = RecordingStore(settings.recordings_dir)
        self.simulation = SimulationEngine(seed=settings.simulation_seed)
        self.replay = ReplayEngine()
        self.replica_history = ReplicaHistory()
        self._collector: LiveCollector | None = None
        self._live_error: str | None = None
        self._last_attempt = 0.0
        self._lock = threading.Lock()

    def live_collector(self) -> LiveCollector:
        with self._lock:
            if self._collector is not None:
                return self._collector
        if not self.settings.live_enabled:
            raise LiveUnavailable("live mode disabled (LIVE_ENABLED=false)")
        with self._lock:
            if self._collector is not None:
                return self._collector
            if self._live_error and time.monotonic() - self._last_attempt < RETRY_CONNECT_SECONDS:
                raise LiveUnavailable(self._live_error)
            self._last_attempt = time.monotonic()
            try:
                self._collector = build_collector()
                self._live_error = None
                log.info("live Kubernetes collector ready")
                return self._collector
            except LiveUnavailable as exc:
                self._live_error = exc.reason
                log.warning("live mode unavailable", extra={"reason": exc.reason})
                raise

    def live_status(self) -> tuple[bool, str | None]:
        try:
            self.live_collector()
            return True, None
        except LiveUnavailable as exc:
            return False, exc.reason

    def set_collector(self, collector: LiveCollector | None) -> None:
        """Test hook / explicit injection."""
        with self._lock:
            self._collector = collector
            self._live_error = None


class LiveProvider:
    mode = "live"
    label: str | None = None
    simulated = False

    def __init__(self, ctx: AppContext, collector: LiveCollector):
        self.ctx = ctx
        self.collector = collector

    def now(self) -> datetime:
        return datetime.now(UTC)

    def events(self) -> list[Event]:
        fresh = self.collector.events()
        self.ctx.events.append_many(fresh)
        merged = {e.id: e for e in self.ctx.events.read(days=7)}
        merged.update({e.id: e for e in fresh})
        return sort_events(list(merged.values()))

    def nodes(self, events: list[Event] | None = None) -> list[Node]:
        return self.collector.nodes(events if events is not None else self.events())

    def pods(self, namespace: str | None = None) -> list[Pod]:
        return self.collector.pods(namespace)

    def replicas(self) -> dict[str, dict[str, int]]:
        replicas = self.collector.replicas()
        self.ctx.replica_history.record(replicas)
        return replicas

    def kubernetes_version(self) -> str | None:
        return self.collector.kubernetes_version()

    def metrics(self, window: int) -> dict[str, Any]:
        try:
            stats = normalize_stats(fetch_loadgen_stats(self.ctx.settings.loadgen_url, window), window, "live")
        except LoadgenUnavailable as exc:
            stats = empty_stats(window, "live", str(exc))
        if not stats.get("replicas"):
            stats["replicas"] = self.ctx.replica_history.series(window)
        stats["pdb"] = self.collector.pdbs()
        return stats


class SimulationProvider:
    mode = "simulation"
    label = SIM_LABEL
    simulated = True

    def __init__(self, engine: SimulationEngine):
        self.engine = engine

    def now(self) -> datetime:
        return self.engine.now()

    def events(self) -> list[Event]:
        return self.engine.events()

    def nodes(self, events: list[Event] | None = None) -> list[Node]:
        return self.engine.nodes()

    def pods(self, namespace: str | None = None) -> list[Pod]:
        return self.engine.pods(namespace)

    def replicas(self) -> dict[str, dict[str, int]]:
        return self.engine.replicas()

    def kubernetes_version(self) -> str | None:
        return self.engine.kubernetes_version()

    def metrics(self, window: int) -> dict[str, Any]:
        return self.engine.metrics(window)


class ReplayProvider:
    mode = "replay"

    def __init__(self, recording: dict[str, Any], cursor: datetime):
        self.recording = recording
        self.cursor = cursor
        self.simulated = recording.get("capturedFrom") == "simulation"
        self.label = (
            f"REPLAY of recording '{recording.get('name')}' captured from {recording.get('capturedFrom')}"
            + (" - the underlying data is SIMULATED, not real AKS behaviour" if self.simulated else "")
        )

    def now(self) -> datetime:
        return self.cursor

    def events(self) -> list[Event]:
        events = []
        for raw in self.recording.get("events", []):
            ts = parse_ts(raw.get("timestamp"))
            if ts is not None and ts <= self.cursor:
                events.append(Event.model_validate({**raw, "source": "replay"}))
        return sort_events(events)

    def _entry(self) -> dict[str, Any]:
        history = self.recording.get("nodeHistory") or []
        chosen = None
        for entry in history:
            t = parse_ts(entry.get("t"))
            if t is not None and t <= self.cursor:
                chosen = entry
        if chosen is None and history:
            chosen = history[0]
        return chosen or {
            "nodes": self.recording.get("nodes", []), "pods": self.recording.get("pods", []),
            "replicas": self.recording.get("replicas") or {"a": {"desired": 0, "available": 0}, "b": {"desired": 0, "available": 0}},
        }

    def nodes(self, events: list[Event] | None = None) -> list[Node]:
        nodes = [Node.model_validate({**n, "source": "replay"}) for n in self._entry().get("nodes", [])]
        history = self.recording.get("nodeHistory") or []
        if self.recording.get("capturedFrom") == "live" and len(history) <= 1:
            # A live capture stores a single node snapshot (taken at capture time). Derive each node's status at the
            # replay cursor from the REAL recorded events instead of showing the end state for the whole replay.
            events = events if events is not None else self.events()
            for node in nodes:
                transitions = [e for e in events if e.node == node.name and e.reason in ("NodeNotReady", "NodeReady")]
                last = max(transitions, key=lambda e: e.timestamp).reason if transitions else None
                repair, recovered = derive_repair_state(events, node.name, self.cursor)
                node.activeRepair = ActiveRepair(**repair) if repair else None
                if repair:
                    node.status = "Repairing"
                elif last == "NodeNotReady":
                    node.status = "NotReady"
                elif last == "NodeReady":
                    node.status = "Recovered" if recovered else "Ready"
                else:
                    node.status = "Ready"
        return nodes

    def pods(self, namespace: str | None = None) -> list[Pod]:
        pods = [Pod.model_validate({**p, "source": "replay"}) for p in self._entry().get("pods", [])]
        return [p for p in pods if not namespace or p.namespace == namespace]

    def replicas(self) -> dict[str, dict[str, int]]:
        return self._entry().get("replicas") or {"a": {"desired": 0, "available": 0}, "b": {"desired": 0, "available": 0}}

    def kubernetes_version(self) -> str | None:
        nodes = self._entry().get("nodes", [])
        return nodes[0].get("kubeletVersion") if nodes else None

    def metrics(self, window: int) -> dict[str, Any]:
        recorded = self.recording.get("metrics") or {}
        finished = self.cursor >= (parse_ts(self.recording.get("endTime")) or self.cursor)
        stats = empty_stats(window, "replay")
        stats.update({k: recorded.get(k) for k in ("running", "rps", "timeoutSeconds", "startedAt") if k in recorded})
        stats["running"] = False
        cutoff = self.cursor.timestamp() - window
        for key in ("a", "b"):
            target = (recorded.get("targets") or {}).get(key) or {}
            series = [
                s for s in target.get("series", [])
                if cutoff <= (parse_ts(s["t"]) or self.cursor).timestamp() <= self.cursor.timestamp()
            ]
            total = sum(s["total"] for s in series)
            success = sum(s["success"] for s in series)
            lat = [(s["avgLatencyMs"], s["total"]) for s in series if s.get("avgLatencyMs") is not None and s["total"]]
            p95s = [s["p95LatencyMs"] for s in series if s.get("p95LatencyMs") is not None]
            stats["targets"][key] = {
                "total": total, "success": success, "failed": total - success,
                "availabilityPct": round(success / total * 100, 3) if total else None,
                "avgLatencyMs": round(sum(v * w for v, w in lat) / sum(w for _, w in lat), 1) if lat else None,
                "p95LatencyMs": max(p95s) if p95s else None,
                "statusCodes": {"200": success, "503": 0, "timeout": 0, "error": 0, "unclassified": total - success},
                "podsSeen": target.get("podsSeen", {}) if finished else {}, "series": series,
            }
        stats["replicas"] = [
            r for r in recorded.get("replicas", [])
            if cutoff <= (parse_ts(r["t"]) or self.cursor).timestamp() <= self.cursor.timestamp()
        ]
        stats["capturedFrom"] = self.recording.get("capturedFrom")
        return stats


def overview_for(provider: Any, settings: Settings, window: int = 300, stats: dict[str, Any] | None = None,
                 nodes: list[Node] | None = None, subscription_name: str | None = None) -> Overview:
    stats = stats or provider.metrics(window)
    nodes = nodes if nodes is not None else provider.nodes()
    return build_overview(
        settings, nodes, provider.pods(), provider.replicas(), stats, provider.kubernetes_version(),
        provider.mode, window, provider.label if provider.mode != "live" else None, subscription_name,
    )


def snapshot_for(provider: Any, settings: Settings, window: int = 300, timeline_window: int = 1800) -> dict[str, Any]:
    events = provider.events()
    nodes = provider.nodes(events)
    stats = provider.metrics(window)
    pods = provider.pods()
    overview = overview_for(provider, settings, window, stats, nodes)
    timeline = build_timeline(events, nodes, stats, timeline_window, provider.mode, provider.now())
    return {
        "overview": overview.model_dump(),
        "nodes": [n.model_dump() for n in nodes],
        "pods": [p.model_dump() for p in pods],
        "events": [e.model_dump() for e in events[:50]],
        "metrics": stats,
        "timeline": [m.model_dump() for m in timeline],
        "lifecycle": build_lifecycle(events, nodes, provider.mode, provider.simulated).model_dump(),
        "mode": provider.mode,
        "label": provider.label,
    }
