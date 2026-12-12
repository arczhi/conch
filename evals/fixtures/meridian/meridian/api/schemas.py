"""Request body validation.

No pydantic: this service has few inputs, and hand-written checks make each field's boundary
explicit. Every failure raises ValidationError, which the web layer turns into a 400.
"""

from decimal import Decimal

from ..errors import ValidationError
from ..money import Money, currency as mk


def need(body: dict, key: str, kind=str):
    if key not in body or body[key] in (None, ""):
        raise ValidationError(f"缺少字段 {key}", field=key)
    value = body[key]
    if kind is int:
        return to_int(value, key)
    if kind is bool:
        return to_bool(value, key)
    if kind is dict:
        if not isinstance(value, dict):
            raise ValidationError(f"{key} 必须是对象", field=key)
        return value
    if kind is list:
        if not isinstance(value, list):
            raise ValidationError(f"{key} 必须是数组", field=key)
        return value
    if not isinstance(value, str):
        raise ValidationError(f"{key} 必须是字符串", field=key)
    return value.strip()


def opt(body: dict, key: str, default=None, kind=str):
    if key not in body or body[key] in (None, ""):
        return default
    return need(body, key, kind)


def to_int(value, key: str = "value") -> int:
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{key} 必须是整数: {value!r}", field=key) from exc
    return n


def to_bool(value, key: str = "value") -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on"):
        return True
    if text in ("0", "false", "no", "n", "off", ""):
        return False
    raise ValidationError(f"{key} 必须是布尔值: {value!r}", field=key)


def to_money(value, code: str = "CNY", key: str = "amount") -> Money:
    if isinstance(value, Money):
        return value
    try:
        return Money.of(str(value).strip(), mk(code))
    except Exception as exc:
        raise ValidationError(f"{key} 不是合法金额: {value!r}", field=key) from exc


def to_decimal(value, key: str = "value") -> Decimal:
    try:
        return Decimal(str(value).strip())
    except Exception as exc:
        raise ValidationError(f"{key} 不是合法数字: {value!r}", field=key) from exc


class OrderInput:
    """Input for creating an order."""

    def __init__(self, body: dict):
        self.customer = need(body, "customer")
        self.warehouse = opt(body, "warehouse", "WH-MAIN")
        self.note = opt(body, "note", "")
        self.idempotency_key = opt(body, "idempotency_key", "")
        self.lines = self._lines(need(body, "lines", list))

    @staticmethod
    def _lines(raw: list) -> list:
        from ..model import OrderLine

        if not raw:
            raise ValidationError("lines 不能为空", field="lines")
        if len(raw) > 200:
            raise ValidationError("单次最多 200 行", field="lines")
        out = []
        for i, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValidationError(f"lines[{i}] 必须是对象", field="lines")
            sku = need(item, "sku")
            qty = need(item, "qty", int)
            price = to_money(need(item, "unit_price"), item.get("currency", "CNY"), "unit_price")
            discount = to_money(item.get("discount", "0"), item.get("currency", "CNY"), "discount")
            tax = to_decimal(item.get("tax_rate", "0"), "tax_rate")
            if tax > 1:
                tax = tax / 100
            out.append(OrderLine(sku=sku, qty=qty, unit_price=price, discount=discount, tax_rate=tax,
                                 note=str(item.get("note", ""))))
        return out


class RefundInput:
    def __init__(self, body: dict):
        self.reason = opt(body, "reason", "")
        raw = need(body, "lines", list)
        self.lines = {}
        for i, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValidationError(f"lines[{i}] 必须是对象", field="lines")
            sku = need(item, "sku")
            qty = need(item, "qty", int)
            if qty <= 0:
                raise ValidationError(f"lines[{i}] 数量必须为正", field="lines")
            self.lines[sku] = self.lines.get(sku, 0) + qty


class StockAdjustInput:
    def __init__(self, body: dict):
        self.sku = need(body, "sku")
        self.delta = need(body, "delta", int)
        self.reason = opt(body, "reason", "")


class ReportQuery:
    def __init__(self, params: dict):
        self.day = opt(params, "day", "")
        self.start = opt(params, "start", "")
        self.end = opt(params, "end", "")
        self.warehouse = opt(params, "warehouse", None)
        if not self.day and not self.start:
            raise ValidationError("需要 day 或 start", field="day")