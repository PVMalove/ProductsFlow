import http from 'k6/http';
import { check } from 'k6';

export const options = {
  thresholds: { checks: ['rate==1'], http_req_failed: ['rate==0'] },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

export default function () {
  const detail = __ITER % 5 === 4;
  const root = 'http://api:8000/api/v1/catalog/cards';
  const url = detail ? root + '/00000000-0000-0000-0000-000000000001' : root + '?limit=20';
  const response = http.get(url, { tags: { endpoint: detail ? 'detail' : 'page' } });
  check(response, {
    'valid cards': r => r.status === 200 &&
      (detail ? r.json('data.price') === 1.01 : r.json('data').length === 20 && r.json('meta.has_more') === true),
  });
}

export function handleSummary(data) {
  const values = name => data.metrics[name].values;
  return { stdout: JSON.stringify({
    requests: values('http_reqs').count,
    rps: values('http_reqs').rate,
    duration_ms: values('http_req_duration'),
    errors: values('http_req_failed').passes,
    checks: values('checks').rate,
    client_rx: values('data_received').count,
    client_tx: values('data_sent').count,
  }) + '\n' };
}
