"""Timeline markers and event-derived durations (never invented: only timestamps that exist)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from .events import REPAIR_REASONS, iso, parse_ts, repair_action
from .models import Event, Node, TimelineMarker

_NODE_MARKERS = {"NodeNotReady", "NodeReady", "NodeNotSchedulable", "NodeSchedulable"}
_EVICTION_MARKERS = {"TaintManagerEviction", "Evicted", "EvictionThresholdMet"}
_MANUAL = "SimulatedManualInterventionRequired"


def _marker_for_event(event: Event, source: str) -> TimelineMarker | None:
    reason = event.reason
    if reason in REPAIR_REASONS or reason == _MANUAL:
        kind = "repair"
    elif reason in _NODE_MARKERS:
        kind = "node_transition"
    elif reason in _EVICTION_MARKERS:
        kind = "event"
    else:
        return None
    return TimelineMarker(
        id=f"ev-{event.id}", timestamp=event.timestamp, kind=kind, label=f"{reason}", node=event.node,
        severity=event.severity, detail=f"{event.component}: {event.message}", source=source,  # type: ignore[arg-type]
    )


def _dips(stats: dict[str, Any], source: str) -> list[TimelineMarker]:
    markers: list[TimelineMarker] = []
    for key in ("a", "b"):
        series = (stats.get("targets", {}).get(key) or {}).get("series") or []
        run: list[dict[str, Any]] = []

        def flush(run: list[dict[str, Any]], recovered_at: str | None, key: str = key) -> None:
            if not run:
                return
            failed = sum(s["failed"] for s in run)
            total = sum(s["total"] for s in run)
            start = parse_ts(run[0]["t"])
            end = parse_ts(run[-1]["t"])
            seconds = int((end - start).total_seconds()) + 1 if start and end else None
            markers.append(TimelineMarker(
                id=f"dip-{key}-{run[0]['t']}", timestamp=run[0]["t"], kind="availability_dip",
                label=f"Scenario {key.upper()}: availability dip", severity="error" if failed == total else "warning",
                detail=f"{failed} of {total} requests failed over ~{seconds}s (from request counters)",
                source=source,  # type: ignore[arg-type]
            ))
            if recovered_at:
                markers.append(TimelineMarker(
                    id=f"rec-{key}-{recovered_at}", timestamp=recovered_at, kind="recovery",
                    label=f"Scenario {key.upper()}: requests succeeding again", severity="info",
                    detail="first one-second bucket without failures after the dip", source=source,  # type: ignore[arg-type]
                ))

        for bucket in series:
            if bucket.get("failed"):
                run.append(bucket)
            elif run:
                flush(run, bucket["t"])
                run = []
        flush(run, None)
    return markers


def build_timeline(
    events: list[Event], nodes: list[Node], stats: dict[str, Any], window: int, source: str, now: datetime | None = None
) -> list[TimelineMarker]:
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(seconds=window)
    markers = [m for e in events if (m := _marker_for_event(e, source))]
    markers += _dips(stats, source)
    for node in nodes:
        if node.readyTransitionTime:
            markers.append(TimelineMarker(
                id=f"nt-{node.name}-{node.readyTransitionTime}", timestamp=node.readyTransitionTime,
                kind="node_transition", label=f"{node.name}: Ready condition last transition (now {node.status})",
                node=node.name, severity="info" if node.status in ("Ready", "Recovered") else "error", source=source,  # type: ignore[arg-type]
            ))
    kept = [m for m in markers if (parse_ts(m.timestamp) or now) >= cutoff]
    unique: dict[tuple[str, str, str, str | None, str | None], TimelineMarker] = {}
    for m in kept:  # the node controller emits one NodeNotReady event per pod on the node; keep one per distinct marker
        unique.setdefault((m.timestamp, m.kind, m.label, m.node, m.detail), m)
    return sorted(unique.values(), key=lambda m: (m.timestamp, m.id))


def event_durations(events: list[Event], simulated: bool = False) -> list[dict[str, Any]]:
    """Durations computed strictly from event timestamps (NotReady->Ready, repair Start->End/Error)."""
    ordered = sorted(events, key=lambda e: (e.timestamp, e.id))
    result: list[dict[str, Any]] = []
    open_not_ready: dict[str, Event] = {}
    open_repair: dict[tuple[str, str], Event] = {}
    for ev in ordered:
        if not ev.node:
            continue
        if ev.reason == "NodeNotReady":
            open_not_ready.setdefault(ev.node, ev)
        elif ev.reason == "NodeReady" and ev.node in open_not_ready:
            start = open_not_ready.pop(ev.node)
            result.append(_duration("NotReady to Ready", ev.node, start, ev))
        elif ev.reason in REPAIR_REASONS and (ev.isAksAutoRepair or (simulated and ev.component == "simulator")):
            action = repair_action(ev.reason) or "reboot"
            key = (ev.node, action)
            if ev.reason.endswith("Start"):
                open_repair[key] = ev
            elif key in open_repair:
                start = open_repair.pop(key)
                outcome = "completed" if ev.reason.endswith("End") else "errored"
                result.append(_duration(f"{action} {outcome}", ev.node, start, ev))
    return result


def _duration(label: str, node: str, start: Event, end: Event) -> dict[str, Any]:
    t0, t1 = parse_ts(start.timestamp), parse_ts(end.timestamp)
    return {
        "label": label, "node": node, "start": start.timestamp, "end": end.timestamp,
        "seconds": int((t1 - t0).total_seconds()) if t0 and t1 else None,
        "startEventId": start.id, "endEventId": end.id,
    }


__all__ = ["build_timeline", "event_durations", "iso"]
