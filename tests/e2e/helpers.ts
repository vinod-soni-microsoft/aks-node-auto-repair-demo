import { expect, type APIRequestContext, type Download, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

export const SCREENSHOT_DIR = path.resolve(__dirname, '..', '..', 'docs', 'screenshots');
export const CLUSTER = 'aks-autorepair-demo';

export const VIEWS = [
  ['overview', 'Overview'],
  ['topology', 'Topology'],
  ['lifecycle', 'Lifecycle'],
  ['events', 'Events'],
  ['performance', 'Performance'],
  ['compare', 'Compare'],
  ['controls', 'Controls'],
  ['learn', 'Learn'],
] as const;

export type ViewId = (typeof VIEWS)[number][0];

export async function shot(page: Page, name: string) {
  fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  // Let charts finish their entry animation so screenshots are stable.
  await page.waitForTimeout(900);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, `${name}.png`), fullPage: false });
}

/** Deterministic start state: simulation reset, no replay active. Backend state is process-wide, tests run serially. */
export async function resetBackend(request: APIRequestContext) {
  await request.post('/api/replay/stop');
  const r = await request.post('/api/simulation/reset');
  expect(r.ok()).toBeTruthy();
}

export async function openApp(page: Page, view: ViewId = 'overview') {
  await page.goto(`/#/${view}`);
  await expect(page.getByTestId('mode-banner')).toBeVisible();
}

export async function gotoView(page: Page, view: ViewId) {
  await page.getByTestId(`nav-${view}`).click();
  await expect(page.getByTestId(`nav-${view}`)).toHaveAttribute('aria-current', 'page');
}

export async function setMode(page: Page, mode: 'live' | 'simulation' | 'replay') {
  await page.getByTestId(`mode-${mode}`).click();
  await expect(page.getByTestId('mode-banner')).toHaveAttribute('data-mode', mode);
}

export async function saveDownload(download: Download, dir: string): Promise<{ file: string; text: string }> {
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, download.suggestedFilename());
  await download.saveAs(file);
  return { file, text: fs.readFileSync(file, 'utf8') };
}

export interface ApiNode {
  name: string;
  status: string;
  zone: string | null;
  podCount: number;
  source: string;
}

export async function apiNodes(request: APIRequestContext, mode = 'simulation'): Promise<ApiNode[]> {
  const r = await request.get(`/api/nodes?mode=${mode}`);
  expect(r.ok()).toBeTruthy();
  return r.json();
}

export function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (c === '"') quoted = false;
      else cell += c;
    } else if (c === '"') quoted = true;
    else if (c === ',') {
      row.push(cell);
      cell = '';
    } else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i++;
      row.push(cell);
      rows.push(row);
      row = [];
      cell = '';
    } else cell += c;
  }
  if (cell || row.length) {
    row.push(cell);
    rows.push(row);
  }
  return rows.filter((r) => r.length > 1 || r[0] !== '');
}

export const bannerText = async (page: Page) => (await page.getByTestId('mode-banner').innerText()).replace(/\s+/g, ' ');
