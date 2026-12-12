// Cart and pricing (the copy that runs inside the host service).
//
// Money is always integer cents. JS Number is exact up to 2^53, far beyond any store order,
// but we still avoid float multiply/divide because 0.1*3 style drift shows up in the total.

import { allocate } from './allocate.js';

export class CartError extends Error {
  constructor(message, code = 'cart_error') {
    super(message);
    this.code = code;
  }
}

export function money(cent) {
  if (!Number.isInteger(cent)) throw new CartError('金额必须是整数分');
  return cent;
}

export function fmt(cent) {
  const sign = cent < 0 ? '-' : '';
  const abs = Math.abs(cent);
  return `${sign}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, '0')}`;
}

export function taxOf(net, rateBps) {
  if (!Number.isInteger(rateBps) || rateBps < 0) throw new CartError('税率不合法');
  return Math.floor((net * rateBps + 5000) / 10000); // round to the cent
}

export class Cart {
  constructor({ currency = 'CNY' } = {}) {
    this.currency = currency;
    this.lines = [];
  }

  add({ sku, qty, unitCent, taxBps = 0 }) {
    if (!sku) throw new CartError('缺少 sku');
    if (!Number.isInteger(qty) || qty <= 0) throw new CartError('数量必须是正整数');
    if (!Number.isInteger(unitCent) || unitCent < 0) throw new CartError('单价必须是非负整数分');
    this.lines.push({ sku, qty, unitCent, taxBps });
    return this;
  }

  gross() {
    return this.lines.reduce((sum, l) => sum + l.unitCent * l.qty, 0);
  }

  // pick discounts: keep the best exclusive one, keep every stackable one
  select(promotions = []) {
    const gross = this.gross();
    const usable = promotions.filter((p) => (p.minGross ?? 0) <= gross);
    const exclusive = usable.filter((p) => !p.stack);
    const stackable = usable.filter((p) => p.stack);
    const best = exclusive.sort((a, b) => offOf(b, gross) - offOf(a, gross))[0];
    const chosen = best ? [best] : [];
    return chosen.concat(stackable.sort((a, b) => (a.priority ?? 100) - (b.priority ?? 100)));
  }

  // spread the order discount back onto each line so the lines add up to the discount
  apply(lineDiscounts) {
    const weights = this.lines.map((l) => l.unitCent * l.qty);
    const parts = allocate(lineDiscounts, weights);
    return this.lines.map((l, i) => {
      const gross = l.unitCent * l.qty;
      const discount = parts[i];
      if (discount > gross) throw new CartError(`${l.sku}: 优惠超过小计`);
      const net = gross - discount;
      const tax = taxOf(net, l.taxBps);
      return { ...l, gross, discount, net, tax, total: net + tax };
    });
  }

  totals(promotions = []) {
    if (this.lines.length === 0) throw new CartError('购物车是空的');
    const gross = this.gross();
    let remaining = gross;
    let discount = 0;
    const chosen = this.select(promotions);
    for (const p of chosen) {
      const off = Math.min(offOf(p, remaining), remaining);
      discount += off;
      remaining -= off;
    }
    const priced = this.apply(discount);
    const net = priced.reduce((s, l) => s + l.net, 0);
    const tax = priced.reduce((s, l) => s + l.tax, 0);
    const total = priced.reduce((s, l) => s + l.total, 0);
    if (total !== net + tax) throw new CartError('算价内部不一致');
    return { gross, discount, net, tax, total, codes: chosen.map((p) => p.code), lines: priced };
  }
}

function offOf(promotion, base) {
  let off = 0;
  if (promotion.percentBps) off += Math.floor((base * promotion.percentBps + 5000) / 10000);
  if (promotion.fixedCent) off += promotion.fixedCent;
  return Math.min(off, base);
}

export function parseOrderCsv(text) {
  const rows = text.trim().split(/\r?\n/);
  if (rows.length < 2) throw new CartError('CSV 至少要有表头和一行数据');
  const header = rows[0].split(',').map((h) => h.trim().toLowerCase());
  const idx = { sku: header.indexOf('sku'), qty: header.indexOf('qty'), unit: header.indexOf('unit_price') };
  if (idx.sku < 0 || idx.qty < 0 || idx.unit < 0) throw new CartError('CSV 缺少必需列');
  return rows.slice(1).filter(Boolean).map((row, i) => {
    const cols = row.split(',').map((c) => c.trim());
    const qty = Number.parseInt(cols[idx.qty], 10);
    const unitCent = Math.round(Number.parseFloat(cols[idx.unit]) * 100);
    if (!Number.isInteger(qty) || qty <= 0) throw new CartError(`第 ${i + 2} 行数量不合法`);
    if (!Number.isFinite(unitCent)) throw new CartError(`第 ${i + 2} 行价格不合法`);
    return { sku: cols[idx.sku], qty, unitCent };
  });
}