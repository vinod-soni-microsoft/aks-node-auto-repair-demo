import { useEffect, useState } from "react";
import { api, ApiError, streamUrl } from "../api/client";
import type { ConnectionState, Mode, Snapshot } from "../types";

export interface HistoryPoint {
  t: number;
  readyNodes: number;
  unhealthyNodes: number;
  restarts: number;
  notReadyPods: number;
  a: { desired: number; available: number; running: number };
  b: { desired: number; available: number; running: number };
}

export interface DashboardState {
  snapshot: Snapshot | null;
  history: HistoryPoint[];
  connection: ConnectionState;
  /** Human readable reason when telemetry is unavailable for the selected mode. */
  error: string | null;
  /** True when the error means "no data for this mode" (as opposed to a transient network failure). */
  fatal: boolean;
  lastUpdate: number | null;
}

const POLL_MS = 3000;
const STALL_MS = 10_000;
const MAX_HISTORY = 600;

export function describeError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 0) return `backend unreachable (${e.reason ?? "network error"})`;
    if (e.liveUnavailable && e.reason) return e.reason;
    return e.reason ? `${e.detail} – ${e.reason}` : e.detail;
  }
  return e instanceof Error ? e.message : String(e);
}

export function toHistoryPoint(s: Snapshot): HistoryPoint {
  const podsOf = (sc: "a" | "b") => s.pods.filter((p) => p.scenario === sc);
  const running = (sc: "a" | "b") => podsOf(sc).filter((p) => p.phase === "Running" && p.ready).length;
  const demoPods = s.pods.filter((p) => p.scenario === "a" || p.scenario === "b");
  return {
    t: Date.parse(s.overview.refreshedAt) || Date.now(),
    readyNodes: s.overview.readyNodes,
    unhealthyNodes: s.overview.totalNodes - s.overview.readyNodes,
    restarts: demoPods.reduce((n, p) => n + (p.restarts || 0), 0),
    notReadyPods: demoPods.filter((p) => !p.ready).length,
    a: { ...s.overview.replicas.a, running: running("a") },
    b: { ...s.overview.replicas.b, running: running("b") },
  };
}

/**
 * Streams snapshots over SSE (/api/stream) with automatic reconnect and a REST polling fallback.
 * State is reset whenever the mode changes so data from different sources is never mixed.
 */
export function useDashboard(mode: Mode, enabled = true): DashboardState {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [history, setHistory] = useState<HistoryPoint[]>([]);
  const [connection, setConnection] = useState<ConnectionState>("connecting");
  const [error, setError] = useState<string | null>(null);
  const [fatal, setFatal] = useState(false);
  const [lastUpdate, setLastUpdate] = useState<number | null>(null);

  useEffect(() => {
    setSnapshot(null);
    setHistory([]);
    setError(null);
    setFatal(false);
    setLastUpdate(null);
    setConnection("connecting");
    if (!enabled) return;

    let disposed = false;
    let es: EventSource | null = null;
    let pollTimer: ReturnType<typeof setTimeout> | undefined;
    let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
    let watchdog: ReturnType<typeof setTimeout> | undefined;
    let polling = false;
    let attempts = 0;

    const accept = (s: Snapshot) => {
      if (disposed) return;
      if (s?.overview && s.overview.mode !== mode) {
        setFatal(true);
        setError(`backend returned "${s.overview.mode}" data while "${mode}" was requested; data discarded`);
        setSnapshot(null);
        return;
      }
      setSnapshot(s);
      setHistory((h) => [...h, toHistoryPoint(s)].slice(-MAX_HISTORY));
      setError(null);
      setFatal(false);
      setLastUpdate(Date.now());
    };

    const stopPolling = () => {
      polling = false;
      if (pollTimer) clearTimeout(pollTimer);
    };

    const fail = (source: EventSource) => {
      if (disposed || es !== source) return;
      if (watchdog) clearTimeout(watchdog);
      source.close();
      es = null;
      startPolling();
      const delay = Math.min(30_000, 2000 * 2 ** attempts);
      attempts += 1;
      reconnectTimer = setTimeout(connect, delay);
    };

    // Snapshots arrive every 2 s; prolonged silence means a stalled stream (e.g. a proxy that never closed it).
    const armWatchdog = (source: EventSource) => {
      if (watchdog) clearTimeout(watchdog);
      watchdog = setTimeout(() => fail(source), STALL_MS);
    };

    const pollOnce = async () => {
      try {
        const s = await api.snapshotViaRest(mode);
        if (disposed || !polling) return;
        accept(s);
      } catch (e) {
        if (disposed || !polling) return;
        setError(describeError(e));
        if (e instanceof ApiError && e.status > 0) {
          setFatal(true);
          setSnapshot(null);
        } else {
          setFatal(false);
        }
      }
      if (!disposed && polling) pollTimer = setTimeout(pollOnce, POLL_MS);
    };

    const startPolling = () => {
      if (polling) return;
      polling = true;
      setConnection("polling");
      void pollOnce();
    };

    const connect = () => {
      if (disposed) return;
      if (typeof EventSource === "undefined") {
        startPolling();
        return;
      }
      setConnection((c) => (c === "streaming" ? c : "connecting"));
      const source = new EventSource(streamUrl(mode));
      es = source;
      const onSnapshot = (ev: MessageEvent) => {
        if (disposed || es !== source) return;
        try {
          const s = JSON.parse(ev.data as string) as Snapshot;
          attempts = 0;
          stopPolling();
          setConnection("streaming");
          armWatchdog(source);
          accept(s);
        } catch {
          /* ignore malformed frame */
        }
      };
      source.addEventListener("snapshot", onSnapshot as EventListener);
      source.onerror = () => fail(source);
      armWatchdog(source);
    };

    connect();
    return () => {
      disposed = true;
      stopPolling();
      if (watchdog) clearTimeout(watchdog);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      es?.close();
    };
  }, [mode, enabled]);

  return { snapshot, history, connection, error, fatal, lastUpdate };
}
