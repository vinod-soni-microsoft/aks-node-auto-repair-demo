# Cross-component tests

Everything here runs **locally, without Azure and without a Kubernetes cluster**. No test runs an Azure command, uses
`kubectl`, or reads your kubeconfig (the backends are started with `KUBECONFIG` pointing at a file that does not exist, so
"Live" mode fails honestly instead of touching whatever cluster your machine knows).

```powershell
pwsh scripts/run-tests.ps1 -Suite e2e          # Playwright (starts the real backend + Vite dev server itself)
pwsh scripts/run-tests.ps1 -Suite integration  # pytest, real processes: sample-app + load generator + backend
pwsh scripts/run-tests.ps1 -Suite security     # pytest, static + behavioural security checks
pwsh scripts/run-tests.ps1 -Suite all          # unit + integration + e2e + security
```

Prerequisites: `backend\.venv` (see `backend/README.md`), Node 20+, `frontend/node_modules` (`npm install` in `frontend/`).
The first `e2e` run installs the test dependencies (`npm install` in `tests/`, `npx playwright install chromium`).
If the Chromium download is blocked: `$env:PW_CHANNEL='chrome'` (or `msedge`) uses the installed browser.
Reports/traces land in `tests/.tmp/` (git-ignored); screenshots in `docs/screenshots/`.

## Layout

| Path | Content |
|---|---|
| `playwright.config.ts` | two projects, four `webServer`s (all `reuseExistingServer`, so already running dev servers on 8000/5173 are reused: stop them first if they are not the real backend) |
| `e2e/*.spec.ts` | Playwright specs (data-testid contract, section 9 of `docs/DESIGN-CONTRACT.md`) |
| `fakes/` | **Test doubles** (see below) |
| `integration/` | pytest, real sample-app / loadgen / uvicorn processes |
| `security/` | pytest: secrets scan, RBAC/PSA/securityContext manifests, runner auth, confirmation phrase, report masking |
| `conftest.py`, `pytest.ini` | shared fixtures (free ports, process spawning, fake-collector loader) |

### Playwright projects

* **`dashboard`** (`http://localhost:5173` -> real `app.main:app` on `:8000`, `EXPERIMENTS_ENABLED=false`, no loadgen, no cluster):
  `dashboard`, `modes`, `simulation`, `events`, `reports` specs.
* **`runner-double`** (`http://localhost:5174` -> `tests/fakes/fake_cluster_stack.py` on `:8010`/`:8011`): `runner-double.spec.ts`.

Specs run serially (`workers: 1`) because the simulator/replay state lives in the backend process; every test resets it first.

### Test doubles (never real, never presented as real)

`fakes/fake_cluster_stack.py` runs the **real** dashboard-api and the **real** experiment-runner code, but over an in-memory fake cluster
(`backend/tests/fakes.py`: nodes `aks-nodepool1-123-vmss00000N`, subscription label "TEST DOUBLE (not a real Azure subscription)").
It exists only to exercise the Live UI paths and the failure-injection dialog (preflight checks, exact confirmation phrase, wrong
phrase, unsafe node, second concurrent experiment, wrong/missing token, emergency stop) without a cluster. `fakes/live_collector.py`
builds the fake Kubernetes collector used by the pytest suites. Its runner token (`test-double-runner-token-not-a-secret`) is not a secret.

## What is covered

**E2E (Playwright)** — dashboard loads; all 8 views reachable (also by URL hash); Live / Simulation / Replay differ in banner text and
colour; Live **without** a cluster shows "Live telemetry unavailable" in every data view and makes no `mode=simulation` request;
cluster info equals `/api/config` + `/api/overview`; simulated node failure drives a node `NotReady -> Repairing -> Recovered`
(polled), lifecycle stage `reboot` goes `in_progress`, timeline markers carry times; pod placement per node equals `/api/pods`;
availability charts exist and change after a failure (SVG + summary compared), scenario A < B in Compare; events table: badges,
`SIMULATED`, never `AKS AUTO-REPAIR` in simulation, reason/node/search filters, JSON + CSV download parsed; failure-injection
dialog (against the double); read-only notice when no runner; zero-Azure-connectivity (all requests stay on localhost, anything else is
aborted); replay of the seeded recording is labelled REPLAY and "captured from simulation"; report export (html/json/md) with every
section labelled by source; light/dark toggle persists and changes computed styles.

**Integration (pytest)** — sample-app + loadgen + backend: availability computed from real counters, drops below 100 when the app is
killed, `null` (never 100) with no requests or an unreachable loadgen; event store: JSONL persistence, dedup by `uid:count`, survives
a backend restart, tolerates corrupt lines, `isAksAutoRepair` only for the `aks-auto-repair` component; recording -> replay -> report
round trip (in-process with a fake clock, and across two real backend processes); seeded recording is labelled as simulation.

**Security (pytest)** — see the file docstrings; highlights: secret scan of everything git would commit; `.env`/kubeconfig/keys
ignored; dashboard-api ClusterRole read-only (no secrets, no wildcards, no exec); loadgen/dashboard-web unbound; runner roles
secret-free and namespace-scoped; PSA `privileged` only on `aks-demo-chaos`; non-root + drop ALL + no privilege escalation on every
Deployment; image placeholders only; Services ClusterIP; runner refuses without/with wrong token and when disabled; exact confirmation
phrase (case, whitespace, homoglyph); proxy ignores caller-supplied tokens; CORS not open; customer reports mask subscription name/GUIDs.

## Known gaps / expected failures

* `test_deployment_scripts_do_not_default_to_the_latest_tag` is an **expected failure (xfail, strict)**: the deployment scripts default the
  image tag to `latest` (`scripts/lib/common.ps1`, `deploy-all.ps1`). Manifests themselves only contain `__ACR__/…:__TAG__` placeholders.
  When the scripts stop defaulting to `latest`, the strict xfail turns red and must be removed.
* The UI has no control to export a *customer* (masked) report; masking is verified at the API (`"customer": true`).

## Not covered (cannot be automated without Azure) — manual steps

Live cluster behaviour is **not** tested here. After the approved deployment follow these manual checks (also see `chaos/README.md`,
`docs/`):

1. `scripts/validate-deployment.ps1` against the real cluster (node/pod health, Services, RBAC `kubectl auth can-i`).
2. Port-forward the dashboard, switch to **Live AKS**: nodes/pods/events/KPIs match `kubectl get nodes,pods -A`; availability needs the load generator started.
3. Approved experiments: `pod_failure`, `cordon_drain`, then (opt-in) `node_kubelet_stop`; confirm the dialog/preflight against the real cluster and use *Stop active experiment*.
4. Native auto-repair is proven **only** by `aks-auto-repair` events (NodeReboot*/NodeReimage*/NodeRedeploy*) in the Events view; timing is best effort, not an SLA.
5. Chaos Studio VMSS shutdown is documented as likely excluded from native auto-repair (shutdown taint); do not treat it as proof.
6. Azure Monitor/KQL queries (`monitoring/kql`) and the workbook against real Log Analytics data; cost estimate vs. actual.
7. Capture a *live* recording (`Capture current session`) and replay it; it must be labelled live.
