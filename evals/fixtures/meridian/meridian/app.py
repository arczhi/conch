"""Wires the layers together.

App is the only place that knows which service uses which repo/inventory; swapping in an
in-memory store for tests touches nothing but this file.
"""
import sys

from .clock import BusinessClock
from .inventory import Inventory
from .model import Warehouse
from .money import CNY, USD, Money
from .pricing import Pricer, Discount, DiscountKind
from .repo import Repo
from .service.checkout import Checkout
from .service.exporter import CsvExporter
from .service.importer import CsvImporter
from .service.refund import RefundService
from .service.reporting import Reporter


def default_discounts():
    """The standing discounts of a store. Real rules come from config; this is a working set."""
    return [
        Discount(code="VIP10", kind=DiscountKind.PERCENT, value="10", stackable=False, priority=10),
        Discount(code="FOOD5", kind=DiscountKind.PERCENT, value="5", categories=("food",),
                 stackable=True, priority=30),
    ]


class App:
    def __init__(self, path: str = ":memory:", verbose: bool = False, discounts=None, tz: str = "Asia/Shanghai"):
        self.verbose = verbose
        self.warehouses = {
            "WH-MAIN": Warehouse(code="WH-MAIN", name="主仓", tz=tz, currency=CNY),
            "WH-SOUTH": Warehouse(code="WH-SOUTH", name="南仓", tz=tz, currency=CNY),
        }
        self.repo = Repo(path, warehouses=self.warehouses)
        self.clock = BusinessClock(tz)
        self.inventory = Inventory("WH-MAIN")
        self.south = Inventory("WH-SOUTH")
        self.pricer = Pricer(default_discounts() if discounts is None else discounts)
        self.orders = Checkout(self.repo, self.inventory, self.pricer, self.clock)
        self.refunds = RefundService(self.repo, self.inventory)
        self.reporter = Reporter(self.repo, self.clock)
        self.exporter = CsvExporter()
        self.importer = CsvImporter()
        self._router = None

    # ---------- misc ----------

    def log(self, message: str):
        if self.verbose:
            print(f"[meridian] {message}", file=sys.stderr)

    def warehouse(self, code: str) -> Warehouse:
        wh = self.warehouses.get(code)
        if wh is None:
            from .errors import NotFound

            raise NotFound(f"没有这个仓: {code}", warehouse=code)
        return wh

    def inventory_for(self, code: str) -> Inventory:
        self.warehouse(code)
        return self.inventory if code == "WH-MAIN" else self.south

    # ---------- routing ----------

    @property
    def router(self):
        if self._router is None:
            from .api.handlers import build_router

            self._router = build_router(self)
        return self._router

    def call(self, method: str, path: str, body=None, query=None, actor: str = "system"):
        from .api.router import Request

        return self.router.handle(Request(method, path, body or {}, query or {}, actor=actor))

    # ---------- demo data ----------

    def seed(self):
        """The smallest dataset that gets the reports to produce numbers."""
        self.inventory.register("FH-0007", 40)
        self.inventory.register("FH-0102", 12)
        self.inventory.register("FOOD-0001", 200)
        self.inventory.register("ELEC-0031", 8)
        return self

    def close(self):
        self.repo.close()


def open_app(path: str = ":memory:", **kw) -> App:
    app = App(path, **kw)
    return app