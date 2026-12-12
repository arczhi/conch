"""CSV export.

Always write through the csv module, never by concatenation: commas, quotes and newlines in a
customer name are routine, and hand-built CSV breaks apart in Excel.

Amounts are exported as plain decimals without a currency; the currency gets its own column, so
"""

import csv
import io

from ..model import Order, OrderStatus
from ..money import Money


ORDER_HEADER = ["order_id", "status", "customer", "warehouse", "created_at",
                "sku", "qty", "unit_price", "discount", "tax_rate", "line_total", "currency"]

REFUND_HEADER = ["refund_id", "order_id", "status", "reason", "created_at", "sku", "qty", "amount", "currency"]

STOCK_HEADER = ["warehouse", "sku", "on_hand", "reserved", "available"]


def _dt(value) -> str:
    if value is None:
        return ""
    return value.astimezone().isoformat(timespec="seconds") if value.tzinfo else value.isoformat(timespec="seconds")


def _money(value: Money) -> str:
    return f"{value.to_decimal():.{value.currency.exponent}f}"


class CsvExporter:
    def __init__(self, newline: str = "\n", delimiter: str = ","):
        self.newline = newline
        self.delimiter = delimiter

    def _writer(self, buf):
        return csv.writer(buf, delimiter=self.delimiter, lineterminator=self.newline,
                          quoting=csv.QUOTE_MINIMAL)

    # ---------- orders ----------

    def orders(self, orders) -> str:
        buf = io.StringIO()
        w = self._writer(buf)
        w.writerow(ORDER_HEADER)
        for order in orders:
            if not order.lines:
                w.writerow([order.id, order.status, order.customer, order.warehouse.code,
                            _dt(order.created_at), "", 0, "", "", "", "", order.currency.code])
                continue
            for line in order.lines:
                w.writerow([
                    order.id, order.status, order.customer, order.warehouse.code,
                    _dt(order.created_at), line.sku, line.qty, _money(line.unit_price),
                    _money(line.discount), str(line.tax_rate), _money(line.total()),
                    line.currency.code,
                ])
        return buf.getvalue()

    # ---------- refunds ----------

    def refunds(self, refunds) -> str:
        buf = io.StringIO()
        w = self._writer(buf)
        w.writerow(REFUND_HEADER)
        for r in refunds:
            for line in r.lines:
                w.writerow([r.id, r.order_id, r.status, r.reason, _dt(r.created_at),
                            line.sku, line.qty, _money(line.amount), line.amount.currency.code])
        return buf.getvalue()

    # ---------- inventory ----------

    def stock(self, inventory) -> str:
        buf = io.StringIO()
        w = self._writer(buf)
        w.writerow(STOCK_HEADER)
        for rec in inventory.all():
            w.writerow([rec.warehouse, rec.sku, rec.on_hand, rec.reserved, rec.available])
        return buf.getvalue()

    # ---------- files ----------

    def write_file(self, path: str, content: str, encoding: str = "utf-8-sig"):
        """The classic cure for mojibake in Excel: a BOM."""
        with open(path, "w", encoding=encoding, newline="") as fh:
            fh.write(content)
        return path


def parse_money(text: str, cur=None) -> Money:
    from ..money import currency as mk

    return Money.of(text.strip() if text else "0", cur or mk("CNY"))