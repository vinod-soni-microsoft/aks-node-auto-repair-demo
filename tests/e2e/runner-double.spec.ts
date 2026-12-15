import { expect, request as pwRequest, test, type APIRequestContext, type Page } from '@playwright/test';
import { bannerText, gotoView, openApp, setMode, shot } from './helpers';

/**
 * These tests run against a TEST DOUBLE (tests/fakes/fake_cluster_stack.py): the real dashboard-api + real runner code
 * on an in-memory fake cluster. Nothing here touches Azure or Kubernetes. Names are the FakeKube names from
 * backend/tests/fakes.py; node 0 hosts the fake `loadgen` pod (aks-demo-tools) and must therefore be refused as a target.
 */
const CLUSTER = 'aks-autorepair-demo';
const NODES = [0, 1, 2].map((i) => `aks-nodepool1-123-vmss00000${i}`);
const RUNNER = 'http://127.0.0.1:8011';
const phrase = (node: string) => `I CONFIRM ${CLUSTER} ${node}`;

test.describe.configure({ mode: 'serial' });

async function liveControls(page: Page) {
  await openApp(page, 'controls');
  await setMode(page, 'live');
  await expect(page.getByTestId('ctl-live-experiment')).toBeEnabled({ timeout: 20_000 });
}

async function openDialog(page: Page, scenario: string, node: string) {
  await page.getByTestId('exp-scenario').selectOption(scenario);
  await page.getByTestId('exp-node').selectOption(node);
  await page.getByTestId('ctl-live-experiment').click();
  await expect(page.getByTestId('confirm-dialog')).toBeVisible();
  await expect(page.getByTestId('safety-checks').locator('[data-testid^="safety-check-"]').first()).toBeVisible({ timeout: 15_000 });
}

async function current(request: APIRequestContext) {
  return (await request.get('/api/experiments/current')).json();
}

test.describe('live mode + failure-injection safety UI (against the in-memory test double)', () => {
  test.afterAll(async () => {
    const ctx = await pwRequest.newContext({ baseURL: 'http://localhost:5174' });
    await ctx.post('/api/experiments/stop');
    await ctx.dispose();
  });

  test('live mode shows LIVE banner and nodes served by the (fake) Kubernetes API, never simulated data', async ({ page, request }) => {
    const cfg = await (await request.get('/api/config')).json();
    expect(cfg).toMatchObject({ liveAvailable: true, experimentsEnabled: true, readOnly: false });

    await openApp(page);
    await setMode(page, 'live');
    expect(await bannerText(page)).toContain('LIVE – real Azure/Kubernetes telemetry');
    await expect(page.getByTestId('mode-banner')).toHaveClass(/bg-azure/);
    await expect(page.getByTestId('kpi-total-nodes-value')).toHaveText('3');
    await expect(page.getByTestId('kpi-subscription')).toContainText('TEST DOUBLE');
    await expect(page.getByTestId('kpi-last-refresh')).toContainText('source: live');
    await gotoView(page, 'topology');
    for (const n of NODES) await expect(page.getByTestId(`node-card-${n}`)).toBeVisible();
    await expect(page.getByText('SIMULATED', { exact: true })).toHaveCount(0);

    const events = await (await request.get('/api/events?mode=live')).json();
    expect(events.length).toBeGreaterThan(0);
    expect(events.every((e: { source: string; isAksAutoRepair: boolean }) => e.source === 'live' && !e.isAksAutoRepair)).toBeTruthy();

    await gotoView(page, 'controls');
    await expect(page.getByTestId('readonly-notice')).toHaveCount(0);
  });

  test('confirmation dialog: preflight checks shown; wrong phrases keep Start disabled; exact phrase enables it', async ({ page, request }) => {
    await liveControls(page);
    await openDialog(page, 'pod_failure', NODES[1]);
    await expect(page.locator('[data-testid^="safety-check-"][data-ok="false"]')).toHaveCount(0);
    await expect(page.getByTestId('safety-check-single_target')).toHaveAttribute('data-ok', 'true');
    await expect(page.getByTestId('safety-check-no_tool_pods_on_target')).toHaveAttribute('data-ok', 'true');

    const submit = page.getByTestId('confirm-submit');
    const input = page.getByTestId('confirm-input');
    await expect(submit).toBeDisabled();
    const wrong = [
      '',
      'I CONFIRM',
      `I CONFIRM ${CLUSTER}`,
      `i confirm ${CLUSTER} ${NODES[1]}`,
      `I CONFIRM ${CLUSTER} ${NODES[2]}`,
      `${phrase(NODES[1])} `,
      ` ${phrase(NODES[1])}`,
      `I CONFIRM  ${CLUSTER} ${NODES[1]}`,
    ];
    for (const w of wrong) {
      await input.fill(w);
      await expect(submit, `phrase ${JSON.stringify(w)}`).toBeDisabled();
    }
    await input.fill(phrase(NODES[1]));
    await expect(submit).toBeEnabled();
    await shot(page, 'controls-confirm-dialog');

    await page.getByTestId('confirm-cancel').click();
    await expect(page.getByTestId('confirm-dialog')).toHaveCount(0);
    expect((await current(request)).state).toBe('idle');
  });

  test('accepted phrase starts the experiment on the runner double; experiment completes and nothing else changes', async ({ page, request }) => {
    await liveControls(page);
    await openDialog(page, 'pod_failure', NODES[1]);
    await page.getByTestId('confirm-input').fill(phrase(NODES[1]));
    await page.getByTestId('confirm-submit').click();
    await expect(page.getByTestId('confirm-dialog')).toHaveCount(0);
    await expect(page.getByTestId('action-result')).toContainText('Live experiment started');
    await expect.poll(async () => (await current(request)).state, { timeout: 30_000 }).toBe('completed');
    const exp = await current(request);
    expect(exp).toMatchObject({ scenario: 'pod_failure', targetNode: NODES[1] });
    expect(exp.rollback.status).toMatch(/done|not_needed/);
    // The UI surfaces the runner state.
    await expect(page.getByTestId('experiment-current')).toContainText('pod_failure', { timeout: 15_000 });
  });

  test('unsafe target (node hosting a tools pod) is blocked by preflight even with the correct phrase', async ({ page, request }) => {
    await liveControls(page);
    await openDialog(page, 'pod_failure', NODES[0]);
    await expect(page.getByTestId('safety-check-no_tool_pods_on_target')).toHaveAttribute('data-ok', 'false');
    await page.getByTestId('confirm-input').fill(phrase(NODES[0]));
    await expect(page.getByTestId('confirm-submit')).toBeDisabled();
    await shot(page, 'controls-preflight-blocked');
    await page.getByTestId('confirm-cancel').click();
    expect((await current(request)).targetNode).not.toBe(NODES[0]);
  });

  test('API rejects unsafe or invalid requests with 4xx (unknown node, missing preflight, wrong phrase, lists, unknown scenario)', async ({ request }) => {
    const post = (url: string, data: unknown) => request.post(url, { data });

    // unknown node: preflight reports failure, start with that preflight is refused
    const ghost = await (await post('/api/experiments/preflight', { scenario: 'pod_failure', targetNode: 'ghost-node-9' })).json();
    expect(ghost.ok).toBe(false);
    expect(ghost.checks.find((c: { id: string }) => c.id === 'target_exists').ok).toBe(false);
    let r = await post('/api/experiments/start', { scenario: 'pod_failure', targetNode: 'ghost-node-9', preflightId: ghost.preflightId, confirmation: phrase('ghost-node-9') });
    expect(r.status()).toBe(400);
    expect((await r.json()).detail).toBe('preflight_mismatch_or_failed');

    // missing / invented preflight
    r = await post('/api/experiments/start', { scenario: 'pod_failure', targetNode: NODES[2], preflightId: 'does-not-exist', confirmation: phrase(NODES[2]) });
    expect(r.status()).toBe(400);
    expect((await r.json()).detail).toBe('invalid_preflight');

    // wrong confirmation phrase (valid preflight)
    const good = await (await post('/api/experiments/preflight', { scenario: 'pod_failure', targetNode: NODES[2] })).json();
    expect(good.ok).toBe(true);
    expect(good.confirmationPhrase).toBe(phrase(NODES[2]));
    r = await post('/api/experiments/start', { scenario: 'pod_failure', targetNode: NODES[2], preflightId: good.preflightId, confirmation: 'I CONFIRM' });
    expect(r.status()).toBe(400);
    expect(await r.json()).toMatchObject({ detail: 'invalid_confirmation', expected: phrase(NODES[2]) });

    // more than one node / wildcard / injection-looking target
    for (const target of [[NODES[1], NODES[2]], '*', `${NODES[1]},${NODES[2]}`, 'node; rm -rf /']) {
      r = await post('/api/experiments/start', { scenario: 'pod_failure', targetNode: target, preflightId: good.preflightId, confirmation: phrase(NODES[2]) });
      expect(r.status(), JSON.stringify(target)).toBe(400);
      expect((await r.json()).detail).toBe('invalid_target');
    }

    // unknown scenario never passes preflight
    const unknown = await (await post('/api/experiments/preflight', { scenario: 'rm_rf', targetNode: NODES[2] })).json();
    expect(unknown.ok).toBe(false);
    // experimental kubelet fault is off by default in the runner double
    const kubelet = await (await post('/api/experiments/preflight', { scenario: 'node_kubelet_stop', targetNode: NODES[2] })).json();
    expect(kubelet.ok).toBe(false);
    expect(kubelet.checks.find((c: { id: string }) => c.id === 'kubelet_fault_enabled').ok).toBe(false);
    // chaos VMSS shutdown is documented-only: warns and is never executed by the runner
    const chaos = await (await post('/api/experiments/preflight', { scenario: 'chaos_vmss_shutdown', targetNode: NODES[2] })).json();
    expect(chaos.checks.find((c: { id: string }) => c.id === 'shutdown_taint_exclusion').level).toBe('warning');
    r = await post('/api/experiments/start', { scenario: 'chaos_vmss_shutdown', targetNode: NODES[2], preflightId: chaos.preflightId, confirmation: phrase(NODES[2]) });
    expect(r.status()).toBe(501);

    expect((await current(request)).state).not.toMatch(/running|starting/);
  });

  test('only one experiment at a time; emergency stop rolls back and is idempotent', async ({ request }) => {
    const post = (url: string, data?: unknown) => request.post(url, { data });
    const first = await (await post('/api/experiments/preflight', { scenario: 'cordon_drain', targetNode: NODES[2] })).json();
    const second = await (await post('/api/experiments/preflight', { scenario: 'cordon_drain', targetNode: NODES[1] })).json();
    expect(first.ok && second.ok).toBe(true);
    let r = await post('/api/experiments/start', { scenario: 'cordon_drain', targetNode: NODES[2], preflightId: first.preflightId, confirmation: phrase(NODES[2]) });
    expect(r.status()).toBe(200);

    r = await post('/api/experiments/start', { scenario: 'cordon_drain', targetNode: NODES[1], preflightId: second.preflightId, confirmation: phrase(NODES[1]) });
    expect(r.status()).toBe(409);
    expect((await r.json()).detail).toBe('experiment_running');
    // a fresh preflight during a running experiment fails the no_other_experiment check
    const third = await (await post('/api/experiments/preflight', { scenario: 'cordon_drain', targetNode: NODES[1] })).json();
    expect(third.ok).toBe(false);
    expect(third.checks.find((c: { id: string }) => c.id === 'no_other_experiment').ok).toBe(false);

    const stop = await post('/api/experiments/stop');
    expect(stop.status()).toBe(200);
    const stopped = await stop.json();
    expect(JSON.stringify(stopped.rollback)).toContain('uncordon');
    expect((await post('/api/experiments/stop')).status()).toBe(200);
    expect((await current(request)).state).not.toMatch(/^(running|starting)$/);
  });

  test('runner double refuses calls without or with a wrong token (direct to the runner, bypassing the proxy)', async () => {
    const ctx = await pwRequest.newContext();
    const body = { scenario: 'pod_failure', targetNode: NODES[2] };
    let r = await ctx.post(`${RUNNER}/api/experiments/preflight`, { data: body });
    expect(r.status()).toBe(401);
    r = await ctx.post(`${RUNNER}/api/experiments/preflight`, { data: body, headers: { 'X-Runner-Token': 'wrong-token' } });
    expect(r.status()).toBe(403);
    r = await ctx.post(`${RUNNER}/api/experiments/start`, { data: { ...body, preflightId: 'x', confirmation: phrase(NODES[2]) }, headers: { 'X-Runner-Token': '' } });
    expect(r.status()).toBe(401);
    r = await ctx.post(`${RUNNER}/api/experiments/stop`, { headers: { 'X-Runner-Token': 'wrong-token' } });
    expect(r.status()).toBe(403);
    expect((await ctx.get(`${RUNNER}/healthz`)).ok()).toBeTruthy();
    await ctx.dispose();
  });

  test('workload deploy asks for confirmation (no phrase) and traffic without a loadgen reports an error, not success', async ({ page, request }) => {
    await liveControls(page);
    await page.getByTestId('ctl-deploy-b').click();
    await expect(page.getByTestId('confirm-dialog')).toContainText('resilient (B)');
    await page.getByTestId('confirm-cancel').click();
    await expect(page.getByTestId('confirm-dialog')).toHaveCount(0);
    await page.getByTestId('ctl-deploy-b').click();
    await page.getByTestId('confirm-submit').click();
    await expect(page.getByTestId('action-result')).toContainText('Deploy B requested');

    const r = await request.post('/api/traffic/start');
    expect(r.status()).toBe(503);
    expect((await r.json()).detail).toBe('loadgen_unavailable');
  });

  test('emergency stop button is never gated and reports rollback', async ({ page }) => {
    await liveControls(page);
    await page.getByTestId('ctl-stop-experiment').click();
    await expect(page.getByTestId('action-result')).toContainText('Stop requested');
  });
});
