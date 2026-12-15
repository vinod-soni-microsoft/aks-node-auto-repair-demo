// Types mirror docs/DESIGN-CONTRACT.md section 6.
export type Source = "live" | "simulation" | "replay";
export type Mode = "live" | "simulation" | "replay";
export type NodeStatus = "Ready" | "NotReady" | "Repairing" | "Recovered" | "Unknown";
export type RepairAction = "reboot" | "reimage" | "redeploy";

export interface ClusterInfo {
  subscriptionName: string;
  resourceGroup: string;
  clusterName: string;
  region: string;
}

export interface AppConfig {
  liveAvailable: boolean;
  liveReason?: string | null;
  experimentsEnabled: boolean;
  readOnly: boolean;
  cluster: ClusterInfo;
  version: string;
}

export interface NodeInfo {
  name: string;
  zone: string;
  vmSku: string;
  status: NodeStatus;
  kubeletVersion: string;
  cpuPct: number | null;
  memPct: number | null;
  podCount: number;
  appReplicas: { a: number; b: number };
  readyTransitionTime: string | null;
  unschedulable: boolean;
  taints: string[];
  activeRepair: { action: RepairAction; startedAt: string } | null;
  source: Source;
}

export interface PodInfo {
  name: string;
  namespace: string;
  scenario: "a" | "b" | "tools" | "system";
  node: string;
  phase: string;
  ready: boolean;
  restarts: number;
  startedAt: string;
  source: Source;
}

export type Severity = "info" | "warning" | "error";

export interface EventInfo {
  id: string;
  timestamp: string;
  node: string | null;
  object: string;
  namespace: string;
  reason: string;
  message: string;
  type: "Normal" | "Warning";
  severity: Severity;
  component: string;
  category: "auto-repair" | "node" | "pod" | "scheduling" | "eviction" | "container" | "other";
  isAksAutoRepair: boolean;
  source: Source;
}

export interface ReplicaCounts {
  desired: number;
  available: number;
}

export interface Overview {
  subscriptionName: string;
  resourceGroup: string;
  clusterName: string;
  region: string;
  kubernetesVersion: string;
  totalNodes: number;
  readyNodes: number;
  notReadyNodes: number;
  repairingNodes: number;
  activeRepair: boolean;
  totalPods: number;
  replicas: { a: ReplicaCounts; b: ReplicaCounts };
  availability: { a: number | null; b: number | null };
  http: {
    successRatePct: number | null;
    failureRatePct: number | null;
    avgLatencyMs: number | null;
    p95LatencyMs: number | null;
    windowSeconds: number;
  };
  refreshedAt: string;
  mode: Mode;
  source: Source;
}

export interface SeriesPoint {
  t: string;
  total: number;
  success: number;
  failed: number;
  avgLatencyMs: number | null;
  p95LatencyMs: number | null;
}

export interface TargetStats {
  total: number;
  success: number;
  failed: number;
  availabilityPct: number | null;
  avgLatencyMs: number | null;
  p95LatencyMs: number | null;
  statusCodes: Record<string, number>;
  podsSeen: Record<string, { node: string; count: number }>;
  series: SeriesPoint[];
}

/** `replicas` series per scenario (contract: "loadgen stats shape + replicas series"). */
export interface ReplicaSeriesPoint {
  t: string;
  desired: number;
  available: number;
  running?: number;
  healthyNodes?: number;
  unhealthyNodes?: number;
  restarts?: number;
}

export interface Metrics {
  running: boolean;
  rps: number;
  timeoutSeconds: number;
  startedAt: string | null;
  generatedAt: string;
  targets: { a: TargetStats; b: TargetStats };
  replicas?: { a?: ReplicaSeriesPoint[]; b?: ReplicaSeriesPoint[] };
  source?: Source;
}

export type TimelineKind =
  | "node_notready"
  | "node_failure"
  | "repair_start"
  | "repair_end"
  | "repair_error"
  | "availability_dip"
  | "recovery"
  | (string & {});

export interface TimelineMarker {
  id?: string;
  t: string;
  kind: TimelineKind;
  node?: string | null;
  label: string;
  detail?: string;
  source: Source;
}

export type LifecycleStageId =
  | "healthy"
  | "unhealthy"
  | "detected"
  | "detection_period"
  | "reboot"
  | "reimage"
  | "redeploy"
  | "retry"
  | "recovered_or_manual";

export type LifecycleStatus = "not_observed" | "observed" | "in_progress" | "skipped";

export interface LifecycleStage {
  id: LifecycleStageId | (string & {});
  label: string;
  status: LifecycleStatus;
  observedAt: string | null;
  evidence: string | null;
}

export interface Lifecycle {
  stages: LifecycleStage[];
  documented: boolean;
  source?: Source;
}

export interface Snapshot {
  overview: Overview;
  nodes: NodeInfo[];
  pods: PodInfo[];
  events: EventInfo[];
  metrics: Metrics;
  timeline: TimelineMarker[];
  lifecycle?: Lifecycle;
}

export interface Recording {
  id: string;
  name?: string;
  capturedFrom: "live" | "simulation";
  capturedAt?: string;
  durationSeconds?: number;
  description?: string;
}

export interface PreflightCheck {
  id: string;
  label: string;
  ok: boolean;
  detail: string;
}

export interface PreflightResult {
  preflightId: string;
  ok: boolean;
  checks: PreflightCheck[];
  expiresAt: string;
}

export type SimScenario =
  | "normal"
  | "pod_failure"
  | "cordon_drain"
  | "node_failure"
  | "auto_repair_success"
  | "auto_repair_failure";

export type LiveScenario = "pod_failure" | "cordon_drain" | "node_kubelet_stop" | "chaos_vmss_shutdown";

export type ConnectionState = "connecting" | "streaming" | "polling" | "error";
