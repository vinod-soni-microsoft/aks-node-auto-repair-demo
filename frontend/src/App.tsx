import { useState } from "react";
import { AppContext } from "./AppContext";
import { ModeBanner, ModeSwitch } from "./components/ModeBanner";
import { useConfig } from "./hooks/useConfig";
import { useDashboard } from "./hooks/useDashboard";
import { useHashView, type ViewId } from "./hooks/useHashView";
import { useTheme } from "./hooks/useTheme";
import type { Mode } from "./types";
import { Compare } from "./views/Compare";
import { Controls } from "./views/Controls";
import { Events } from "./views/Events";
import { Learn } from "./views/Learn";
import { Lifecycle } from "./views/Lifecycle";
import { Overview } from "./views/Overview";
import { Performance } from "./views/Performance";
import { Topology } from "./views/Topology";

const NAV: Array<{ id: ViewId; label: string }> = [
  { id: "overview", label: "Overview" },
  { id: "topology", label: "Topology" },
  { id: "lifecycle", label: "Auto-Repair Lifecycle" },
  { id: "events", label: "Events" },
  { id: "performance", label: "Performance" },
  { id: "compare", label: "Compare A vs B" },
  { id: "controls", label: "Demo Controls" },
  { id: "learn", label: "Learn" },
];

export default function App() {
  const [mode, setMode] = useState<Mode>("simulation");
  const { theme, toggle } = useTheme();
  const { view, setView } = useHashView();
  const { config, error: configError } = useConfig();
  const dash = useDashboard(mode);

  const ctx = { mode, setMode, config, configError, dash, navigate: setView };

  return (
    <AppContext.Provider value={ctx}>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2 focus:text-slate-900"
      >
        Skip to content
      </a>
      <div className="sticky top-0 z-40">
        <ModeBanner />
      </div>
      <header className="border-b border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900">
          <div className="mx-auto flex max-w-screen-2xl flex-wrap items-center justify-between gap-3 px-4 py-3">
            <div className="flex items-center gap-3">
              <div
                className="flex h-9 w-9 items-center justify-center rounded-md bg-azure-500 text-lg font-bold text-white"
                aria-hidden="true"
              >
                ⎈
              </div>
              <div>
                <div className="text-base font-semibold leading-tight">AKS Node Auto-Repair and Resiliency Dashboard</div>
                <div className="text-xs text-muted">
                  {config
                    ? `${config.cluster.clusterName} · ${config.cluster.region}${config.readOnly ? " · read-only" : ""}`
                    : configError
                      ? "Backend unreachable – retrying…"
                      : "Connecting to dashboard API…"}
                </div>
              </div>
            </div>
            <div className="flex items-center gap-3">
              <ModeSwitch />
              <button
                type="button"
                className="btn-secondary"
                data-testid="theme-toggle"
                aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
                aria-pressed={theme === "dark"}
                onClick={toggle}
              >
                <span aria-hidden="true">{theme === "dark" ? "☀" : "☾"}</span>
                {theme === "dark" ? "Light" : "Dark"}
              </button>
            </div>
          </div>
          <nav aria-label="Dashboard views" className="mx-auto max-w-screen-2xl overflow-x-auto px-2">
            <ul className="flex min-w-max gap-1">
              {NAV.map((n) => {
                const active = n.id === view;
                return (
                  <li key={n.id}>
                    <button
                      type="button"
                      data-testid={`nav-${n.id}`}
                      aria-current={active ? "page" : undefined}
                      onClick={() => setView(n.id)}
                      className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium ${
                        active
                          ? "border-azure-500 text-azure-700 dark:text-azure-300"
                          : "border-transparent text-slate-700 hover:border-slate-300 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white"
                      }`}
                    >
                      {n.label}
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>
        </header>

      <main id="main" className="mx-auto max-w-screen-2xl px-4 py-5" tabIndex={-1}>
        {view === "overview" && <Overview />}
        {view === "topology" && <Topology />}
        {view === "lifecycle" && <Lifecycle />}
        {view === "events" && <Events />}
        {view === "performance" && <Performance />}
        {view === "compare" && <Compare />}
        {view === "controls" && <Controls />}
        {view === "learn" && <Learn />}
      </main>
      <footer className="mx-auto max-w-screen-2xl px-4 pb-8 text-xs text-muted">
        Demonstration dashboard. AKS node auto-repair is best effort and is not covered by an SLA; displayed durations are
        observed values, not guarantees.
      </footer>
    </AppContext.Provider>
  );
}
