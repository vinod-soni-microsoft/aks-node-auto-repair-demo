import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ConfirmDialog } from "./ConfirmDialog";
import { KpiCard, SourceBadge, StatusBadge } from "./ui";
import { formatAvailability } from "../lib/format";
import { expectedConfirmation } from "../lib/confirmation";
import { filterEvents } from "../views/Events";
import type { EventInfo } from "../types";

describe("ConfirmDialog", () => {
  const phrase = expectedConfirmation("aks-demo", "node-0");

  it("enables submit only with the exact phrase and passing preflight", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(
      <ConfirmDialog
        title="Experiment"
        phrase={phrase}
        canSubmit
        checks={[{ id: "c1", label: "Cluster matches", ok: true, detail: "ok" }]}
        submitLabel="Start"
        onSubmit={onSubmit}
        onCancel={() => undefined}
      />,
    );
    const submit = screen.getByTestId("confirm-submit");
    expect(screen.getByTestId("safety-checks")).toHaveTextContent("Cluster matches");
    expect(submit).toBeDisabled();
    await user.type(screen.getByTestId("confirm-input"), "I CONFIRM aks-demo node");
    expect(submit).toBeDisabled();
    await user.type(screen.getByTestId("confirm-input"), "-0");
    expect(submit).toBeEnabled();
    await user.click(submit);
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("stays disabled when preflight failed even if the phrase matches", async () => {
    const user = userEvent.setup();
    render(
      <ConfirmDialog title="E" phrase={phrase} canSubmit={false} submitLabel="Start" onSubmit={() => undefined} onCancel={() => undefined} />,
    );
    await user.type(screen.getByTestId("confirm-input"), phrase);
    expect(screen.getByTestId("confirm-submit")).toBeDisabled();
  });

  it("cancels with Escape", async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    render(<ConfirmDialog title="E" submitLabel="Go" onSubmit={() => undefined} onCancel={onCancel} />);
    await user.keyboard("{Escape}");
    expect(onCancel).toHaveBeenCalled();
  });
});

describe("presentational components", () => {
  it("KPI shows n/a for null availability", () => {
    render(<KpiCard testId="kpi-availability" label="Availability" value={formatAvailability(null)} />);
    expect(screen.getByTestId("kpi-availability-value")).toHaveTextContent("n/a");
  });
  it("labels simulated events with a SIMULATED badge", () => {
    render(<SourceBadge source="simulation" />);
    expect(screen.getByText("SIMULATED")).toBeInTheDocument();
  });
  it("status badge exposes status", () => {
    render(<StatusBadge status="Repairing" testId="s" />);
    expect(screen.getByTestId("s")).toHaveAttribute("data-status", "Repairing");
  });
});

describe("filterEvents", () => {
  const e = (o: Partial<EventInfo>): EventInfo => ({
    id: "1", timestamp: "2026-01-01T00:00:00Z", node: "n0", object: "node/n0", namespace: "", reason: "NodeNotReady",
    message: "boom", type: "Warning", severity: "error", component: "kubelet", category: "node", isAksAutoRepair: false, source: "simulation", ...o,
  });
  const list = [e({ id: "1" }), e({ id: "2", reason: "NodeRebootStart", node: "n1", severity: "info", message: "reboot please" })];
  it("filters by reason, node, severity and text", () => {
    expect(filterEvents(list, { reason: "NodeRebootStart", severity: "", node: "", q: "" })).toHaveLength(1);
    expect(filterEvents(list, { reason: "", severity: "error", node: "", q: "" })).toHaveLength(1);
    expect(filterEvents(list, { reason: "", severity: "", node: "n1", q: "" })[0].id).toBe("2");
    expect(filterEvents(list, { reason: "", severity: "", node: "", q: "REBOOT" })[0].id).toBe("2");
    expect(filterEvents(list, { reason: "", severity: "", node: "", q: "" })).toHaveLength(2);
  });
});
