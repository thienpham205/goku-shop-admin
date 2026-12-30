"""Shared helpers for the API: catalog access, input validation and JSON shapes."""

import json
from math import inf
import re
from urllib.parse import urlencode
from urllib.request import build_opener

from fastapi import HTTPException

from app.bot.navigation import BRAND_KEYS, BRANDS, product_brand
from app.services.payments.sepay_orders import promotions, shop_price
from app.services.shop import HANDMADE
from app.services.supplier import OWN_PREFIX, NoRedirect, SupplierProduct, sale_cost, source_ref

MAX_PRICE = 1_000_000_000
MAX_NAME, MAX_DETAILS = 200, 20_000  # room for any seller's or source's texts; only stops abuse of the shared market
CUSTOMER_ID = re.compile(r"[1-9][0-9]{0,15}")
PAGE_SIZE = 40
# Orders whose money was received and not handed back to the buyer.
REVENUE_STATES = ("paid", "sending", "fulfilled", "supplier_pending", "awaiting_supplier_funds")
# Orders not finished yet: paid but not delivered, waiting for supplier money, to reconcile, or a slot or upgrade the
# shop, a market seller or the source still works on.
ATTENTION_STATES = ("paid", "awaiting_supplier_funds", "review", "manual", "supplier_pending")
MAX_PHOTO = 5 * 1024 * 1024
IMAGE_TYPES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}
STATE_TONES = {"fulfilled": "success", "credited": "success", "review": "attention", "pending": "attention",
               "awaiting_supplier_funds": "attention", "paid": "attention", "processing": "progress",
               "sending": "progress", "supplier_pending": "progress", "manual": "attention"}


def fail(status, message):
    raise HTTPException(status, message)


def vnd(value):
    return f"{value:,}".replace(",", ".") + " ₫"


def stock_json(count):
    """Units left, or None for a source that reports no limit (JSON has no infinity)."""
    return None if count == inf else count


def marks(values):
    return ",".join("?" * len(values))


def own_products(store):
    """The shop's own stock as the bot lists it, with the stored rows by product id."""
    rows = store.products(include_hidden=True, limit=-1)
    # the same groups and stock the bot gives them: a hand-delivered kind has no inventory to count
    products = [SupplierProduct(OWN_PREFIX + row["sku"], row["name"], "slot" if row["kind"] == "slot" else "account",
                                str(row["price"]), "VND", None if row["kind"] in HANDMADE else row["stock"], "") for row in rows]
    return products, {OWN_PREFIX + row["sku"]: row for row in rows}


def brand_label(product, row=None):
    """The category the bot lists a product under: the one chosen for the shop's own stock, else guessed from the name."""
    return row["category"] if row and row["category"] in BRAND_KEYS else BRANDS[product_brand(product.name)]


def find_product(reference, products):
    return next((product for product in products if source_ref(product.product_id) == reference), None)


def is_hidden(product, offer, own):
    row = own.get(product.product_id)
    return not row["active"] if row else bool(offer and offer["stock_limit"] == 0)


def product_json(product, offer, own, orders, listing=None):
    """One product as the product list and pickers show it."""
    row = own.get(product.product_id)
    return {"ref": source_ref(product.product_id), "name": product.name, "brand": brand_label(product, row or listing),
            "source": "own" if row else "market" if listing else "supplier", "bot": listing["bot"] if listing else "",
            "listing": listing["id"] if listing else None,
            "price": shop_price(product, offer), "price_label": product.price_label(), "source_price": sale_cost(product),
            "sale_price": offer["sale_price"] if offer else None, "ctv_price": offer["ctv_price"] if offer else None,
            "usdt_price": offer["usdt_price"] if offer else None, "margin": offer["margin"] if offer else None,
            "promotions": promotions(offer),
            "kind": row["kind"] if row else "manual" if product.not_ready else product.group, "remaining": stock_json(orders.remaining(product, offer)),
            "stock": stock_json(product.stock), "hidden": is_hidden(product, offer, own),
            "featured": bool(offer and offer["featured"])}


def customer_json(row):
    """The buyer columns a query selected: buyer, display_name and username."""
    return {"buyer": row["buyer"], "name": row["display_name"] or "", "username": row["username"] or "",
            "known": row["display_name"] is not None}


def parse_price(value, *, optional=False):
    value = (value or "").strip().replace(".", "")
    if optional and not value:
        return None
    if not re.fullmatch(r"[0-9]{1,10}", value) or not 1_000 <= int(value) <= MAX_PRICE:
        raise ValueError("Giá cần là số nguyên từ 1.000 đến 1.000.000.000 VND.")
    return int(value)


def parse_markup(value, *, optional=False):
    """A percentage over the source price, like 10, 12.5 or 12,5; returned in hundredths of a percent."""
    value = (value or "").strip().removesuffix("%").strip().replace(",", ".")
    if optional and not value:
        return None
    if not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,2})?", value) or float(value) > 1000:
        raise ValueError("Phần trăm lợi nhuận cần từ 0 đến 1000, tối đa 2 chữ số thập phân.")
    whole, _, rest = value.partition(".")
    return int(whole) * 100 + int(rest.ljust(2, "0"))


def parse_margin(kind, value):
    """The margin a market product is sold at in the bot, as BankOrders stores it (margin_price), or None for a fixed price."""
    if not kind:
        return None
    if kind == "percent":
        return f"percent:{parse_markup(value)}"
    value = value.strip().replace(".", "")
    if kind != "amount" or not re.fullmatch(r"[0-9]{1,9}", value):
        raise ValueError("Tiền lãi cộng thêm cần là số nguyên VND, ví dụ 30.000.")
    return f"amount:{int(value)}"


def money_label(amount, currency="vnd"):
    """An amount as its buyer paid it: VND, or USDT cents from a Global bot."""
    return f"{amount / 100:,.2f} USDT" if currency == "usdt" else vnd(amount)


def parse_usdt(value):
    """An optional Global bot price typed in USDT, like 2.5 or 2,50; returned in cents."""
    value = (value or "").strip().replace(",", ".")
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", value) or not 1 <= round(float(value) * 100) <= 100_000_000:
        raise ValueError("Giá USDT cần từ 0.01 đến 1.000.000, tối đa 2 chữ số thập phân.")
    whole, _, cents = value.partition(".")
    return int(whole) * 100 + int(cents.ljust(2, "0"))


def check_usdt_floor(cents, rate, minimum):
    """A Global price of a market listing, at the shop's rate, may not go under the seller's minimum."""
    if cents is not None and rate and cents * rate // 100 < minimum:
        raise ValueError(f"Giá USDT quy ra {vnd(cents * rate // 100)} thấp hơn giá tối thiểu treo {vnd(minimum)}.")


def parse_name(value):
    value = (value or "").strip()
    if not 1 <= len(value) <= MAX_NAME or not value.replace("\u200d", "").isprintable():  # U+200D joins emoji
        raise ValueError(f"Tên sản phẩm cần từ 1 đến {MAX_NAME} ký tự trên một dòng.")
    return value


def parse_details(category, description, guide):
    """Category label (empty for the name's brand), description and usage guide from a product form."""
    category, description, guide = ((value or "").replace("\r\n", "\n").strip() for value in (category, description, guide))
    if category and category not in BRAND_KEYS:
        raise ValueError("Danh mục chưa hợp lệ.")
    if max(len(description), len(guide)) > MAX_DETAILS:
        raise ValueError("Mô tả và hướng dẫn tối đa 20.000 ký tự mỗi phần.")
    return category, description, guide


def parse_items(value, *, optional=False):
    items = list(dict.fromkeys(line.strip() for line in (value or "").splitlines() if line.strip()))
    if (not items and not optional) or len(items) > 2_000 or any(len(item) > 1_000 for item in items):
        raise ValueError("Nhập mỗi tài khoản một dòng, tối đa 2.000 dòng và 1.000 ký tự mỗi dòng.")
    return items


def image_type(data):
    return next((kind for magic, kind in IMAGE_TYPES.items() if data.startswith(magic)), None)


def telegram_photo(token, file_id):
    """Download a photo a customer sent the bot, through the bot's own token."""
    opener = build_opener(NoRedirect())
    with opener.open(f"https://api.telegram.org/bot{token}/getFile?" + urlencode({"file_id": file_id}), timeout=5) as response:
        data = json.load(response)
    path = data.get("result", {}).get("file_path", "") if isinstance(data, dict) and data.get("ok") else ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}/[A-Za-z0-9_.-]{1,128}", path) or ".." in path:
        raise ValueError("Telegram không trả về tệp ảnh.")
    with opener.open(f"https://api.telegram.org/file/bot{token}/{path}", timeout=10) as response:
        body = response.read(MAX_PHOTO + 1)
    kind = image_type(body)
    if len(body) > MAX_PHOTO or kind is None:
        raise ValueError("Tệp ảnh không hợp lệ.")
    return body, kind
