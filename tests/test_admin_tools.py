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

from app.services.payments.sepay_orders import BankOrders
from app.services.shop import ShopStore
from app.services.supplier import OWN_PREFIX, Fulfillment, SupplierCatalog, SupplierProduct, source_ref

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
        server.bot_username = "ExampleShopBot"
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
        self.assertIn(f"href='/orders/{order['code']}#cancel'>Hủy<", self.page("/orders"))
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
        self.orders.db.execute("UPDATE bank_orders SET delivery='user:pass' WHERE code=?", (order["code"],))
        self.orders.db.commit()
        listing = self.page("/warranty")
        self.assertIn("Sai &lt;mật khẩu&gt;", listing)
        self.assertIn("<pre>user:pass</pre>", listing)  # the account the customer complains about
        self.assertIn("Đơn bảo hành<span class='chip-count'>1</span>", listing)
        self.assertIn("2 đơn hoặc yêu cầu bảo hành cần xử lý", listing)  # the paid order and the request
        self.assertIn("href='/orders' aria-current='page'", listing)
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
        reference = source_ref("gpt1")
        page = self.page("/notifications")
        self.assertIn("Đổi giá", page)
        self.assertIn("1 thông báo chưa xem", page)
        self.assertIn(f"href='/products/{reference}'>Xem ngay thay đổi", page)
        status, headers, _ = self.request(f"/products/{reference}/visibility", {"action": "hide", "back": "notifications"})
        self.assertEqual((status, headers["Location"]), (303, "/notifications"))
        self.assertEqual(self.orders.offer("gpt1")["stock_limit"], 0)  # no longer sold in the bot
        self.assertIn("Treo lại", self.page("/notifications"))
        self.assertEqual(self.request(f"/products/{reference}/visibility", {"action": "show", "back": "q=G%C3%B3i"})[2], b"")
        self.assertIsNone(self.orders.offer("gpt1")["stock_limit"])
        self.assertEqual(self.request("/notifications", {})[0], 303)
        self.assertNotIn("thông báo chưa xem", self.page("/notifications"))

        form = {"limit": "", "sale_price": "55.000"}
        self.assertEqual(self.request(f"/products/{reference}", form | {"sale_price": "5"})[0], 400)
        self.assertEqual(self.request(f"/products/{reference}", form)[0], 303)
        self.assertEqual(self.request("/bot-config/featured", {"action": "add", "product": reference})[0], 303)
        self.assertEqual((self.orders.featured(), self.orders.offer("gpt1")["sale_price"]), (["gpt1"], 55_000))
        listing = self.page("/?brand=Kh%C3%A1c")
        self.assertIn("Tất cả<span class='chip-count'>1</span>", listing)
        self.assertIn("55.000 ₫</strong><small>Giá nguồn 45.000 ₫", listing)
        self.assertIn("Nổi bật", listing)
        self.catalog.save([SupplierProduct("gpt1", "Gói GPT", "account", "45000", "VND", None, "")])
        self.assertIn("<span class='number'>∞</span>", self.page("/"))  # the source reports no stock limit
        self.assertEqual(self.request(f"/products/{reference}", {"limit": "2", "sale_price": ""})[0], 303)
        self.assertEqual(self.orders.featured(), ["gpt1"])  # editing a product keeps it featured
        self.assertIsNone(self.orders.offer("gpt1")["sale_price"])
        self.assertEqual(self.request("/bot-config/featured", {"action": "remove", "product": reference})[0], 303)
        self.assertEqual((self.orders.featured(), self.orders.offer("gpt1")["stock_limit"]), ([], 2))
        self.assertEqual(self.request("/products/" + "0" * 24)[0], 404)

        self.paid_order()
        self.assertIn("Chưa có khóa nguồn hàng", self.page("/assets"))
        with patch.object(web.Handler, "bot_value", return_value="key"), \
                patch.object(web, "fetch_balance", return_value=500_000):
            assets = self.page("/assets")
        self.assertIn("Tài sản ròng tại nguồn</span><strong>460.000 ₫", assets)  # 500.000 minus the 40.000 owed
        self.assertIn("Doanh thu hôm nay</span><strong>40.000 ₫", assets)
        self.orders.request_cancel(self.orders.history(200)[0]["code"])
        self.orders.apply_cancellations()
        refunds = self.page("/assets?tab=refunds&q=g%C3%B3i+gpt")
        self.assertIn("Tổng tiền đã hoàn vào ví</span><strong>40.000 ₫", refunds)
        self.assertIn("@nguyen_an", refunds)

    def test_own_stock_products_can_be_added_restocked_and_removed(self):
        self.assertIn("Thêm sản phẩm", self.page("/"))
        self.assertIn("<option>Canva</option>", self.page("/products/new"))
        bad = {"name": "Netflix <1>", "price": "30000", "category": "Không có", "items": ""}
        status, _, body = self.request("/products/new", bad)
        self.assertEqual(status, 400)
        self.assertIn("Danh mục chưa hợp lệ.", body.decode())
        self.assertIn("value='Netflix &lt;1&gt;'", body.decode())  # the form keeps what was typed
        status, headers, _ = self.request("/products/new", {"name": "Netflix 1 tháng", "price": "30000", "category": "Canva",
                                                            "description": "Dùng riêng", "guide": "Đổi mật khẩu\r\nngay",
                                                            "items": "acc1|pw\r\nacc1|pw\r\nacc2|pw"})
        self.assertEqual(status, 303)
        path = headers["Location"].split("?")[0]
        sku = self.store.products(include_hidden=True, limit=-1)[0]["sku"]
        self.assertEqual(path, f"/products/{source_ref(OWN_PREFIX + sku)}")
        self.assertEqual(self.store.product(sku)["stock"], 2)  # the repeated line is stored once
        row = self.store.product(sku)
        self.assertEqual((row["category"], row["description"], row["guide"]), ("Canva", "Dùng riêng", "Đổi mật khẩu\nngay"))
        listing = self.page("/")
        self.assertIn("Hàng của shop", listing)
        self.assertIn("Canva<span class='chip-count'>1</span>", listing)  # listed under the chosen category
        detail = self.page(path)
        self.assertIn("<option selected>Canva</option>", detail)
        self.assertIn(">Dùng riêng</textarea>", detail)
        self.assertIn(">Đổi mật khẩu\nngay</textarea>", detail)
        self.assertIn(f"href='{path}#add-stock'>Thêm TK", listing)
        self.assertEqual(self.request(path + "/stock", {"items": "acc3|pw"})[0], 303)
        self.assertEqual(self.request(path, {"name": "Netflix Premium", "price": "35000"})[0], 303)
        self.assertEqual((self.store.product(sku)["name"], self.store.product(sku)["price"]), ("Netflix Premium", 35_000))
        self.assertEqual(self.request("/bot-config/featured", {"action": "add", "product": path.split("/")[-1]})[0], 303)
        self.assertEqual((self.store.product(sku)["category"], self.store.product(sku)["guide"]), (None, ""))
        self.assertIn("Netflix<span class='chip-count'>1</span>", self.page("/"))  # back to the brand in its name
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + sku])
        self.assertEqual(self.request(path + "/visibility", {"action": "hide", "back": "product"})[0], 303)
        self.assertFalse(self.store.product(sku)["active"])
        detail = self.page(path)
        self.assertIn("acc3|pw", detail)
        self.assertIn("Đang ẩn khỏi bot", detail)
        item = self.store.db.execute("SELECT id FROM inventory WHERE content='acc3|pw'").fetchone()[0]
        self.assertEqual(self.request(path + "/items", {"item": str(item)})[0], 303)
        self.assertEqual(self.store.product(sku)["stock"], 2)
        self.assertEqual(self.request(path + "/delete", {})[0], 303)
        self.assertIsNone(self.store.product(sku))
        self.assertEqual(self.request(path)[0], 404)

    def test_featured_products_are_picked_ordered_and_previewed(self):
        self.store.upsert_product("netflix", "Netflix 1 tháng", 30_000)
        self.store.add_stock("netflix", ["acc1|pw1"])
        own, gpt = source_ref(OWN_PREFIX + "netflix"), source_ref("gpt1")
        page = self.page("/bot-config?tab=featured")
        self.assertIn("Chưa có sản phẩm nổi bật", page)
        self.assertIn("<b>Netflix</b>", page)  # the preview shows the brands the bot lists
        choices = self.page("/bot-config?tab=featured&view=add&q=netflix")
        self.assertIn("Netflix 1 tháng", choices)
        self.assertNotIn("Gói GPT", choices)
        for reference in (gpt, own):
            status, headers, _ = self.request("/bot-config/featured", {"action": "add", "product": reference,
                                                                       "back": "view=add&q=netflix"})
            self.assertEqual((status, headers["Location"]), (303, "/bot-config?tab=featured&view=add&q=netflix"))
        self.assertEqual(self.orders.featured(), ["gpt1", OWN_PREFIX + "netflix"])
        self.assertEqual(self.request("/bot-config/featured", {"action": "up", "product": own})[0], 303)
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + "netflix", "gpt1"])
        page = self.page("/bot-config?tab=featured")
        self.assertIn("<b>Netflix 1 tháng | 30k | 📦 1</b>", page)  # featured buttons as the bot shows them
        self.assertLess(page.index("Netflix 1 tháng | 30k"), page.index("Gói GPT | 40k"))
        self.assertEqual(self.request("/bot-config/featured", {"action": "down", "product": own})[0], 303)
        self.assertEqual(self.request("/bot-config/featured", {"action": "remove", "product": gpt})[0], 303)
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + "netflix"])
        self.assertEqual(self.request("/bot-config/featured", {"action": "add", "product": "0" * 24})[0], 404)
        self.assertEqual(self.request("/bot-config/featured", {"action": "up", "product": gpt})[0], 400)

    def test_settings_notifications_and_password(self):
        settings = self.page("/settings")
        self.assertIn("Chưa tìm thấy tệp cấu hình bot", settings)  # the fixture bot has no .env
        self.assertIn("href='/settings' aria-current='page'", settings)
        self.assertIn("Hướng dẫn nhanh", self.page("/bot-config?tab=guide"))
        account = {"current": "owner-password", "password": "new-owner-password", "confirm": "new-owner-password"}
        self.assertEqual(self.request("/settings/password", account | {"current": "wrong-password"})[0], 400)
        self.assertEqual(self.request("/settings/password", account | {"confirm": "something-else"})[0], 400)
        status, headers, _ = self.request("/settings/password", account)
        self.assertEqual((status, headers["Location"]), (303, "/settings?tab=account&saved=password"))
        self.assertEqual(self.request("/settings")[0], 303)  # the old session ended
        self.cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.assertIn("Đã đổi mật khẩu", self.page("/settings?tab=account&saved=password"))
        self.login("owner", "owner-password", 401)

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
