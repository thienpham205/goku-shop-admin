"""Products: source catalog, the shop's own stock and what it took from the market, with the bot's prices."""

from secrets import token_hex

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.bot.navigation import BRANDS
from app.services.payments.sepay_orders import BankOrders
from app.services.supplier import OWN_PREFIX, sale_cost, source_ref

from .common import fail, find_product, parse_details, parse_items, parse_name, parse_price, product_json, vnd
from .context import Workspace, shop

router = APIRouter()
MAX_ITEMS_TEXT = 2_200_000


class NewProduct(BaseModel):
    name: str = Field("", max_length=1000)
    price: str = Field("", max_length=40)
    category: str = Field("", max_length=200)
    description: str = Field("", max_length=4000)
    guide: str = Field("", max_length=12000)
    items: str = Field("", max_length=MAX_ITEMS_TEXT)
    kind: str = Field("account", max_length=10)


class ProductChange(BaseModel):
    """Own stock edits name to guide; other products only the bot price and the sale limit."""
    name: str = Field("", max_length=1000)
    price: str = Field("", max_length=40)
    category: str = Field("", max_length=200)
    description: str = Field("", max_length=4000)
    guide: str = Field("", max_length=12000)
    sale_price: str = Field("", max_length=40)
    limit: str = Field("", max_length=20)
    kind: str = Field("account", max_length=10)
    ctv_price: str = Field("", max_length=40)


class Visibility(BaseModel):
    hidden: bool


class Stock(BaseModel):
    items: str = Field(max_length=MAX_ITEMS_TEXT)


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
    on_sale = sum(row["price"] is not None and not row["hidden"] and (row["remaining"] is None or row["remaining"] >= 1)
                  for row in rows)
    return {"products": rows, "updated": updated, "on_sale": on_sale, "rate": work.usdt_rate()}


@router.post("/products")
def create(body: NewProduct, work: Workspace = Depends(shop)):
    try:
        title, amount = parse_name(body.name), parse_price(body.price)
        details = parse_details(body.category, body.description, body.guide)
        items = parse_items(body.items, optional=True)
    except ValueError as error:
        fail(400, str(error))
    sku = f"sp{token_hex(5)}"
    with work.store() as store:
        store.upsert_product(sku, title, amount)
        store.set_details(sku, *details)
        store.set_kind(sku, body.kind)
        if items:
            store.add_stock(sku, items)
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
                SELECT i.id, i.content, o.id AS order_id, o.created FROM inventory AS i
                LEFT JOIN orders AS o ON o.item_id=i.id WHERE i.sku=? ORDER BY o.id IS NOT NULL, i.id DESC LIMIT 300
            """, (row["sku"],)).fetchall()
            sold = store.db.execute("SELECT 1 FROM orders WHERE sku=? LIMIT 1", (row["sku"],)).fetchone() is not None
            result["own"] = {"name": row["name"], "price": row["price"], "category": row["category"] or "", "kind": row["kind"],
                             "description": row["description"], "guide": row["guide"], "sold": sold, "items": [
                                 {"id": item["id"], "content": item["content"], "created": item["created"],
                                  # a market sale names its row mkt-…; a shop order names it CODE-n
                                  "market": bool(item["order_id"] and item["order_id"].startswith("mkt-")),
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
            if row:
                name, price = parse_name(body.name), parse_price(body.price)
                details = parse_details(body.category, body.description, body.guide)
                with store.db:
                    store.db.execute("UPDATE products SET name=?, price=? WHERE sku=?", (name, price, row["sku"]))
                store.set_details(row["sku"], *details)
                store.set_kind(row["sku"], body.kind)
                # featured stays as chosen in Cấu hình bot
                orders.save_offer(product.product_id, price, None, None, None, ctv_price)
            else:
                cap = body.limit.strip()
                if cap and (not cap.isdigit() or int(cap) > 100_000):
                    raise ValueError("Giới hạn bán cần là số từ 0 đến 100.000.")
                sale_price = parse_price(body.sale_price, optional=listing is None)
                if listing and min(sale_price, ctv_price or sale_price) < listing["min_price"]:
                    raise ValueError(f"Giá bot và giá CTV cần từ {vnd(listing['min_price'])} trở lên: đó là giá tối thiểu "
                                     "người bán cho phép treo.")
                orders.save_offer(product.product_id, sale_cost(product) or 0, int(cap) if cap else None, None, sale_price,
                                  ctv_price)
        except ValueError as error:
            fail(400, str(error))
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
