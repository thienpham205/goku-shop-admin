"""Tab Sản phẩm nổi bật của Cấu hình bot: chọn, sắp xếp và xem trước menu danh mục trên bot."""

from dataclasses import replace
from html import escape
from urllib.parse import urlencode

from app.bot.navigation import BRAND_KEYS, BRANDS, brand_sort_key, listing_brands, listing_label, search_text
from app.services.payments.sepay_orders import shop_price
from app.services.supplier import format_stock, sale_cost, source_ref

from .catalog import brand_label, brand_mark, is_hidden
from .layout import FORM_TOKEN, icon, management_panel, status_html

MAX_CHOICES = 60


def bot_stock(products, own, orders, offers):
    """What the bot lists, as it counts it: (product, units left) for each product it still sells."""
    available = []
    for product in products:
        row = own.get(product.product_id)
        if row and not row["active"]:
            continue
        offer = offers.get(product.product_id)
        count = product.stock
        if count > 0 and (offer or row):
            count = orders.remaining(product, offer)
        if count >= product.purchase_requirements.get("quantityFixed", 1):
            available.append((product, count))
    return available


def price_label(product, offer):
    """The unit price as the bot's buttons show it."""
    custom = offer["sale_price"] if offer and shop_price(product, offer) is not None else None
    return replace(product, amount=str(custom)).compact_price() if custom else product.compact_price()


def preview(stock, own, offers, featured):
    """The bot's catalog menu: the brand grid, then one button per featured product."""
    keys = set()
    for product, _ in stock:
        row = own.get(product.product_id)
        keys.update((BRAND_KEYS[row["category"]],) if row and row["category"] in BRAND_KEYS else listing_brands(product.name))
    cells = "".join(f"<span>{brand_mark(BRANDS[key])}<b>{escape(BRANDS[key])}</b></span>"
                    for key in sorted(keys, key=brand_sort_key))
    counts = dict((product.product_id, count) for product, count in stock)
    picks = "".join(
        f"<span>{brand_mark(brand_label(product, own.get(product.product_id)))}<b>{escape(listing_label(product.name))} | "
        f"{escape(price_label(product, offers.get(product.product_id)))} | 📦 {format_stock(counts[product.product_id])}</b></span>"
        for product in featured if product.product_id in counts)
    empty = "" if keys else "<p>Bot chưa có sản phẩm còn hàng.</p>"
    return (f"<section class='panel bot-preview'><h2>Menu danh mục trên bot</h2>"
            "<p class='context'>Bot hiện các thương hiệu còn hàng, rồi tới từng sản phẩm nổi bật còn hàng.</p>"
            f"{empty}<div class='bot-keyboard'><div class='bot-brands'>{cells}</div>"
            f"<div class='bot-picks'>{picks}</div></div></section>")


def action_form(product_id, action, label, back, *, css="secondary"):
    return (f"<form method='post' action='/bot-config/featured'><input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
            f"<input type='hidden' name='product' value='{source_ref(product_id)}'>"
            f"<input type='hidden' name='back' value='{escape(back, quote=True)}'>"
            f"<button class='{css}' name='action' value='{action}'>{label}</button></form>")


def featured_page(products, own, orders, query, *, error=""):
    view = "add" if query.get("view") == ["add"] else ""
    term = query.get("q", [""])[0][:100].strip()
    offers = orders.offers()
    ids = orders.featured()
    by_id = {product.product_id: product for product in products}
    stock = bot_stock(products, own, orders, offers)
    selling = {product.product_id for product, _ in stock}
    back = urlencode({key: value for key, value in (("view", view), ("q", term)) if value})
    tabs = "".join(
        f"<a class='outline-button' href='/bot-config?tab=featured{suffix}'" + (" aria-current='page'" if key == view else "")
        + f">{label}</a>" for key, suffix, label in (
            ("", "", f"Sản phẩm nổi bật<span class='chip-count'>{len(ids)}</span>"), ("add", "&amp;view=add", "Thêm sản phẩm")))
    if view == "add":
        normalized = search_text(term)
        choices = [product for product in sorted(products, key=lambda item: item.name.casefold())
                   if product.product_id not in ids and product.product_id in selling
                   and (not normalized or normalized in search_text(f"{product.name} {brand_label(product, own.get(product.product_id))}"))]
        rows = "".join(
            f"<li>{brand_mark(brand_label(product, own.get(product.product_id)))}<span>{escape(product.name)}"
            f"<small>{escape(price_label(product, offers.get(product.product_id)))}</small></span>"
            f"{action_form(product.product_id, 'add', 'Thêm', back, css='')}</li>"
            for product in choices[:MAX_CHOICES])
        more = (f"<p class='context'>Hiện {MAX_CHOICES}/{len(choices)} sản phẩm, tìm theo tên để thu hẹp.</p>"
                if len(choices) > MAX_CHOICES else "")
        search = ("<form class='filters'><input type='hidden' name='tab' value='featured'><input type='hidden' name='view' value='add'>"
                  f"<label class='search'>{icon('search')}<input name='q' aria-label='Tìm sản phẩm' value='{escape(term)}' "
                  "placeholder='Tìm sản phẩm còn hàng…'></label><button>Tìm</button></form>")
        body = search + more + (f"<ol class='pick-list'>{rows}</ol>" if rows else "<p>Không có sản phẩm phù hợp.</p>")
        title = "Thêm sản phẩm nổi bật"
    else:
        rows = []
        for index, product_id in enumerate(ids, 1):
            product = by_id.get(product_id)
            name = product.name if product else "Gói không còn trong nguồn hàng"
            mark = brand_mark(brand_label(product, own.get(product_id))) if product else ""
            if product_id in selling:
                status = ""
            elif product and is_hidden(product, offers.get(product_id), own):
                status = status_html("Đang ẩn", "attention")
            else:
                status = status_html("Hết hàng" if product else "Không còn bán", "attention")
            moves = (action_form(product_id, "up", "↑", back) if index > 1 else "") + (
                action_form(product_id, "down", "↓", back) if index < len(ids) else "")
            rows.append(f"<li><span class='pick-index'>{index}</span>{mark}<span>{escape(name)}{status}</span>"
                        f"<div class='pick-actions'>{moves}{action_form(product_id, 'remove', 'Bỏ ra', back)}</div></li>")
        body = ("<p class='context'>Bấm ↑ ↓ để đổi thứ tự; gói hết hàng hoặc đang ẩn tạm thời không hiện trên bot.</p>"
                + (f"<ol class='pick-list'>{''.join(rows)}</ol>" if rows else
                   "<p>Chưa có sản phẩm nổi bật. Mở <a href='/bot-config?tab=featured&amp;view=add'>Thêm sản phẩm</a> để chọn.</p>"))
        title = "Danh sách sản phẩm nổi bật"
    notice = f"<p class='notice notice-error' role='alert'>{escape(error)}</p>" if error else ""
    featured = [by_id[product_id] for product_id in ids if product_id in by_id]
    return (notice + "<div class='featured-layout'>" + preview(stock, own, offers, featured)
            + "<div>" + f"<nav class='related-tabs order-shortcuts' aria-label='Sản phẩm nổi bật'>{tabs}</nav>"
            + management_panel(title, body) + "</div></div>")


def offer_values(product, offer):
    """The offer columns to keep when only the featured flag changes."""
    return ((offer["price"], offer["stock_limit"], offer["sale_price"]) if offer else (sale_cost(product) or 0, None, None))
