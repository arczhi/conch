"""Refunds.

Rules:
- What you refund cannot exceed what was bought minus what was already refunded, across refunds.
- Refund amounts come from the discounted line amount plus tax, not the current SKU price (which
- On settlement: update the paid amount, write a negative ledger entry, put the goods back (opt).

The ceiling is what was actually collected. An overpayment is not refundable - it is change.
"""

import datetime as dt

from ..errors import ValidationError, ExceededRefund, NotFound, Conflict
from ..model import Refund, RefundLine, OrderStatus, LedgerEntry
from ..money import Money, allocate
from ..infra.ids import new_id


class RefundService:
    def __init__(self, repo, inventory=None):
        self.repo = repo
        self.inventory = inventory

    # ---------- refundable amount ----------

    def refunded_qty(self, order_id: str, sku: str = None) -> dict:
        """How many of this order were already refunded, summed per SKU (rejected ones excluded)."""
        out = {}
        for r in self.repo.refunds_for(order_id):
            if r.status == "rejected":
                continue
            for l in r.lines:
                out[l.sku] = out.get(l.sku, 0) + l.qty
        if sku is not None:
            return {sku: out.get(sku, 0)}
        return out

    def refundable_lines(self, order: Order) -> dict:
        bought = {}
        for line in order.lines:
            bought[line.sku] = bought.get(line.sku, 0) + line.qty
        already = self.refunded_qty(order.id)
        return {sku: qty - already.get(sku, 0) for sku, qty in bought.items()}

    def unit_refund_amount(self, order: Order, sku: str) -> Money:
        """How much each unit refunds: line (discounted + tax) / qty, rounded to the cent.

        Per line, not per order; otherwise a one-unit refund on a multi-line order lands elsewhere.
        """
        total = Money.zero(order.currency)
        count = 0
        for line in order.lines:
            if line.sku != sku:
                continue
            total = total + line.total()
            count += line.qty
        if count == 0:
            raise NotFound(f"订单 {order.id} 没有 {sku}", sku=sku)
        return total / count

    # ---------- creating ----------

    def request(self, order: Order, wanted: dict, reason: str = "", when=None) -> Refund:
        """wanted: {sku: qty}。"""
        if order.status not in (OrderStatus.PAID, OrderStatus.PICKING,
                                OrderStatus.SHIPPED, OrderStatus.COMPLETED):
            raise Conflict(f"订单 {order.id} 状态 {order.status},不能退款", order=order.id)
        if not wanted:
            raise ValidationError("退款明细为空")

        limits = self.refundable_lines(order)
        lines = []
        for sku, qty in wanted.items():
            if qty <= 0:
                raise ValidationError(f"{sku}: 退款数量必须为正")
            left = limits.get(sku, 0)
            if qty > left:
                raise ExceededRefund(
                    f"{sku}: 最多可退 {left},要求退 {qty}", sku=sku, left=left, want=qty,
                )
            lines.append(RefundLine(sku=sku, qty=qty, amount=Money(self.unit_refund_amount(order, sku).minor * qty,
                                                                   order.currency)))

        refund = Refund(id=new_id("rfd"), order_id=order.id, lines=lines, reason=reason,
                        created_at=when or dt.datetime.now(dt.timezone.utc))
        cap = order.refundable()
        if refund.total() > cap:
            raise ExceededRefund(f"退款 {refund.total()} 超过可退 {cap}", order=order.id)
        return self.repo.save_refund(refund)

    def approve(self, refund_id: str) -> Refund:
        refund = self.repo.load_refund(refund_id)
        refund.approve()
        return self.repo.save_refund(refund)

    def reject(self, refund_id: str, reason: str = "") -> Refund:
        refund = self.repo.load_refund(refund_id)
        if refund.status != "pending":
            raise Conflict(f"退款 {refund.id} 状态 {refund.status},不能拒绝")
        refund.status = "rejected"
        refund.reason = (refund.reason + " | rejected: " + reason).strip(" |")
        return self.repo.save_refund(refund)

    # ---------- settlement ----------

    def settle(self, refund_id: str, restock: bool = False, when=None) -> Refund:
        when = when or dt.datetime.now(dt.timezone.utc)
        refund = self.repo.load_refund(refund_id)
        refund.settle(when)
        order = self.repo.load_order(refund.order_id)

        # pay the refunds out in payment order, then persist, so refunded <= collected always holds
        left = refund.total()
        for payment in order.payments:
            if left.is_zero():
                break
            room = payment.refundable()
            if room.is_zero():
                continue
            take = room if room <= left else left
            payment.refunded = payment.refunded + take
            left = left - take
            self.repo.save_payment(order.id, payment)
        if left > Money.zero(refund.currency):
            raise ExceededRefund(f"支付单余额不足,还差 {left}", order=order.id)

        self.repo.save_refund(refund)
        self.repo.append_ledger(LedgerEntry(
            id=new_id("led"), order_id=order.id, kind="refund", amount=refund.total(),
            at=when, memo=f"refund {refund.id}",
        ))

        if restock and self.inventory is not None:
            for l in refund.lines:
                rec = self.inventory.find(l.sku)
                if rec is not None:
                    rec.receive(l.qty)

        return refund

    # ---------- for reports ----------

    def pending(self) -> list:
        rows = self.repo.conn.execute(
            "SELECT id FROM refunds WHERE status = 'pending' ORDER BY created_at"
        )
        return [self.repo.load_refund(r["id"]) for r in rows]

    def settled_total(self, order_id: str) -> Money:
        total = None
        for r in self.repo.refunds_for(order_id):
            if r.status != "settled":
                continue
            total = r.total() if total is None else total + r.total()
        if total is None:
            order = self.repo.load_order(order_id)
            return Money.zero(order.currency)
        return total