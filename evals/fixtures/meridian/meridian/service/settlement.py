"""Shift settlement.

A shift is one cashier at one register over one opening period. At handover you reconcile cash,
card and mobile receipts against what the system says should have been collected, and the gap

A gap is not a bug, it is reality. But every gap must be attributable (who, which shift) and must
"""

import datetime as dt
from dataclasses import dataclass, field

from ..errors import ValidationError, Conflict
from ..model import OrderStatus, LedgerEntry
from ..money import Money, allocate
from ..infra.ids import new_id


PAID = (OrderStatus.PAID, OrderStatus.PICKING, OrderStatus.SHIPPED, OrderStatus.COMPLETED)


@dataclass
class Shift:
    id: str
    cashier: str
    opened_at: dt.datetime
    closed_at: dt.datetime = None
    opening_float: Money = None
    counted: dict = field(default_factory=dict)     # method -> Money
    status: str = "open"

    def open(self):
        if self.status != "open":
            raise Conflict(f"班次 {self.id} 已经结过")
        return self

    def close(self, when: dt.datetime = None):
        if self.status != "open":
            raise Conflict(f"班次 {self.id} 已经结过")
        if self.closed_at is not None:
            raise Conflict("关班时间已存在")
        self.closed_at = when or dt.datetime.now(dt.timezone.utc)
        self.status = "closed"
        return self

    def duration_minutes(self) -> int:
        end = self.closed_at or dt.datetime.now(dt.timezone.utc)
        return int((end - self.opened_at).total_seconds() // 60)


@dataclass
class Settlement:
    shift_id: str
    expected: dict
    counted: dict
    diff: dict
    balanced: bool
    total_expected: Money
    total_counted: Money

    def to_dict(self):
        return {
            "shift": self.shift_id,
            "expected": {k: str(v) for k, v in self.expected.items()},
            "counted": {k: str(v) for k, v in self.counted.items()},
            "diff": {k: str(v) for k, v in self.diff.items()},
            "balanced": self.balanced,
            "total_expected": str(self.total_expected),
            "total_counted": str(self.total_counted),
        }


class SettlementService:
    def __init__(self, repo, clock=None):
        self.repo = repo
        self.clock = clock
        self.shifts = {}

    # ---------- shifts ----------

    def open_shift(self, cashier: str, float_amount: Money, when=None) -> Shift:
        if not cashier:
            raise ValidationError("缺少收银员")
        if float_amount.is_negative():
            raise ValidationError("备用金不能为负")
        shift = Shift(id=new_id("shf"), cashier=cashier,
                      opened_at=when or dt.datetime.now(dt.timezone.utc),
                      opening_float=float_amount)
        self.shifts[shift.id] = shift
        return shift

    def get_shift(self, shift_id: str) -> Shift:
        shift = self.shifts.get(shift_id)
        if shift is None:
            raise ValidationError(f"没有这个班次: {shift_id}")
        return shift

    def open_shifts(self) -> list:
        return [s for s in self.shifts.values() if s.status == "open"]

    # ---------- expected ----------

    def expected(self, shift: Shift) -> dict:
        """What the system thinks this shift should have collected, split by payment method."""
        end = shift.closed_at or dt.datetime.now(dt.timezone.utc)
        orders = [
            o for o in self.repo.orders_between(shift.opened_at, end)
            if o.status in PAID and o.status != OrderStatus.CANCELLED
        ]
        acc = {}
        currency = None
        for order in orders:
            for payment in order.payments:
                if payment.created_at and payment.created_at < shift.opened_at:
                    continue
                currency = currency or payment.amount.currency
                acc[payment.method] = acc.get(payment.method, Money.zero(payment.amount.currency)) + payment.amount

        refunds = 0
        for entry in self.repo.ledger_between(shift.opened_at, end):
            if entry.kind == "refund":
                refunds += entry.amount.minor

        if refunds:
            # refunds are spread back by each method's share of receipts
            weights = [acc[k].minor for k in sorted(acc)]
            if weights and sum(weights) > 0:
                parts = allocate(Money(refunds, currency), weights)
                for method, part in zip(sorted(acc), parts):
                    acc[method] = acc[method] - part
        return acc

    # ---------- reconciliation ----------

    def close_shift(self, shift_id: str, counted: dict, when=None) -> Settlement:
        shift = self.get_shift(shift_id)
        expected = self.expected(shift)
        shift.close(when)
        shift.counted = {k: v for k, v in counted.items()}

        methods = sorted(set(expected) | set(counted))
        diff = {}
        total_expected = total_counted = None
        for method in methods:
            cur = (expected.get(method) or counted.get(method))
            exp = expected.get(method, Money.zero(cur.currency))
            cnt = counted.get(method, Money.zero(cur.currency))
            diff[method] = cnt - exp
            total_expected = exp if total_expected is None else total_expected + exp
            total_counted = cnt if total_counted is None else total_counted + cnt

        balanced = all(d.is_zero() for d in diff.values())
        settlement = Settlement(
            shift_id=shift.id, expected=expected, counted=counted, diff=diff, balanced=balanced,
            total_expected=total_expected, total_counted=total_counted,
        )
        if not balanced:
            total_diff = total_counted - total_expected
            self.repo.append_ledger(LedgerEntry(
                id=new_id("led"), order_id=f"shift:{shift.id}", kind="adjust",
                amount=total_diff, at=shift.closed_at, memo=f"shift diff by {shift.cashier}",
            ))
        return settlement

    def summary(self, shift_id: str) -> dict:
        shift = self.get_shift(shift_id)
        expected = self.expected(shift)
        return {
            "shift": shift.id,
            "cashier": shift.cashier,
            "status": shift.status,
            "minutes": shift.duration_minutes(),
            "float": str(shift.opening_float),
            "expected": {k: str(v) for k, v in expected.items()},
        }