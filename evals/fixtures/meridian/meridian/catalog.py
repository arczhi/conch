"""Product catalog.

The catalog owns the price; the unit_price on an order line is only a snapshot from checkout.
A reprice must never touch old orders - so this only exposes the current price.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from .errors import NotFound, ValidationError, Conflict
from .model import SKU
from .money import Money


@dataclass
class CatalogEntry:
    sku: SKU
    barcode: str = ""
    aliases: tuple = ()
    tags: tuple = ()
    updated_at: object = None

    def matches(self, text: str) -> bool:
        text = text.lower()
        if text in self.sku.code.lower() or text in self.sku.name.lower():
            return True
        if self.barcode and text == self.barcode:
            return True
        return any(text == a.lower() for a in self.aliases)


class Catalog:
    def __init__(self):
        self._items = {}
        self._by_barcode = {}

    # ---------- basic operations ----------

    def add(self, sku: SKU, barcode: str = "", aliases=(), tags=()):
        if sku.code in self._items:
            raise Conflict(f"SKU 已存在: {sku.code}", sku=sku.code)
        if barcode and barcode in self._by_barcode:
            raise Conflict(f"条码已被占用: {barcode}", barcode=barcode)
        entry = CatalogEntry(sku=sku, barcode=barcode, aliases=tuple(aliases), tags=tuple(tags))
        self._items[sku.code] = entry
        if barcode:
            self._by_barcode[barcode] = sku.code
        return entry

    def upsert(self, sku: SKU, **kw):
        entry = self._items.get(sku.code)
        if entry is None:
            return self.add(sku, **kw)
        entry.sku = sku
        for key, value in kw.items():
            setattr(entry, key, value)
        if kw.get("barcode"):
            self._by_barcode[kw["barcode"]] = sku.code
        return entry

    def get(self, code: str) -> SKU:
        entry = self._items.get(code)
        if entry is None:
            raise NotFound(f"没有这个 SKU: {code}", sku=code)
        return entry.sku

    def find(self, code: str):
        entry = self._items.get(code)
        return entry.sku if entry else None

    def by_barcode(self, barcode: str) -> SKU:
        code = self._by_barcode.get(barcode)
        if not code:
            raise NotFound(f"条码未登记: {barcode}", barcode=barcode)
        return self._items[code].sku

    def remove(self, code: str):
        entry = self._items.pop(code, None)
        if entry is None:
            raise NotFound(f"没有这个 SKU: {code}")
        if entry.barcode:
            self._by_barcode.pop(entry.barcode, None)
        return entry

    # ---------- repricing ----------

    def reprice(self, code: str, price: Money, tax_rate: Decimal = None) -> SKU:
        entry = self._items.get(code)
        if entry is None:
            raise NotFound(f"没有这个 SKU: {code}")
        if price.currency != entry.sku.price.currency:
            raise ValidationError(f"{code}: 币种不能改,只能改金额", sku=code)
        if price.is_negative():
            raise ValidationError(f"{code}: 价格不能为负")
        entry.sku = SKU(
            code=entry.sku.code, name=entry.sku.name, price=price,
            tax_rate=entry.sku.tax_rate if tax_rate is None else tax_rate,
            weight_g=entry.sku.weight_g, category=entry.sku.category, active=entry.sku.active,
        )
        return entry.sku

    # ---------- queries ----------

    def search(self, text: str = "", limit: int = 50, active_only: bool = True) -> list:
        if limit <= 0:
            raise ValidationError("limit 必须为正")
        out = []
        for entry in self._items.values():
            if active_only and not entry.sku.active:
                continue
            if text and not entry.matches(text):
                continue
            out.append(entry.sku)
        out.sort(key=lambda s: s.code)
        return out[:limit]

    def by_category(self, category: str) -> list:
        return [e.sku for e in self._items.values() if e.sku.category == category]

    def tags(self) -> dict:
        acc = {}
        for entry in self._items.values():
            for tag in entry.tags:
                acc.setdefault(tag, []).append(entry.sku.code)
        return {k: sorted(v) for k, v in sorted(acc.items())}

    def prices(self) -> dict:
        """sku -> Money, for the Pricer's price overrides."""
        return {code: e.sku.price for code, e in self._items.items()}

    def tax_rates(self) -> dict:
        return {code: e.sku.tax_rate for code, e in self._items.items()}

    def deactivate(self, code: str):
        sku = self.get(code)
        entry = self._items[code]
        entry.sku = SKU(code=sku.code, name=sku.name, price=sku.price, tax_rate=sku.tax_rate,
                        weight_g=sku.weight_g, category=sku.category, active=False)
        return entry.sku

    def __len__(self):
        return len(self._items)

    def __contains__(self, code):
        return code in self._items


def default_catalog() -> Catalog:
    """What a store stocks. Prices are tax-inclusive, tax is added on top (hence rate 0)."""
    c = Catalog()
    rows = [
        ("FH-0007", "折叠雨伞", "19.90", "0", 380, "general", "6901234567890"),
        ("FH-0102", "保温杯 500ml", "50.00", "0.13", 420, "general", "6901234567891"),
        ("FOOD-0001", "挂耳咖啡 10 包", "39.00", "0.13", 150, "food", "6901234567892"),
        ("FOOD-0002", "苏打饼干", "8.50", "0.13", 200, "food", "6901234567893"),
        ("ELEC-0031", "USB-C 数据线 1m", "29.00", "0.13", 60, "elec", "6901234567894"),
        ("ELEC-0032", "20W 充电头", "59.00", "0.13", 90, "elec", "6901234567895"),
    ]
    for code, name, price, tax, weight, cat, barcode in rows:
        c.add(SKU(code=code, name=name, price=Money.of(price), tax_rate=Decimal(tax),
                  weight_g=weight, category=cat), barcode=barcode)
    return c