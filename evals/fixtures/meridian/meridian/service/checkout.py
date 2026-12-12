"""Placing and paying for orders.

One checkout does it all: price, reserve stock, persist, write the ledger. No step may leave
half a state behind. Stock and the database are not in one transaction, so the order is: reserve
"""

import datetime as dt
from decimal import Decimal

from ..errors import ValidationError, Conflict, NotFound, DuplicateRequest
from ..inventory import Inventory
from ..model import Order, OrderLine, Payment, OrderStatus, LedgerEntry, SKU
from ..money import Money
from ..pricing import Pricer, Quote
from ..clock import BusinessClock
from ..infra.ids import new_id


def aggregate(lines) -> dict:
    """Merge the lines of one SKU into a single quantity. Must happen before reserving."""
    wanted = {}
    for line in lines:
        wanted[line.sku] = wanted.get(line.sku, 0) + line.qty
    return wanted


class Checkout:
    def __init__(self, repo, inventory: Inventory, pricer: Pricer = None, clock: BusinessClock = None):
        self.repo = repo
        self.inventory = inventory
        self.pricer = pricer or Pricer()
        self.clock = clock or BusinessClock()

    # ---------- creating ----------

    def make_order(self, customer: str, lines, warehouse=None, note: str = "", when=None) -> Order:
        if not customer:
            raise ValidationError("缺少客户")
        order = Order(
            id=new_id("ord"),
            warehouse=warehouse or self._default_warehouse(),
            customer=customer,
            lines=list(lines),
            note=note,
            created_at=when or dt.datetime.now(dt.timezone.utc),
        )
        return order.validate()

    def _default_warehouse(self):
        from ..model import Warehouse

        return Warehouse(code="WH-MAIN", name="main")

    # ---------- placing ----------

    def place(self, order: Order, idempotency_key: str = "") -> Order:
        """Reserve stock + persist. A repeated idempotency_key returns the existing order."""
        if idempotency_key:
            existing = self.repo.find_by_idempotency(idempotency_key)
            if existing is not None:
                return existing

        order.idempotency_key = idempotency_key
        quote = self.pricer.quote(order)
        order.lines = quote.lines

        wanted = aggregate(order.lines)
        self.inventory.reserve(wanted)          # any InsufficientStock fails the whole thing
        try:
            order.transition(OrderStatus.PLACED)
            self.repo.save_order(order)
        except Exception:
            self.inventory.release(wanted)
            raise
        return order

    def pay(self, order: Order, amount: Money, method: str = "card", when=None) -> Payment:
        """Record a payment. Overpayment is not rejected; it is settled back later."""
        if order.status in (OrderStatus.CANCELLED, OrderStatus.RETURNED):
            raise Conflict(f"订单 {order.id} 已 {order.status},不能支付", order=order.id)
        if amount <= Money.zero(amount.currency):
            raise ValidationError("支付金额必须为正")
        when = when or dt.datetime.now(dt.timezone.utc)
        payment = Payment(id=new_id("pay"), amount=amount, method=method, created_at=when)
        order.payments.append(payment)
        self.repo.save_payment(order.id, payment)
        self.repo.append_ledger(LedgerEntry(
            id=new_id("led"), order_id=order.id, kind="charge", amount=amount, at=when, memo=method,
        ))
        if order.status == OrderStatus.PLACED and order.paid() >= order.total():
            order.transition(OrderStatus.PAID)
            order.touch()
            self.repo.save_order(order)
        return payment

    def confirm_and_pay(self, order: Order, method: str = "card", idempotency_key: str = "") -> Order:
        """Place and pay in full in one step, for the checkout desk."""
        self.place(order, idempotency_key=idempotency_key)
        self.pay(order, order.total(), method=method)
        return order

    # ---------- afterwards ----------

    def start_picking(self, order: Order) -> Order:
        order.transition(OrderStatus.PICKING)
        return self.repo.save_order(order)

    def ship(self, order: Order) -> Order:
        order.transition(OrderStatus.SHIPPED)
        wanted = aggregate(order.lines)
        self.inventory.commit(wanted)
        return self.repo.save_order(order)

    def complete(self, order: Order) -> Order:
        order.transition(OrderStatus.COMPLETED)
        return self.repo.save_order(order)

    def cancel(self, order: Order, reason: str = "") -> Order:
        """Cancel: release the reservation. A shipped order cannot be cancelled, only returned."""
        if order.status == OrderStatus.SHIPPED:
            raise Conflict(f"订单 {order.id} 已发货,请走退货", order=order.id)
        was_placed = order.status in (OrderStatus.PLACED, OrderStatus.PAID, OrderStatus.PICKING)
        order.transition(OrderStatus.CANCELLED)
        order.note = (order.note + " | cancel: " + reason).strip(" |")
        if was_placed:
            self.inventory.release(aggregate(order.lines))
        return self.repo.save_order(order)

    # ---------- queries ----------

    def get(self, order_id: str) -> Order:
        return self.repo.load_order(order_id)

    def quote_for(self, order: Order) -> Quote:
        return self.pricer.quote(order)

    def history(self, order_id: str) -> list:
        return self.repo.ledger_for(order_id)

    def rebuild(self, order: Order) -> Order:
        """Reprice from the catalog, for recalculation after a price change."""
        prices = {}
        for line in order.lines:
            sku = self.catalog.get(line.sku) if hasattr(self, "catalog") else None
            if sku:
                prices[line.sku] = sku.price
        pricer = Pricer(self.pricer.discounts, self.pricer.rounding, prices)
        quote = pricer.quote(order)
        order.lines = quote.lines
        return order.touch()

    def attach_catalog(self, catalog: dict):
        self.catalog = catalog
        return self