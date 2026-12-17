import { sleep } from 'k6';
import { getJson, expectOk, profile, thresholds } from './lib/common.js';

const p = profile();

export const options = {
  vus: p.vus,
  duration: p.duration,
  thresholds: thresholds(100, 0.005),
};

export default function () {
  const me = getJson('/api/v1/users/me');
  expectOk(me, 'identity users/me');
  sleep(0.1);
}
