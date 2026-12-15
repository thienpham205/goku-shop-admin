"""Trang sản phẩm: gói nguồn hàng, hàng tự nhập và giá bán trên bot."""

from contextlib import closing
from decimal import Decimal
from html import escape
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlencode
import zlib

from app.bot.navigation import BRAND_KEYS, BRANDS, product_brand, search_text
from app.services.payments.sepay_orders import shop_price
from app.services.supplier import OWN_PREFIX, SupplierCatalog, SupplierProduct, format_stock, sale_cost, source_ref

from .layout import FORM_TOKEN, date_label, details_html, icon, management_panel, page_heading, status_html, table_html, vnd

PRODUCT_PATH = re.compile(r"/products/([0-9a-f]{24})(?:/(visibility|stock|items|delete))?")


MAX_PRICE = 1_000_000_000
MAX_DESCRIPTION, MAX_GUIDE = 1_000, 3_000  # the guide goes out as one Telegram message (4096 characters)
# Inline SVG logos by brand key (Lobe Icons, Simple Icons, theSVG, SVG Logos, MDI); inline because the CSP allows no images.
BRAND_ICONS = json.loads(Path(__file__).with_name("brand_icons.json").read_text(encoding="utf-8"))


def brand_mark(label):
    """The brand's logo, or its first letter on a colour picked from the brand key."""
    key = BRAND_KEYS.get(label, label)
    if key in BRAND_ICONS:
        return BRAND_ICONS[key]
    return (f"<span class='brand-letter' style='background:hsl({zlib.crc32(key.encode()) % 360} 60% 40%)' "
            f"aria-hidden='true'>{escape(label[:1].upper())}</span>")


def open_catalog(database):
    return SupplierCatalog(database.with_name("canboso.sqlite3"))


def read_catalog(database):
    with closing(open_catalog(database)) as catalog:
        return catalog.load()


def own_products(store):
    """The shop's own stock as the bot lists it, with the stored rows by product id."""
    rows = store.products(include_hidden=True, limit=-1)
    products = [SupplierProduct(OWN_PREFIX + row["sku"], row["name"], "account", str(row["price"]), "VND", row["stock"], "")
                for row in rows]
    return products, {OWN_PREFIX + row["sku"]: row for row in rows}


def brand_label(product, row=None):
    """The category the bot lists a product under: the one chosen for the shop's own stock, else guessed from the name."""
    return row["category"] if row and row["category"] in BRAND_KEYS else BRANDS[product_brand(product.name)]


def find_product(reference, products):
    return next((product for product in products if source_ref(product.product_id) == reference), None)


def is_hidden(product, offer, own):
    row = own.get(product.product_id)
    return not row["active"] if row else bool(offer and offer["stock_limit"] == 0)


def usdt(amount, rate):
    return f"{Decimal(amount) / rate:,.2f} USDT" if amount is not None and rate else "—"


def return_query(value):
    """The product list filters a form came from, rebuilt from known keys only."""
    query = parse_qs(value)
    return urlencode({key: query.get(key, [""])[0][:100] for key in ("q", "brand") if query.get(key, [""])[0]})


def visibility_form(product, hidden, back="", labels=("Ẩn", "Hiện")):
    action, label = ("show", labels[1]) if hidden else ("hide", labels[0])
    return (f"<form method='post' action='/products/{source_ref(product.product_id)}/visibility'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'><input type='hidden' name='back' value='{escape(back, quote=True)}'>"
            f"<button class='secondary' name='action' value='{action}'>{label}</button></form>")


def products_page(products, own, orders, query, *, rate=None, summary="", message=""):
    term = query.get("q", [""])[0][:100].strip()
    brand = query.get("brand", [""])[0][:80]
    normalized = search_text(term)
    offers = orders.offers()
    brands = {}
    for product in products:
        name = brand_label(product, own.get(product.product_id))
        brands[name] = brands.get(name, 0) + 1
    back = urlencode({key: value for key, value in (("q", term), ("brand", brand)) if value})
    rows = []
    for product in products:
        name = brand_label(product, own.get(product.product_id))
        if (brand and name != brand) or (normalized and normalized not in search_text(product.name + " " + name)):
            continue
        offer = offers.get(product.product_id)
        mine = product.product_id in own
        hidden = is_hidden(product, offer, own)
        price = shop_price(product, offer)
        reference = source_ref(product.product_id)
        tags = f"<span class='tag'>{'Hàng của shop' if mine else escape(name)}</span>"
        if hidden:
            tags += status_html("Đang ẩn", "attention")
        if offer and offer["featured"]:
            tags += status_html("Nổi bật", "success")
        product_cell = f"<strong>{escape(product.name)}</strong><br>{tags}"
        if price is None:
            price_cell = f"<span class='number'>{escape(product.price_label())}</span><small>Chưa hỗ trợ giao tự động</small>"
        else:
            price_cell = f"<strong class='number'>{vnd(price)}</strong>"
            if not mine and offer and offer["sale_price"]:
                price_cell += f"<small>Giá nguồn {vnd(sale_cost(product))}</small>"
        left = format_stock(orders.remaining(product, offer))
        stock_cell = f"<span class='number'>{left}</span>" + (f"<small>Kho {format_stock(product.stock)}</small>" if mine else "")
        actions = [f"<a class='outline-button' href='/products/{reference}'>Sửa</a>"]
        if mine:
            actions[:0] = [f"<a class='outline-button' href='/products/{reference}#stock'>Xem</a>"]
            actions.append(f"<a class='outline-button' href='/products/{reference}#add-stock'>Thêm TK</a>")
        if price is not None or mine:
            actions.append(visibility_form(product, hidden, back))
        rows.append((len(rows) + 1, product_cell, price_cell, f"<span class='number'>{usdt(price, rate)}</span>",
                     stock_cell, f"<div class='visitor-row-actions'>{''.join(actions)}</div>"))

    def chip(label, value, count):
        url = escape(urlencode({key: item for key, item in (("q", term), ("brand", value)) if item}))
        current = " aria-current=true" if value == brand else ""
        mark = brand_mark(label) if value else icon("grid")
        return (f"<a class='outline-button' href='/?{url}'{current}>{mark}{escape(label)}"
                f"<span class='chip-count'>{count}</span></a>")

    chips = chip("Tất cả", "", len(products)) + "".join(
        chip(name, name, count) for name, count in sorted(brands.items(), key=lambda item: item[0].casefold()))
    filters = (f"<form class='filters'><label class='search'>{icon('search')}<input name='q' aria-label='Tìm sản phẩm' "
               f"value='{escape(term)}' placeholder='Tìm sản phẩm…'></label><input type='hidden' name='brand' value='{escape(brand)}'>"
               "<button>Tìm</button><a class='outline-button' href='/'>Làm mới</a>"
               "<a class='outline-button' href='/products/new'>Thêm sản phẩm</a></form>")
    rate_note = f"Giá USDT theo tỷ giá {vnd(rate)}/USDT." if rate else "Đặt tỷ giá USDT trong Cấu hình bot › Binance để xem giá USDT."
    body = (f"<nav class='related-tabs brand-chips' aria-label='Thương hiệu'>{chips}</nav>"
            f"<p class='context'><strong>{len(rows)} sản phẩm</strong> · Giá bot là giá khách trả; để trống khi sửa để bán theo "
            "giá nguồn. Chọn và sắp xếp gói Nổi bật trong <a href='/bot-config?tab=featured'>Cấu hình bot › Sản phẩm nổi bật</a>. "
            f"{rate_note}</p>"
            + table_html(("#", "Tên sản phẩm", "Giá bot", "Giá USDT", "Chưa bán", "Hành động"), rows,
                         empty="Không có sản phẩm phù hợp.", kind="products"))
    return (page_heading("Sản phẩm", "Gói từ nguồn hàng và hàng tự nhập của bạn, bán trực tiếp trong bot.")
            + message + summary + management_panel("Sản phẩm và tồn kho", body, controls=filters))


def category_input(category=""):
    options = "".join(f"<option{' selected' if label == category else ''}>{escape(label)}</option>"
                      for label in sorted(BRANDS.values(), key=str.casefold))
    return ("<label>Danh mục <select name='category'><option value=''>Tự nhận theo tên sản phẩm</option>"
            f"{options}</select><small>Bot xếp sản phẩm vào mục thương hiệu này và dùng emoji của mục đó.</small></label>")


def text_inputs(description="", guide=""):
    return (f"<label>Mô tả sản phẩm <textarea name='description' rows='4' maxlength='{MAX_DESCRIPTION}' "
            f"placeholder='Ví dụ: Tài khoản dùng riêng, bảo hành 30 ngày'>{escape(description)}"
            "</textarea><small>Hiện trong trang chi tiết sản phẩm trên bot.</small></label>"
            f"<label>Hướng dẫn sử dụng <textarea name='guide' rows='4' maxlength='{MAX_GUIDE}' "
            f"placeholder='Ví dụ: Đăng nhập trên web, không đổi mật khẩu'>{escape(guide)}</textarea>"
            "<small>Bot gửi cho khách ngay sau tài khoản đã mua.</small></label>")


def new_product_page(*, error="", form=None):
    value = {key: (form or {}).get(key, [""])[0] for key in ("name", "price", "category", "description", "guide", "items")}
    form = ("<form class='config-form' method='post' action='/products/new'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
            f"<label>Tên sản phẩm <input name='name' maxlength='120' required value='{escape(value['name'])}' "
            "placeholder='Ví dụ: Netflix Premium 1 tháng'></label>" + category_input(value["category"]) +
            f"<label>Giá bán (VND) <input name='price' inputmode='numeric' maxlength='13' required "
            f"value='{escape(value['price'])}' placeholder='Ví dụ: 50000'></label>"
            "<label>Loại sản phẩm <input value='Tài khoản cấp sẵn' disabled></label>"
            + text_inputs(value["description"], value["guide"]) +
            "<label>Tài khoản ban đầu (tùy chọn) <textarea name='items' rows='6' placeholder='Mỗi dòng một tài khoản, "
            f"ví dụ email|mật khẩu'>{escape(value['items'])}</textarea>"
            "<small>Bot giao lần lượt từng dòng cho khách sau khi thanh toán.</small></label>"
            "<div class='adjustment-buttons'><button>Thêm sản phẩm</button>"
            "<a class='outline-button' href='/'>Quay lại</a></div></form>")
    notice = f"<p class='notice notice-error' role='alert'>{escape(error)}</p>" if error else ""
    return ("<a class='back-link' href='/'>← Sản phẩm</a>" + page_heading("Thêm sản phẩm", "Bán tài khoản bạn tự nhập kho.")
            + notice + management_panel("Sản phẩm mới", form))


SAVED = {"1": "Đã lưu sản phẩm.", "created": "Đã thêm sản phẩm.", "stock": "Đã nhập thêm tài khoản vào kho.",
         "item": "Đã xóa tài khoản khỏi kho."}


def product_page(product, offer, own_row, orders, *, saved="", error="", rate=None):
    reference = source_ref(product.product_id)
    price = shop_price(product, offer)
    hidden = not own_row["active"] if own_row else bool(offer and offer["stock_limit"] == 0)
    name = brand_label(product, own_row)
    fields = [("Nguồn", "Hàng của shop" if own_row else "Nguồn hàng"), ("Thương hiệu", escape(name))]
    if not own_row:
        fields.append(("Giá nguồn", escape(product.price_label())))
    fields += [("Giá bot", vnd(price) if price is not None else "Chưa hỗ trợ giao tự động"),
               ("Giá USDT", usdt(price, rate)),
               ("Chưa bán", format_stock(orders.remaining(product, offer))),
               ("Trạng thái", "Đang ẩn khỏi bot" if hidden else "Đang bán"),
               ("Nổi bật", ("Có" if offer and offer["featured"] else "Không")
                + " · <a href='/bot-config?tab=featured'>Sửa trong Cấu hình bot</a>")]
    if own_row:
        edit = (f"<label>Tên sản phẩm <input name='name' maxlength='120' required value='{escape(own_row['name'])}'></label>"
                + category_input(own_row["category"] or "") +
                f"<label>Giá bán (VND) <input name='price' inputmode='numeric' maxlength='13' required value='{own_row['price']}'></label>"
                + text_inputs(own_row["description"], own_row["guide"]))
    else:
        current = offer["sale_price"] if offer and offer["sale_price"] else ""
        cap = offer["stock_limit"] if offer and offer["stock_limit"] is not None else ""
        source = sale_cost(product)
        edit = (f"<label>Giá bot (VND) <input name='sale_price' inputmode='numeric' maxlength='13' value='{current}' "
                f"placeholder='Theo giá nguồn{f' · {vnd(source)}' if source else ''}'>"
                "<small>Khách trả giá này; cửa hàng vẫn mua ở nguồn theo giá nguồn. Để trống để bán theo giá nguồn.</small></label>"
                f"<label>Giới hạn bán <input type='number' min='0' max='100000' name='limit' value='{cap}' placeholder='Theo kho'>"
                "<small>Để trống để bán theo tồn nguồn hàng, nhập 0 để ẩn gói.</small></label>")
    form = (f"<form class='config-form' method='post' action='/products/{reference}'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>{edit}"
            "<div class='adjustment-buttons'><button>Lưu</button>"
            f"<a class='outline-button' href='/products/{reference}'>Tải lại</a></div></form>")
    sections = (f"<section class='panel'>{details_html(fields)}<div class='related-tabs'>"
                f"{visibility_form(product, hidden, 'product')}</div></section>" + management_panel("Sửa sản phẩm", form))
    if own_row:
        sections += stock_sections(own_row["sku"], reference, orders)
    notice = (f"<p class='notice notice-error' role='alert'>{escape(error)}</p>" if error else
              f"<p class='notice' role='status'>{SAVED[saved]}</p>" if saved in SAVED else "")
    return ("<a class='back-link' href='/'>← Sản phẩm</a>" + page_heading(escape(product.name)) + notice + sections)


def stock_sections(sku, reference, orders):
    items = orders.db.execute("""
        SELECT i.id, i.content, o.id AS order_id, o.created FROM inventory AS i LEFT JOIN orders AS o ON o.item_id=i.id
        WHERE i.sku=? ORDER BY o.id IS NOT NULL, i.id DESC LIMIT 300
    """, (sku,)).fetchall()
    rows = []
    for item in items:
        if item["order_id"]:
            code = item["order_id"].rpartition("-")[0] or item["order_id"]
            status = (f"{status_html('Đã bán', 'success')}<small><a href='/orders/{escape(code)}'>{escape(code)}</a>"
                      f" · {date_label(item['created'])}</small>")
            action = ""
        else:
            status = status_html("Chưa bán")
            action = (f"<form method='post' action='/products/{reference}/items'>"
                      f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
                      f"<button class='secondary' name='item' value='{item['id']}'>Xóa</button></form>")
        rows.append((f"<code>{escape(item['content'])}</code>", status, action))
    sold = orders.db.execute("SELECT 1 FROM orders WHERE sku=? LIMIT 1", (sku,)).fetchone()
    add = (f"<form class='config-form' method='post' action='/products/{reference}/stock'>"
           f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
           "<label>Tài khoản <textarea name='items' rows='6' required placeholder='Mỗi dòng một tài khoản, ví dụ email|mật khẩu'>"
           "</textarea><small>Dòng trùng với tài khoản đã có sẽ được bỏ qua.</small></label>"
           "<div><button>Thêm vào kho</button></div></form>")
    remove = ("<p>Sản phẩm đã có đơn nên chỉ ẩn được, không xóa được.</p>" if sold else
              f"<form method='post' action='/products/{reference}/delete'><input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
              "<p>Xóa sản phẩm cùng mọi tài khoản chưa bán trong kho.</p><button class='secondary'>Xóa sản phẩm</button></form>")
    return (f"<section class='panel' id='add-stock'><h2>Thêm tài khoản</h2>{add}</section>"
            f"<section id='stock'><h2 class='history-heading'>Kho tài khoản</h2>"
            + table_html(("Tài khoản", "Trạng thái", "Thao tác"), rows, empty="Kho trống.", kind="stock")
            + f"</section><section class='panel'><h2>Xóa sản phẩm</h2>{remove}</section>")


def parse_price(value, *, optional=False):
    value = value.strip().replace(".", "")
    if optional and not value:
        return None
    if not re.fullmatch(r"[0-9]{1,10}", value) or not 1_000 <= int(value) <= MAX_PRICE:
        raise ValueError("Giá cần là số nguyên từ 1.000 đến 1.000.000.000 VND.")
    return int(value)


def parse_name(value):
    value = value.strip()
    if not 1 <= len(value) <= 120 or not value.isprintable():
        raise ValueError("Tên sản phẩm cần từ 1 đến 120 ký tự trên một dòng.")
    return value


def parse_details(fields):
    """Category label (empty for the name's brand), description and usage guide from a product form."""
    category, description, guide = (fields.get(key, [""])[0].replace("\r\n", "\n").strip()
                                     for key in ("category", "description", "guide"))
    if category and category not in BRAND_KEYS:
        raise ValueError("Danh mục chưa hợp lệ.")
    if len(description) > MAX_DESCRIPTION or len(guide) > MAX_GUIDE:
        raise ValueError(f"Mô tả tối đa {MAX_DESCRIPTION} ký tự, hướng dẫn tối đa {MAX_GUIDE} ký tự.")
    return category, description, guide


def parse_items(value, *, optional=False):
    items = list(dict.fromkeys(line.strip() for line in value.splitlines() if line.strip()))
    if (not items and not optional) or len(items) > 2_000 or any(len(item) > 1_000 for item in items):
        raise ValueError("Nhập mỗi tài khoản một dòng, tối đa 2.000 dòng và 1.000 ký tự mỗi dòng.")
    return items
