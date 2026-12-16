import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, downloadReport } from "../api/client";
import { useApp } from "../AppContext";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { Card, Notice, PageHeader } from "../components/ui";
import { describeError } from "../hooks/useDashboard";
import { expectedConfirmation } from "../lib/confirmation";
import { formatDateTime } from "../lib/format";
import type { LiveScenario, PreflightResult, Recording } from "../types";

const LIVE_SCENARIOS: Array<{ id: LiveScenario; label: string; hint: string }> = [
  { id: "pod_failure", label: "Pod failure (delete one demo pod)", hint: "Deletes a single pod in the demo namespaces." },
  { id: "cordon_drain", label: "Cordon & drain one node", hint: "A voluntary disruption – this is NOT node auto-repair." },
  {
    id: "node_kubelet_stop",
    label: "Stop kubelet on one node (EXPERIMENTAL)",
    hint: "Produces a real NotReady and is the only candidate that may trigger native AKS auto-repair. Requires the experimental flag on the runner.",
  },
  {
    id: "chaos_vmss_shutdown",
    label: "Chaos Studio VMSS shutdown",
    hint: "Likely excluded from native auto-repair because of the shutdown taint; preflight will warn.",
  },
];

type Dialog = { type: "experiment" } | { type: "workload"; which: "a" | "b" } | { type: "traffic"; on: boolean } | null;

function ExperimentDialog({
  scenario,
  targetNode,
  clusterName,
  onClose,
  onStarted,
  onDisabled,
}: {
  scenario: LiveScenario;
  targetNode: string;
  clusterName: string;
  onClose: () => void;
  onStarted: () => void;
  onDisabled: () => void;
}) {
  const [pre, setPre] = useState<PreflightResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .preflight(scenario, targetNode)
      .then((r) => !cancelled && setPre(r))
      .catch((e) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.experimentsDisabled) {
          onDisabled();
          onClose();
          return;
        }
        setError(`Preflight failed: ${describeError(e)}`);
      })
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scenario, targetNode]);

  const phrase = expectedConfirmation(clusterName, targetNode);
  const submit = async () => {
    if (!pre) return;
    if (Date.parse(pre.expiresAt) < Date.now()) {
      setError("The preflight result has expired. Close this dialog and start again.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.startExperiment({ scenario, targetNode, preflightId: pre.preflightId, confirmation: phrase });
      onStarted();
      onClose();
    } catch (e) {
      if (e instanceof ApiError && e.experimentsDisabled) {
        onDisabled();
        onClose();
        return;
      }
      setError(`Start failed: ${describeError(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <ConfirmDialog
      title="Initiate approved live failure experiment"
      danger
      description={
        <>
          This <strong>will really disrupt</strong> node <code>{targetNode}</code> of cluster <code>{clusterName}</code> (scenario{" "}
          <code>{scenario}</code>). Review the safety checks; all must pass. You can stop and roll back at any time with “Stop
          active experiment”.
        </>
      }
      checks={pre?.checks ?? null}
      checksLoading={loading}
      phrase={phrase}
      canSubmit={!!pre?.ok}
      submitLabel="Start live experiment"
      busy={busy}
      error={error}
      onSubmit={submit}
      onCancel={onClose}
    />
  );
}

export function Controls() {
  const { mode, setMode, config, dash, navigate } = useApp();
  const [dialog, setDialog] = useState<Dialog>(null);
  const [msg, setMsg] = useState<{ tone: "info" | "success" | "error" | "warn"; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [runnerDisabled, setRunnerDisabled] = useState(false);
  const [dialogBusy, setDialogBusy] = useState(false);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [scenario, setScenario] = useState<LiveScenario>("pod_failure");
  const [target, setTarget] = useState("");
  const [recordings, setRecordings] = useState<Recording[]>([]);
  const [recordingsError, setRecordingsError] = useState<string | null>(null);
  const [recordingId, setRecordingId] = useState("");
  const [speed, setSpeed] = useState(1);
  const [format, setFormat] = useState<"html" | "json" | "md">("html");
  const [current, setCurrent] = useState<Record<string, unknown> | null>(null);

  const nodes = useMemo(() => dash.snapshot?.nodes ?? [], [dash.snapshot]);
  const clusterName = config?.cluster.clusterName ?? dash.snapshot?.overview.clusterName ?? "";
  const isSim = mode === "simulation";
  const isLive = mode === "live";
  const isReplay = mode === "replay";
  const readOnly = !!config && (config.readOnly || !config.experimentsEnabled);
  const liveDisabled = readOnly || runnerDisabled;

  useEffect(() => {
    if (!target && nodes.length > 0) setTarget(nodes[0].name);
  }, [nodes, target]);

  const loadRecordings = useCallback(() => {
    api
      .recordings()
      .then((r) => {
        setRecordings(r);
        setRecordingsError(null);
        // prefer the real live capture over the simulated seed
        setRecordingId((id) => id || (r.find((x) => x.capturedFrom === "live") ?? r[0])?.id || "");
      })
      .catch((e: unknown) => {
        setRecordings([]);
        setRecordingsError(e instanceof Error ? e.message : String(e));
      });
  }, []);
  const recordingsCount = useRef(0);
  recordingsCount.current = recordings.length;
  useEffect(() => {
    loadRecordings();
    // keep retrying while the list is empty (e.g. the port-forward dropped or the API was restarting)
    const t = setInterval(() => {
      if (recordingsCount.current === 0) loadRecordings();
    }, 5000);
    return () => clearInterval(t);
  }, [loadRecordings]);

  useEffect(() => {
    if (!isLive || liveDisabled) {
      setCurrent(null);
      return;
    }
    let cancelled = false;
    const load = () =>
      api
        .currentExperiment()
        .then((c) => !cancelled && setCurrent(c))
        .catch((e) => {
          if (e instanceof ApiError && e.experimentsDisabled) setRunnerDisabled(true);
        });
    void load();
    const id = setInterval(load, 5000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [isLive, liveDisabled]);

  const run = async (key: string, fn: () => Promise<unknown>, success: string | ((r: unknown) => string), then?: () => void) => {
    setBusy(key);
    setMsg(null);
    try {
      const r = await fn();
      setMsg({ tone: "success", text: typeof success === "string" ? success : success(r) });
      then?.();
    } catch (e) {
      if (e instanceof ApiError && e.experimentsDisabled) {
        setRunnerDisabled(true);
        setMsg({ tone: "warn", text: "Live actions are disabled (experiments_disabled): the dashboard is read-only." });
      } else {
        setMsg({ tone: "error", text: `${key} failed: ${describeError(e)}` });
      }
    } finally {
      setBusy(null);
    }
  };

  const simScenario = (id: string, label: string, then?: () => void) =>
    run(label, () => api.simScenario(id), `Simulation scenario started: ${label}. No Azure or Kubernetes calls were made.`, then);

  const confirmLive = async (fn: () => Promise<unknown>, label: string) => {
    setDialogBusy(true);
    setDialogError(null);
    try {
      await fn();
      setDialog(null);
      setMsg({ tone: "success", text: `${label} requested.` });
    } catch (e) {
      if (e instanceof ApiError && e.experimentsDisabled) {
        setRunnerDisabled(true);
        setDialog(null);
      } else {
        setDialogError(`${label} failed: ${describeError(e)}`);
      }
    } finally {
      setDialogBusy(false);
    }
  };

  const openDialog = (d: Dialog) => {
    setDialogError(null);
    setDialog(d);
  };

  const selectedRec = recordings.find((r) => r.id === recordingId);
  const scn = LIVE_SCENARIOS.find((s) => s.id === scenario);
  const simOnlyHint = isSim ? undefined : "Available in Simulation mode only";
  const liveHint = isLive ? (liveDisabled ? "Live actions are read-only" : undefined) : "Switch to Live AKS mode to use live actions";

  return (
    <>
      <PageHeader
        title="Demo Controls"
        subtitle="Simulation actions only change the built-in simulator and never touch Azure or Kubernetes. Live actions go through a confirmation dialog with safety checks."
      />

      <div aria-live="polite" className="mb-3 min-h-[2.5rem]" data-testid="action-result">
        {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      </div>

      {(readOnly || runnerDisabled) && (
        <div className="mb-4">
          <Notice tone="warn" testId="readonly-notice" role="status">
            <strong>Read-only:</strong> live actions (deploy, traffic, experiments) are disabled because the experiment runner
            is not enabled or not reachable (experiments_disabled). Observing live telemetry, simulation and replay still work.
          </Notice>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Card aria-label="Simulation controls">
          <h2 className="h-section">Simulation</h2>
          <p className="mt-1 text-sm text-muted">
            Educational scenarios. Events are labelled SIMULATED and never claim to come from aks-auto-repair.
            {!isSim && " Switch to Simulation mode to use these controls."}
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" className="btn-secondary" data-testid="ctl-sim-pod-failure" disabled={!isSim || !!busy} title={simOnlyHint} onClick={() => simScenario("pod_failure", "Pod failure")}>
              Simulate pod failure
            </button>
            <button type="button" className="btn-secondary" data-testid="ctl-sim-node-failure" disabled={!isSim || !!busy} title={simOnlyHint} onClick={() => simScenario("node_failure", "Node failure")}>
              Simulate node failure
            </button>
            <button type="button" className="btn-secondary" data-testid="ctl-sim-cordon-drain" disabled={!isSim || !!busy} title={simOnlyHint} onClick={() => simScenario("cordon_drain", "Cordon & drain")}>
              Simulate cordon &amp; drain
            </button>
            <button type="button" className="btn-secondary" data-testid="ctl-sim-repair-failure" disabled={!isSim || !!busy} title={simOnlyHint} onClick={() => simScenario("auto_repair_failure", "Unsuccessful repair (manual intervention)")}>
              Simulate unsuccessful repair
            </button>
            <button
              type="button"
              className="btn-primary"
              data-testid="ctl-observe-repair"
              disabled={!!busy}
              onClick={() =>
                isSim
                  ? simScenario("auto_repair_success", "Auto-repair success", () => navigate("lifecycle"))
                  : navigate("lifecycle")
              }
            >
              Observe node auto-repair
            </button>
            <button
              type="button"
              className="btn-secondary"
              data-testid="ctl-reset"
              disabled={isLive || !!busy}
              title={isLive ? "Reset applies to Simulation and Replay only" : undefined}
              onClick={() =>
                isReplay
                  ? run("Stop replay", () => api.replayStop(), "Replay stopped.")
                  : run("Reset simulation", () => api.simReset(), "Simulation reset to the normal state.")
              }
            >
              {isReplay ? "Stop replay" : "Reset simulation"}
            </button>
            <button type="button" className="btn-secondary" data-testid="ctl-compare" onClick={() => navigate("compare")}>
              Compare A vs B
            </button>
          </div>
          {!isSim && (
            <p className="mt-2 text-xs text-muted">“Observe node auto-repair” only opens the lifecycle view in {isLive ? "Live" : "Replay"} mode – it changes nothing.</p>
          )}
        </Card>

        <Card aria-label="Traffic and workloads">
          <h2 className="h-section">Traffic &amp; sample workloads</h2>
          <p className="mt-1 text-sm text-muted">
            {isSim
              ? "In Simulation mode these restore the simulator's steady state; no real traffic or deployments are involved."
              : isLive
                ? "Live actions: apply the baked-in sample manifests or control the load generator. Each asks for confirmation."
                : "Not available while replaying captured events."}
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              className="btn-secondary"
              data-testid="ctl-start-traffic"
              disabled={isReplay || !!busy || (isLive && liveDisabled)}
              title={isLive ? liveHint : undefined}
              onClick={() => (isSim ? simScenario("normal", "Start traffic (steady state)") : openDialog({ type: "traffic", on: true }))}
            >
              Start traffic
            </button>
            <button
              type="button"
              className="btn-secondary"
              data-testid="ctl-stop-traffic"
              disabled={isReplay || !!busy || (isLive && liveDisabled)}
              title={isLive ? liveHint : undefined}
              onClick={() =>
                isSim
                  ? setMsg({ tone: "info", text: "Simulation generates synthetic traffic continuously; nothing to stop. Use Live mode to control the real load generator." })
                  : openDialog({ type: "traffic", on: false })
              }
            >
              Stop traffic
            </button>
            <button
              type="button"
              className="btn-secondary"
              data-testid="ctl-deploy-a"
              disabled={isReplay || !!busy || (isLive && liveDisabled)}
              title={isLive ? liveHint : undefined}
              onClick={() => (isSim ? simScenario("normal", "Deploy single-replica app (A)") : openDialog({ type: "workload", which: "a" }))}
            >
              Deploy single-replica app (A)
            </button>
            <button
              type="button"
              className="btn-secondary"
              data-testid="ctl-deploy-b"
              disabled={isReplay || !!busy || (isLive && liveDisabled)}
              title={isLive ? liveHint : undefined}
              onClick={() => (isSim ? simScenario("normal", "Deploy resilient app (B)") : openDialog({ type: "workload", which: "b" }))}
            >
              Deploy resilient app (B)
            </button>
          </div>
        </Card>

        <Card aria-label="Live failure experiment" className="xl:col-span-2">
          <h2 className="h-section">Approved live failure experiment</h2>
          <p className="mt-1 text-sm text-muted">
            Really disrupts one node of the demo cluster. Native AKS auto-repair is proven only by events reported by the
            <code className="mx-1">aks-auto-repair</code> component – pod deletion, drain or shutdown are not proof of it, and
            repair timing is best effort, never an SLA.
          </p>
          <div className="mt-3 grid gap-3 md:grid-cols-2">
            <div>
              <label htmlFor="exp-scenario" className="block text-xs font-medium text-muted">
                Experiment scenario
              </label>
              <select id="exp-scenario" className="input w-full" value={scenario} onChange={(e) => setScenario(e.target.value as LiveScenario)} data-testid="exp-scenario">
                {LIVE_SCENARIOS.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.label}
                  </option>
                ))}
              </select>
              <p className="mt-1 text-xs text-muted">{scn?.hint}</p>
            </div>
            <div>
              <label htmlFor="exp-node" className="block text-xs font-medium text-muted">
                Target node (exactly one)
              </label>
              <select id="exp-node" className="input w-full" value={target} onChange={(e) => setTarget(e.target.value)} data-testid="exp-node">
                {nodes.length === 0 && <option value="">No nodes available</option>}
                {nodes.map((n) => (
                  <option key={n.name} value={n.name}>
                    {n.name} (zone {n.zone}, {n.status})
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              className="btn-danger"
              data-testid="ctl-live-experiment"
              disabled={!isLive || liveDisabled || !target || !!busy}
              title={liveHint}
              onClick={() => openDialog({ type: "experiment" })}
            >
              Initiate approved live failure experiment
            </button>
            <button
              type="button"
              className="btn-warn"
              data-testid="ctl-stop-experiment"
              disabled={isReplay || !!busy}
              title={isLive ? "Emergency stop and rollback (always allowed)" : "Resets the simulation"}
              onClick={() =>
                isLive
                  ? run("Stop experiment", () => api.stopExperiment(), "Stop requested: rollback (uncordon, restore replicas, delete chaos pods) in progress.")
                  : run("Stop experiment", () => api.simReset(), "Simulated experiment stopped and simulation reset.")
              }
            >
              Stop active experiment
            </button>
          </div>
          {!isLive && <p className="mt-2 text-xs text-muted">Switch to Live AKS mode to enable live experiments.</p>}
          {current && (
            <details className="mt-3 text-sm" open>
              <summary className="cursor-pointer font-medium">Current experiment state</summary>
              <pre className="mt-2 max-h-48 overflow-auto rounded bg-slate-100 p-2 text-xs dark:bg-slate-800" data-testid="experiment-current">
                {JSON.stringify(current, null, 2)}
              </pre>
            </details>
          )}
        </Card>

        <Card aria-label="Replay">
          <h2 className="h-section">Replay captured events</h2>
          <p className="mt-1 text-sm text-muted">
            Replays a previously captured recording. Each recording is labelled with its true origin (live or simulation).
          </p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="rec" className="block text-xs font-medium text-muted">
                Recording
              </label>
              <select id="rec" className="input w-full" value={recordingId} onChange={(e) => setRecordingId(e.target.value)} data-testid="replay-recording">
                {recordings.length === 0 && <option value="">No recordings available</option>}
                {recordings.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name ?? r.id} (captured from {r.capturedFrom})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="speed" className="block text-xs font-medium text-muted">
                Speed
              </label>
              <select id="speed" className="input w-full" value={speed} onChange={(e) => setSpeed(Number(e.target.value))} data-testid="replay-speed">
                {[1, 2, 5, 10].map((v) => (
                  <option key={v} value={v}>
                    {v}×
                  </option>
                ))}
              </select>
            </div>
          </div>
          {recordingsError && (
            <p className="mt-2 text-xs text-red-600" role="alert" data-testid="replay-error">
              Could not load recordings: {recordingsError}. Retrying every 5 s.{" "}
              <button type="button" className="underline" onClick={loadRecordings} data-testid="replay-refresh">
                Refresh now
              </button>
            </p>
          )}
          {selectedRec?.description && <p className="mt-2 text-xs text-muted">{selectedRec.description}</p>}
          {selectedRec?.capturedAt && <p className="text-xs text-muted">Captured {formatDateTime(selectedRec.capturedAt)}</p>}
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              className="btn-primary"
              data-testid="ctl-replay"
              disabled={!recordingId || !!busy}
              onClick={() => run("Replay", () => api.replayStart(recordingId, speed), "Replay started. Switching to Replay mode.", () => setMode("replay"))}
            >
              Replay captured events
            </button>
            <button type="button" className="btn-secondary" data-testid="ctl-replay-stop" disabled={!!busy} onClick={() => run("Stop replay", () => api.replayStop(), "Replay stopped.")}>
              Stop replay
            </button>
            <button
              type="button"
              className="btn-secondary"
              data-testid="ctl-record"
              disabled={isReplay || !!busy}
              title={isReplay ? "Cannot capture while replaying" : undefined}
              onClick={() => run("Capture", () => api.createRecording({ name: `Capture ${new Date().toLocaleString()}`, mode }), `Recording captured from ${mode} data.`, loadRecordings)}
            >
              Capture current session
            </button>
          </div>
        </Card>

        <Card aria-label="Report">
          <h2 className="h-section">Demonstration report</h2>
          <p className="mt-1 text-sm text-muted">
            Exports a report for the current mode{isReplay && selectedRec ? ` and recording “${selectedRec.name ?? selectedRec.id}”` : ""}. Each
            section is labelled live / replay / simulation.
          </p>
          <div className="mt-3 flex flex-wrap items-end gap-3">
            <div>
              <label htmlFor="fmt" className="block text-xs font-medium text-muted">
                Format
              </label>
              <select id="fmt" className="input" value={format} onChange={(e) => setFormat(e.target.value as "html" | "json" | "md")} data-testid="report-format">
                <option value="html">HTML</option>
                <option value="md">Markdown</option>
                <option value="json">JSON</option>
              </select>
            </div>
            <button
              type="button"
              className="btn-primary"
              data-testid="ctl-export-report"
              disabled={!!busy}
              onClick={() =>
                run(
                  "Export report",
                  () => downloadReport({ mode, format, recordingId: isReplay ? recordingId || undefined : undefined }),
                  (r) => `Report exported: ${(r as { filename: string }).filename}`,
                )
              }
            >
              Export demonstration report
            </button>
          </div>
        </Card>
      </div>

      {dialog?.type === "experiment" && (
        <ExperimentDialog
          scenario={scenario}
          targetNode={target}
          clusterName={clusterName}
          onClose={() => setDialog(null)}
          onStarted={() => setMsg({ tone: "success", text: "Live experiment started. Use “Stop active experiment” for emergency stop and rollback." })}
          onDisabled={() => setRunnerDisabled(true)}
        />
      )}
      {dialog?.type === "workload" && (
        <ConfirmDialog
          title={`Deploy ${dialog.which === "a" ? "single-replica (A)" : "resilient (B)"} sample app to the live cluster`}
          description={
            <>
              Applies the baked-in manifests to namespace <code>aks-demo-{dialog.which}</code> of cluster <code>{clusterName}</code>.
              Only the sample app is touched.
            </>
          }
          submitLabel="Deploy"
          busy={dialogBusy}
          error={dialogError}
          onSubmit={() => void confirmLive(() => api.deployWorkload(dialog.which), `Deploy ${dialog.which.toUpperCase()}`)}
          onCancel={() => setDialog(null)}
        />
      )}
      {dialog?.type === "traffic" && (
        <ConfirmDialog
          title={`${dialog.on ? "Start" : "Stop"} the live load generator`}
          description={
            <>
              {dialog.on ? "Starts" : "Stops"} synthetic HTTP traffic against the demo apps in <code>aks-demo-a</code> and{" "}
              <code>aks-demo-b</code>. {dialog.on ? "" : "Availability will show n/a while no requests are sent."}
            </>
          }
          submitLabel={dialog.on ? "Start traffic" : "Stop traffic"}
          busy={dialogBusy}
          error={dialogError}
          onSubmit={() =>
            void confirmLive(() => (dialog.on ? api.trafficStart() : api.trafficStop()), dialog.on ? "Start traffic" : "Stop traffic")
          }
          onCancel={() => setDialog(null)}
        />
      )}
    </>
  );
}
