"""Time-window promotions.

Unlike pricing.Discount these are about *when* a discount applies, not how much is bought.
They must be judged in the store's local time; UTC would start an evening promo 8 hours early.
"""

import datetime as dt

from .clock import BusinessClock
from .errors import ValidationError
from .money import Money
from .pricing import Discount, DiscountKind


class Promotion:
    """One time window; when it hits, it is equivalent to one Discount."""

    def __init__(self, code: str, kind: str, value: str, weekdays=(0, 1, 2, 3, 4, 5, 6),
                 start_hour: int = 0, end_hour: int = 24, categories=(), stackable: bool = True,
                 priority: int = 500):
        if kind not in DiscountKind.ALL:
            raise ValidationError(f"{code}: 未知优惠类型")
        if not 0 <= start_hour < 24:
            raise ValidationError(f"{code}: start_hour 不合法")
        if not 1 <= end_hour <= 24:
            raise ValidationError(f"{code}: end_hour 不合法")
        if start_hour >= end_hour:
            raise ValidationError(f"{code}: 开始时间必须早于结束时间")
        self.code = code
        self.kind = kind
        self.value = value
        self.weekdays = tuple(sorted(set(int(w) for w in weekdays)))
        if any(not 0 <= w <= 6 for w in self.weekdays):
            raise ValidationError(f"{code}: 星期取值必须是 0~6")
        self.start_hour = start_hour
        self.end_hour = end_hour
        self.categories = tuple(categories)
        self.stackable = stackable
        self.priority = priority

    # ---------- evaluation ----------

    def active_at(self, clock: BusinessClock, at: dt.datetime = None) -> bool:
        local = clock.to_local(at or clock.now())
        if local.weekday() not in self.weekdays:
            return False
        return self.start_hour <= local.hour < self.end_hour

    def to_discount(self) -> Discount:
        return Discount(
            code=self.code, kind=self.kind, value=self.value,
            categories=self.categories, stackable=self.stackable, priority=self.priority,
        )

    def describe(self) -> dict:
        return {
            "code": self.code, "kind": self.kind, "value": self.value,
            "weekdays": list(self.weekdays), "hours": [self.start_hour, self.end_hour],
            "categories": list(self.categories),
        }


class Schedule:
    """A set of promotions. Given an instant, return the discounts in force."""

    def __init__(self, promotions=()):
        self.promotions = list(promotions)
        codes = [p.code for p in self.promotions]
        if len(set(codes)) != len(codes):
            raise ValidationError(f"活动编码重复: {codes}")

    def add(self, promotion: Promotion):
        if any(p.code == promotion.code for p in self.promotions):
            raise ValidationError(f"活动 {promotion.code} 已存在")
        self.promotions.append(promotion)
        return self

    def remove(self, code: str) -> bool:
        before = len(self.promotions)
        self.promotions = [p for p in self.promotions if p.code != code]
        return len(self.promotions) != before

    def active(self, clock: BusinessClock, at: dt.datetime = None) -> list:
        return [p.to_discount() for p in self.promotions if p.active_at(clock, at)]

    def codes_at(self, clock: BusinessClock, at: dt.datetime = None) -> list:
        return [p.code for p in self.promotions if p.active_at(clock, at)]

    def upcoming(self, clock: BusinessClock, within_hours: int = 24, at: dt.datetime = None) -> list:
        """Promotions starting within the next N hours, for the checkout hint."""
        at = at or clock.now()
        out = []
        for p in self.promotions:
            for hours in range(within_hours):
                probe = at + dt.timedelta(hours=hours)
                if p.active_at(clock, probe):
                    out.append({"code": p.code, "starts_in_hours": hours})
                    break
        return out

    def all(self) -> list:
        return [p.describe() for p in self.promotions]


def happy_hour() -> Promotion:
    """18:00-20:00 every day, 20% off everything."""
    return Promotion("HAPPY20", DiscountKind.PERCENT, "20", start_hour=18, end_hour=20,
                     stackable=False, priority=100)


def lunch_food() -> Promotion:
    """Weekday lunch, 5% off food - stackable with the others."""
    return Promotion("LUNCH5", DiscountKind.PERCENT, "5", weekdays=(0, 1, 2, 3, 4),
                     start_hour=11, end_hour=14, categories=("food",), stackable=True, priority=400)