"""Event classification and node-repair state derivation shared by every data source."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from .models import Event

AUTO_REPAIR_COMPONENT = "aks-auto-repair"

REPAIR_ACTIONS = {"Reboot": "reboot", "Reimage": "reimage", "Redeploy": "redeploy"}
REPAIR_REASONS = {f"Node{a}{s}" for a in REPAIR_ACTIONS for s in ("Start", "End", "Error")}

_EVICTION = {"Evicted", "TaintManagerEviction", "EvictionThresholdMet", "EvictionSucceeded", "Preempting"}
_NODE = {
    "NodeNotReady", "NodeReady", "NodeNotSchedulable", "NodeSchedulable", "NodeHasSufficientMemory",
    "NodeHasNoDiskPressure", "NodeHasSufficientPID", "RegisteredNode", "RemovingNode", "DeletingNode",
    "Starting", "Rebooted", "NodeAllocatableEnforced", "ContainerGCFailed", "ImageGCFailed", "Unschedulable",
}
_SCHEDULING = {"Scheduled", "FailedScheduling", "SuccessfulCreate", "SuccessfulDelete", "ScalingReplicaSet"}
_CONTAINER = {"Pulled", "Pulling", "Created", "Started", "Killing", "BackOff", "Unhealthy", "Failed", "FailedMount"}

ERROR_REASONS = {"NodeRebootError", "NodeReimageError", "NodeRedeployError", "NodeNotReady"}


def is_aks_auto_repair(component: str | None) -> bool:
    """True only when the reporting component is exactly aks-auto-repair."""
    return (component or "").strip() == AUTO_REPAIR_COMPONENT


def categorize(reason: str, component: str | None = None) -> str:
    if reason in REPAIR_REASONS or is_aks_auto_repair(component):
        return "auto-repair"
    if reason in _EVICTION:
        return "eviction"
    if reason in _NODE:
        return "node"
    if reason in _SCHEDULING:
        return "scheduling"
    if reason in _CONTAINER:
        return "container"
    if reason.startswith("Node"):
        return "node"
    return "other"


def severity_for(reason: str, event_type: str) -> str:
    if reason.endswith("Error") or reason in ERROR_REASONS:
        return "error"
    if event_type == "Warning":
        return "warning"
    return "info"


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def repair_action(reason: str) -> str | None:
    for prefix, action in REPAIR_ACTIONS.items():
        if reason.startswith(f"Node{prefix}"):
            return action
    return None


def sort_events(events: list[Event]) -> list[Event]:
    """Newest first; id as tie-breaker keeps ordering stable."""
    return sorted(events, key=lambda e: (e.timestamp, e.id), reverse=True)


def _repair_events(events: list[Event], simulated: bool) -> list[Event]:
    def counts(e: Event) -> bool:
        if e.reason not in REPAIR_REASONS:
            return False
        return e.isAksAutoRepair or (simulated and e.component == "simulator")

    return sorted((e for e in events if counts(e)), key=lambda e: (e.timestamp, e.id))


def derive_repair_state(
    events: list[Event], node: str, now: datetime, simulated: bool = False
) -> tuple[dict[str, str] | None, bool]:
    """Returns (activeRepair, recoveredRecently) for a node from repair events only.

    A repair is active when the latest repair event for the node is a *Start event that
    is not older than 90 minutes (the documented upper bound for the whole process).
    """
    relevant = [e for e in _repair_events(events, simulated) if e.node == node]
    if not relevant:
        return None, False
    last = relevant[-1]
    last_ts = parse_ts(last.timestamp) or now
    if last.reason.endswith("Start") and now - last_ts <= timedelta(minutes=90):
        return {"action": repair_action(last.reason) or "reboot", "startedAt": last.timestamp}, False
    # The caller additionally requires the node's Ready condition to be True.
    recovered = last.reason.endswith("End") and now - last_ts <= timedelta(minutes=30)
    return None, recovered


def event_from_dict(data: dict[str, Any]) -> Event:
    return Event.model_validate(data)
