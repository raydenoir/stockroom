import http from 'k6/http';
import exec from 'k6/execution';
import { Counter, Trend } from 'k6/metrics';

const duration = Number(__ENV.SECONDS || 8);
const latency = new Trend('reserve_ms', true);
const created = new Counter('created');
const errors = new Counter('errors');
const conflicts = new Counter('conflicts');
const timeouts = new Counter('timeouts');
const total = new Counter('all_created');
const base = 'http://' + __ENV.API + ':8000/api';
const rate = Number(__ENV.RATE || 60);
const phase = {executor: 'constant-arrival-rate', rate, timeUnit: '1s', preAllocatedVUs: 32};

export const options = {
  scenarios: {
    warmup: {...phase, duration: '3s', gracefulStop: '5s'},
    measured: {...phase, startTime: '4s', duration: duration+'s', gracefulStop: '5s'},
  },
  summaryTrendStats: ['med','p(95)','p(99)'],
};

export function setup() {
  const response = http.post(base+'/auth/token',
    JSON.stringify({username:'buyer',password:'demo-password'}),
    {headers:{'Content-Type':'application/json'}});
  if (response.status !== 200) throw new Error('test login failed: '+response.status);
  return response.json('access_token');
}

export default function(token) {
  const measured = exec.scenario.name === 'measured';
  const i = exec.scenario.iterationInTest;
  const n = __ENV.PROFILE === 'hot' ? 0 : (i % 32);
  const product = '00000000-0000-0000-0000-' + String(2000+n).padStart(12,'0');
  const r = http.post(base+'/orders', JSON.stringify({
    store_id: '00000000-0000-0000-0000-000000000001',
    items: [{product_id:product, quantity:1}],
  }), {timeout:'4s', headers:{
    'Content-Type':'application/json',
    Authorization:'Bearer '+token,
    'Idempotency-Key':exec.scenario.name+'-'+i,
  }});
  total.add(Number(r.status===201));
  errors.add(Number(r.status!==201));
  conflicts.add(Number(r.status===409));
  timeouts.add(Number(r.error_code===1050));
  if (measured) {
    created.add(Number(r.status===201));
    latency.add(r.timings.duration);
  }
}

export function handleSummary(data) {
  const value = (key) => data.metrics[key]?.values.count || 0;
  const ms = data.metrics.reserve_ms.values;
  const result = {
    p50:ms.med, p95:ms['p(95)'], p99:ms['p(99)'],
    created:value('created'), total:value('all_created'), errors:value('errors'),
    conflicts:value('conflicts'), timeouts:value('timeouts'), dropped:value('dropped_iterations'),
  };
  return {stdout:JSON.stringify(result)+'\n'};
}
