from contextlib import closing
from dataclasses import replace
from decimal import Decimal
import json
import time
from unittest.mock import patch

from app.bot.navigation import folder_design, folder_look
from app.services.market import WAITING, Market
from app.services.shop import GLOBAL_BOT, ShopStore
from app.services.supplier import MARKET_PREFIX, OWN_PREFIX, CatalogError, Fulfillment, SupplierProduct, source_ref

from goku_admin import deposit_check
from goku_admin.auth import password_hash
from goku_admin.api import broadcasts as broadcasts_api, orders as orders_api, users as users_api
from goku_admin.api.context import Workspace
from goku_admin.tenant_worker import approve_deposits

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

    def test_partner_api_sells_to_a_customer_key_and_the_shop_can_take_promotions_off(self):
        self.store.upsert_product("gpt", "Gói GPT", 40_000)
        self.store.add_stock("gpt", ["g1|pw", "g2|pw"])
        self.orders.save_promotions(OWN_PREFIX + "gpt", 40_000, [{"kind": "percent", "min": 1, "percent": 10}])
        self.orders.record_topup(self.orders.create_topup(200, 100_000)["code"], ("t1", 100_000, 0))
        self.assertFalse(self.get("/api/visitors")["rows"][0]["has_key"])
        key = self.post("/api/visitors/200/api-key")["key"]
        self.assertEqual(self.post("/api/visitors/200/api-key")["key"], key)  # Xem shows the same key
        partner = self.new_client()
        del partner.headers["Origin"]  # a customer's program: no session, no Origin
        headers = {"X-API-Key": key}
        self.assertEqual(partner.get("/api/partner/me", headers=headers).json()["balance"], 100_000)
        self.assertEqual(partner.get("/api/partner/me", headers={"X-API-Key": "owner.wrong"}).status_code, 401)
        ref = source_ref(OWN_PREFIX + "gpt")
        self.assertEqual([(item["id"], item["price"]) for item in partner.get("/api/partner/products", headers=headers).json()],
                         [(ref, 36_000)])
        bought = partner.post("/api/partner/orders", json={"product": ref}, headers=headers)
        self.assertEqual((bought.status_code, bought.json()["state"], bought.json()["amount"]), (201, "paid", 36_000))
        self.assertEqual(partner.get(f"/api/partner/orders/{bought.json()['code']}", headers=headers).json()["delivery"], None)
        self.post("/api/visitors/200/promo", {"promo": False})  # Hưởng giá khuyến mãi off: the full price
        self.assertFalse(self.get("/api/visitors/200")["promo"])
        self.assertEqual(partner.get("/api/partner/products", headers=headers).json()[0]["price"], 40_000)
        self.assertEqual(partner.post("/api/partner/orders", json={"product": ref, "quantity": 5}, headers=headers).status_code, 409)
        renewed = self.post("/api/visitors/200/api-key", {"renew": True})["key"]
        self.assertNotEqual(renewed, key)
        self.assertEqual(partner.get("/api/partner/me", headers=headers).status_code, 401)  # Đổi: the old key stops working

    def test_bank_webhooks_pay_the_order_their_transfer_names_once(self):
        order = self.orders.create(199, self.product)
        topup = self.orders.create_topup(199, 50_000)
        hook = self.new_client()
        del hook.headers["Origin"]
        url = "/api/pay2s/owner"
        def transfer(ident, code, amount):
            return {"transactions": [{"id": ident, "gateway": "MB", "transactionDate": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 7 * 3600)), "transactionNumber": "1",
                                      "accountNumber": "0123", "content": f"CK {code} GD 123", "transferType": "IN",
                                      "transferAmount": amount, "checksum": "x"}]}
        settings = {"PAYMENT_PROVIDER": "pay2s", "PAY2S_TOKEN": "hook-secret"}
        with patch.object(Workspace, "bot_value", lambda work, key: settings.get(key, "")):
            self.assertEqual(hook.post(url, json=transfer(1, order["code"], 40_000), headers={"Authorization": "Bearer wrong"}).status_code, 401)
            answer = hook.post(url, json=transfer(1, order["code"], 40_000), headers={"Authorization": "Bearer hook-secret"})
            self.assertEqual((answer.status_code, answer.json()), (200, {"success": True}))
            hook.post(url, json=transfer(1, order["code"], 40_000), headers={"Authorization": "Bearer hook-secret"})  # a retry
            hook.post(url, json=transfer(2, topup["code"], 50_000), headers={"Authorization": "Bearer hook-secret"})
            self.assertEqual(hook.post(url, json={"x": 1}, headers={"Authorization": "Bearer hook-secret"}).status_code, 400)
        self.assertEqual(self.orders.get(order["code"], 199)["state"], "paid")
        self.assertEqual(self.orders.balance(199), 50_000)
        settings = {"SEPAY_API_TOKEN": "sepay-secret"}  # SePay is the provider when none is picked
        with patch.object(Workspace, "bot_value", lambda work, key: settings.get(key, "")):
            self.assertEqual(hook.post(url, json=transfer(3, order["code"], 1), headers={"Authorization": "Bearer hook-secret"}).status_code, 404)
            second = self.orders.create(199, self.product)
            sepay = transfer(4, second["code"], 40_000)["transactions"][0] | {"transferType": "in"}  # SePay posts one transfer
            self.assertEqual(hook.post("/api/sepay/owner", json=sepay, headers={"Authorization": "Bearer sepay-secret"}).status_code, 401)
            self.assertEqual(hook.post("/api/sepay/owner", json=sepay, headers={"Authorization": "Apikey sepay-secret"}).json(), {"success": True})
        self.assertEqual(self.orders.get(second["code"], 199)["state"], "paid")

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
        self.assertTrue(all(row["seen"] for row in rows))  # when each last wrote to the bot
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
        convert = {"action": "credit", "amount": "14.4", "reference": "ADMIN-" + "c" * 32, "currency": "cny", "cny_rate": "7.2"}
        self.assertEqual(self.post("/api/visitors/199/wallet", convert)["preview"]["amount"], 200)  # 2 USDT in cents
        self.assertEqual(self.orders.balance(199), 80_000)  # a preview writes nothing
        self.post("/api/visitors/199/wallet", convert | {"cny_rate": "0"}, expected=400)
        # USDT goes to the Global bot's USDT wallet, kept apart from the VND one
        self.assertEqual(self.post("/api/visitors/199/wallet", convert | {"currency": "usdt", "amount": "0,5"})["balance"], 50)
        self.post("/api/visitors/199/wallet", convert | {"currency": "usdt", "amount": "1", "action": "debit",
                                                         "reference": "ADMIN-" + "d" * 32}, expected=409)
        self.assertEqual(self.orders.balance(199), 80_000)
        self.assertEqual(self.get("/api/visitors?sort=usdt")["rows"][0]["usdt"], 50)
        self.assertEqual(self.get("/api/visitors?sort=usdt&order=asc")["rows"][-1]["buyer"], 199)
        self.assertEqual(self.get("/api/visitors?sort=usdt")["rows"][0]["currency"], "usdt")  # its last wallet change
        self.assertEqual(self.get("/api/visitors")["rows"][0]["username"], "khach_thu")
        self.get("/api/visitors/999", expected=404)

        # Deposits and the admin's wallet changes are listed with the orders, never as something to deliver.
        waiting = self.orders.create_topup(199, 20_000)
        paid = self.orders.create_topup(199, 50_000)
        self.orders.record_topup(paid["code"], ("entry-paid", 55_000, paid["created"]))
        rows = {row["code"]: row for row in self.get("/api/orders?buyer=199")["rows"]}
        shown = lambda code: tuple(rows[code][key] for key in ("title", "state", "amount", "paid", "entry", "cancellable"))
        self.assertEqual(shown(waiting["code"]), ("Nạp ví", "pending", 20_000, None, True, False))
        self.assertEqual(shown(paid["code"]), ("Nạp ví", "credited", 50_000, 55_000, True, False))
        self.assertEqual(shown(reference), ("Nạp ví bởi Admin", "credited", 90_000, 90_000, True, False))
        self.assertEqual(shown(debit["reference"]), ("Trừ ví bởi Admin", "debited", -10_000, -10_000, True, False))
        self.assertEqual((rows[convert["reference"]]["amount"], rows[convert["reference"]]["paid_label"]), (None, "0.50 USDT"))
        self.assertEqual({row["code"] for row in self.get("/api/orders?state=credited")["rows"]}, {paid["code"], reference, convert["reference"]})
        self.assertEqual(self.get("/api/orders?q=nap+vi")["total"], 4)
        self.assertEqual(self.get("/api/orders?view=waiting")["rows"], [])
        self.assertIn(paid["code"], self.client.get("/api/orders/export").text)

    def test_blocking_top_buyers_and_export(self):
        order = self.paid_order()
        self.orders.finish(self.orders.next_job(), Fulfillment("fulfilled", "user:pass", "P1"))
        top = self.get("/api/visitors?view=top&limit=50")
        self.assertEqual([(row["buyer"], row["orders"]) for row in top["rows"]], [(200, 1)])
        self.assertEqual(top["revenue"], order["amount"])
        self.post("/api/visitors/199/ctv", {"ctv": True})
        self.assertEqual([row["buyer"] for row in self.get("/api/visitors?view=ctv")["rows"]], [199])
        with self.store.db:
            self.store.db.execute("UPDATE bot_customers SET referrer=200, referred=? WHERE user_id=199", (int(time.time()),))
        self.assertEqual({key: value for key, value in self.get("/api/visitors/referrers").items() if key != "month"},
                         {"total": 1, "rows": [{"buyer": 200, "name": "Nguyễn An", "username": "nguyen_an", "invited": 1, "earned": 0}]})
        self.assertEqual(self.get("/api/visitors/referrers?month=2020-01")["total"], 0)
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
        send({"text": "Hello", "scope": "global"}, None, 400)  # this shop has no Global bot
        send({"text": "Chỉ VN", "scope": "vn"})
        self.assertEqual(self.get("/api/broadcasts")["jobs"][0]["bot"], "vn")
        self.assertEqual(self.get("/api/broadcasts")["audience"], {"vn": 2, "global": 0})
        with patch.object(broadcasts_api, "english", return_value="Translated") as translate:
            send({"text": "Tự dịch", "translate": "1"})  # Tự dịch: customers who chose English get the translation
            send({"text": "Không dịch"})
        self.assertEqual(translate.call_count, 1)
        self.assertEqual(self.store.db.execute("SELECT text_en FROM broadcasts WHERE text='Tự dịch'").fetchone()[0], "Translated")

    def test_each_other_source_has_its_key_balance_and_catalog(self):
        self.get("/api/sources", expected=404)  # only the operator
        self.login("fixture", "fixture-password")
        self.assertEqual(len(self.get("/api/sources")), 11)
        self.get("/api/sources/nope", expected=404)
        self.call("PUT", "/api/sources/sson", {"key": "has space in it"}, expected=400)
        self.call("PUT", "/api/wallets/settings", {"bep20": "0x" + "12" * 20, "binance_pay": "", "rate": "25000"})
        read = (Decimal("2.5"), [{"sku": "7", "name": "ChatGPT Plus", "stock": 3, "price": Decimal("4.2")}])
        with patch("app.services.market.fetch_provider", side_effect=CatalogError("Em store (SSON) trả về HTTP 401.")):
            self.call("PUT", "/api/sources/sson", {"key": "wrong-key-123"}, expected=400)
        self.assertFalse(self.get("/api/sources/sson")["key"])
        with patch("app.services.market.fetch_provider", return_value=read):
            self.assertEqual(self.call("PUT", "/api/sources/sson", {"key": "sson-key-123"}), {"products": 1})
        state = self.get("/api/sources/sson")
        self.assertNotIn("sson-key-123", json.dumps(state))
        self.assertEqual((state["key"], state["balance"], state["balance_vnd"], state["currency"]), (True, "2.5", 62_500, "USDT"))
        item = state["items"][0]
        self.assertEqual((item["name"], item["stock"], item["amount"], item["source_price"], item["price"], item["brand"]),
                         ("ChatGPT Plus", 3, "4.2", 105_000, 105_000, "ChatGPT"))
        markup = "/api/sources/sson/markup"
        for wrong in ("", "abc", "-5", "1001", "1.234"):
            self.call("PUT", markup, {"markup": wrong}, expected=400)
        self.call("PUT", "/api/sources/nope/markup", {"markup": "10"}, expected=404)
        self.call("PUT", "/api/sources/main/markup", {"markup": "10"}, expected=400)  # no key saved there
        self.assertEqual(self.call("PUT", markup, {"markup": "12,5"}), {"markup": 1_250})
        state = self.get("/api/sources/sson")
        self.assertEqual((state["markup"], state["items"][0]["price"], state["items"][0]["own_markup"]), (1_250, 118_125, None))
        self.assertEqual(self.call("PUT", f"/api/wallets/source/{item['id']}/price", {"markup": "20%"}), {"price": 126_000})
        self.assertEqual(self.get("/api/sources/sson")["items"][0]["own_markup"], 2_000)
        self.call("PUT", f"/api/wallets/source/{item['id']}/price", {"price": "120.000"})
        self.assertEqual(self.get("/api/wallets/source")["items"], [])  # the main source's tab keeps to its own goods

        self.login("owner", "owner-password")  # a shop finds it in the one market, beside the main source's goods
        self.call("PUT", markup, {"markup": "0"}, expected=404)  # only the operator
        listing = next(row for row in self.get("/api/market/listings") if row["id"] == item["id"])
        self.assertEqual((listing["source"], listing["price"], listing["stock"]), (True, 120_000, 3))
        self.assertNotIn("markup", json.dumps(listing))  # nor what the admin earns on it
        self.assertNotIn("sson", json.dumps(listing).lower())  # nor which supplier the admin buys it from

        with closing(Market(self.registry.root / "market.sqlite3")) as market, market.db:
            market.db.executemany("""
                INSERT INTO trades (reseller, code, listing_id, seller, database, sku, name, quantity, cost, state, created)
                VALUES ('owner', ?, ?, 'fixture', 'source', ?, 'ChatGPT Plus', 1, 120000, 'done', ?)
            """, [("TMS1", item["id"], "sson:7", 1), ("TMS2", 0, "gpt-main", 2), ("TMS3", item["id"], "sson:7", 3)])
            market.db.execute("UPDATE trades SET source_cost=101000 WHERE code='TMS3'")
        trades = json.dumps(self.get("/api/market/trades"))
        self.assertNotIn("sson", trades.lower())
        self.assertNotIn("source_cost", trades)  # nor what the admin paid for it
        self.assertNotIn("101000", trades)

        self.login("fixture", "fixture-password")  # only the operator's list names the supplier, and finds orders by it
        self.assertEqual([(row["code"], row["supplier"], row["source_cost"], row["estimated"], row["sale"])
                          for row in self.get("/api/wallets/trades")["rows"]],
                         [("TMS3", "Em store (SSON)", 101_000, False, None), ("TMS2", "Nguồn chính", None, False, None),
                          ("TMS1", "Em store (SSON)", 105_000, True, None)])
        self.assertEqual([row["code"] for row in self.get("/api/wallets/trades?q=sson")["rows"]], ["TMS3", "TMS1"])
        self.call("PUT", "/api/sources/sson", {"key": "", "forget": True})
        self.assertEqual(self.get("/api/sources/sson")["items"][0]["stock"], 0)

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
        item, = status["items"]
        self.assertEqual((item["source_price"], item["price"], item["own_price"]), (40_000, 40_000, None))
        price = f"/api/wallets/source/{item['id']}/price"
        self.call("PUT", price, {"price": "12"}, expected=400, client=operator)
        self.call("PUT", price, {"price": "52.000"}, expected=404)  # only the admin prices the source
        self.assertEqual(self.call("PUT", price, {"price": "52.000"}, client=operator), {"price": 52_000})
        self.assertEqual(self.call("PUT", price, {"price": ""}, client=operator), {"price": 40_000})  # back to the source price

        self.assertEqual(self.get("/api/products")["products"], [])  # the source is not in the shop until it takes a product
        listing = next(row for row in self.get("/api/market/listings") if row["source"])
        self.assertEqual((listing["bot"], listing["price"], listing["min_price"], listing["stock"]), ("", 40_000, 40_000, 3))
        self.post(f"/api/market/listings/{listing['id']}/resell", {"price": "39.000"}, expected=400)  # under the source price
        # The browser form sends the featured checkbox as "on".
        reference = self.post(f"/api/market/listings/{listing['id']}/resell", {"price": "55.000", "featured": "on"})["ref"]
        sellers = self.get("/api/wallets/source", client=operator)["items"][0]["resellers"]
        self.assertEqual([seller["account"] for seller in sellers], ["owner"])
        # Hidden, it is off the market and out of every shop, but the admin still sees who resells it.
        hide = f"/api/wallets/source/{item['id']}/visibility"
        self.call("PUT", hide, {"hidden": True}, expected=404)  # only the admin
        self.call("PUT", hide, {"hidden": True}, client=operator)
        row = self.get("/api/wallets/source", client=operator)["items"][0]
        self.assertEqual((row["hidden"], len(row["resellers"])), (True, 1))
        self.assertEqual((self.get("/api/market/listings"), self.get("/api/market/reselling"), self.get("/api/products")["products"]),
                         ([], [], []))
        self.post(f"/api/market/listings/{listing['id']}/resell", {"price": "55.000"}, expected=404)
        self.call("PUT", hide, {"hidden": False}, client=operator)
        # Off for one account, the source is gone from its market and its shop, and comes back as it was.
        self.post("/api/users/owner/source", {"shown": False}, expected=404)  # only the admin
        self.call("POST", "/api/users/nobody/source", {"shown": False}, expected=404, client=operator)
        self.call("POST", "/api/users/owner/source", {"shown": False}, client=operator)
        self.assertEqual([row["source"] for row in self.get("/api/users", client=operator) if row["username"] == "owner"], [False])
        self.assertEqual((self.get("/api/market/listings"), self.get("/api/market/reselling"), self.get("/api/products")["products"]),
                         ([], [], []))
        self.assertEqual(self.get("/api/notifications")["events"], [])  # the price edits above are the source's
        self.post(f"/api/market/listings/{listing['id']}/resell", {"price": "55.000"}, expected=404)
        self.call("POST", "/api/users/owner/source", {"shown": True}, client=operator)
        row = self.get("/api/products")["products"][0]
        self.assertEqual((row["ref"], row["source"], row["price"], row["brand"]), (reference, "market", 55_000, "Khác"))
        self.assertEqual([item["ref"] for item in self.get("/api/bot/featured")["featured"]], [reference])

        self.post("/api/notifications/seen")  # the admin's price edits above
        # A price change at the source reaches every shop; this one took the product, so it can stop selling it.
        with patch("app.services.market.fetch_products", return_value=[replace(source[0], amount="45000")]):
            self.assertEqual(self.post("/api/wallets/source/sync", client=operator), {"products": 1})
        events = self.get("/api/notifications")
        self.assertEqual((events["unseen"], events["events"][0]["heading"], events["events"][0]["ref"]), (1, "Sản phẩm đã tự động cập nhật", reference))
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
        # An order tells the admin's source ("", the web shows who to contact) from goods that are not of the market (None).
        self.orders.db.execute("""INSERT INTO bank_orders (code, buyer, product_id, title, amount, cost, created, state, delivery)
                                  VALUES ('TMS0000000000B2', 200, ?, 'Gói GPT', 55000, 0, 1, 'fulfilled', 'acc|pw')""",
                               (MARKET_PREFIX + str(listing["id"]),))
        self.orders.db.commit()
        self.assertEqual([row["seller"] for row in self.get("/api/orders")["rows"] if not row["entry"]], [None, ""])
        self.assertEqual(self.get("/api/orders/TMS0000000000B2")["seller"], "")
        self.store.create_warranty("TMS0000000000B2", 200, "Lỗi")
        self.assertEqual(self.get("/api/warranty")["rows"][0]["seller"], "")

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
        # Quantity promotions: one tier per kind and minimum, prices under the bot price.
        tiers = [{"kind": "percent", "min": "2", "value": "10"}, {"kind": "bonus", "min": "3", "value": "1"},
                 {"kind": "price", "min": "5", "value": "25.000", "usdt": "1"}]
        self.call("PUT", f"/api/products/{reference}/promotions", {"tiers": tiers[:1] * 2}, expected=400)
        self.call("PUT", f"/api/products/{reference}/promotions", {"tiers": [{"kind": "price", "min": "2", "value": "30000"}]},
                  expected=400)
        self.call("PUT", f"/api/products/{reference}/promotions", {"tiers": tiers})
        self.assertEqual(self.get(f"/api/products/{reference}")["promotions"],
                         [{"kind": "percent", "min": 2, "percent": 10}, {"kind": "bonus", "min": 3, "bonus": 1},
                          {"kind": "price", "min": 5, "price": 25_000, "usdt": 100}])
        self.call("PUT", f"/api/products/{reference}", {"name": "Netflix Premium", "price": "35000"})
        self.assertEqual(len(self.get(f"/api/products/{reference}")["promotions"]), 3)  # an edit keeps them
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

    def test_new_product_lists_on_the_market_and_stock_is_managed_in_bulk(self):
        base = {"name": "ChatGPT Plus 1 tháng", "price": "70000", "kind": "manual", "ctv_price": "65000", "usdt_price": "2.7"}
        self.post("/api/products", base | {"market_price": "60000", "market_min_price": "50000"}, expected=400)  # min under price
        reference = self.post("/api/products", base | {"market_price": "60000"})["ref"]
        row = next(row for row in self.get("/api/products")["products"] if row["ref"] == reference)
        self.assertEqual((row["kind"], row["ctv_price"], row["usdt_price"], row["remaining"]), ("manual", 65_000, 270, None))
        mine = self.get("/api/market/mine")["listings"]
        self.assertEqual([(item["price"], item["min_price"]) for item in mine], [(60_000, 60_000)])
        self.assertEqual(row["on_market"], mine[0]["id"])
        # A "manual" product sells on the market too: a reseller's order waits until this shop hands it over.
        self.assertEqual((mine[0]["manual"], mine[0]["stock"]), (True, None))
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            market.resell(mine[0]["id"], "ctv1", "CtvBot")
            market.adjust("ctv1", 100_000, "seed")
            job = {"code": "C1", "quantity": 1, "product_id": MARKET_PREFIX + str(mine[0]["id"])}
            self.assertIs(market.deliver("ctv1", job), WAITING)
        self.assertEqual([(row["bot"], row["code"], row["cost"]) for row in self.get("/api/market/waiting")], [("CtvBot", "C1", 60_000)])
        self.post("/api/market/waiting", {"reseller": "ctv1", "code": "C1", "delivery": " "}, expected=400)
        self.post("/api/market/waiting", {"reseller": "ctv1", "code": "C1", "delivery": "acc|pw"})
        self.post("/api/market/waiting", {"reseller": "ctv1", "code": "C1", "cancel": True}, expected=409)  # already handed over
        self.assertEqual(self.get("/api/market/waiting"), [])
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            self.assertEqual(market.deliver("ctv1", job), "acc|pw")  # the reseller's bot now delivers it
        sku = mine[0]["sku"]
        # So does a slot, with the email of the reseller's customer.
        self.store.set_kind(sku, "slot")
        self.assertEqual([(row["kind"], row["manual"]) for row in self.get("/api/market/mine")["listings"]], [("slot", True)])
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            market.adjust("ctv1", 60_000, "seed")
            job = {"code": "C2", "quantity": 1, "product_id": MARKET_PREFIX + str(mine[0]["id"]),
                   "purchase_data": '{"quantity":1,"customer_email":"a@b.vn"}'}
            self.assertIs(market.deliver("ctv1", job), WAITING)
        self.assertEqual([(row["code"], row["email"]) for row in self.get("/api/market/waiting")], [("C2", "a@b.vn")])
        self.assertEqual(self.get("/api/session")["attention"]["market"], 1)
        self.post("/api/market/waiting", {"reseller": "ctv1", "code": "C2", "delivery": "Đã thêm"})
        self.assertEqual(self.get("/api/market/trades")["rows"][0]["email"], "a@b.vn")
        self.assertEqual(self.get("/api/session")["attention"]["market"], 0)
        self.store.set_kind(sku, "manual")
        self.orders.db.execute("""INSERT INTO bank_orders (code, buyer, product_id, title, amount, cost, created, state)
                                  VALUES ('TMS0000000000A1', 200, ?, 'ChatGPT Plus 1 tháng', 70000, 0, 1, 'manual')""", (OWN_PREFIX + sku,))
        self.orders.db.commit()
        self.assertEqual([row["code"] for row in self.get("/api/orders?view=preorder")["rows"]], ["TMS0000000000A1"])
        self.assertEqual(self.get("/api/orders/counts")["waiting"], 1)
        self.assertEqual(self.post("/api/orders/TMS0000000000A1/complete", {"reply": "acc|pw"}), {})
        self.assertTrue(self.get("/api/orders?view=preorder")["rows"][0]["delivered_at"])

        reference = self.post("/api/products", {"name": "Canva năm", "price": "20000", "items": "a1|p1\na2|p2\na3|p3"})["ref"]
        self.assertIsNone(next(row for row in self.get("/api/products")["products"] if row["ref"] == reference)["on_market"])
        items = {item["content"]: item for item in self.get(f"/api/products/{reference}")["own"]["items"]}
        self.assertTrue(all(item["added"] for item in items.values()))
        first, second = (items[key]["id"] for key in ("a1|p1", "a2|p2"))
        self.call("PUT", f"/api/products/{reference}/items/{first}", {"content": "a2|p2"}, expected=409)  # already there
        self.call("PUT", f"/api/products/{reference}/items/{first}", {"content": "a1|new"})
        self.assertEqual(self.post(f"/api/products/{reference}/items/sold", {"ids": [first, first]}), {"marked": 1})
        self.call("PUT", f"/api/products/{reference}/items/{first}", {"content": "x"}, expected=409)  # sold: kept as it was
        self.assertEqual(self.post(f"/api/products/{reference}/items/remove", {"ids": [first, second, 999]}), {"removed": 1})
        items = self.get(f"/api/products/{reference}")["own"]["items"]
        self.assertEqual(sorted((item["content"], item["hand"]) for item in items), [("a1|new", True), ("a3|p3", False)])
        self.assertEqual(next(row for row in self.get("/api/products")["products"] if row["ref"] == reference)["remaining"], 1)

    def test_a_shop_cancels_an_order_its_market_seller_has_not_handed_over(self):
        seller = ShopStore(self.root / "seller.sqlite3")
        self.addCleanup(seller.close)
        seller.upsert_product("yt", "YouTube 1 năm", 30_000)
        seller.set_kind("yt", "manual")
        market = Market(self.registry.root / "market.sqlite3")
        self.addCleanup(market.close)
        market.put("ctv1", "SellerBot", self.root / "seller.sqlite3", seller.product("yt"), 30_000, 35_000)
        listing = market.listings()[0]["id"]
        market.resell(listing, "owner", "ExampleShopBot")
        market.adjust("owner", 100_000, "seed")
        self.assertEqual([row["kind"] for row in self.get("/api/products")["products"] if row["source"] == "market"], ["manual"])
        product_id = MARKET_PREFIX + str(listing)
        for code in ("TMS0000000000C1", "TMS0000000000C2"):  # the second was bought at a source: no trade waits for a seller
            with self.orders.db:
                self.orders.db.execute("""INSERT INTO bank_orders (code, buyer, product_id, title, amount, cost, created, state, checked_after)
                                          VALUES (?, 200, ?, 'YouTube 1 năm', 40000, 30000, 1, 'supplier_pending', 9999999999)""", (code, product_id))
        job = {"code": "TMS0000000000C1", "quantity": 1, "product_id": product_id}
        self.assertIs(market.deliver("owner", job), WAITING)
        self.assertEqual({row["code"]: (row["manual"], row["cancellable"]) for row in self.get("/api/orders")["rows"]},
                         {"TMS0000000000C1": (True, True), "TMS0000000000C2": (True, False)})
        self.post("/api/orders/TMS0000000000C2/cancel", expected=409)
        self.assertEqual(market.balance("owner"), 70_000)
        self.post("/api/orders/TMS0000000000C1/cancel")
        self.post("/api/orders/TMS0000000000C1/cancel", expected=409)
        self.assertEqual((market.balance("owner"), market.waiting("ctv1")), (100_000, []))
        self.assertIsNone(market.deliver("owner", job))  # the bot refunds its customer on this answer
        self.assertEqual(self.orders.get("TMS0000000000C1", 200)["checked_after"], 0)  # and asks for it right away
        self.assertFalse(self.get("/api/orders/TMS0000000000C1")["cancellable"])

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
            self.orders.db.execute("UPDATE bank_orders SET state='supplier_pending' WHERE code=?", (order["code"],))
        self.assertEqual(self.get("/api/session")["attention"]["orders"], 1)  # a slot the source still works on
        self.assertEqual(self.get("/api/orders?view=waiting")["counts"]["waiting"], 1)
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
        self.call("PUT", "/api/settings/sales", {"referral_amount": "15.000"})  # one dialog keeps the other settings
        sales = self.get("/api/settings/sales")
        self.assertEqual((sales["topup_bonus_percent"], sales["topup_bonus_min"], sales["topup_bonus_until"], sales["restock_notice"],
                          sales["referral_percent"], sales["referral_amount"]), ("10", "100000", "2026-12-31", True, "5", "15000"))
        self.assertFalse(sales["market_notice"])
        self.call("PUT", "/api/settings/sales", {"market_notice": True, "restock_notice": False})
        sales = self.get("/api/settings/sales")
        self.assertEqual((sales["market_notice"], sales["restock_notice"], sales["referral_amount"]), (True, False, "15000"))
        self.store.create_stock_notice("own:nf", "Netflix", 3)
        self.assertEqual(self.store.broadcast_work()["added"], 3)
        self.assertEqual(self.get("/api/broadcasts")["jobs"], [])  # only what the shop wrote is listed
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
        for reference in (gpt, own):
            self.post("/api/bot/featured", {"action": "add", "product": reference})
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + "gpt", OWN_PREFIX + "netflix"])
        self.post("/api/bot/featured", {"action": "up", "product": own})
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + "netflix", OWN_PREFIX + "gpt"])
        picks = [pick["text"] for pick in self.get("/api/bot/featured")["preview"]["picks"]]
        self.assertEqual(picks, ["Netflix 1 tháng | 30k | 📦 1", "Gói GPT | 40k | 📦 3"])  # as the bot's buttons show them
        self.post("/api/bot/featured", {"action": "move", "product": gpt, "position": 1})  # dragged to the top
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + "gpt", OWN_PREFIX + "netflix"])
        self.post("/api/bot/featured", {"action": "remove", "product": gpt})
        self.assertEqual(self.orders.featured(), [OWN_PREFIX + "netflix"])
        self.post("/api/bot/featured", {"action": "add", "product": "0" * 24}, expected=404)
        self.post("/api/bot/featured", {"action": "up", "product": gpt}, expected=400)

        # Thiết kế folder: the menu rows, folder names and moving a product, as the bot reads them.
        page = self.get("/api/bot/folders")
        self.assertEqual([[folder["key"] for folder in row] for row in page["rows"]], [["netflix", "other"]])
        self.assertEqual({item["name"]: item["folder"] for item in page["products"]}, {"Netflix 1 tháng": "netflix", "Gói GPT": "other"})
        self.call("PUT", "/api/bot/folders", {"rows": [["f1"], ["other", "netflix"]], "names": {"f1": "🔥 Hot", "netflix": "Phim"}})
        self.post("/api/bot/folders/assign", {"product": gpt, "folder": "f1"})
        self.assertEqual(folder_design(self.store.settings())[2], {OWN_PREFIX + "gpt": "f1"})
        page = self.get("/api/bot/folders")
        self.assertEqual([[folder["label"] for folder in row] for row in page["rows"]], [["🔥 Hot"], ["Phim"]])  # Khác is empty now
        self.post("/api/bot/folders/assign", {"product": gpt, "folder": "f9"}, expected=400)
        # A folder's animated icon and the order of its products.
        self.call("PUT", "/api/bot/folders", {"rows": [["f1"], ["other", "netflix"]], "names": {"f1": "🔥 Hot", "netflix": "Phim"},
                                              "icons": {"f1": "netflix"}})
        self.call("PUT", "/api/bot/folders", {"rows": [["f1"]], "names": {"f1": "🔥 Hot"}, "icons": {"f1": "nope"}}, expected=400)
        self.post("/api/bot/folders/order", {"folder": "f1", "products": [gpt, own]})
        self.post("/api/bot/folders/order", {"folder": "f1", "products": ["0" * 24]}, expected=404)
        self.post("/api/bot/folders/order", {"folder": "f9", "products": []}, expected=400)
        page = self.get("/api/bot/folders")
        self.assertEqual((page["rows"][0][0]["icon"], page["rows"][0][0]["brand"], page["order"]["f1"]), ("netflix", "Netflix", [gpt, own]))
        self.assertEqual(folder_look(self.store.settings()), ({"f1": "netflix"}, {"f1": [OWN_PREFIX + "gpt", OWN_PREFIX + "netflix"]}))
        self.call("PUT", "/api/bot/folders", {"rows": [["f2"]], "names": {}}, expected=400)  # a folder needs a name
        self.call("PUT", "/api/bot/folders", {"rows": [["netflix", "other", "gemini", "canva", "capcut"]], "names": {}}, expected=400)
        self.call("PUT", "/api/bot/folders", {"rows": [["netflix"]], "names": {}})  # removing f1 sends GPT back to its brand
        self.assertEqual(folder_design(self.store.settings())[2], {})
        self.assertEqual(folder_look(self.store.settings()), ({}, {}))  # f1 is gone with its icon and order
        self.post("/api/bot/folders/reset", {})
        self.assertEqual(folder_design(self.store.settings())[0], [])

    def test_visitors_are_counted_for_each_bot(self):
        self.assertEqual(self.get("/api/visitors")["counts"], {"vn": 2, "global": 0})
        self.store.remember_customer({"id": 200, "first_name": "An"}, GLOBAL_BOT)  # uses both bots
        self.store.remember_customer({"id": 300, "first_name": "Ann"}, GLOBAL_BOT)
        self.assertEqual(self.get("/api/visitors")["counts"], {"vn": 2, "global": 2})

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
        self.post(f"/api/market/listings/{listing}/resell", {"auto_update": "false", "name": ""}, expected=400)  # needs a name
        reference = self.post(f"/api/market/listings/{listing}/resell",
                              {"auto_update": "false", "name": "Netflix của shop", "description": "Riêng", "trust": "on"})["ref"]
        row = self.get("/api/market/reselling")[0]
        self.assertEqual((row["display_name"], row["own"]["description"], row["trust"]), ("Netflix của shop", "Riêng", True))
        self.call("PUT", f"/api/market/listings/{listing}/resell", {"price": "35.000"})  # follow the seller again, no trust
        row = self.get("/api/market/reselling")[0]
        self.assertEqual((row["display_name"], row["trust"]), ("Netflix chợ", False))
        product_id = MARKET_PREFIX + str(listing)
        self.assertEqual(self.orders.offer(product_id)["sale_price"], 35_000)  # starts at the seller's minimum
        row = next(row for row in self.get("/api/products")["products"] if row["ref"] == reference)
        self.assertEqual((row["source"], row["bot"], row["brand"]), ("market", "OtherBot", "Netflix"))
        self.assertEqual(self.get(f"/api/products/{reference}")["market"]["min_price"], 35_000)
        self.call("PUT", f"/api/products/{reference}", {"sale_price": "34000"}, expected=400)
        self.call("PUT", f"/api/products/{reference}", {"sale_price": "45000"})
        # A promotion may not take the price under the seller's minimum, free units included.
        self.call("PUT", f"/api/products/{reference}/promotions", {"tiers": [{"kind": "percent", "min": "1", "value": "30"}]},
                  expected=400)
        self.call("PUT", f"/api/products/{reference}/promotions", {"tiers": [{"kind": "bonus", "min": "1", "value": "1"}]},
                  expected=400)
        bonus = {"kind": "bonus", "min": "5", "value": "1"}  # 37.500 each, but 30.000 with 20% off as well
        self.call("PUT", f"/api/products/{reference}/promotions", {"tiers": [bonus]})
        self.call("PUT", f"/api/products/{reference}/promotions", {"tiers": [bonus, {"kind": "percent", "min": "1", "value": "20"}]},
                  expected=400)
        self.call("PUT", f"/api/products/{reference}/promotions", {"tiers": [{"kind": "percent", "min": "1", "value": "20"}]})
        row = next(row for row in self.get("/api/products")["products"] if row["ref"] == reference)
        self.assertEqual((row["price"], len(row["promotions"])), (36_000, 1))  # the bot price of one unit after 20% off
        resold = self.get("/api/market/reselling")
        self.assertEqual([(row["price"], row["sale_price"]) for row in resold], [(30_000, 45_000)])
        self.post("/api/market/listings/999/resell", expected=404)
        # The shop's own name, brand, description and guide for what it resells; the seller's listing stays as it is.
        change = {"name": "Netflix riêng tư", "category": "Spotify", "description": "Mô tả shop", "guide": "Hướng dẫn shop", "price": "48.000"}
        self.call("PUT", f"/api/market/listings/{listing}/resell", change | {"price": "34.000"}, expected=400)
        self.call("PUT", f"/api/market/listings/{listing}/resell", change | {"category": "Không có"}, expected=400)
        self.call("PUT", f"/api/market/listings/{listing}/resell", change)
        row = self.get("/api/market/reselling")[0]
        self.assertEqual((row["display_name"], row["name"], row["brand"], row["own"]["guide"], row["sale_price"]),
                         ("Netflix riêng tư", "Netflix chợ", "Spotify", "Hướng dẫn shop", 48_000))
        long = {"name": "❤️\u200d🔥 " + "n" * 170, "price": "48.000", "description": "m" * 5000, "guide": "h" * 15_000}
        self.call("PUT", f"/api/market/listings/{listing}/resell", long)  # sellers' and sources' texts are often this long
        self.assertEqual(self.get("/api/market/reselling")[0]["own"]["description"], "m" * 5000)
        self.call("PUT", f"/api/market/listings/{listing}/resell", long | {"guide": "h" * 20_001}, expected=400)
        self.call("PUT", f"/api/market/listings/{listing}/resell", {"price": "48.000"})  # empty fields: the seller's again
        self.assertEqual(self.get("/api/market/reselling")[0]["display_name"], "Netflix chợ")

        # A price at a margin follows the seller's, on the web as in the bot, until a fixed one is set again.
        change = lambda expected=200, **body: self.call("PUT", f"/api/market/listings/{listing}/resell", body, expected=expected)
        prices = lambda: [(row["sale_price"], row["margin"]) for row in self.get("/api/market/reselling")]
        change(400, margin_kind="percent", margin="abc")
        change(400, margin_kind="amount", margin="-5")
        change(400, margin_kind="other", margin="5")
        change(margin_kind="percent", margin="50", usdt_price="9")
        self.assertEqual((prices(), self.orders.offer(product_id)["usdt_price"]), ([(45_000, "percent:5000")], None))
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            market.put("other", "OtherBot", database, seller.product("nf"), 40_000, 45_000)
        self.assertEqual(self.get(f"/api/products/{reference}")["sale_price"], 60_000)
        self.call("PUT", f"/api/products/{reference}", {"sale_price": "50.000", "limit": "5"})  # the page's price is not taken
        self.assertEqual(prices(), [(60_000, "percent:5000")])
        change(margin_kind="amount", margin="30.000")
        self.assertEqual(prices(), [(70_000, "amount:30000")])
        change(price="48.000")
        self.assertEqual(prices(), [(48_000, None)])
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            market.put("other", "OtherBot", database, seller.product("nf"), 30_000, 35_000)
        self.call("DELETE", f"/api/market/listings/{listing}/resell")
        self.post(f"/api/market/listings/{listing}/resell", {"margin_kind": "percent", "margin": "12,5", "price": "1"})
        self.assertEqual(prices(), [(35_000, "percent:1250")])  # not under the seller's minimum
        change(price="48.000")

        self.store.upsert_product("own", "Canva năm", 20_000)
        self.assertEqual([choice["sku"] for choice in self.get("/api/market/mine")["choices"]], ["own"])
        self.post("/api/market/listings", {"sku": "own", "price": "20000", "min_price": "10000"}, expected=400)
        self.post("/api/market/listings", {"sku": "nope", "price": "20000", "min_price": "25000"}, expected=400)
        self.post("/api/market/listings", {"sku": "own", "price": "20000", "min_price": "25000"})
        mine = self.get("/api/market/mine")
        self.assertEqual([(row["name"], row["price"], row["min_price"]) for row in mine["listings"]], [("Canva năm", 20_000, 25_000)])
        self.assertEqual(mine["choices"], [])
        own_listing = mine["listings"][0]["id"]
        # The seller edits the product and its market prices in one go.
        edit = {"name": "Canva Pro năm", "price": "21.000", "min_price": "26.000", "kind": "account", "description": "Dùng riêng", "guide": "Đăng nhập"}
        self.call("PUT", f"/api/market/listings/{own_listing}", edit | {"min_price": "20.000"}, expected=400)
        self.call("PUT", f"/api/market/listings/{listing}", edit, expected=403)  # someone else's listing
        self.call("PUT", f"/api/market/listings/{own_listing}", edit)
        row = self.get("/api/market/mine")["listings"][0]
        self.assertEqual((row["name"], row["price"], row["min_price"], row["own"]["guide"], self.store.product("own")["name"]),
                         ("Canva Pro năm", 21_000, 26_000, "Đăng nhập", "Canva Pro năm"))
        mine = next(row for row in self.get("/api/market/listings") if row["id"] == own_listing)
        self.assertEqual((mine["mine"], mine["resold"]), (True, False))  # listed for everyone, marked as its own
        # An edit on the product's own page reaches the market too, at the same market prices.
        self.call("PUT", f"/api/products/{source_ref(OWN_PREFIX + 'own')}", {"name": "Canva 12 tháng", "price": "30000", "guide": "Đổi mật khẩu"})
        row = self.get("/api/market/mine")["listings"][0]
        self.assertEqual((row["name"], row["price"], row["min_price"]), ("Canva 12 tháng", 21_000, 26_000))
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            detail = market.db.execute("SELECT detail FROM changes ORDER BY id DESC").fetchone()[0]
        self.assertIn(["Hướng dẫn sử dụng", "Đăng nhập", "Đổi mật khẩu"], json.loads(detail))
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
        self.post("/api/users/owner/wallet", {"action": "deposit", "amount": "50000"}, expected=400)  # a credit by hand needs a reason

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
        self.post("/api/users/owner/wallet", {"action": "withdrawal", "amount": "300000", "note": "x"}, expected=400)  # more than it holds
        self.post("/api/users/owner/wallet", {"action": "withdrawal", "amount": "80000"}, expected=400)  # the account must be told why
        self.post("/api/users/owner/wallet", {"action": "bonus", "amount": "30000", "note": "x"}, expected=400)
        self.assertEqual(self.post("/api/users/owner/wallet", {"action": "deposit", "amount": "30.000", "note": "TxID quá hạn"})["balance"], 280_000)
        self.assertEqual(self.post("/api/users/owner/wallet", {"action": "withdrawal", "amount": "80000", "note": "Cộng nhầm"})["balance"], 200_000)
        self.assertEqual(self.get("/api/users")[0]["balance"], 200_000)
        self.assertEqual([(entry["kind"], entry["note"]) for entry in self.get("/api/users/owner")["wallet"]["history"]][:2],
                         [("Trừ ví chợ", "Cộng nhầm"), ("Nạp ví chợ", "TxID quá hạn")])
        self.assertEqual(self.get("/api/session")["attention"], {"deposits": 0})

        self.login("owner", "owner-password")
        events = self.get("/api/notifications")["events"]  # newest first, but these may share a second
        self.assertEqual(sorted(event["text"] for event in events if not event["seen"])[-1], "Đã trừ 80.000 ₫ khỏi ví chợ của bạn. Lý do: Cộng nhầm")
        self.assertEqual((len(events), self.get("/api/session")["attention"]["notifications"]), (3, 3))
        self.post("/api/notifications/seen")
        self.assertEqual(self.get("/api/session")["attention"]["notifications"], 0)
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
        with closing(Market(self.registry.root / "market.sqlite3")) as market, market.db:  # one logged before both texts were kept
            market.db.execute("INSERT INTO changes (listing_id, note, created) VALUES (?, ?, ?)",
                              (listing["id"], "Tên: A · 1 → B · Giá chợ: 1 → 2 · Đổi mô tả", int(time.time())))
        notice = self.get("/api/notifications")
        self.assertEqual([event["changes"] for event in notice["events"] if event["changes"]],
                         [[["Tên", "A · 1", "B"], ["Giá chợ", "1", "2"], ["Mô tả", None, None]], [["Giá chợ", "30.000", "31.000"]]])
        self.assertEqual((notice["unseen"], notice["events"][0]["heading"], notice["events"][0]["ref"]),
                         (3, "Sản phẩm đã tự động cập nhật", source_ref(MARKET_PREFIX + str(listing["id"]))))
        self.post("/api/notifications/seen")
        self.assertEqual(self.get("/api/session")["attention"]["notifications"], 0)
        row = trades["rows"][0]
        self.assertEqual((row["seller_bot"], row["buyer_bot"], row["balance_after"], row["state_label"]),
                         ("SellerBot", "ExampleShopBot", 100_000 - 31_000, "Hoàn tất"))
        self.assertEqual(self.get("/api/market/holds?side=sold"), [])  # this shop sold nothing through the market

        code = self.store.create_warranty(order["code"], 200, "Lỗi")
        self.post(f"/api/warranty/{code}/reply", {"reply": "Hoàn tiền", "outcome": "refunded"})
        self.assertEqual(self.get("/api/market/wallet")["balance"], 100_000 - 31_000 + 15_500)  # the held half came back
        # The buyer sees what is held per order and may release it to the seller early.
        self.orders.record_topup(self.orders.create_topup(200, 45_000)["code"], ("t2", 45_000, 0))
        _, second = self.orders.create_wallet_order(200, product, 45_000, None)
        with closing(Market(self.registry.root / "market.sqlite3")) as market:
            self.assertEqual(market.deliver("owner", {"code": second["code"], "quantity": 1, "product_id": product.product_id}), "a2|p")
        holds = self.get("/api/market/holds")
        self.assertEqual([(row["code"], row["state"], row["amount"], row["paid"], row["left"], row["refunded"], row["bot"]) for row in holds],
                         [(second["code"], "held", 15_500, 15_500, 15_500, 0, "SellerBot"),
                          (order["code"], "refunded", 15_500, 15_500, 0, 15_500, "SellerBot")])
        self.post("/api/market/holds/release", {"code": order["code"]}, expected=409)  # refunded, nothing held
        self.assertEqual(self.post("/api/market/holds/release", {"seller": "ctv1"})["released"], 1)
        self.assertEqual(self.get("/api/market/holds")[0]["state"], "released")
        self.assertEqual(self.get("/api/revenue?source=market")["lifetime_profit"], 14_000)  # only the order still paid
        self.assertEqual(next(row for row in self.get("/api/market/listings") if row["id"] == listing["id"])["seller_sold"], 2)

        self.get("/api/wallets/trades", expected=404)  # only the operator sees every shop's orders
        self.login("fixture", "fixture-password")
        self.assertIn(("Nhập hàng chợ", -31_000, "owner:" + order["code"]),  # an entry without a note names its order
                      [(row["kind"], row["delta"], row["note"]) for row in self.get("/api/users/owner")["wallet"]["history"]])
        orders = self.get("/api/wallets/trades")
        self.assertEqual([(row["code"], row["reseller"], row["reseller_bot"], row["seller"], row["seller_bot"], row["cost"], row["supplier"])
                          for row in orders["rows"]],
                         [(code, "owner", "ExampleShopBot", "ctv1", "SellerBot", 31_000, "Kho người bán") for code in (second["code"], order["code"])])
        self.assertEqual([(row["source_cost"], row["sale"]) for row in orders["rows"]], [(None, 45_000)] * 2)
        self.assertEqual((orders["totals"]["done"], orders["totals"]["taking"], orders["more"]),
                         ({"count": 2, "cost": 62_000}, {"count": 0, "cost": 0}, False))
        self.assertNotIn("a1|p", str(orders))  # the accounts handed over stay with the shops
        self.assertEqual([row["code"] for row in self.get("/api/wallets/trades?q=" + order["code"])["rows"]], [order["code"]])
        self.assertEqual(len(self.get("/api/wallets/trades?q=NETFLIX%20rieng&state=done")["rows"]), 2)
        self.assertEqual(self.get("/api/wallets/trades?state=failed")["rows"], [])
        self.assertEqual(self.get("/api/wallets/trades?page=2")["rows"], [])
        wallets = self.get("/api/wallets")
        self.assertEqual([(row["state"], row["amount"]) for row in wallets["holds"]], [("refunded", 15_500), ("released", 15_500)])
        self.assertEqual(wallets["hold"], {"percent": 50, "days": 7})
        self.post("/api/wallets/trusted/ctv1", {"trusted": True})
        self.post("/api/wallets/trusted/nobody", {"trusted": True}, expected=404)
        self.assertTrue(next(row for row in self.get("/api/wallets")["balances"] if row["username"] == "ctv1")["trusted"])
        self.post("/api/wallets/holds/release", {}, expected=400)
        self.assertEqual(self.post("/api/wallets/holds/release", {"seller": "ctv1"})["released"], 0)

    def test_an_account_charged_for_the_web_is_closed_until_its_transfer_is_found(self):
        operator, address = self.new_client(), "0x" + "12" * 20
        self.login("fixture", "fixture-password", client=operator)
        charge = lambda charged, **options: self.post("/api/users/owner/fee", {"charged": charged}, client=operator, **options)
        charge(True, expected=400)  # nowhere to send the fee yet
        self.call("PUT", "/api/wallets/settings", {"bep20": address, "binance_pay": "", "rate": "26000"}, client=operator)
        self.post("/api/users/owner/fee", {"charged": False}, expected=404)  # only the admin
        self.post("/api/users/owner/fee/paid", expected=404)
        self.post("/api/fee", {"txid": "ab" * 32}, expected=409)  # not charged
        self.assertFalse(self.get("/api/session")["fee_due"])

        charge(True)
        session = self.get("/api/session")
        self.assertEqual((session["fee_due"], session["attention"]), (True, {}))
        for method, path in (("GET", "/api/products"), ("GET", "/api/bot"), ("GET", "/api/market/wallet"), ("GET", "/api/security"),
                             ("POST", "/api/market/deposits"), ("POST", "/api/security/logout-others")):
            self.call(method, path, {} if method == "POST" else None, expected=402)
        self.assertEqual(self.get("/api/users", client=operator)[0]["fee"], {"paid_until": 0, "due": True})  # the admin is never closed
        fee = self.get("/api/fee")
        self.assertEqual((fee["amount"], fee["days"], fee["usdt"], fee["bep20"], fee["payments"]), (200_000, 30, "7.7 USDT", address, []))
        self.post("/api/fee", {"txid": "0x12"}, expected=400)
        self.assertEqual(self.login("owner", "owner-password").json()["fee_due"], True)  # signing in again does not open it

        now = int(time.time())
        def chain(units, stamp=now, blocks="0x30"):
            log = {"address": deposit_check.USDT_BEP20, "data": hex(units * deposit_check.WEI_PER_UNIT),
                   "topics": [deposit_check.TRANSFER, "0x" + "0" * 24 + "99" * 20, "0x" + "0" * 24 + address[2:]]}
            answers = {"eth_getTransactionReceipt": {"status": "0x1", "blockNumber": "0x10", "logs": [log]}, "eth_blockNumber": blocks,
                       "eth_getBlockByNumber": {"timestamp": hex(stamp)}}
            with patch.object(deposit_check, "rpc", side_effect=lambda method, *_: answers[method]):
                approve_deposits(self.registry.root)
            return self.get("/api/fee")["payments"][0]["state"], self.get("/api/session")["fee_due"]
        self.post("/api/fee", {"txid": "AB" * 32})
        self.post("/api/fee", {"txid": "0x" + "ab" * 32}, expected=400)  # the same transfer again
        self.assertEqual(self.get("/api/session", client=operator)["attention"], {"deposits": 1})
        self.assertEqual(chain(7_700_000, blocks="0x11"), ("pending", True))  # too few confirmations yet
        self.assertEqual(chain(7_690_000), ("rejected", True))  # a cent short
        self.post("/api/fee", {"txid": "ab" * 32})
        self.assertEqual(chain(7_700_000, now - 2 * 86400), ("rejected", True))  # an old transfer to the same address
        self.post("/api/fee", {"txid": "ab" * 32})
        self.assertEqual(chain(7_700_000), ("approved", False))
        self.get("/api/products")
        self.post("/api/fee", {"txid": "cd" * 32}, expected=409)
        wallet = self.get("/api/market/wallet")
        self.assertEqual((wallet["balance"], wallet["history"]), (0, []))  # the fee is not wallet money
        self.assertEqual((wallet["deposits"][0]["fee"], wallet["deposits"][0]["state_label"]), (True, "Đã nhận phí"))
        paid_until = self.get("/api/users/owner", client=operator)["fee"]["paid_until"]
        self.assertAlmostEqual(paid_until, now + 30 * 86400, delta=10)

        with closing(Market(self.registry.root / "market.sqlite3")) as market, market.db:  # the days run out
            market.db.execute("UPDATE fees SET paid_until=?", (now - 1,))
        self.get("/api/products", expected=402)
        self.post("/api/users/owner/fee/paid", client=operator)
        self.get("/api/products")
        with closing(Market(self.registry.root / "market.sqlite3")) as market, market.db:
            market.db.execute("UPDATE fees SET paid_until=?", (now - 1,))
        self.get("/api/products", expected=402)
        charge(False)
        self.get("/api/products")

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

