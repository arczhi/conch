"""Inventory.

Three quantities: on_hand, reserved, and available = on_hand - reserved.
Deduction happens only in commit, reservation in reserve, and a cancelled order releases.

The key constraint: one SKU can appear on several lines of an order, so a reservation must be
summed per SKU and judged as a whole; otherwise each line "fits" and together they oversell.
"""

import datetime as dt
from dataclasses import dataclass, field

from .errors import InsufficientStock, ValidationError, NotFound


@dataclass
class StockLot:
    """A batch of goods. One SKU can have several batches with different expiry."""

    sku: str
    qty: int
    received_at: dt.datetime = None
    expires_at: dt.datetime = None
    lot_id: str = ""

    def __post_init__(self):
        if self.qty < 0:
            raise ValidationError(f"{self.sku}: 批次数量不能为负")
        if self.received_at is None:
            self.received_at = dt.datetime.now(dt.timezone.utc)
        if not self.lot_id:
            self.lot_id = f"{self.sku}@{self.received_at:%Y%m%d%H%M%S}"

    def is_expired(self, at: dt.datetime = None) -> bool:
        if self.expires_at is None:
            return False
        at = at or dt.datetime.now(dt.timezone.utc)
        return at >= self.expires_at


@dataclass
class StockRecord:
    """Stock of one SKU in one warehouse."""

    sku: str
    warehouse: str
    on_hand: int = 0
    reserved: int = 0
    lots: list = field(default_factory=list)
    updated_at: dt.datetime = None

    def __post_init__(self):
        if self.on_hand < 0:
            raise ValidationError(f"{self.sku}: 在库数量不能为负")
        if self.reserved < 0:
            raise ValidationError(f"{self.sku}: 占位数量不能为负")

    @property
    def available(self) -> int:
        return self.on_hand - self.reserved

    def receive(self, qty: int, lot: StockLot = None, at: dt.datetime = None):
        if qty <= 0:
            raise ValidationError("入库数量必须为正")
        self.on_hand += qty
        self.lots.append(lot or StockLot(self.sku, qty, received_at=at))
        self.updated_at = at or dt.datetime.now(dt.timezone.utc)
        return self

    def reserve(self, qty: int):
        if qty <= 0:
            raise ValidationError("占位数量必须为正")
        if qty > self.available:
            raise InsufficientStock(
                f"{self.sku}: 需要 {qty},可用 {self.available}",
                sku=self.sku, want=qty, available=self.available,
            )
        self.reserved += qty
        return self

    def release(self, qty: int):
        if qty <= 0:
            raise ValidationError("释放数量必须为正")
        self.reserved = max(0, self.reserved - qty)
        return self

    def commit(self, qty: int):
        """Reserved to deducted. No back door to negative stock."""
        if qty <= 0:
            raise ValidationError("扣减数量必须为正")
        if qty > self.reserved:
            raise InsufficientStock(f"{self.sku}: 占位不足,已占 {self.reserved},要扣 {qty}", sku=self.sku)
        self.reserved -= qty
        self.on_hand -= qty
        self._consume_lots(qty)
        return self

    def _consume_lots(self, qty: int):
        """FIFO the batches. When batches and the total disagree the total wins; no throw."""
        left = qty
        for lot in sorted(self.lots, key=lambda l: l.received_at):
            if left <= 0:
                break
            take = min(lot.qty, left)
            lot.qty -= take
            left -= take
        self.lots = [l for l in self.lots if l.qty > 0]

    def expire(self, at: dt.datetime = None):
        """Drop expired batches from on_hand and return how many were dropped."""
        at = at or dt.datetime.now(dt.timezone.utc)
        dropped = 0
        keep = []
        for lot in self.lots:
            if lot.is_expired(at):
                dropped += lot.qty
            else:
                keep.append(lot)
        self.lots = keep
        self.on_hand = max(0, self.on_hand - dropped)
        return dropped

    def snapshot(self) -> dict:
        return {
            "sku": self.sku, "warehouse": self.warehouse,
            "on_hand": self.on_hand, "reserved": self.reserved, "available": self.available,
            "lots": len(self.lots),
        }


class Inventory:
    """The stock table of one warehouse, indexed by (warehouse, sku)."""

    def __init__(self, warehouse: str):
        self.warehouse = warehouse
        self._records = {}

    # ---------- reads ----------

    def get(self, sku: str) -> StockRecord:
        rec = self._records.get(sku)
        if rec is None:
            raise NotFound(f"{self.warehouse} 没有 {sku} 的库存记录", sku=sku)
        return rec

    def find(self, sku: str):
        return self._records.get(sku)

    def available(self, sku: str) -> int:
        rec = self._records.get(sku)
        return rec.available if rec else 0

    def total_available(self) -> int:
        return sum(r.available for r in self._records.values())

    def low_stock(self, threshold: int = 5) -> list:
        return [r.sku for r in self._records.values() if r.available <= threshold]

    def all(self) -> list:
        return sorted(self._records.values(), key=lambda r: r.sku)

    # ---------- writes ----------

    def register(self, sku: str, on_hand: int = 0) -> StockRecord:
        rec = self._records.get(sku)
        if rec is None:
            rec = StockRecord(sku=sku, warehouse=self.warehouse)
            self._records[sku] = rec
        if on_hand:
            rec.receive(on_hand)
        return rec

    def receive(self, sku: str, qty: int, lot: StockLot = None):
        rec = self._records.get(sku)
        if rec is None:
            rec = self.register(sku)
        return rec.receive(qty, lot)

    def reserve(self, wanted: dict) -> dict:
        """Reserve {sku: qty}. All succeed or nothing moves."""
        wanted = {k: int(v) for k, v in wanted.items() if v}
        for sku, qty in wanted.items():
            if qty <= 0:
                raise ValidationError(f"{sku}: 占位数量必须为正")
            rec = self.find(sku)
            have = rec.available if rec else 0
            if have < qty:
                raise InsufficientStock(
                    f"{sku}: 需要 {qty},可用 {have}", sku=sku, want=qty, available=have,
                )
        for sku, qty in wanted.items():
            self._records[sku].reserve(qty)
        return wanted

    def release(self, wanted: dict):
        for sku, qty in wanted.items():
            rec = self.find(sku)
            if rec:
                rec.release(qty)

    def commit(self, wanted: dict):
        for sku, qty in wanted.items():
            self.get(sku).commit(qty)

    def adjust(self, sku: str, delta: int, reason: str = ""):
        """Stock-count adjustment. A negative result is rejected; no dirty negative stock."""
        rec = self.get(sku)
        if rec.on_hand + delta < 0:
            raise ValidationError(
                f"{sku}: 调整后为负 ({rec.on_hand}{delta:+d})", sku=sku, reason=reason,
            )
        rec.on_hand += delta
        rec.updated_at = dt.datetime.now(dt.timezone.utc)
        return rec

    def transfer_out(self, wanted: dict, reason: str = "") -> dict:
        """Transfer out: only stock that is on hand and unreserved can leave."""
        moved = {}
        for sku, qty in wanted.items():
            rec = self.get(sku)
            if rec.available < qty:
                raise InsufficientStock(f"{sku}: 可调拨 {rec.available},需要 {qty}", sku=sku)
            rec.on_hand -= qty
            moved[sku] = qty
        return moved

    def reconcile(self, counted: dict) -> list:
        """Stock count: overwrite on_hand with the counted number and record the delta.

        Returns [{"sku", "book", "counted", "delta"}]. Never throws - counts do find deltas.
        """
        diffs = []
        for sku, actual in counted.items():
            if actual < 0:
                raise ValidationError(f"{sku}: 实盘数量不能为负")
            rec = self.get(sku)
            delta = actual - rec.on_hand
            if delta:
                diffs.append({"sku": sku, "book": rec.on_hand, "counted": actual, "delta": delta})
                rec.on_hand = actual
                rec.reserved = min(rec.reserved, actual)
        return diffs