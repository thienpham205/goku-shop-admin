from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep, time
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.services.shop import ShopStore

from goku_admin.api import create_app
from goku_admin.api.context import Site
from goku_admin.auth import AdminAuth, add_user, password_hash, totp_code
from goku_admin.bot_config import BotConfiguration
from goku_admin.tenants import TenantBots

from .support import ORIGIN, ShopTestCase


class PublicSiteTests(TestCase):
    def test_public_https_site_signs_in_operator_and_shop_accounts(self):
        with TemporaryDirectory() as directory:
            registry = TenantBots(Path(directory) / "tenants")
            registry.add_account("shop-user", password_hash("shop-password"))
            site = Site(auth=AdminAuth("operator", password_hash("operator-password"), registry, public=True),
                        tenants=registry, database=Path(directory) / "shop-123456.sqlite3",
                        public_origin="https://shop.example.com", port=4195)
            origin = site.public_origin
            with TestClient(create_app(site), base_url=origin, client=("127.0.0.1", 50000),
                            headers={"Origin": origin, "X-Forwarded-Proto": "https"}) as client:
                self.assertEqual(client.get("/api/session", headers={"Sec-Fetch-Site": "cross-site"}).status_code, 401)
                self.assertEqual(client.get("/api/session", headers={"X-Forwarded-Proto": "http"}).status_code, 403)
                shop = {"username": "shop-user", "password": "shop-password"}
                self.assertEqual(client.post("/api/login", json=shop, headers={"Origin": ORIGIN}).status_code, 403)
                self.assertEqual(client.post("/api/login", json=shop, headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
                response = client.post("/api/login", json=shop)
                self.assertEqual(response.status_code, 200)
                self.assertIn("; Secure", response.headers["set-cookie"])
                self.assertEqual(client.get("/api/bot").json()["connected"], False)
                # Failed guesses against one account must not lock the other out.
                for _ in range(5):
                    self.assertEqual(client.post("/api/login", json=shop | {"password": "wrong"}).status_code, 401)
                self.assertEqual(client.post("/api/login", json=shop).status_code, 429)
                response = client.post("/api/login", json={"username": "operator", "password": "operator-password"})
                self.assertEqual((response.status_code, response.json()["is_admin"]), (200, True))
                self.assertEqual([entry["username"] for entry in client.get("/api/users").json()], ["shop-user"])
                self.assertEqual(client.get("/api/bot").status_code, 404)
            with TestClient(create_app(site), base_url=origin, headers={"Origin": origin, "X-Forwarded-Proto": "https"}) as other:
                self.assertEqual(other.get("/api/session").status_code, 403)  # not through the local reverse proxy


class AccessTests(ShopTestCase):
    def test_pages_need_a_session_and_writes_need_the_admin_origin(self):
        anonymous = self.new_client()
        self.assertEqual(anonymous.get("/api/products").status_code, 401)
        self.assertEqual(anonymous.post("/api/login", json={"username": "owner", "password": "wrong"}).status_code, 401)
        self.assertEqual(self.client.post("/api/notifications/seen", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.client.get("/api/session", headers={"Host": "localhost:4194"}).status_code, 403)
        session = self.get("/api/session")
        self.assertEqual((session["shop_name"], session["bot_username"], session["has_shop"]), ("GoKu Shop", "ExampleShopBot", True))
        self.assertEqual(self.client.get("/api/nothing").status_code, 404)
        response = self.client.get("/api/session")
        self.assertIn("default-src 'self'", response.headers["content-security-policy"])
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.post("/api/logout")
        self.get("/api/session", expected=401)

    def test_each_account_sees_only_its_own_bot(self):
        registry = self.registry
        add_user(registry, "fixture-customer", password_hash("fixture-customer-password"), "fixture")
        for name in ("fixture", "bad name"):
            with self.assertRaises(ValueError):
                add_user(registry, name, password_hash("fixture-password"), "fixture")
        self.assertNotIn(b"fixture-customer-password", (registry.root / "tenants.sqlite3").read_bytes())
        member = self.new_client()
        self.login("fixture-customer", "fixture-customer-password", client=member)
        self.assertFalse(self.get("/api/bot", client=member)["connected"])
        self.get("/api/visitors", expected=403, client=member)
        self.post("/api/bot/connect", {"token": "123456:fixture"}, expected=400, client=member)
        with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "OwnerShopBot", False)):
            self.post("/api/bot/connect", {"token": "654321:first_fixture"}, client=member)
        bot = self.get("/api/bot", client=member)
        self.assertEqual((bot["connected"], bot["bot_username"], bot["runtime"]["enabled"]), (True, "OwnerShopBot", True))
        self.get("/api/visitors/200", expected=404, client=member)  # the main bot's customer
        self.call("PUT", "/api/bot/config/telegram", {"values": {"SEPAY_API_TOKEN": "owner_private"}}, client=member)
        self.call("PUT", "/api/bot/config/binance", {"values": {"BINANCE_API_KEY": "owner_binance",
                                                                 "BINANCE_USDT_VND_RATE": "25000"}}, client=member)
        self.call("PUT", "/api/bot/config/binance", {"values": {"BINANCE_API_SECRET": "owner_binance"}},
                  expected=400, client=member)  # the API key pasted twice
        fields = {field["key"]: field for field in self.get("/api/bot/config/telegram", client=member)["fields"]}
        self.assertEqual((fields["SEPAY_API_TOKEN"]["value"], fields["SEPAY_API_TOKEN"]["stored"]), ("owner_private", True))
        with closing(ShopStore(registry.find("fixture-customer").database)) as personal:
            personal.remember_customer({"id": 200, "first_name": "Owner customer", "username": "owner_customer"})
        visitors = self.get("/api/visitors", client=member)
        self.assertEqual(([row["username"] for row in visitors["rows"]], visitors["rate"]), (["owner_customer"], 25_000))
        self.post("/api/bot/runtime", {"enabled": False}, client=member)
        self.assertFalse(registry.find("fixture-customer").enabled)
        self.post("/api/bot/runtime", {"enabled": True}, client=member)
        self.assertTrue(registry.find("fixture-customer").enabled)
        self.post("/api/bot/runtime", {"enabled": False}, expected=400)  # the main bot runs as a system service
        self.assertEqual([row["username"] for row in self.get("/api/visitors")["rows"]], ["khach_thu", "nguyen_an"])

    def test_bot_settings_keep_secrets_and_comments(self):
        self.get("/api/bot/config/telegram", expected=409)  # the fixture bot has no .env
        bot_root = self.root / "example-bot"
        (bot_root / "app").mkdir(parents=True)
        (bot_root / "app" / "main.py").touch()
        (bot_root / "data").mkdir()
        self.site.database = bot_root / "data" / "shop-123456.sqlite3"
        dotenv = bot_root / ".env"
        dotenv.write_text("# giữ chú thích\nBOT_TOKEN=123456:private_fixture\nCANBOSO_API_KEY=keep\n", encoding="utf-8")
        fields = {field["key"]: field["value"] for field in self.get("/api/bot/config/telegram")["fields"]}
        self.assertEqual(fields["BOT_TOKEN"], "123456:private_fixture")  # the shop sees its own saved key, masked in the form
        self.call("PUT", "/api/bot/config/telegram", {"values": {"BOT_TOKEN": "987654:wrong"}}, expected=400)
        self.call("PUT", "/api/bot/config/telegram", {"values": {"SHOP_NAME": "Tiệm mới", "BOT_TOKEN": "",
                                                                 "BOT_WELCOME": "Xin chào\nChúc bạn vui!"}})
        self.call("PUT", "/api/bot/config/telegram", {"values": {"ADMIN_IDS": "@shop_admin, 123456"}})  # usernames or IDs
        self.call("PUT", "/api/bot/config/telegram", {"values": {"ADMIN_IDS": "@ab"}}, expected=400)
        saved = dotenv.read_text(encoding="utf-8")
        for kept in ("BOT_TOKEN=123456:private_fixture", "# giữ chú thích\n", "CANBOSO_API_KEY=keep", "CATALOG_BRAND_LOGOS=0"):
            self.assertIn(kept, saved)  # an unchecked box is saved as off
        fields = {field["key"]: field["value"] for field in self.get("/api/bot/config/telegram")["fields"]}
        self.assertEqual((fields["BOT_WELCOME"], fields["CATALOG_BRAND_LOGOS"]), ("Xin chào\nChúc bạn vui!", False))
        self.get("/api/bot/config/featured", expected=404)
        with patch.object(BotConfiguration, "verify", return_value=("ExampleBot", False)):
            self.assertEqual(self.get("/api/bot/verify"), {"username": "ExampleBot", "webhook": False})
        settings = self.get("/api/settings")
        self.assertEqual([switch["on"] for switch in settings["switches"]], [True, True, True])
        self.call("PUT", "/api/settings/notifications", {"values": {"NOTIFY_ORDERS": True}})
        self.assertEqual([switch["on"] for switch in self.get("/api/settings")["switches"]], [True, False, False])

    def test_password_change_ends_other_sessions(self):
        self.assertFalse(self.get("/api/settings")["available"])  # the fixture bot has no .env
        old = self.client.cookies.get("goku_admin_session")
        account = {"current": "owner-password", "password": "new-owner-password", "confirm": "new-owner-password"}
        self.post("/api/settings/password", account | {"current": "wrong-password"}, expected=400)
        self.post("/api/settings/password", account | {"confirm": "something-else"}, expected=400)
        self.post("/api/settings/password", account)
        self.get("/api/settings")  # this browser got a new session
        self.get("/api/settings", expected=401, client=self.new_client(cookies={"goku_admin_session": old}))
        self.login("owner", "owner-password", 401, client=self.new_client())

    def test_asking_for_the_session_alone_does_not_keep_it_signed_in(self):
        token = self.client.cookies.get("goku_admin_session")
        idle = lambda: self.site.auth.sessions[token][2]
        before = idle()
        sleep(0.05)
        self.get("/api/session")
        self.assertEqual(idle(), before)
        self.get("/api/settings")
        self.assertGreater(idle(), before)

    def test_two_step_sign_in_and_signed_in_devices(self):
        self.assertEqual(totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 1), "287082")  # RFC 6238 test vector, T=59s
        other = self.new_client()
        self.login("owner", "owner-password", client=other)
        page = self.get("/api/security")
        self.assertEqual((page["totp"], sorted(device["current"] for device in page["sessions"])), (False, [False, True]))

        secret = self.post("/api/security/totp/start")["secret"]
        step = int(time() // 30)
        near = {totp_code(secret, step + drift) for drift in range(-2, 3)}
        wrong = next(code for code in ("000000", "111111", "222222", "333333", "444444", "555555") if code not in near)
        self.post("/api/security/totp", {"secret": secret, "code": wrong}, expected=400)
        self.assertFalse(self.get("/api/security")["totp"])
        self.post("/api/security/totp", {"secret": secret, "code": totp_code(secret, step)})
        self.assertTrue(self.get("/api/security")["totp"])

        phone = self.new_client()
        self.login("owner", "owner-password", 428, client=phone)
        owner = {"username": "owner", "password": "owner-password"}
        self.assertEqual(phone.post("/api/login", json=owner | {"code": wrong}).status_code, 412)
        self.assertEqual(phone.post("/api/login", json=owner | {"code": totp_code(secret, int(time() // 30))}).status_code, 200)
        self.assertEqual(self.post("/api/security/logout-others")["ended"], 2)
        self.get("/api/session", expected=401, client=other)
        self.assertEqual(len(self.get("/api/security")["sessions"]), 1)

        account = {"current": "owner-password", "password": "new-owner-password", "confirm": "new-owner-password"}
        self.post("/api/settings/password", account)  # proving the password again needs no code
        self.call("DELETE", "/api/security/totp", {"code": wrong}, expected=400)
        self.call("DELETE", "/api/security/totp", {"code": totp_code(secret, int(time() // 30))})
        self.login("owner", "new-owner-password", client=self.new_client())

    def test_operator_manages_accounts_and_sees_no_shop(self):
        self.login("fixture", "fixture-password")
        owner = self.get("/api/users")[0]
        self.assertEqual((owner["state"], owner["bot"], owner["managed"]), ("Bot chính · dịch vụ máy chủ", "ExampleShopBot", False))
        self.get("/api/orders", expected=404)
        self.post("/api/visitors/200/block", {"blocked": True}, expected=404)
        for form in ({"username": "ctv1", "password": "short"}, {"username": "bad name", "password": "long-enough"},
                     {"username": "fixture", "password": "long-enough"}, {"username": "owner", "password": "long-enough"}):
            self.post("/api/users", form, expected=400)
        self.post("/api/users", {"username": "ctv1", "password": "ctv1-password"})
        self.assertEqual(self.get("/api/users/ctv1")["state"], "Chưa kết nối bot")

        member = self.new_client()
        self.login("ctv1", "ctv1-password", client=member)
        self.assertFalse(self.get("/api/bot", client=member)["connected"])
        self.post("/api/users/ctv1/lock", {"locked": True})
        self.get("/api/bot", expected=401, client=member)  # the open session ended
        self.login("ctv1", "ctv1-password", 403, client=member)
        self.login("ctv1", "wrong-password", 401, client=member)
        self.post("/api/users/ctv1/lock", {"locked": False})
        self.login("ctv1", "ctv1-password", client=member)
        self.post("/api/users/ctv1/password", {"password": "short"}, expected=400)
        self.post("/api/users/ctv1/password", {"password": "new-ctv1-password"})
        self.get("/api/bot", expected=401, client=member)
        self.login("ctv1", "ctv1-password", 401, client=member)
        self.login("ctv1", "new-ctv1-password", client=member)

        self.post("/api/users/owner/bot", {"enabled": False}, expected=400)  # run by the system service
        self.post("/api/users/nobody/lock", {"locked": True}, expected=404)
        with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "MemberShopBot", False)):
            self.registry.attach("ctv1", "654321:fixture")
        self.assertIn("MemberShopBot", [entry["bot"] for entry in self.get("/api/users")])
        self.post("/api/users/ctv1/bot", {"enabled": False})
        self.assertFalse(self.registry.find("ctv1").enabled)
        self.assertFalse(self.get("/api/users/ctv1")["enabled"])
