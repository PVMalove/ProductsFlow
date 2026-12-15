import http from 'k6/http';
import { check, sleep } from 'k6';
import { BASE_URL, authHeaders, getJson, expectOk, profile } from './lib/common.js';

const p = profile();

export const options = {
  vus: p.vus,
  duration: p.duration,
  thresholds: {
    http_req_failed: ['rate<0.005'],
    'http_req_duration{scenario:cart}': ['p(99)<100'],
    'http_req_duration{scenario:checkout}': ['p(99)<500'],
    checks: ['rate>0.995'],
  },
};

const WRITE = __ENV.LOAD_WRITES === 'true';

export default function () {
  const cart = getJson('/api/v1/cart', { tags: { scenario: 'cart' } });
  expectOk(cart, 'order cart');
  if (!WRITE || cart.status !== 200) { sleep(0.5); return; }

  if (!__ENV.PRODUCT_ID) throw new Error('PRODUCT_ID required for checkout');
  const added = http.post(BASE_URL + '/api/v1/cart/lines',
    JSON.stringify({ product_id: __ENV.PRODUCT_ID, quantity: 1 }),
    { headers: { ...authHeaders(), 'Content-Type': 'application/json' } });
  if (!check(added, { 'cart line added': r => [200, 201].includes(r.status) })) return;

  // Уникальный Idempotency-Key на итерацию; повтор того же ключа обязан вернуть тот же заказ.
  const key = `k6-${__VU}-${__ITER}-${Date.now()}`;
  const headers = { ...authHeaders(), 'Content-Type': 'application/json', 'Idempotency-Key': key };
  const body = null;

  const first = http.post(`${BASE_URL}/api/v1/checkout`, body, { headers, tags: { scenario: 'checkout' } });
  check(first, {
    'checkout: accepted': (r) => r.status === 200 || r.status === 201,
  });

  if (first.status === 200 || first.status === 201) {
    const replay = http.post(`${BASE_URL}/api/v1/checkout`, body, { headers, tags: { scenario: 'checkout' } });
    check(replay, { 'checkout: idempotent replay': (r) => r.status === first.status && Boolean(first.json('data.id')) && r.json('data.id') === first.json('data.id') });
  }

  sleep(0.5);
}
