"""Reports.

Every per-day statistic must go through BusinessClock.business_date, never a UTC date. The store
sits at UTC+8, so an order at 02:00 is still the previous day in UTC and cutting on UTC puts the

Definitions:
- revenue = total (tax included) of paid orders; same-day refunds are listed separately, not netted
- net     = revenue - refunds settled that day
"""

import datetime as dt
from collections import Counter, defaultdict

from ..model import OrderStatus, Order
from ..money import Money
from ..clock import BusinessClock


PAID_STATUSES = (OrderStatus.PAID, OrderStatus.PICKING, OrderStatus.SHIPPED,
                 OrderStatus.COMPLETED, OrderStatus.RETURNED)


class DailyReport:
    def __init__(self, day, rows, currency=None):
        self.day = day
        self.rows = rows
        self.currency = currency

    def to_dict(self) -> dict:
        return {
            "day": self.day.isoformat(),
            "orders": len(self.rows),
            "items": sum(r["items"] for r in self.rows),
            "gross": str(sum_money([r["gross"] for r in self.rows], self.currency)),
            "discount": str(sum_money([r["discount"] for r in self.rows], self.currency)),
            "tax": str(sum_money([r["tax"] for r in self.rows], self.currency)),
            "total": str(sum_money([r["total"] for r in self.rows], self.currency)),
            "by_status": dict(Counter(r["status"] for r in self.rows)),
        }


def sum_money(items, cur=None):
    cur = cur or (items[0].currency if items else None)
    if cur is None:
        from ..money import CNY

        cur = CNY
    total = Money.zero(cur)
    for m in items:
        total = total + m
    return total


class Reporter:
    def __init__(self, repo, clock: BusinessClock = None):
        self.repo = repo
        self.clock = clock or BusinessClock()

    # ---------- single day ----------

    def day_bounds(self, day: dt.date):
        return self.clock.day_range(day)

    def orders_of_day(self, day: dt.date, warehouse: str = None) -> list:
        start, end = self.day_bounds(day)
        return self.repo.orders_between(start, end, warehouse=warehouse)

    def daily(self, day: dt.date, warehouse: str = None) -> DailyReport:
        orders = self.orders_of_day(day, warehouse=warehouse)
        rows = []
        for o in orders:
            if o.status not in PAID_STATUSES:
                continue
            rows.append({
                "id": o.id,
                "status": o.status,
                "items": o.item_count(),
                "gross": o.gross(),
                "discount": o.discount_total(),
                "tax": o.tax_total(),
                "total": o.total(),
            })
        return DailyReport(day, rows)

    def daily_net(self, day: dt.date, warehouse: str = None) -> dict:
        report = self.daily(day, warehouse)
        start, end = self.day_bounds(day)
        refunded = Money.zero(report.currency) if report.currency else Money.zero()
        for entry in self.repo.ledger_between(start, end):
            if entry.kind == "refund":
                refunded = refunded + entry.amount
        total = sum_money([r["total"] for r in report.rows], report.currency)
        return {
            "day": day.isoformat(),
            "turnover": str(total),
            "refunded": str(refunded),
            "net": str(total - refunded),
        }

    # ---------- range ----------

    def range_daily(self, start: dt.date, end: dt.date, warehouse: str = None) -> list:
        """Half-open, one row per day."""
        if end < start:
            raise ValueError(f"区间反了: {start} -> {end}")
        out = []
        cur = start
        while cur < end:
            out.append(self.daily(cur, warehouse).to_dict())
            cur += dt.timedelta(days=1)
        return out

    def totals(self, start: dt.date, end: dt.date, warehouse: str = None) -> dict:
        rows = self.range_daily(start, end, warehouse)
        return {
            "days": len(rows),
            "orders": sum(r["orders"] for r in rows),
            "items": sum(r["items"] for r in rows),
            "total": str(sum_money([
                Money.of(r["total"].split(" ")[0]) for r in rows if r["orders"]
            ])) if any(r["orders"] for r in rows) else "0.00 CNY",
        }

    # ---------- breakdowns ----------

    def by_sku(self, day: dt.date, warehouse: str = None, top: int = 20) -> list:
        orders = [o for o in self.orders_of_day(day, warehouse) if o.status in PAID_STATUSES]
        qty = Counter()
        amount = defaultdict(lambda: None)
        currency = None
        for o in orders:
            for line in o.lines:
                qty[line.sku] += line.qty
                currency = currency or line.currency
                amount[line.sku] = line.total() if amount[line.sku] is None else amount[line.sku] + line.total()
        rows = [{"sku": sku, "qty": q, "amount": str(amount[sku])} for sku, q in qty.items()]
        rows.sort(key=lambda r: (-r["qty"], r["sku"]))
        return rows[:top]

    def by_hour(self, day: dt.date, warehouse: str = None) -> list:
        """Distribution by local hour; a night-shift order lands in its business day's hour."""
        orders = [o for o in self.orders_of_day(day, warehouse) if o.status in PAID_STATUSES]
        buckets = [Money.zero() for _ in range(24)]
        count = [0] * 24
        for o in orders:
            local = self.clock.to_local(o.created_at)
            buckets[local.hour] = buckets[local.hour] + o.total()
            count[local.hour] += 1
        return [{"hour": h, "orders": count[h], "total": str(buckets[h])} for h in range(24)]

    def by_category(self, day: dt.date, warehouse: str = None) -> list:
        orders = [o for o in self.orders_of_day(day, warehouse) if o.status in PAID_STATUSES]
        acc = defaultdict(lambda: None)
        for o in orders:
            for line in o.lines:
                cat = line.sku.split("-", 1)[0].lower()
                acc[cat] = line.total() if acc[cat] is None else acc[cat] + line.total()
        return [{"category": k, "total": str(v)} for k, v in sorted(acc.items())]

    # ---------- reconciliation ----------

    def reconcile_ledger(self, day: dt.date) -> dict:
        """Whether the ledger and the orders agree."""
        start, end = self.day_bounds(day)
        entries = self.repo.ledger_between(start, end)
        charges = Money.zero()
        refunds = Money.zero()
        for e in entries:
            if e.kind == "charge":
                charges = charges + e.amount
            elif e.kind == "refund":
                refunds = refunds + e.amount
        orders = [o for o in self.orders_of_day(day) if o.status in PAID_STATUSES]
        expected = sum_money([o.paid() for o in orders])
        return {
            "day": day.isoformat(),
            "charges": str(charges),
            "refunds": str(refunds),
            "orders_paid": str(expected),
            "balanced": charges == expected,
            "delta": str(charges - expected),
        }