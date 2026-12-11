from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode

import admin_web
from sepay import Sepay
from sepay_orders import BankOrders
from shop_store import ShopStore
from supplier import Fulfillment, SupplierCatalog, SupplierProduct


class AdminWebTests(TestCase):
    def test_shared_catalog_orders_wallet_and_withdrawals(self):
        with TemporaryDirectory() as directory, closing(ShopStore(Path(directory) / "shop.sqlite3")) as store:
            orders = BankOrders(store)
            product = SupplierProduct("gpt1", "Gói GPT", "account", "40000", "VND", 3, "")
            with closing(SupplierCatalog(Path(directory) / "canboso.sqlite3")) as catalog:
                catalog.save([product])
            store.remember_customer({"id": 200, "first_name": "Nguyễn An", "username": "nguyen_an"})
            deposit = orders.create_topup(200, 100_000)
            orders.record_topup(deposit["code"], ("fixture-admin", 100_000, deposit["created"]))
            _, withdrawal = orders.request_withdrawal(200, 93, 20_000, "VietinBank", "00123456789", "NGUYEN AN")
            order = orders.create(200, product)
            orders.record_transfer(order["code"], ("fixture-order", 40_000, order["created"]))
            orders.finish(orders.next_job(), Fulfillment("fulfilled", "demo<account>", "DEMO123"))
            orders.notified(order["code"], True)
            underpaid = orders.create(201, product)
            orders.record_transfer(underpaid["code"], ("fixture-underpaid", 1_000, underpaid["created"]))

            with ThreadingHTTPServer(("127.0.0.1", 0), admin_web.Handler) as server:
                server.database = Path(directory) / "shop.sqlite3"
                server.sepay = Sepay("", "")
                origin = f"http://127.0.0.1:{server.server_port}"
                worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
                worker.start()
                try:
                    with patch.multiple(admin_web, PORT=server.server_port, ORIGIN=origin):
                        def request(path, data=None, valid=True):
                            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=3)) as client:
                                form = None if data is None else data | {"csrf": admin_web.FORM_TOKEN if valid else ""}
                                body = None if form is None else urlencode(form)
                                client.request("GET" if body is None else "POST", path, body, {
                                    "Origin": origin, "Content-Type": "application/x-www-form-urlencoded",
                                })
                                response = client.getresponse()
                                return response.status, response.read().decode()

                        path = "/withdrawals/" + withdrawal["code"]
                        self.assertIn("Gói GPT", request("/")[1])
                        self.assertIn("Chưa kết nối SePay.", request("/sepay")[1])
                        self.assertIn("@nguyen_an", request("/wallet?q=%40nguyen_an")[1])
                        self.assertIn("@nguyen_an", request("/orders?buyer=200")[1])
                        self.assertNotIn("demo&lt;account&gt;", request("/orders")[1])
                        self.assertIn("demo&lt;account&gt;", request("/orders/" + order["code"])[1])
                        self.assertIn("1.000 ₫", request("/orders/" + underpaid["code"])[1])
                        self.assertNotIn("00123456789", request("/withdrawals")[1])
                        self.assertIn("00123456789", request(path)[1])
                        self.assertEqual(request(path, {"action": "processing"}, valid=False)[0], 403)
                        self.assertEqual(request(path, {"action": "paid", "reference": "DEBIT42"})[0], 409)
                        self.assertEqual(request(path, {"action": "processing"})[0], 303)
                        self.assertEqual(request(path, {"action": "rejected"})[0], 409)
                        self.assertEqual(request(path, {"action": "paid", "reference": "DEBIT42"})[0], 303)
                        self.assertEqual(request(path, {"action": "paid", "reference": "DEBIT42"})[0], 409)
                        _, second = orders.request_withdrawal(200, 94, 10_000, "VietinBank", "00123456789", "NGUYEN AN")
                        path = "/withdrawals/" + second["code"]
                        self.assertEqual(request(path, {"action": "processing"})[0], 303)
                        self.assertEqual(request(path, {"action": "paid", "reference": "debit42"})[0], 400)
                        self.assertEqual(request(path, {"action": "rejected", "not_sent": "1"})[0], 303)
                        self.assertEqual(request(path, {"action": "rejected", "not_sent": "1"})[0], 409)
                        self.assertEqual(orders.balance(200), 80_000)
                finally:
                    server.shutdown()
                    worker.join()
