import test from 'node:test';
import assert from 'node:assert/strict';

import { Cart, CartError, taxOf, fmt, parseOrderCsv } from '../src/cart.js';
import { allocate } from '../src/allocate.js';

test('gross is qty times unit price', () => {
  const cart = new Cart().add({ sku: 'FH-1', qty: 3, unitCent: 1990 });
  assert.equal(cart.gross(), 5970);
});

test('qty must be a positive integer', () => {
  assert.throws(() => new Cart().add({ sku: 'A', qty: 0, unitCent: 100 }), CartError);
  assert.throws(() => new Cart().add({ sku: 'A', qty: 1.5, unitCent: 100 }), CartError);
});

test('tax rounds to the cent', () => {
  assert.equal(taxOf(1990, 1300), 259); // 2.587 -> 2.59
  assert.equal(taxOf(1000, 1300), 130);
});

test('pricing an empty cart throws', () => {
  assert.throws(() => new Cart().totals(), CartError);
});

test('only the best exclusive discount applies', () => {
  const cart = new Cart().add({ sku: 'A', qty: 1, unitCent: 10000 });
  const t = cart.totals([
    { code: 'TEN', percentBps: 1000 },
    { code: 'TWENTY', percentBps: 2000 },
  ]);
  assert.equal(t.discount, 2000);
  assert.deepEqual(t.codes, ['TWENTY']);
});

test('stackable discounts apply in turn', () => {
  const cart = new Cart().add({ sku: 'A', qty: 1, unitCent: 10000 });
  const t = cart.totals([
    { code: 'HALF', percentBps: 5000, stack: true, priority: 1 },
    { code: 'FIFTY', fixedCent: 5000, stack: true, priority: 2 },
  ]);
  assert.equal(t.discount, 10000);
  assert.equal(t.total, 0);
});

test('a discount below its threshold does nothing', () => {
  const cart = new Cart().add({ sku: 'A', qty: 1, unitCent: 5000 });
  const t = cart.totals([{ code: 'FULL100', fixedCent: 1000, minGross: 10000 }]);
  assert.equal(t.discount, 0);
});

test('discount is spread onto lines and sums to the total', () => {
  const cart = new Cart()
    .add({ sku: 'A', qty: 1, unitCent: 1000 })
    .add({ sku: 'B', qty: 1, unitCent: 2000 })
    .add({ sku: 'C', qty: 1, unitCent: 3000 });
  const t = cart.totals([{ code: 'FIX300', fixedCent: 300, stack: true }]);
  const sum = t.lines.reduce((s, l) => s + l.discount, 0);
  assert.equal(sum, 300);
  assert.equal(t.net, 5700);
});

test('tax is computed on the discounted amount', () => {
  const cart = new Cart().add({ sku: 'A', qty: 1, unitCent: 10000, taxBps: 1300 });
  const t = cart.totals([{ code: 'TEN', percentBps: 1000 }]);
  assert.equal(t.net, 9000);
  assert.equal(t.tax, 1170);
  assert.equal(t.total, 10170);
});

test('allocate sums exactly', () => {
  const parts = allocate(100, [1, 1, 1]);
  assert.equal(parts.reduce((a, b) => a + b, 0), 100);
});

test('amount formatting', () => {
  assert.equal(fmt(5970), '59.70');
  assert.equal(fmt(5), '0.05');
  assert.equal(fmt(-150), '-1.50');
});

test('CSV parsing keeps integer cents', () => {
  const rows = parseOrderCsv('sku,qty,unit_price\nFH-1,2,19.90\n');
  assert.deepEqual(rows, [{ sku: 'FH-1', qty: 2, unitCent: 1990 }]);
});

test('invalid CSV quantity reports the line number', () => {
  assert.throws(() => parseOrderCsv('sku,qty,unit_price\nFH-1,0,1.00\n'), /第 2 行/);
});