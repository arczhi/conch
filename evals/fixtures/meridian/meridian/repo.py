"""Persistence.

Standard-library sqlite3 only. The schema is deliberately flat, one row per line, reassembled
on read. Every write happens inside one transaction; never commit midway.
"""

import json
import sqlite3
import datetime as dt
from contextlib import contextmanager

from .errors import NotFound
from .model import Order, OrderLine, Payment, Warehouse, LedgerEntry, Refund, RefundLine
from .money import Money, currency

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    warehouse TEXT NOT NULL,
    customer TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    idempotency_key TEXT,
    note TEXT DEFAULT '',
    version INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS order_lines (
    order_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    sku TEXT NOT NULL,
    qty INTEGER NOT NULL,
    unit_price INTEGER NOT NULL,
    currency TEXT NOT NULL,
    discount INTEGER NOT NULL DEFAULT 0,
    tax_rate TEXT NOT NULL DEFAULT '0',
    note TEXT DEFAULT '',
    PRIMARY KEY (order_id, seq)
);
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    amount INTEGER NOT NULL,
    currency TEXT NOT NULL,
    method TEXT NOT NULL,
    refunded INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    amount INTEGER NOT NULL,
    currency TEXT NOT NULL,
    at TEXT NOT NULL,
    memo TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS refunds (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    settled_at TEXT
);
CREATE TABLE IF NOT EXISTS refund_lines (
    refund_id TEXT NOT NULL,
    sku TEXT NOT NULL,
    qty INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    currency TEXT NOT NULL,
    PRIMARY KEY (refund_id, sku)
);
CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_ledger_order ON ledger(order_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_idem ON orders(idempotency_key)
    WHERE idempotency_key IS NOT NULL AND idempotency_key != '';
"""


def iso(ts: dt.datetime) -> str:
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.timezone.utc)
    return ts.astimezone(dt.timezone.utc).isoformat(timespec="microseconds")


def parse_iso(text: str):
    if not text:
        return None
    ts = dt.datetime.fromisoformat(text)
    return ts if ts.tzinfo else ts.replace(tzinfo=dt.timezone.utc)


class Repo:
    def __init__(self, path: str = ":memory:", warehouses=None):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self.warehouses = warehouses or {}

    # ---------- lifecycle ----------

    def close(self):
        self.conn.close()

    @contextmanager
    def tx(self):
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ---------- orders ----------

    def save_order(self, order: Order):
        with self.tx() as c:
            c.execute(
                "INSERT INTO orders (id, warehouse, customer, status, created_at, idempotency_key, note, version)"
                " VALUES (?,?,?,?,?,?,?,?)"
                " ON CONFLICT(id) DO UPDATE SET status=excluded.status, note=excluded.note,"
                " version=excluded.version, customer=excluded.customer",
                (order.id, order.warehouse.code, order.customer, order.status, iso(order.created_at),
                 order.idempotency_key, order.note, order.version),
            )
            c.execute("DELETE FROM order_lines WHERE order_id = ?", (order.id,))
            for seq, line in enumerate(order.lines):
                c.execute(
                    "INSERT INTO order_lines (order_id, seq, sku, qty, unit_price, currency, discount, tax_rate, note)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (order.id, seq, line.sku, line.qty, line.unit_price.minor, line.currency.code,
                     line.discount.minor, str(line.tax_rate), line.note),
                )
        return order

    def save_payment(self, order_id: str, payment: Payment):
        with self.tx() as c:
            c.execute(
                "INSERT INTO payments (id, order_id, amount, currency, method, refunded, created_at)"
                " VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(id) DO UPDATE SET refunded=excluded.refunded",
                (payment.id, order_id, payment.amount.minor, payment.amount.currency.code,
                 payment.method, payment.refunded.minor, iso(payment.created_at)),
            )

    def load_order(self, order_id: str) -> Order:
        row = self.conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            raise NotFound(f"订单不存在: {order_id}", order=order_id)
        lines = []
        for lr in self.conn.execute(
            "SELECT * FROM order_lines WHERE order_id = ? ORDER BY seq", (order_id,)
        ):
            cur = currency(lr["currency"])
            lines.append(OrderLine(
                sku=lr["sku"], qty=lr["qty"], unit_price=Money(lr["unit_price"], cur),
                discount=Money(lr["discount"], cur), tax_rate=_dec(lr["tax_rate"]), note=lr["note"] or "",
            ))
        wh = self.warehouses.get(row["warehouse"])
        if wh is None:
            from .model import Currency

            wh = Warehouse(code=row["warehouse"], name=row["warehouse"], currency=Currency("CNY"))
        payments = [
            Payment(id=pr["id"], amount=Money(pr["amount"], currency(pr["currency"])),
                    method=pr["method"], refunded=Money(pr["refunded"], currency(pr["currency"])),
                    created_at=parse_iso(pr["created_at"]))
            for pr in self.conn.execute("SELECT * FROM payments WHERE order_id = ? ORDER BY created_at", (order_id,))
        ]
        return Order(
            id=row["id"], warehouse=wh, customer=row["customer"], lines=lines,
            status=row["status"], created_at=parse_iso(row["created_at"]),
            payments=payments, idempotency_key=row["idempotency_key"] or "",
            note=row["note"] or "", version=row["version"],
        )

    def order_exists(self, order_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM orders WHERE id = ?", (order_id,)).fetchone() is not None

    def find_by_idempotency(self, key: str):
        if not key:
            return None
        row = self.conn.execute("SELECT id FROM orders WHERE idempotency_key = ?", (key,)).fetchone()
        return self.load_order(row["id"]) if row else None

    def list_orders(self, status: str = None, warehouse: str = None, limit: int = 50, offset: int = 0) -> list:
        """Paging. offset means "rows to skip", not a page number."""
        if limit <= 0:
            raise ValueError("limit 必须为正")
        if offset < 0:
            raise ValueError("offset 不能为负")
        sql = "SELECT id FROM orders WHERE 1=1"
        args = []
        if status:
            sql += " AND status = ?"
            args.append(status)
        if warehouse:
            sql += " AND warehouse = ?"
            args.append(warehouse)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        return [self.load_order(r["id"]) for r in self.conn.execute(sql, args)]

    def count_orders(self, status: str = None, warehouse: str = None) -> int:
        sql = "SELECT COUNT(*) AS n FROM orders WHERE 1=1"
        args = []
        if status:
            sql += " AND status = ?"
            args.append(status)
        if warehouse:
            sql += " AND warehouse = ?"
            args.append(warehouse)
        return self.conn.execute(sql, args).fetchone()["n"]

    def orders_between(self, start: dt.datetime, end: dt.datetime, warehouse: str = None) -> list:
        """Half-open interval. Timestamps are compared as UTC strings."""
        sql = "SELECT id FROM orders WHERE created_at >= ? AND created_at < ?"
        args = [iso(start), iso(end)]
        if warehouse:
            sql += " AND warehouse = ?"
            args.append(warehouse)
        sql += " ORDER BY created_at ASC, id ASC"
        return [self.load_order(r["id"]) for r in self.conn.execute(sql, args)]

    # ---------- ledger ----------

    def append_ledger(self, entry: LedgerEntry):
        with self.tx() as c:
            c.execute(
                "INSERT INTO ledger (id, order_id, kind, amount, currency, at, memo) VALUES (?,?,?,?,?,?,?)",
                (entry.id, entry.order_id, entry.kind, entry.amount.minor,
                 entry.amount.currency.code, iso(entry.at), entry.memo),
            )
        return entry

    def ledger_for(self, order_id: str) -> list:
        return [
            LedgerEntry(id=r["id"], order_id=r["order_id"], kind=r["kind"],
                        amount=Money(r["amount"], currency(r["currency"])),
                        at=parse_iso(r["at"]), memo=r["memo"] or "")
            for r in self.conn.execute("SELECT * FROM ledger WHERE order_id = ? ORDER BY at, id", (order_id,))
        ]

    def ledger_between(self, start: dt.datetime, end: dt.datetime) -> list:
        return [
            LedgerEntry(id=r["id"], order_id=r["order_id"], kind=r["kind"],
                        amount=Money(r["amount"], currency(r["currency"])),
                        at=parse_iso(r["at"]), memo=r["memo"] or "")
            for r in self.conn.execute(
                "SELECT * FROM ledger WHERE at >= ? AND at < ? ORDER BY at, id", (iso(start), iso(end))
            )
        ]

    # ---------- refunds ----------

    def save_refund(self, refund: Refund):
        with self.tx() as c:
            c.execute(
                "INSERT INTO refunds (id, order_id, status, reason, created_at, settled_at)"
                " VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(id) DO UPDATE SET status=excluded.status, settled_at=excluded.settled_at",
                (refund.id, refund.order_id, refund.status, refund.reason,
                 iso(refund.created_at), iso(refund.settled_at)),
            )
            c.execute("DELETE FROM refund_lines WHERE refund_id = ?", (refund.id,))
            for l in refund.lines:
                c.execute(
                    "INSERT INTO refund_lines (refund_id, sku, qty, amount, currency) VALUES (?,?,?,?,?)",
                    (refund.id, l.sku, l.qty, l.amount.minor, l.amount.currency.code),
                )
        return refund

    def load_refund(self, refund_id: str) -> Refund:
        row = self.conn.execute("SELECT * FROM refunds WHERE id = ?", (refund_id,)).fetchone()
        if row is None:
            raise NotFound(f"退款不存在: {refund_id}")
        lines = [
            RefundLine(sku=r["sku"], qty=r["qty"], amount=Money(r["amount"], currency(r["currency"])))
            for r in self.conn.execute("SELECT * FROM refund_lines WHERE refund_id = ? ORDER BY sku", (refund_id,))
        ]
        return Refund(id=row["id"], order_id=row["order_id"], lines=lines, reason=row["reason"] or "",
                      status=row["status"], created_at=parse_iso(row["created_at"]),
                      settled_at=parse_iso(row["settled_at"]))

    def refunds_for(self, order_id: str) -> list:
        rows = self.conn.execute("SELECT id FROM refunds WHERE order_id = ? ORDER BY created_at", (order_id,))
        return [self.load_refund(r["id"]) for r in rows]

    # ---------- misc ----------

    def export_state(self) -> dict:
        """A snapshot for tests and debugging."""
        return {
            "orders": self.conn.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"],
            "lines": self.conn.execute("SELECT COUNT(*) AS n FROM order_lines").fetchone()["n"],
            "refunds": self.conn.execute("SELECT COUNT(*) AS n FROM refunds").fetchone()["n"],
            "ledger": self.conn.execute("SELECT COUNT(*) AS n FROM ledger").fetchone()["n"],
        }

    def dump(self, table: str) -> list:
        if table not in ("orders", "order_lines", "payments", "ledger", "refunds"):
            raise ValueError(f"不能导出的表: {table}")
        return [json.loads(json.dumps(dict(r))) for r in self.conn.execute(f"SELECT * FROM {table}")]


def _dec(text):
    from decimal import Decimal

    return Decimal(str(text or "0"))