import time
from unittest.mock import patch

from app.services.market import SOURCE, Market
from app.services.payments.sepay_orders import BankOrders
from app.services.supplier import MARKET_PREFIX, OWN_PREFIX, SupplierProduct, source_ref

from goku_admin.api import partner

from .support import ShopTestCase

GPT = source_ref(OWN_PREFIX + "gpt")


class PartnerApiTests(ShopTestCase):
    def setUp(self):
        super().setUp()
        partner.calls.clear()
        self.store.upsert_product("gpt", "Gói GPT", 40_000)
        self.store.set_details("gpt", "ChatGPT", "Dùng 30 ngày", "Đăng nhập rồi đổi mật khẩu")
        self.store.add_stock("gpt", ["g1|pw", "g2|pw", "g3|pw"])
        self.fund(100_000)
        self.key = self.post("/api/visitors/200/api-key")["key"]
        self.program = self.new_client()
        del self.program.headers["Origin"]  # a customer's program: no session, no Origin

    def fund(self, amount, buyer=200):
        code = self.orders.create_topup(buyer, amount)["code"]
        self.orders.record_topup(code, (f"fund-{code}", amount, 0))

    def ask(self, method, path, status=200, body=None, key=None, **headers):
        response = self.program.request(method, "/api/partner" + path, json=body, headers={"X-API-Key": key or self.key} | headers)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def refused(self, status, code, method, path, body=None, **headers):
        result = self.ask(method, path, status, body, **headers)
        self.assertEqual(result["error"], code)
        self.assertTrue(result["detail"])

    def deliver(self):
        job = self.orders.next_job()
        self.assertTrue(self.orders.deliver_stock(job))

    def test_the_catalog_tells_what_a_program_needs_to_sell_a_product_on(self):
        self.orders.save_promotions(OWN_PREFIX + "gpt", 40_000, [{"kind": "percent", "min": 2, "percent": 10}, {"kind": "bonus", "min": 2, "bonus": 1}])
        self.store.upsert_product("canva", "Canva", 20_000)  # nothing in stock
        self.store.upsert_product("slot", "Slot GPT", 30_000)
        self.store.set_kind("slot", "slot")
        me = self.ask("GET", "/me")
        self.assertEqual((me["customer"], me["name"], me["balance"], me["currency"], me["ctv"]), (200, "Nguyễn An", 100_000, "vnd", False))
        found = {item["name"]: item for item in self.ask("GET", "/products")}
        gpt = found["Gói GPT"]
        self.assertEqual({name: gpt[name] for name in ("id", "description", "category", "price", "currency", "stock", "in_stock", "min_quantity",
                                                       "max_quantity", "instant", "inputs")},
                         {"id": GPT, "description": "Dùng 30 ngày", "category": "ChatGPT", "price": 40_000, "currency": "vnd", "stock": 3, "in_stock": True,
                          "min_quantity": 1, "max_quantity": 1000, "instant": True, "inputs": []})
        self.assertEqual(gpt["promotions"], [{"min_quantity": 2, "bonus": 1}, {"min_quantity": 2, "percent": 10}])
        self.assertEqual((found["Canva"]["price"], found["Canva"]["stock"], found["Canva"]["in_stock"]), (20_000, 0, False))
        self.assertEqual((found["Slot GPT"]["inputs"], found["Slot GPT"]["instant"], found["Slot GPT"]["stock"], found["Slot GPT"]["max_quantity"]),
                         (["customer_email"], False, None, 1))
        self.assertNotIn("Đăng nhập rồi", str(found))  # the guide comes with the goods
        one = self.ask("GET", f"/products/{GPT}?quantity=2")
        self.assertEqual(one["quote"], {"quantity": 2, "amount": 72_000, "bonus": 1})
        self.refused(404, "product_not_found", "GET", "/products/unknown")

    def test_an_order_is_bought_once_per_reference_and_read_back_with_its_goods(self):
        body = {"product": GPT, "quantity": 2, "client_order_id": "DH-0001", "max_amount": 80_000}
        first = self.ask("POST", "/orders", 201, body)
        self.assertEqual((first["status"], first["amount"], first["client_order_id"], first["replayed"], first["items"]),
                         ("processing", 80_000, "DH-0001", False, []))
        again = self.ask("POST", "/orders", 200, body)
        self.assertEqual((again["code"], again["replayed"]), (first["code"], True))
        self.assertEqual(self.ask("GET", "/me")["balance"], 20_000)  # paid once
        self.refused(409, "idempotency_conflict", "POST", "/orders", body | {"quantity": 1})
        self.deliver()
        for name in (first["code"], "DH-0001"):
            done = self.ask("GET", f"/orders/{name}")
            self.assertEqual((done["status"], done["delivery"], done["items"], done["guide"], done["product_id"]),
                             ("completed", "g1|pw\ng2|pw", ["g1|pw", "g2|pw"], "Đăng nhập rồi đổi mật khẩu", GPT))
        self.assertGreaterEqual(done["delivered_at"], done["created"])
        self.store.upsert_product("gpt", "Gói GPT", 90_000)  # a later price does not change what a repeat returns
        self.assertEqual(self.ask("POST", "/orders", 200, body)["items"], ["g1|pw", "g2|pw"])
        listed = self.ask("GET", "/orders?limit=1")
        self.assertEqual((listed["total"], listed["orders"][0]["client_order_id"]), (1, "DH-0001"))
        self.assertNotIn("delivery", listed["orders"][0])
        self.refused(404, "order_not_found", "GET", "/orders/DH-0002")

    def test_the_idempotency_header_and_a_bearer_key_work_too(self):
        body = {"product": GPT}
        codes = {self.program.post("/api/partner/orders", json=body, headers={"Authorization": f"Bearer {self.key}", "Idempotency-Key": "a1"}).json()["code"]
                 for _ in range(3)}
        self.assertEqual(len(codes), 1)
        self.assertEqual(self.orders.balance(200), 60_000)

    def test_refusals_take_no_money_and_carry_a_code(self):
        order = {"product": GPT}
        self.refused(409, "price_changed", "POST", "/orders", order | {"max_amount": 39_999})
        self.refused(409, "out_of_stock", "POST", "/orders", order | {"quantity": 9})
        self.refused(402, "insufficient_balance", "POST", "/orders", order | {"quantity": 3})
        self.refused(400, "invalid_inputs", "POST", "/orders", order | {"inputs": {"customer_email": "a@b.co"}})
        self.refused(400, "invalid_request", "POST", "/orders", order | {"quantity": 0})
        self.refused(400, "invalid_request", "POST", "/orders", order | {"client_order_id": "có dấu"})
        self.refused(400, "invalid_request", "POST", "/orders", {"quantity": 1})
        self.refused(404, "product_not_found", "POST", "/orders", {"product": "0" * 24})
        self.refused(401, "unauthorized", "GET", "/me", key="owner.wrong")
        self.refused(401, "unauthorized", "GET", "/me", key="nobody.wrong")
        self.assertEqual(self.orders.balance(200), 100_000)
        # a refused purchase does not use its reference up
        self.refused(409, "price_changed", "POST", "/orders", order | {"max_amount": 1, "client_order_id": "r1"})
        self.ask("POST", "/orders", 201, order | {"client_order_id": "r1"})
        self.store.set_blocked(200, True)
        self.refused(401, "unauthorized", "GET", "/me")

    def test_a_slot_takes_the_email_and_waits_for_the_shop(self):
        self.store.upsert_product("slot", "Slot GPT", 30_000)
        self.store.set_kind("slot", "slot")
        slot = {"product": source_ref(OWN_PREFIX + "slot")}
        self.refused(400, "invalid_inputs", "POST", "/orders", slot)
        self.refused(400, "invalid_inputs", "POST", "/orders", slot | {"inputs": {"customer_email": "sai"}})
        self.refused(400, "invalid_quantity", "POST", "/orders", slot | {"quantity": 2, "inputs": {"customer_email": "a@b.co"}})
        bought = self.ask("POST", "/orders", 201, slot | {"inputs": {"customer_email": "a@b.co"}})
        self.orders.hold_for_shop(self.orders.next_job())
        waiting = self.ask("GET", f"/orders/{bought['code']}")
        self.assertEqual((waiting["status"], waiting["state_label"], waiting["inputs"]), ("processing", "Đang xử lý", {"customer_email": "a@b.co"}))
        self.orders.complete_manual(bought["code"], "Đã thêm vào nhóm")
        self.assertEqual(self.ask("GET", f"/orders/{bought['code']}")["items"], ["Đã thêm vào nhóm"])

    def test_too_many_calls_a_minute_are_told_to_wait(self):
        with patch.dict(partner.LIMITS, read=2), patch.object(partner, "time", lambda: 1_000_000_000):
            self.ask("GET", "/me")
            self.ask("GET", "/me")
            response = self.program.get("/api/partner/me", headers={"X-API-Key": self.key})
            self.assertEqual((response.status_code, response.json()["error"], response.headers["Retry-After"]), (429, "rate_limited", "20"))
            self.ask("POST", "/orders", 201, {"product": GPT})  # purchases are counted apart
        self.ask("GET", "/me")  # the next minute

    def test_market_goods_sell_as_in_the_bot_and_never_name_their_source(self):
        market = Market(self.registry.root / "market.sqlite3")
        self.addCleanup(market.close)
        market.configure_source("k" * 20, "fixture")
        market.source.save([SupplierProduct("gemini1", "Gemini Pro", "account", "50000", "VND", 5, "Dùng 1 năm")])
        market.list_source(market.source.load()[1])
        listing = market.db.execute("SELECT id FROM listings WHERE sku='gemini1' AND database=?", (SOURCE,)).fetchone()["id"]
        market.resell(listing, "owner", "ExampleShopBot")
        name = MARKET_PREFIX + str(listing)
        found = lambda: [item for item in self.ask("GET", "/products") if item["name"] == "Gemini Pro"]
        self.assertEqual(found(), [])  # no price set: the bot does not sell it either
        self.refused(404, "product_not_found", "POST", "/orders", {"product": source_ref(name)})
        self.orders.save_offer(name, 50_000, None, sale_price=70_000)
        self.assertEqual((found()[0]["price"], found()[0]["stock"]), (70_000, 5))
        for hidden in ("50000", "50_000", "gemini1", "source", "fixture"):
            self.assertNotIn(hidden, str(found()))
        body = {"product": source_ref(name), "client_order_id": "g1"}
        with patch.object(partner, "fetch_balance", return_value=1_000_000) as asked:
            self.refused(503, "temporarily_unavailable", "POST", "/orders", body)  # the shop's market wallet is empty
            market.adjust("owner", 200_000, "seed")
            asked.return_value = 10_000
            self.refused(503, "temporarily_unavailable", "POST", "/orders", body)  # so is the admin's at the source
            self.assertEqual(self.orders.balance(200), 100_000)
            asked.return_value = 1_000_000
            self.assertEqual(self.ask("POST", "/orders", 201, body)["amount"], 70_000)
        with patch.object(partner, "fetch_balance", side_effect=AssertionError):  # a repeat asks nobody
            self.assertTrue(self.ask("POST", "/orders", 200, body)["replayed"])

    def test_the_global_bots_key_buys_with_the_usdt_wallet(self):
        dollars = BankOrders(self.store, "usdt", 25_000)
        with self.store.db:
            self.store.db.execute("INSERT INTO wallet_ledger (buyer, kind, reference, delta, created, currency) VALUES (200, 'topup', 'u1', 500, ?, 'usdt')",
                                  (int(time.time()),))
        key = self.post("/api/visitors/200/api-key", {"currency": "usdt"})["key"]
        self.assertNotEqual(key, self.key)
        self.orders.save_promotions(OWN_PREFIX + "gpt", 40_000, [{"kind": "price", "min": 3, "price": 25_000}])
        with patch.object(partner.Workspace, "usdt_rate", lambda work: 25_000):
            me = self.ask("GET", "/me", key=key)
            self.assertEqual((me["balance"], me["currency"]), (5.0, "usdt"))
            item = self.ask("GET", "/products", key=key)[0]
            self.assertEqual((item["price"], item["promotions"]), (1.6, [{"min_quantity": 3, "price": 1.0}]))
            self.refused(503, "temporarily_unavailable", "POST", "/orders", {"product": GPT}, key=key)  # no Global bot to deliver
            with patch.object(type(self.registry), "global_bot", lambda registry, owner: type("Bot", (), {"enabled": True})):
                self.refused(409, "price_changed", "POST", "/orders", {"product": GPT, "max_amount": 1.59}, key=key)
                bought = self.ask("POST", "/orders", 201, {"product": GPT, "max_amount": 1.6, "client_order_id": "x"}, key=key)
                mine = self.ask("POST", "/orders", 201, {"product": GPT, "client_order_id": "x"})  # each wallet has its own references
        self.assertEqual((bought["amount"], bought["currency"], mine["amount"], mine["currency"]), (1.6, "usdt", 40_000, "vnd"))
        self.assertEqual((dollars.balance(200), self.orders.balance(200)), (340, 60_000))
        self.assertEqual(self.ask("GET", "/orders", key=key)["total"], 1)
        self.refused(404, "order_not_found", "GET", f"/orders/{bought['code']}")
