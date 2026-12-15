import { expect, test } from '@playwright/test';
import path from 'node:path';
import { openApp, resetBackend, saveDownload, setMode, shot } from './helpers';

const TMP = path.resolve(__dirname, '..', '.tmp', 'downloads');
const SECTION_IDS = ['cluster', 'nodes', 'lifecycle', 'auto-repair-events', 'availability', 'recovery', 'timeline'];

test.describe('demonstration report export', () => {
  test.beforeEach(async ({ request }) => {
    await resetBackend(request);
  });

  for (const format of ['html', 'json', 'md'] as const) {
    test(`export ${format} downloads a report whose sections are labelled with their source`, async ({ page }) => {
      await openApp(page, 'controls');
      await page.getByTestId('report-format').selectOption(format);
      const [download] = await Promise.all([page.waitForEvent('download'), page.getByTestId('ctl-export-report').click()]);
      expect(download.suggestedFilename()).toMatch(new RegExp(`^aks-autorepair-report-simulation-.*\\.${format}$`));
      const { text } = await saveDownload(download, TMP);
      await expect(page.getByTestId('action-result')).toContainText('Report exported');

      if (format === 'json') {
        const report = JSON.parse(text);
        expect(report.mode).toBe('simulation');
        expect(report.sourceLabel).toMatch(/SIMULATED/);
        expect(report.banner).toMatch(/SIMULATION/);
        const ids = report.sections.map((s: { id: string }) => s.id);
        for (const id of SECTION_IDS) expect(ids).toContain(id);
        for (const s of report.sections) {
          expect(s.source, `section ${s.id}`).toBe('simulation');
          expect(s.sourceLabel, `section ${s.id}`).toMatch(/SIMULATED/);
        }
        expect(report.limitations.length).toBeGreaterThan(0);
      } else if (format === 'md') {
        expect(text).toContain('SIMULATION - educational, not real AKS behaviour');
        expect(text).toMatch(/0 repair-related events, 0 from aks-auto-repair/);
        const headings = text.match(/^## .+$/gm) ?? [];
        expect(headings.length).toBeGreaterThanOrEqual(7);
        const labels = text.match(/^_Source: simulation \(SIMULATED - not real AKS behaviour\)_$/gm) ?? [];
        expect(labels.length).toBeGreaterThanOrEqual(7);
      } else {
        expect(text).toContain("data-testid='report-banner'");
        expect(text).toMatch(/SIMULATION \(SIMULATED - NOT REAL AKS BEHAVIOUR\)/);
        const h2 = text.match(/<h2>/g) ?? [];
        const tags = text.match(/class='tag'[^>]*>simulation \(SIMULATED/g) ?? [];
        expect(tags.length).toBeGreaterThanOrEqual(7);
        expect(tags.length).toBeLessThanOrEqual(h2.length);
      }
    });
  }

  test('a report of the seeded recording is labelled as replay of a simulated capture', async ({ page, request }) => {
    await openApp(page, 'controls');
    await page.getByTestId('replay-recording').selectOption('sample-simulation-auto-repair');
    await page.getByTestId('ctl-replay').click();
    await expect(page.getByTestId('mode-banner')).toHaveAttribute('data-mode', 'replay');
    await expect(page.getByTestId('ctl-export-report')).toBeEnabled();
    await page.getByTestId('report-format').selectOption('json');
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByTestId('ctl-export-report').click()]);
    const { text } = await saveDownload(download, TMP);
    const report = JSON.parse(text);
    expect(report.mode).toBe('replay');
    expect(report.recording?.capturedFrom).toBe('simulation');
    for (const s of report.sections) expect(s.source).toBe('replay');
    expect(JSON.stringify(report)).toMatch(/simulat/i);
    await shot(page, 'controls');
    await request.post('/api/replay/stop');
  });

  test('live report without a cluster is refused instead of silently using simulated data', async ({ request }) => {
    const r = await request.post('/api/report', { data: { mode: 'live', format: 'json' } });
    expect(r.status()).toBe(503);
    expect(await r.json()).toMatchObject({ detail: 'live_unavailable' });
  });

  test('controls: live-only actions are disabled in simulation and a read-only notice is shown without a runner', async ({ page }) => {
    await openApp(page, 'controls');
    await expect(page.getByTestId('readonly-notice')).toContainText('Read-only');
    await expect(page.getByTestId('readonly-notice')).toContainText('experiments_disabled');
    await expect(page.getByTestId('ctl-live-experiment')).toBeDisabled();
    await expect(page.getByTestId('ctl-sim-node-failure')).toBeEnabled();
    await setMode(page, 'live');
    await expect(page.getByTestId('ctl-sim-node-failure')).toBeDisabled();
    await expect(page.getByTestId('ctl-live-experiment')).toBeDisabled();
    await expect(page.getByTestId('ctl-deploy-a')).toBeDisabled();
    await expect(page.getByTestId('ctl-start-traffic')).toBeDisabled();
  });

  test('proxied runner endpoints answer 503 experiments_disabled when no runner is configured', async ({ request }) => {
    for (const [method, url, data] of [
      ['post', '/api/experiments/preflight', { scenario: 'pod_failure', targetNode: 'x' }],
      ['post', '/api/experiments/start', { scenario: 'pod_failure', targetNode: 'x', preflightId: 'x', confirmation: 'x' }],
      ['post', '/api/workloads/a/deploy', undefined],
      ['post', '/api/traffic/start', undefined],
      ['get', '/api/experiments/current', undefined],
    ] as const) {
      const r = await request.fetch(url, { method: method.toUpperCase(), data });
      expect(r.status(), `${method} ${url}`).toBe(503);
      expect(await r.json()).toMatchObject({ detail: 'experiments_disabled' });
    }
  });
});
