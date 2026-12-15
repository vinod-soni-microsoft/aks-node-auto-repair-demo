import { defineConfig, devices } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

const testsDir = __dirname;
const repo = path.resolve(testsDir, '..');
const backendDir = path.join(repo, 'backend');
const frontendDir = path.join(repo, 'frontend');
const py = path.join(backendDir, '.venv', 'Scripts', 'python.exe');
const tmp = path.join(testsDir, '.tmp');
const appState = path.join(tmp, 'e2e-app');
const stackState = path.join(tmp, 'e2e-double');

// Fresh state per run (only in the main Playwright process, workers re-load this file).
if (!process.env.TEST_WORKER_INDEX && !process.env.PW_E2E_KEEP_STATE) {
  for (const d of [appState, stackState]) fs.rmSync(d, { recursive: true, force: true });
  fs.mkdirSync(path.join(appState, 'recordings'), { recursive: true });
  const seedDir = path.join(repo, 'reports', 'recordings');
  for (const f of fs.readdirSync(seedDir)) {
    if (f.endsWith('.json')) fs.copyFileSync(path.join(seedDir, f), path.join(appState, 'recordings', f));
  }
}

const q = (p: string) => `"${p}"`;
// A kubeconfig that does not exist: live mode must fail honestly instead of touching whatever cluster the host knows.
const noKubeconfig = path.join(tmp, 'no-such-kubeconfig');

const backendEnv = {
  EXPERIMENTS_ENABLED: 'false',
  RUNNER_URL: '',
  RUNNER_TOKEN: '',
  LOADGEN_URL: '',
  EVENT_STORE_DIR: path.join(appState, 'events'),
  RECORDINGS_DIR: path.join(appState, 'recordings'),
  KUBECONFIG: noKubeconfig,
  CLUSTER_SUBSCRIPTION_NAME: 'ME-MngEnvMCAP198341-vinodsoni-1',
  CLUSTER_RESOURCE_GROUP: 'rg-aks-autorepair-demo',
  CLUSTER_NAME: 'aks-autorepair-demo',
  CLUSTER_REGION: 'eastus2',
  PYTHONUNBUFFERED: '1',
};

export default defineConfig({
  testDir: './e2e',
  outputDir: path.join(tmp, 'test-results'),
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [['list'], ['html', { open: 'never', outputFolder: path.join(tmp, 'playwright-report') }]],
  use: {
    headless: true,
    // Set PW_CHANNEL=chrome (or msedge) to use an installed browser when the Playwright download is blocked.
    channel: process.env.PW_CHANNEL || undefined,
    colorScheme: 'light',
    viewport: { width: 1440, height: 900 },
    acceptDownloads: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'dashboard',
      testIgnore: /runner-double\.spec\.ts/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 }, baseURL: 'http://localhost:5173' },
    },
    {
      // Live UI + failure-injection dialog against the clearly labelled in-memory test double (tests/fakes).
      name: 'runner-double',
      testMatch: /runner-double\.spec\.ts/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 }, baseURL: 'http://localhost:5174' },
    },
  ],
  webServer: [
    {
      command: `${q(py)} -m uvicorn app.main:app --host 127.0.0.1 --port 8000`,
      cwd: backendDir,
      url: 'http://127.0.0.1:8000/api/health',
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
      env: backendEnv,
    },
    {
      command: 'npm run dev -- --port 5173 --strictPort',
      cwd: frontendDir,
      url: 'http://localhost:5173',
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      env: { VITE_API_TARGET: 'http://127.0.0.1:8000' },
    },
    {
      command: `${q(py)} ${q(path.join(testsDir, 'fakes', 'fake_cluster_stack.py'))} --api-port 8010 --runner-port 8011 --state-dir ${q(stackState)}`,
      cwd: backendDir,
      url: 'http://127.0.0.1:8010/api/health',
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
      env: { PYTHONUNBUFFERED: '1', KUBECONFIG: noKubeconfig },
    },
    {
      command: 'npm run dev -- --port 5174 --strictPort',
      cwd: frontendDir,
      url: 'http://localhost:5174',
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      env: { VITE_API_TARGET: 'http://127.0.0.1:8010' },
    },
  ],
});
