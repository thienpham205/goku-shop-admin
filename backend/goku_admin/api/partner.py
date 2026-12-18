"""Partner API: a customer buys from the shop with its wallet through an API key the shop gave it (Người truy cập bot).

The key names the shop ("<shop account>.<secret>"); the shop's bot hands the order over as it does a Telegram order,
and the customer reads the delivery here or in the bot.
"""

from types import SimpleNamespace

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.services.payments.sepay_orders import BankOrders, SupplierFundsUnavailable
from app.services.supplier import MARKET_PREFIX, source_ref

from .common import find_product, fail, is_hidden, stock_json
from .context import Workspace

router = APIRouter(prefix="/partner")
STATES = {"pending": "Chờ thanh toán", "paid": "Đang xử lý", "sending": "Đang xử lý", "supplier_pending": "Đang xử lý",
          "awaiting_supplier_funds": "Đang xử lý", "fulfilled": "Đã giao", "review": "Chờ shop kiểm tra",
          "refunded": "Đã hoàn tiền", "expired": "Hết hạn", "cancelled": "Đã hủy"}


class Purchase(BaseModel):
    product: str = Field(max_length=40)
    quantity: int = Field(1, ge=1, le=1000)
    inputs: dict[str, str] = Field(default_factory=dict, max_length=10)


def customer(request: Request):
    """(workspace, customer id) of the API key in X-API-Key; 401 for a missing, unknown or blocked one."""
    key = request.headers.get("x-api-key", "")
    shop, _, secret = key.rpartition(".")
    if not shop or not secret or len(key) > 200:
        fail(401, "API key không hợp lệ.")
    work = Workspace(request.app.state.site, SimpleNamespace(username=shop, is_admin=False), "")
    if not work.has_shop or not work.database.is_file():
        fail(401, "API key không hợp lệ.")
    with work.store() as store:
        row = store.customer_by_key(key)
        if row is None or store.db.execute("SELECT 1 FROM bot_blocked WHERE user_id=?", (row["user_id"],)).fetchone():
            fail(401, "API key không hợp lệ.")
    return work, row["user_id"]


@router.get("/me")
def me(request: Request):
    work, buyer = customer(request)
    with work.store() as store:
        return {"customer": buyer, "balance": BankOrders(store).balance(buyer), "currency": "vnd"}


@router.get("/products")
def products(request: Request):
    """What the customer can buy now, at its own price (CTV price, promotions)."""
    work, buyer = customer(request)
    with work.store() as store:
        orders = BankOrders(store)
        items, own, _, _ = work.shop_products(store)
        result = []
        for product in items:
            offer = orders.offer(product.product_id, buyer)
            price = orders.price(product, None, buyer)
            if price is None or is_hidden(product, offer, own):
                continue
            result.append({"id": source_ref(product.product_id), "name": product.name, "price": price,
                           "stock": stock_json(orders.remaining(product, offer))})
    return result


@router.post("/orders", status_code=201)
def buy(body: Purchase, request: Request):
    """Buy with the wallet; the bot hands the order over in a moment. Read it with GET /orders/{code}."""
    work, buyer = customer(request)
    with work.store() as store:
        orders = BankOrders(store)
        items, own, _, _ = work.shop_products(store)
        product = find_product(body.product, items)
        if product is None or is_hidden(product, orders.offer(product.product_id), own):
            fail(404, "Không tìm thấy sản phẩm.")
        quantity = body.quantity if body.quantity > 1 else None
        price = orders.price(product, quantity, buyer)
        if price is None:
            fail(409, "Sản phẩm chưa có giá bán.")
        balance = None
        if product.product_id.startswith(MARKET_PREFIX):
            with work.market() as market:
                balance = market.balance(work.account.username)  # the shop's market wallet pays the seller
        try:
            status, order = orders.create_wallet_order(buyer, product, price, None, inputs=body.inputs, quantity=quantity,
                                                       supplier_balance=balance)
        except SupplierFundsUnavailable:
            fail(503, "Shop tạm thời chưa nhập được hàng, hãy thử lại sau.")
    if status == "balance":
        fail(402, "Số dư ví không đủ.")
    if status == "stock":
        fail(409, "Sản phẩm không đủ hàng.")
    if status != "created":
        fail(409, "Giá hoặc thông tin mua đã thay đổi, hãy tải lại sản phẩm.")
    return order_json(order)


@router.get("/orders/{code}")
def order(code: str, request: Request):
    work, buyer = customer(request)
    with work.store() as store:
        row = BankOrders(store).get(code[:40], buyer)
    if row is None:
        fail(404, "Không tìm thấy đơn hàng.")
    return order_json(row)


def order_json(row):
    return {"code": row["code"], "product": row["title"], "quantity": row["quantity"], "amount": row["charged"] or row["amount"],
            "state": row["state"], "state_label": STATES.get(row["state"], row["state"]), "created": row["created"],
            "delivery": row["delivery"] if row["state"] == "fulfilled" else None}
