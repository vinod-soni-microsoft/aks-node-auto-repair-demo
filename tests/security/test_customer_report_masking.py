"""Customer-facing exports must not disclose the subscription name or any GUID; internal exports keep them."""
from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT

sys.path.insert(0, str(ROOT / "tests" / "fakes"))
from live_collector import build_collector  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

SUBSCRIPTION_NAME = "ME-MngEnvMCAP198341-vinodsoni-1"
SUBSCRIPTION_ID = "6f1c7a52-9d3e-4b8a-8c11-2f7d5a9b0e34"  # fake, only used by this test
GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def make_client(fakes, scratch: Path) -> TestClient:
    leaky = fakes.k_event(
        "leak-1", "NodeRebootStart", "Node", fakes.NODES[1], component="aks-auto-repair",
        message=f"provider azure:///subscriptions/{SUBSCRIPTION_ID}/resourceGroups/MC_x in {SUBSCRIPTION_NAME}",
        ts=datetime.now(UTC) - timedelta(minutes=3),
    )
    app = create_app(Settings(
        subscription_name=SUBSCRIPTION_NAME, event_store_dir=scratch / "events", recordings_dir=scratch / "recordings",
        live_enabled=True, cors_origins=(),
    ))
    app.state.ctx.set_collector(build_collector(fakes, [leaky]))
    return TestClient(app)


def report(client: TestClient, fmt: str, customer: bool, **extra) -> str:
    r = client.post("/api/report", json={"format": fmt, "customer": customer, **extra})
    assert r.status_code == 200, r.text
    return r.text


@pytest.mark.parametrize("fmt", ["json", "md", "html"])
@pytest.mark.parametrize("mode", ["simulation", "live"])
def test_customer_report_masks_subscription_name_and_ids(fakes, scratch, fmt, mode):
    client = make_client(fakes, scratch)
    text = report(client, fmt, True, mode=mode)
    assert SUBSCRIPTION_NAME not in text
    assert SUBSCRIPTION_ID not in text
    assert not GUID.search(text), GUID.search(text).group(0) if GUID.search(text) else ""
    assert "MCAP" not in text and "vinodsoni" not in text.lower()
    if fmt == "json":
        cluster = next(s for s in json.loads(text)["sections"] if s["id"] == "cluster")
        assert cluster["content"]["subscriptionName"] == "[masked]"
        assert json.loads(text)["customerMode"] is True


def test_non_customer_report_keeps_the_subscription_name_so_the_flag_is_what_matters(fakes, scratch):
    client = make_client(fakes, scratch)
    data = json.loads(report(client, "json", False, mode="live"))
    assert SUBSCRIPTION_ID in json.dumps(data), "test event must actually reach the report, otherwise masking is not exercised"
    cluster = next(s for s in data["sections"] if s["id"] == "cluster")
    assert cluster["content"]["subscriptionName"] == SUBSCRIPTION_NAME
    assert data["customerMode"] is False


def test_customer_report_of_a_recording_is_masked_too(fakes, scratch):
    client = make_client(fakes, scratch)
    rec = client.post("/api/recordings", json={"mode": "live", "name": "customer"}).json()
    for fmt in ("json", "md", "html"):
        text = report(client, fmt, True, mode="replay", recordingId=rec["id"])
        assert SUBSCRIPTION_NAME not in text and SUBSCRIPTION_ID not in text and not GUID.search(text)


def test_customer_report_still_labels_every_section_with_its_source(fakes, scratch):
    client = make_client(fakes, scratch)
    data = json.loads(report(client, "json", True, mode="live"))
    assert data["mode"] == "live"
    assert all(s["source"] == "live" and s["sourceLabel"] for s in data["sections"])
    assert data["limitations"], "limitations/disclaimers must remain in customer exports"


def test_report_request_schema_rejects_unknown_fields(fakes, scratch):
    client = make_client(fakes, scratch)
    assert client.post("/api/report", json={"mode": "simulation", "format": "json", "customerr": True}).status_code == 422
    assert client.post("/api/report", json={"mode": "simulation", "format": "exe"}).status_code == 422
