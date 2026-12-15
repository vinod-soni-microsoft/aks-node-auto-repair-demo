import { describe, expect, it } from "vitest";
import { statusStyle } from "./status";
import { formatAvailability, formatDuration, formatMs, formatPct, successPct } from "./format";
import { classifyMarker, computeRecovery } from "./timeline";
import { expectedConfirmation, isConfirmationValid } from "./confirmation";
import { toPerfPoints } from "./chartData";
import type { TimelineMarker } from "../types";

describe("statusStyle", () => {
  it("maps statuses to contract colours", () => {
    expect(statusStyle("Ready").hex).toBe("#107c10");
    expect(statusStyle("NotReady").dot).toContain("red");
    expect(statusStyle("Repairing").dot).toContain("orange");
    expect(statusStyle("Recovered").dot).toContain("blue");
    expect(statusStyle("Unknown").dot).toContain("gray");
  });
  it("falls back to Unknown for unexpected values", () => {
    expect(statusStyle("weird").label).toBe("Unknown");
    expect(statusStyle(null).label).toBe("Unknown");
    expect(statusStyle("toString").label).toBe("Unknown");
  });
});

describe("availability / formatting", () => {
  it("renders null availability as n/a, never 100%", () => {
    expect(formatAvailability(null)).toBe("n/a");
    expect(formatAvailability(undefined)).toBe("n/a");
    expect(formatAvailability(Number.NaN)).toBe("n/a");
    expect(formatAvailability(0)).toBe("0.00%");
    expect(formatAvailability(99.5)).toBe("99.50%");
  });
  it("handles null in other formatters", () => {
    expect(formatMs(null)).toBe("n/a");
    expect(formatPct(null)).toBe("n/a");
    expect(formatMs(12.34)).toBe("12.3 ms");
  });
  it("successPct is null with no requests", () => {
    expect(successPct(0, 0)).toBeNull();
    expect(successPct(9, 10)).toBe(90);
  });
  it("formats durations", () => {
    expect(formatDuration(45)).toBe("45s");
    expect(formatDuration(125)).toBe("2m 5s");
    expect(formatDuration(3725)).toBe("1h 2m 5s");
  });
});

const m = (t: string, kind: string, label = kind, node: string | null = "n0"): TimelineMarker => ({
  t,
  kind,
  label,
  node,
  source: "simulation",
});

describe("recovery duration", () => {
  it("is none without a failure marker", () => {
    expect(computeRecovery([m("2026-01-01T00:00:00Z", "availability_dip")]).state).toBe("none");
    expect(computeRecovery([]).state).toBe("none");
  });
  it("computes seconds from failure to first recovery", () => {
    const r = computeRecovery([
      m("2026-01-01T00:00:00Z", "node_failure"),
      m("2026-01-01T00:00:20Z", "repair_start"),
      m("2026-01-01T00:02:05Z", "recovery"),
    ]);
    expect(r.state).toBe("recovered");
    expect(r.seconds).toBe(125);
    expect(r.node).toBe("n0");
  });
  it("is in progress when no recovery follows, using now", () => {
    const now = Date.parse("2026-01-01T00:01:00Z");
    const r = computeRecovery([m("2026-01-01T00:00:00Z", "node_failure")], now);
    expect(r.state).toBe("in_progress");
    expect(r.seconds).toBe(60);
  });
  it("ignores recovery of a different node and recoveries before the failure", () => {
    const now = Date.parse("2026-01-01T00:10:00Z");
    const r = computeRecovery(
      [
        m("2026-01-01T00:00:00Z", "recovery", "old", "n0"),
        m("2026-01-01T00:05:00Z", "node_failure", "fail", "n0"),
        m("2026-01-01T00:06:00Z", "recovery", "other", "n1"),
      ],
      now,
    );
    expect(r.state).toBe("in_progress");
  });
  it("uses the latest failure", () => {
    const r = computeRecovery([
      m("2026-01-01T00:00:00Z", "node_failure"),
      m("2026-01-01T00:01:00Z", "recovery"),
      m("2026-01-01T00:10:00Z", "node_failure"),
      m("2026-01-01T00:10:30Z", "recovery"),
    ]);
    expect(r.seconds).toBe(30);
  });
  it("classifies varied marker kinds", () => {
    expect(classifyMarker({ kind: "NodeNotReady", label: "" })).toBe("failure");
    expect(classifyMarker({ kind: "repair_error", label: "" })).toBe("repair_error");
    expect(classifyMarker({ kind: "x", label: "Simulated reboot start" })).toBe("repair_start");
    expect(classifyMarker({ kind: "availability_dip", label: "" })).toBe("dip");
    expect(classifyMarker({ kind: "other", label: "Node recovered" })).toBe("recovery");
  });
});

describe("confirmation phrase", () => {
  it("builds the contract phrase", () => {
    expect(expectedConfirmation("aks-demo", "node-1")).toBe("I CONFIRM aks-demo node-1");
  });
  it("requires an exact match", () => {
    expect(isConfirmationValid("I CONFIRM aks-demo node-1", "aks-demo", "node-1")).toBe(true);
    expect(isConfirmationValid("i confirm aks-demo node-1", "aks-demo", "node-1")).toBe(false);
    expect(isConfirmationValid("I CONFIRM aks-demo node-1 ", "aks-demo", "node-1")).toBe(false);
    expect(isConfirmationValid("I CONFIRM aks-demo node-2", "aks-demo", "node-1")).toBe(false);
    expect(isConfirmationValid("I CONFIRM aks-demo ", "aks-demo", "")).toBe(false);
  });
});

describe("toPerfPoints", () => {
  it("keeps availability null for buckets without requests", () => {
    const pts = toPerfPoints([
      { t: "2026-01-01T00:00:00Z", total: 0, success: 0, failed: 0, avgLatencyMs: null, p95LatencyMs: null },
      { t: "2026-01-01T00:00:01Z", total: 5, success: 4, failed: 1, avgLatencyMs: 20, p95LatencyMs: 40 },
    ]);
    expect(pts[0].availability).toBeNull();
    expect(pts[1].availability).toBe(80);
  });
  it("re-bins long series without inventing availability", () => {
    const series = Array.from({ length: 400 }, (_, i) => ({
      t: new Date(Date.UTC(2026, 0, 1, 0, 0, i)).toISOString(),
      total: 5,
      success: 5,
      failed: 0,
      avgLatencyMs: 10,
      p95LatencyMs: 20,
    }));
    const pts = toPerfPoints(series);
    expect(pts.length).toBeLessThanOrEqual(200);
    expect(pts.every((p) => p.availability === 100)).toBe(true);
    expect(pts[0].total).toBe(5);
  });
});
