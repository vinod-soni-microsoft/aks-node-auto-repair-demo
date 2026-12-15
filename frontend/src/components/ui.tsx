import type { ReactNode } from "react";
import { statusStyle } from "../lib/status";
import type { Source } from "../types";

export function Card({
  children,
  className = "",
  testId,
  as: Tag = "section",
  ...rest
}: {
  children: ReactNode;
  className?: string;
  testId?: string;
  as?: "section" | "div" | "article";
  "aria-label"?: string;
  "aria-labelledby"?: string;
}) {
  return (
    <Tag className={`card card-pad ${className}`} data-testid={testId} {...rest}>
      {children}
    </Tag>
  );
}

export function KpiCard({
  testId,
  label,
  value,
  hint,
  tone = "default",
}: {
  testId: string;
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "default" | "good" | "bad" | "warn";
}) {
  const toneCls =
    tone === "good"
      ? "text-green-700 dark:text-green-400"
      : tone === "bad"
        ? "text-red-700 dark:text-red-400"
        : tone === "warn"
          ? "text-orange-700 dark:text-orange-400"
          : "text-slate-900 dark:text-slate-50";
  return (
    <div className="card card-pad" data-testid={testId}>
      <div className="text-xs font-medium uppercase tracking-wide text-muted">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${toneCls}`} data-testid={`${testId}-value`}>
        {value}
      </div>
      {hint && <div className="mt-1 text-xs text-muted">{hint}</div>}
    </div>
  );
}

export function SourceBadge({ source, simulatedLabel = true }: { source: Source; simulatedLabel?: boolean }) {
  const map: Record<Source, { text: string; cls: string }> = {
    simulation: {
      text: simulatedLabel ? "SIMULATED" : "SIMULATION",
      cls: "bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-200",
    },
    replay: { text: "REPLAY", cls: "bg-purple-100 text-purple-900 dark:bg-purple-900/40 dark:text-purple-200" },
    live: { text: "LIVE", cls: "bg-blue-100 text-blue-900 dark:bg-blue-900/40 dark:text-blue-200" },
  };
  const m = map[source] ?? map.simulation;
  return <span className={`badge ${m.cls}`}>{m.text}</span>;
}

export function StatusBadge({ status, testId }: { status: string; testId?: string }) {
  const s = statusStyle(status);
  return (
    <span className={`badge ${s.badge}`} data-testid={testId} data-status={status}>
      <span className={`h-2 w-2 rounded-full ${s.dot}`} aria-hidden="true" />
      {s.label}
    </span>
  );
}

export function Notice({
  tone = "info",
  children,
  testId,
  role,
}: {
  tone?: "info" | "warn" | "error" | "success";
  children: ReactNode;
  testId?: string;
  role?: "status" | "alert";
}) {
  const cls = {
    info: "border-azure-300 bg-azure-50 text-azure-900 dark:border-azure-700 dark:bg-azure-900/30 dark:text-azure-100",
    warn: "border-amber-400 bg-amber-50 text-amber-900 dark:border-amber-600 dark:bg-amber-900/30 dark:text-amber-100",
    error: "border-red-400 bg-red-50 text-red-900 dark:border-red-700 dark:bg-red-900/30 dark:text-red-100",
    success: "border-green-400 bg-green-50 text-green-900 dark:border-green-700 dark:bg-green-900/30 dark:text-green-100",
  }[tone];
  return (
    <div className={`rounded-md border px-3 py-2 text-sm ${cls}`} data-testid={testId} role={role}>
      {children}
    </div>
  );
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center gap-3 py-10 text-muted" role="status" aria-live="polite" data-testid="loading-state">
      <span className="h-5 w-5 animate-spin rounded-full border-2 border-azure-500 border-t-transparent" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-2xl font-semibold text-slate-900 dark:text-slate-50">{title}</h1>
        {subtitle && <p className="mt-1 max-w-3xl text-sm text-muted">{subtitle}</p>}
      </div>
      {actions}
    </div>
  );
}
