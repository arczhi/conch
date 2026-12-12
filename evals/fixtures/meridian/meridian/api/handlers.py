"""HTTP handlers.

Every handler does three things: read params, call a service, build the response. No business
"""

import datetime as dt

from ..errors import NotFound, ValidationError, Conflict
from ..model import OrderStatus
from ..money import Money
from ..clock import parse_day
from .router import Router, Response
from .schemas import OrderInput, RefundInput, StockAdjustInput, ReportQuery, need, opt, to_money, to_int


def build_router(ctx) -> Router:
    """Bind the services from the context onto the routes."""

    router = Router(logger=ctx.log)

    # ---------- orders ----------

    def create_order(req, **_):
        data = OrderInput(req.json())
        order = ctx.orders.make_order(
            customer=data.customer,
            lines=data.lines,
            warehouse=ctx.warehouse(data.warehouse),
            note=data.note,
        )
        ctx.orders.place(order, idempotency_key=data.idempotency_key)
        return {"order": order.summary()}, 201

    def get_order(req, order_id):
        order = ctx.orders.get(order_id)
        return {"order": order.summary(), "total": str(order.total())}

    def list_orders(req, **_):
        status = req.query.get("status") or None
        if status and status not in OrderStatus.ALL:
            raise ValidationError(f"未知状态 {status}")
        page = to_int(req.query.get("page", 1), "page")
        size = to_int(req.query.get("size", 20), "size")
        if page < 1:
            raise ValidationError("page 从 1 开始")
        if not 1 <= size <= 200:
            raise ValidationError("size 必须在 1~200")
        rows = ctx.repo.list_orders(status=status, warehouse=req.query.get("warehouse") or None,
                                    limit=size, offset=(page - 1) * size)
        return {
            "page": page, "size": size,
            "total": ctx.repo.count_orders(status=status, warehouse=req.query.get("warehouse") or None),
            "orders": [o.summary() for o in rows],
        }

    def pay_order(req, order_id):
        body = req.json()
        code = opt(body, "currency", "CNY")
        amount = to_money(need(body, "amount"), code)
        order = ctx.orders.get(order_id)
        payment = ctx.orders.pay(order, amount, method=opt(body, "method", "card"))
        return {"payment": payment.id, "status": order.status, "paid": str(order.paid())}

    def cancel_order(req, order_id):
        body = req.json()
        order = ctx.orders.cancel(ctx.orders.get(order_id), reason=opt(body, "reason", ""))
        return {"order": order.summary()}

    def pick_order(req, order_id):
        order = ctx.orders.start_picking(ctx.orders.get(order_id))
        return {"order": order.summary()}

    def ship_order(req, order_id):
        order = ctx.orders.ship(ctx.orders.get(order_id))
        return {"order": order.summary()}

    def complete_order(req, order_id):
        order = ctx.orders.complete(ctx.orders.get(order_id))
        return {"order": order.summary()}

    def quote_order(req, order_id):
        order = ctx.orders.get(order_id)
        return ctx.orders.quote_for(order).to_dict()

    def order_history(req, order_id):
        return {"entries": [
            {"id": e.id, "kind": e.kind, "amount": str(e.amount), "at": e.at.isoformat()}
            for e in ctx.orders.history(order_id)
        ]}

    # ---------- refunds ----------

    def request_refund(req, order_id):
        data = RefundInput(req.json())
        order = ctx.orders.get(order_id)
        refund = ctx.refunds.request(order, data.lines, reason=data.reason)
        return {"refund": {"id": refund.id, "status": refund.status, "total": str(refund.total())}}, 201

    def approve_refund(req, refund_id):
        refund = ctx.refunds.approve(refund_id)
        return {"refund": {"id": refund.id, "status": refund.status}}

    def settle_refund(req, refund_id):
        body = req.json()
        refund = ctx.refunds.settle(refund_id, restock=bool(body.get("restock", False)))
        return {"refund": {"id": refund.id, "status": refund.status, "total": str(refund.total())}}

    def reject_refund(req, refund_id):
        body = req.json()
        refund = ctx.refunds.reject(refund_id, reason=opt(body, "reason", ""))
        return {"refund": {"id": refund.id, "status": refund.status}}

    def get_refund(req, refund_id):
        refund = ctx.repo.load_refund(refund_id)
        return {"refund": {
            "id": refund.id, "order": refund.order_id, "status": refund.status,
            "total": str(refund.total()), "lines": [{"sku": l.sku, "qty": l.qty, "amount": str(l.amount)}
                                                    for l in refund.lines],
        }}

    # ---------- inventory ----------

    def stock_of(req, sku):
        rec = ctx.inventory.get(sku)
        return {"stock": rec.snapshot()}

    def receive_stock(req, sku):
        body = req.json()
        qty = need(body, "qty", int)
        if qty <= 0:
            raise ValidationError("入库数量必须为正")
        rec = ctx.inventory.receive(sku, qty)
        return {"stock": rec.snapshot()}

    def adjust_stock(req, **_):
        data = StockAdjustInput(req.json())
        rec = ctx.inventory.adjust(data.sku, data.delta, data.reason)
        return {"stock": rec.snapshot()}

    def list_stock(req, **_):
        rows = ctx.inventory.all()
        if req.query.get("low"):
            limit = to_int(req.query.get("low"), "low")
            rows = [r for r in rows if r.available <= limit]
        return {"items": [r.snapshot() for r in rows]}

    def reconcile_stock(req, **_):
        body = req.json()
        counted = need(body, "counted", dict)
        diffs = ctx.inventory.reconcile({k: to_int(v, k) for k, v in counted.items()})
        return {"diffs": diffs, "count": len(diffs)}

    def transfer_stock(req, **_):
        body = req.json()
        wanted = need(body, "items", dict)
        moved = ctx.inventory.transfer_out({k: to_int(v, k) for k, v in wanted.items()},
                                           reason=opt(body, "reason", ""))
        return {"moved": moved}

    # ---------- reports ----------

    def daily_report(req, **_):
        q = ReportQuery(req.query)
        day = parse_day(q.day or q.start)
        report = ctx.reporter.daily(day, q.warehouse).to_dict()
        return {"report": report, "net": ctx.reporter.daily_net(day, q.warehouse)}

    def range_report(req, **_):
        q = ReportQuery(req.query)
        start = parse_day(q.start)
        end = parse_day(q.end or q.start)
        return {"days": ctx.reporter.range_daily(start, end, q.warehouse),
                "totals": ctx.reporter.totals(start, end, q.warehouse)}

    def sku_report(req, **_):
        q = ReportQuery(req.query)
        day = parse_day(q.day or q.start)
        top = to_int(req.query.get("top", 20), "top")
        return {"by_sku": ctx.reporter.by_sku(day, q.warehouse, top=top),
                "by_category": ctx.reporter.by_category(day, q.warehouse)}

    def hour_report(req, **_):
        q = ReportQuery(req.query)
        day = parse_day(q.day or q.start)
        return {"hours": ctx.reporter.by_hour(day, q.warehouse)}

    def reconcile_report(req, **_):
        q = ReportQuery(req.query)
        day = parse_day(q.day or q.start)
        return {"reconcile": ctx.reporter.reconcile_ledger(day)}

    # ---------- import and export ----------

    def import_orders(req, **_):
        body = req.json()
        text = need(body, "csv")
        lines = ctx.importer.parse_lines(text)
        order = ctx.orders.make_order(customer=opt(body, "customer", "门店补录"), lines=lines)
        ctx.orders.place(order, idempotency_key=opt(body, "idempotency_key", ""))
        return {"order": order.summary()}, 201

    def preview_import(req, **_):
        body = req.json()
        return ctx.importer.preview(need(body, "csv"))

    def export_orders(req, **_):
        day = parse_day(req.query.get("day", dt.date.today().isoformat()))
        orders = ctx.reporter.orders_of_day(day, req.query.get("warehouse") or None)
        return Response({"csv": ctx.exporter.orders(orders)}, headers={"content-type": "text/csv"})

    def export_stock(req, **_):
        return Response({"csv": ctx.exporter.stock(ctx.inventory)}, headers={"content-type": "text/csv"})

    # ---------- health ----------

    def health(req, **_):
        return {"ok": True, "routes": len(router.routes), "stats": router.stats}

    # ---------- registration ----------

    router.post("/orders", create_order)
    router.get("/orders/:order_id", get_order)
    router.get("/orders", list_orders)
    router.post("/orders/:order_id/pay", pay_order)
    router.post("/orders/:order_id/cancel", cancel_order)
    router.post("/orders/:order_id/pick", pick_order)
    router.post("/orders/:order_id/ship", ship_order)
    router.post("/orders/:order_id/complete", complete_order)
    router.get("/orders/:order_id/quote", quote_order)
    router.get("/orders/:order_id/history", order_history)

    router.post("/orders/:order_id/refunds", request_refund)
    router.get("/refunds/:refund_id", get_refund)
    router.post("/refunds/:refund_id/approve", approve_refund)
    router.post("/refunds/:refund_id/settle", settle_refund)
    router.post("/refunds/:refund_id/reject", reject_refund)

    router.get("/stock/:sku", stock_of)
    router.post("/stock/:sku/receive", receive_stock)
    router.post("/stock/adjust", adjust_stock)
    router.get("/stock", list_stock)
    router.post("/stock/reconcile", reconcile_stock)
    router.post("/stock/transfer", transfer_stock)

    router.get("/reports/daily", daily_report)
    router.get("/reports/range", range_report)
    router.get("/reports/sku", sku_report)
    router.get("/reports/hour", hour_report)
    router.get("/reports/reconcile", reconcile_report)

    router.post("/import/orders", import_orders)
    router.post("/import/preview", preview_import)
    router.get("/export/orders", export_orders)
    router.get("/export/stock", export_stock)
    router.get("/health", health)

    return router