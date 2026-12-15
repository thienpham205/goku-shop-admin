"""Trang sản phẩm nguồn hàng và giới hạn bán."""

from contextlib import closing
from html import escape
from urllib.parse import urlencode

from app.bot.navigation import BRANDS, product_brand, search_text
from app.services.supplier import SupplierCatalog, format_stock, sale_cost

from .layout import FORM_TOKEN, icon, management_panel, status_html, table_html

def open_catalog(database):
    return SupplierCatalog(database.with_name("canboso.sqlite3"))


def read_catalog(database):
    with closing(open_catalog(database)) as catalog:
        return catalog.load()


def product_table(products, orders, offers, query, brand):
    rows = []
    normalized = search_text(query)
    for product in products:
        name = BRANDS[product_brand(product.name)]
        if (brand and name != brand) or (normalized and normalized not in search_text(product.name + " " + name)):
            continue
        offer = offers.get(product.product_id)
        cap = offer["stock_limit"] if offer and offer["stock_limit"] is not None else ""
        edit = status_html("Chưa hỗ trợ giao tự động")
        if sale_cost(product) is not None or offer:
            edit = (f'<form method="post" class="edit" action="/products">'
                    f'<input type="hidden" name="csrf" value="{FORM_TOKEN}">'
                    f'<input type="hidden" name="product" value="{escape(product.product_id, quote=True)}">'
                    f'<input type="hidden" name="return" value="{escape(urlencode({"q":query,"brand":brand}),quote=True)}">'
                    f'<input type="number" min="0" max="100000" name="limit" value="{cap}" '
                    f'aria-label="Giới hạn bán cho {escape(product.name)}" placeholder="Theo kho">'
                    f'<label class="config-checkbox"><input type="checkbox" name="featured" value="1"'
                    f'{" checked" if offer and offer["featured"] else ""}> Nổi bật</label>'
                    '<button type="submit" class="secondary">Lưu</button></form>')
        product_cell = f'<strong>{escape(product.name)}</strong><br><span class="tag">{escape(name)}</span>'
        stock_cell = f"{escape(product.stock_label())}<small>Có thể bán {format_stock(orders.remaining(product, offer))}</small>"
        rows.append((product_cell, f"<span class='number'>{escape(product.price_label())}</span>", stock_cell, edit))
    options = "".join(f'<option{" selected" if name == brand else ""}>{escape(name)}</option>'
                      for name in sorted({BRANDS[product_brand(p.name)] for p in products}))
    clear = '<a class="quiet-link" href="/">Bỏ lọc</a>' if query or brand else ""
    total = f"{len(rows):,}".replace(",", ".")
    filters = (f'<form class="filters"><label class="search">{icon("search")}<input name="q" aria-label="Tìm sản phẩm" value="{escape(query)}" placeholder="Tìm theo tên sản phẩm"></label>'
               f'<select name="brand" aria-label="Thương hiệu"><option value="">Tất cả thương hiệu</option>{options}</select>'
               f'<button>Lọc</button>{clear}</form>')
    body = (f'<p class="context"><strong>{total} gói</strong> · Để trống giới hạn bán để dùng tồn nguồn hàng hoặc nhập 0 để ẩn gói. Gói Nổi bật hiện ở mục 🔥 đầu danh mục trong bot.</p>'
            + table_html(("Sản phẩm", "Giá nguồn", "Tồn nguồn", "Giới hạn bán"), rows,
                         empty="Không có sản phẩm phù hợp.", kind="products"))
    return management_panel("Sản phẩm và tồn kho", body, controls=filters)
