"""A shop with one source product and two customers, served by the API on the loopback origin."""

from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from unittest import TestCase

from fastapi.testclient import TestClient

from app.services.payments.sepay_orders import BankOrders
from app.services.shop import ShopStore
from app.services.supplier import SupplierCatalog, SupplierProduct

from goku_admin.api import create_app
from goku_admin.api.context import Site
from goku_admin.auth import AdminAuth, password_hash
from goku_admin.tenants import TenantBots

ORIGIN = "http://127.0.0.1:4194"


class ShopTestCase(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = ShopStore(self.root / "shop.sqlite3")
        self.addCleanup(self.store.close)
        self.orders = BankOrders(self.store)
        self.product = SupplierProduct("gpt1", "Gói GPT", "account", "40000", "VND", 3, "")
        self.catalog = SupplierCatalog(self.root / "canboso.sqlite3")
        self.addCleanup(self.catalog.close)
        self.catalog.save([self.product])
        self.store.remember_customer({"id": 200, "first_name": "Nguyễn An", "username": "nguyen_an"})
        self.store.remember_customer({"id": 199, "first_name": "Khách thử", "username": "khach_thu"})
        self.registry = TenantBots(self.root / "tenants")
        self.registry.add_account("owner", password_hash("owner-password"))
        self.site = Site(auth=AdminAuth("fixture", password_hash("fixture-password"), self.registry),
                         tenants=self.registry, database=self.root / "shop.sqlite3", shop_owner="owner",
                         bot_username="ExampleShopBot")
        self.client = self.new_client()
        self.login("owner", "owner-password")

    def new_client(self, **options):
        client = TestClient(create_app(self.site), base_url=ORIGIN, headers={"Origin": ORIGIN}, **options)
        self.addCleanup(client.close)
        return client

    def login(self, username, password, expected=200, client=None):
        response = (client or self.client).post("/api/login", json={"username": username, "password": password})
        self.assertEqual(response.status_code, expected, response.text)
        return response

    def call(self, method, path, body=None, expected=200, client=None):
        response = (client or self.client).request(method, path, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json() if response.headers.get("content-type", "").startswith("application/json") else response

    def get(self, path, expected=200, client=None, params=None):
        return self.call("GET", path + ("?" + urlencode(params) if params else ""), expected=expected, client=client)

    def post(self, path, body=None, expected=200, client=None):
        return self.call("POST", path, {} if body is None else body, expected, client)

    def paid_order(self, buyer=200):
        order = self.orders.create(buyer, self.product)
        self.orders.record_transfer(order["code"], (f"paid-{order['code']}", 40_000, order["created"]))
        return order
