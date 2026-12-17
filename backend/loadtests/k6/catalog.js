import http from 'k6/http';
import { check, sleep } from 'k6';
import { BASE_URL, authHeaders, expectOk, profile, thresholds } from './lib/common.js';

const p = profile();
const TENANT_ID = __ENV.TENANT_ID || '';
const STATIC_PRODUCT_ID = __ENV.PRODUCT_ID || '';

export const options = {
  vus: p.vus,
  duration: p.duration,
  thresholds: {
    ...thresholds(200, 0.005),
    'http_req_duration{scenario:list}': ['p(99)<100'],
    'http_req_duration{scenario:card}': ['p(99)<100'],
    'http_req_duration{scenario:search}': ['p(99)<200'],
  },
};

const SEARCH_TERMS = ['laptop', 'phone', 'monitor', 'keyboard', 'camera', 'кофе'];

function catalogHeaders() {
  return {
    ...authHeaders(),
    'Accept-Encoding': 'gzip',
    ...(TENANT_ID ? { 'X-Catalog-Tenant': TENANT_ID } : {}),
  };
}

export default function () {
  // 1. Список товаров.
  const list = http.get(`${BASE_URL}/api/v1/catalog/cards?limit=20`, {
    headers: catalogHeaders(),
    tags: { scenario: 'list' },
  });
  expectOk(list, 'catalog read-model list');

  let productId = STATIC_PRODUCT_ID;
  if (!productId && list.status === 200) {
    try {
      const body = list.json();
      const first = body && Array.isArray(body.data) && body.data.length > 0 ? body.data[0] : null;
      if (first && first.id) {
        productId = first.id;
      }
    } catch (_) {
      // Игнорируем ошибку разбора в случае пустого ответа.
    }
  }

  // 2. Карточка товара.
  if (productId) {
    const card = http.get(`${BASE_URL}/api/v1/catalog/cards/${productId}`, {
      headers: catalogHeaders(),
      tags: { scenario: 'card' },
    });
    check(card, {
      'catalog read-model card: status 200': (r) => r.status === 200,
    });
  }

  // 3. Полнотекстовый поиск OpenSearch + межрепличный Redis-кэш 1-й страницы.
  const term = SEARCH_TERMS[Math.floor(Math.random() * SEARCH_TERMS.length)];
  const search = http.get(`${BASE_URL}/api/v1/products/search?q=${encodeURIComponent(term)}&limit=20`, {
    headers: catalogHeaders(),
    tags: { scenario: 'search' },
  });
  expectOk(search, 'catalog search');

  sleep(0.2);
}
