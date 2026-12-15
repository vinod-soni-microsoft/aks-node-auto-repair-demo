import type { TimelineMarker } from "../types";

export type MarkerClass = "failure" | "repair_start" | "repair_end" | "repair_error" | "dip" | "recovery" | "other";

/** Tolerant classifier: the backend may use different `kind` strings for timeline markers. */
export function classifyMarker(m: Pick<TimelineMarker, "kind" | "label">): MarkerClass {
  const text = `${m.kind} ${m.label}`.toLowerCase().replace(/[_\s-]+/g, "");
  if (text.includes("recover")) return "recovery";
  if (text.includes("repair") || /reboot|reimage|redeploy/.test(text)) {
    if (/error|fail/.test(text)) return "repair_error";
    if (/end|complete|finish|success/.test(text)) return "repair_end";
    return "repair_start";
  }
  if (text.includes("notready") || text.includes("nodefailure") || text.includes("nodedown") || text.includes("failure")) {
    return "failure";
  }
  if (text.includes("dip") || text.includes("availability")) return "dip";
  return "other";
}

export const MARKER_COLORS: Record<MarkerClass, string> = {
  failure: "#d13438",
  repair_start: "#ca5010",
  repair_end: "#ca5010",
  repair_error: "#a4262c",
  dip: "#8764b8",
  recovery: "#107c10",
  other: "#737373",
};

export interface RecoveryResult {
  state: "none" | "in_progress" | "recovered";
  node: string | null;
  failedAt: string | null;
  recoveredAt: string | null;
  seconds: number | null;
}

const ts = (iso: string) => new Date(iso).getTime();

/**
 * Observed recovery duration: time from the most recent node failure marker to the first
 * recovery marker after it (same node when both carry a node name).
 * `now` is used for the in-progress case; the duration is observed, never an SLA.
 */
export function computeRecovery(markers: TimelineMarker[], now: number = Date.now()): RecoveryResult {
  const valid = markers.filter((m) => !Number.isNaN(ts(m.t))).sort((a, b) => ts(a.t) - ts(b.t));
  const failures = valid.filter((m) => classifyMarker(m) === "failure");
  if (failures.length === 0) return { state: "none", node: null, failedAt: null, recoveredAt: null, seconds: null };
  const failure = failures[failures.length - 1];
  const recovery = valid.find(
    (m) =>
      classifyMarker(m) === "recovery" &&
      ts(m.t) >= ts(failure.t) &&
      (!m.node || !failure.node || m.node === failure.node),
  );
  const node = failure.node ?? null;
  if (!recovery) {
    return {
      state: "in_progress",
      node,
      failedAt: failure.t,
      recoveredAt: null,
      seconds: Math.max(0, (now - ts(failure.t)) / 1000),
    };
  }
  return {
    state: "recovered",
    node,
    failedAt: failure.t,
    recoveredAt: recovery.t,
    seconds: (ts(recovery.t) - ts(failure.t)) / 1000,
  };
}
