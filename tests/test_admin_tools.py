from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode

from app.services.payments.sepay import Sepay
from app.services.payments.sepay_orders import BankOrders
from app.services.shop import ShopStore
from app.services.supplier import Fulfillment, SupplierCatalog, SupplierProduct

from goku_admin.auth import AdminAuth, password_hash
from goku_admin.tenants import TenantBots
from goku_admin.web import server as web

PNG = b"\x89PNG\r\n\x1a\n\r\n--fixtureboundary\n\x00\xff" + bytes(range(256)) + b"\r\n"


def multipart(fields, photo=None):
    boundary = "fixtureboundary-outer"
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
             for name, value in fields.items()]
    if photo is not None:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="a.png"\r\n'
                     "Content-Type: image/png\r\n\r\n".encode() + photo + b"\r\n")
    return b"".join(parts) + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


class AdminToolsTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.store = ShopStore(root / "shop.sqlite3")
        self.addCleanup(self.store.close)
        self.orders = BankOrders(self.store)
        self.product = SupplierProduct("gpt1", "Gói GPT", "account", "40000", "VND", 3, "")
        self.catalog = SupplierCatalog(root / "canboso.sqlite3")
        self.addCleanup(self.catalog.close)
        self.catalog.save([self.product])
        self.store.remember_customer({"id": 200, "first_name": "Nguyễn An", "username": "nguyen_an"})
        self.store.remember_customer({"id": 199, "first_name": "Khách thử", "username": "khach_thu"})
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        self.addCleanup(server.server_close)
        server.database = root / "shop.sqlite3"
        server.tenants = TenantBots(root / "tenants")
        server.tenants.add_account("owner", password_hash("owner-password"))
        server.auth = AdminAuth("fixture", password_hash("fixture-password"), server.tenants)
        server.shop_owner = "owner"
        server.bot_username, server.sepay = "ExampleShopBot", Sepay("", "")
        self.port = server.server_port
        self.origin = f"http://127.0.0.1:{self.port}"
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        ports = patch.multiple(web, PORT=self.port, ORIGIN=self.origin)
        ports.start()
        self.addCleanup(ports.stop)
        self.registry = server.tenants
        self.cookie = self.login("owner", "owner-password")

    def login(self, username, password, expected=303):
        status, headers, _ = self.request("/login", {"username": username, "password": password}, cookie="")
        self.assertEqual(status, expected)
        return headers["Set-Cookie"].split(";", 1)[0] if status == 303 else ""

    def request(self, path, data=None, *, body=None, content_type="application/x-www-form-urlencoded", cookie=None):
        if data is not None:
            body = urlencode(data | {"csrf": web.LOGIN_TOKEN if path == "/login" else web.FORM_TOKEN})
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=3)) as client:
            client.request("GET" if body is None else "POST", path, body,
                           {"Origin": self.origin, "Content-Type": content_type,
                            "Cookie": self.cookie if cookie is None else cookie})
            response = client.getresponse()
            return response.status, dict(response.getheaders()), response.read()

    def page(self, path):
        status, _, body = self.request(path)
        self.assertEqual(status, 200)
        return body.decode()

    def paid_order(self, buyer=200):
        order = self.orders.create(buyer, self.product)
        self.orders.record_transfer(order["code"], (f"paid-{order['code']}", 40_000, order["created"]))
        return order

    def test_cancelling_an_order_waits_for_the_bot_and_then_refunds(self):
        order = self.paid_order()
        self.assertIn(f"href='/orders/{order['code']}#cancel'>Hủy đơn", self.page("/orders"))
        self.assertIn("Bot sẽ hoàn 40.000 ₫", self.page(f"/orders/{order['code']}"))
        status, headers, _ = self.request(f"/orders/{order['code']}/cancel", {})
        self.assertEqual((status, headers["Location"]), (303, f"/orders/{order['code']}#cancel"))
        self.assertIn("Đã gửi yêu cầu hủy", self.page(f"/orders/{order['code']}"))
        self.assertIn("Đang hủy", self.page("/orders"))
        self.assertEqual(self.orders.apply_cancellations(), 1)
        self.assertEqual(self.orders.balance(200), 40_000)
        self.assertEqual(self.request(f"/orders/{order['code']}/cancel", {})[0], 409)

    def test_blocking_top_buyers_and_export(self):
        order = self.paid_order()
        self.orders.finish(self.orders.next_job(), Fulfillment("fulfilled", "user:pass", "P1"))
        top = self.page("/visitors?view=top")
        self.assertIn("@nguyen_an", top)
        self.assertNotIn("@khach_thu", top)
        self.assertIn("Đã mua ↓", top)
        self.assertEqual(self.request("/visitors/999/block", {"action": "block"})[0], 404)
        self.assertEqual(self.request("/visitors/199/block", {"action": "nope"})[0], 400)
        status, headers, _ = self.request("/visitors/199/block", {"action": "block"})
        self.assertEqual((status, headers["Location"]), (303, "/visitors/199"))
        self.assertTrue(self.store.is_blocked(199))
        self.assertIn("Bỏ chặn", self.page("/visitors/199"))
        blocked = self.page("/visitors?view=blocked")
        self.assertIn("@khach_thu", blocked)
        self.assertNotIn("@nguyen_an", blocked)
        status, headers, body = self.request("/visitors?export=json")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        exported = {row["telegram_id"]: row for row in json.loads(body)}
        self.assertEqual((exported[199]["blocked"], exported[200]["spent_vnd"]), (True, order["amount"]))
        status, headers, _ = self.request("/visitors/199/block", {"action": "unblock", "back": "list"})
        self.assertEqual(headers["Location"], "/visitors?view=blocked")
        self.assertFalse(self.store.is_blocked(199))

    def test_warranty_reply_and_photo(self):
        order = self.paid_order()
        code = self.store.create_warranty(order["code"], 200, "Sai <mật khẩu>", "telegram-file")
        listing = self.page("/warranty")
        self.assertIn("Sai &lt;mật khẩu&gt;", listing)
        self.assertIn("1 yêu cầu bảo hành đang mở", listing)
        self.assertEqual(self.request(f"/warranty/{code}/photo")[0], 502)  # no bot token configured
        with patch.object(web.Handler, "bot_value", return_value="1:token"), \
                patch.object(web, "telegram_photo", return_value=(b"\xff\xd8\xffimage", "image/jpeg")) as fetch:
            status, headers, body = self.request(f"/warranty/{code}/photo")
        self.assertEqual((status, headers["Content-Type"], body), (200, "image/jpeg", b"\xff\xd8\xffimage"))
        fetch.assert_called_once_with("1:token", "telegram-file")
        self.assertEqual(self.request(f"/warranty/{code}", {"reply": "   "})[0], 400)
        self.assertEqual(self.request(f"/warranty/{code}", {"reply": "Đã đổi tài khoản\r\nmới"})[0], 303)
        self.assertEqual(self.store.db.execute("SELECT reply FROM warranty_requests").fetchone()[0], "Đã đổi tài khoản\nmới")
        self.assertEqual(self.request(f"/warranty/{code}", {"reply": "lần hai"})[0], 409)
        self.assertIn("Đang chờ bot gửi", self.page("/warranty?state=resolved"))

    def test_broadcast_upload_keeps_the_photo_bytes(self):
        token = {"csrf": web.FORM_TOKEN}
        body, kind = multipart(token | {"text": "Khuyến mãi 🔥\r\nhôm nay", "pin": "1"}, PNG)
        self.assertEqual(self.request("/broadcast", body=body, content_type=kind)[0], 303)
        text, photo, pin = self.store.db.execute("SELECT text, photo, pin FROM broadcasts").fetchone()
        self.assertEqual((text, photo, pin), ("Khuyến mãi 🔥\nhôm nay", PNG, 1))
        self.assertEqual(self.request("/broadcast", body=body, content_type=kind)[0], 400)  # double submit
        for fields, upload in ((token | {"text": "x" * 1025}, PNG), (token | {"text": "ảnh lỗi"}, b"GIF89a"),
                               (token | {"text": " "}, None)):
            body, kind = multipart(fields, upload)
            self.assertEqual(self.request("/broadcast", body=body, content_type=kind)[0], 400)
        body, kind = multipart({"csrf": "wrong", "text": "hi"})
        self.assertEqual(self.request("/broadcast", body=body, content_type=kind)[0], 403)
        body, kind = multipart(token | {"text": "Chỉ chữ"})
        self.assertEqual(self.request("/broadcast", body=body, content_type=kind)[0], 303)
        self.assertEqual(self.request("/broadcast", body=b"text=hi", content_type="text/plain")[0], 400)
        self.store.db.execute("UPDATE broadcasts SET state='done'")
        self.store.db.commit()
        self.assertIn("Bỏ ghim", self.page("/broadcast"))
        self.assertEqual(self.request("/broadcast/1/unpin", {})[0], 303)
        states = [row[0] for row in self.store.db.execute("SELECT state FROM broadcasts ORDER BY id")]
        self.assertEqual(states, ["unpinning", "done"])  # the text-only message was never pinned

    def test_catalog_events_featured_products_and_assets(self):
        self.catalog.save([SupplierProduct("gpt1", "Gói GPT", "account", "45000", "VND", 3, "")])
        page = self.page("/notifications")
        self.assertIn("Đổi giá", page)
        self.assertIn("1 biến động chưa xem", page)
        self.assertEqual(self.request("/notifications", {})[0], 303)
        self.assertNotIn("biến động chưa xem", self.page("/notifications"))

        self.assertEqual(self.request("/products", {"product": "gpt1", "limit": "", "featured": "1"})[0], 303)
        self.assertEqual(self.orders.featured(), ["gpt1"])
        self.assertIn('value="1" checked> Nổi bật', self.page("/"))
        self.catalog.save([SupplierProduct("gpt1", "Gói GPT", "account", "45000", "VND", None, "")])
        self.assertIn("Có thể bán ∞", self.page("/"))  # the source reports no stock limit
        self.assertEqual(self.request("/products", {"product": "gpt1", "limit": "2"})[0], 303)
        self.assertEqual(self.orders.featured(), [])

        self.paid_order()
        self.assertIn("Chưa có khóa nguồn hàng", self.page("/assets"))
        with patch.object(web.Handler, "bot_value", return_value="key"), \
                patch.object(web, "fetch_balance", return_value=500_000):
            assets = self.page("/assets")
        self.assertIn("Tài sản ròng tại nguồn</span><strong>460.000 ₫", assets)  # 500.000 minus the 40.000 owed
        self.assertIn("Doanh thu hôm nay</span><strong>40.000 ₫", assets)

    def test_operator_manages_accounts_and_sees_no_shop(self):
        self.cookie = self.login("fixture", "fixture-password")
        overview = self.page("/")
        self.assertIn("Quản trị hệ thống", overview)
        self.assertIn("Bot chính · dịch vụ máy chủ", overview)
        self.assertIn("@ExampleShopBot", overview)
        self.assertEqual(self.request("/orders")[0], 404)
        self.assertEqual(self.request("/visitors/200/block", {"action": "block"})[0], 404)
        for form in ({"username": "ctv1", "password": "short"}, {"username": "bad name", "password": "long-enough"},
                     {"username": "fixture", "password": "long-enough"}, {"username": "owner", "password": "long-enough"}):
            self.assertEqual(self.request("/users", form)[0], 400)
        status, headers, _ = self.request("/users", {"username": "ctv1", "password": "ctv1-password"})
        self.assertEqual((status, headers["Location"]), (303, "/users/ctv1?saved=created"))
        self.assertIn("Chưa kết nối bot", self.page("/users/ctv1?saved=created"))

        member = self.login("ctv1", "ctv1-password")
        self.assertIn("Kết nối và chạy bot", self.request("/bot-config", cookie=member)[2].decode())
        self.assertEqual(self.request("/users/ctv1/lock", {"action": "lock"})[0], 303)
        self.assertEqual(self.request("/bot-config", cookie=member)[0], 303)  # the open session ended
        self.login("ctv1", "ctv1-password", 403)
        self.login("ctv1", "wrong-password", 401)
        self.assertEqual(self.request("/users/ctv1/lock", {"action": "unlock"})[0], 303)
        member = self.login("ctv1", "ctv1-password")
        self.assertEqual(self.request("/users/ctv1/password", {"password": "short"})[0], 400)
        self.assertEqual(self.request("/users/ctv1/password", {"password": "new-ctv1-password"})[0], 303)
        self.assertEqual(self.request("/bot-config", cookie=member)[0], 303)
        self.login("ctv1", "ctv1-password", 401)
        self.login("ctv1", "new-ctv1-password")

        self.assertEqual(self.request("/users/owner/bot", {"action": "stop"})[0], 400)  # run by the system service
        self.assertEqual(self.request("/users/nobody/lock", {"action": "lock"})[0], 404)
        with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "MemberShopBot", False)):
            self.registry.attach("ctv1", "654321:fixture")
        self.assertIn("@MemberShopBot", self.page("/"))
        self.assertEqual(self.request("/users/ctv1/bot", {"action": "stop"})[0], 303)
        self.assertFalse(self.registry.find("ctv1").enabled)
        self.assertIn("Chạy bot", self.page("/users/ctv1"))
