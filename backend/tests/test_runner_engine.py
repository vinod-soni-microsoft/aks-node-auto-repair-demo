from __future__ import annotations

import threading
import time

import pytest

from runner.audit import AuditLog
from runner.config import RunnerSettings
from runner.engine import ExperimentError, ExperimentManager
from runner.kube import NodeEvent, PodInfo
from runner.safety import confirmation_phrase, run_checks

from .fakes import CLUSTER, NODES, SUB, FakeKube

TARGET = NODES[1]
GOOD = dict(
    enabled=True, token="tok", expected_subscription_id=SUB, enable_kubelet_fault=True, kubelet_countdown_seconds=0.02,
    drain_hold_seconds=0.05, drain_timeout_seconds=1.0, eviction_retry_seconds=0.02, observe_seconds=0.3, observe_poll_seconds=0.02,
    recovery_wait_seconds=0.3, stop_join_seconds=3.0, fault_pod_wait_seconds=0.1,
)


def settings(**over) -> RunnerSettings:
    return RunnerSettings(**{**GOOD, **over})


def manager(kube=None, **over):
    kube = kube or FakeKube()
    return ExperimentManager(kube, settings(**over), AuditLog(None)), kube


def failed_ids(checks):
    return {c["id"] if isinstance(c, dict) else c.id for c in checks if not (c["ok"] if isinstance(c, dict) else c.ok)}


def wait_for(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def launch(mgr, scenario="cordon_drain", node=TARGET):
    pre = mgr.preflight(scenario, node)
    assert pre["ok"], failed_ids(pre["checks"])
    return mgr.start(scenario, node, pre["preflightId"], confirmation_phrase(mgr.settings, node))


# ------------------------------------------------------------------------------- safety checks
def test_all_checks_pass_on_healthy_cluster():
    mgr, _ = manager()
    pre = mgr.preflight("cordon_drain", TARGET)
    assert pre["ok"] and failed_ids(pre["checks"]) == set()
    ids = {c["id"] for c in pre["checks"]}
    assert {"cluster_context", "node_cluster_membership", "subscription", "single_target", "min_ready_nodes", "scenario_b_healthy",
            "pdb_allows", "no_tool_pods_on_target", "target_ready_schedulable", "no_other_experiment"} <= ids
    assert pre["confirmationPhrase"] == f"I CONFIRM {CLUSTER} {TARGET}"


@pytest.mark.parametrize("mutate,expected", [
    (lambda k, s: setattr(k, "context", "some-other-cluster"), "cluster_context"),
    (lambda k, s: [setattr(n, "provider_id", n.provider_id.replace("MC_rg-aks-autorepair-demo", "MC_rg-other")) for n in k.nodes.values()],
     "node_cluster_membership"),
    (lambda k, s: [setattr(n, "provider_id", "") for n in k.nodes.values()], "node_cluster_membership"),
    (lambda k, s: [setattr(n, "provider_id", n.provider_id.replace(SUB, "99999999-0000-0000-0000-000000000000")) for n in k.nodes.values()],
     "subscription"),
    (lambda k, s: setattr(k.nodes[NODES[2]], "ready", False), "min_ready_nodes"),
    (lambda k, s: k.deployments.update({("aks-demo-b", "demo-app"): type(k.deployments[("aks-demo-b", "demo-app")])(3, 2)}),
     "scenario_b_healthy"),
    (lambda k, s: k.deployments.pop(("aks-demo-b", "demo-app")), "scenario_b_healthy"),
    (lambda k, s: k.pdbs.update({"aks-demo-b": []}), "pdb_allows"),
    (lambda k, s: setattr(k.pdbs["aks-demo-b"][0], "disruptions_allowed", 0), "pdb_allows"),
    (lambda k, s: setattr(k.nodes[TARGET], "unschedulable", True), "target_ready_schedulable"),
    (lambda k, s: setattr(k.nodes[TARGET], "ready", False), "target_ready_schedulable"),
])
def test_each_failing_check_blocks_start(mutate, expected):
    mgr, kube = manager()
    mutate(kube, mgr.settings)
    pre = mgr.preflight("cordon_drain", TARGET)
    assert not pre["ok"] and expected in failed_ids(pre["checks"])
    with pytest.raises(ExperimentError) as exc:
        mgr.start("cordon_drain", TARGET, pre["preflightId"], confirmation_phrase(mgr.settings, TARGET))
    assert exc.value.status in (400, 412)
    assert not mgr.busy() and not any(a[0] in ("cordon", "evict", "delete_pod", "create_pod") for a in kube.actions)


def test_subscription_must_be_configured():
    mgr, _ = manager(expected_subscription_id="")
    assert "subscription" in failed_ids(mgr.preflight("cordon_drain", TARGET)["checks"])


def test_tool_pod_on_target_node_blocks():
    mgr, _ = manager()
    pre = mgr.preflight("cordon_drain", NODES[0])  # loadgen lives on node 0
    check = next(c for c in pre["checks"] if c["id"] == "no_tool_pods_on_target")
    assert not pre["ok"] and not check["ok"] and "loadgen-x" in check["detail"]


@pytest.mark.parametrize("target", [[NODES[1], NODES[2]], f"{NODES[1]},{NODES[2]}", f"{NODES[1]} {NODES[2]}", "*", "", [], "missing-node"])
def test_single_target_node_only(target):
    mgr, _ = manager()
    pre = mgr.preflight("cordon_drain", target)
    assert not pre["ok"]
    assert failed_ids(pre["checks"]) & {"single_target", "target_exists"}


def test_fewer_than_three_nodes_blocks():
    mgr, _ = manager(kube=FakeKube(ready_nodes=2))
    assert "min_ready_nodes" in failed_ids(mgr.preflight("cordon_drain", TARGET)["checks"])


def test_unknown_scenario_and_kubelet_flag():
    mgr, _ = manager()
    assert "scenario_supported" in failed_ids(mgr.preflight("format_disk", TARGET)["checks"])
    mgr, _ = manager(enable_kubelet_fault=False)
    pre = mgr.preflight("node_kubelet_stop", TARGET)
    assert "kubelet_fault_enabled" in failed_ids(pre["checks"])
    with pytest.raises(ExperimentError):
        mgr.start("node_kubelet_stop", TARGET, pre["preflightId"], confirmation_phrase(mgr.settings, TARGET))


def test_vmss_shutdown_warns_and_start_is_501():
    mgr, kube = manager()
    pre = mgr.preflight("chaos_vmss_shutdown", TARGET)
    warn = next(c for c in pre["checks"] if c["id"] == "shutdown_taint_exclusion")
    assert warn["level"] == "warning" and "node.cloudprovider.kubernetes.io/shutdown" in warn["detail"]
    assert "likely" in warn["detail"].lower() and pre["ok"]
    with pytest.raises(ExperimentError) as exc:
        mgr.start("chaos_vmss_shutdown", TARGET, pre["preflightId"], confirmation_phrase(mgr.settings, TARGET))
    assert exc.value.status == 501 and "az vmss" in exc.value.body["reference"] and "chaos/" in exc.value.body["reference"]
    assert kube.actions == []


# ------------------------------------------------------------------------------- start gating
def test_confirmation_phrase_must_match_exactly():
    mgr, kube = manager()
    pre = mgr.preflight("cordon_drain", TARGET)
    for bad in ("", "I CONFIRM", f"i confirm {CLUSTER} {TARGET}", f"I CONFIRM {CLUSTER} {NODES[2]}", f"I CONFIRM {CLUSTER} {TARGET} ",
                f"I CONFIRM other-cluster {TARGET}"):
        with pytest.raises(ExperimentError) as exc:
            mgr.start("cordon_drain", TARGET, pre["preflightId"], bad)
        assert exc.value.body["detail"] == "invalid_confirmation"
    assert kube.actions == []
    assert not pre.get("used")
    assert mgr.start("cordon_drain", TARGET, pre["preflightId"], confirmation_phrase(mgr.settings, TARGET))["state"] == "running"
    assert wait_for(lambda: mgr.current()["state"] == "completed")


def test_preflight_is_single_use_expiring_and_scenario_bound():
    mgr, _ = manager()
    started = launch(mgr)
    assert wait_for(lambda: mgr.current()["state"] == "completed")
    pre_id = next(iter(mgr._preflights))
    with pytest.raises(ExperimentError) as exc:
        mgr.start("cordon_drain", TARGET, pre_id, confirmation_phrase(mgr.settings, TARGET))
    assert exc.value.status == 409 and started["id"]
    with pytest.raises(ExperimentError) as exc:
        mgr.start("cordon_drain", TARGET, "does-not-exist", confirmation_phrase(mgr.settings, TARGET))
    assert exc.value.body["detail"] == "invalid_preflight"
    pre = mgr.preflight("pod_failure", TARGET)
    with pytest.raises(ExperimentError) as exc:  # preflight for another scenario cannot be reused
        mgr.start("cordon_drain", TARGET, pre["preflightId"], confirmation_phrase(mgr.settings, TARGET))
    assert exc.value.body["detail"] == "preflight_mismatch_or_failed"
    mgr2, _ = manager(preflight_ttl_seconds=-1)
    pre = mgr2.preflight("cordon_drain", TARGET)
    with pytest.raises(ExperimentError) as exc:
        mgr2.start("cordon_drain", TARGET, pre["preflightId"], confirmation_phrase(mgr2.settings, TARGET))
    assert exc.value.status == 410


def test_only_one_experiment_at_a_time():
    mgr, kube = manager(drain_hold_seconds=5)
    launch(mgr)
    assert mgr.busy()
    pre = mgr.preflight("pod_failure", NODES[2])
    assert "no_other_experiment" in failed_ids(pre["checks"])
    with pytest.raises(ExperimentError) as exc:
        mgr.start("pod_failure", NODES[2], pre["preflightId"], confirmation_phrase(mgr.settings, NODES[2]))
    assert exc.value.status == 409
    mgr.stop()
    assert not kube.nodes[TARGET].unschedulable


def test_start_rechecks_safety_at_start_time():
    mgr, kube = manager()
    pre = mgr.preflight("cordon_drain", TARGET)
    kube.nodes[NODES[2]].ready = False  # cluster degraded between preflight and start
    with pytest.raises(ExperimentError) as exc:
        mgr.start("cordon_drain", TARGET, pre["preflightId"], confirmation_phrase(mgr.settings, TARGET))
    assert exc.value.status == 412 and not kube.actions


# ------------------------------------------------------------------------------- scenarios
def test_pod_failure_deletes_one_pod_and_records_phases():
    mgr, kube = manager()
    launch(mgr, "pod_failure")
    assert wait_for(lambda: mgr.current()["state"] == "completed")
    deletes = [a for a in kube.actions if a[0] == "delete_pod"]
    assert deletes == [("delete_pod", "aks-demo-a", "demo-a-1")]
    cur = mgr.current()
    phases = [p["phase"] for p in cur["phases"]]
    assert phases[:3] == ["started", "selecting-pod", "deleting-pod"] and "recovered" in phases and phases[-1] == "finished"
    assert all(p["ts"].endswith("Z") for p in cur["phases"])
    assert cur["rollback"]["status"] == "done"


def test_cordon_drain_respects_pdb_and_uncordons_on_completion():
    mgr, kube = manager()
    kube.block_evictions = 2
    launch(mgr, "cordon_drain")
    assert wait_for(lambda: mgr.current()["state"] == "completed")
    names = [a[0] for a in kube.actions]
    assert names[0] == "cordon" and "evict-blocked" in names and names.count("evict") == 2 and names[-1] == "uncordon"
    assert ("evict", "kube-system", "kube-proxy-1") not in kube.actions  # DaemonSet / system pods untouched
    phases = [p["phase"] for p in mgr.current()["phases"]]
    assert "eviction-blocked-by-pdb" in phases and "holding-cordoned" in phases
    assert not kube.nodes[TARGET].unschedulable and mgr.current()["rollback"]["status"] == "done"


def test_cordon_drain_timeout_fails_and_rolls_back():
    mgr, kube = manager(drain_timeout_seconds=0.1)
    kube.block_evictions = 10_000
    launch(mgr, "cordon_drain")
    assert wait_for(lambda: mgr.current()["state"] == "failed")
    assert not kube.nodes[TARGET].unschedulable and "drain timed out" in mgr.current()["error"]


def test_kubelet_stop_uses_privileged_pinned_pod_and_records_real_observations():
    mgr, kube = manager(max_minutes_override=None)
    kube.events[TARGET] = [NodeEvent("NodeRebootStart", "aks-auto-repair", "rebooting", "2026-12-15T10:00:00Z", "u1"),
                           NodeEvent("NodeNotReady", "node-controller", "not ready", "2026-12-15T10:00:01Z", "u2")]
    launch(mgr, "node_kubelet_stop")
    assert wait_for(lambda: any(p["phase"] == "aks-auto-repair-event-observed" for p in mgr.current()["phases"]))
    assert any(p["phase"] == "node-notready-observed" for p in mgr.current()["phases"])
    observed = [p for p in mgr.current()["phases"] if p["phase"] == "aks-auto-repair-event-observed"]
    assert len(observed) == 1 and "NodeRebootStart" in observed[0]["message"]  # only the aks-auto-repair component is reported
    creates = [a for a in kube.actions if a[0] == "create_pod"]
    assert creates[0][1] == "aks-demo-chaos" and creates[0][3] == TARGET and "fault" in creates[0][2]
    result = mgr.stop()
    assert result["state"] == "stopped" and result["rollback"]["status"] == "done"
    assert kube.nodes[TARGET].ready is True
    steps = [s["step"] for s in result["rollback"]["steps"]]
    assert "kubelet_recovery" in steps and "delete_chaos_pods" in steps
    assert any(a[0] == "create_pod" and "recover" in a[2] for a in kube.actions)
    assert kube.chaos_pods == {}


def test_kubelet_recovery_pod_that_cannot_run_is_reported_partial_not_hidden():
    mgr, kube = manager()
    kube.recovery_works = False
    launch(mgr, "node_kubelet_stop")
    assert wait_for(lambda: any(p["phase"] == "node-notready-observed" for p in mgr.current()["phases"]))
    result = mgr.stop()
    assert result["rollback"]["status"] == "partial"
    recovery = next(s for s in result["rollback"]["steps"] if s["step"] == "kubelet_recovery")
    assert "cannot start pods" in recovery["outcome"] and "restore timer" in recovery["outcome"]
    assert not any(n.startswith("aks-demo-kubelet-fault") for n in kube.chaos_pods)  # fault pod removed


def test_kubelet_abort_during_countdown_makes_no_change():
    mgr, kube = manager(kubelet_countdown_seconds=30)
    launch(mgr, "node_kubelet_stop")
    assert wait_for(lambda: any(p["phase"] == "fault-countdown" for p in mgr.current()["phases"]))
    result = mgr.stop()
    assert result["state"] == "stopped" and kube.actions == []
    assert result["rollback"]["steps"][0]["step"] == "nothing_to_roll_back"


def test_runner_never_creates_kubernetes_events():
    mgr, kube = manager()
    launch(mgr, "pod_failure")
    assert wait_for(lambda: mgr.current()["state"] == "completed")
    assert not hasattr(kube, "create_event") and not any("event" in str(a[0]) for a in kube.actions)


# ------------------------------------------------------------------------------- stop / watchdog / audit
def test_stop_is_idempotent_and_always_allowed():
    mgr, kube = manager(drain_hold_seconds=5)
    idle = mgr.stop()
    assert idle["state"] == "idle"
    launch(mgr, "cordon_drain")
    assert wait_for(lambda: any(a[0] == "cordon" for a in kube.actions))
    first = mgr.stop()
    second = mgr.stop()
    third = mgr.stop()
    assert first["state"] == "stopped" and first["rollback"]["status"] == "done"
    assert second["state"] == "stopped" and third["state"] == "stopped"
    assert [a for a in kube.actions if a[0] == "uncordon"] == [("uncordon", TARGET)]  # rolled back exactly once
    assert not kube.nodes[TARGET].unschedulable


def test_failsafe_sweep_uncordons_runner_cordoned_nodes_when_idle():
    mgr, kube = manager()
    kube.set_unschedulable(TARGET, True)
    kube.chaos_pods["aks-demo-kubelet-fault-zzz"] = "Running"
    kube.pods.append(PodInfo(
        "aks-demo-kubelet-fault-zzz", "aks-demo-chaos", TARGET, labels={"aks-demo/chaos": "kubelet-fault"}))
    result = mgr.stop()
    assert result["state"] == "idle" and any("uncordoned" in s for s in result["sweep"])
    assert not kube.nodes[TARGET].unschedulable


def test_watchdog_triggers_rollback_at_max_duration():
    class Short(RunnerSettings):
        def max_seconds(self, scenario):
            return 0.3

    kube = FakeKube()
    mgr = ExperimentManager(kube, Short(**{**GOOD, "drain_hold_seconds": 30}), AuditLog(None))
    launch(mgr, "cordon_drain")
    assert wait_for(lambda: mgr.current()["state"] == "stopped", 5)
    cur = mgr.current()
    assert cur["error"] == "max_duration_exceeded" and cur["rollback"]["status"] == "done"
    assert any(p["phase"] == "watchdog-timeout" for p in cur["phases"])
    assert not kube.nodes[TARGET].unschedulable
    assert cur["maxDurationSeconds"] == 0.3


def test_max_duration_defaults():
    assert settings().max_seconds("node_kubelet_stop") == 90 * 60
    assert settings().max_seconds("cordon_drain") == 15 * 60
    assert settings(max_minutes_override=7).max_seconds("pod_failure") == 7 * 60


def test_every_action_is_audited(tmp_path):
    audit = AuditLog(tmp_path)
    kube = FakeKube()
    mgr = ExperimentManager(kube, settings(), audit)
    launch(mgr, "cordon_drain")
    assert wait_for(lambda: mgr.current()["state"] == "completed")
    actions = [e["action"] for e in audit.entries()]
    assert {"preflight", "start", "phase", "kube_action", "rollback_start", "rollback_end"} <= set(actions)
    kube_actions = [e["kubeAction"] for e in audit.entries() if e["action"] == "kube_action"]
    assert kube_actions[0] == "cordon" and "evict_pod" in kube_actions and kube_actions[-1] == "uncordon"
    files = list(tmp_path.glob("runner-audit-*.jsonl"))
    assert len(files) == 1 and len(files[0].read_text().splitlines()) == len(audit.entries())


def test_concurrent_stops_roll_back_once():
    mgr, kube = manager(drain_hold_seconds=5)
    launch(mgr)
    assert wait_for(lambda: any(a[0] == "cordon" for a in kube.actions))
    threads = [threading.Thread(target=mgr.stop) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert [a for a in kube.actions if a[0] == "uncordon"] == [("uncordon", TARGET)]


def test_run_checks_is_pure_read():
    kube = FakeKube()
    run_checks(kube, settings(), "cordon_drain", TARGET, False)
    assert kube.actions == []
