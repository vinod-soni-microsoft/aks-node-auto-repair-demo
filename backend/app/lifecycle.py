"""Auto-repair lifecycle stages derived from observed events only.

A stage is `observed`/`in_progress` only when backed by real `aks-auto-repair` events
(live/replay of live data) or, for simulation data, by clearly labelled simulated events.
"""
from __future__ import annotations

from .events import REPAIR_REASONS, parse_ts, repair_action
from .models import Event, Lifecycle, LifecycleStage, Node

STAGE_LABELS = [
    ("healthy", "Healthy"),
    ("unhealthy", "Node unhealthy (NotReady)"),
    ("detected", "Repair detected (aks-auto-repair event)"),
    ("detection_period", "Detection period (documented: unhealthy >= 5 min)"),
    ("reboot", "Reboot"),
    ("reimage", "Reimage"),
    ("redeploy", "Redeploy (Linux)"),
    ("retry", "Retry of the sequence (documented: up to 3 times)"),
    ("recovered_or_manual", "Recovered or manual intervention"),
]
NOTE = (
    "Documented behaviour (Microsoft Learn, node auto-repair): best effort, not an SLA. Unhealthy = NotReady on "
    "consecutive checks within 10 minutes; after >= 5 minutes AKS tries reboot, then reimage, then redeploy (Linux), "
    "retrying up to 3 times; the whole process can take up to about 1 hour. Stages are marked only from observed events."
)
SIM_NOTE = "SIMULATED data: stages come from simulator events, not from AKS. " + NOTE
MANUAL_REASON = "SimulatedManualInterventionRequired"


def _secs(a: str, b: str) -> int | None:
    t0, t1 = parse_ts(a), parse_ts(b)
    return int((t1 - t0).total_seconds()) if t0 and t1 else None


def build_lifecycle(events: list[Event], nodes: list[Node], source: str, simulated: bool = False) -> Lifecycle:
    def counts(e: Event) -> bool:
        return e.reason in REPAIR_REASONS and (e.isAksAutoRepair or (simulated and e.component == "simulator"))

    ordered = sorted(events, key=lambda e: (e.timestamp, e.id))
    repair_all = [e for e in ordered if counts(e)]
    focus = repair_all[-1].node if repair_all else next((e.node for e in reversed(ordered) if e.reason == "NodeNotReady"), None)
    node_events = [e for e in ordered if e.node == focus] if focus else []
    repairs = [e for e in node_events if counts(e)]
    prefix = "SIMULATED: " if simulated else ""

    stages = {sid: LifecycleStage(id=sid, label=label, status="not_observed") for sid, label in STAGE_LABELS}

    ready_nodes = [n for n in nodes if n.status in ("Ready", "Recovered")]
    if ready_nodes:
        stages["healthy"] = stages["healthy"].model_copy(update={
            "status": "observed", "evidence": f"{prefix}{len(ready_nodes)} of {len(nodes)} nodes report Ready"})

    not_ready = next((e for e in node_events if e.reason == "NodeNotReady"), None)
    if not_ready:
        stages["unhealthy"] = stages["unhealthy"].model_copy(update={
            "status": "observed", "observedAt": not_ready.timestamp,
            "evidence": f"{prefix}{not_ready.component}: {not_ready.message}"})
    else:
        bad = next((n for n in nodes if n.status in ("NotReady", "Repairing")), None)
        if bad and bad.readyTransitionTime:
            stages["unhealthy"] = stages["unhealthy"].model_copy(update={
                "status": "observed", "observedAt": bad.readyTransitionTime,
                "evidence": f"{prefix}node {bad.name} Ready condition is not True (since {bad.readyTransitionTime})"})

    if repairs:
        first = repairs[0]
        stages["detected"] = stages["detected"].model_copy(update={
            "status": "observed", "observedAt": first.timestamp,
            "evidence": f"{prefix}{first.reason} reported by {first.component} for {first.node}"})
        if stages["unhealthy"].observedAt:
            seconds = _secs(stages["unhealthy"].observedAt, first.timestamp)
            stages["detection_period"] = stages["detection_period"].model_copy(update={
                "status": "observed", "observedAt": first.timestamp,
                "evidence": f"{prefix}{seconds}s between NotReady and the first repair event "
                            f"(documented: node must be unhealthy for at least 5 minutes first)"})
    elif stages["unhealthy"].status == "observed":
        stages["detection_period"] = stages["detection_period"].model_copy(update={
            "evidence": "Node is unhealthy but no aks-auto-repair event has been observed yet "
                        "(best effort; may never trigger, e.g. shutdown taint)"})

    for action, reasons in (("reboot", "Reboot"), ("reimage", "Reimage"), ("redeploy", "Redeploy")):
        evs = [e for e in repairs if repair_action(e.reason) == action]
        if not evs:
            continue
        last = evs[-1]
        starts = [e for e in evs if e.reason.endswith("Start")]
        done = last.reason.endswith(("End", "Error"))
        start = starts[-1] if starts else last
        evidence = f"{prefix}Node{reasons}Start at {start.timestamp}"
        if done:
            evidence += f", {last.reason} at {last.timestamp} ({_secs(start.timestamp, last.timestamp)}s)"
        stages[action] = stages[action].model_copy(update={
            "status": "observed" if done else "in_progress", "observedAt": start.timestamp, "evidence": evidence})

    reboot_starts = [e for e in repairs if e.reason == "NodeRebootStart"]
    if len(reboot_starts) >= 2:
        stages["retry"] = stages["retry"].model_copy(update={
            "status": "observed", "observedAt": reboot_starts[1].timestamp,
            "evidence": f"{prefix}repair sequence restarted ({len(reboot_starts)} reboot starts observed)"})

    recovered = False
    if repairs:
        ready_after = next((e for e in node_events if e.reason == "NodeReady" and e.timestamp >= repairs[0].timestamp), None)
        manual = next((e for e in node_events if e.reason == MANUAL_REASON), None) if simulated else None
        if ready_after:
            recovered = True
            stages["recovered_or_manual"] = stages["recovered_or_manual"].model_copy(update={
                "status": "observed", "observedAt": ready_after.timestamp,
                "evidence": f"{prefix}NodeReady at {ready_after.timestamp} after repair events"})
        elif manual:
            stages["recovered_or_manual"] = stages["recovered_or_manual"].model_copy(update={
                "status": "observed", "observedAt": manual.timestamp,
                "evidence": f"SIMULATED: {manual.message}"})
    if recovered and not repairs[-1].reason.endswith("Error"):
        for sid in ("reboot", "reimage", "redeploy", "retry"):
            if stages[sid].status == "not_observed":
                stages[sid] = stages[sid].model_copy(update={
                    "status": "skipped", "evidence": f"{prefix}node recovered before this stage was needed"})

    return Lifecycle(
        stages=[stages[sid] for sid, _ in STAGE_LABELS],
        documented=True,
        source=source,  # type: ignore[arg-type]
        simulated=simulated,
        note=SIM_NOTE if simulated else NOTE,
    )
