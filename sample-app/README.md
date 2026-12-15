# sample-app

Stdlib-only Python (`http.server`) demo web app, port 8080. Contract: `docs/DESIGN-CONTRACT.md` section 4.

| Endpoint | Meaning |
|---|---|
| `GET /` | `{pod,node,zone,version,timestamp,requestId,health,scenario}` |
| `GET /healthz` | liveness (always 200 while the process runs) |
| `GET /readyz` | readiness (503 after SIGTERM and while `STARTUP_DELAY_SECONDS` has not elapsed) |
| `GET /startupz` | startup probe |

Env: `POD_NAME`, `NODE_NAME`, `NODE_ZONE` (may be empty), `APP_VERSION`, `SCENARIO`, `PORT` (8080), `DRAIN_SECONDS` (5),
`STARTUP_DELAY_SECONDS` (0). Logs are JSON lines on stdout. One request per connection (`Connection: close`) so traffic re-balances after failures.

SIGTERM: readiness starts failing, the server keeps serving for `DRAIN_SECONDS`, then stops and exits 0.

```powershell
python -m pip install -r requirements-dev.txt; python -m pytest -q
$env:POD_NAME='local'; $env:SCENARIO='a'; $env:PORT='8081'; python app.py
docker build -t demo-app:local .        # python:3.11-slim, uid 10001, works with readOnlyRootFilesystem
```
