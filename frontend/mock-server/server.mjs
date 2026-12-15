// MOCK BACKEND – for frontend development and UI verification ONLY.
// Serves the endpoints from docs/DESIGN-CONTRACT.md section 6 with synthetic, deterministic data.
// Nothing here talks to Azure or Kubernetes. Everything is simulated; node names are prefixed "mock-".
//
//   node mock-server/server.mjs                       simulation + replay only; live = 503 live_unavailable;
//                                                     experiments = 503 experiments_disabled
//   node mock-server/server.mjs --live --experiments  also serves MOCK data under mode=live (clearly
//                                                     synthetic) and accepts experiments (affects the mock only)
//   PORT=8000 (default)
import http from "node:http";

const args = new Set(process.argv.slice(2));
const LIVE = args.has("--live");
const EXPERIMENTS = args.has("--experiments");
const PORT = Number(process.env.PORT ?? 8000);

const CLUSTER = {
  subscriptionName: "MOCK subscription (not a real Azure subscription)",
  resourceGroup: "rg-aks-autorepair-demo",
  clusterName: "aks-autorepair-demo",
  region: "eastus2",
};
const NODES = ["mock-aks-nodepool1-vmss000000", "mock-aks-nodepool1-vmss000001", "mock-aks-nodepool1-vmss000002"];
const ZONES = ["1", "2", "3"];
const BASE_TRANSITION = Date.now() - 3 * 24 * 3600 * 1000;

const rnd = (n) => {
  const x = Math.sin(n * 12.9898) * 43758.5453;
  return x - Math.floor(x);
};

// ---------- scenario scripts (time t in seconds since scenario start; simulated/compressed timings) ----------
const ev = (t, reason, message, o = {}) => ({
  t,
  reason,
  message,
  type: o.type ?? "Normal",
  severity: o.severity ?? "info",
  category: o.category ?? "node",
  node: o.node === undefined ? NODES[0] : o.node,
  object: o.object ?? `node/${NODES[0]}`,
  namespace: o.namespace ?? "",
  component: o.component ?? "simulator",
});
const mk = (t, kind, label) => ({ t, kind, label, node: NODES[0] });

const repairLc = { healthy: [-1e9, null], unhealthy: [0, null], detected: [15, null], detection_period: [20, null] };

const SCENARIOS = {
  normal: {
    status: () => ({ status: "Ready" }),
    aUp: () => 1,
    bUp: () => 3,
    aNode: () => 0,
    events: [],
    markers: [],
    trans: [],
    lifecycle: { healthy: [-1e9, null] },
  },
  pod_failure: {
    status: () => ({ status: "Ready" }),
    aUp: (t) => (t >= 0 && t < 8 ? 0 : 1),
    bUp: (t) => (t >= 0 && t < 8 ? 2 : 3),
    aNode: () => 0,
    restartsA: 8,
    events: [
      ev(0, "Killing", "Stopping container demo-app (simulated pod failure)", { category: "container", object: "pod/demo-app-a-7d9f6c-x1", namespace: "aks-demo-a" }),
      ev(1, "Scheduled", "Successfully assigned aks-demo-a/demo-app-a-7d9f6c-x1 (simulated)", { category: "scheduling", object: "pod/demo-app-a-7d9f6c-x1", namespace: "aks-demo-a", component: "simulator" }),
      ev(8, "Started", "Started container demo-app (simulated)", { category: "container", object: "pod/demo-app-a-7d9f6c-x1", namespace: "aks-demo-a" }),
    ],
    markers: [mk(1, "availability_dip", "Availability dip (pod failure)"), mk(8, "recovery", "Pods recovered")],
    trans: [],
    lifecycle: { healthy: [-1e9, null] },
  },
  cordon_drain: {
    status: () => ({ status: "Ready", unschedulable: true, taints: ["node.kubernetes.io/unschedulable:NoSchedule"] }),
    aUp: (t) => (t >= 2 && t < 8 ? 0 : 1),
    bUp: (t) => (t >= 2 && t < 10 ? 2 : 3),
    aNode: (t) => (t >= 2 ? 1 : 0),
    events: [
      ev(0, "NodeNotSchedulable", `Node ${NODES[0]} status is now: NodeNotSchedulable (simulated cordon)`),
      ev(2, "Killing", "Evicting pods from node (simulated drain – voluntary disruption, not auto-repair)", { type: "Normal", category: "eviction", object: "pod/demo-app-a-7d9f6c-x1", namespace: "aks-demo-a" }),
      ev(3, "Scheduled", "Pods rescheduled to other nodes (simulated)", { category: "scheduling", object: "pod/demo-app-a-7d9f6c-x1", namespace: "aks-demo-a" }),
    ],
    markers: [mk(2, "availability_dip", "Availability dip (drain)"), mk(8, "recovery", "Pods recovered")],
    trans: [],
    lifecycle: { healthy: [-1e9, null] },
  },
  node_failure: {
    status: (t) => (t >= 0 && t < 150 ? { status: "NotReady" } : { status: "Ready" }),
    aUp: (t) => (t >= 0 && t < 40 ? 0 : 1),
    bUp: (t) => (t >= 0 && t < 45 ? 2 : 3),
    aNode: (t) => (t >= 40 ? 1 : 0),
    events: [
      ev(0, "NodeNotReady", `Node ${NODES[0]} status is now: NodeNotReady (simulated)`, { type: "Warning", severity: "error", component: "simulator" }),
      ev(40, "TaintManagerEviction", "Marking for deletion Pod aks-demo-a/demo-app-a (simulated)", { type: "Warning", severity: "warning", category: "eviction", object: "pod/demo-app-a-7d9f6c-x1", namespace: "aks-demo-a" }),
      ev(48, "Started", "Started container demo-app on replacement pod (simulated)", { category: "container", object: "pod/demo-app-b-5c8d-r2", namespace: "aks-demo-b" }),
      ev(150, "NodeReady", `Node ${NODES[0]} status is now: NodeReady (simulated)`),
    ],
    markers: [mk(0, "node_failure", "Node failure (simulated)"), mk(2, "availability_dip", "Availability dip"), mk(150, "recovery", "Node Ready again")],
    trans: [0, 150],
    lifecycle: { healthy: [-1e9, null], unhealthy: [0, null] },
  },
  auto_repair_success: {
    status: (t) => {
      if (t < 0) return { status: "Ready" };
      if (t < 20) return { status: "NotReady" };
      if (t < 45) return { status: "Repairing", repair: { action: "reboot", t: 20 } };
      if (t < 75) return { status: "Recovered" };
      return { status: "Ready" };
    },
    aUp: (t) => (t >= 0 && t < 40 ? 0 : 1),
    bUp: (t) => (t >= 0 && t < 45 ? 2 : 3),
    aNode: (t) => (t >= 40 ? 1 : 0),
    restartsB0: 45,
    events: [
      ev(0, "NodeNotReady", `Node ${NODES[0]} status is now: NodeNotReady (simulated)`, { type: "Warning", severity: "error" }),
      ev(20, "NodeRebootStart", "SIMULATED reboot action (not a real aks-auto-repair event)", { type: "Normal", category: "auto-repair" }),
      ev(44, "NodeRebootEnd", "SIMULATED reboot completed (not a real aks-auto-repair event)", { category: "auto-repair" }),
      ev(45, "NodeReady", `Node ${NODES[0]} status is now: NodeReady (simulated)`),
    ],
    markers: [mk(0, "node_failure", "Node failure (simulated)"), mk(20, "repair_start", "Simulated reboot start"), mk(44, "repair_end", "Simulated reboot end"), mk(45, "recovery", "Node recovered (simulated)")],
    trans: [0, 20, 45, 75],
    lifecycle: { ...repairLc, reboot: [20, 44], recovered_or_manual: [45, null] },
    skipped: { reimage: 45, redeploy: 45, retry: 45 },
    evidence: { reboot: "Simulated NodeRebootStart/End events", recovered_or_manual: "Node returned to Ready (simulated)" },
  },
  auto_repair_failure: {
    status: (t) => {
      if (t < 0) return { status: "Ready" };
      if (t < 20) return { status: "NotReady" };
      if (t < 44) return { status: "Repairing", repair: { action: "reboot", t: 20 } };
      if (t < 60) return { status: "NotReady" };
      if (t < 90) return { status: "Repairing", repair: { action: "reimage", t: 60 } };
      if (t < 110) return { status: "NotReady" };
      if (t < 140) return { status: "Repairing", repair: { action: "redeploy", t: 110 } };
      return { status: "NotReady" };
    },
    aUp: (t) => (t >= 0 && t < 40 ? 0 : 1),
    bUp: (t) => (t >= 0 ? 2 : 3),
    aNode: (t) => (t >= 40 ? 1 : 0),
    events: [
      ev(0, "NodeNotReady", `Node ${NODES[0]} status is now: NodeNotReady (simulated)`, { type: "Warning", severity: "error" }),
      ev(20, "NodeRebootStart", "SIMULATED reboot action (not a real aks-auto-repair event)", { category: "auto-repair" }),
      ev(44, "NodeRebootEnd", "SIMULATED reboot completed; node still unhealthy", { category: "auto-repair" }),
      ev(60, "NodeReimageStart", "SIMULATED reimage action", { category: "auto-repair" }),
      ev(90, "NodeReimageEnd", "SIMULATED reimage completed; node still unhealthy", { category: "auto-repair" }),
      ev(110, "NodeRedeployStart", "SIMULATED redeploy action", { category: "auto-repair" }),
      ev(140, "NodeRedeployError", "SIMULATED redeploy failure: operation failed (simulated unsuccessful repair)", { type: "Warning", severity: "error", category: "auto-repair" }),
      ev(160, "NodeNotReady", "SIMULATED: repair attempts exhausted – manual intervention / Microsoft Support required", { type: "Warning", severity: "error" }),
    ],
    markers: [mk(0, "node_failure", "Node failure (simulated)"), mk(20, "repair_start", "Simulated reboot start"), mk(60, "repair_start", "Simulated reimage start"), mk(110, "repair_start", "Simulated redeploy start"), mk(140, "repair_error", "Simulated redeploy error"), mk(160, "other", "Manual intervention required (simulated)")],
    trans: [0],
    lifecycle: { ...repairLc, reboot: [20, 44], reimage: [60, 90], redeploy: [110, 140], retry: [145, null], recovered_or_manual: [160, null] },
    evidence: { reboot: "Simulated NodeRebootStart/End", reimage: "Simulated NodeReimageStart/End", redeploy: "Simulated NodeRedeployError", recovered_or_manual: "Not recovered – manual intervention required (simulated)" },
  },
};

// ---------- runs ----------
const runs = {
  simulation: { scenario: "normal", start: Date.now() - 60_000, speed: 1, id: 1 },
  live: { scenario: "normal", start: Date.now() - 60_000, speed: 1, id: 1, trafficStoppedAt: null },
  replay: null,
};
let experiment = null;
const recordings = [
  {
    id: "example-simulated-auto-repair",
    name: "Example – simulated auto-repair success (MOCK)",
    capturedFrom: "simulation",
    capturedAt: new Date(Date.now() - 86400_000).toISOString(),
    durationSeconds: 120,
    description: "Pre-seeded mock recording. Origin: simulation (not a real cluster).",
    scenario: "auto_repair_success",
  },
];

const tRel = (run, nowMs) => ((nowMs - run.start) / 1000) * (run.speed || 1);
const absMs = (run, t) => run.start + (t / (run.speed || 1)) * 1000;
const iso = (ms) => new Date(ms).toISOString();
const runFor = (mode) => (mode === "replay" ? runs.replay : mode === "live" ? runs.live : runs.simulation);

// ---------- world builders ----------
function nodesAt(run, source, now) {
  const sc = SCENARIOS[run.scenario];
  const t = tRel(run, now);
  const st = sc.status(t);
  const pods = podsAt(run, source, now);
  return NODES.map((name, i) => {
    const mine = pods.filter((p) => p.node === name);
    const failing = i === 0 ? st.status : "Ready";
    const lastTrans = [...sc.trans].filter((x) => x <= t).pop();
    const cpu = failing === "NotReady" || failing === "Repairing" ? null : Math.round(18 + rnd(i + Math.floor(now / 5000)) * 25);
    return {
      name,
      zone: ZONES[i],
      vmSku: "Standard_D2s_v7",
      status: failing,
      kubeletVersion: "v1.33.5 (mock)",
      cpuPct: cpu,
      memPct: cpu === null ? null : Math.round(35 + rnd(i * 7 + 3) * 20),
      podCount: mine.length,
      appReplicas: { a: mine.filter((p) => p.scenario === "a").length, b: mine.filter((p) => p.scenario === "b").length },
      readyTransitionTime: iso(i === 0 && lastTrans !== undefined ? absMs(run, lastTrans) : BASE_TRANSITION),
      unschedulable: i === 0 && !!st.unschedulable,
      taints: i === 0 && st.taints ? st.taints : [],
      activeRepair: i === 0 && st.repair ? { action: st.repair.action, startedAt: iso(absMs(run, st.repair.t)) } : null,
      source,
    };
  });
}

function podsAt(run, source, now) {
  const sc = SCENARIOS[run.scenario];
  const t = tRel(run, now);
  const started = iso(run.start - 3600_000);
  const aUp = sc.aUp(t) === 1;
  const bUp = sc.bUp(t);
  const b0Node = t >= 45 && sc.bUp(0) !== 3 && run.scenario !== "auto_repair_failure" && run.scenario !== "normal" ? 1 : 0;
  const pods = [
    { name: "demo-app-a-7d9f6c-x1", namespace: "aks-demo-a", scenario: "a", node: NODES[sc.aNode(t)], phase: aUp ? "Running" : "Pending", ready: aUp, restarts: sc.restartsA && t >= sc.restartsA ? 1 : 0 },
    { name: "demo-app-b-5c8d-p0", namespace: "aks-demo-b", scenario: "b", node: NODES[b0Node], phase: bUp === 3 ? "Running" : "Unknown", ready: bUp === 3, restarts: sc.restartsB0 && t >= sc.restartsB0 ? 1 : 0 },
    { name: "demo-app-b-5c8d-p1", namespace: "aks-demo-b", scenario: "b", node: NODES[1], phase: "Running", ready: true, restarts: 0 },
    { name: "demo-app-b-5c8d-p2", namespace: "aks-demo-b", scenario: "b", node: NODES[2], phase: "Running", ready: true, restarts: 0 },
    { name: "loadgen-6b7c-q9", namespace: "aks-demo-tools", scenario: "tools", node: NODES[1], phase: "Running", ready: true, restarts: 0 },
    { name: "dashboard-api-77d4-k2", namespace: "aks-demo-tools", scenario: "tools", node: NODES[2], phase: "Running", ready: true, restarts: 0 },
    { name: "dashboard-web-5f6b-z8", namespace: "aks-demo-tools", scenario: "tools", node: NODES[2], phase: "Running", ready: true, restarts: 0 },
    { name: "coredns-5d78-aa1", namespace: "kube-system", scenario: "system", node: NODES[1], phase: "Running", ready: true, restarts: 0 },
    { name: "coredns-5d78-bb2", namespace: "kube-system", scenario: "system", node: NODES[2], phase: "Running", ready: true, restarts: 0 },
  ];
  return pods.map((p) => ({ ...p, startedAt: started, source }));
}

function eventsAt(run, source, now) {
  const t = tRel(run, now);
  const base = [
    { t: -120, reason: "Scheduled", message: "Successfully assigned aks-demo-b/demo-app-b-5c8d-p1 (MOCK)", node: NODES[1], category: "scheduling", object: "pod/demo-app-b-5c8d-p1", namespace: "aks-demo-b", component: "default-scheduler" },
    { t: -118, reason: "Started", message: "Started container demo-app (MOCK)", node: NODES[1], category: "container", object: "pod/demo-app-b-5c8d-p1", namespace: "aks-demo-b", component: "kubelet" },
  ].map((e) => ({ type: "Normal", severity: "info", ...e }));
  const all = [...base, ...SCENARIOS[run.scenario].events].filter((e) => e.t <= t);
  return all
    .map((e, i) => ({
      id: `${source}-${run.id}-${i}-${e.reason}`,
      timestamp: iso(absMs(run, e.t)),
      node: e.node,
      object: e.object,
      namespace: e.namespace,
      reason: e.reason,
      message: e.message,
      type: e.type,
      severity: e.severity,
      component: source === "live" ? "mock-live" : e.component,
      category: e.category,
      isAksAutoRepair: false,
      source,
    }))
    .reverse();
}

function timelineAt(run, source, now) {
  const t = tRel(run, now);
  return SCENARIOS[run.scenario].markers
    .filter((m) => m.t <= t)
    .map((m, i) => ({ id: `${source}-${run.id}-m${i}`, t: iso(absMs(run, m.t)), kind: m.kind, node: m.node, label: m.label, source }));
}

function lifecycleAt(run, source, now) {
  const sc = SCENARIOS[run.scenario];
  const t = tRel(run, now);
  const labels = {
    healthy: "Healthy", unhealthy: "Unhealthy", detected: "Detected", detection_period: "Detection period",
    reboot: "Reboot", reimage: "Reimage", redeploy: "Redeploy", retry: "Retry", recovered_or_manual: "Recovered or manual",
  };
  const stages = Object.keys(labels).map((id) => {
    const span = sc.lifecycle[id];
    let status = "not_observed";
    let observedAt = null;
    if (id === "healthy") status = "observed";
    if (span && id !== "healthy") {
      const [s, e] = span;
      if (t >= s) {
        status = e !== null && t < e ? "in_progress" : "observed";
        observedAt = iso(absMs(run, s));
      }
    }
    if (status === "not_observed" && sc.skipped?.[id] !== undefined && t >= sc.skipped[id]) status = "skipped";
    return { id, label: labels[id], status, observedAt, evidence: status === "not_observed" ? null : (sc.evidence?.[id] ?? (source === "simulation" ? "Simulated" : null)) };
  });
  return { stages, documented: true, source };
}

function seriesFor(run, key, now, windowSec, trafficStoppedAt) {
  const sc = SCENARIOS[run.scenario];
  const out = [];
  const endSec = Math.floor(now / 1000);
  for (let s = endSec - windowSec; s <= endSec; s++) {
    const ms = s * 1000;
    if (trafficStoppedAt && ms >= trafficStoppedAt) {
      out.push({ t: iso(ms), total: 0, success: 0, failed: 0, avgLatencyMs: null, p95LatencyMs: null });
      continue;
    }
    const t = tRel(run, ms);
    const rps = 5;
    let failed = 0;
    if (key === "a") failed = sc.aUp(t) === 0 ? rps : 0;
    else failed = sc.bUp(t) < 3 && ((t >= 0 && t < 5) || (t >= 40 && t < 42 && run.scenario !== "pod_failure")) ? 1 : 0;
    const success = rps - failed;
    const lat = 18 + Math.round(rnd(s + (key === "a" ? 1 : 2)) * 14);
    out.push({
      t: iso(ms),
      total: rps,
      success,
      failed,
      avgLatencyMs: success ? lat + (failed ? 200 : 0) : null,
      p95LatencyMs: failed ? 2000 : lat + 30,
    });
  }
  return out;
}

function metricsAt(run, source, now, windowSec, extra = {}) {
  const targets = {};
  for (const key of ["a", "b"]) {
    const series = seriesFor(run, key, now, windowSec, extra.trafficStoppedAt);
    const total = series.reduce((n, p) => n + p.total, 0);
    const success = series.reduce((n, p) => n + p.success, 0);
    const failed = series.reduce((n, p) => n + p.failed, 0);
    const lats = series.filter((p) => p.avgLatencyMs !== null);
    const avg = lats.length ? lats.reduce((n, p) => n + p.avgLatencyMs, 0) / lats.length : null;
    const p95 = lats.length ? Math.max(...series.map((p) => p.p95LatencyMs ?? 0)) : null;
    const timeouts = key === "a" ? failed : Math.round(failed / 2);
    targets[key] = {
      total, success, failed,
      availabilityPct: total ? (success / total) * 100 : null,
      avgLatencyMs: avg, p95LatencyMs: p95,
      statusCodes: { 200: success, 503: failed - timeouts, timeout: timeouts, error: 0 },
      podsSeen: key === "a" ? { "demo-app-a-7d9f6c-x1": { node: NODES[0], count: success } } : {
        "demo-app-b-5c8d-p0": { node: NODES[0], count: Math.round(success / 3) },
        "demo-app-b-5c8d-p1": { node: NODES[1], count: Math.round(success / 3) },
        "demo-app-b-5c8d-p2": { node: NODES[2], count: Math.round(success / 3) },
      },
      series,
    };
  }
  const sc = SCENARIOS[run.scenario];
  const rep = (desired, upFn) => {
    const pts = [];
    for (let s = Math.floor(now / 1000) - windowSec; s <= Math.floor(now / 1000); s += 5) {
      const up = upFn(tRel(run, s * 1000));
      pts.push({ t: iso(s * 1000), desired, available: up, running: up });
    }
    return pts;
  };
  return {
    running: !extra.trafficStoppedAt, rps: 5, timeoutSeconds: 2, startedAt: iso(run.start), generatedAt: iso(now),
    targets,
    replicas: { a: rep(1, sc.aUp), b: rep(3, sc.bUp) },
    source,
  };
}

function overviewAt(run, source, now, mode, extra = {}) {
  const sc = SCENARIOS[run.scenario];
  const t = tRel(run, now);
  const nodes = nodesAt(run, source, now);
  const m = metricsAt(run, source, now, 300, extra);
  const total = m.targets.a.total + m.targets.b.total;
  const success = m.targets.a.success + m.targets.b.success;
  const all = [...m.targets.a.series, ...m.targets.b.series].filter((p) => p.avgLatencyMs !== null);
  return {
    ...CLUSTER,
    kubernetesVersion: "1.33.5 (mock)",
    totalNodes: nodes.length,
    readyNodes: nodes.filter((n) => n.status === "Ready" || n.status === "Recovered").length,
    notReadyNodes: nodes.filter((n) => n.status === "NotReady").length,
    repairingNodes: nodes.filter((n) => n.status === "Repairing").length,
    activeRepair: nodes.some((n) => n.activeRepair),
    totalPods: podsAt(run, source, now).length,
    replicas: { a: { desired: 1, available: sc.aUp(t) }, b: { desired: 3, available: sc.bUp(t) } },
    availability: { a: m.targets.a.availabilityPct, b: m.targets.b.availabilityPct },
    http: {
      successRatePct: total ? (success / total) * 100 : null,
      failureRatePct: total ? ((total - success) / total) * 100 : null,
      avgLatencyMs: all.length ? all.reduce((n, p) => n + p.avgLatencyMs, 0) / all.length : null,
      p95LatencyMs: all.length ? Math.max(...all.map((p) => p.p95LatencyMs ?? 0)) : null,
      windowSeconds: 300,
    },
    refreshedAt: iso(now),
    mode,
    source,
  };
}

// ---------- request handling ----------
const json = (res, status, body, headers = {}) => {
  res.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "no-store", ...headers });
  res.end(JSON.stringify(body));
};
const readBody = (req) =>
  new Promise((resolve) => {
    let d = "";
    req.on("data", (c) => (d += c));
    req.on("end", () => {
      try { resolve(d ? JSON.parse(d) : {}); } catch { resolve({}); }
    });
  });

// returns {run, source, extra} or sends an error and returns null
function resolveMode(res, mode) {
  if (mode === "live") {
    if (!LIVE) {
      json(res, 503, { detail: "live_unavailable", reason: "MOCK server started without --live: no Kubernetes access (this is a mock)" });
      return null;
    }
    return { run: runs.live, source: "live", extra: { trafficStoppedAt: runs.live.trafficStoppedAt } };
  }
  if (mode === "replay") {
    if (!runs.replay) {
      json(res, 409, { detail: "no_replay_active", reason: "Start a replay of a recording first" });
      return null;
    }
    return { run: runs.replay, source: "replay", extra: {} };
  }
  return { run: runs.simulation, source: "simulation", extra: {} };
}

function snapshot(ctx, mode, now) {
  return {
    overview: overviewAt(ctx.run, ctx.source, now, mode, ctx.extra),
    nodes: nodesAt(ctx.run, ctx.source, now),
    pods: podsAt(ctx.run, ctx.source, now),
    events: eventsAt(ctx.run, ctx.source, now).slice(0, 50),
    metrics: metricsAt(ctx.run, ctx.source, now, 300, ctx.extra),
    timeline: timelineAt(ctx.run, ctx.source, now),
  };
}

const eventsToCsv = (events) => {
  const cols = ["timestamp", "node", "reason", "message", "type", "severity", "component", "category", "isAksAutoRepair", "source"];
  const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  return [cols.join(","), ...events.map((e) => cols.map((c) => esc(e[c])).join(","))].join("\n");
};

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, "http://localhost");
  const p = url.pathname;
  const q = url.searchParams;
  const mode = q.get("mode") ?? "simulation";
  const now = Date.now();
  const log = () => console.log(`${req.method} ${req.url}`);
  if (p !== "/api/stream") log();

  try {
    if (p === "/api/health") return json(res, 200, { status: "ok", version: "mock" });
    if (p === "/api/config") {
      return json(res, 200, {
        liveAvailable: LIVE,
        liveReason: LIVE ? null : "MOCK server started without --live",
        experimentsEnabled: EXPERIMENTS,
        readOnly: !EXPERIMENTS,
        cluster: CLUSTER,
        version: "mock",
      });
    }

    if (p === "/api/stream") {
      const ctx = resolveMode(res, mode);
      if (!ctx) return;
      res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache", Connection: "keep-alive" });
      const send = () => {
        const c = resolveMode({ writeHead() {}, end() {} }, mode) ?? null;
        if (!c) return;
        res.write(`event: snapshot\ndata: ${JSON.stringify(snapshot(c, mode, Date.now()))}\n\n`);
      };
      send();
      const t1 = setInterval(send, 2000);
      const t2 = setInterval(() => res.write(": heartbeat\n\n"), 15000);
      req.on("close", () => { clearInterval(t1); clearInterval(t2); });
      return;
    }

    if (["/api/overview", "/api/nodes", "/api/pods", "/api/events", "/api/metrics", "/api/timeline", "/api/lifecycle"].includes(p)) {
      const ctx = resolveMode(res, mode);
      if (!ctx) return;
      const { run, source, extra } = ctx;
      if (p === "/api/overview") return json(res, 200, overviewAt(run, source, now, mode, extra));
      if (p === "/api/nodes") return json(res, 200, nodesAt(run, source, now));
      if (p === "/api/pods") return json(res, 200, podsAt(run, source, now));
      if (p === "/api/metrics") return json(res, 200, metricsAt(run, source, now, Number(q.get("window") ?? 300), extra));
      if (p === "/api/timeline") return json(res, 200, timelineAt(run, source, now));
      if (p === "/api/lifecycle") return json(res, 200, lifecycleAt(run, source, now));
      let list = eventsAt(run, source, now);
      if (q.get("reason")) list = list.filter((e) => e.reason === q.get("reason"));
      if (q.get("node")) list = list.filter((e) => e.node === q.get("node"));
      if (q.get("severity")) list = list.filter((e) => e.severity === q.get("severity"));
      if (q.get("q")) list = list.filter((e) => `${e.reason} ${e.message}`.toLowerCase().includes(q.get("q").toLowerCase()));
      return json(res, 200, list.slice(0, Number(q.get("limit") ?? 200)));
    }

    if (p === "/api/events/export") {
      const ctx = resolveMode(res, mode);
      if (!ctx) return;
      const list = eventsAt(ctx.run, ctx.source, now);
      const fmt = q.get("format") === "csv" ? "csv" : "json";
      return (res.writeHead(200, {
        "Content-Type": fmt === "csv" ? "text/csv" : "application/json",
        "Content-Disposition": `attachment; filename="events-${mode}.${fmt}"`,
      }), res.end(fmt === "csv" ? eventsToCsv(list) : JSON.stringify(list, null, 2)));
    }

    if (p === "/api/recordings" && req.method === "GET") return json(res, 200, recordings);
    if (p === "/api/recordings" && req.method === "POST") {
      const body = await readBody(req);
      const rec = { id: `rec-${recordings.length + 1}`, name: body.name ?? "Capture", capturedFrom: body.mode === "live" ? "live" : "simulation", capturedAt: iso(now), durationSeconds: 60, scenario: runs[body.mode === "live" ? "live" : "simulation"].scenario };
      recordings.push(rec);
      return json(res, 200, rec);
    }
    if (p === "/api/report" && req.method === "POST") {
      const body = await readBody(req);
      const ctx = resolveMode(res, body.mode ?? "simulation");
      if (!ctx) return;
      const content = `# MOCK demonstration report\n\nSection source: ${ctx.source}\n\nGenerated by the frontend mock server – not real data.\n`;
      res.writeHead(200, { "Content-Type": "text/markdown", "Content-Disposition": `attachment; filename="report-${ctx.source}.${body.format ?? "md"}"` });
      return res.end(body.format === "json" ? JSON.stringify({ source: ctx.source, mock: true }) : content);
    }

    if (p === "/api/simulation/scenario" && req.method === "POST") {
      const body = await readBody(req);
      if (!SCENARIOS[body.scenario]) return json(res, 422, { detail: "unknown_scenario" });
      runs.simulation = { scenario: body.scenario, start: now, speed: 1, id: runs.simulation.id + 1 };
      return json(res, 200, { scenario: body.scenario, startedAt: iso(now) });
    }
    if (p === "/api/simulation/reset" && req.method === "POST") {
      runs.simulation = { scenario: "normal", start: now - 60_000, speed: 1, id: runs.simulation.id + 1 };
      return json(res, 200, { scenario: "normal" });
    }
    if (p === "/api/simulation/state") return json(res, 200, { scenario: runs.simulation.scenario, startedAt: iso(runs.simulation.start) });
    if (p === "/api/replay/start" && req.method === "POST") {
      const body = await readBody(req);
      const rec = recordings.find((r) => r.id === body.recordingId);
      if (!rec) return json(res, 404, { detail: "recording_not_found" });
      runs.replay = { scenario: rec.scenario ?? "auto_repair_success", start: now, speed: Number(body.speed) || 1, id: (runs.replay?.id ?? 0) + 1 };
      return json(res, 200, { active: true });
    }
    if (p === "/api/replay/stop" && req.method === "POST") {
      runs.replay = null;
      return json(res, 200, { active: false });
    }
    if (p === "/api/replay/state") return json(res, 200, { active: !!runs.replay });

    // privileged endpoints
    if (p.startsWith("/api/experiments/") || p.startsWith("/api/workloads/") || p.startsWith("/api/traffic/")) {
      if (!EXPERIMENTS) return json(res, 503, { detail: "experiments_disabled" });
      const body = req.method === "POST" ? await readBody(req) : {};
      if (p === "/api/experiments/preflight") {
        const hostsTools = [NODES[1], NODES[2]].includes(body.targetNode);
        const checks = [
          { id: "cluster", label: "Kube context cluster matches expected cluster", ok: true, detail: CLUSTER.clusterName },
          { id: "node-exists", label: "Target node exists and belongs to expected MC_ resource group", ok: NODES.includes(body.targetNode), detail: body.targetNode ?? "" },
          { id: "ready-nodes", label: ">= 3 Ready nodes before start", ok: true, detail: "3 Ready" },
          { id: "scenario-b", label: "Scenario B available == desired and PDB allows", ok: true, detail: "3/3, PDB minAvailable 2" },
          { id: "no-tools", label: "Target node hosts no aks-demo-tools pod (dashboard/loadgen)", ok: !hostsTools, detail: hostsTools ? "Node hosts dashboard/loadgen – abort" : "OK" },
          ...(body.scenario === "chaos_vmss_shutdown" ? [{ id: "shutdown-taint", label: "Shutdown taint likely excludes native auto-repair", ok: true, detail: "WARNING: a VMSS shutdown is likely NOT repaired by AKS auto-repair" }] : []),
        ];
        return json(res, 200, { preflightId: `pf-${now}`, ok: checks.every((c) => c.ok), checks, expiresAt: iso(now + 120_000) });
      }
      if (p === "/api/experiments/start") {
        const expected = `I CONFIRM ${CLUSTER.clusterName} ${body.targetNode}`;
        if (body.confirmation !== expected) return json(res, 400, { detail: "confirmation_mismatch" });
        const scn = body.scenario === "pod_failure" ? "pod_failure" : body.scenario === "cordon_drain" ? "cordon_drain" : "node_failure";
        runs.live = { ...runs.live, scenario: scn, start: now, id: runs.live.id + 1 };
        experiment = { state: "running", scenario: body.scenario, targetNode: body.targetNode, startedAt: iso(now), note: "MOCK experiment – no real cluster was touched" };
        return json(res, 200, experiment);
      }
      if (p === "/api/experiments/stop") {
        runs.live = { ...runs.live, scenario: "normal", start: now - 60_000, id: runs.live.id + 1 };
        experiment = { state: "stopped", rollback: "complete (mock)" };
        return json(res, 200, experiment);
      }
      if (p === "/api/experiments/current") return json(res, 200, experiment ?? { state: "idle" });
      if (p.startsWith("/api/workloads/")) return json(res, 200, { applied: true, mock: true });
      if (p === "/api/traffic/start") { runs.live.trafficStoppedAt = null; return json(res, 200, { running: true }); }
      if (p === "/api/traffic/stop") { runs.live.trafficStoppedAt = now; return json(res, 200, { running: false }); }
    }

    json(res, 404, { detail: "not_found" });
  } catch (e) {
    console.error(e);
    json(res, 500, { detail: String(e) });
  }
});

server.listen(PORT, () => {
  console.log(`MOCK backend on http://localhost:${PORT} (live=${LIVE ? "mock data" : "503 live_unavailable"}, experiments=${EXPERIMENTS ? "mock enabled" : "503 experiments_disabled"})`);
  console.log("All data is synthetic. Nothing talks to Azure or Kubernetes.");
});
