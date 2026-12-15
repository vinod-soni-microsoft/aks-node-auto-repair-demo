import type {
  AppConfig,
  EventInfo,
  Lifecycle,
  Metrics,
  Mode,
  NodeInfo,
  Overview,
  PodInfo,
  PreflightResult,
  Recording,
  Snapshot,
  TimelineMarker,
} from "../types";

export class ApiError extends Error {
  status: number;
  detail: string;
  reason?: string;
  constructor(status: number, detail: string, reason?: string) {
    super(reason ? `${detail}: ${reason}` : detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.reason = reason;
  }
  get experimentsDisabled(): boolean {
    return this.status === 503 && this.detail === "experiments_disabled";
  }
  get liveUnavailable(): boolean {
    return this.status === 503 && this.detail === "live_unavailable";
  }
}

async function toError(res: Response): Promise<ApiError> {
  let detail = res.statusText || `HTTP ${res.status}`;
  let reason: string | undefined;
  try {
    const body = await res.json();
    const d = body?.detail;
    if (typeof d === "string") detail = d;
    else if (d && typeof d === "object") {
      detail = typeof d.detail === "string" ? d.detail : JSON.stringify(d);
      if (typeof d.reason === "string") reason = d.reason;
    }
    if (typeof body?.reason === "string") reason = body.reason;
  } catch {
    /* non-JSON body */
  }
  return new ApiError(res.status, detail, reason);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, init);
  } catch (e) {
    throw new ApiError(0, "backend_unreachable", e instanceof Error ? e.message : String(e));
  }
  if (!res.ok) throw await toError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

const qs = (params: Record<string, string | number | undefined | null>): string => {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
};

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const streamUrl = (mode: Mode) => `/api/stream${qs({ mode })}`;

export const api = {
  config: () => request<AppConfig>("/api/config"),
  overview: (mode: Mode) => request<Overview>(`/api/overview${qs({ mode })}`),
  nodes: (mode: Mode) => request<NodeInfo[]>(`/api/nodes${qs({ mode })}`),
  pods: (mode: Mode) => request<PodInfo[]>(`/api/pods${qs({ mode })}`),
  events: (mode: Mode, limit = 50) => request<EventInfo[]>(`/api/events${qs({ mode, limit })}`),
  metrics: (mode: Mode, window = 300) => request<Metrics>(`/api/metrics${qs({ mode, window })}`),
  timeline: (mode: Mode, window = 1800) => request<TimelineMarker[]>(`/api/timeline${qs({ mode, window })}`),
  lifecycle: (mode: Mode) => request<Lifecycle>(`/api/lifecycle${qs({ mode })}`),
  snapshotViaRest: async (mode: Mode): Promise<Snapshot> => {
    // Overview first: when the mode is unavailable only one request fails instead of six.
    const overview = await api.overview(mode);
    const [nodes, pods, events, metrics, timeline] = await Promise.all([
      api.nodes(mode),
      api.pods(mode),
      api.events(mode, 50),
      api.metrics(mode),
      api.timeline(mode),
    ]);
    return { overview, nodes, pods, events, metrics, timeline };
  },
  recordings: () => request<Recording[]>("/api/recordings"),
  createRecording: (body: { name?: string; mode: Mode }) => post<Recording>("/api/recordings", body),

  simScenario: (scenario: string) => post<unknown>("/api/simulation/scenario", { scenario }),
  simReset: () => post<unknown>("/api/simulation/reset"),
  replayStart: (recordingId: string, speed: number) => post<unknown>("/api/replay/start", { recordingId, speed }),
  replayStop: () => post<unknown>("/api/replay/stop"),

  preflight: (scenario: string, targetNode: string) =>
    post<PreflightResult>("/api/experiments/preflight", { scenario, targetNode }),
  startExperiment: (body: { scenario: string; targetNode: string; preflightId: string; confirmation: string }) =>
    post<unknown>("/api/experiments/start", body),
  stopExperiment: () => post<unknown>("/api/experiments/stop"),
  currentExperiment: () => request<Record<string, unknown>>("/api/experiments/current"),
  deployWorkload: (which: "a" | "b") => post<unknown>(`/api/workloads/${which}/deploy`),
  trafficStart: () => post<unknown>("/api/traffic/start"),
  trafficStop: () => post<unknown>("/api/traffic/stop"),
};

export interface DownloadResult {
  filename: string;
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function filenameFrom(res: Response, fallback: string): string {
  const cd = res.headers.get("Content-Disposition");
  const m = cd && /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
  return m ? decodeURIComponent(m[1]) : fallback;
}

export async function downloadEvents(mode: Mode, format: "json" | "csv"): Promise<DownloadResult> {
  let res: Response;
  try {
    res = await fetch(`/api/events/export${qs({ mode, format })}`);
  } catch (e) {
    throw new ApiError(0, "backend_unreachable", e instanceof Error ? e.message : String(e));
  }
  if (!res.ok) throw await toError(res);
  const filename = filenameFrom(res, `events-${mode}.${format}`);
  saveBlob(await res.blob(), filename);
  return { filename };
}

export async function downloadReport(body: {
  mode: Mode;
  recordingId?: string;
  format: "html" | "json" | "md";
}): Promise<DownloadResult> {
  let res: Response;
  try {
    res = await fetch("/api/report", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (e) {
    throw new ApiError(0, "backend_unreachable", e instanceof Error ? e.message : String(e));
  }
  if (!res.ok) throw await toError(res);
  const filename = filenameFrom(res, `aks-autorepair-report-${body.mode}.${body.format}`);
  saveBlob(await res.blob(), filename);
  return { filename };
}
