"""Runner configuration (environment driven)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from app.config import REPO_ROOT, VERSION

CHAOS_NAMESPACE = "aks-demo-chaos"
SCENARIOS = ("pod_failure", "cordon_drain", "node_kubelet_stop", "chaos_vmss_shutdown")
SCENARIO_NAMESPACE = {"a": "aks-demo-a", "b": "aks-demo-b"}


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class RunnerSettings:
    version: str = VERSION
    enabled: bool = False
    token: str = field(default="", repr=False)
    cluster_name: str = "aks-autorepair-demo"
    resource_group: str = "rg-aks-autorepair-demo"
    region: str = "eastus2"
    expected_subscription_id: str = ""
    workload_dir: Path = Path("/app/kubernetes/workloads")
    loadgen_url: str = ""
    max_minutes_override: int | None = None
    preflight_ttl_seconds: int = 300
    enable_kubelet_fault: bool = False
    chaos_image: str = "mcr.microsoft.com/mirror/docker/library/ubuntu:24.04"
    audit_dir: Path = REPO_ROOT / "reports" / "audit"
    kubelet_autorestore_minutes: int = 45
    kubelet_countdown_seconds: float = 15
    drain_hold_seconds: float = 60
    drain_timeout_seconds: float = 180
    eviction_retry_seconds: float = 5
    observe_seconds: float = 90
    observe_poll_seconds: float = 10
    recovery_wait_seconds: float = 120
    fault_pod_wait_seconds: float = 30
    stop_join_seconds: float = 10

    def max_seconds(self, scenario: str) -> float:
        if self.max_minutes_override:
            return self.max_minutes_override * 60
        return (90 if scenario == "node_kubelet_stop" else 15) * 60

    @property
    def expected_mc_prefix(self) -> str:
        return f"MC_{self.resource_group}_{self.cluster_name}_".lower()


def get_runner_settings() -> RunnerSettings:
    override = os.getenv("EXPERIMENT_MAX_MINUTES", "").strip()
    return RunnerSettings(
        enabled=_bool("EXPERIMENTS_ENABLED"),
        token=os.getenv("RUNNER_TOKEN", ""),
        cluster_name=os.getenv("CLUSTER_NAME", "aks-autorepair-demo"),
        resource_group=os.getenv("CLUSTER_RESOURCE_GROUP", "rg-aks-autorepair-demo"),
        region=os.getenv("CLUSTER_REGION", "eastus2"),
        expected_subscription_id=os.getenv("EXPECTED_SUBSCRIPTION_ID", "").strip(),
        workload_dir=Path(os.getenv("WORKLOAD_MANIFEST_DIR", "/app/kubernetes/workloads")),
        loadgen_url=os.getenv("LOADGEN_URL", "").rstrip("/"),
        max_minutes_override=int(override) if override.isdigit() and int(override) > 0 else None,
        preflight_ttl_seconds=int(os.getenv("PREFLIGHT_TTL_SECONDS", "300")),
        enable_kubelet_fault=_bool("ENABLE_EXPERIMENTAL_KUBELET_FAULT"),
        chaos_image=os.getenv("CHAOS_IMAGE", "mcr.microsoft.com/mirror/docker/library/ubuntu:24.04"),
        audit_dir=Path(os.getenv("RUNNER_AUDIT_DIR", str(REPO_ROOT / "reports" / "audit"))),
        kubelet_autorestore_minutes=int(os.getenv("KUBELET_FAULT_AUTORESTORE_MINUTES", "45")),
        kubelet_countdown_seconds=float(os.getenv("KUBELET_FAULT_COUNTDOWN_SECONDS", "15")),
        drain_hold_seconds=float(os.getenv("DRAIN_HOLD_SECONDS", "60")),
    )
