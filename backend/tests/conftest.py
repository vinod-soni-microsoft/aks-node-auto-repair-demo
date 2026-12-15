from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

SEED_DIR = Path(__file__).resolve().parents[2] / "reports" / "recordings"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        subscription_name="ME-MngEnvMCAP198341-vinodsoni-1", event_store_dir=tmp_path / "events",
        recordings_dir=tmp_path / "recordings", live_enabled=False, stream_interval=0.01,
        runner_url="", runner_token="", cors_origins=("http://localhost:5173",), simulation_seed=42,
    )


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture
def ctx(app):
    return app.state.ctx
