"""Products: source catalog, the shop's own stock and what it took from the market, with the bot's prices."""

import re
from secrets import token_hex
import sqlite3
from time import time
from types import SimpleNamespace

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.bot.navigation import BRANDS
from app.services.payments.sepay_orders import BankOrders
from app.services.supplier import OWN_PREFIX, accepts_quantity, sale_cost, source_ref

from .common import (
    check_usdt_floor, fail, find_product, parse_details, parse_items, parse_name, parse_price, parse_usdt, product_json, vnd,
)
from .context import Workspace, shop
from .market import bot_name, parse_listing_prices

router = APIRouter()
MAX_ITEMS_TEXT = 2_200_000
HAND_SOLD = "hand-"  # order rows of accounts the shop marked sold itself


class NewProduct(BaseModel):
    name: str = Field("", max_length=1000)
    price: str = Field("", max_length=40)
    category: str = Field("", max_length=200)
    description: str = ""
    guide: str = ""
    items: str = Field("", max_length=MAX_ITEMS_TEXT)
    kind: str = Field("account", max_length=10)
    ctv_price: str = Field("", max_length=40)
    usdt_price: str = Field("", max_length=20)
    # list it on the market at once: empty leaves it off the market
    market_price: str = Field("", max_length=40)
    market_min_price: str = Field("", max_length=40)


class ProductChange(BaseModel):
    """Own stock edits name to guide; other products only the bot price and the sale limit."""
    name: str = Field("", max_length=1000)
    price: str = Field("", max_length=40)
    category: str = Field("", max_length=200)
    description: str = ""
    guide: str = ""
    sale_price: str = Field("", max_length=40)
    limit: str = Field("", max_length=20)
    kind: str = Field("account", max_length=10)
    ctv_price: str = Field("", max_length=40)
    usdt_price: str = Field("", max_length=20)


class Promotion(BaseModel):
    kind: str = Field(max_length=10)  # bonus, percent or price
    min: str = Field("", max_length=10)
    value: str = Field("", max_length=40)  # extra units, percent off, or the VND price per unit
    usdt: str = Field("", max_length=20)  # optional Global price per unit of a price tier


class Promotions(BaseModel):
    tiers: list[Promotion] = Field(max_length=20)


class Visibility(BaseModel):
    hidden: bool


class Stock(BaseModel):
    items: str = Field(max_length=MAX_ITEMS_TEXT)


class Item(BaseModel):
    content: str = Field(max_length=1000)


class Items(BaseModel):
    ids: list[int] = Field(max_length=2_000)


def entry(work, store, reference):
    """(product, offer, own row, market listing) for a product reference, or 404."""
    products, own, sources, _ = work.shop_products(store)
    product = find_product(reference, products)
    if product is None:
        fail(404, "Không tìm thấy sản phẩm.")
    return product, BankOrders(store).offer(product.product_id), own.get(product.product_id), sources.get(product.product_id)


@router.get("/categories")
def categories(_: Workspace = Depends(shop)):
    return sorted(BRANDS.values(), key=str.casefold)


@router.get("/products")
def products(work: Workspace = Depends(shop)):
    with work.store() as store:
        orders = BankOrders(store)
        items, own, sources, updated = work.shop_products(store)
        offers = orders.offers()
        rows = [product_json(product, offers.get(product.product_id), own, orders, sources.get(product.product_id))
                for product in items]
        with work.market() as market:
            listed = {listing["sku"]: listing["id"] for listing in market.listings() if listing["seller"] == work.account.username}
        for product, row in zip(items, rows):
            # the market listing of an own product, so the list can take it off the market
            row["on_market"] = listed.get(product.product_id.removeprefix(OWN_PREFIX)) if row["source"] == "own" else None
    on_sale = sum(row["price"] is not None and not row["hidden"] and (row["remaining"] is None or row["remaining"] >= 1)
                  for row in rows)
    return {"products": rows, "updated": updated, "on_sale": on_sale, "rate": work.usdt_rate()}


@router.post("/products")
def create(body: NewProduct, work: Workspace = Depends(shop)):
    try:
        title, amount = parse_name(body.name), parse_price(body.price)
        details = parse_details(body.category, body.description, body.guide)
        items = parse_items(body.items, optional=True)
        ctv_price, usdt_price = parse_price(body.ctv_price, optional=True), parse_usdt(body.usdt_price)
        listing = None
        if body.market_price.strip() or body.market_min_price.strip():
            listing = parse_listing_prices(SimpleNamespace(price=body.market_price,
                                                           min_price=body.market_min_price or body.market_price))
    except ValueError as error:
        fail(400, str(error))
    sku = f"sp{token_hex(5)}"
    with work.store() as store:
        store.upsert_product(sku, title, amount)
        store.set_details(sku, *details)
        store.set_kind(sku, body.kind)
        if items:
            store.add_stock(sku, items)
        if ctv_price is not None or usdt_price is not None:
            BankOrders(store).save_offer(OWN_PREFIX + sku, amount, None, None, None, ctv_price, usdt_price)
        if listing:
            with work.market() as market:
                market.put(work.account.username, bot_name(work), work.database, store.product(sku), *listing)
    return {"ref": source_ref(OWN_PREFIX + sku)}


@router.get("/products/{reference}")
def detail(reference: str, work: Workspace = Depends(shop)):
    with work.store() as store:
        product, offer, row, listing = entry(work, store, reference)
        orders = BankOrders(store)
        result = product_json(product, offer, {product.product_id: row} if row else {}, orders, listing)
        result["stock_limit"] = offer["stock_limit"] if offer else None
        result["rate"] = work.usdt_rate()
        result["market"] = {key: listing[key] for key in ("id", "bot", "price", "min_price")} if listing else None
        result["own"] = None
        if row:
            items = store.db.execute("""
                SELECT i.id, i.content, i.created AS added, o.id AS order_id, o.created FROM inventory AS i
                LEFT JOIN orders AS o ON o.item_id=i.id WHERE i.sku=? ORDER BY o.id IS NOT NULL, i.id DESC LIMIT 2000
            """, (row["sku"],)).fetchall()
            sold = store.db.execute("SELECT 1 FROM orders WHERE sku=? LIMIT 1", (row["sku"],)).fetchone() is not None
            result["own"] = {"name": row["name"], "price": row["price"], "category": row["category"] or "", "kind": row["kind"],
                             "description": row["description"], "guide": row["guide"], "sold": sold, "items": [
                                 {"id": item["id"], "content": item["content"], "created": item["created"], "added": item["added"],
                                  # a market sale names its row mkt-…, one marked sold by hand hand-…; a shop order CODE-n
                                  "market": bool(item["order_id"] and item["order_id"].startswith("mkt-")),
                                  "hand": bool(item["order_id"] and item["order_id"].startswith(HAND_SOLD)),
                                  "order": (item["order_id"].rpartition("-")[0] or item["order_id"]) if item["order_id"] else ""}
                                 for item in items]}
    return result


@router.put("/products/{reference}")
def update(reference: str, body: ProductChange, work: Workspace = Depends(shop)):
    with work.store() as store:
        product, offer, row, listing = entry(work, store, reference)
        orders = BankOrders(store)
        try:
            ctv_price = parse_price(body.ctv_price, optional=True)
            usdt_price = parse_usdt(body.usdt_price)
            if row:
                name, price = parse_name(body.name), parse_price(body.price)
                details = parse_details(body.category, body.description, body.guide)
                with store.db:
                    store.db.execute("UPDATE products SET name=?, price=? WHERE sku=?", (name, price, row["sku"]))
                store.set_details(row["sku"], *details)
                store.set_kind(row["sku"], body.kind)
                with work.market() as market:  # the shops that resell it see the edit too
                    for listed in market.listings():
                        if (listed["seller"], listed["sku"]) == (work.account.username, row["sku"]):
                            market.put(work.account.username, bot_name(work), work.database, store.product(row["sku"]),
                                       listed["price"], listed["min_price"])
                # featured stays as chosen in Cấu hình bot
                orders.save_offer(product.product_id, price, None, None, None, ctv_price, usdt_price)
            else:
                cap = body.limit.strip()
                if cap and (not cap.isdigit() or int(cap) > 100_000):
                    raise ValueError("Giới hạn bán cần là số từ 0 đến 100.000.")
                sale_price = parse_price(body.sale_price, optional=listing is None)
                if offer and offer["margin"]:  # follows the market price; changed or stopped where it was turned on
                    sale_price, usdt_price = offer["sale_price"], None
                if listing and min(sale_price, ctv_price or sale_price) < listing["min_price"]:
                    raise ValueError(f"Giá bot và giá CTV cần từ {vnd(listing['min_price'])} trở lên: đó là giá tối thiểu "
                                     "người bán cho phép treo.")
                if listing:
                    check_usdt_floor(usdt_price, work.usdt_rate(), listing["min_price"])
                orders.save_offer(product.product_id, sale_cost(product) or 0, int(cap) if cap else None, None, sale_price,
                                  ctv_price, usdt_price)
        except ValueError as error:
            fail(400, str(error))
    return {}


def parse_promotions(tiers, product, unit, minimum, rate):
    """Quantity promotions from the form; unit is the bot price before them, minimum the market's lowest price (or 0)."""
    result, seen, lowest = [], set(), unit
    for tier in tiers:
        if tier.kind not in {"bonus", "percent", "price"}:
            raise ValueError("Loại khuyến mãi không hợp lệ.")
        least = tier.min.strip()
        if not re.fullmatch(r"[1-9][0-9]{0,4}", least):
            raise ValueError("Số lượng tối thiểu cần từ 1 đến 99.999.")
        least = int(least)
        if (tier.kind, least) in seen:
            raise ValueError("Mỗi loại khuyến mãi chỉ có một mức cho mỗi số lượng tối thiểu.")
        seen.add((tier.kind, least))
        if (least > 1 or tier.kind == "bonus") and not accepts_quantity(product):
            raise ValueError("Sản phẩm này bán từng cái một nên chỉ đặt được giảm giá hoặc set giá từ 1 sản phẩm.")
        value = tier.value.strip().replace(".", "")
        if tier.kind == "bonus":
            if not re.fullmatch(r"[1-9][0-9]{0,3}", value):
                raise ValueError("Số lượng tặng cần từ 1 đến 9.999.")
            result.append({"kind": "bonus", "min": least, "bonus": int(value)})
            continue
        if tier.kind == "percent":
            if not re.fullmatch(r"[1-9][0-9]?", value):
                raise ValueError("Phần trăm giảm cần từ 1 đến 99.")
            price, saved = -(-unit * (100 - int(value)) // 100), {"kind": "percent", "min": least, "percent": int(value)}
            label = f"Giảm {value}% làm giá còn {vnd(price)}"
        else:
            price = parse_price(value)
            if price >= unit:
                raise ValueError(f"Giá khuyến mãi ({vnd(price)}) phải nhỏ hơn giá bán ({vnd(unit)}).")
            saved = {"kind": "price", "min": least, "price": price}
            if (usdt := parse_usdt(tier.usdt)) is not None:
                check_usdt_floor(usdt, rate, minimum)
                saved["usdt"] = usdt
            label = f"Giá khuyến mãi {vnd(price)}"
        if price < minimum:
            raise ValueError(f"{label}, thấp hơn giá tối thiểu treo {vnd(minimum)}.")
        lowest = min(lowest, price)
        result.append(saved)
    for tier in result:  # free units lower what each one sells for, on top of the other promotions
        if tier["kind"] == "bonus" and (each := lowest * tier["min"] // (tier["min"] + tier["bonus"])) < minimum:
            raise ValueError(f"Tặng thêm làm giá mỗi sản phẩm còn {vnd(each)}, thấp hơn giá tối thiểu treo {vnd(minimum)}.")
    return result


@router.put("/products/{reference}/promotions")
def save_promotions(reference: str, body: Promotions, work: Workspace = Depends(shop)):
    with work.store() as store:
        product, offer, _, listing = entry(work, store, reference)
        unit = (offer and offer["sale_price"]) or sale_cost(product)
        if not unit:
            fail(400, "Sản phẩm chưa có giá bán trong bot.")
        try:
            tiers = parse_promotions(body.tiers, product, unit, listing["min_price"] if listing else 0, work.usdt_rate())
        except ValueError as error:
            fail(400, str(error))
        BankOrders(store).save_promotions(product.product_id, sale_cost(product) or 0, tiers)
    return {}


@router.post("/products/{reference}/visibility")
def visibility(reference: str, body: Visibility, work: Workspace = Depends(shop)):
    with work.store() as store:
        product, offer, row, _ = entry(work, store, reference)
        if row:
            with store.db:
                store.db.execute("UPDATE products SET active=? WHERE sku=?", (int(not body.hidden), row["sku"]))
        else:
            BankOrders(store).save_offer(product.product_id, sale_cost(product) or 0, 0 if body.hidden else None, None,
                                         offer["sale_price"] if offer else None)
    return {}


@router.post("/products/{reference}/stock")
def add_stock(reference: str, body: Stock, work: Workspace = Depends(shop)):
    with work.store() as store:
        _, _, row, _ = entry(work, store, reference)
        if not row:
            fail(400, "Chỉ hàng tự nhập mới thêm được tài khoản.")
        try:
            store.add_stock(row["sku"], parse_items(body.items))
        except ValueError as error:
            fail(400, str(error))
    return {}


def own_row(work, store, reference):
    _, _, row, _ = entry(work, store, reference)
    if not row:
        fail(400, "Chỉ hàng tự nhập mới có kho tài khoản.")
    return row


@router.put("/products/{reference}/items/{item}")
def change_item(reference: str, item: int, body: Item, work: Workspace = Depends(shop)):
    content = body.content.strip()
    if not content or "\n" in content:
        fail(400, "Nhập tài khoản trên một dòng.")
    with work.store() as store:
        row = own_row(work, store, reference)
        try:
            with store.db:
                changed = store.db.execute("""
                    UPDATE inventory SET content=? WHERE id=? AND sku=? AND NOT EXISTS(SELECT 1 FROM orders WHERE item_id=inventory.id)
                """, (content, item, row["sku"])).rowcount
        except sqlite3.IntegrityError:
            fail(409, "Kho đã có tài khoản này.")
    if not changed:
        fail(409, "Tài khoản đã bán hoặc không còn trong kho.")
    return {}


@router.post("/products/{reference}/items/sold")
def mark_sold(reference: str, body: Items, work: Workspace = Depends(shop)):
    """Take accounts sold outside the bot out of the stock; they stay listed as sold."""
    with work.store() as store:
        row = own_row(work, store, reference)
        now = int(time())
        with store.db:
            marked = store.db.executemany("""
                INSERT INTO orders (id, buyer, sku, name, price, created, item_id)
                SELECT ?, 0, sku, ?, 0, ?, id FROM inventory AS i
                WHERE i.id=? AND i.sku=? AND NOT EXISTS(SELECT 1 FROM orders WHERE item_id=i.id)
            """, [(f"{HAND_SOLD}{item}", row["name"], now, item, row["sku"]) for item in body.ids]).rowcount
    return {"marked": marked}


@router.post("/products/{reference}/items/remove")
def remove_items(reference: str, body: Items, work: Workspace = Depends(shop)):
    with work.store() as store:
        row = own_row(work, store, reference)
        with store.db:
            removed = store.db.executemany("""
                DELETE FROM inventory WHERE id=? AND sku=? AND NOT EXISTS(SELECT 1 FROM orders WHERE item_id=inventory.id)
            """, [(item, row["sku"]) for item in body.ids]).rowcount
    return {"removed": removed}


@router.delete("/products/{reference}/items/{item}")
def remove_item(reference: str, item: int, work: Workspace = Depends(shop)):
    with work.store() as store:
        _, _, row, _ = entry(work, store, reference)
        if not row:
            fail(400, "Chỉ hàng tự nhập mới có kho tài khoản.")
        with store.db:
            removed = store.db.execute("""
                DELETE FROM inventory WHERE id=? AND sku=? AND NOT EXISTS(SELECT 1 FROM orders WHERE item_id=inventory.id)
            """, (item, row["sku"])).rowcount
    if not removed:
        fail(409, "Tài khoản đã bán hoặc không còn trong kho.")
    return {}


@router.delete("/products/{reference}")
def delete(reference: str, work: Workspace = Depends(shop)):
    with work.store() as store:
        product, _, row, _ = entry(work, store, reference)
        if not row:
            fail(400, "Chỉ xóa được hàng tự nhập.")
        with store.transaction():
            if store.db.execute("""
                SELECT 1 FROM orders WHERE sku=? UNION ALL SELECT 1 FROM bank_orders WHERE product_id=? LIMIT 1
            """, (row["sku"], product.product_id)).fetchone():
                fail(409, "Sản phẩm đã có đơn nên chỉ ẩn được, không xóa được.")
            store.db.execute("DELETE FROM inventory WHERE sku=?", (row["sku"],))
            store.db.execute("DELETE FROM products WHERE sku=?", (row["sku"],))
            store.db.execute("DELETE FROM bank_offers WHERE product_id=?", (product.product_id,))
    return {}
