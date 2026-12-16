// Captures dashboard screenshots of a (live-captured) replay for documentation.
// Usage: node scripts/capture-replay-screenshots.mjs [baseUrl] [outDir]
// Requires the dashboard to be reachable (e.g. kubectl port-forward on :8080) with an active/finished replay.
import { chromium } from '@playwright/test';
import path from 'node:path';
import fs from 'node:fs';

const base = process.argv[2] ?? 'http://localhost:8080';
const out = path.resolve(process.argv[3] ?? '../docs/screenshots');
fs.mkdirSync(out, { recursive: true });

const views = ['overview', 'topology', 'lifecycle', 'events', 'performance', 'compare'];
const browser = await chromium.launch({ channel: 'chrome' }).catch(() => chromium.launch());
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
await page.goto(`${base}/#/overview`);
await page.getByTestId('mode-replay').click();
for (const theme of ['light', 'dark']) {
  const current = await page.evaluate(() => (document.documentElement.classList.contains('dark') ? 'dark' : 'light'));
  if (current !== theme) await page.getByTestId('theme-toggle').click();
  for (const v of views) {
    if (theme === 'dark' && !['lifecycle', 'overview'].includes(v)) continue;
    await page.goto(`${base}/#/${v}`);
    await page.waitForTimeout(3500);
    await page.screenshot({ path: path.join(out, `replay-live-capture-${v}${theme === 'dark' ? '-dark' : ''}.png`), fullPage: true });
    console.log('saved', v, theme);
  }
}
await browser.close();
