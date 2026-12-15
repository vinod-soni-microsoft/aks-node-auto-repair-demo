"""Deterministic scenario engine (educational simulation).

Everything produced here carries source="simulation", events come from the reporting
component "simulator" and are NEVER flagged isAksAutoRepair. State is a pure function of
(seed, scenario, elapsed seconds) so identical inputs always yield identical output.

Time is compressed: the documented AKS repair process takes minutes to ~1 hour, the simulated
one takes about 2.5 minutes (1 documented minute = 6 simulated seconds, i.e. 10x).
"""
from __future__ import annotations

import math
import random
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .events import categorize, derive_repair_state, iso, severity_for, sort_events
from .models import ActiveRepair, AppReplicas, Event, Node, Pod

TIME_COMPRESSION = 10
SIM_LABEL = (
    "SIMULATION - educational, not real AKS behaviour. Timeline compressed "
    f"{TIME_COMPRESSION}x versus the documented repair process."
)
PREFIX = "[SIMULATED] "
WARMUP_SECONDS = 120
RPS = 5
TIMEOUT_MS = 2000

NODE_NAMES = [f"aks-nodepool1-30112233-vmss00000{i}" for i in range(3)]
ZONES = ["eastus2-1", "eastus2-2", "eastus2-3"]
VM_SKU = "Standard_D2s_v7"
KUBELET_VERSION = "v1.33.0-simulated"
TARGET = 1  # node index every failure scenario hits
NS = {"a": "aks-demo-a", "b": "aks-demo-b", "tools": "aks-demo-tools"}
UNREACHABLE_TAINTS = ("node.kubernetes.io/unreachable:NoSchedule", "node.kubernetes.io/unreachable:NoExecute")

SCENARIOS = ("normal", "pod_failure", "cordon_drain", "node_failure", "auto_repair_success", "auto_repair_failure")

DESCRIPTIONS = {
    "normal": "Steady state: all nodes Ready, both scenarios serving traffic.",
    "pod_failure": "One pod of each scenario is killed. A (1 replica) dips, B (3 replicas) keeps serving.",
    "cordon_drain": "Node is cordoned and drained respecting the PDB. A dips briefly, B stays available.",
    "node_failure": "Node becomes NotReady and nothing repairs it (for comparison with auto-repair).",
    "auto_repair_success": "Node goes NotReady, then the (simulated) auto-repair reboots it and it recovers.",
    "auto_repair_failure": "Node goes NotReady; simulated reboot, reimage and redeploy all fail; manual intervention needed.",
}


@dataclass(frozen=True)
class PodSpec:
    node: int | None
    occ: int
    ready: bool
    phase: str = "Running"


@dataclass(frozen=True)
class NodeFrame:
    offset: float
    status: str = "Ready"
    unschedulable: bool = False
    repair: str | None = None
    taints: tuple[str, ...] = ()


@dataclass(frozen=True)
class AppFrame:
    offset: float
    a: PodSpec | None = PodSpec(TARGET, 0, True)
    b: tuple[PodSpec, ...] = (PodSpec(0, 0, True), PodSpec(1, 0, True), PodSpec(2, 0, True))
    a_fail: float = 0.0
    a_kind: str = "503"
    b_fail: float = 0.0
    b_kind: str = "timeout"


@dataclass(frozen=True)
class ScriptEvent:
    offset: float
    reason: str
    message: str
    node: int | None = None
    obj: str | None = None  # explicit object, e.g. "Pod/<name>"
    namespace: str = ""
    type: str = "Normal"


@dataclass(frozen=True)
class Script:
    node_frames: tuple[NodeFrame, ...]
    app_frames: tuple[AppFrame, ...]
    events: tuple[ScriptEvent, ...]


def _sfx(seed: int, key: str) -> str:
    rng = random.Random(f"{seed}:{key}")
    return "".join(rng.choice("bcdfghjklmnpqrstvwxz2456789") for _ in range(5))


class _Names:
    def __init__(self, seed: int):
        self.seed = seed

    def a(self, spec: PodSpec) -> str:
        return f"demo-app-{_sfx(self.seed, 'rs-a')}-{_sfx(self.seed, f'a-{spec.node}-{spec.occ}')}"

    def b(self, spec: PodSpec, slot: int) -> str:
        return f"demo-app-{_sfx(self.seed, 'rs-b')}-{_sfx(self.seed, f'b-{spec.node}-{spec.occ}-{slot}')}"


def _failure_script(names: _Names, repair: str | None) -> Script:
    """Shared node-failure arc; `repair` selects none / success / failure continuation."""
    a0 = PodSpec(TARGET, 0, True)
    a_dead = PodSpec(TARGET, 0, False)
    a_pending = PodSpec(None, 1, False, "Pending")
    a_sched = PodSpec(0, 1, False)
    a_new = PodSpec(0, 1, True)
    b_alive = (PodSpec(0, 0, True), PodSpec(2, 0, True))
    app = (
        AppFrame(0, a=a_dead, a_fail=1.0, a_kind="timeout", b=(*b_alive[:1], PodSpec(1, 0, True), b_alive[1]), b_fail=0.4),
        AppFrame(4, a=a_dead, a_fail=1.0, a_kind="503", b=(b_alive[0], PodSpec(1, 0, False), b_alive[1])),
        AppFrame(34, a=a_pending, a_fail=1.0, b=(b_alive[0], PodSpec(None, 1, False, "Pending"), b_alive[1])),
        AppFrame(37, a=a_sched, a_fail=1.0, b=(b_alive[0], PodSpec(2, 1, False), b_alive[1])),
        AppFrame(40, a=a_new, b=(b_alive[0], PodSpec(2, 1, True), b_alive[1])),
    )
    nodes: list[NodeFrame] = [NodeFrame(0), NodeFrame(4, "NotReady", taints=UNREACHABLE_TAINTS)]
    node_name = NODE_NAMES[TARGET]
    a_old, a_next = names.a(a0), names.a(a_new)
    b_old, b_next = names.b(PodSpec(1, 0, True), 1), names.b(PodSpec(2, 1, True), 1)
    events = [
        ScriptEvent(4, "NodeNotReady", f"Node {node_name} status is now: NodeNotReady", TARGET, type="Warning"),
        ScriptEvent(34, "TaintManagerEviction", f"Marking pod {NS['a']}/{a_old} for deletion", TARGET,
                    f"Pod/{a_old}", NS["a"], "Warning"),
        ScriptEvent(34, "TaintManagerEviction", f"Marking pod {NS['b']}/{b_old} for deletion", TARGET,
                    f"Pod/{b_old}", NS["b"], "Warning"),
        ScriptEvent(37, "Scheduled", f"Successfully assigned {NS['a']}/{a_next} to {NODE_NAMES[0]}", 0,
                    f"Pod/{a_next}", NS["a"]),
        ScriptEvent(37, "Scheduled", f"Successfully assigned {NS['b']}/{b_next} to {NODE_NAMES[2]}", 2,
                    f"Pod/{b_next}", NS["b"]),
        ScriptEvent(40, "Started", "Started container demo-app", 0, f"Pod/{a_next}", NS["a"]),
        ScriptEvent(40, "Started", "Started container demo-app", 2, f"Pod/{b_next}", NS["b"]),
    ]
    if repair == "success":
        nodes += [
            NodeFrame(36, "Repairing", repair="reboot", taints=UNREACHABLE_TAINTS),
            NodeFrame(52, "NotReady", taints=UNREACHABLE_TAINTS),
            NodeFrame(56, "Recovered"),
        ]
        events += [
            ScriptEvent(36, "NodeRebootStart", f"Node {node_name} reboot started (simulated repair action)", TARGET),
            ScriptEvent(52, "NodeRebootEnd", f"Node {node_name} reboot finished (simulated)", TARGET),
            ScriptEvent(56, "NodeReady", f"Node {node_name} status is now: NodeReady", TARGET),
        ]
    elif repair == "failure":
        nodes += [
            NodeFrame(36, "Repairing", repair="reboot", taints=UNREACHABLE_TAINTS),
            NodeFrame(54, "NotReady", taints=UNREACHABLE_TAINTS),
            NodeFrame(60, "Repairing", repair="reimage", taints=UNREACHABLE_TAINTS),
            NodeFrame(90, "NotReady", taints=UNREACHABLE_TAINTS),
            NodeFrame(96, "Repairing", repair="redeploy", taints=UNREACHABLE_TAINTS),
            NodeFrame(126, "NotReady", taints=UNREACHABLE_TAINTS),
            NodeFrame(140, "Repairing", repair="reboot", taints=UNREACHABLE_TAINTS),
            NodeFrame(158, "NotReady", taints=UNREACHABLE_TAINTS),
        ]
        events += [
            ScriptEvent(36, "NodeRebootStart", f"Node {node_name} reboot started (simulated repair action)", TARGET),
            ScriptEvent(54, "NodeRebootError", f"Node {node_name} still unhealthy after reboot (simulated)", TARGET,
                        type="Warning"),
            ScriptEvent(60, "NodeReimageStart", f"Node {node_name} reimage started (simulated)", TARGET),
            ScriptEvent(90, "NodeReimageError", f"Node {node_name} still unhealthy after reimage (simulated)", TARGET,
                        type="Warning"),
            ScriptEvent(96, "NodeRedeployStart", f"Node {node_name} redeploy started (simulated)", TARGET),
            ScriptEvent(126, "NodeRedeployError", f"Node {node_name} still unhealthy after redeploy (simulated)",
                        TARGET, type="Warning"),
            ScriptEvent(140, "NodeRebootStart",
                        f"Node {node_name} reboot started, retry of the repair sequence (simulated)", TARGET),
            ScriptEvent(158, "NodeRebootError", f"Node {node_name} still unhealthy after retry (simulated)", TARGET,
                        type="Warning"),
            ScriptEvent(165, "SimulatedManualInterventionRequired",
                        f"Simulated repair attempts did not restore {node_name}; manual intervention required",
                        TARGET, type="Warning"),
        ]
    return Script(tuple(nodes), app, tuple(events))


def build_script(scenario: str, seed: int) -> Script:
    names = _Names(seed)
    node = NODE_NAMES[TARGET]
    if scenario == "normal":
        return Script((NodeFrame(0),), (AppFrame(0),), ())
    if scenario == "pod_failure":
        a_old, a_new = PodSpec(TARGET, 0, False, "Terminating"), PodSpec(TARGET, 1, True)
        b_old, b_new = PodSpec(1, 0, False, "Terminating"), PodSpec(1, 1, True)
        app = (
            AppFrame(0, a=a_old, a_fail=1.0, b=(PodSpec(0, 0, True), b_old, PodSpec(2, 0, True))),
            AppFrame(1, a=PodSpec(TARGET, 1, False, "Pending"), a_fail=1.0,
                     b=(PodSpec(0, 0, True), PodSpec(1, 1, False, "Pending"), PodSpec(2, 0, True))),
            AppFrame(6, a=a_new, b=(PodSpec(0, 0, True), b_new, PodSpec(2, 0, True))),
        )
        a0, a1 = names.a(PodSpec(TARGET, 0, True)), names.a(a_new)
        b0, b1 = names.b(PodSpec(1, 0, True), 1), names.b(b_new, 1)
        events = (
            ScriptEvent(0, "Killing", "Stopping container demo-app", TARGET, f"Pod/{a0}", NS["a"]),
            ScriptEvent(0, "Killing", "Stopping container demo-app", TARGET, f"Pod/{b0}", NS["b"]),
            ScriptEvent(1, "Scheduled", f"Successfully assigned {NS['a']}/{a1} to {node}", TARGET, f"Pod/{a1}", NS["a"]),
            ScriptEvent(1, "Scheduled", f"Successfully assigned {NS['b']}/{b1} to {node}", TARGET, f"Pod/{b1}", NS["b"]),
            ScriptEvent(5, "Started", "Started container demo-app", TARGET, f"Pod/{a1}", NS["a"]),
            ScriptEvent(6, "Started", "Started container demo-app", TARGET, f"Pod/{b1}", NS["b"]),
        )
        return Script((NodeFrame(0),), app, events)
    if scenario == "cordon_drain":
        base_b = (PodSpec(0, 0, True), PodSpec(1, 0, True), PodSpec(2, 0, True))
        app = (
            AppFrame(0),
            AppFrame(2, a=PodSpec(None, 1, False, "Pending"), a_fail=1.0, b=base_b),
            AppFrame(4, a=PodSpec(None, 1, False, "Pending"), a_fail=1.0,
                     b=(PodSpec(0, 0, True), PodSpec(None, 1, False, "Pending"), PodSpec(2, 0, True))),
            AppFrame(6, a=PodSpec(0, 1, False), a_fail=1.0,
                     b=(PodSpec(0, 0, True), PodSpec(2, 1, False), PodSpec(2, 0, True))),
            AppFrame(9, a=PodSpec(0, 1, True), b=(PodSpec(0, 0, True), PodSpec(2, 1, False), PodSpec(2, 0, True))),
            AppFrame(10, a=PodSpec(0, 1, True), b=(PodSpec(0, 0, True), PodSpec(2, 1, True), PodSpec(2, 0, True))),
        )
        nodes = (NodeFrame(0, unschedulable=True, taints=("node.kubernetes.io/unschedulable:NoSchedule",)),
                 NodeFrame(60))
        a0, a1 = names.a(PodSpec(TARGET, 0, True)), names.a(PodSpec(0, 1, True))
        b0, b1 = names.b(PodSpec(1, 0, True), 1), names.b(PodSpec(2, 1, True), 1)
        events = (
            ScriptEvent(0, "NodeNotSchedulable", f"Node {node} status is now: NodeNotSchedulable", TARGET),
            ScriptEvent(2, "Killing", "Evicting pod (no PodDisruptionBudget in scenario A)", TARGET, f"Pod/{a0}", NS["a"]),
            ScriptEvent(4, "Killing", "Evicting pod (PodDisruptionBudget minAvailable=2 allows one at a time)", TARGET,
                        f"Pod/{b0}", NS["b"]),
            ScriptEvent(6, "Scheduled", f"Successfully assigned {NS['a']}/{a1} to {NODE_NAMES[0]}", 0,
                        f"Pod/{a1}", NS["a"]),
            ScriptEvent(6, "Scheduled", f"Successfully assigned {NS['b']}/{b1} to {NODE_NAMES[2]}", 2,
                        f"Pod/{b1}", NS["b"]),
            ScriptEvent(9, "Started", "Started container demo-app", 0, f"Pod/{a1}", NS["a"]),
            ScriptEvent(10, "Started", "Started container demo-app", 2, f"Pod/{b1}", NS["b"]),
            ScriptEvent(60, "NodeSchedulable", f"Node {node} status is now: NodeSchedulable (uncordoned)", TARGET),
        )
        return Script(nodes, app, events)
    if scenario == "node_failure":
        return _failure_script(names, None)
    if scenario == "auto_repair_success":
        return _failure_script(names, "success")
    if scenario == "auto_repair_failure":
        return _failure_script(names, "failure")
    raise ValueError(f"unknown scenario: {scenario}")


def _frame_at(frames: tuple[Any, ...], elapsed: float) -> Any:
    current = frames[0]
    for frame in frames:
        if frame.offset <= elapsed:
            current = frame
        else:
            break
    return current


def _p95(samples: list[float]) -> float | None:
    if not samples:
        return None
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]


class SimulationEngine:
    def __init__(self, seed: int = 42, clock: Callable[[], datetime] | None = None):
        self.seed = seed
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self.reset()

    def now(self) -> datetime:
        return self._clock()

    def reset(self) -> None:
        with self._lock:
            now = self._clock()
            self.scenario = "normal"
            self.scenario_started = now
            self.history_start = now - timedelta(seconds=WARMUP_SECONDS)
            self._script = build_script("normal", self.seed)

    def set_scenario(self, scenario: str) -> None:
        if scenario not in SCENARIOS:
            raise ValueError(f"unknown scenario: {scenario}")
        with self._lock:
            self.scenario = scenario
            self.scenario_started = self._clock()
            self._script = build_script(scenario, self.seed)

    def elapsed(self, now: datetime | None = None) -> float:
        return ((now or self._clock()) - self.scenario_started).total_seconds()

    def state(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or self._clock()
        script_end = max([e.offset for e in self._script.events] + [f.offset for f in self._script.node_frames], default=0)
        return {
            "scenario": self.scenario,
            "description": DESCRIPTIONS[self.scenario],
            "startedAt": iso(self.scenario_started),
            "elapsedSeconds": round(self.elapsed(now), 1),
            "scriptDurationSeconds": script_end,
            "timeCompression": TIME_COMPRESSION,
            "seed": self.seed,
            "scenarios": list(SCENARIOS),
            "source": "simulation",
            "label": SIM_LABEL,
        }

    # -- helpers -------------------------------------------------------------------------
    def _t(self, offset: float) -> datetime:
        return self.scenario_started + timedelta(seconds=offset)

    def _node_frame(self, elapsed: float) -> NodeFrame:
        return _frame_at(self._script.node_frames, elapsed) if elapsed >= 0 else NodeFrame(-1)

    def _app_frame(self, elapsed: float) -> AppFrame:
        # Before the scenario starts (warm-up history) traffic is healthy.
        return _frame_at(self._script.app_frames, elapsed) if elapsed >= 0 else AppFrame(-1)

    def events(self, now: datetime | None = None) -> list[Event]:
        now = now or self._clock()
        elapsed = self.elapsed(now)
        events = [
            Event(
                id=f"sim-{self.scenario}-start",
                timestamp=iso(self.scenario_started),
                node=None,
                object="Simulation/engine",
                namespace="",
                reason="SimulationScenarioStarted",
                message=f"{PREFIX}Scenario '{self.scenario}' started. {DESCRIPTIONS[self.scenario]}",
                type="Normal",
                severity="info",
                component="simulator",
                category="other",
                isAksAutoRepair=False,
                source="simulation",
            )
        ]
        for idx, ev in enumerate(self._script.events):
            if ev.offset > elapsed:
                continue
            node = NODE_NAMES[ev.node] if ev.node is not None else None
            events.append(
                Event(
                    id=f"sim-{self.scenario}-{idx:02d}",
                    timestamp=iso(self._t(ev.offset)),
                    node=node,
                    object=ev.obj or (f"Node/{node}" if node else "Simulation/engine"),
                    namespace=ev.namespace,
                    reason=ev.reason,
                    message=PREFIX + ev.message,
                    type=ev.type,  # type: ignore[arg-type]
                    severity=severity_for(ev.reason, ev.type),  # type: ignore[arg-type]
                    component="simulator",
                    category=categorize(ev.reason, "simulator"),  # type: ignore[arg-type]
                    isAksAutoRepair=False,
                    source="simulation",
                )
            )
        return sort_events(events)

    def _pod_list(self, elapsed: float, now: datetime) -> list[Pod]:
        app = self._app_frame(elapsed)
        node_frame = self._node_frame(elapsed)
        names = _Names(self.seed)
        base = self._app_frame(-1)
        baseline_names = {names.a(base.a)} | {names.b(s, i) for i, s in enumerate(base.b)}
        origin = iso(self.history_start)

        def started(name: str, _unused: float) -> str:
            if name in baseline_names:
                return origin
            for frame in self._script.app_frames:
                frame_names = {names.a(frame.a)} if frame.a else set()
                frame_names |= {names.b(s, i) for i, s in enumerate(frame.b)}
                if name in frame_names:
                    return iso(self._t(frame.offset))
            return origin

        pods: list[Pod] = []
        specs: list[tuple[str, str, PodSpec]] = []
        if app.a:
            specs.append(("a", names.a(app.a), app.a))
        specs += [("b", names.b(s, i), s) for i, s in enumerate(app.b)]
        for scenario, name, spec in specs:
            pods.append(
                Pod(
                    name=name,
                    namespace=NS[scenario],
                    scenario=scenario,  # type: ignore[arg-type]
                    node=NODE_NAMES[spec.node] if spec.node is not None else None,
                    phase=spec.phase,
                    ready=spec.ready,
                    restarts=0,
                    startedAt=started(name, app.offset) if spec.phase != "Pending" else None,
                    source="simulation",
                )
            )
        for tool in ("loadgen", "dashboard-api", "dashboard-web", "experiment-runner"):
            pods.append(
                Pod(name=f"{tool}-{_sfx(self.seed, tool)}", namespace=NS["tools"], scenario="tools", node=NODE_NAMES[0],
                    phase="Running", ready=True, restarts=0, startedAt=origin, source="simulation")
            )
        for idx, node in enumerate(NODE_NAMES):
            healthy = not (idx == TARGET and node_frame.status in ("NotReady", "Repairing"))
            for ds in ("kube-proxy", "azure-cns"):
                pods.append(
                    Pod(name=f"{ds}-{_sfx(self.seed, f'{ds}-{idx}')}", namespace="kube-system", scenario="system",
                        node=node, phase="Running", ready=healthy, restarts=0, startedAt=origin, source="simulation")
                )
        for idx in (0, 2):
            pods.append(
                Pod(name=f"coredns-{_sfx(self.seed, 'coredns')}-{_sfx(self.seed, f'coredns-{idx}')}",
                    namespace="kube-system", scenario="system", node=NODE_NAMES[idx], phase="Running", ready=True,
                    restarts=0, startedAt=origin, source="simulation")
            )
        return pods

    def pods(self, namespace: str | None = None, now: datetime | None = None) -> list[Pod]:
        now = now or self._clock()
        pods = self._pod_list(self.elapsed(now), now)
        if namespace:
            pods = [p for p in pods if p.namespace == namespace]
        return sorted(pods, key=lambda p: (p.namespace, p.name))

    def nodes(self, now: datetime | None = None) -> list[Node]:
        now = now or self._clock()
        elapsed = self.elapsed(now)
        pods = self._pod_list(elapsed, now)
        frame = self._node_frame(elapsed)
        nodes: list[Node] = []
        for idx, name in enumerate(NODE_NAMES):
            on_node = [p for p in pods if p.node == name and p.phase != "Pending"]
            rng = random.Random(f"{self.seed}:load:{idx}:{int(now.timestamp()) // 10}")
            is_target = idx == TARGET
            status = frame.status if is_target else "Ready"
            down = status in ("NotReady", "Repairing")
            repair = None
            if is_target and frame.repair:
                started = max((ev.offset for ev in self._script.events
                               if ev.reason.startswith("Node") and ev.reason.endswith("Start") and ev.offset <= elapsed),
                              default=frame.offset)
                repair = ActiveRepair(action=frame.repair, startedAt=iso(self._t(started)))  # type: ignore[arg-type]
            ready_since = self.history_start
            if is_target:
                changes = [f.offset for f in self._script.node_frames if f.offset <= elapsed and f.status in ("Ready", "Recovered")]
                if status in ("Ready", "Recovered") and changes and changes[-1] > 0:
                    ready_since = self._t(changes[-1])
                elif status in ("NotReady", "Repairing"):
                    ready_since = self._t(max((f.offset for f in self._script.node_frames
                                               if f.offset <= elapsed and f.status == "NotReady"), default=0))
            nodes.append(
                Node(
                    name=name,
                    zone=ZONES[idx],
                    vmSku=VM_SKU,
                    status=status,  # type: ignore[arg-type]
                    kubeletVersion=KUBELET_VERSION,
                    cpuPct=None if down else round(18 + rng.random() * 14, 1),
                    memPct=None if down else round(38 + rng.random() * 10, 1),
                    podCount=len(on_node),
                    appReplicas=AppReplicas(
                        a=sum(1 for p in on_node if p.scenario == "a"), b=sum(1 for p in on_node if p.scenario == "b")
                    ),
                    readyTransitionTime=iso(ready_since),
                    unschedulable=frame.unschedulable if is_target else False,
                    taints=list(frame.taints) if is_target else [],
                    activeRepair=repair,
                    source="simulation",
                )
            )
        return nodes

    def replicas(self, now: datetime | None = None) -> dict[str, dict[str, int]]:
        app = self._app_frame(self.elapsed(now or self._clock()))
        return {
            "a": {"desired": 1, "available": 1 if app.a and app.a.ready else 0},
            "b": {"desired": 3, "available": sum(1 for s in app.b if s.ready)},
        }

    def kubernetes_version(self) -> str:
        return KUBELET_VERSION

    # -- metrics -------------------------------------------------------------------------
    def _bucket(self, t: datetime) -> dict[str, Any]:
        elapsed = self.elapsed(t)
        app = self._app_frame(elapsed) if elapsed >= 0 else self._app_frame(-1)
        out: dict[str, Any] = {"t": iso(t), "ts": t}
        for key, fail, kind in (("a", app.a_fail, app.a_kind), ("b", app.b_fail, app.b_kind)):
            rng = random.Random(f"{self.seed}:lat:{key}:{int(t.timestamp())}")
            failed = round(RPS * fail)
            success = RPS - failed
            base = 14 + rng.random() * 10
            avg = (success * base + failed * TIMEOUT_MS) / RPS if kind == "timeout" else (success * base + failed * 4) / RPS
            p95 = TIMEOUT_MS if failed and kind == "timeout" else base * 1.8
            out[key] = {"total": RPS, "success": success, "failed": failed, "kind": kind, "base": base,
                        "avg": round(avg, 1), "p95": round(p95, 1)}
        return out

    def metrics(self, window: int = 300, now: datetime | None = None) -> dict[str, Any]:
        now = (now or self._clock()).replace(microsecond=0)
        start = max(now - timedelta(seconds=window), self.history_start.replace(microsecond=0))
        seconds = int((now - start).total_seconds())
        buckets = [self._bucket(start + timedelta(seconds=i)) for i in range(seconds + 1)] if seconds >= 0 else []
        names = _Names(self.seed)
        targets: dict[str, Any] = {}
        for key in ("a", "b"):
            total = sum(b[key]["total"] for b in buckets)
            success = sum(b[key]["success"] for b in buckets)
            codes = {"200": success, "503": 0, "timeout": 0, "error": 0}
            pods_seen: dict[str, dict[str, Any]] = {}
            samples: list[float] = []
            for b in buckets:
                item = b[key]
                if item["failed"]:
                    codes["timeout" if item["kind"] == "timeout" else "503"] += item["failed"]
                samples += [item["base"]] * item["success"] + [float(TIMEOUT_MS)] * (item["failed"] if item["kind"] == "timeout" else 0)
                app = self._app_frame(self.elapsed(b["ts"]) if self.elapsed(b["ts"]) >= 0 else -1)
                ready = (
                    [(names.a(app.a), app.a.node)] if key == "a" and app.a and app.a.ready else
                    [(names.b(s, i), s.node) for i, s in enumerate(app.b) if s.ready] if key == "b" else []
                )
                if ready and item["success"]:
                    per, extra = divmod(item["success"], len(ready))
                    for n, (pod, node_idx) in enumerate(ready):
                        seen = pods_seen.setdefault(pod, {"node": NODE_NAMES[node_idx] if node_idx is not None else None, "count": 0})
                        seen["count"] += per + (1 if n < extra else 0)
            targets[key] = {
                "total": total,
                "success": success,
                "failed": total - success,
                "availabilityPct": round(success / total * 100, 3) if total else None,
                "avgLatencyMs": round(sum(samples) / len(samples), 1) if samples else None,
                "p95LatencyMs": round(_p95(samples), 1) if samples else None,
                "statusCodes": codes,
                "podsSeen": pods_seen,
                "series": [
                    {"t": b["t"], "total": b[key]["total"], "success": b[key]["success"], "failed": b[key]["failed"],
                     "avgLatencyMs": b[key]["avg"], "p95LatencyMs": b[key]["p95"]}
                    for b in buckets
                ],
            }
        replicas_series = []
        for b in buckets:
            app = self._app_frame(self.elapsed(b["ts"]) if self.elapsed(b["ts"]) >= 0 else -1)
            replicas_series.append({
                "t": b["t"],
                "a": {"desired": 1, "available": 1 if app.a and app.a.ready else 0},
                "b": {"desired": 3, "available": sum(1 for s in app.b if s.ready)},
            })
        return {
            "running": True,
            "rps": RPS,
            "timeoutSeconds": TIMEOUT_MS / 1000,
            "startedAt": iso(self.history_start),
            "generatedAt": iso(now),
            "windowSeconds": window,
            "targets": targets,
            "replicas": replicas_series,
            "pdb": {"b": {"name": "demo-app", "minAvailable": 2, "disruptionsAllowed": max(0, self.replicas(now)["b"]["available"] - 2)}},
            "source": "simulation",
            "label": SIM_LABEL,
        }

    def repair_state(self, node: str, now: datetime | None = None) -> Any:
        return derive_repair_state(self.events(now), node, now or self._clock(), simulated=True)
