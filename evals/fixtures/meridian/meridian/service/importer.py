"""CSV import (for the stores' backfill sheets).

The templates stores send are dirty: thousands separators in amounts, spaces in quantities,
mixed-case SKUs, whole blank rows. The principle here is "salvage what you can, and when you

Two non-negotiables:
- A SKU is a string and its leading zeros matter (FH-0007 is not FH-7); never parse it as int.
- A quantity must be a positive integer; a decimal is rejected outright - there is no half item.
"""

import csv
import io
from decimal import Decimal

from ..errors import ValidationError
from ..model import OrderLine
from ..money import Money, currency as mk


class RowError(ValidationError):
    code = "import_row_error"


class CsvImporter:
    def __init__(self, currency_code: str = "CNY", price_column: str = "unit_price"):
        self.currency_code = currency_code
        self.price_column = price_column

    # ---------- cleaning ----------

    @staticmethod
    def clean(text) -> str:
        if text is None:
            return ""
        return str(text).replace("\ufeff", "").strip()

    @classmethod
    def number(cls, text: str) -> Decimal:
        """Strip thousands separators and currency symbols, return a Decimal."""
        raw = cls.clean(text)
        if not raw:
            return Decimal(0)
        for ch in ("¥", "$", "￥", ",", " "):
            raw = raw.replace(ch, "")
        try:
            return Decimal(raw)
        except Exception as exc:
            raise RowError(f"不是合法数字: {text!r}") from exc

    @classmethod
    def integer(cls, text: str) -> int:
        d = cls.number(text)
        if d != d.to_integral_value():
            raise RowError(f"必须是整数: {text!r}")
        return int(d)

    # ---------- parsing ----------

    def parse(self, text: str) -> list:
        """Return [(line number, OrderLine)]. Blank rows are skipped; errors carry the line."""
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise RowError("空的 CSV")
        fields = [self.clean(f).lower() for f in reader.fieldnames]
        missing = {"sku", "qty"} - set(fields)
        if missing:
            raise RowError(f"缺少必需列: {sorted(missing)}")

        reader.fieldnames = fields
        out = []
        for idx, row in enumerate(reader, start=2):
            row = {self.clean(k).lower(): self.clean(v) for k, v in row.items() if k}
            if not any(row.values()):
                continue
            sku = row.get("sku", "")
            if not sku:
                raise RowError(f"第 {idx} 行: SKU 为空")
            try:
                qty = self.integer(row.get("qty", ""))
                price = self.number(row.get(self.price_column, ""))
                discount = self.number(row.get("discount", ""))
                tax = self.number(row.get("tax_rate", ""))
            except RowError as exc:
                raise RowError(f"第 {idx} 行: {exc.message}", sku=sku) from exc
            if qty <= 0:
                raise RowError(f"第 {idx} 行: 数量必须为正,收到 {qty}", sku=sku)
            cur = mk(self.currency_code)
            out.append((idx, OrderLine(
                sku=sku,
                qty=qty,
                unit_price=Money.from_decimal(price, cur),
                discount=Money.from_decimal(discount, cur),
                tax_rate=tax if tax <= 1 else tax / 100,
                note=row.get("note", ""),
            )))
        if not out:
            raise RowError("CSV 里没有有效行")
        return out

    def parse_lines(self, text: str) -> list:
        """Entry point for checkout: merges several lines of one SKU on the way."""
        return merge_duplicates([line for _, line in self.parse(text)])

    def preview(self, text: str, limit: int = 5) -> dict:
        lines = self.parse(text)
        return {
            "rows": len(lines),
            "sample": [{"sku": l.sku, "qty": l.qty, "total": str(l.total())} for _, l in lines[:limit]],
        }

    def template(self) -> str:
        return "sku,qty,unit_price,discount,tax_rate,note\nFH-0007,2,19.90,0,0.13,\n"


def merge_duplicates(lines) -> list:
    """Merge the lines of one SKU into one; differing prices are an error (no silent wrong price)."""
    by_sku = {}
    order = []
    for line in lines:
        prev = by_sku.get(line.sku)
        if prev is None:
            by_sku[line.sku] = line
            order.append(line.sku)
            continue
        if prev.unit_price != line.unit_price:
            raise RowError(f"{line.sku}: 同一 SKU 出现不同单价 {prev.unit_price} / {line.unit_price}")
        by_sku[line.sku] = prev.copy(qty=prev.qty + line.qty,
                                     discount=prev.discount + line.discount)
    return [by_sku[s] for s in order]