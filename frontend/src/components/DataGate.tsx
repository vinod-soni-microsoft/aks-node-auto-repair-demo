import type { ReactNode } from "react";
import { useApp } from "../AppContext";
import type { Snapshot } from "../types";
import { Notice, Spinner } from "./ui";

/** Renders loading / error / stale states; children only see data for the selected mode. */
export function DataGate({ children }: { children: (s: Snapshot) => ReactNode }) {
  const { mode, dash, navigate } = useApp();
  const { snapshot, error, fatal } = dash;

  if (snapshot) {
    return (
      <>
        {error && (
          <div className="mb-3">
            <Notice tone="warn" role="alert" testId="stale-notice">
              Telemetry refresh failed: {error}. Showing the last {mode} data received
              {dash.lastUpdate ? ` at ${new Date(dash.lastUpdate).toLocaleTimeString([], { hour12: false })}` : ""}.
            </Notice>
          </div>
        )}
        {children(snapshot)}
      </>
    );
  }

  if (error && (fatal || dash.connection === "polling")) {
    const prefix =
      mode === "live"
        ? "Live telemetry unavailable"
        : mode === "replay"
          ? "Replay data unavailable"
          : "Simulation data unavailable";
    return (
      <div className="card card-pad" data-testid="error-state" role="alert">
        <h2 className="text-lg font-semibold text-red-700 dark:text-red-400">
          {prefix}: {error}
        </h2>
        <p className="mt-2 text-sm text-muted">
          {mode === "live"
            ? "Live mode never falls back to simulated data. Check the dashboard-api identity and cluster access, or switch to Simulation mode."
            : mode === "replay"
              ? "Start a replay of a recording from Demo Controls to view captured events."
              : "The dashboard API did not return simulation data. Retrying automatically."}
        </p>
        {mode === "replay" && (
          <button type="button" className="btn-primary mt-3" onClick={() => navigate("controls")}>
            Open Demo Controls
          </button>
        )}
      </div>
    );
  }
  return <Spinner label={`Waiting for ${mode} telemetry…`} />;
}
