// Optional k6 equivalent of loadgen.py (not used by the demo dashboard).
//   k6 run -e TARGET_A=http://localhost:8081 -e TARGET_B=http://localhost:8082 -e RPS=5 k6/script.js
import http from 'k6/http';
import { check } from 'k6';

const RPS = parseInt(__ENV.RPS || '5');
const targets = {
  a: __ENV.TARGET_A || 'http://demo-app.aks-demo-a.svc.cluster.local/',
  b: __ENV.TARGET_B || 'http://demo-app.aks-demo-b.svc.cluster.local/',
};

export const options = {
  scenarios: Object.keys(targets).reduce((acc, name) => {
    acc[name] = {
      executor: 'constant-arrival-rate',
      rate: RPS, timeUnit: '1s',
      duration: __ENV.DURATION || '10m',
      preAllocatedVUs: 20, maxVUs: 200,
      exec: 'hit', env: { TARGET: name },
    };
    return acc;
  }, {}),
  thresholds: {
    'http_req_failed{scenario:b}': ['rate<0.01'],
    'http_req_duration{scenario:b}': ['p(95)<500'],
  },
};

export function hit() {
  const res = http.get(targets[__ENV.TARGET], { timeout: '2s', tags: { target: __ENV.TARGET } });
  check(res, { 'status is 200': (r) => r.status === 200 });
}
