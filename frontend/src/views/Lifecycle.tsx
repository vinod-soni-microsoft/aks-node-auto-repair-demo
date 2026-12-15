import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useApp } from "../AppContext";
import { DataGate } from "../components/DataGate";
import { Card, Notice, PageHeader, SourceBadge } from "../components/ui";
import { describeError } from "../hooks/useDashboard";
import { formatDateTime } from "../lib/format";
import { LIFECYCLE_NOTICE, mergeStages } from "../lib/lifecycle";
import type { Lifecycle as LifecycleData, LifecycleStatus, Mode } from "../types";

const STATUS_TEXT: Record<LifecycleStatus, string> = {
  not_observed: "Not observed",
  observed: "Observed",
  in_progress: "In progress",
  skipped: "Skipped",
};

const STATUS_CLS: Record<LifecycleStatus, string> = {
  observed: "border-green-600 bg-green-50 text-green-950 dark:bg-green-900/30 dark:text-green-100",
  in_progress: "border-orange-600 bg-orange-50 text-orange-950 ring-2 ring-orange-400 dark:bg-orange-900/30 dark:text-orange-100",
  not_observed: "border-slate-300 bg-white text-slate-700 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-300",
  skipped: "border-dashed border-slate-400 bg-slate-50 text-slate-600 dark:bg-slate-800 dark:text-slate-400",
};

function useLifecycle(mode: Mode) {
  const [data, setData] = useState<LifecycleData | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setData(null);
    setError(null);
    let cancelled = false;
    const load = () =>
      api
        .lifecycle(mode)
        .then((d) => {
          if (!cancelled) {
            setData(d);
            setError(null);
          }
        })
        .catch((e) => {
          if (!cancelled) setError(describeError(e));
        });
    void load();
    const id = setInterval(load, 3000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [mode]);

  return { data, error };
}

function LifecycleBody() {
  const { mode } = useApp();
  const { data, error } = useLifecycle(mode);
  const [selected, setSelected] = useState<string>("healthy");
  const stages = mergeStages(data?.stages);
  const sel = stages.find((s) => s.id === selected) ?? stages[0];
  const selStatus: LifecycleStatus = sel.stage?.status ?? "not_observed";

  return (
    <div className="space-y-4">
      <Notice tone="info" testId="lifecycle-notice">
        {LIFECYCLE_NOTICE}
      </Notice>
      {error && (
        <Notice tone="warn" role="alert">
          Lifecycle data unavailable: {error}. Stages are shown as not observed.
        </Notice>
      )}

      <Card aria-label="Auto-repair lifecycle stepper">
        <div className="flex items-center justify-between">
          <h2 className="h-section">Documented stages</h2>
          {data?.source && <SourceBadge source={data.source} />}
        </div>
        <p className="mt-1 text-sm text-muted">
          A stage is marked <em>Observed</em> or <em>In progress</em> only when the backend reports evidence for it (real
          aks-auto-repair events in Live/Replay, or clearly labelled simulated events). Select a stage for its explanation.
        </p>
        <ol className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3 xl:grid-cols-9" aria-label="Lifecycle stages">
          {stages.map((s, i) => {
            const status: LifecycleStatus = s.stage?.status ?? "not_observed";
            const active = s.id === sel.id;
            return (
              <li key={s.id} className="relative">
                <button
                  type="button"
                  data-testid={`lifecycle-stage-${s.id}`}
                  data-status={status}
                  aria-pressed={active}
                  onClick={() => setSelected(s.id)}
                  className={`h-full w-full rounded-lg border-2 p-2 text-left transition ${STATUS_CLS[status]} ${
                    active ? "outline outline-2 outline-offset-2 outline-azure-500" : ""
                  }`}
                >
                  <span className="flex items-center gap-2 text-xs font-semibold">
                    <span
                      className="flex h-5 w-5 flex-none items-center justify-center rounded-full bg-slate-700 text-white dark:bg-slate-200 dark:text-slate-900"
                      aria-hidden="true"
                    >
                      {i + 1}
                    </span>
                    {STATUS_TEXT[status]}
                  </span>
                  <span className="mt-1 block text-sm font-semibold leading-tight">{s.label}</span>
                  {s.stage?.observedAt && (
                    <span className="mt-1 block text-xs tabular-nums opacity-80">{formatDateTime(s.stage.observedAt)}</span>
                  )}
                </button>
              </li>
            );
          })}
        </ol>
      </Card>

      <Card aria-label="Stage details" testId="lifecycle-detail">
        <div aria-live="polite">
          <h2 className="h-section">{sel.label}</h2>
          <p className="mt-1 text-sm font-medium">{sel.summary}</p>
          <p className="mt-2 text-sm text-muted">{sel.detail}</p>
          <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-3">
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted">Status in this run</dt>
              <dd className="font-medium">{STATUS_TEXT[selStatus]}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted">Observed at</dt>
              <dd className="font-medium">{formatDateTime(sel.stage?.observedAt)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-muted">Evidence</dt>
              <dd className="font-medium">{sel.stage?.evidence || "none"}</dd>
            </div>
          </dl>
        </div>
      </Card>
    </div>
  );
}

export function Lifecycle() {
  return (
    <>
      <PageHeader
        title="Auto-Repair Lifecycle"
        subtitle="How AKS node auto-repair is documented to handle an unhealthy node, overlaid with what has actually been observed."
      />
      <DataGate>{() => <LifecycleBody />}</DataGate>
    </>
  );
}
