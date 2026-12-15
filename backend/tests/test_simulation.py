from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.lifecycle import build_lifecycle
from app.simulation import NODE_NAMES, SCENARIOS, TARGET, SimulationEngine
from app.timeline import build_timeline

T0 = datetime(2026, 12, 1, 14, 0, 0, tzinfo=UTC)


def engine(seed: int = 42) -> tuple[SimulationEngine, dict]:
    clock = {"now": T0}
    return SimulationEngine(seed=seed, clock=lambda: clock["now"]), clock


def run(scenario: str, seconds: float, seed: int = 42):
    eng, clock = engine(seed)
    eng.set_scenario(scenario)
    clock["now"] = T0 + timedelta(seconds=seconds)
    return eng, clock["now"]


def dump(eng: SimulationEngine, now: datetime) -> dict:
    return {
        "nodes": [n.model_dump() for n in eng.nodes(now)],
        "pods": [p.model_dump() for p in eng.pods(None, now)],
        "events": [e.model_dump() for e in eng.events(now)],
        "metrics": eng.metrics(300, now),
        "replicas": eng.replicas(now),
    }


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_deterministic_for_same_seed(scenario):
    a, now_a = run(scenario, 100)
    b, now_b = run(scenario, 100)
    assert dump(a, now_a) == dump(b, now_b)


def test_seed_changes_names_but_not_structure():
    a, now = run("node_failure", 60, seed=1)
    b, _ = run("node_failure", 60, seed=2)
    assert {p.name for p in a.pods(None, now)} != {p.name for p in b.pods(None, now)}
    assert [e.reason for e in a.events(now)] == [e.reason for e in b.events(now)]


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_simulation_is_honest(scenario):
    eng, now = run(scenario, 200)
    events = eng.events(now)
    assert events
    for event in events:
        assert event.isAksAutoRepair is False
        assert event.component == "simulator"
        assert event.source == "simulation"
        assert event.message.startswith("[SIMULATED]")
    assert all(n.source == "simulation" for n in eng.nodes(now))
    assert all(p.source == "simulation" for p in eng.pods(None, now))
    assert eng.metrics(300, now)["source"] == "simulation"
    assert "SIMULATION" in eng.state(now)["label"]


def test_auto_repair_success_story():
    eng, now = run("auto_repair_success", 20)
    node = eng.nodes(now)[TARGET]
    assert node.status == "NotReady" and node.taints
    eng, now = run("auto_repair_success", 40)
    node = eng.nodes(now)[TARGET]
    assert node.status == "Repairing" and node.activeRepair and node.activeRepair.action == "reboot"
    eng, now = run("auto_repair_success", 70)
    node = eng.nodes(now)[TARGET]
    assert node.status == "Recovered" and node.activeRepair is None and not node.taints
    reasons = [e.reason for e in eng.events(now)]
    assert {"NodeNotReady", "NodeRebootStart", "NodeRebootEnd", "NodeReady"} <= set(reasons)
    assert "NodeReimageStart" not in reasons


def test_auto_repair_failure_ends_needing_manual_intervention():
    eng, now = run("auto_repair_failure", 200)
    assert eng.nodes(now)[TARGET].status == "NotReady"
    reasons = [e.reason for e in eng.events(now)]
    for expected in ("NodeRebootError", "NodeReimageError", "NodeRedeployError", "SimulatedManualInterventionRequired"):
        assert expected in reasons
    lifecycle = build_lifecycle(eng.events(now), eng.nodes(now), "simulation", simulated=True)
    stages = {s.id: s for s in lifecycle.stages}
    assert stages["retry"].status == "observed"
    assert stages["recovered_or_manual"].evidence.startswith("SIMULATED")
    assert all((s.evidence or "").startswith(("SIMULATED", "Node is")) for s in lifecycle.stages if s.status != "not_observed")


def test_lifecycle_success_marks_skipped_and_simulated():
    eng, now = run("auto_repair_success", 70)
    lifecycle = build_lifecycle(eng.events(now), eng.nodes(now), "simulation", simulated=True)
    stages = {s.id: s.status for s in lifecycle.stages}
    assert lifecycle.simulated and lifecycle.note.startswith("SIMULATED")
    assert stages["reboot"] == "observed" and stages["recovered_or_manual"] == "observed"
    assert stages["reimage"] == stages["redeploy"] == stages["retry"] == "skipped"


def test_lifecycle_does_not_claim_repair_without_events():
    eng, now = run("node_failure", 100)
    lifecycle = build_lifecycle(eng.events(now), eng.nodes(now), "simulation", simulated=True)
    stages = {s.id: s.status for s in lifecycle.stages}
    assert stages["unhealthy"] == "observed"
    assert stages["detected"] == stages["reboot"] == stages["recovered_or_manual"] == "not_observed"


def _availability(eng, now, key):
    return eng.metrics(60, now)["targets"][key]["availabilityPct"]


def test_pod_failure_dips_a_but_not_b():
    eng, now = run("pod_failure", 15)
    assert _availability(eng, now, "a") < 100
    assert _availability(eng, now, "b") == 100
    assert eng.replicas(now) == {"a": {"desired": 1, "available": 1}, "b": {"desired": 3, "available": 3}}


def test_cordon_drain_respects_pdb_in_b():
    eng, now = run("cordon_drain", 5)
    assert eng.replicas(now)["b"]["available"] >= 2  # PDB minAvailable 2
    assert eng.nodes(now)[TARGET].unschedulable
    eng, now = run("cordon_drain", 30)
    assert _availability(eng, now, "b") == 100


def test_normal_is_steady_and_metrics_are_consistent():
    eng, now = run("normal", 30)
    assert all(n.status == "Ready" for n in eng.nodes(now))
    m = eng.metrics(60, now)
    for key in ("a", "b"):
        t = m["targets"][key]
        assert t["total"] == sum(s["total"] for s in t["series"])
        assert t["success"] + t["failed"] == t["total"]
        assert t["availabilityPct"] == 100
    assert len(m["replicas"]) == len(m["targets"]["a"]["series"])


def test_node_failure_has_no_repair_and_timeline_has_dip():
    eng, now = run("node_failure", 200)
    assert eng.nodes(now)[TARGET].status == "NotReady"
    assert not any(e.category == "auto-repair" for e in eng.events(now))
    timeline = build_timeline(eng.events(now), eng.nodes(now), eng.metrics(300, now), 300, "simulation", now)
    kinds = {m.kind for m in timeline}
    assert {"availability_dip", "recovery", "node_transition"} <= kinds
    assert all(m.source == "simulation" for m in timeline)


def test_reset_and_unknown_scenario():
    eng, clock = engine()
    eng.set_scenario("node_failure")
    eng.reset()
    assert eng.state()["scenario"] == "normal"
    with pytest.raises(ValueError):
        eng.set_scenario("bogus")
    assert len(NODE_NAMES) == 3
