"""TEST DOUBLE - NOT A REAL CLUSTER, NOT A REAL RUNNER ENDPOINT.

Starts, in one process:
  * a dashboard-api (the real `app.main` code) whose *live* collector is fed by in-memory fake Kubernetes
    objects (clearly named `fake-*` / subscription "TEST DOUBLE"), so the Live UI paths can be exercised without a cluster;
  * the real experiment-runner application (`runner.main`) wired to the in-memory `FakeKube` from backend/tests/fakes.py,
    so safety checks / confirmation phrase / single-experiment rules are the production code paths.

Nothing here talks to Azure or to any Kubernetes API. It is used only by the `runner-double` Playwright project.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(HERE))

import uvicorn  # noqa: E402
from live_collector import build_collector  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from runner.config import RunnerSettings  # noqa: E402
from runner.main import create_runner_app  # noqa: E402

_spec = importlib.util.spec_from_file_location("backend_test_fakes", BACKEND / "tests" / "fakes.py")
fakes = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
sys.modules["backend_test_fakes"] = fakes
_spec.loader.exec_module(fakes)  # type: ignore[union-attr]

TOKEN = "test-double-runner-token-not-a-secret"
LABEL = "TEST DOUBLE (not a real Azure subscription)"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--api-port", type=int, default=8010)
    p.add_argument("--runner-port", type=int, default=8011)
    p.add_argument("--state-dir", type=Path, required=True)
    args = p.parse_args()
    args.state_dir.mkdir(parents=True, exist_ok=True)

    runner_settings = RunnerSettings(
        enabled=True, token=TOKEN, expected_subscription_id=fakes.SUB, audit_dir=args.state_dir / "audit",
        workload_dir=ROOT / "kubernetes" / "workloads", kubelet_countdown_seconds=0.1, drain_hold_seconds=8,
        observe_seconds=3, observe_poll_seconds=0.5,
    )
    runner_app = create_runner_app(runner_settings, kube=fakes.FakeKube())

    api_settings = Settings(
        subscription_name=LABEL, event_store_dir=args.state_dir / "events", recordings_dir=args.state_dir / "recordings",
        runner_url=f"http://127.0.0.1:{args.runner_port}", runner_token=TOKEN, experiments_enabled=True,
        cors_origins=("http://localhost:5174",), stream_interval=2.0,
    )
    api_app = create_app(api_settings)
    api_app.state.ctx.set_collector(build_collector(fakes))

    runner_server = uvicorn.Server(uvicorn.Config(runner_app, host="127.0.0.1", port=args.runner_port, log_level="warning"))
    threading.Thread(target=runner_server.run, daemon=True).start()
    time.sleep(0.5)
    print(f"[test-double] dashboard-api :{args.api_port}, runner :{args.runner_port} (in-memory fake cluster)", flush=True)
    uvicorn.Server(uvicorn.Config(api_app, host="127.0.0.1", port=args.api_port, log_level="warning")).run()


if __name__ == "__main__":
    main()
