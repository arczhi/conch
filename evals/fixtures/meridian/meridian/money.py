"""Money and currency.

Every amount in the service is a Money: integer minor units plus a currency. No floats, and no
raw Decimal either - aggregation and comparison break at the boundaries too easily.
"""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, ROUND_HALF_EVEN, ROUND_DOWN
from typing import Iterable


class Currency:
    """A currency: minor-unit exponent plus code. No FX conversion."""

    __slots__ = ("code", "exponent")

    def __init__(self, code: str, exponent: int = 2):
        if not code or len(code) != 3:
            raise ValueError(f"币种代码必须是三位: {code!r}")
        if exponent not in (0, 2, 3):
            raise ValueError(f"不支持的小数位: {exponent}")
        self.code = code.upper()
        self.exponent = exponent

    @property
    def scale(self) -> int:
        return 10 ** self.exponent

    def __repr__(self) -> str:
        return f"Currency({self.code})"

    def __eq__(self, other) -> bool:
        return isinstance(other, Currency) and self.code == other.code

    def __hash__(self) -> int:
        return hash(self.code)


CNY = Currency("CNY", 2)
USD = Currency("USD", 2)
JPY = Currency("JPY", 0)
KWD = Currency("KWD", 3)

BY_CODE = {c.code: c for c in (CNY, USD, JPY, KWD)}


def currency(code: str) -> Currency:
    return BY_CODE.get(code.upper()) or Currency(code)


class RoundingMode:
    """Three modes are all we need: up, down, bankers."""

    HALF_UP = "half_up"
    HALF_EVEN = "half_even"
    DOWN = "down"

    _MAP = {
        HALF_UP: ROUND_HALF_UP,
        HALF_EVEN: ROUND_HALF_EVEN,
        DOWN: ROUND_DOWN,
    }

    @classmethod
    def to_decimal(cls, mode: str):
        if mode not in cls._MAP:
            raise ValueError(f"未知舍入模式: {mode}")
        return cls._MAP[mode]


@dataclass(frozen=True)
class Money:
    """Integer minor units. Build via Money.of / Money.from_decimal."""

    minor: int
    currency: Currency = CNY

    # ---------- construction ----------

    @classmethod
    def of(cls, amount, cur: Currency = CNY) -> "Money":
        """From int/str/Decimal; the value must land exactly on a minor unit."""
        if isinstance(amount, Money):
            return amount
        d = amount if isinstance(amount, Decimal) else Decimal(str(amount))
        moved = d * cur.scale
        if moved != moved.to_integral_value():
            raise ValueError(f"{d} 不是 {cur.code} 的最小单位整数")
        return cls(int(moved), cur)

    @classmethod
    def from_decimal(cls, d: Decimal, cur: Currency = CNY, mode: str = RoundingMode.HALF_UP) -> "Money":
        """Rounding constructor, for division and tax that never divide evenly."""
        q = (d * cur.scale).quantize(Decimal(1), rounding=RoundingMode.to_decimal(mode))
        return cls(int(q), cur)

    @classmethod
    def zero(cls, cur: Currency = CNY) -> "Money":
        return cls(0, cur)

    def to_decimal(self) -> Decimal:
        return Decimal(self.minor) / Decimal(self.currency.scale)

    # ---------- arithmetic ----------

    def _check(self, other: "Money"):
        if not isinstance(other, Money):
            raise TypeError(f"不能和 {type(other).__name__} 相加")
        if self.currency != other.currency:
            raise ValueError(f"币种不一致: {self.currency.code} vs {other.currency.code}")

    def __add__(self, other: "Money") -> "Money":
        self._check(other)
        return Money(self.minor + other.minor, self.currency)

    def __sub__(self, other: "Money") -> "Money":
        self._check(other)
        return Money(self.minor - other.minor, self.currency)

    def __neg__(self) -> "Money":
        return Money(-self.minor, self.currency)

    def __mul__(self, factor) -> "Money":
        """Multiply by a factor, rounding to the minor unit."""
        if isinstance(factor, Money):
            raise TypeError("Money 不能乘 Money")
        return Money.from_decimal(self.to_decimal() * Decimal(str(factor)), self.currency)

    __rmul__ = __mul__

    def __truediv__(self, divisor) -> "Money":
        if divisor == 0:
            raise ZeroDivisionError("金额除以 0")
        return Money.from_decimal(self.to_decimal() / Decimal(str(divisor)), self.currency)

    # ---------- comparison ----------

    def __eq__(self, other) -> bool:
        return isinstance(other, Money) and self.minor == other.minor and self.currency == other.currency

    def __hash__(self) -> int:
        return hash((self.minor, self.currency.code))

    def __lt__(self, other: "Money") -> bool:
        self._check(other)
        return self.minor < other.minor

    def __le__(self, other: "Money") -> bool:
        self._check(other)
        return self.minor <= other.minor

    def __gt__(self, other: "Money") -> bool:
        self._check(other)
        return self.minor > other.minor

    def __ge__(self, other: "Money") -> bool:
        self._check(other)
        return self.minor >= other.minor

    def is_zero(self) -> bool:
        return self.minor == 0

    def is_negative(self) -> bool:
        return self.minor < 0

    def __bool__(self) -> bool:
        return self.minor != 0

    def __repr__(self) -> str:
        return f"Money({self.to_decimal()}, {self.currency.code})"

    def __str__(self) -> str:
        return f"{self.to_decimal():.{self.currency.exponent}f} {self.currency.code}"


def sum_money(items: Iterable[Money], cur: Currency = CNY) -> Money:
    total = Money.zero(cur)
    for m in items:
        total = total + m
    return total


def allocate(total: Money, weights) -> list:
    """Split an amount by weights so the parts add up to the total exactly.

    Remainders go to the leading parts, largest remainder first. This is the only correct split
    for refunds and marketplace payouts: rounding each part then summing never adds up.
    """
    weights = [Decimal(str(w)) for w in weights]
    if not weights:
        return []
    if any(w < 0 for w in weights):
        raise ValueError("权重不能为负")
    wsum = sum(weights)
    if wsum == 0:
        raise ValueError("权重之和为 0")

    raw = [total.to_decimal() * w / wsum for w in weights]
    floors = [Money.from_decimal(d, total.currency, RoundingMode.DOWN) for d in raw]
    remainder = total.minor - sum(m.minor for m in floors)

    # hand out the leftover minor units, largest fractional part first
    order = sorted(range(len(raw)), key=lambda i: (raw[i] - floors[i].to_decimal()), reverse=True)
    out = list(floors)
    step = 1 if remainder >= 0 else -1
    for i in range(abs(remainder)):
        out[order[i % len(out)]] = Money(out[order[i % len(out)]].minor + step, total.currency)
    return out


def percentage(amount: Money, pct: Decimal, mode: str = RoundingMode.HALF_UP) -> Money:
    """A percentage, e.g. percentage(m, Decimal('13')) is 13%."""
    if pct < 0:
        raise ValueError("百分比不能为负")
    return Money.from_decimal(amount.to_decimal() * pct / Decimal(100), amount.currency, mode)