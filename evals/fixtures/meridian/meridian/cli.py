"""Command-line entry point.

    python3 -m meridian.cli seed
    python3 -m meridian.cli order --customer 张三 --sku FH-0007 --qty 2 --price 19.90
    python3 -m meridian.cli report daily --day 2026-12-12
    python3 -m meridian.cli import --file store.csv --customer 门店A
"""

import argparse
import json
import sys

from .app import App
from .clock import parse_day
from .errors import MeridianError
from .model import OrderLine, OrderStatus
from .money import Money


def build_app(args) -> App:
    return App(path=args.db, verbose=args.verbose)


def cmd_seed(args):
    app = build_app(args)
    app.seed()
    print(json.dumps({r.sku: r.available for r in app.inventory.all()}, ensure_ascii=False))
    return 0


def cmd_order(args):
    app = build_app(args)
    order = app.orders.make_order(
        customer=args.customer,
        lines=[OrderLine(sku=args.sku, qty=args.qty, unit_price=Money.of(args.price))],
        warehouse=app.warehouse(args.warehouse),
    )
    app.orders.place(order, idempotency_key=args.idem or "")
    if args.pay:
        app.orders.pay(order, order.total(), method="cli")
    print(json.dumps(order.summary(), ensure_ascii=False))
    print(json.dumps(app.orders.quote_for(order).to_dict(), ensure_ascii=False))
    return 0


def cmd_report(args):
    app = build_app(args)
    day = parse_day(args.day)
    if args.what == "daily":
        print(json.dumps(app.reporter.daily(day).to_dict(), ensure_ascii=False, indent=2))
        print(json.dumps(app.reporter.daily_net(day), ensure_ascii=False, indent=2))
    elif args.what == "sku":
        print(json.dumps(app.reporter.by_sku(day), ensure_ascii=False, indent=2))
    elif args.what == "hour":
        print(json.dumps([r for r in app.reporter.by_hour(day) if r["orders"]], ensure_ascii=False, indent=2))
    elif args.what == "reconcile":
        print(json.dumps(app.reporter.reconcile_ledger(day), ensure_ascii=False, indent=2))
    else:
        raise SystemExit(f"未知报表: {args.what}")
    return 0


def cmd_import(args):
    app = build_app(args)
    with open(args.file, encoding="utf-8-sig") as fh:
        text = fh.read()
    lines = app.importer.parse_lines(text)
    order = app.orders.make_order(customer=args.customer, lines=lines,
                                  warehouse=app.warehouse(args.warehouse))
    app.orders.place(order, idempotency_key=args.idem or "")
    print(json.dumps(order.summary(), ensure_ascii=False))
    return 0


def cmd_export(args):
    app = build_app(args)
    day = parse_day(args.day)
    orders = app.reporter.orders_of_day(day)
    content = app.exporter.orders(orders)
    app.exporter.write_file(args.out, content)
    print(f"{len(orders)} orders -> {args.out}")
    return 0


def cmd_demo(args):
    """Run the whole chain with one command, for smoke tests."""
    app = App(verbose=args.verbose)
    app.seed()
    order = app.orders.make_order(
        customer="测试客户",
        lines=[OrderLine(sku="FH-0007", qty=3, unit_price=Money.of("19.90"), tax_rate=__import__("decimal").Decimal("0.13"))],
    )
    app.orders.place(order)
    app.orders.pay(order, order.total())
    app.orders.start_picking(order)
    app.orders.ship(order)
    app.orders.complete(order)
    refund = app.refunds.request(order, {"FH-0007": 1}, reason="size")
    app.refunds.approve(refund.id)
    app.refunds.settle(refund.id, restock=True)
    day = app.clock.business_date(order.created_at)
    print(json.dumps({
        "order": order.summary(),
        "refund": {"id": refund.id, "total": str(refund.total())},
        "daily": app.reporter.daily(day).to_dict(),
        "reconcile": app.reporter.reconcile_ledger(day),
    }, ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="meridian")
    p.add_argument("--db", default=":memory:")
    p.add_argument("--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("seed")
    s.set_defaults(func=cmd_seed)

    s = sub.add_parser("order")
    s.add_argument("--customer", required=True)
    s.add_argument("--sku", required=True)
    s.add_argument("--qty", type=int, default=1)
    s.add_argument("--price", default="0")
    s.add_argument("--warehouse", default="WH-MAIN")
    s.add_argument("--idem", default="")
    s.add_argument("--pay", action="store_true")
    s.set_defaults(func=cmd_order)

    s = sub.add_parser("report")
    s.add_argument("what", choices=["daily", "sku", "hour", "reconcile"])
    s.add_argument("--day", required=True)
    s.set_defaults(func=cmd_report)

    s = sub.add_parser("import")
    s.add_argument("--file", required=True)
    s.add_argument("--customer", default="门店补录")
    s.add_argument("--warehouse", default="WH-MAIN")
    s.add_argument("--idem", default="")
    s.set_defaults(func=cmd_import)

    s = sub.add_parser("export")
    s.add_argument("--day", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("demo")
    s.set_defaults(func=cmd_demo)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except MeridianError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())