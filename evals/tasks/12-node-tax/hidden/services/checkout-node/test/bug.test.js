import test from 'node:test';
import assert from 'node:assert/strict';

import { Cart, taxOf } from '../src/cart.js';

test('tax rounds to the cent', () => {
  assert.equal(taxOf(1990, 1300), 259);
  assert.equal(taxOf(2325, 1000), 233);
});

test('totals match the Python service', () => {
  const cart = new Cart().add({ sku: 'A', qty: 1, unitCent: 1990, taxBps: 1300 });
  const t = cart.totals([]);
  assert.equal(t.tax, 259);
  assert.equal(t.total, 2249);
});

test('exact division is unaffected', () => {
  assert.equal(taxOf(1000, 1300), 130);
  assert.equal(taxOf(0, 1300), 0);
});
