from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from sepay import Sepay
from sepay_orders import BankOrders
from shop_store import ShopStore
from supplier import Fulfillment, SupplierCatalog, SupplierProduct

from goku_admin.auth import AdminAuth, add_user, password_hash
from goku_admin.bot_config import parse_dotenv
from goku_admin.tenant_import import import_shop
from goku_admin.tenant_worker import Supervisor
from goku_admin.tenants import TenantBots
from goku_admin.web import server as web
from goku_admin.web.layout import NAVIGATION


class AdminWebTests(TestCase):
    def test_public_https_separates_shop_and_platform_admin_sessions(self):
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), web.Handler) as server:
            server.public_origin = "https://shop.example.com"
            server.tenants = TenantBots(Path(directory) / "tenants")
            server.auth = AdminAuth("operator", password_hash("operator-password"),
                                    {"shop-user": password_hash("shop-password")}, public=True)
            worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
            worker.start()

            def request(path, *, data=None, **override):
                headers = {"Host": "shop.example.com", "X-Forwarded-Proto": "https", "Origin": server.public_origin,
                           "Content-Type": "application/x-www-form-urlencoded"}
                headers.update(override)
                body = None if data is None else urlencode(data | {"csrf": web.LOGIN_TOKEN})
                with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=3)) as client:
                    client.request("GET" if body is None else "POST", path, body, headers)
                    response = client.getresponse()
                    return response.status, dict(response.getheaders()), response.read().decode()

            try:
                self.assertEqual(request("/login", **{"Sec-Fetch-Site": "cross-site"})[0], 200)
                self.assertEqual(request("/login", **{"X-Forwarded-Proto": "http"})[0], 403)
                operator = {"username": "operator", "password": "operator-password"}
                status, headers, _ = request("/login", data=operator)
                self.assertEqual(status, 401)
                self.assertNotIn("Set-Cookie", headers)
                shop = {"username": "shop-user", "password": "shop-password"}
                self.assertEqual(request("/login", data=shop, Origin=web.ORIGIN)[0], 403)
                status, headers, _ = request("/login", data=shop)
                self.assertEqual(status, 303)
                self.assertIn("; Secure", headers["Set-Cookie"])
                self.assertEqual(headers["Location"], "/bot-config")
                status, _, body = request("/bot-config", Cookie=headers["Set-Cookie"].split(";", 1)[0])
                self.assertEqual(status, 200)
                self.assertIn("Kết nối và chạy bot", body)

                shop_cookie = headers["Set-Cookie"].split(";", 1)[0]
                server.auth = AdminAuth("operator", password_hash("operator-password"))
                server.login_heading = "Đăng nhập quản trị"
                self.assertIn("Đăng nhập quản trị", request("/login")[2])
                self.assertEqual(request("/bot-config", Cookie=shop_cookie)[0], 303)
                self.assertEqual(request("/login", data=shop)[0], 401)
                status, headers, _ = request("/login", data=operator)
                self.assertEqual(status, 303)
                self.assertEqual(headers["Location"], "/")
                self.assertIn("; Secure", headers["Set-Cookie"])
            finally:
                server.shutdown()
                worker.join()

    def test_shared_catalog_orders_wallet_and_withdrawals(self):
        with TemporaryDirectory() as directory, closing(ShopStore(Path(directory) / "shop.sqlite3")) as store:
            orders = BankOrders(store)
            product = SupplierProduct("gpt1", "Gói GPT", "account", "40000", "VND", 3, "")
            with closing(SupplierCatalog(Path(directory) / "canboso.sqlite3")) as catalog:
                catalog.save([product])
            store.remember_customer({"id": 200, "first_name": "Nguyễn An", "username": "nguyen_an"})
            store.remember_customer({"id": 199, "first_name": "Khách thử", "username": "khach_thu"})
            deposit = orders.create_topup(200, 100_000)
            orders.record_topup(deposit["code"], ("fixture-admin", 100_000, deposit["created"]))
            _, withdrawal = orders.request_withdrawal(200, 93, 20_000, "VietinBank", "00123456789", "NGUYEN AN")
            order = orders.create(200, product)
            orders.record_transfer(order["code"], ("fixture-order", 40_000, order["created"]))
            orders.finish(orders.next_job(), Fulfillment("fulfilled", "demo<account>", "DEMO123"))
            orders.notified(order["code"], True)
            underpaid = orders.create(201, product)
            orders.record_transfer(underpaid["code"], ("fixture-underpaid", 1_000, underpaid["created"]))

            with ThreadingHTTPServer(("127.0.0.1", 0), web.Handler) as server:
                server.database = Path(directory) / "shop.sqlite3"
                env = Path(directory) / "admin.env"
                admin_hash = password_hash("fixture-password")
                env.write_text(f"ADMIN_WEB_USERNAME=fixture\nADMIN_WEB_PASSWORD_HASH={admin_hash}\n", encoding="utf-8")
                add_user(env, "fixture-customer", password_hash("fixture-customer-password"))
                add_user(env, "fixture-other", password_hash("fixture-other-password"))
                stored = env.read_text(encoding="utf-8")
                self.assertNotIn("fixture-customer-password", stored)
                self.assertEqual(parse_dotenv(stored)["ADMIN_WEB_PASSWORD_HASH"], admin_hash)
                server.auth = AdminAuth.from_config(parse_dotenv(stored))
                server.tenants = TenantBots(Path(directory) / "tenants", primary_bot_id="123456")
                server.bot_username = "ExampleShopBot"
                server.sepay = Sepay("", "")
                origin = f"http://127.0.0.1:{server.server_port}"
                worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
                worker.start()
                try:
                    with patch.multiple(web, PORT=server.server_port, ORIGIN=origin):
                        cookie = ""

                        def request(path, data=None, valid=True):
                            nonlocal cookie
                            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=3)) as client:
                                token = web.LOGIN_TOKEN if path == "/login" else web.FORM_TOKEN
                                form = None if data is None else data | {"csrf": token if valid else ""}
                                body = None if form is None else urlencode(form)
                                client.request("GET" if body is None else "POST", path, body, {
                                    "Origin": origin, "Content-Type": "application/x-www-form-urlencoded", "Cookie": cookie,
                                })
                                response = client.getresponse()
                                if response.getheader("Set-Cookie"):
                                    cookie = response.getheader("Set-Cookie").split(";", 1)[0]
                                return response.status, response.read().decode()

                        self.assertEqual(request("/visitors")[0], 303)
                        self.assertEqual(request("/orders?export=csv")[0], 303)
                        self.assertEqual(request("/bot-config", {"SHOP_NAME": "Unauthorized"})[0], 403)
                        status, login = request("/login")
                        self.assertEqual(status, 200)
                        self.assertIn("Đăng nhập", login)
                        self.assertNotIn("Gói GPT", login)
                        customer_login = {"username": "fixture-customer", "password": "fixture-customer-password",
                                          "next": "/bot-config"}
                        self.assertEqual(request("/login", customer_login)[0], 303)
                        self.assertIn("Kết nối và chạy bot", request("/bot-config")[1])
                        self.assertNotIn("https://t.me/ExampleShopBot", request("/bot-config")[1])
                        self.assertEqual(request("/orders?export=csv")[0], 303)
                        self.assertEqual(request("/visitors/200", {"action": "credit"})[0], 403)
                        self.assertEqual(request("/bot-connect", {"token": "123456:fixture"})[0], 400)
                        with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "OwnerShopBot", False)):
                            self.assertEqual(request("/bot-connect", {"token": "654321:first_fixture"})[0], 303)
                        self.assertIn("https://t.me/OwnerShopBot", request("/bot-config")[1])
                        self.assertNotIn("first_fixture", request("/bot-config")[1])
                        self.assertEqual(request("/visitors/200")[0], 404)
                        self.assertNotIn(order["code"], request("/orders?export=csv")[1])
                        self.assertEqual(request("/bot-config?tab=sepay", {"SEPAY_API_TOKEN": "owner_private"})[0], 303)
                        self.assertEqual(request("/bot-config?tab=binance", {"BINANCE_API_KEY": "owner_binance",
                                                                             "BINANCE_USDT_VND_RATE": "25000"})[0], 303)
                        owner = server.tenants.find("fixture-customer")
                        with closing(ShopStore(owner.database)) as personal:
                            personal.remember_customer({"id": 200, "first_name": "Owner customer", "username": "owner_customer"})
                        tenant_visitors = request("/visitors")[1]
                        self.assertIn("@owner_customer", tenant_visitors)
                        self.assertIn("name='vnd_rate' inputmode='decimal' maxlength='21' value='25000'", tenant_visitors)
                        self.assertIn("0.00 USDT", tenant_visitors)
                        self.assertNotIn("@nguyen_an", request("/visitors")[1])
                        self.assertNotIn("owner_private", request("/bot-config?tab=sepay")[1])
                        self.assertEqual(request("/bot-runtime", {"action": "stop"})[0], 303)
                        self.assertFalse(server.tenants.find("fixture-customer").enabled)
                        self.assertEqual(request("/bot-runtime", {"action": "start"})[0], 303)
                        self.assertTrue(server.tenants.find("fixture-customer").enabled)
                        self.assertEqual(request("/logout", {})[0], 303)
                        self.assertEqual(request("/login", {"username": "fixture-other", "password": "fixture-other-password"})[0], 303)
                        with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "OwnerShopBot", False)):
                            self.assertEqual(request("/bot-connect", {"token": "654321:first_fixture"})[0], 400)
                        with patch("goku_admin.tenants.telegram_identity", return_value=("654322", "OtherShopBot", False)):
                            self.assertEqual(request("/bot-connect", {"token": "654322:other_fixture"})[0], 303)
                        self.assertIn("https://t.me/OtherShopBot", request("/bot-config")[1])
                        self.assertNotIn("OwnerShopBot", request("/bot-config")[1])
                        self.assertEqual(request("/visitors/200")[0], 404)
                        self.assertIn("Chưa kết nối SePay.", request("/sepay")[1])
                        self.assertEqual(request("/logout", {})[0], 303)
                        self.assertEqual(request("/login", {"username": "fixture", "password": "wrong"})[0], 401)
                        credentials = {"username": "fixture", "password": "fixture-password"}
                        self.assertEqual(request("/login", credentials, valid=False)[0], 403)
                        self.assertEqual(request("/login", credentials)[0], 303)
                        self.assertEqual(request("/register")[0], 404)
                        path = "/withdrawals/" + withdrawal["code"]
                        self.assertIn("Gói GPT", request("/")[1])
                        self.assertIn("Chưa kết nối SePay.", request("/sepay")[1])
                        for route, _, _ in NAVIGATION:
                            status, page = request(route)
                            self.assertEqual(status, 200)
                            self.assertIn(f"href='{route}' aria-current='page'", page)
                            self.assertIn("class='panel management-panel'", page)
                        orders_page = request("/orders?buyer=200")[1]
                        self.assertIn("href='/visitors/200'", orders_page)
                        self.assertIn("href='/wallet?buyer=200'", orders_page)
                        self.assertIn("href='/withdrawals?buyer=200'", orders_page)
                        self.assertIn("Tổng kết quả", orders_page)
                        self.assertIn("Lọc nhanh đơn hàng", orders_page)
                        self.assertIn("Xem chi tiết", orders_page)
                        self.assertIn("Giới hạn", orders_page)
                        self.assertIn("Đã giao<span class='chip-count'>1</span>", orders_page)
                        self.assertIn("aria-label='1 đơn cần xử lý'", orders_page)
                        revenue = request("/revenue")[1]
                        self.assertIn("<svg class='chart'", revenue)
                        self.assertIn("<polyline class='chart-line'", revenue)
                        self.assertIn("40.000 ₫", revenue)
                        self.assertNotIn("80.000 ₫", revenue)  # the underpaid order under review is not revenue
                        bars = request("/revenue?mode=month&metric=orders&chart=bar&month=2026-01")[1]
                        self.assertIn("<rect class='chart-bar'", bars)
                        self.assertIn(">T12</text>", bars)
                        self.assertEqual(request("/revenue?month=bad&mode=bad")[0], 200)
                        status, exported = request("/orders?export=csv&state=fulfilled&limit=100")
                        self.assertEqual(status, 200)
                        self.assertIn(order["code"], exported)
                        self.assertNotIn(underpaid["code"], exported)
                        self.assertNotIn("demo<account>", exported)
                        visitor_page = request("/visitors/200")[1]
                        self.assertIn("href='/orders?buyer=200'", visitor_page)
                        self.assertIn("href='/wallet?buyer=200'", visitor_page)
                        self.assertIn("href='/withdrawals?buyer=200'", visitor_page)
                        self.assertIn("href='/visitors#adjust-wallet'", request("/wallet")[1])
                        server.sepay = Sepay("fixture", "00000000-0000-0000-0000-000000000000", sandbox=True)
                        with patch.object(Sepay, "transactions", return_value=[
                            {"amount_in": 100_000, "transaction_date": "2026-12-11T10:00:00", "code": deposit["code"]},
                            {"amount_in": 40_000, "transaction_date": "2026-12-11T10:01:00", "code": order["code"]},
                        ]):
                            sepay_page = request("/sepay")[1]
                            self.assertIn("140.000 ₫", sepay_page)
                            self.assertIn(f"href='/wallet?q={deposit['code']}'", sepay_page)
                            self.assertIn(f"href='/orders?q={order['code']}'", sepay_page)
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

                        status, visitors = request("/visitors")
                        self.assertEqual(status, 200)
                        self.assertIn("Người truy cập bot", visitors)
                        self.assertIn("Tổng số dư VND", visitors)
                        self.assertIn("Số dư VND ↓</th><th scope='col' role='columnheader'>Số dư USDT</th>", visitors)
                        self.assertIn("aria-label='Chưa đặt tỷ giá USDT'", visitors)
                        self.assertLess(visitors.index("@nguyen_an"), visitors.index("@khach_thu"))
                        self.assertIn("0 ₫", visitors)
                        self.assertIn("@nguyen_an", request("/visitors?q=nguyen+an")[1])
                        self.assertNotIn("@khach_thu", request("/visitors?q=nguyen+an")[1])
                        self.assertEqual(request("/visitors/999")[0], 404)

                        path = "/visitors/199"
                        list_path = "/visitors?q=khach&page=1"
                        form = request(list_path + "&buyer=199")[1]
                        self.assertIn("value='199' selected", form)
                        self.assertIn("Chọn</a>", form)
                        reference = re.search(r"name='reference' value='(ADMIN-[0-9a-f]{32})'", form)[1]
                        credit = {"action": "credit", "amount": "90000", "reference": reference}
                        self.assertEqual(request(path, credit, valid=False)[0], 403)
                        self.assertEqual(request(path, credit | {"amount": "0"})[0], 400)
                        self.assertEqual(request("/visitors/999", credit)[0], 404)
                        self.assertEqual(request(list_path, credit)[0], 400)
                        self.assertEqual(request(list_path, credit | {"buyer": "199"})[0], 303)
                        self.assertIn("Đã cập nhật số dư ví.", request(list_path + "&buyer=199&saved=1")[1])
                        self.assertEqual(request(path, credit)[0], 303)
                        self.assertEqual(request(path, credit | {"action": "debit"})[0], 409)
                        self.assertEqual(orders.balance(199), 90_000)
                        visitors = request("/visitors")[1]
                        self.assertLess(visitors.index("@khach_thu"), visitors.index("@nguyen_an"))

                        reference = re.search(r"name='reference' value='(ADMIN-[0-9a-f]{32})'", request(path)[1])[1]
                        debit = {"action": "debit", "amount": "10000", "reference": reference}
                        self.assertEqual(request(path, debit | {"amount": "90001"})[0], 409)
                        self.assertEqual(request(path, debit)[0], 303)
                        self.assertEqual(request(path, debit)[0], 303)
                        self.assertEqual(orders.balance(199), 80_000)
                        detail = request(path + "?saved=1")[1]
                        self.assertIn("Đã cập nhật số dư ví.", detail)
                        self.assertIn("+90.000 ₫", detail)
                        self.assertIn("−10.000 ₫", detail)
                        reference = re.search(r"name='reference' value='(ADMIN-[0-9a-f]{32})'", detail)[1]
                        convert = {"action": "credit", "amount": "14.4", "reference": reference, "currency": "cny",
                                   "cny_rate": "7.2", "vnd_rate": "25500"}
                        status, preview = request(path, convert)
                        self.assertEqual(status, 200)
                        self.assertIn("51.000 ₫", preview)
                        self.assertEqual(orders.balance(199), 80_000)
                        self.assertEqual(request(path, convert | {"cny_rate": "0"})[0], 400)
                        self.assertEqual(request(path, {"action": "credit", "amount": "51000", "reference": reference})[0], 303)
                        self.assertEqual(orders.balance(199), 131_000)
                        self.assertIn("12.750 ₫", request(path, convert | {"currency": "usdt", "amount": "0,5"})[1])

                        bot_root = Path(directory) / "example-bot"
                        (bot_root / "app").mkdir(parents=True)
                        (bot_root / "app" / "main.py").touch()
                        server.database = bot_root / "data" / "shop-123456.sqlite3"
                        dotenv = bot_root / ".env"
                        dotenv.write_text("# giữ chú thích\nBOT_TOKEN=123456:private_fixture\nCANBOSO_API_KEY=keep\n",
                                          encoding="utf-8")
                        config_page = "/bot-config?tab=telegram"
                        self.assertNotIn("private_fixture", request(config_page)[1])
                        self.assertEqual(request(config_page, {"BOT_TOKEN": "987654:wrong"})[0], 400)
                        self.assertEqual(request(config_page, {"SHOP_NAME": "Tiệm mới"}, valid=False)[0], 403)
                        self.assertEqual(request(config_page, {"SHOP_NAME": "Tiệm mới", "BOT_TOKEN": "",
                                                               "BOT_WELCOME": "Xin chào\nChúc bạn vui!"})[0], 303)
                        saved = dotenv.read_text(encoding="utf-8")
                        self.assertIn("BOT_TOKEN=123456:private_fixture", saved)
                        self.assertIn("# giữ chú thích\n", saved)
                        self.assertIn("CANBOSO_API_KEY=keep", saved)
                        self.assertIn("Xin chào\nChúc bạn vui!", request(config_page)[1])
                        with patch.object(web.BotConfiguration, "verify", return_value=("ExampleBot", False)):
                            self.assertIn("https://t.me/ExampleBot", request("/bot-config?verify=1")[1])
                        original_cookie = cookie
                        self.assertEqual(request("/logout", {}, valid=False)[0], 403)
                        self.assertEqual(request("/logout", {})[0], 303)
                        cookie = original_cookie
                        self.assertEqual(request("/bot-config")[0], 303)
                finally:
                    server.shutdown()
                    worker.join()

    def test_worker_starts_and_stops_only_the_requested_bot(self):
        with TemporaryDirectory() as directory:
            registry = TenantBots(Path(directory))
            with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "OwnerShopBot", False)):
                registry.attach("owner", "654321:fixture")
            supervisor = Supervisor(registry, Path(directory))
            bot = Mock()
            bot.poll.return_value = None
            with patch("goku_admin.tenant_worker.subprocess.Popen", return_value=bot) as start, patch.dict("os.environ", {"BOT_TOKEN": "primary"}):
                supervisor.reconcile()
                env = start.call_args.kwargs["env"]
                self.assertEqual(env["GOKU_BOT_ROOT"], str(registry.find("owner").directory))
                self.assertNotIn("BOT_TOKEN", env)
                registry.find("owner").ready_file.touch()
                supervisor.reconcile()
                self.assertEqual(registry.find("owner").status, "running")
                registry.set_enabled("owner", False)
                with patch.object(supervisor, "stop_process") as stop:
                    supervisor.reconcile()
                    stop.assert_called_once_with(bot)
                bot.poll.return_value = 0
                supervisor.reconcile()
                self.assertEqual(registry.find("owner").status, "stopped")
                start.assert_called_once()

    def test_import_shop_applies_aliases_before_the_worker_can_start(self):
        with TemporaryDirectory() as directory:
            registry = TenantBots(Path(directory))
            values = {"TELEGRAM_BOT_TOKEN": "654321:fixture", "SHOP_NAME": "Imported shop",
                      "ADMIN_IDS": "750000", "SEPAY_ACCOUNT": "00123456", "SEPAY_BANK": "MBBank",
                      "SEPAY_WEBHOOK_SECRET": "webhook-only", "BINANCE_PAY_API_KEY": "fixture-key",
                      "BINANCE_PAY_API_SECRET": "fixture-secret", "BINANCE_VND_PER_USDT": "25000",
                      "CATALOG_BRAND_LOGOS": "0"}
            with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "ImportedShopBot", False)):
                tenant = import_shop(registry, "owner", values)
            self.assertTrue(tenant.enabled)
            config = web.BotConfiguration(tenant.database, managed=True).read()
            self.assertEqual(config["BOT_TOKEN"], "654321:fixture")
            self.assertEqual(config["CATALOG_BRAND_LOGOS"], "0")
            self.assertEqual(config["SEPAY_QR_BANK"], "MBBank")
            self.assertNotIn("SEPAY_API_TOKEN", config)
            self.assertEqual(config["BINANCE_API_SECRET"], "fixture-secret")
            self.assertEqual(config["BINANCE_USDT_VND_RATE"], "25000")
            updated = import_shop(registry, "owner", {"SUPPORT_USERNAME": "ExampleContact"})
            config = web.BotConfiguration(updated.database, managed=True).read()
            self.assertEqual(config["SUPPORT_USERNAME"], "ExampleContact")
            self.assertEqual(config["BOT_TOKEN"], "654321:fixture")
