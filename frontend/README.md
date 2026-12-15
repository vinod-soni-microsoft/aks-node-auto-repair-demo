# AKS Node Auto-Repair and Resiliency Dashboard (frontend)

React 18 + TypeScript (strict) + Vite + Tailwind CSS + Recharts. Implements the `frontend/` component of
[`docs/DESIGN-CONTRACT.md`](../docs/DESIGN-CONTRACT.md) (API in section 6, UI rules in section 7, `data-testid` list in section 9).

## Views

| Tab | Content |
|---|---|
| Overview | Subscription, resource group, cluster, region, Kubernetes version, node counts, active repair, pods, replicas, availability (A/B), HTTP success/failure, avg/P95 latency, last refresh, observed recovery duration |
| Topology | Node cards per zone: VM SKU, status colour, CPU/memory (n/a when unavailable), pods, app A/B replicas, readiness transition, active repair, pods mapped under each node |
| Auto-Repair Lifecycle | Interactive stepper of the *documented* stages. Status (`observed` / `in_progress` / `skipped` / `not_observed`) only comes from `/api/lifecycle` |
| Events | Filterable table (reason, severity, node, text), SIMULATED / REPLAY / LIVE badges, AKS auto-repair highlight (only `isAksAutoRepair`), JSON/CSV export via `/api/events/export` |
| Performance | Req/s (success vs failed), availability, avg + P95 latency, status codes, replicas, healthy vs unhealthy nodes, restarts; common timeline with failure/repair/recovery markers |
| Compare A vs B | Single replica vs resilient side by side, with the PDB (voluntary vs involuntary disruption) explanation |
| Demo Controls | Simulation scenarios, traffic/deploy, live failure experiment (preflight + typed confirmation), replay, report export |
| Learn | Documented node auto-repair behaviour, exceptions, comparisons, escalation, PREVIEW `remediator-config`, Microsoft Learn links |

Mode switch (Live AKS / Simulation / Replay, default **Simulation**) with a persistent coloured banner. Data arrives over
SSE (`/api/stream?mode=`) with automatic reconnect (exponential backoff, stalled-stream watchdog) and a REST polling
fallback. Charts, KPIs and tables only ever render data of the selected mode; if live telemetry is unavailable the UI
shows *"Live telemetry unavailable: <reason>"* and never falls back to simulated data. Availability `null` renders as `n/a`.

Light/dark theme toggle (persisted in `localStorage`, `class="dark"` + `data-theme` on `<html>`).

## Run locally

```powershell
cd frontend
npm install

# Option A – against the real backend (FastAPI on :8000)
npm run dev                     # http://localhost:5173, /api proxied to http://localhost:8000
# override: $env:VITE_API_TARGET="http://localhost:8000"; npm run dev

# Option B – against the throw-away MOCK backend (no Azure/Kubernetes involved)
npm run dev:mock                # mock API on :8000: simulation + replay; live => 503 live_unavailable; experiments => 503
npm run dev:mock:full           # also serves MOCK data under mode=live and accepts experiments (affects the mock only)
npm run dev                     # in a second terminal
```

### Mock server (`mock-server/server.mjs`)

Plain Node `http`, no dependencies. **Clearly mock**: synthetic data, node names prefixed `mock-`, subscription name
"MOCK subscription (not a real Azure subscription)". It implements the contract endpoints (config, overview, nodes, pods,
events, events/export, metrics, timeline, lifecycle, stream (SSE), recordings, report, simulation, replay, experiments,
workloads, traffic) with three nodes in zones 1/2/3 and two apps (A single replica, B three replicas). Simulation
scenarios: `normal`, `pod_failure`, `cordon_drain`, `node_failure`, `auto_repair_success`, `auto_repair_failure`
(timings are compressed; simulated events use component `simulator` and `isAksAutoRepair: false`). With `--live` the mock
answers `mode=live` with clearly synthetic data (component `mock-live`) purely so the live-mode UI paths can be exercised.
It is not used in the container image (`.dockerignore`).

## Scripts

| Script | Purpose |
|---|---|
| `npm run dev` | Vite dev server (5173) |
| `npm run build` | `tsc -b` (strict) + production build into `dist/` |
| `npm run lint` | ESLint (typescript-eslint, react-hooks) |
| `npm test` | Vitest unit/component tests |
| `npm run dev:mock` / `dev:mock:full` | Mock backend |

## Tests

`src/lib/logic.test.ts` – status colour mapping, availability `n/a`, recovery-duration calculation, marker classification,
confirmation-phrase validation, chart binning. `src/components/components.test.tsx` – confirmation dialog gating (exact
phrase + passing preflight), SIMULATED badge, `n/a` KPI, event filters.

## Container

```powershell
docker build -t dashboard-web:local frontend
docker run --rm -p 8080:8080 dashboard-web:local     # needs a resolvable host "dashboard-api" (Service in aks-demo-tools)
```

Multi-stage build (node 22 -> `nginxinc/nginx-unprivileged`, UID 101, port 8080). `nginx.conf` serves the SPA, proxies
`/api` to `http://dashboard-api:8000` (`proxy_buffering off`, `proxy_read_timeout 3600s` so SSE works) and sets security
headers (CSP, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`). `/healthz` answers
`200` for probes. In the cluster the dashboard is ClusterIP-only:

```powershell
kubectl port-forward svc/dashboard-web 8080:8080 -n aks-demo-tools
```

## Safety notes

* Simulation actions call only `/api/simulation/*` (and `/api/replay/*`); they never call live endpoints.
* Live-mutating actions (`/api/experiments/start`, `/api/workloads/*`, `/api/traffic/*`) always go through a confirmation
  dialog. Experiments additionally show the `/api/experiments/preflight` safety checks and require the exact phrase
  `I CONFIRM <clusterName> <targetNode>`. A `503 experiments_disabled` response (or `readOnly` config) shows a read-only notice.
* Emergency stop (`/api/experiments/stop`) is never gated.
* Timings of AKS auto-repair are shown as documented, best-effort behaviour – never as an SLA.

## Layout

```
src/api/       typed API client (REST, downloads, error mapping)
src/hooks/     useDashboard (SSE + polling), useConfig, useTheme, useHashView
src/lib/       pure logic: status colours, formatting, recovery duration, confirmation phrase, chart data, lifecycle docs
src/components shared UI (banner, mode switch, confirm dialog, charts, data gate)
src/views/     Overview, Topology, Lifecycle, Events, Performance, Compare, Controls, Learn
mock-server/   mock backend (dev only)
```
