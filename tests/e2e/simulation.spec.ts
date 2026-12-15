import { expect, test, type Page } from '@playwright/test';
import { apiNodes, gotoView, openApp, resetBackend, shot } from './helpers';

const nodeStatuses = (page: Page, status: string) => page.locator(`[data-testid^="node-status-"][data-status="${status}"]`);

test.describe('simulation scenarios (deterministic simulator, real backend)', () => {
  test.beforeEach(async ({ request }) => {
    await resetBackend(request);
  });

  test('simulated node failure: node goes NotReady -> Repairing -> Recovered, lifecycle and events stay honest', async ({
    page,
    request,
  }) => {
    test.setTimeout(180_000);
    await openApp(page, 'controls');
    await page.getByTestId('ctl-observe-repair').click();
    await expect(page.getByTestId('nav-lifecycle')).toHaveAttribute('aria-current', 'page');

    await gotoView(page, 'topology');
    await expect(nodeStatuses(page, 'Ready')).toHaveCount(3, { timeout: 5_000 }).catch(() => undefined);
    await expect(nodeStatuses(page, 'NotReady')).toHaveCount(1, { timeout: 30_000 });
    await shot(page, 'topology-notready');

    await expect(nodeStatuses(page, 'Repairing')).toHaveCount(1, { timeout: 45_000 });
    const repairing = (await apiNodes(request)).find((n) => n.status === 'Repairing');
    expect(repairing).toBeTruthy();
    await expect(page.getByTestId(`node-repair-${repairing!.name}`)).toContainText('reboot');
    await shot(page, 'topology');

    await gotoView(page, 'overview');
    await expect(page.getByTestId('active-repair-banner')).toBeVisible();
    await expect(page.getByTestId('kpi-active-repair-value')).toHaveText('Yes');

    await gotoView(page, 'lifecycle');
    await expect(page.getByTestId('lifecycle-stage-reboot')).toHaveAttribute('data-status', /in_progress|observed/);
    await expect(page.getByTestId('lifecycle-stage-unhealthy')).toHaveAttribute('data-status', /observed|in_progress/);
    await expect(page.getByTestId('lifecycle-notice')).toBeVisible();
    await shot(page, 'lifecycle');

    // Recovery (simulated reboot ends at ~52 s, node Ready at ~56 s).
    await gotoView(page, 'topology');
    await expect(nodeStatuses(page, 'Recovered')).toHaveCount(1, { timeout: 60_000 });
    await expect(nodeStatuses(page, 'NotReady')).toHaveCount(0);
    await expect(nodeStatuses(page, 'Repairing')).toHaveCount(0);

    await gotoView(page, 'overview');
    await expect(page.getByTestId('kpi-healthy-nodes-value')).toHaveText('3');
    await expect(page.getByTestId('kpi-notready-nodes-value')).toHaveText('0');

    // Timeline markers from /api/timeline carry usable times, and the observed recovery is derived from them.
    await expect(page.getByTestId('recovery-duration')).toHaveAttribute('data-state', /in_progress|recovered/);
    await gotoView(page, 'performance');
    const markers = page.getByTestId('timeline-markers');
    await expect(markers.locator('li').first()).toBeVisible();
    expect(await markers.locator('li').first().innerText()).not.toMatch(/^n\/a/);
    await page.getByTestId('perf-scenario-a').click();
    await shot(page, 'performance-after-repair');

    // Honesty: simulated repair events are SIMULATED and never attributed to aks-auto-repair.
    const events = await (await request.get('/api/events?mode=simulation&limit=500')).json();
    const reboot = events.find((e: { reason: string }) => e.reason === 'NodeRebootStart');
    expect(reboot, 'simulated NodeRebootStart expected').toBeTruthy();
    for (const e of events) {
      expect(e.isAksAutoRepair).toBe(false);
      expect(e.source).toBe('simulation');
      expect(e.component).toBe('simulator');
    }
    await gotoView(page, 'events');
    const rebootRow = page.locator('[data-testid^="event-row-"]', { hasText: 'NodeRebootStart' }).first();
    await expect(rebootRow).toBeVisible();
    await expect(rebootRow).toContainText('SIMULATED');
    await expect(rebootRow).toHaveAttribute('data-auto-repair', 'false');
    await expect(page.getByText('AKS AUTO-REPAIR', { exact: true })).toHaveCount(0);
    await expect(page.locator('[data-testid^="event-row-"][data-auto-repair="true"]')).toHaveCount(0);
    await shot(page, 'events');
  });

  test('pod placement is shown per node and matches /api/pods', async ({ page, request }) => {
    const pods: Array<{ name: string; node: string; scenario: string }> = await (
      await request.get('/api/pods?mode=simulation')
    ).json();
    const demo = pods.filter((p) => p.scenario === 'a' || p.scenario === 'b');
    expect(demo.filter((p) => p.scenario === 'a')).toHaveLength(1);
    expect(demo.filter((p) => p.scenario === 'b')).toHaveLength(3);

    await openApp(page, 'topology');
    const nodes = await apiNodes(request);
    expect(nodes).toHaveLength(3);
    expect(new Set(nodes.map((n) => n.zone)).size).toBe(3);
    for (const n of nodes) await expect(page.getByTestId(`node-card-${n.name}`)).toBeVisible();
    for (const p of demo) {
      await expect(page.getByTestId(`node-card-${p.node}`).getByTestId(`pod-${p.name}`)).toBeVisible();
    }
    // Scenario B replicas are spread over three different nodes.
    const bNodes = new Set(demo.filter((p) => p.scenario === 'b').map((p) => p.node));
    expect(bNodes.size).toBe(3);
  });

  test('availability charts are present and update after a simulated node failure', async ({ page, request }) => {
    test.setTimeout(120_000);
    await openApp(page, 'performance');
    for (const id of ['chart-availability', 'chart-rps', 'chart-latency', 'chart-replicas', 'chart-timeline']) {
      await expect(page.getByTestId(id)).toBeVisible();
    }
    await page.getByTestId('perf-scenario-a').click();
    const chart = page.getByTestId('chart-availability');
    await expect(chart.locator('svg.recharts-surface').first()).toBeVisible();
    const snapshot = () => chart.locator('svg.recharts-surface').first().innerHTML();
    const summary = () => page.getByText(/Window summary: availability/).innerText();

    const before = { svg: await snapshot(), summary: await summary() };
    expect(before.summary).not.toMatch(/availability n\/a/);

    const r = await request.post('/api/simulation/scenario', { data: { scenario: 'node_failure' } });
    expect(r.ok()).toBeTruthy();

    await expect.poll(summary, { timeout: 60_000, intervals: [1000] }).not.toBe(before.summary);
    await expect.poll(snapshot, { timeout: 30_000, intervals: [1000] }).not.toBe(before.svg);
    const availability = async () => parseFloat(((await summary()).match(/availability ([\d.]+)%/) ?? ['', 'NaN'])[1]);
    await expect.poll(availability, { timeout: 60_000, intervals: [1000] }).toBeLessThan(100);
    await shot(page, 'performance');

    // Scenario B stays better than A during a node failure in the simulator (replicas + other nodes).
    await gotoView(page, 'compare');
    const pct = async (id: string) => parseFloat(((await page.getByTestId(id).innerText()).match(/[\d.]+/) ?? ['NaN'])[0]);
    await expect.poll(() => pct('compare-a-availability'), { timeout: 30_000 }).toBeLessThan(100);
    expect(await pct('compare-b-availability')).toBeGreaterThan(await pct('compare-a-availability'));
    await expect(page.getByTestId('compare-pdb-note')).toContainText('voluntary');
    await shot(page, 'compare');
  });

  test('simulated pod failure via the UI: result banner states that no Azure/Kubernetes call was made', async ({ page }) => {
    await openApp(page, 'controls');
    await page.getByTestId('ctl-sim-pod-failure').click();
    await expect(page.getByTestId('action-result')).toContainText('No Azure or Kubernetes calls were made');
    await page.getByTestId('ctl-reset').click();
    await expect(page.getByTestId('action-result')).toContainText('Simulation reset');
  });

  test('simulated auto-repair FAILURE needs manual intervention and is never presented as real', async ({ page, request }) => {
    const r = await request.post('/api/simulation/scenario', { data: { scenario: 'auto_repair_failure' } });
    expect(r.ok()).toBeTruthy();
    await openApp(page, 'events');
    await expect(page.getByTestId('events-table')).toBeVisible();
    await expect(page.getByTestId('mode-banner')).toHaveAttribute('data-mode', 'simulation');
    const events = await (await request.get('/api/events?mode=simulation&limit=500')).json();
    expect(events.every((e: { isAksAutoRepair: boolean }) => !e.isAksAutoRepair)).toBeTruthy();
    expect(events.every((e: { message: string }) => /SIMULATED|simulated/i.test(e.message))).toBeTruthy();
  });
});
