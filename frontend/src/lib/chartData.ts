import type { HistoryPoint } from "../hooks/useDashboard";
import type { ReplicaSeriesPoint, SeriesPoint } from "../types";

export interface PerfPoint {
  t: number;
  total: number;
  success: number;
  failed: number;
  availability: number | null;
  avgLatencyMs: number | null;
  p95LatencyMs: number | null;
}

const MAX_POINTS = 180;

/**
 * Converts per-second loadgen buckets into chart points. Long series are re-binned so charts stay readable;
 * counts are summed, avg latency is request-weighted and P95 is the max per-second P95 in the bin.
 * Availability is null (a gap, never 100 %) for bins without requests.
 */
export function toPerfPoints(series: SeriesPoint[] | undefined): PerfPoint[] {
  if (!series || series.length === 0) return [];
  const pts = series
    .map((p) => ({ ...p, ms: Date.parse(p.t) }))
    .filter((p) => !Number.isNaN(p.ms))
    .sort((a, b) => a.ms - b.ms);
  const bin = Math.max(1, Math.ceil(pts.length / MAX_POINTS));
  const out: PerfPoint[] = [];
  for (let i = 0; i < pts.length; i += bin) {
    const chunk = pts.slice(i, i + bin);
    const total = chunk.reduce((n, p) => n + p.total, 0);
    const success = chunk.reduce((n, p) => n + p.success, 0);
    const failed = chunk.reduce((n, p) => n + p.failed, 0);
    const withLat = chunk.filter((p) => p.avgLatencyMs !== null && p.total > 0);
    const latWeight = withLat.reduce((n, p) => n + p.total, 0);
    const avg = latWeight ? withLat.reduce((n, p) => n + (p.avgLatencyMs as number) * p.total, 0) / latWeight : null;
    const p95s = chunk.map((p) => p.p95LatencyMs).filter((v): v is number => v !== null);
    out.push({
      t: chunk[0].ms,
      total: total / chunk.length,
      success: success / chunk.length,
      failed: failed / chunk.length,
      availability: total ? (success / total) * 100 : null,
      avgLatencyMs: avg,
      p95LatencyMs: p95s.length ? Math.max(...p95s) : null,
    });
  }
  return out;
}

export interface ReplicaPoint {
  t: number;
  desired: number;
  available: number;
  running: number;
}

export function toReplicaPoints(
  backend: ReplicaSeriesPoint[] | undefined,
  history: HistoryPoint[],
  scenario: "a" | "b",
): ReplicaPoint[] {
  if (backend && backend.length > 0) {
    return backend
      .map((p) => ({ t: Date.parse(p.t), desired: p.desired, available: p.available, running: p.running ?? p.available }))
      .filter((p) => !Number.isNaN(p.t));
  }
  return history.map((h) => ({ t: h.t, desired: h[scenario].desired, available: h[scenario].available, running: h[scenario].running }));
}

export function statusCodeData(codes: Record<string, number> | undefined): Array<{ code: string; count: number }> {
  return Object.entries(codes ?? {})
    .map(([code, count]) => ({ code, count }))
    .sort((a, b) => a.code.localeCompare(b.code));
}
