"""Partner API: a customer buys from the shop with its wallet through an API key, taken in the bot (/api) or given by
the shop (Người truy cập bot). Documented for customers at /api-docs (frontend/src/pages/ApiDocs.tsx).

The key names the shop ("<shop account>.<secret>") and one wallet: the VND wallet of the shop's bot or the USDT wallet of
its Global bot. The shop's bot hands the order over as it does a Telegram order, and the customer reads the delivery here
or in the bot. Every refusal has a stable code in "error" beside the Vietnamese "detail".
"""

from collections import Counter
from dataclasses import replace
import json
import re
from threading import Lock
from time import time
from types import SimpleNamespace

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.services.market import provider_kind
from app.services.payments.sepay_orders import BankOrders, SupplierFundsUnavailable, promotions, usdt_cents
from app.services.supplier import (
    MARKET_PREFIX, OWN_PREFIX, CatalogError, accepts_quantity, fetch_balance, purchase_fields, source_ref, valid_purchase_input,
)

from .common import brand_label, is_hidden, stock_json
from .context import Workspace

router = APIRouter(prefix="/partner")
MAX_QUANTITY = 1000
STATES = {"pending": "Chờ thanh toán", "paid": "Đang xử lý", "sending": "Đang xử lý", "supplier_pending": "Đang xử lý",
          "awaiting_supplier_funds": "Đang xử lý", "manual": "Đang xử lý", "fulfilled": "Đã giao", "review": "Chờ shop kiểm tra",
          "refunded": "Đã hoàn tiền", "expired": "Hết hạn", "cancelled": "Đã hủy"}
# what a customer's program acts on; every other state is "processing"
STATUSES = {"pending": "pending", "fulfilled": "completed", "refunded": "refunded", "expired": "cancelled", "cancelled": "cancelled"}
REFERENCE = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
LIMITS = {"read": 300, "products": 60, "buy": 60}  # calls a minute per key; the catalog costs the most to put together
calls, calls_lock = Counter(), Lock()


class ApiError(HTTPException):
    def __init__(self, status, code, message, headers=None):
        super().__init__(status, message, headers)
        self.code = code


def refuse(status, code, message, headers=None):
    raise ApiError(status, code, message, headers)


class Purchase(BaseModel):
    product: str = Field(max_length=40)
    quantity: int | None = Field(None, ge=1, le=MAX_QUANTITY)  # the product's min_quantity when left out
    inputs: dict[str, str | list[str]] = Field(default_factory=dict, max_length=10)
    client_order_id: str | None = Field(None, max_length=80)
    max_amount: float | None = Field(None, ge=0)


def customer(request: Request, kind="read"):
    """(workspace, customer row, currency) of the API key in X-API-Key or Authorization: Bearer; 401 for a missing,
    unknown or blocked one, 429 past its calls a minute."""
    key = request.headers.get("x-api-key") or request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    shop, _, secret = key.rpartition(".")
    if not shop or not secret or len(key) > 200:
        refuse(401, "unauthorized", "API key không hợp lệ.")
    work = Workspace(request.app.state.site, SimpleNamespace(username=shop, is_admin=False), "")
    if not work.has_shop or not work.database.is_file():
        refuse(401, "unauthorized", "API key không hợp lệ.")
    with work.store() as store:
        found = store.customer_by_key(key)
        if found is None or store.db.execute("SELECT 1 FROM bot_blocked WHERE user_id=?", (found[0]["user_id"],)).fetchone():
            refuse(401, "unauthorized", "API key không hợp lệ.")
    minute, seconds = divmod(int(time()), 60)
    with calls_lock:
        for old in [entry for entry in calls if entry[0] != minute]:
            del calls[old]
        calls[minute, key, kind] += 1
        count = calls[minute, key, kind]
    if count > LIMITS[kind]:
        refuse(429, "rate_limited", "Bạn gọi quá nhanh, hãy thử lại sau ít giây.", {"Retry-After": str(60 - seconds)})
    return work, *found


def books(work, store, currency):
    """The shop's orders and wallets in the key's currency."""
    return BankOrders(store, currency, work.usdt_rate() or 0) if currency == "usdt" else BankOrders(store)


def money(amount, orders):
    """An amount as the API shows it: VND, or USDT with cents."""
    return amount if orders.currency == "vnd" or amount is None else amount / 100


def sellable(work, store, orders):
    """What the shop's bot sells, sold out goods included: [(product, own row or market listing)]."""
    items, own, resold, _ = work.shop_products(store)
    offers, result = orders.offers(), []
    for product in items:
        offer, listing = offers.get(product.product_id), resold.get(product.product_id)
        # As in the bot: market goods sell only at a price the shop set, never under the seller's minimum.
        if is_hidden(product, offer, own) or (listing and (not offer or (offer["sale_price"] or 0) < listing["min_price"])):
            continue
        row = own.get(product.product_id)
        result.append((replace(product, description=row["description"]) if row else product, row or listing))
    return result


def chosen(reference, work, store, orders):
    found = next((entry for entry in sellable(work, store, orders) if source_ref(entry[0].product_id) == reference), None)
    return found or refuse(404, "product_not_found", "Không tìm thấy sản phẩm.")


def quantities(product):
    fixed = product.purchase_requirements.get("quantityFixed", 1)
    return fixed, MAX_QUANTITY if accepts_quantity(product) else fixed


def product_json(product, row, orders, buyer):
    offer = orders.offer(product.product_id, buyer)
    # a sold out product keeps its price
    price = orders.price(replace(product, available=None), None, buyer)
    if price is None:
        return None
    least, most = quantities(product)
    stock = orders.remaining(product, offer)
    tiers = []
    for tier in sorted(promotions(offer), key=lambda tier: (tier["min"], tier["kind"])):
        value = tier[tier["kind"]]
        if tier["kind"] == "price" and orders.currency == "usdt":
            value = money(tier.get("usdt") or usdt_cents(value, orders.rate), orders)
        tiers.append({"min_quantity": tier["min"], tier["kind"]: value})
    return {"id": source_ref(product.product_id), "name": product.name, "description": product.description,
            "category": brand_label(product, row), "type": product.group, "price": money(price, orders), "currency": orders.currency,
            "stock": stock_json(stock), "in_stock": stock >= least, "min_quantity": least, "max_quantity": most,
            # delivered by itself within moments, or worked on by a person after it is paid
            "instant": product.group == "account" and product.available is not None,
            "inputs": purchase_fields(product), "promotions": tiers}


def check_quantity(product, quantity):
    """The quantity BankOrders takes: None for a product sold in one fixed number."""
    least, most = quantities(product)
    if quantity is not None and not least <= quantity <= most:
        refuse(400, "invalid_quantity", f"Số lượng cần từ {least} đến {most}." if least < most else f"Sản phẩm này chỉ bán số lượng {least}.")
    return (quantity or least) if least < most else None


def supplier_balance(work, product):
    """What must cover a market product now, for BankOrders.require_supplier_funds, as the bot checks it before it takes a
    customer's money: the shop's market wallet, and for the admin's source goods the balance at the source too. None for
    the shop's own stock."""
    if not product.product_id.startswith(MARKET_PREFIX):
        return None
    with work.market() as market:
        balance = [(market.balance(work.account.username), None)]
        if listing := market.source_listing(product.product_id):
            kind = provider_kind(listing["sku"])
            balance.append((market.provider_balance(kind) if kind else fetch_balance(market.source_settings()["key"]),
                            market.bought_at(kind)))
    return balance


def usage_guide(work, store, product_id):
    """The usage guide the bot sends with a delivered order."""
    if product_id.startswith(OWN_PREFIX):
        row = store.product(product_id.removeprefix(OWN_PREFIX))
        return row["guide"] if row else ""
    number = product_id.removeprefix(MARKET_PREFIX)
    if product_id.startswith(MARKET_PREFIX) and number.isdigit():
        with work.market() as market:
            return market.guide(int(number), work.account.username)
    return ""


def delivered_items(delivery, quantity):
    """The delivery one account per entry, or whole when it does not split into the quantity bought."""
    for separator in ("\n\n", "\n"):
        parts = [part.strip() for part in delivery.split(separator) if part.strip()]
        if len(parts) == quantity:
            return parts
    return [delivery]


def order_summary(row, reference, orders):
    return {"code": row["code"], "client_order_id": reference, "product_id": source_ref(row["product_id"]), "product": row["title"],
            "quantity": row["quantity"], "amount": money(row["charged"] or row["amount"], orders), "currency": orders.currency,
            "status": STATUSES.get(row["state"], "processing"), "state": row["state"],
            "state_label": STATES.get(row["state"], row["state"]), "created": row["created"], "delivered_at": row["delivered_at"]}


def order_json(row, work, store, orders):
    reference = orders.db.execute("SELECT reference FROM api_orders WHERE order_code=?", (row["code"],)).fetchone()
    done = row["state"] == "fulfilled" and row["delivery"]
    inputs = json.loads(row["purchase_data"])
    inputs.pop("quantity", None)
    return order_summary(row, reference and reference[0], orders) | {
        "inputs": inputs, "delivery": row["delivery"] if done else None,
        "items": delivered_items(row["delivery"], row["quantity"]) if done else [],
        "guide": usage_guide(work, store, row["product_id"]) if done else ""}


@router.get("/me")
def me(request: Request):
    work, buyer, currency = customer(request)
    with work.store() as store:
        orders = books(work, store, currency)
        return {"customer": buyer["user_id"], "name": buyer["display_name"], "shop": work.workspace_name()[0], "ctv": bool(buyer["ctv"]),
                "balance": money(orders.balance(buyer["user_id"]), orders), "currency": currency}


@router.get("/products")
def products(request: Request):
    """What the shop's bot sells, at the customer's own price (CTV price, promotions)."""
    work, buyer, currency = customer(request, "products")
    with work.store() as store:
        orders = books(work, store, currency)
        found = [product_json(product, row, orders, buyer["user_id"]) for product, row in sellable(work, store, orders)]
    return [item for item in found if item]


@router.get("/products/{reference}")
def product(reference: str, request: Request, quantity: int | None = Query(None, ge=1, le=MAX_QUANTITY)):
    """One product; with a quantity also what that many cost now and the units given on top."""
    work, buyer, currency = customer(request, "products")
    with work.store() as store:
        orders = books(work, store, currency)
        item, row = chosen(reference, work, store, orders)
        result = product_json(item, row, orders, buyer["user_id"]) or refuse(404, "product_not_found", "Không tìm thấy sản phẩm.")
        if quantity is not None:
            count = check_quantity(item, quantity)
            amount = orders.price(item, count, buyer["user_id"]) if result["in_stock"] else None
            result["quote"] = {"quantity": quantity, "amount": money(amount, orders),
                               "bonus": orders.bonus(item, count, orders.offer(item.product_id, buyer["user_id"])) if amount is not None else 0}
        return result


@router.post("/orders", status_code=201)
def buy(body: Purchase, request: Request, response: Response):
    """Buy with the wallet; the bot hands the order over in a moment. Read it with GET /orders/{code}.

    A client_order_id (or Idempotency-Key header) buys once: sent again it returns the first order, with 200."""
    work, row, currency = customer(request, "buy")
    buyer = row["user_id"]
    reference = body.client_order_id or request.headers.get("idempotency-key")
    if reference and not REFERENCE.fullmatch(reference):
        refuse(400, "invalid_request", "client_order_id cần từ 1 đến 80 ký tự chữ, số và các dấu _ . : -")
    sent = reference and (reference, json.dumps([body.product, body.quantity, body.inputs], sort_keys=True))

    def answer(status, order):
        if status == "conflict":
            refuse(409, "idempotency_conflict", "client_order_id này đã dùng cho một đơn khác.")
        if status == "existing":
            response.status_code = 200
        return order_json(order, work, store, orders) | {"replayed": status == "existing"}

    with work.store() as store:
        orders = books(work, store, currency)
        if sent and (known := orders.api_order(buyer, *sent)):
            return answer(*known)
        bot = work.site.tenants.global_bot(work.account.username) if currency == "usdt" else work.tenant
        if not (bot.enabled if bot else work.primary and currency == "vnd"):
            refuse(503, "temporarily_unavailable", "Bot của shop đang tắt, hãy thử lại sau.")
        product, _ = chosen(body.product, work, store, orders)
        quantity = check_quantity(product, body.quantity)
        count, fields = quantity or quantities(product)[0], purchase_fields(product)
        if set(body.inputs) != set(fields) or not all(valid_purchase_input(name, value, count) for name, value in body.inputs.items()):
            refuse(400, "invalid_inputs", f"Sản phẩm này cần inputs: {', '.join(fields)}." if fields else "Sản phẩm này không cần inputs.")
        if orders.remaining(product, orders.offer(product.product_id, buyer)) < count:
            refuse(409, "out_of_stock", "Sản phẩm không đủ hàng.")
        price = orders.price(product, quantity, buyer)
        if price is None:
            refuse(409, "price_changed", "Sản phẩm chưa có giá bán.")
        if body.max_amount is not None and money(price, orders) > body.max_amount:
            refuse(409, "price_changed", "Giá đã cao hơn max_amount, hãy tải lại sản phẩm.")
        if orders.balance(buyer) < price:  # before asking the source for its balance
            refuse(402, "insufficient_balance", "Số dư ví không đủ.")
        try:
            status, order = orders.create_wallet_order(buyer, product, price, None, inputs=body.inputs, quantity=quantity,
                                                       supplier_balance=supplier_balance(work, product), api_request=sent)
        except (SupplierFundsUnavailable, CatalogError) as error:
            refuse(503, "temporarily_unavailable", "Shop tạm thời chưa nhập được hàng, hãy thử lại sau.",
                   {"Retry-After": str(max(30, getattr(error, "retry_after", 0)))})
        if status == "balance":
            refuse(402, "insufficient_balance", "Số dư ví không đủ.")
        if status == "stock":
            refuse(409, "out_of_stock", "Sản phẩm không đủ hàng.")
        if status == "price":
            refuse(409, "price_changed", "Giá hoặc thông tin mua đã thay đổi, hãy tải lại sản phẩm.")
        return answer(status, order)


@router.get("/orders")
def history(request: Request, page: int = Query(1, ge=1, le=1_000_000), limit: int = Query(50, ge=1, le=100)):
    """The customer's orders, newest first, those bought in the bot included; without what was delivered."""
    work, buyer, currency = customer(request)
    with work.store() as store:
        orders, mine = books(work, store, currency), (buyer["user_id"], currency)
        total = store.db.execute("SELECT count(*) FROM bank_orders WHERE buyer=? AND currency=?", mine).fetchone()[0]
        rows = store.db.execute("""
            SELECT o.*, a.reference FROM bank_orders AS o LEFT JOIN api_orders AS a ON a.order_code=o.code
            WHERE o.buyer=? AND o.currency=? ORDER BY o.created DESC, o.rowid DESC LIMIT ? OFFSET ?
        """, (*mine, limit, (page - 1) * limit)).fetchall()
        return {"orders": [order_summary(row, row["reference"], orders) for row in rows], "page": page, "limit": limit, "total": total}


@router.get("/orders/{code}")
def order(code: str, request: Request):
    """One order by its code or by the customer's own client_order_id, with what was delivered."""
    work, buyer, currency = customer(request)
    with work.store() as store:
        orders = books(work, store, currency)
        row = store.db.execute("""
            SELECT * FROM bank_orders WHERE buyer=? AND currency=? AND (code=? OR code=(
                SELECT order_code FROM api_orders WHERE buyer=? AND currency=? AND reference=?)) ORDER BY code<>? LIMIT 1
        """, (buyer["user_id"], currency, code, buyer["user_id"], currency, code, code)).fetchone()
        if row is None:
            refuse(404, "order_not_found", "Không tìm thấy đơn hàng.")
        return order_json(row, work, store, orders)
