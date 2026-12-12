"""Domain model.

Only data and what an object should own (validation, transition rules) lives here; anything
that coordinates several objects (pricing, stock, ledger) belongs to the service layer.
"""

import datetime as dt
from dataclasses import dataclass, field, replace
from decimal import Decimal

from .errors import ValidationError, InvalidTransition, CurrencyMismatch
from .money import Money, Currency, CNY


class OrderStatus:
    DRAFT = "draft"
    PLACED = "placed"
    PAID = "paid"
    PICKING = "picking"
    SHIPPED = "shipped"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    RETURNED = "returned"

    ALL = (DRAFT, PLACED, PAID, PICKING, SHIPPED, COMPLETED, CANCELLED, RETURNED)

    # Allowed transitions. Table-driven; do not scatter ifs through business code.
    TRANSITIONS = {
        DRAFT: {PLACED, CANCELLED},
        PLACED: {PAID, CANCELLED},
        PAID: {PICKING, CANCELLED},
        PICKING: {SHIPPED, CANCELLED},
        SHIPPED: {COMPLETED, RETURNED},
        COMPLETED: {RETURNED},
        CANCELLED: set(),
        RETURNED: set(),
    }

    TERMINAL = (CANCELLED, RETURNED)

    @classmethod
    def can(cls, src: str, dst: str) -> bool:
        return dst in cls.TRANSITIONS.get(src, set())


    # Money is frozen after these states; repricing must go through a refund or an adjustment
FROZEN_AFTER = (OrderStatus.PAID, OrderStatus.PICKING, OrderStatus.SHIPPED, OrderStatus.COMPLETED)


@dataclass(frozen=True)
class SKU:
    code: str
    name: str
    price: Money
    tax_rate: Decimal = Decimal("0")
    weight_g: int = 0
    category: str = "general"
    active: bool = True

    def __post_init__(self):
        if not self.code:
            raise ValidationError("SKU 编码不能为空")
        if self.price.is_negative():
            raise ValidationError(f"{self.code} 的价格不能为负")
        if not (Decimal("0") <= self.tax_rate <= Decimal("1")):
            raise ValidationError(f"{self.code} 的税率必须是 0~1: {self.tax_rate}")

    @property
    def currency(self) -> Currency:
        return self.price.currency

    def price_for(self, qty: int) -> Money:
        if qty < 0:
            raise ValidationError("数量不能为负")
        return Money(self.price.minor * qty, self.price.currency)


@dataclass(frozen=True)
class Warehouse:
    code: str
    name: str
    tz: str = "Asia/Shanghai"
    currency: Currency = CNY


@dataclass
class OrderLine:
    sku: str
    qty: int
    unit_price: Money
    discount: Money = None          # line discount, positive means money off
    tax_rate: Decimal = Decimal("0")
    note: str = ""

    def __post_init__(self):
        if self.qty <= 0:
            raise ValidationError(f"{self.sku}: 数量必须为正,收到 {self.qty}")
        if self.unit_price.is_negative():
            raise ValidationError(f"{self.sku}: 单价不能为负")
        if self.discount is None:
            self.discount = Money.zero(self.unit_price.currency)
        if self.discount.is_negative():
            raise ValidationError(f"{self.sku}: 优惠不能为负")

    @property
    def currency(self) -> Currency:
        return self.unit_price.currency

    def gross(self) -> Money:
        """Undiscounted subtotal."""
        return Money(self.unit_price.minor * self.qty, self.currency)

    def net(self) -> Money:
        """Discounted subtotal. A discount may not push it below zero."""
        if self.discount > self.gross():
            raise ValidationError(f"{self.sku}: 优惠 {self.discount} 超过小计 {self.gross()}")
        return self.gross() - self.discount

    def tax(self) -> Money:
        from .money import percentage

        return percentage(self.net(), self.tax_rate * 100)

    def total(self) -> Money:
        return self.net() + self.tax()

    def identity(self) -> tuple:
        return (self.sku, self.unit_price.minor, self.discount.minor, self.tax_rate)

    def copy(self, **kw) -> "OrderLine":
        return replace(self, **kw)


@dataclass
class Payment:
    id: str
    amount: Money
    method: str = "card"
    refunded: Money = None
    created_at: dt.datetime = None

    def __post_init__(self):
        if self.refunded is None:
            self.refunded = Money.zero(self.amount.currency)
        if self.refunded > self.amount:
            raise ValidationError("退款金额超过支付金额")

    def refundable(self) -> Money:
        return self.amount - self.refunded


@dataclass
class Order:
    id: str
    warehouse: Warehouse
    customer: str
    lines: list = field(default_factory=list)
    status: str = OrderStatus.DRAFT
    created_at: dt.datetime = None
    payments: list = field(default_factory=list)
    idempotency_key: str = ""
    note: str = ""
    version: int = 0

    def __post_init__(self):
        if self.created_at is None:
            self.created_at = dt.datetime.now(dt.timezone.utc)
        self.check_currency()

    # ---------- validation ----------

    @property
    def currency(self) -> Currency:
        return self.lines[0].currency if self.lines else self.warehouse.currency

    def check_currency(self):
        seen = {l.currency.code for l in self.lines}
        if len(seen) > 1:
            raise CurrencyMismatch(f"订单内币种不一致: {sorted(seen)}", order=self.id)

    def validate(self):
        if not self.lines:
            raise ValidationError(f"订单 {self.id} 没有明细")
        self.check_currency()
        dupes = {}
        for line in self.lines:
            dupes[line.sku] = dupes.get(line.sku, 0) + line.qty
        for sku, qty in dupes.items():
            if qty > 9999:
                raise ValidationError(f"{sku}: 单个 SKU 数量过大 {qty}")
        return self

    # ---------- amounts ----------

    def gross(self) -> Money:
        total = Money.zero(self.currency)
        for line in self.lines:
            total = total + line.gross()
        return total

    def discount_total(self) -> Money:
        total = Money.zero(self.currency)
        for line in self.lines:
            total = total + line.discount
        return total

    def net(self) -> Money:
        total = Money.zero(self.currency)
        for line in self.lines:
            total = total + line.net()
        return total

    def tax_total(self) -> Money:
        total = Money.zero(self.currency)
        for line in self.lines:
            total = total + line.tax()
        return total

    def total(self) -> Money:
        """Line subtotal + line tax, summed line by line. One pass over the order drifts."""
        total = Money.zero(self.currency)
        for line in self.lines:
            total = total + line.total()
        return total

    def paid(self) -> Money:
        total = Money.zero(self.currency)
        for p in self.payments:
            total = total + p.amount
        return total

    def refunded(self) -> Money:
        total = Money.zero(self.currency)
        for p in self.payments:
            total = total + p.refunded
        return total

    def refundable(self) -> Money:
        """Still refundable = paid - already refunded."""
        return self.paid() - self.refunded()

    def item_count(self) -> int:
        return sum(l.qty for l in self.lines)

    # ---------- state ----------

    def transition(self, dst: str) -> "Order":
        if dst == self.status:
            return self
        if not OrderStatus.can(self.status, dst):
            raise InvalidTransition(f"订单 {self.id}: {self.status} 不能变成 {dst}", order=self.id)
        if dst == OrderStatus.PAID and self.paid() < self.total():
            raise InvalidTransition(f"订单 {self.id}: 未付清,不能标记已支付", order=self.id)
        if dst == OrderStatus.SHIPPED and not self.lines:
            raise InvalidTransition(f"订单 {self.id}: 空单不能发货", order=self.id)
        self.status = dst
        self.version += 1
        return self

    def is_frozen(self) -> bool:
        return self.status in FROZEN_AFTER

    def is_terminal(self) -> bool:
        return self.status in OrderStatus.TERMINAL

    def touch(self):
        self.version += 1
        return self

    def summary(self) -> dict:
        return {
            "id": self.id,
            "status": self.status,
            "customer": self.customer,
            "warehouse": self.warehouse.code,
            "lines": len(self.lines),
            "items": self.item_count(),
            "total": str(self.total()),
            "currency": self.currency.code,
        }


@dataclass
class RefundLine:
    sku: str
    qty: int
    amount: Money

    def __post_init__(self):
        if self.qty <= 0:
            raise ValidationError("退款数量必须为正")
        if self.amount.is_negative():
            raise ValidationError("退款金额不能为负")


@dataclass
class Refund:
    id: str
    order_id: str
    lines: list = field(default_factory=list)
    reason: str = ""
    status: str = "pending"     # pending / approved / settled / rejected
    created_at: dt.datetime = None
    settled_at: dt.datetime = None

    def __post_init__(self):
        if self.created_at is None:
            self.created_at = dt.datetime.now(dt.timezone.utc)

    @property
    def currency(self) -> Currency:
        return self.lines[0].amount.currency if self.lines else CNY

    def total(self) -> Money:
        total = Money.zero(self.currency)
        for l in self.lines:
            total = total + l.amount
        return total

    def qty_total(self) -> int:
        return sum(l.qty for l in self.lines)

    def approve(self):
        if self.status != "pending":
            raise InvalidTransition(f"退款 {self.id} 状态是 {self.status},不能审批")
        self.status = "approved"

    def settle(self, when: dt.datetime = None):
        if self.status != "approved":
            raise InvalidTransition(f"退款 {self.id} 未审批,不能结算")
        self.status = "settled"
        self.settled_at = when or dt.datetime.now(dt.timezone.utc)


@dataclass
class LedgerEntry:
    """One ledger entry. Append only, never mutated."""

    id: str
    order_id: str
    kind: str               # charge / refund / adjust
    amount: Money
    at: dt.datetime = None
    memo: str = ""

    def __post_init__(self):
        if self.at is None:
            self.at = dt.datetime.now(dt.timezone.utc)
        if self.kind not in ("charge", "refund", "adjust"):
            raise ValidationError(f"未知账目类型: {self.kind}")

    def signed(self) -> Money:
        return self.amount if self.kind == "charge" else -self.amount