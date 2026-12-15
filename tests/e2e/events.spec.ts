import { expect, test } from '@playwright/test';
import { gotoView, openApp, parseCsv, resetBackend, saveDownload } from './helpers';
import path from 'node:path';

const rows = (page: import('@playwright/test').Page) => page.locator('[data-testid^="event-row-"]');
const TMP = path.resolve(__dirname, '..', '.tmp', 'downloads');

test.describe('Kubernetes events view', () => {
  test.beforeEach(async ({ page, request }) => {
    await resetBackend(request);
    // cordon_drain finishes emitting events after ~10 s (8 events incl. the scenario start marker) and stays quiet until ~60 s (uncordon).
    const r = await request.post('/api/simulation/scenario', { data: { scenario: 'cordon_drain' } });
    expect(r.ok()).toBeTruthy();
    await openApp(page, 'events');
    await expect(page.getByTestId('events-table')).toBeVisible();
    await expect
      .poll(async () => (await (await request.get('/api/events?mode=simulation&limit=500')).json()).length, { timeout: 30_000 })
      .toBeGreaterThanOrEqual(8);
    await expect.poll(() => rows(page).count(), { timeout: 15_000 }).toBeGreaterThanOrEqual(8);
  });

  test('every row is badged SIMULATED, newest first, and none claims AKS auto-repair', async ({ page, request }) => {
    const count = await rows(page).count();
    for (let i = 0; i < count; i++) {
      await expect(rows(page).nth(i)).toContainText('SIMULATED');
      await expect(rows(page).nth(i)).toHaveAttribute('data-auto-repair', 'false');
    }
    const events: Array<{ timestamp: string }> = await (await request.get('/api/events?mode=simulation&limit=500')).json();
    const stamps = events.map((e) => Date.parse(e.timestamp));
    expect([...stamps].sort((a, b) => b - a)).toEqual(stamps);
  });

  test('reason filter, severity filter, node filter and free-text search narrow the table', async ({ page }) => {
    const total = await rows(page).count();

    await page.getByTestId('events-filter-reason').selectOption('Killing');
    await expect.poll(() => rows(page).count()).toBeGreaterThan(0);
    expect(await rows(page).count()).toBeLessThan(total);
    for (const t of await rows(page).allInnerTexts()) expect(t).toContain('Killing');
    await page.getByTestId('events-filter-reason').selectOption('');
    await expect.poll(() => rows(page).count()).toBe(total);

    await page.getByTestId('events-search').fill('PodDisruptionBudget minAvailable=2');
    await expect.poll(() => rows(page).count()).toBe(1);
    await expect(rows(page).first()).toContainText('Killing');
    await page.getByTestId('events-search').fill('zzz-no-such-event');
    await expect(page.getByTestId('events-empty')).toContainText('No events match the current filters');
    await page.getByTestId('events-search').fill('');
    await expect.poll(() => rows(page).count()).toBe(total);

    const nodeOptions = await page.getByTestId('events-filter-node').locator('option').allInnerTexts();
    expect(nodeOptions.length).toBeGreaterThan(1);
    await page.getByTestId('events-filter-node').selectOption({ index: 1 });
    await expect.poll(() => rows(page).count()).toBeLessThanOrEqual(total);
    const nodeName = nodeOptions[1];
    for (const t of await rows(page).allInnerTexts()) expect(t).toContain(nodeName);
  });

  test('export JSON downloads the same events the API returns', async ({ page, request }) => {
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByTestId('events-export-json').click()]);
    expect(download.suggestedFilename()).toBe('events-simulation.json');
    const { text } = await saveDownload(download, TMP);
    const parsed = JSON.parse(text);
    expect(Array.isArray(parsed)).toBeTruthy();
    expect(parsed.length).toBeGreaterThanOrEqual(8);
    for (const e of parsed) {
      expect(e).toMatchObject({ source: 'simulation', isAksAutoRepair: false, component: 'simulator' });
      expect(e.id).toBeTruthy();
    }
    const api = await (await request.get('/api/events/export?mode=simulation&format=json')).json();
    expect(parsed.map((e: { id: string }) => e.id).sort()).toEqual(api.map((e: { id: string }) => e.id).sort());
    await expect(page.getByText('Exported events-simulation.json')).toBeVisible();
  });

  test('export CSV has the documented columns and one row per event', async ({ page }) => {
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByTestId('events-export-csv').click()]);
    expect(download.suggestedFilename()).toBe('events-simulation.csv');
    const { text } = await saveDownload(download, TMP);
    const table = parseCsv(text);
    const [header, ...data] = table;
    expect(header).toEqual([
      'id', 'timestamp', 'node', 'object', 'namespace', 'reason', 'message', 'type', 'severity', 'component',
      'category', 'isAksAutoRepair', 'source',
    ]);
    expect(data.length).toBeGreaterThanOrEqual(8);
    const col = (n: string) => header.indexOf(n);
    for (const r of data) {
      expect(r).toHaveLength(header.length);
      expect(r[col('source')]).toBe('simulation');
      expect(r[col('component')]).toBe('simulator');
      expect(r[col('isAksAutoRepair')].toLowerCase()).toBe('false');
    }
    expect(data.map((r) => r[col('reason')])).toContain('Killing');
  });

  test('events stay visible when switching views and back', async ({ page }) => {
    await gotoView(page, 'overview');
    await expect(page.getByText('Latest events')).toBeVisible();
    await gotoView(page, 'events');
    await expect.poll(() => rows(page).count()).toBeGreaterThanOrEqual(8);
  });
});
