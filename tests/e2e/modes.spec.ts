import { expect, test } from '@playwright/test';
import { VIEWS, bannerText, gotoView, openApp, resetBackend, setMode, shot } from './helpers';

test.describe('mode honesty: live / simulation / replay', () => {
  test.beforeEach(async ({ request }) => {
    await resetBackend(request);
  });

  test('the three modes have distinct banner text and colour class', async ({ page, request }) => {
    await openApp(page);
    const seen: Record<string, { text: string; cls: string; bg: string }> = {};
    const capture = async (mode: 'live' | 'simulation' | 'replay') => {
      await setMode(page, mode);
      const banner = page.getByTestId('mode-banner');
      seen[mode] = {
        text: await bannerText(page),
        cls: (await banner.getAttribute('class')) ?? '',
        bg: await banner.evaluate((e) => getComputedStyle(e).backgroundColor),
      };
    };
    await capture('simulation');
    await capture('live');
    // Replay needs an active replay to show data; the banner itself does not.
    await capture('replay');
    expect(seen.live.text).toContain('LIVE – real Azure/Kubernetes telemetry');
    expect(seen.simulation.text).toContain('SIMULATION – educational, not real AKS behaviour');
    expect(seen.replay.text).toContain('REPLAY – previously captured events');
    expect(seen.live.cls).toMatch(/bg-azure/);
    expect(seen.simulation.cls).toMatch(/bg-amber/);
    expect(seen.replay.cls).toMatch(/bg-purple/);
    expect(new Set(Object.values(seen).map((s) => s.bg)).size).toBe(3);
    expect(new Set(Object.values(seen).map((s) => s.text.split(' ')[0])).size).toBe(3);
    await request.post('/api/replay/stop');
  });

  test('live mode without a cluster shows an explicit unavailable state and never simulated data', async ({ page, request }) => {
    const api = await request.get('/api/overview?mode=live');
    expect(api.status()).toBe(503);
    expect(await api.json()).toMatchObject({ detail: 'live_unavailable' });
    const cfg = await (await request.get('/api/config')).json();
    expect(cfg.liveAvailable).toBe(false);
    expect(cfg.liveReason).toBeTruthy();

    await openApp(page);
    await setMode(page, 'live');
    const liveRequests: string[] = [];
    page.on('request', (r) => {
      if (r.url().includes('/api/')) liveRequests.push(r.url());
    });
    for (const [id] of VIEWS) {
      if (id === 'controls' || id === 'learn') continue;
      await gotoView(page, id);
      await expect(page.getByTestId('error-state')).toContainText('Live telemetry unavailable');
      await expect(page.getByTestId('error-state')).toContainText('never falls back to simulated data');
      await expect(page.getByText('SIMULATED', { exact: true })).toHaveCount(0);
      await expect(page.getByTestId('kpi-total-nodes')).toHaveCount(0);
    }
    expect(await bannerText(page)).toContain('LIVE');
    expect(await bannerText(page)).not.toContain('SIMULATION –');
    await page.waitForTimeout(1500);
    const simulationCalls = liveRequests.filter((u) => /mode=simulation/.test(u));
    expect(simulationCalls, simulationCalls.join('\n')).toEqual([]);
    await expect(page.getByTestId('mode-live')).toHaveAttribute('title', /Live unavailable/);
    await shot(page, 'live-unavailable');
  });

  test('replay mode without an active replay explains how to start one', async ({ page }) => {
    await openApp(page);
    await setMode(page, 'replay');
    await expect(page.getByTestId('error-state')).toContainText('Replay data unavailable');
    await expect(page.getByTestId('error-state').getByRole('button', { name: 'Open Demo Controls' })).toBeVisible();
  });

  test('replay of the seeded recording works and is labelled REPLAY (and as captured from simulation)', async ({ page, request }) => {
    const recs = await (await request.get('/api/recordings')).json();
    const seeded = recs.find((r: { id: string }) => r.id === 'sample-simulation-auto-repair');
    expect(seeded).toBeTruthy();
    expect(seeded.capturedFrom).toBe('simulation');

    await openApp(page, 'controls');
    await expect(page.getByTestId('replay-recording')).toContainText('captured from simulation');
    await page.getByTestId('replay-recording').selectOption('sample-simulation-auto-repair');
    await page.getByTestId('replay-speed').selectOption('10');
    await page.getByTestId('ctl-replay').click();

    await expect(page.getByTestId('mode-banner')).toHaveAttribute('data-mode', 'replay');
    expect(await bannerText(page)).toContain('REPLAY – previously captured events');
    await expect(page.getByTestId('mode-banner')).toHaveClass(/bg-purple/);

    await gotoView(page, 'overview');
    await expect(page.getByTestId('kpi-last-refresh')).toContainText('source: replay');
    await expect(page.getByTestId('kpi-total-nodes-value')).toHaveText('3');
    await expect(page.getByText('REPLAY', { exact: true }).first()).toBeVisible();

    await gotoView(page, 'events');
    const rows = page.locator('[data-testid^="event-row-"]');
    await expect.poll(() => rows.count(), { timeout: 30_000 }).toBeGreaterThan(0);
    await expect(rows.first()).toContainText('REPLAY');
    // A replay of a simulated recording must never claim real AKS auto-repair.
    await expect(page.locator('[data-testid^="event-row-"][data-auto-repair="true"]')).toHaveCount(0);
    await shot(page, 'replay');

    const nodes = await (await request.get('/api/nodes?mode=replay')).json();
    expect(nodes.length).toBe(3);
    expect(nodes.every((n: { source: string }) => n.source === 'replay')).toBeTruthy();
    const overview = await (await request.get('/api/overview?mode=replay')).json();
    expect(overview.source).toBe('replay');

    await gotoView(page, 'controls');
    await page.getByTestId('ctl-replay-stop').click();
    await expect(page.getByTestId('action-result')).toContainText('Replay stopped');
    const after = await request.get('/api/overview?mode=replay');
    expect(after.status()).toBe(409);
  });
});
