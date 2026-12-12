"""Pricing: discounts, tax, and the order they apply in.

The order matters; get it wrong and the money is wrong:
    1. pick the discounts (keep the best exclusive one, order stackable ones by priority)
    2. percentage discounts hit the gross first, fixed amounts come off after
    3. spread the order discount over the lines by line subtotal (via allocate, so the sum matches)
    4. tax is computed on the discounted line amount, line by line, then summed
5. order total = sum(discounted line + line tax)
"""

from dataclasses import dataclass, field
from decimal import Decimal

from .errors import ValidationError
from .money import Money, allocate, percentage, RoundingMode
from .model import Order, OrderLine


class DiscountKind:
    PERCENT = "percent"
    FIXED = "fixed"

    ALL = (PERCENT, FIXED)


@dataclass(frozen=True)
class Discount:
    """One discount rule. value: 0-100 for percent, an amount string for fixed."""

    code: str
    kind: str
    value: str
    min_subtotal: Money = None
    categories: tuple = ()
    stackable: bool = True
    priority: int = 100
    max_off: Money = None

    def __post_init__(self):
        if self.kind not in DiscountKind.ALL:
            raise ValidationError(f"{self.code}: 未知优惠类型 {self.kind}")
        if self.kind == DiscountKind.PERCENT:
            v = Decimal(self.value)
            if not (Decimal(0) < v <= Decimal(100)):
                raise ValidationError(f"{self.code}: 百分比必须在 (0,100],收到 {v}")
        else:
            if Money.of(self.value) .is_negative():
                raise ValidationError(f"{self.code}: 固定优惠不能为负")

    def applies(self, order: Order) -> bool:
        if self.min_subtotal is not None and order.gross() < self.min_subtotal:
            return False
        if self.categories:
            cats = {self.categories} if isinstance(self.categories, str) else set(self.categories)
            if not any(sku_line_category(l, cats) for l in order.lines):
                return False
        return True

    def amount_off(self, base: Money) -> Money:
        """How much this rule can take off the given base."""
        if self.kind == DiscountKind.PERCENT:
            off = percentage(base, Decimal(self.value))
        else:
            off = Money.of(self.value, base.currency)
            if off > base:
                off = base
        if self.max_off is not None and off > self.max_off:
            off = self.max_off
        return off


def sku_line_category(line: OrderLine, cats) -> bool:
    """A line's category comes from the SKU prefix, e.g. FOOD-001 is food."""
    prefix = line.sku.split("-", 1)[0].lower()
    return prefix in {c.lower() for c in cats}


def select_discounts(order: Order, available) -> list:
    """Pick the discounts that actually apply to this order.

    Of the exclusive ones (stackable=False) keep the largest; keep every stackable one.
    """
    candidates = [d for d in available if d.applies(order)]
    if not candidates:
        return []

    exclusive = [d for d in candidates if not d.stackable]
    stackable = [d for d in candidates if d.stackable]

    chosen = []
    if exclusive:
        best = max(exclusive, key=lambda d: (d.amount_off(order.gross()).minor, -d.priority))
        chosen.append(best)

    chosen.extend(sorted(stackable, key=lambda d: (d.priority, d.code)))
    return chosen


def compute_discount_total(order: Order, discounts) -> Money:
    """Apply them in turn; each one works on the balance left by the previous."""
    remaining = order.gross()
    total = Money.zero(order.currency)
    for d in discounts:
        if remaining.is_zero():
            break
        off = d.amount_off(remaining)
        if off > remaining:
            off = remaining
        total = total + off
        remaining = remaining - off
    return total


def discount_weights(order: Order) -> list:
    """Spread the discount across lines by discounted subtotal. All-zero orders split by qty."""
    weights = [l.net().minor for l in order.lines]
    if sum(weights) == 0:
        weights = [l.qty for l in order.lines]
    return weights


def apply_discount(order: Order, total_off: Money) -> list:
    """Spread the order discount back onto each line; new lines out, originals untouched."""
    if total_off.is_zero():
        return [l.copy() for l in order.lines]
    parts = allocate(total_off, discount_weights(order))
    out = []
    for line, part in zip(order.lines, parts):
        out.append(line.copy(discount=line.discount + part))
    return out


@dataclass
class Quote:
    """The full result of one quote, for the API and the audit log."""

    order_id: str
    gross: Money
    discount: Money
    net: Money
    tax: Money
    total: Money
    discounts: list = field(default_factory=list)
    lines: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "order": self.order_id,
            "gross": str(self.gross),
            "discount": str(self.discount),
            "net": str(self.net),
            "tax": str(self.tax),
            "total": str(self.total),
            "discounts": [d.code for d in self.discounts],
            "lines": [
                {
                    "sku": l.sku, "qty": l.qty,
                    "gross": str(l.gross()), "discount": str(l.discount),
                    "net": str(l.net()), "tax": str(l.tax()), "total": str(l.total()),
                }
                for l in self.lines
            ],
        }


class Pricer:
    """The pricer. Stateless, instantiate freely."""

    def __init__(self, discounts=(), rounding: str = RoundingMode.HALF_UP, prices=None):
        self.discounts = list(discounts)
        self.rounding = rounding
        self.prices = prices or {}      # sku -> Money, for price overrides

    def repriced(self, order: Order) -> list:
        out = []
        for line in order.lines:
            price = self.prices.get(line.sku)
            out.append(line.copy(unit_price=price) if price else line.copy())
        return out

    def quote(self, order: Order) -> Quote:
        order.validate()
        lines = self.repriced(order)
        base = order.__class__(
            id=order.id, warehouse=order.warehouse, customer=order.customer,
            lines=lines, status=order.status, created_at=order.created_at,
            payments=order.payments, idempotency_key=order.idempotency_key,
        )
        chosen = select_discounts(base, self.discounts)
        off = compute_discount_total(base, chosen)
        priced_lines = apply_discount(base, off)

        gross = Money.zero(base.currency)
        net = Money.zero(base.currency)
        tax = Money.zero(base.currency)
        total = Money.zero(base.currency)
        for line in priced_lines:
            gross = gross + line.gross()
            net = net + line.net()
            tax = tax + line.tax()
            total = total + line.total()

        if total != net + tax:
            raise ValidationError("算价内部不一致:总额 != 折后 + 税", order=order.id)
        if net.is_negative():
            raise ValidationError("折后金额为负", order=order.id)
        return Quote(order.id, gross, gross - net, net, tax, total, chosen, priced_lines)