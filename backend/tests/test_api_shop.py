from contextlib import closing
from dataclasses import replace
import json
from unittest.mock import patch

from app.services.market import Market
from app.services.shop import ShopStore
from app.services.supplier import MARKET_PREFIX, OWN_PREFIX, CatalogError, Fulfillment, SupplierProduct, source_ref

from goku_admin import deposit_check
from goku_admin.auth import password_hash
from goku_admin.api import orders as orders_api, users as users_api
from goku_admin.api.context import Workspace

from .support import ShopTestCase

PNG = b"\x89PNG\r\n\x1a\n\r\n--fixtureboundary\n\x00\xff" + bytes(range(256)) + b"\r\n"


def multipart(fields, photo=None):
    boundary = "fixtureboundary-outer"
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
             for name, value in fields.items()]
    if photo is not None:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="a.png"\r\n'
                     "Content-Type: image/png\r\n\r\n".encode() + photo + b"\r\n")
    return b"".join(parts) + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


class ShopApiTests(ShopTestCase):
    def test_cancelling_an_order_waits_for_the_bot_and_then_refunds(self):
        order = self.paid_order()
        row = self.get("/api/orders")["rows"][0]
        self.assertEqual((row["code"], row["cancellable"], row["paid"], row["tone"]), (order["code"], True, 40_000, "attention"))
        self.post(f"/api/orders/{order['code']}/cancel")
        self.assertTrue(self.get(f"/api/orders/{order['code']}")["cancel_requested"])
        self.assertEqual(self.orders.apply_cancellations(), 1)
        self.assertEqual(self.orders.balance(200), 40_000)
        self.post(f"/api/orders/{order['code']}/cancel", expected=409)
        self.get("/api/orders/TMS000000000000", expected=404)

    def test_orders_filter_export_and_revenue(self):
        order = self.paid_order()
        self.orders.finish(self.orders.next_job(), Fulfillment("fulfilled", "demo<account>", "DEMO123"))
        underpaid = self.orders.create(199, self.product)
        self.orders.record_transfer(underpaid["code"], ("fixture-underpaid", 1_000, underpaid["created"]))
        listing = self.get("/api/orders?buyer=200")
        self.assertEqual([row["code"] for row in listing["rows"]], [order["code"]])
        self.assertEqual((listing["customer"]["known"], listing["rows"][0]["customer"]["username"]), (True, "nguyen_an"))
        self.assertEqual(self.get("/api/orders?view=waiting")["rows"], [])  # already delivered
        self.assertEqual([row["code"] for row in self.get("/api/orders?state=refunded")["rows"]], [underpaid["code"]])
        self.assertEqual([row["code"] for row in self.get("/api/orders?q=nguyen+an")["rows"]], [order["code"]])
        exported = self.client.get("/api/orders/export?state=fulfilled&limit=100")
        self.assertIn("attachment", exported.headers["content-disposition"])
        self.assertIn(order["code"], exported.text)
        self.assertNotIn(underpaid["code"], exported.text)
        self.assertNotIn("demo<account>", exported.text)
        self.assertEqual(self.get(f"/api/orders/{order['code']}")["delivery"], "demo<account>")
        revenue = self.get("/api/revenue")
        self.assertEqual((revenue["lifetime"], revenue["orders"]), (40_000, 1))  # the refunded order is not revenue
        months = self.get("/api/revenue?mode=month&month=2026-01")
        self.assertEqual((len(months["points"]), months["points"][-1]["label"]), (12, "T12"))
        self.assertEqual(self.get("/api/revenue?month=bad&mode=bad")["mode"], "day")

    def test_visitor_wallet_adjustments_are_idempotent_and_convert_currencies(self):
        rows = self.get("/api/visitors")["rows"]
        self.assertEqual([row["username"] for row in rows], ["khach_thu", "nguyen_an"])
        self.assertEqual([row["buyer"] for row in self.get("/api/visitors?q=nguyen+an")["rows"]], [200])
        self.assertEqual(self.get("/api/visitors?buyer=199")["selected"]["username"], "khach_thu")
        reference = "ADMIN-" + "a" * 32
        credit = {"action": "credit", "amount": "90000", "reference": reference}
        self.post("/api/visitors/199/wallet", credit | {"amount": "0"}, expected=400)
        self.post("/api/visitors/199/wallet", credit | {"reference": "bad"}, expected=400)
        self.post("/api/visitors/999/wallet", credit, expected=404)
        self.assertEqual(self.post("/api/visitors/199/wallet", credit)["balance"], 90_000)
        self.post("/api/visitors/199/wallet", credit)  # the same form twice changes nothing
        self.post("/api/visitors/199/wallet", credit | {"action": "debit"}, expected=409)
        debit = {"action": "debit", "amount": "10000", "reference": "ADMIN-" + "b" * 32}
        self.post("/api/visitors/199/wallet", debit | {"amount": "90001"}, expected=409)
        self.post("/api/visitors/199/wallet", debit)
        self.assertEqual(self.orders.balance(199), 80_000)
        detail = self.get("/api/visitors/199")
        self.assertEqual([entry["delta"] for entry in detail["history"]], [-10_000, 90_000])
        convert = {"action": "credit", "amount": "14.4", "reference": "ADMIN-" + "c" * 32, "currency": "cny",
                   "cny_rate": "7.2", "vnd_rate": "25500"}
        self.assertEqual(self.post("/api/visitors/199/wallet", convert)["preview"]["amount"], 51_000)
        self.assertEqual(self.orders.balance(199), 80_000)  # a preview writes nothing
        self.post("/api/visitors/199/wallet", convert | {"cny_rate": "0"}, expected=400)
        self.assertEqual(self.post("/api/visitors/199/wallet", convert | {"currency": "usdt", "amount": "0,5"})["preview"]["amount"],
                         12_750)
        self.assertEqual(self.get("/api/visitors")["rows"][0]["username"], "khach_thu")
        self.get("/api/visitors/999", expected=404)

    def test_blocking_top_buyers_and_export(self):
        order = self.paid_order()
        self.orders.finish(self.orders.next_job(), Fulfillment("fulfilled", "user:pass", "P1"))
        self.assertEqual([row["buyer"] for row in self.get("/api/visitors?view=top")["rows"]], [200])
        self.post("/api/visitors/999/block", {"blocked": True}, expected=404)
        self.post("/api/visitors/199/block", {"blocked": "nope"}, expected=400)
        self.post("/api/visitors/199/block", {"blocked": True})
        self.assertTrue(self.store.is_blocked(199))
        self.assertTrue(self.get("/api/visitors/199")["blocked"])
        self.assertEqual([row["buyer"] for row in self.get("/api/visitors?view=blocked")["rows"]], [199])
        exported = self.client.get("/api/visitors/export")
        self.assertIn("attachment", exported.headers["content-disposition"])
        rows = {row["telegram_id"]: row for row in exported.json()}
        self.assertEqual((rows[199]["blocked"], rows[200]["spent_vnd"]), (True, order["amount"]))
        self.post("/api/visitors/199/block", {"blocked": False})
        self.assertFalse(self.store.is_blocked(199))

    def test_warranty_reply_and_photo(self):
        order = self.paid_order()
        code = self.store.create_warranty(order["code"], 200, "Sai <mật khẩu>", "telegram-file")
        self.orders.db.execute("UPDATE bank_orders SET delivery='user:pass' WHERE code=?", (order["code"],))
        self.orders.db.commit()
        listing = self.get("/api/warranty")
        row = listing["rows"][0]
        self.assertEqual((row["note"], row["delivery"], row["photo"]), ("Sai <mật khẩu>", "user:pass", True))
        self.assertEqual((listing["open"], listing["counts"]["warranty"]), (1, 1))
        self.assertEqual(self.get("/api/session")["attention"]["orders"], 2)  # the paid order and the request
        self.get(f"/api/warranty/{code}/photo", expected=502)  # no bot token configured
        with patch.object(Workspace, "bot_value", return_value="1:token"), \
                patch.object(orders_api, "telegram_photo", return_value=(b"\xff\xd8\xffimage", "image/jpeg")) as fetch:
            response = self.client.get(f"/api/warranty/{code}/photo")
        self.assertEqual((response.status_code, response.headers["content-type"], response.content),
                         (200, "image/jpeg", b"\xff\xd8\xffimage"))
        fetch.assert_called_once_with("1:token", "telegram-file")
        self.post(f"/api/warranty/{code}/reply", {"reply": "   "}, expected=400)
        self.post(f"/api/warranty/{code}/reply", {"reply": "Đã đổi tài khoản\r\nmới"})
        self.assertEqual(self.store.db.execute("SELECT reply FROM warranty_requests").fetchone()[0], "Đã đổi tài khoản\nmới")
        self.post(f"/api/warranty/{code}/reply", {"reply": "lần hai"}, expected=409)
        self.assertFalse(self.get("/api/warranty?state=resolved")["rows"][0]["notified"])

    def test_warranty_refunds_or_replaces_the_account(self):
        order = self.paid_order()
        self.orders.finish(self.orders.next_job(), Fulfillment("fulfilled", "user:pass", "PROVIDER1"))
        code = self.store.create_warranty(order["code"], 200, "Lỗi")
        row = self.get("/api/warranty")["rows"][0]
        self.assertEqual((row["refundable"], row["paid"], row["own_stock"]), (True, 40_000, False))
        self.post(f"/api/warranty/{code}/reply", {"reply": "x", "outcome": "refund"}, expected=400)
        self.post(f"/api/warranty/{code}/reply", {"reply": "Đổi", "outcome": "replaced"}, expected=409)  # no stock to take from
        self.post(f"/api/warranty/{code}/reply", {"reply": "Shop hoàn tiền", "outcome": "refunded"})
        self.assertEqual(self.orders.balance(200), 40_000)
        self.assertEqual(self.get("/api/warranty?state=resolved")["rows"][0]["outcome"], "Đã hoàn tiền")
        again = self.store.create_warranty(order["code"], 200, "Lại lỗi")
        self.assertFalse(self.get("/api/warranty")["rows"][0]["refundable"])
        self.post(f"/api/warranty/{again}/reply", {"reply": "Hoàn lần hai", "outcome": "refunded"}, expected=409)
        self.post(f"/api/warranty/{again}/reply", {"reply": "Tài khoản mới", "outcome": "replaced", "account": "new:pass\r\n"})
        self.assertEqual(self.orders.balance(200), 40_000)
        self.assertTrue(self.orders.get(order["code"], 200)["delivery"].endswith("new:pass"))
        self.assertCountEqual([row["outcome"] for row in self.get("/api/warranty?state=resolved")["rows"]], ["Đã cấp bù", "Đã hoàn tiền"])

    def test_broadcast_upload_keeps_the_photo_bytes(self):
        def send(fields, photo=None, expected=200):
            body, kind = multipart(fields, photo)
            response = self.client.post("/api/broadcasts", content=body, headers={"Content-Type": kind})
            self.assertEqual(response.status_code, expected, response.text)

        send({"text": "Khuyến mãi 🔥\r\nhôm nay", "pin": "1"}, PNG)
        text, photo, pin = self.store.db.execute("SELECT text, photo, pin FROM broadcasts").fetchone()
        self.assertEqual((text, photo, pin), ("Khuyến mãi 🔥\nhôm nay", PNG, 1))
        send({"text": "Khuyến mãi 🔥\r\nhôm nay", "pin": "1"}, PNG, 400)  # double submit
        for fields, upload in (({"text": "x" * 1025}, PNG), ({"text": "ảnh lỗi"}, b"GIF89a"), ({"text": " "}, None),
                               ({"text": "hi", "csrf": "extra"}, None)):
            send(fields, upload, 400)
        send({"text": "Chỉ chữ"})
        response = self.client.post("/api/broadcasts", content=b"text=hi", headers={"Content-Type": "text/plain"})
        self.assertEqual(response.status_code, 400)
        self.store.db.execute("UPDATE broadcasts SET state='done'")
        self.store.db.commit()
        jobs = self.get("/api/broadcasts")["jobs"]
        self.assertEqual([(job["pin"], job["photo"]) for job in jobs], [(False, False), (True, True)])
        self.post(f"/api/broadcasts/{jobs[1]['id']}/unpin")
        states = [row[0] for row in self.store.db.execute("SELECT state FROM broadcasts ORDER BY id")]
        self.assertEqual(states, ["unpinning", "done"])  # the text-only message was never pinned

    def test_admin_source_reaches_shops_through_the_market(self):
        operator = self.new_client()
        self.login("fixture", "fixture-password", client=operator)
        self.call("PUT", "/api/wallets/source", {"key": ""}, expected=400, client=operator)
        self.call("PUT", "/api/wallets/source", {"key": "bad key!"}, expected=400, client=operator)
        source = [SupplierProduct("gpt1", "Gói GPT", "account", "40000", "VND", 3, "")]
        refused = CatalogError("API danh mục từ chối khóa (HTTP 401).", credentials_invalid=True)
        with patch("app.services.market.fetch_products", side_effect=refused):
            self.call("PUT", "/api/wallets/source", {"key": "wrong-key-123"}, expected=400, client=operator)
        with patch("app.services.market.fetch_products", return_value=source):
            self.assertEqual(self.call("PUT", "/api/wallets/source", {"key": "admin-key-123"}, client=operator), {"products": 1})
        with patch.object(users_api, "fetch_balance", return_value=900_000):
            status = self.get("/api/wallets/source", client=operator)
        self.assertEqual((status["key"], status["seller"], status["listed"], status["balance"]), (True, "fixture", 1, 900_000))
        self.assertNotIn("admin-key-123", json.dumps(status))  # the key never goes back to the browser

        self.assertEqual(self.get("/api/products")["products"], [])  # the source is not in the shop until it takes a product
        listing = next(row for row in self.get("/api/market/listings") if row["source"])
        self.assertEqual((listing["bot"], listing["price"], listing["min_price"], listing["stock"]), ("", 40_000, 40_000, 3))
        self.post(f"/api/market/listings/{listing['id']}/resell", {"price": "39.000"}, expected=400)  # under the source price
        reference = self.post(f"/api/market/listings/{listing['id']}/resell", {"price": "55.000"})["ref"]
        row = self.get("/api/products")["products"][0]
        self.assertEqual((row["ref"], row["source"], row["price"], row["brand"]), (reference, "market", 55_000, "Khác"))
        self.post("/api/bot/featured", {"action": "add", "product": reference})
        self.assertEqual([item["ref"] for item in self.get("/api/bot/featured")["featured"]], [reference])

        # A price change at the source reaches every shop; this one took the product, so it can stop selling it.
        with patch("app.services.market.fetch_products", return_value=[replace(source[0], amount="45000")]):
            self.assertEqual(self.post("/api/wallets/source/sync", client=operator), {"products": 1})
        events = self.get("/api/notifications")
        self.assertEqual((events["unseen"], events["events"][0]["kind"], events["events"][0]["ref"]), (1, "Đổi giá", reference))
        self.call("PUT", f"/api/products/{reference}", {"limit": "", "sale_price": "44.000"}, expected=400)  # under the new price
        self.post(f"/api/products/{reference}/visibility", {"hidden": True})
        self.assertTrue(self.get("/api/notifications")["events"][0]["hidden"])
        self.post("/api/notifications/seen")
        self.assertEqual((self.get("/api/notifications")["unseen"], self.get("/api/session")["attention"]["notifications"]), (0, 0))

        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            market.adjust("owner", 500_000, "Nạp tiền mặt")
        self.paid_order()
        assets = self.get("/api/tools/assets")
        self.assertEqual((assets["market"], assets["net"], assets["revenue_day"]), (500_000, 460_000, 40_000))  # 40.000 owed
        self.orders.request_cancel(self.orders.history(200)[0]["code"])
        self.orders.apply_cancellations()
        refunds = self.get("/api/tools/refunds?q=g%C3%B3i+gpt")
        self.assertEqual([(row["amount"], row["customer"]["username"]) for row in refunds], [(40_000, "nguyen_an")])

    def test_own_stock_products_can_be_added_restocked_and_removed(self):
        self.assertIn("Canva", self.get("/api/categories"))
        bad = {"name": "Netflix <1>", "price": "30000", "category": "Không có", "items": ""}
        self.assertEqual(self.post("/api/products", bad, expected=400)["detail"], "Danh mục chưa hợp lệ.")
        reference = self.post("/api/products", {"name": "Netflix 1 tháng", "price": "30000", "category": "Canva",
                                                "description": "Dùng riêng", "guide": "Đổi mật khẩu\r\nngay",
                                                "items": "acc1|pw\r\nacc1|pw\r\nacc2|pw"})["ref"]
        sku = self.store.products(include_hidden=True, limit=-1)[0]["sku"]
        self.assertEqual(reference, source_ref(OWN_PREFIX + sku))
        self.assertEqual(self.store.product(sku)["stock"], 2)  # the repeated line is stored once
        detail = self.get(f"/api/products/{reference}")
        own = detail["own"]
        self.assertEqual((own["category"], own["description"], own["guide"]), ("Canva", "Dùng riêng", "Đổi mật khẩu\nngay"))
        self.assertEqual((detail["source"], detail["brand"]), ("own", "Canva"))  # listed under the chosen category
        self.post(f"/api/products/{reference}/stock", {"items": "acc3|pw"})
        self.call("PUT", f"/api/products/{reference}", {"name": "Netflix Premium", "price": "35000"})
        row = self.store.product(sku)
        self.assertEqual((row["name"], row["price"], row["category"], row["guide"]), ("Netflix Premium", 35_000, None, ""))
        self.assertEqual(self.get(f"/api/products/{reference}")["brand"], "Netflix")  # back to the brand in its name
        self.post("/api/bot/featured", {"action": "add", "product": reference})
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + sku])
        self.post(f"/api/products/{reference}/visibility", {"hidden": True})
        self.assertFalse(self.store.product(sku)["active"])
        items = self.get(f"/api/products/{reference}")["own"]["items"]
        item = next(entry["id"] for entry in items if entry["content"] == "acc3|pw")
        self.call("DELETE", f"/api/products/{reference}/items/{item}")
        self.call("DELETE", f"/api/products/{reference}/items/{item}", expected=409)
        self.assertEqual(self.store.product(sku)["stock"], 2)
        self.call("DELETE", f"/api/products/{reference}")
        self.assertIsNone(self.store.product(sku))
        self.get(f"/api/products/{reference}", expected=404)

    def test_slot_products_ctv_prices_and_sales_settings(self):
        reference = self.post("/api/products", {"name": "YouTube slot 1 năm", "price": "50000", "kind": "slot"})["ref"]
        sku = self.store.products(include_hidden=True, limit=-1)[0]["sku"]
        detail = self.get(f"/api/products/{reference}")
        self.assertEqual((detail["kind"], detail["own"]["kind"], detail["stock"]), ("slot", "slot", None))
        self.call("PUT", f"/api/products/{reference}", {"name": "YouTube slot", "price": "50000", "kind": "slot", "ctv_price": "1"},
                  expected=400)
        self.call("PUT", f"/api/products/{reference}", {"name": "YouTube slot", "price": "50000", "kind": "slot", "ctv_price": "42.000"})
        self.assertEqual(self.get(f"/api/products/{reference}")["ctv_price"], 42_000)
        self.post(f"/api/products/{reference}/visibility", {"hidden": False})
        self.assertEqual(self.orders.offer(OWN_PREFIX + sku)["ctv_price"], 42_000)  # other saves keep the CTV price

        self.store.remember_customer({"id": 200, "first_name": "Khách"})
        self.post("/api/visitors/200/ctv", {"ctv": True})
        self.assertTrue(self.get("/api/visitors/200")["ctv"])
        product = SupplierProduct(OWN_PREFIX + sku, "YouTube slot", "slot", "50000", "VND", None, "")
        self.orders.record_topup(self.orders.create_topup(200, 42_000)["code"], ("t1", 42_000, 0))
        _, order = self.orders.create_wallet_order(200, product, 42_000, None, inputs={"customer_email": "a@b.vn"})
        with self.orders.db:
            self.orders.db.execute("UPDATE bank_orders SET state='manual' WHERE code=?", (order["code"],))
        self.assertEqual(self.get("/api/session")["attention"]["orders"], 1)
        self.post(f"/api/orders/{order['code']}/complete", {"reply": " "}, expected=400)
        self.post(f"/api/orders/{order['code']}/complete", {"reply": "Đã thêm vào gia đình"})
        self.post(f"/api/orders/{order['code']}/complete", {"reply": "lần hai"}, expected=409)
        self.assertEqual(self.orders.get(order["code"], 200)["delivery"], "Đã thêm vào gia đình")

        self.call("PUT", "/api/settings/sales", {"topup_bonus_percent": "101"}, expected=400)
        self.call("PUT", "/api/settings/sales", {"topup_bonus_until": "31/12/2026"}, expected=400)
        self.call("PUT", "/api/settings/sales", {"topup_bonus_percent": "10", "topup_bonus_min": "100.000",
                                                 "topup_bonus_until": "2026-12-31", "referral_percent": "5", "restock_notice": True})
        sales = self.get("/api/settings/sales")
        self.assertEqual((sales["topup_bonus_percent"], sales["topup_bonus_min"], sales["topup_bonus_until"], sales["restock_notice"]),
                         ("10", "100000", "2026-12-31", True))
        self.store.remember_customer({"id": 201, "first_name": "Bạn"})
        self.orders.refer(201, 200)
        self.assertEqual([(row["buyer"], row["invited"]) for row in sales["referrers"]], [])
        self.assertEqual([(row["buyer"], row["invited"]) for row in self.get("/api/settings/sales")["referrers"]], [(200, 1)])

        imported = [{"telegram_id": 200, "name": "Đổi tên"}, {"telegram_id": 555, "name": "Mới", "username": "@moi", "blocked": True}]
        self.assertEqual(self.post("/api/visitors/import", imported)["added"], 1)
        self.assertEqual(self.get("/api/visitors/555")["username"], "moi")
        self.assertEqual(self.get("/api/visitors/200")["name"], "Khách")  # known customers stay as they are
        self.assertTrue(self.store.is_blocked(555))
        self.post("/api/visitors/import", [{"telegram_id": 0}], expected=400)

    def test_featured_products_are_picked_ordered_and_previewed(self):
        self.store.upsert_product("netflix", "Netflix 1 tháng", 30_000)
        self.store.add_stock("netflix", ["acc1|pw1"])
        self.store.upsert_product("gpt", "Gói GPT", 40_000)
        self.store.add_stock("gpt", ["g1|pw", "g2|pw", "g3|pw"])
        own, gpt = source_ref(OWN_PREFIX + "netflix"), source_ref(OWN_PREFIX + "gpt")
        page = self.get("/api/bot/featured")
        self.assertEqual(page["featured"], [])
        self.assertEqual([brand["key"] for brand in page["preview"]["brands"]], ["netflix", "other"])  # the brands the bot lists
        self.assertEqual({choice["name"] for choice in page["choices"]}, {"Netflix 1 tháng", "Gói GPT"})
        for reference in (gpt, own):
            self.post("/api/bot/featured", {"action": "add", "product": reference})
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + "gpt", OWN_PREFIX + "netflix"])
        self.post("/api/bot/featured", {"action": "up", "product": own})
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + "netflix", OWN_PREFIX + "gpt"])
        picks = [pick["text"] for pick in self.get("/api/bot/featured")["preview"]["picks"]]
        self.assertEqual(picks, ["Netflix 1 tháng | 30k | 📦 1", "Gói GPT | 40k | 📦 3"])  # as the bot's buttons show them
        self.post("/api/bot/featured", {"action": "down", "product": own})
        self.post("/api/bot/featured", {"action": "remove", "product": gpt})
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + "netflix"])
        self.post("/api/bot/featured", {"action": "add", "product": "0" * 24}, expected=404)
        self.post("/api/bot/featured", {"action": "up", "product": gpt}, expected=400)

        self.call("PUT", "/api/bot/folders", {"order": ["other", "netflix", "other"]})
        self.assertEqual(self.store.settings()["brand_order"], "other,netflix")  # what the bot reads
        self.assertEqual([brand["label"] for brand in self.get("/api/bot/featured")["preview"]["brands"]], ["Khác", "Netflix"])
        self.call("PUT", "/api/bot/folders", {"order": ["no-such-brand"]}, expected=400)

    def test_visitor_search_reads_orders_and_assets_and_revenue_break_down(self):
        order = self.paid_order()
        self.store.db.execute("UPDATE bank_orders SET delivery=? WHERE code=?", ("Mail.Khach@example.com|pw", order["code"]))
        self.store.db.commit()
        for term in ("mail.khach@EXAMPLE.com", order["code"].lower()):
            self.assertEqual([row["buyer"] for row in self.get("/api/visitors", params={"q": term})["rows"]], [200])
        self.assertEqual(self.get("/api/visitors", params={"q": "nobody@example.com"})["rows"], [])

        self.get("/api/tools/assets")
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            market.adjust("owner", 500_000, "Nạp tiền mặt")
        history = self.get("/api/tools/assets")["history"]  # one row a day, from the latest reading
        self.assertEqual([(row["market"], row["owed"], row["net"]) for row in history], [(500_000, 40_000, 460_000)])

        products = self.get("/api/revenue")["products"]
        self.assertEqual([(row["title"], row["revenue"], row["orders"]) for row in products], [("Gói GPT", 40_000, 1)])

    def test_market_lists_resells_and_moves_the_market_wallet(self):
        database = self.registry.root / "other.sqlite3"
        seller = ShopStore(database)
        self.addCleanup(seller.close)
        seller.upsert_product("nf", "Netflix chợ", 50_000)
        seller.add_stock("nf", ["m1|pw", "m2|pw"])
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            market.put("other", "OtherBot", database, seller.product("nf"), 30_000, 35_000)
            listing = market.listings()[0]["id"]
        offered = self.get("/api/market/listings")
        self.assertEqual([(row["bot"], row["name"], row["stock"], row["resold"]) for row in offered],
                         [("OtherBot", "Netflix chợ", 2, False)])
        reference = self.post(f"/api/market/listings/{listing}/resell")["ref"]
        product_id = MARKET_PREFIX + str(listing)
        self.assertEqual(self.orders.offer(product_id)["sale_price"], 35_000)  # starts at the seller's minimum
        row = next(row for row in self.get("/api/products")["products"] if row["ref"] == reference)
        self.assertEqual((row["source"], row["bot"], row["brand"]), ("market", "OtherBot", "Netflix"))
        self.assertEqual(self.get(f"/api/products/{reference}")["market"]["min_price"], 35_000)
        self.call("PUT", f"/api/products/{reference}", {"sale_price": "34000"}, expected=400)
        self.call("PUT", f"/api/products/{reference}", {"sale_price": "45000"})
        resold = self.get("/api/market/reselling")
        self.assertEqual([(row["price"], row["sale_price"]) for row in resold], [(30_000, 45_000)])
        self.post("/api/market/listings/999/resell", expected=404)

        self.store.upsert_product("own", "Canva năm", 20_000)
        self.assertEqual([choice["sku"] for choice in self.get("/api/market/mine")["choices"]], ["own"])
        self.post("/api/market/listings", {"sku": "own", "price": "20000", "min_price": "10000"}, expected=400)
        self.post("/api/market/listings", {"sku": "nope", "price": "20000", "min_price": "25000"}, expected=400)
        self.post("/api/market/listings", {"sku": "own", "price": "20000", "min_price": "25000"})
        mine = self.get("/api/market/mine")
        self.assertEqual([(row["name"], row["price"], row["min_price"]) for row in mine["listings"]], [("Canva năm", 20_000, 25_000)])
        self.assertEqual(mine["choices"], [])
        own_listing = mine["listings"][0]["id"]
        self.assertNotIn(own_listing, [row["id"] for row in self.get("/api/market/listings")])  # not offered back to itself
        self.post(f"/api/market/listings/{own_listing}/resell", expected=400)
        self.call("DELETE", f"/api/market/listings/{listing}", expected=403)  # only the seller takes it off
        self.call("DELETE", f"/api/market/listings/{own_listing}")
        self.assertEqual(self.get("/api/market/wallet")["history"], [])

        self.call("DELETE", f"/api/market/listings/{listing}/resell")
        self.assertIsNone(self.orders.offer(product_id))
        self.assertNotIn(reference, [row["ref"] for row in self.get("/api/products")["products"]])

    def test_market_wallet_takes_usdt_deposits_the_operator_approves(self):
        txid = "AB" * 32
        deposit = {"method": "bep20", "amount": "10", "txid": txid}
        self.post("/api/market/deposits", deposit, expected=400)  # the operator has not opened deposits yet
        self.get("/api/wallets", expected=404)
        self.login("fixture", "fixture-password")
        self.call("PUT", "/api/wallets/settings", {"bep20": "0x123", "binance_pay": "", "rate": "25000"}, expected=400)
        self.call("PUT", "/api/wallets/settings", {"bep20": "0x" + "12" * 20, "binance_pay": "", "rate": "0"}, expected=400)
        self.call("PUT", "/api/wallets/settings", {"bep20": "0x" + "12" * 20, "binance_pay": "", "rate": "25000"})
        self.post("/api/users/owner/wallet", {"action": "deposit", "amount": "50000"}, expected=400)  # no cash deposits

        self.login("owner", "owner-password")
        self.assertEqual(self.get("/api/market/wallet")["deposit"], {"bep20": "0x" + "12" * 20, "binance_pay": "", "rate": 25_000})
        self.post("/api/market/deposits", deposit | {"method": "binance_pay", "txid": "12345678"}, expected=400)
        self.post("/api/market/deposits", deposit | {"txid": "0x1234"}, expected=400)
        self.post("/api/market/deposits", deposit | {"amount": "0"}, expected=400)
        self.post("/api/market/deposits", deposit)
        self.post("/api/market/deposits", deposit | {"txid": "0x" + txid.lower()}, expected=400)  # the same transfer again
        wallet = self.get("/api/market/wallet")
        self.assertEqual(wallet["balance"], 0)
        self.assertEqual([(row["txid"], row["usdt"], row["amount"], row["state"]) for row in wallet["deposits"]],
                         [("0x" + "ab" * 32, "10 USDT", 250_000, "pending")])
        self.post(f"/api/wallets/deposits/{wallet['deposits'][0]['id']}", {"approve": True}, expected=404)  # only the operator

        self.login("fixture", "fixture-password")
        self.assertEqual(self.get("/api/session")["attention"], {"deposits": 1})
        request = self.get("/api/wallets")["deposits"][0]
        self.assertEqual((request["account"], request["method_label"]), ("owner", "USDT (BEP20)"))
        self.post(f"/api/wallets/deposits/{request['id']}", {"approve": True})
        self.post(f"/api/wallets/deposits/{request['id']}", {"approve": True}, expected=409)  # credited once
        self.assertEqual(self.get("/api/wallets")["balances"], [{"username": "owner", "balance": 250_000, "held": 0, "trusted": False}])
        self.post("/api/users/owner/wallet", {"action": "withdrawal", "amount": "300000"}, expected=400)
        self.assertEqual(self.post("/api/users/owner/wallet", {"action": "withdrawal", "amount": "50000"})["balance"], 200_000)
        self.assertEqual([entry["kind"] for entry in self.get("/api/users/owner")["wallet"]["history"]],
                         ["Rút ví chợ", "Nạp ví chợ"])
        self.assertEqual(self.get("/api/session")["attention"], {"deposits": 0})

        self.login("owner", "owner-password")
        payout = {"method": "bep20", "address": "0x" + "56" * 20, "amount": "2"}
        self.post("/api/market/withdrawals", payout | {"address": "0x12"}, expected=400)
        self.post("/api/market/withdrawals", payout | {"method": "binance_pay"}, expected=400)  # not a Binance ID
        self.post("/api/market/withdrawals", payout | {"amount": "100"}, expected=400)  # more than the wallet holds
        self.post("/api/market/withdrawals", payout)
        self.post("/api/market/withdrawals", payout | {"method": "binance_pay", "address": "12345678", "amount": "4"})
        wallet = self.get("/api/market/wallet")
        self.assertEqual((wallet["balance"], wallet["withdrawing"]), (50_000, 150_000))
        self.post(f"/api/wallets/withdrawals/{wallet['withdrawals'][0]['id']}", {"paid": True}, expected=404)  # only the operator

        self.login("fixture", "fixture-password")
        self.assertEqual(self.get("/api/session")["attention"], {"deposits": 2})
        second, first = self.get("/api/wallets")["withdrawals"]
        self.post(f"/api/wallets/withdrawals/{first['id']}", {"paid": True, "txid": "0x12"}, expected=400)
        self.post(f"/api/wallets/withdrawals/{first['id']}", {"paid": True, "txid": "CD" * 32})
        self.post(f"/api/wallets/withdrawals/{second['id']}", {"paid": False, "note": "Sai ID"})
        self.post(f"/api/wallets/withdrawals/{second['id']}", {"paid": True}, expected=409)
        self.assertEqual(self.get("/api/wallets")["balances"], [{"username": "owner", "balance": 150_000, "held": 0, "trusted": False}])
        self.assertEqual([(row["state"], row["txid"]) for row in self.get("/api/wallets")["withdrawals"]],
                         [("rejected", ""), ("paid", "0x" + "cd" * 32)])
        self.assertEqual(self.get("/api/session")["attention"], {"deposits": 0})

    def test_market_holds_trades_ranking_and_changes(self):
        seller = ShopStore(self.root / "seller.sqlite3")
        self.addCleanup(seller.close)
        seller.upsert_product("nf", "Netflix riêng", 50_000)
        seller.add_stock("nf", ["a1|p", "a2|p"])
        self.registry.add_account("ctv1", password_hash("ctv1-password"))
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            market.put("ctv1", "SellerBot", self.root / "seller.sqlite3", seller.product("nf"), 30_000, 35_000)
            listing = market.listings()[0]
            market.resell(listing["id"], "owner", "ExampleShopBot")
            market.put("ctv1", "SellerBot", self.root / "seller.sqlite3", seller.product("nf"), 31_000, 35_000)
            market.adjust("owner", 100_000, "seed")
        self.login("fixture", "fixture-password")
        self.call("PUT", "/api/wallets/holds", {"percent": "101", "days": "7"}, expected=400)
        self.call("PUT", "/api/wallets/holds", {"percent": "50", "days": "7"})
        self.login("owner", "owner-password")
        product = SupplierProduct(MARKET_PREFIX + str(listing["id"]), "Netflix riêng", "account", "31000", "VND", 2, "")
        self.orders.save_offer(product.product_id, 31_000, None, None, 45_000)
        self.orders.record_topup(self.orders.create_topup(200, 45_000)["code"], ("t1", 45_000, 0))
        _, order = self.orders.create_wallet_order(200, product, 45_000, None)
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            self.assertEqual(market.deliver("owner", {"code": order["code"], "quantity": 1, "product_id": product.product_id}), "a1|p")
        self.orders.db.execute("UPDATE bank_orders SET state='fulfilled', delivery='a1|p' WHERE code=?", (order["code"],))
        self.orders.db.commit()
        trades = self.get("/api/market/trades")
        self.assertEqual([(row["role"], row["cost"], row["sale"], row["profit"], row["held"]) for row in trades["rows"]],
                         [("Nhập", 31_000, 45_000, 14_000, 15_500)])
        self.assertEqual(self.get("/api/market/ranking")[0]["sold"], 1)
        self.assertEqual([row["note"] for row in self.get("/api/market/changes")], ["Giá chợ: 30.000 → 31.000"])

        code = self.store.create_warranty(order["code"], 200, "Lỗi")
        self.post(f"/api/warranty/{code}/reply", {"reply": "Hoàn tiền", "outcome": "refunded"})
        self.assertEqual(self.get("/api/market/wallet")["balance"], 100_000 - 31_000 + 15_500)  # the held half came back

        self.login("fixture", "fixture-password")
        wallets = self.get("/api/wallets")
        self.assertEqual([(row["state"], row["amount"]) for row in wallets["holds"]], [("refunded", 15_500)])
        self.assertEqual(wallets["hold"], {"percent": 50, "days": 7})
        self.post("/api/wallets/trusted/ctv1", {"trusted": True})
        self.post("/api/wallets/trusted/nobody", {"trusted": True}, expected=404)
        self.assertTrue(next(row for row in self.get("/api/wallets")["balances"] if row["username"] == "ctv1")["trusted"])
        self.post("/api/wallets/holds/release", {}, expected=400)
        self.assertEqual(self.post("/api/wallets/holds/release", {"seller": "ctv1"})["released"], 0)

    def test_operator_checks_a_deposit_txid_before_approving(self):
        self.login("fixture", "fixture-password")
        address = "0x" + "12" * 20
        settings = {"bep20": address, "binance_pay": "12345678", "rate": "25000"}
        self.call("PUT", "/api/wallets/settings", settings | {"binance_key": "onlykey"}, expected=400)
        self.call("PUT", "/api/wallets/settings", settings)
        self.login("owner", "owner-password")
        self.post("/api/market/deposits", {"method": "bep20", "amount": "10", "txid": "ab" * 32})
        self.post("/api/market/deposits", {"method": "binance_pay", "amount": "10", "txid": "998877"})
        self.login("fixture", "fixture-password")
        binance, bep20 = self.get("/api/wallets")["deposits"]

        def log(units):
            return {"address": deposit_check.USDT_BEP20.upper(), "data": hex(units * deposit_check.WEI_PER_UNIT),
                    "topics": [deposit_check.TRANSFER, "0x" + "0" * 24 + "99" * 20, "0x" + "0" * 24 + address[2:]]}
        receipt = {"status": "0x1", "blockNumber": "0x10", "logs": [log(10_000_000)]}
        chain = {"eth_getTransactionReceipt": receipt, "eth_blockNumber": "0x30", "eth_getBlockByNumber": {"timestamp": "0x6553f100"}}

        def check(deposit, rpc=lambda method, *params: chain[method]):
            with patch.object(deposit_check, "rpc", side_effect=rpc):
                return self.get(f"/api/wallets/deposits/{deposit['id']}/check")
        self.assertEqual(check(bep20)["result"], "match")
        self.assertIn(["Ví gửi", "0x" + "99" * 20], check(bep20)["facts"])
        receipt["logs"] = [log(5_000_000)]
        self.assertEqual(check(bep20)["result"], "mismatch")  # less than the seller claimed
        receipt["logs"] = [log(10_000_000) | {"topics": log(0)["topics"][:2] + ["0x" + "0" * 24 + "77" * 20]}]
        self.assertEqual(check(bep20)["result"], "mismatch")  # paid someone else
        receipt["logs"], chain["eth_blockNumber"] = [log(10_000_000)], "0x11"
        self.assertEqual(check(bep20)["result"], "unknown")  # too few confirmations yet
        chain["eth_getTransactionReceipt"] = None
        self.assertEqual(check(bep20)["result"], "unknown")
        with patch.object(deposit_check, "rpc", side_effect=OSError):
            self.get(f"/api/wallets/deposits/{bep20['id']}/check", expected=502)

        self.assertEqual(check(binance)["result"], "unknown")  # no Binance key to read the history with
        self.call("PUT", "/api/wallets/settings", settings | {"binance_key": "Key123", "binance_secret": "Secret456"})
        wallets = self.client.get("/api/wallets")
        self.assertTrue(wallets.json()["binance_key"])
        self.assertNotIn("Secret456", wallets.text)
        history = {"success": True, "data": [{"transactionId": "998877", "amount": "10", "currency": "USDT",
                                              "receiverInfo": {"binanceId": "12345678"}, "payerInfo": {"name": "A"}}]}
        with patch.object(deposit_check.BinanceTopups, "get", return_value=history) as read:
            self.assertEqual(self.get(f"/api/wallets/deposits/{binance['id']}/check")["result"], "match")
        self.assertEqual((read.call_args.args[0], read.call_args.kwargs["limit"]), ("/sapi/v1/pay/transactions", 100))
        history["data"][0]["receiverInfo"] = {"binanceId": "555555"}
        with patch.object(deposit_check.BinanceTopups, "get", return_value=history):
            self.assertEqual(self.get(f"/api/wallets/deposits/{binance['id']}/check")["result"], "mismatch")
        self.call("PUT", "/api/wallets/settings", settings)  # blank keeps the stored key
        self.assertTrue(self.get("/api/wallets")["binance_key"])
        self.call("PUT", "/api/wallets/settings", settings | {"forget_binance": True})
        self.assertFalse(self.get("/api/wallets")["binance_key"])

