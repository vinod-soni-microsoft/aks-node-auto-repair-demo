import { expect, test } from '@playwright/test';
import { VIEWS, bannerText, gotoView, openApp, resetBackend, shot } from './helpers';

test.describe('dashboard basics (real backend, simulation, no cluster)', () => {
  test.beforeEach(async ({ request }) => {
    await resetBackend(request);
  });

  test('dashboard loads with the simulation banner and node KPIs', async ({ page }) => {
    await openApp(page);
    await expect(page).toHaveTitle(/AKS Node Auto-Repair/);
    await expect(page.getByTestId('mode-banner')).toHaveAttribute('data-mode', 'simulation');
    await expect(page.getByTestId('kpi-total-nodes-value')).toHaveText('3');
    await expect(page.getByTestId('kpi-healthy-nodes-value')).toHaveText('3');
    await expect(page.getByTestId('kpi-notready-nodes-value')).toHaveText('0');
    await expect(page.getByTestId('kpi-last-refresh')).toContainText('source: simulation');
    await shot(page, 'overview');
  });

  test('all 8 views are reachable and render content', async ({ page }) => {
    await openApp(page);
    expect(VIEWS).toHaveLength(8);
    for (const [id] of VIEWS) {
      await gotoView(page, id);
      await expect(page).toHaveURL(new RegExp(`#/${id}$`));
      await expect(page.locator('main h1, main h2').first()).toBeVisible();
    }
  });

  test('deep links via URL hash select the view', async ({ page }) => {
    await openApp(page, 'learn');
    await expect(page.getByTestId('nav-learn')).toHaveAttribute('aria-current', 'page');
    await expect(page.getByTestId('preview-notice')).toBeVisible();
  });

  test('learn view describes documented behaviour, flags the preview feature and links to Microsoft Learn', async ({ page }) => {
    await openApp(page, 'learn');
    await expect(page.getByTestId('preview-notice')).toContainText(/preview/i);
    const text = await page.locator('main').innerText();
    expect(text).toMatch(/best[- ]effort/i);
    expect(text).toMatch(/not an SLA|no SLA|not covered by an SLA|never an SLA/i);
    const hrefs = await page.locator('main a[href^="https://"]').evaluateAll((as) => as.map((a) => (a as HTMLAnchorElement).href));
    expect(hrefs.length).toBeGreaterThan(0);
    expect(hrefs.some((h) => h.startsWith('https://learn.microsoft.com/'))).toBeTruthy();
    await shot(page, 'learn');
  });

  test('cluster information matches /api/config and /api/overview', async ({ page, request }) => {
    const config = await (await request.get('/api/config')).json();
    const overview = await (await request.get('/api/overview?mode=simulation')).json();
    expect(config.cluster.clusterName).toBe(overview.clusterName);
    expect(config.cluster.region).toBe(overview.region);
    expect(config.cluster.resourceGroup).toBe(overview.resourceGroup);
    expect(config.cluster.subscriptionName).toBe(overview.subscriptionName);

    await openApp(page);
    await expect(page.getByTestId('kpi-cluster')).toContainText(config.cluster.clusterName);
    await expect(page.getByTestId('kpi-region')).toContainText(config.cluster.region);
    await expect(page.getByTestId('kpi-resource-group')).toContainText(config.cluster.resourceGroup);
    await expect(page.getByTestId('kpi-subscription')).toContainText(config.cluster.subscriptionName);
    await expect(page.getByText(`${config.cluster.clusterName} · ${config.cluster.region}`)).toBeVisible();
    await expect(page.getByTestId('kpi-total-nodes-value')).toHaveText(String(overview.totalNodes));
  });

  test('light/dark theme toggle changes computed styles and persists across reloads', async ({ page }) => {
    await openApp(page);
    const html = page.locator('html');
    await expect(html).not.toHaveClass(/dark/);
    const bodyBg = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const lightBg = await bodyBg();
    const lightCard = await page.locator('.card').first().evaluate((e) => getComputedStyle(e).backgroundColor);

    await page.getByTestId('theme-toggle').click();
    await expect(html).toHaveClass(/dark/);
    await expect(html).toHaveAttribute('data-theme', 'dark');
    const darkBg = await bodyBg();
    const darkCard = await page.locator('.card').first().evaluate((e) => getComputedStyle(e).backgroundColor);
    expect(darkBg).not.toBe(lightBg);
    expect(darkCard).not.toBe(lightCard);
    expect(await page.evaluate(() => localStorage.getItem('theme'))).toBe('dark');
    await shot(page, 'overview-dark');
    await gotoView(page, 'performance');
    await shot(page, 'performance-dark');

    await page.reload();
    await expect(page.locator('html')).toHaveClass(/dark/);
    expect(await bodyBg()).toBe(darkBg);

    await page.getByTestId('theme-toggle').click();
    await expect(page.locator('html')).not.toHaveClass(/dark/);
    expect(await page.evaluate(() => localStorage.getItem('theme'))).toBe('light');
  });

  test('simulation mode works with zero Azure connectivity: no request leaves localhost', async ({ page }) => {
    const hosts = new Set<string>();
    page.on('request', (req) => {
      const url = new URL(req.url());
      if (!['data:', 'blob:', 'about:'].includes(url.protocol)) hosts.add(url.hostname);
    });
    // Hard guarantee: anything that is not localhost fails loudly instead of silently hitting the Internet.
    const external: string[] = [];
    await page.route(/^https?:\/\/(?!(localhost|127\.0\.0\.1)(:|\/|$))/, async (route) => {
      external.push(route.request().url());
      await route.abort();
    });
    await openApp(page);
    for (const [id] of VIEWS) await gotoView(page, id);
    await page.waitForTimeout(2500);
    expect(external, `external requests: ${external.join(', ')}`).toEqual([]);
    for (const h of hosts) expect(['localhost', '127.0.0.1']).toContain(h);
    expect(hosts.size).toBeGreaterThan(0);
  });

  test('simulation banner is textually and visually distinct', async ({ page }) => {
    await openApp(page);
    expect(await bannerText(page)).toContain('SIMULATION – educational, not real AKS behaviour');
    await expect(page.getByTestId('mode-banner')).toHaveClass(/bg-amber/);
  });
});
