"""Pydantic models mirroring section 6 of the design contract (camelCase on the wire)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

Source = Literal["live", "simulation", "replay"]
Mode = Literal["live", "simulation", "replay"]
NodeStatus = Literal["Ready", "NotReady", "Repairing", "Recovered", "Unknown"]
Severity = Literal["info", "warning", "error"]
Category = Literal["auto-repair", "node", "pod", "scheduling", "eviction", "container", "other"]
Scenario = Literal["normal", "pod_failure", "cordon_drain", "node_failure", "auto_repair_success", "auto_repair_failure"]


class ActiveRepair(BaseModel):
    action: Literal["reboot", "reimage", "redeploy"]
    startedAt: str


class AppReplicas(BaseModel):
    a: int = 0
    b: int = 0


class Node(BaseModel):
    name: str
    zone: str | None = None
    vmSku: str | None = None
    status: NodeStatus
    kubeletVersion: str | None = None
    cpuPct: float | None = None
    memPct: float | None = None
    podCount: int = 0
    appReplicas: AppReplicas = Field(default_factory=AppReplicas)
    readyTransitionTime: str | None = None
    unschedulable: bool = False
    taints: list[str] = Field(default_factory=list)
    activeRepair: ActiveRepair | None = None
    source: Source


class Pod(BaseModel):
    name: str
    namespace: str
    scenario: Literal["a", "b", "tools", "system"]
    node: str | None = None
    phase: str
    ready: bool
    restarts: int = 0
    startedAt: str | None = None
    source: Source


class Event(BaseModel):
    id: str
    timestamp: str
    node: str | None = None
    object: str
    namespace: str
    reason: str
    message: str
    type: Literal["Normal", "Warning"]
    severity: Severity
    component: str
    category: Category
    isAksAutoRepair: bool
    source: Source


class Replicas(BaseModel):
    desired: int = 0
    available: int = 0


class ReplicaPair(BaseModel):
    a: Replicas = Field(default_factory=Replicas)
    b: Replicas = Field(default_factory=Replicas)


class AvailabilityPair(BaseModel):
    a: float | None = None
    b: float | None = None


class HttpSummary(BaseModel):
    successRatePct: float | None = None
    failureRatePct: float | None = None
    avgLatencyMs: float | None = None
    p95LatencyMs: float | None = None
    windowSeconds: int = 300


class Overview(BaseModel):
    subscriptionName: str
    resourceGroup: str
    clusterName: str
    region: str
    kubernetesVersion: str | None = None
    totalNodes: int
    readyNodes: int
    notReadyNodes: int
    repairingNodes: int
    activeRepair: bool
    totalPods: int
    replicas: ReplicaPair
    availability: AvailabilityPair
    http: HttpSummary
    refreshedAt: str
    mode: Mode
    source: Source
    simulatedLabel: str | None = None


class LifecycleStage(BaseModel):
    id: str
    label: str
    status: Literal["not_observed", "observed", "in_progress", "skipped"]
    observedAt: str | None = None
    evidence: str | None = None


class Lifecycle(BaseModel):
    stages: list[LifecycleStage]
    documented: bool = True
    source: Source
    simulated: bool = False
    note: str


class TimelineMarker(BaseModel):
    id: str
    timestamp: str
    kind: Literal["node_transition", "repair", "availability_dip", "recovery", "event"]
    label: str
    node: str | None = None
    severity: Severity = "info"
    detail: str | None = None
    source: Source

    @computed_field  # type: ignore[prop-decorator]
    @property
    def t(self) -> str:
        """Alias of `timestamp`: the frontend reads marker time from `t` (same name as the metrics series)."""
        return self.timestamp


class RecordingCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mode: Mode = "live"
    description: str = ""


class ReplayStart(BaseModel):
    recordingId: str
    speed: float = Field(default=1.0, gt=0, le=100)


class ScenarioRequest(BaseModel):
    scenario: Scenario


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Mode = "simulation"
    recordingId: str | None = None
    format: Literal["html", "json", "md"] = "html"
    customer: bool = False


StatsDict = dict[str, Any]
