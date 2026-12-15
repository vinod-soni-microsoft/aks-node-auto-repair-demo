import type { Mode } from "../types";
import { useApp } from "../AppContext";

export const MODE_META: Record<Mode, { label: string; banner: string; cls: string }> = {
  live: {
    label: "Live AKS",
    banner: "LIVE – real Azure/Kubernetes telemetry",
    cls: "bg-azure-600 text-white",
  },
  simulation: {
    label: "Simulation",
    banner: "SIMULATION – educational, not real AKS behaviour",
    cls: "bg-amber-400 text-slate-950",
  },
  replay: {
    label: "Replay",
    banner: "REPLAY – previously captured events",
    cls: "bg-purple-700 text-white",
  },
};

export function ModeBanner() {
  const { mode, dash } = useApp();
  const meta = MODE_META[mode];
  const conn = dash.fatal
    ? "Telemetry unavailable"
    : dash.connection === "streaming"
      ? "Streaming (SSE)"
      : dash.connection === "polling"
        ? "Polling fallback (REST)"
        : "Connecting…";
  return (
    <div
      className={`${meta.cls} px-4 py-2 text-sm font-semibold`}
      data-testid="mode-banner"
      data-mode={mode}
      role="status"
      aria-live="polite"
    >
      <div className="mx-auto flex max-w-screen-2xl flex-wrap items-center justify-between gap-2">
        <span>{meta.banner}</span>
        <span className="text-xs font-medium opacity-90">{conn}</span>
      </div>
    </div>
  );
}

export function ModeSwitch() {
  const { mode, setMode, config } = useApp();
  const order: Mode[] = ["live", "simulation", "replay"];
  return (
    <div
      role="radiogroup"
      aria-label="Data mode"
      data-testid="mode-switch"
      className="inline-flex overflow-hidden rounded-md border border-slate-300 bg-white dark:border-slate-600 dark:bg-slate-800"
    >
      {order.map((m) => {
        const active = m === mode;
        const unavailable = m === "live" && config && !config.liveAvailable;
        return (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={active}
            data-testid={`mode-${m}`}
            title={unavailable ? `Live unavailable: ${config?.liveReason ?? "no Kubernetes access"}` : undefined}
            onClick={() => setMode(m)}
            className={`px-3 py-1.5 text-sm font-medium transition-colors ${
              active
                ? "bg-azure-500 text-white"
                : "text-slate-800 hover:bg-slate-100 dark:text-slate-100 dark:hover:bg-slate-700"
            }`}
          >
            {MODE_META[m].label}
            {unavailable ? <span aria-hidden="true"> ⚠</span> : null}
          </button>
        );
      })}
    </div>
  );
}
