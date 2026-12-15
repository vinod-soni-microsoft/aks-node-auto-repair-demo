"""Environment-driven configuration for the dashboard-api."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "1.0.0"
REPO_ROOT = Path(__file__).resolve().parents[2]

SCENARIO_NAMESPACES = {"a": "aks-demo-a", "b": "aks-demo-b"}
TOOLS_NAMESPACE = "aks-demo-tools"
SYSTEM_NAMESPACES = {"kube-system", "kube-public", "kube-node-lease", "gatekeeper-system", "calico-system"}

DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173,"
    "http://localhost:8080,http://127.0.0.1:8080"
)


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    version: str = VERSION
    subscription_name: str = ""
    resource_group: str = "rg-aks-autorepair-demo"
    cluster_name: str = "aks-autorepair-demo"
    region: str = "eastus2"
    loadgen_url: str = ""
    runner_url: str = ""
    runner_token: str = field(default="", repr=False)
    experiments_enabled: bool = False
    event_store_dir: Path = REPO_ROOT / "reports" / "events"
    recordings_dir: Path = REPO_ROOT / "reports" / "recordings"
    simulation_seed: int = 42
    cors_origins: tuple[str, ...] = ()
    live_enabled: bool = True
    stream_interval: float = 2.0
    log_level: str = "INFO"


def get_settings() -> Settings:
    """Reads the environment on every call so tests can monkeypatch it."""
    origins = os.getenv("CORS_ORIGINS", DEFAULT_CORS_ORIGINS)
    return Settings(
        subscription_name=os.getenv("CLUSTER_SUBSCRIPTION_NAME", ""),
        resource_group=os.getenv("CLUSTER_RESOURCE_GROUP", "rg-aks-autorepair-demo"),
        cluster_name=os.getenv("CLUSTER_NAME", "aks-autorepair-demo"),
        region=os.getenv("CLUSTER_REGION", "eastus2"),
        loadgen_url=os.getenv("LOADGEN_URL", "").rstrip("/"),
        runner_url=os.getenv("RUNNER_URL", "").rstrip("/"),
        runner_token=os.getenv("RUNNER_TOKEN", ""),
        experiments_enabled=_bool("EXPERIMENTS_ENABLED"),
        event_store_dir=Path(os.getenv("EVENT_STORE_DIR", str(REPO_ROOT / "reports" / "events"))),
        recordings_dir=Path(os.getenv("RECORDINGS_DIR", str(REPO_ROOT / "reports" / "recordings"))),
        simulation_seed=int(os.getenv("SIMULATION_SEED", "42")),
        cors_origins=tuple(o.strip() for o in origins.split(",") if o.strip()),
        live_enabled=_bool("LIVE_ENABLED", True),
        stream_interval=float(os.getenv("STREAM_INTERVAL_SECONDS", "2")),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
    )
