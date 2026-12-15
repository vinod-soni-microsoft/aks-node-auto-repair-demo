# load-testing

asyncio + aiohttp load generator (contract section 5). Calls every target at `RPS` requests/second with a timeout, and
records **real measurements only** in a per-second ring buffer (1 h) per target.

| Endpoint | |
|---|---|
| `GET /stats?window=300` | `running, rps, timeoutSeconds, startedAt, generatedAt, targets.{a,b}` with `total, success, failed, availabilityPct, avgLatencyMs, p95LatencyMs, statusCodes{200,503,timeout,error,...}, podsSeen{pod:{node,count}}, series[]` |
| `POST /control/start` / `stop` | start/stop traffic (stats are kept) |
| `POST /control/config` `{rps, timeoutSeconds}` | validated (`0 < rps <= 500`, `0 < timeoutSeconds <= 30`) |
| `POST /control/reset` | extra: clear all counters |
| `GET /healthz` | |

Definitions: success = HTTP 2xx within the timeout; everything else (non-2xx, `timeout`, connection `error`) is a failure. Availability =
success/total in the window, `null` when there were no requests. Latency = measured time of successful requests (nearest-rank p95), `null`
when none. Requests are bucketed by completion second; empty seconds have no series entry. `podsSeen` comes from the JSON body of the responses.

Env: `TARGETS` (`a=http://...,b=http://...`, default the two in-cluster Services), `RPS` (5), `TIMEOUT_SECONDS` (2), `PORT` (8080),
`AUTOSTART` (true), `REPORT_EVERY`, `LOG_LEVEL`.

```powershell
python -m pip install -r requirements-dev.txt; python -m pytest -q
# local CLI (control/stats API on 8090, prints a summary every 5 s)
python loadgen.py --targets a=http://127.0.0.1:8081/ --rps 5 --port 8090 --report-every 5
curl.exe "http://127.0.0.1:8090/stats?window=60"
```

`k6/script.js` is an optional k6 equivalent (not used by the dashboard). Use `127.0.0.1` rather than `localhost` on Windows if IPv6 `::1`
resolution is slow in your environment.
