"""Experiment lifecycle: preflight, start, phases, watchdog, rollback, emergency stop."""
from __future__ import annotations

import hmac
import logging
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from .audit import AuditLog
from .config import CHAOS_NAMESPACE, SCENARIO_NAMESPACE, RunnerSettings
from .kube import CORDON_ANNOTATION, EvictionBlocked, KubeOps
from .safety import (
    VMSS_COMMAND_REFERENCE,
    VMSS_WARNING,
    all_ok,
    confirmation_phrase,
    normalize_target,
    run_checks,
)

log = logging.getLogger("runner.engine")
PART_OF = {"app.kubernetes.io/part-of": "aks-node-auto-repair-demo"}
DEMO_NAMESPACES = tuple(SCENARIO_NAMESPACE.values())
ACTIVE_STATES = ("running", "rolling_back")


class ExperimentError(Exception):
    def __init__(self, status: int, code: str, **extra: Any):
        super().__init__(code)
        self.status = status
        self.body = {"detail": code, **extra}


class StopRequested(Exception):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Experiment:
    def __init__(self, scenario: str, node: str, target_scenario: str, max_seconds: float):
        self.id = uuid.uuid4().hex[:12]
        self.scenario = scenario
        self.node = node
        self.target_scenario = target_scenario
        self.state = "running"
        self.phases: list[dict[str, str]] = []
        self.started_at = datetime.now(UTC)
        self.deadline = self.started_at + timedelta(seconds=max_seconds)
        self.max_seconds = max_seconds
        self.rollback: dict[str, Any] = {"status": "pending", "steps": []}
        self.error: str | None = None
        self.undo: list[dict[str, Any]] = []
        self.replica_snapshot: dict[tuple[str, str], int] = {}
        self.stop_event = threading.Event()
        self.done_event = threading.Event()
        self.rollback_lock = threading.Lock()
        self.thread: threading.Thread | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "scenario": self.scenario, "targetNode": self.node, "state": self.state,
            "startedAt": self.started_at.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "deadline": self.deadline.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "maxDurationSeconds": self.max_seconds, "phases": list(self.phases),
            "rollback": {"status": self.rollback["status"], "steps": list(self.rollback["steps"])}, "error": self.error,
        }


class ExperimentManager:
    def __init__(self, kube: KubeOps, settings: RunnerSettings, audit: AuditLog):
        self.kube = kube
        self.settings = settings
        self.audit = audit
        self._lock = threading.RLock()
        self._preflights: dict[str, dict[str, Any]] = {}
        self.experiment: Experiment | None = None

    # -- helpers -------------------------------------------------------------------------
    def busy(self) -> bool:
        exp = self.experiment
        return exp is not None and exp.state in ACTIVE_STATES

    def _phase(self, exp: Experiment, name: str, message: str, **extra: Any) -> None:
        exp.phases.append({"ts": _now(), "phase": name, "message": message})
        self.audit.record("phase", experimentId=exp.id, phase=name, message=message, **extra)

    def _act(self, exp: Experiment | None, action: str, **fields: Any) -> None:
        """Audit a mutating Kubernetes call BEFORE it is made."""
        self.audit.record("kube_action", experimentId=exp.id if exp else None, kubeAction=action, **fields)

    def _wait(self, exp: Experiment, seconds: float) -> None:
        if exp.stop_event.wait(seconds):
            raise StopRequested()

    def _check_stop(self, exp: Experiment) -> None:
        if exp.stop_event.is_set():
            raise StopRequested()

    # -- preflight / start ---------------------------------------------------------------
    def preflight(self, scenario: str, target: Any, target_scenario: str = "a") -> dict[str, Any]:
        checks = run_checks(self.kube, self.settings, scenario, target, self.busy(), target_scenario)
        ok = all_ok(checks)
        node, _ = normalize_target(target)
        preflight_id = uuid.uuid4().hex
        expires = time.time() + self.settings.preflight_ttl_seconds
        with self._lock:
            self._purge_preflights()
            self._preflights[preflight_id] = {
                "scenario": scenario, "node": node, "ok": ok, "expires": expires, "used": False, "targetScenario": target_scenario,
            }
        self.audit.record("preflight", scenario=scenario, targetNode=node, ok=ok, preflightId=preflight_id,
                          failed=[c.id for c in checks if not c.ok])
        return {
            "preflightId": preflight_id, "ok": ok, "checks": [c.to_dict() for c in checks],
            "expiresAt": datetime.fromtimestamp(expires, UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "confirmationPhrase": confirmation_phrase(self.settings, node) if node else None,
        }

    def _purge_preflights(self) -> None:
        now = time.time()
        for key in [k for k, v in self._preflights.items() if v["expires"] < now - 600]:
            del self._preflights[key]

    def start(self, scenario: str, target: Any, preflight_id: str, confirmation: str, target_scenario: str = "a") -> dict[str, Any]:
        if scenario == "chaos_vmss_shutdown":
            self.audit.record("start_rejected", scenario=scenario, reason="not_implemented_in_runner")
            raise ExperimentError(501, "not_implemented_in_runner", explanation=VMSS_WARNING,
                                  reference=VMSS_COMMAND_REFERENCE)
        node, detail = normalize_target(target)
        if node is None:
            raise ExperimentError(400, "invalid_target", reason=detail)
        with self._lock:
            if self.busy():
                raise ExperimentError(409, "experiment_running")
            if not hmac.compare_digest(confirmation.encode(), confirmation_phrase(self.settings, node).encode()):
                self.audit.record("start_rejected", scenario=scenario, targetNode=node, reason="invalid_confirmation")
                raise ExperimentError(400, "invalid_confirmation", expected=confirmation_phrase(self.settings, node))
            record = self._preflights.get(preflight_id)
            if record is None:
                raise ExperimentError(400, "invalid_preflight")
            if record["used"]:
                raise ExperimentError(409, "preflight_already_used")
            if record["expires"] < time.time():
                raise ExperimentError(410, "preflight_expired")
            if record["scenario"] != scenario or record["node"] != node or not record["ok"]:
                raise ExperimentError(400, "preflight_mismatch_or_failed")
            checks = run_checks(self.kube, self.settings, scenario, node, False, target_scenario)
            if not all_ok(checks):
                self.audit.record("start_rejected", scenario=scenario, targetNode=node, reason="preflight_failed",
                                  failed=[c.id for c in checks if not c.ok])
                raise ExperimentError(412, "preflight_failed", checks=[c.to_dict() for c in checks])
            record["used"] = True
            exp = Experiment(scenario, node, target_scenario, self.settings.max_seconds(scenario))
            self.experiment = exp
            self._snapshot_replicas(exp)
            self.audit.record("start", experimentId=exp.id, scenario=scenario, targetNode=node, preflightId=preflight_id)
            self._phase(exp, "started", f"Experiment {scenario} on {node} accepted; max duration {int(exp.max_seconds)}s")
            exp.thread = threading.Thread(target=self._run, args=(exp,), name=f"experiment-{exp.id}", daemon=True)
            exp.thread.start()
            threading.Thread(target=self._watchdog, args=(exp,), name=f"watchdog-{exp.id}", daemon=True).start()
            return exp.to_dict()

    def _snapshot_replicas(self, exp: Experiment) -> None:
        for ns in DEMO_NAMESPACES:
            dep = self.kube.get_deployment(ns, "demo-app")
            if dep is not None:
                exp.replica_snapshot[(ns, "demo-app")] = dep.desired

    # -- run / watchdog ------------------------------------------------------------------
    def _run(self, exp: Experiment) -> None:
        try:
            {"pod_failure": self._pod_failure, "cordon_drain": self._cordon_drain, "node_kubelet_stop": self._kubelet_stop}[
                exp.scenario](exp)
            outcome = "completed"
        except StopRequested:
            outcome = "stopped"
        except Exception as exc:
            log.exception("experiment failed", extra={"experimentId": exp.id})
            exp.error = f"{type(exc).__name__}: {str(exc)[:300]}"
            self._phase(exp, "error", exp.error)
            outcome = "failed"
        if outcome != "stopped" or exp.rollback["status"] == "pending":
            self._rollback(exp, reason=outcome)
        self._phase(exp, "finished", f"Experiment finished: {outcome}")
        with self._lock:
            if exp.state in ACTIVE_STATES:
                exp.state = outcome
        exp.done_event.set()

    def _watchdog(self, exp: Experiment) -> None:
        if exp.done_event.wait(exp.max_seconds):
            return
        self._phase(exp, "watchdog-timeout", f"Maximum duration of {int(exp.max_seconds)}s exceeded; triggering rollback")
        exp.error = "max_duration_exceeded"
        self._emergency(exp, "watchdog")

    # -- stop / rollback -----------------------------------------------------------------
    def stop(self) -> dict[str, Any]:
        """Emergency stop. Always allowed and idempotent."""
        self.audit.record("stop_requested")
        exp = self.experiment
        if exp is None or exp.state not in ACTIVE_STATES:
            swept = self._failsafe_sweep()
            result = exp.to_dict() if exp else {"state": "idle", "phases": [], "rollback": {"status": "not_needed", "steps": []}}
            result["note"] = "no experiment running; failsafe sweep executed" if swept is not None else "no experiment running"
            result["sweep"] = swept
            return result
        self._emergency(exp, "emergency-stop")
        return exp.to_dict()

    def _emergency(self, exp: Experiment, reason: str) -> None:
        exp.stop_event.set()
        if exp.thread and exp.thread is not threading.current_thread():
            exp.thread.join(timeout=self.settings.stop_join_seconds)
        self._rollback(exp, reason=reason)
        with self._lock:
            if exp.state in ACTIVE_STATES:
                exp.state = "stopped"
        exp.done_event.set()

    def _failsafe_sweep(self) -> list[str] | None:
        """With no active experiment: uncordon nodes this runner cordoned and remove leftover fault pods."""
        done: list[str] = []
        try:
            for node in self.kube.list_nodes():
                if node.unschedulable and node.annotations.get(CORDON_ANNOTATION):
                    self._act(None, "uncordon", node=node.name, source="failsafe_sweep")
                    self.kube.set_unschedulable(node.name, False)
                    done.append(f"uncordoned {node.name}")
            fault = [p for p in self.kube.list_pods(CHAOS_NAMESPACE, label_selector="aks-demo/chaos=kubelet-fault")]
            for pod in fault:
                self._act(None, "delete_pod", namespace=CHAOS_NAMESPACE, pod=pod.name, source="failsafe_sweep")
                self.kube.delete_pod(CHAOS_NAMESPACE, pod.name)
                done.append(f"deleted fault pod {pod.name}")
        except Exception as exc:
            log.warning("failsafe sweep failed", extra={"error": str(exc)[:200]})
            return [f"sweep error: {str(exc)[:150]}"]
        return done

    def _rollback(self, exp: Experiment, reason: str) -> None:
        with exp.rollback_lock:
            if exp.rollback["status"] in ("done", "partial", "failed", "not_needed"):
                return
            exp.state = "rolling_back" if exp.state in ACTIVE_STATES else exp.state
            exp.rollback["status"] = "running"
            self.audit.record("rollback_start", experimentId=exp.id, reason=reason)
            partial = failed = False
            steps = exp.rollback["steps"]

            def step(name: str, outcome: str, ok: bool = True) -> None:
                nonlocal failed
                steps.append({"ts": _now(), "step": name, "outcome": outcome, "ok": ok})
                self.audit.record("rollback_step", experimentId=exp.id, step=name, outcome=outcome, ok=ok)
                failed = failed or not ok

            for undo in reversed(exp.undo):
                try:
                    kind = undo["type"]
                    if kind == "uncordon":
                        self._act(exp, "uncordon", node=undo["node"])
                        self.kube.set_unschedulable(undo["node"], False)
                        step("uncordon", f"node {undo['node']} uncordoned")
                    elif kind == "kubelet_recovery":
                        partial = self._kubelet_recovery(exp, undo, step) or partial
                    elif kind == "delete_chaos_pods":
                        self._delete_chaos_pods(exp, undo, step)
                except Exception as exc:
                    step(undo.get("type", "unknown"), f"error: {str(exc)[:200]}", ok=False)
            try:
                for (ns, name), desired in exp.replica_snapshot.items():
                    dep = self.kube.get_deployment(ns, name)
                    if dep is not None and dep.desired != desired:
                        self._act(exp, "scale", namespace=ns, deployment=name, replicas=desired)
                        self.kube.scale_deployment(ns, name, desired)
                        step("restore_replicas", f"{ns}/{name} restored to {desired}")
            except Exception as exc:
                step("restore_replicas", f"error: {str(exc)[:200]}", ok=False)
            if not steps:
                step("nothing_to_roll_back", "no reversible changes were made by this scenario")
            exp.rollback["status"] = "failed" if failed else ("partial" if partial else "done")
            self.audit.record("rollback_end", experimentId=exp.id, status=exp.rollback["status"])

    # -- scenarios -----------------------------------------------------------------------
    def _pod_failure(self, exp: Experiment) -> None:
        ns = SCENARIO_NAMESPACE[exp.target_scenario]
        self._phase(exp, "selecting-pod", f"Looking for a demo-app pod in {ns}")
        pods = [p for p in self.kube.list_pods(ns, label_selector="app=demo-app") if not p.terminating and p.phase == "Running"]
        if not pods:
            raise RuntimeError(f"no running demo-app pod in {ns}")
        victim = next((p for p in pods if p.node == exp.node), pods[0])
        self._check_stop(exp)
        self._phase(exp, "deleting-pod", f"Deleting pod {ns}/{victim.name} (node {victim.node})", pod=victim.name)
        self._act(exp, "delete_pod", namespace=ns, pod=victim.name)
        self.kube.delete_pod(ns, victim.name)
        self._observe_deployment(exp, ns)

    def _observe_deployment(self, exp: Experiment, ns: str) -> None:
        self._phase(exp, "observing-recovery", f"Waiting for {ns}/demo-app available == desired")
        deadline = time.monotonic() + self.settings.observe_seconds
        while time.monotonic() < deadline:
            dep = self.kube.get_deployment(ns, "demo-app")
            if dep and dep.available == dep.desired and dep.desired > 0:
                self._phase(exp, "recovered", f"{ns}/demo-app has {dep.available}/{dep.desired} replicas available")
                return
            self._wait(exp, min(self.settings.observe_poll_seconds, 2))
        self._phase(exp, "recovery-timeout", f"{ns}/demo-app did not report full availability within {int(self.settings.observe_seconds)}s")

    def _cordon_drain(self, exp: Experiment) -> None:
        self._phase(exp, "cordoning", f"Cordoning {exp.node}")
        self._act(exp, "cordon", node=exp.node)
        exp.undo.append({"type": "uncordon", "node": exp.node})
        self.kube.set_unschedulable(exp.node, True)
        self._phase(exp, "draining", "Evicting demo pods (aks-demo-a, aks-demo-b) through the Eviction API; "
                    "PodDisruptionBudgets are respected; DaemonSet and system pods are not touched")
        deadline = time.monotonic() + self.settings.drain_timeout_seconds
        pending = {(p.namespace, p.name) for p in self.kube.list_pods(node=exp.node)
                   if p.namespace in DEMO_NAMESPACES and p.owner_kind != "DaemonSet" and not p.terminating}
        blocked_logged = False
        while pending:
            self._check_stop(exp)
            for ns, name in sorted(pending):
                try:
                    self._act(exp, "evict_pod", namespace=ns, pod=name)
                    result = self.kube.evict_pod(ns, name)
                    pending.discard((ns, name))
                    self._phase(exp, "pod-evicted", f"{ns}/{name}: {result}")
                except EvictionBlocked:
                    if not blocked_logged:
                        self._phase(exp, "eviction-blocked-by-pdb", f"{ns}/{name}: PodDisruptionBudget does not allow eviction yet; retrying")
                        blocked_logged = True
            if not pending:
                break
            if time.monotonic() > deadline:
                raise RuntimeError(f"drain timed out with {len(pending)} pod(s) still blocked")
            self._wait(exp, self.settings.eviction_retry_seconds)
        self._phase(exp, "drained", f"Drain of {exp.node} finished")
        self._phase(exp, "holding-cordoned", f"Holding node cordoned for {int(self.settings.drain_hold_seconds)}s before automatic uncordon")
        self._wait(exp, self.settings.drain_hold_seconds)

    def _fault_pod(self, exp: Experiment, name: str, kind: str, command: str) -> dict[str, Any]:
        return {
            "apiVersion": "v1", "kind": "Pod",
            "metadata": {"name": name, "namespace": CHAOS_NAMESPACE,
                         "labels": {**PART_OF, "aks-demo/chaos": kind, "aks-demo/experiment-id": exp.id}},
            "spec": {
                "nodeName": exp.node, "hostPID": True, "hostNetwork": True, "restartPolicy": "Never",
                "automountServiceAccountToken": False, "activeDeadlineSeconds": 300,
                "tolerations": [{"operator": "Exists"}],
                "containers": [{
                    "name": "nsenter", "image": self.settings.chaos_image, "command": ["sh", "-c", command],
                    "securityContext": {"privileged": True},
                }],
            },
        }

    def _kubelet_stop(self, exp: Experiment) -> None:
        if not self.settings.enable_kubelet_fault:
            raise RuntimeError("ENABLE_EXPERIMENTAL_KUBELET_FAULT is not true")
        host = "nsenter -t 1 -m -u -i -n -p --"
        restore_minutes = self.settings.kubelet_autorestore_minutes
        self._phase(exp, "fault-countdown", f"EXPERIMENTAL: kubelet on {exp.node} will be stopped in "
                    f"{int(self.settings.kubelet_countdown_seconds)}s. Use emergency stop to abort.")
        self._wait(exp, self.settings.kubelet_countdown_seconds)
        pod_name = f"aks-demo-kubelet-fault-{exp.id[:6]}"
        command = (
            f"echo '[experiment {exp.id}] scheduling host-level kubelet restore timer in {restore_minutes} min'; "
            f"{host} systemd-run --on-active={restore_minutes}m --unit=aks-demo-kubelet-restore systemctl start kubelet && "
            f"echo '[experiment {exp.id}] PHASE: stopping kubelet now' && {host} systemctl stop kubelet"
        )
        exp.undo.append({"type": "delete_chaos_pods", "pods": [pod_name]})
        exp.undo.append({"type": "kubelet_recovery", "node": exp.node})
        self._phase(exp, "creating-fault-pod", f"Creating privileged pod {CHAOS_NAMESPACE}/{pod_name} pinned to {exp.node}")
        self._act(exp, "create_pod", namespace=CHAOS_NAMESPACE, pod=pod_name, node=exp.node, privileged=True)
        self.kube.create_pod(CHAOS_NAMESPACE, self._fault_pod(exp, pod_name, "kubelet-fault", command))
        self._wait_pod_finished(exp, pod_name, self.settings.fault_pod_wait_seconds)
        phase = self.kube.get_pod_phase(CHAOS_NAMESPACE, pod_name)
        self._phase(exp, "kubelet-stop-commanded",
                    f"Fault pod phase is {phase} (the kubelet may stop before it can report completion)")
        self._observe_node(exp)

    def _wait_pod_finished(self, exp: Experiment, name: str, timeout: float) -> str | None:
        deadline = time.monotonic() + timeout
        phase = None
        while time.monotonic() < deadline:
            phase = self.kube.get_pod_phase(CHAOS_NAMESPACE, name)
            if phase in ("Succeeded", "Failed"):
                return phase
            self._wait(exp, 2)
        return phase

    def _observe_node(self, exp: Experiment) -> None:
        """Records REAL observations only: node condition changes and aks-auto-repair events read from the API."""
        self._phase(exp, "observing-node", "Watching node Ready condition and aks-auto-repair events (read-only)")
        was_not_ready = False
        seen: set[str] = set()
        while datetime.now(UTC) < exp.deadline:
            self._check_stop(exp)
            node = self.kube.get_node(exp.node)
            if node is not None:
                if node.ready is not True and not was_not_ready:
                    was_not_ready = True
                    self._phase(exp, "node-notready-observed", f"Node {exp.node} Ready condition is no longer True")
                elif node.ready is True and was_not_ready:
                    self._phase(exp, "node-ready-again", f"Node {exp.node} is Ready again")
                    return
            for event in self.kube.node_events(exp.node):
                if event.component == "aks-auto-repair" and event.uid not in seen:
                    seen.add(event.uid)
                    self._phase(exp, "aks-auto-repair-event-observed", f"{event.reason} at {event.timestamp}: {event.message}",
                                eventUid=event.uid)
            self._wait(exp, self.settings.observe_poll_seconds)

    def _kubelet_recovery(self, exp: Experiment, undo: dict[str, Any], step: Any) -> bool:
        """Returns True when recovery could not be confirmed (partial)."""
        node = self.kube.get_node(undo["node"])
        if node is not None and node.ready is True:
            step("kubelet_recovery", f"node {undo['node']} is Ready; recovery pod not required")
            return False
        name = f"aks-demo-kubelet-recover-{exp.id[:6]}"
        command = (f"echo '[experiment {exp.id}] PHASE: starting kubelet'; "
                   "nsenter -t 1 -m -u -i -n -p -- systemctl start kubelet")
        self._act(exp, "create_pod", namespace=CHAOS_NAMESPACE, pod=name, node=undo["node"], privileged=True)
        self.kube.create_pod(CHAOS_NAMESPACE, self._fault_pod(exp, name, "kubelet-recovery", command))
        deadline = time.monotonic() + self.settings.recovery_wait_seconds
        phase = None
        while time.monotonic() < deadline:
            phase = self.kube.get_pod_phase(CHAOS_NAMESPACE, name)
            if phase in ("Succeeded", "Failed"):
                break
            time.sleep(min(2, max(0.01, self.settings.recovery_wait_seconds / 10)))
        if phase == "Succeeded":
            step("kubelet_recovery", f"recovery pod {name} succeeded; kubelet start commanded")
            return False
        step("kubelet_recovery",
             f"recovery pod {name} is {phase}: a node whose kubelet is stopped cannot start pods. Recovery relies on the "
             f"host-level restore timer (aks-demo-kubelet-restore, {self.settings.kubelet_autorestore_minutes} min), AKS "
             "auto-repair, or a manual VM restart (see chaos/ scripts). The pod was left in place.", ok=True)
        undo["recovery_pod_pending"] = name
        return True

    def _delete_chaos_pods(self, exp: Experiment, undo: dict[str, Any], step: Any) -> None:
        deleted = []
        for name in undo["pods"]:
            self._act(exp, "delete_pod", namespace=CHAOS_NAMESPACE, pod=name)
            self.kube.delete_pod(CHAOS_NAMESPACE, name)
            deleted.append(name)
        recovery = f"aks-demo-kubelet-recover-{exp.id[:6]}"
        if self.kube.get_pod_phase(CHAOS_NAMESPACE, recovery) in ("Succeeded", "Failed"):
            self._act(exp, "delete_pod", namespace=CHAOS_NAMESPACE, pod=recovery)
            self.kube.delete_pod(CHAOS_NAMESPACE, recovery)
            deleted.append(recovery)
        step("delete_chaos_pods", f"deleted {', '.join(deleted)}")

    # -- reads ---------------------------------------------------------------------------
    def current(self) -> dict[str, Any]:
        if self.experiment is None:
            return {"state": "idle", "phases": [], "rollback": {"status": "not_needed", "steps": []}, "deadline": None}
        return self.experiment.to_dict()
