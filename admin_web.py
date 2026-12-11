"""Trang quản trị cửa hàng chạy trên chính máy của bot."""

from contextlib import closing
from datetime import datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
from secrets import token_urlsafe
from urllib.parse import parse_qs, urlencode, urlsplit

from binance_topups import BINANCE_CHANNELS, usdt_label
from catalog_navigation import BRANDS, product_brand, search_text
from sepay_orders import BankOrders, STATES, TOPUP_STATES, VN_TIME, WITHDRAWAL_CODE, WITHDRAWAL_STATES
from shop_store import ShopStore
from supplier import SupplierCatalog, sale_cost
from sepay import Sepay, SepayError

PORT = 4194
ROOT = Path(__file__).resolve().parent
ORIGIN = f"http://127.0.0.1:{PORT}"
FORM_TOKEN = token_urlsafe(24)
PAGE_SIZE = 40
ORDER_CODE = re.compile(r"TMS[0-9A-F]{12}")
STYLES = Path(__file__).with_suffix(".css").read_text(encoding="utf-8")
NAVIGATION = (
    ("/", "Sản phẩm", "grid"),
    ("/orders", "Đơn hàng", "receipt"),
    ("/wallet", "Nạp ví", "deposit"),
    ("/withdrawals", "Rút ví", "withdraw"),
    ("/sepay", "Tiền vào SePay", "bank"),
)


def icon(name):
    return f"<span class='icon icon-{name}' aria-hidden='true'></span>"


def admin_shell(content, active, shop_name, bot_username):
    links = "".join(
        f"<a href='{path}'" + (" aria-current='page'" if path == active else "") + f">{icon(symbol)}{label}</a>"
        for path, label, symbol in NAVIGATION
    )
    bot = ""
    if re.fullmatch(r"[A-Za-z0-9_]{5,32}", bot_username):
        bot = (f"<a class='bot-link' href='https://t.me/{bot_username}' target='_blank' rel='noopener noreferrer'>"
               f"{icon('telegram')}<span>Mở bot Telegram<small>@{bot_username}</small></span><b aria-hidden='true'>↗</b></a>")
    shop = escape(shop_name)
    initial = escape(shop_name[:1].upper())
    return ("<!doctype html><html lang='vi'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Quản trị · {shop}</title><style>{STYLES}</style></head><body>"
            "<a class='skip-link' href='#content'>Đến nội dung</a><div class='workspace'>"
            f"<aside class='sidebar'><a class='brand' href='/'><span class='brand-mark' aria-hidden='true'>{initial}</span>"
            f"<span><strong>{shop}</strong><small>Quản trị cửa hàng</small></span></a>"
            f"<nav aria-label='Quản trị'>{links}</nav>{bot}</aside>"
            f"<main id='content' class='content'>{content}</main></div></body></html>")


def page_heading(title, subtitle="", *, hero=False):
    description = f"<p>{subtitle}</p>" if subtitle else ""
    style = " heading-hero" if hero else ""
    return f"<header class='page-heading{style}'><h1>{title}</h1>{description}</header>"


def metric(label, value, symbol, tone):
    return (f"<div class='metric'><div class='metric-icon {tone}'>{icon(symbol)}</div>"
            f"<div><span>{label}</span><strong>{value}</strong></div></div>")


def vnd(value):
    return f"{value:,}".replace(",", ".") + " ₫"


def status_html(text, css=""):
    return f'<span class="status {css}">{escape(text)}</span>'


def read_catalog(database):
    with closing(SupplierCatalog(database.with_name("canboso.sqlite3"))) as catalog:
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
                    '<button type="submit" class="secondary">Lưu</button></form>')
        product_cell = f'<strong>{escape(product.name)}</strong><br><span class="tag">{escape(name)}</span>'
        stock_cell = f"{escape(product.stock_label())}<small>Có thể bán {orders.remaining(product, offer)}</small>"
        rows.append((product_cell, f"<span class='number'>{escape(product.price_label())}</span>", stock_cell, edit))
    options = "".join(f'<option{" selected" if name == brand else ""}>{escape(name)}</option>'
                      for name in sorted({BRANDS[product_brand(p.name)] for p in products}))
    clear = '<a class="quiet-link" href="/">Bỏ lọc</a>' if query or brand else ""
    total = f"{len(rows):,}".replace(",", ".")
    return (f'<section><div class="section-heading"><h2>Sản phẩm và tồn kho</h2><span class="tag">{total} gói</span></div>'
            '<p class="context">Để trống giới hạn bán để dùng tồn Canboso hoặc nhập 0 để ẩn gói.</p>'
            f'<form class="filters"><label class="search">{icon("search")}<input name="q" aria-label="Tìm sản phẩm" value="{escape(query)}" placeholder="Tìm theo tên sản phẩm"></label>'
            f'<select name="brand" aria-label="Thương hiệu"><option value="">Tất cả thương hiệu</option>{options}</select>'
            f'<button>Lọc</button>{clear}</form>'
            + table_html(("Sản phẩm", "Giá nguồn", "Tồn nguồn", "Giới hạn bán"), rows,
                         empty="Không có sản phẩm phù hợp.", kind="products")
            + "</section>")


ORDER_EXTRA = """, debit.delta AS wallet_debit"""
ORDER_JOIN = """LEFT JOIN wallet_ledger AS debit ON debit.kind='purchase' AND debit.reference=t.code"""
SECTIONS = {
    "orders": ("bank_orders", "Đơn hàng Telegram", STATES,
               ("Mã đơn", "Khách hàng", "Sản phẩm", "SL", "Tổng đơn", "Đã thu", "Trạng thái")),
    "wallet": ("wallet_topups", "Nạp ví Telegram", TOPUP_STATES,
               ("Mã nạp", "Khách hàng", "Kênh nạp", "Yêu cầu", "Thực nhận", "Cộng vào ví", "Trạng thái")),
    "withdrawals": ("wallet_withdrawals", "Yêu cầu rút ví", WITHDRAWAL_STATES,
                    ("Mã rút", "Khách hàng", "Số tiền", "Ngân hàng", "Trạng thái")),
}


def date_label(stamp):
    return datetime.fromtimestamp(stamp, VN_TIME).strftime("%d/%m/%Y %H:%M") if stamp is not None else "—"


def optional_vnd(value):
    return "—" if value is None else vnd(value)


def customer_html(row, destination):
    buyer = row["buyer"]
    name = row["display_name"] or ""
    username = f"@{row['username']}" if row["username"] else ""
    label = name or username or str(buyer)
    sub = " · ".join(part for part in (username if name else "", str(buyer) if name or username else "") if part)
    return (f"<a class='customer-name' href='/{destination}?buyer={buyer}'>{escape(label)}</a>"
            + (f"<small>{escape(sub)}</small>" if sub else ""))


def state_label(state, mapping):
    style = {
        "fulfilled": "success", "credited": "success", "paid": "success",
        "review": "attention", "pending": "attention", "awaiting_supplier_funds": "attention",
        "processing": "progress", "sending": "progress", "supplier_pending": "progress",
    }.get(state, "")
    return status_html(mapping.get(state, state), style)


def table_html(columns, rows, *, empty="Không có giao dịch phù hợp.", kind):
    labels = tuple(escape(label) for label in columns)
    headings = "".join(f"<th scope='col' role='columnheader'>{label}</th>" for label in labels)
    body = "".join(
        "<tr role='row'>"
        + "".join(f"<td role='cell'><span class='cell-label' aria-hidden='true'>{label}</span>"
                  f"<div class='cell-value'>{cell}</div></td>" for label, cell in zip(labels, cells, strict=True))
        + "</tr>" for cells in rows
    )
    if not body:
        return f"<div class='empty-state'>{icon('receipt')}<p>{empty}</p></div>"
    return (f"<div class='table table-{kind}'><table role='table'><thead role='rowgroup'>"
            f"<tr role='row'>{headings}</tr></thead><tbody role='rowgroup'>{body}</tbody></table></div>")


def transaction_cells(row, section, states):
    code = escape(row["code"])
    date = date_label(row["created"])
    reference = (f"<a class='record-link' href='/{section}/{code}'><code>{code}</code></a>"
                 if section != "wallet" else f"<code class='record-code'>{code}</code>")
    identifier = f"{reference}<small>{date}</small>"
    state = state_label(row["state"], states)
    if section == "orders":
        paid = -row["wallet_debit"] if row["wallet_debit"] is not None else row["received_amount"]
        method = "Ví Telegram" if row["wallet_debit"] is not None else "SePay"
        return (identifier, customer_html(row, "wallet"), escape(row["title"]), row["quantity"],
                f"<span class='number'>{vnd(row['amount'])}</span><small>{method}</small>",
                f"<span class='number'>{optional_vnd(paid)}</span>", state)
    if section == "wallet":
        is_crypto = row["channel"] in BINANCE_CHANNELS
        method = BINANCE_CHANNELS.get(row["channel"], "SePay")
        quote = usdt_label(row["crypto_units"]) if is_crypto else vnd(row["amount"])
        received = row["received_amount"]
        actual = usdt_label(received) if is_crypto and received is not None else optional_vnd(received)
        credited = optional_vnd(row["amount"] if row["state"] == "credited" else None)
        return (identifier, customer_html(row, "orders"), f"<span class='tag'>{method}</span>",
                quote, actual, f"<span class='number'>{credited}</span>", state)
    account = f"•••• {escape(row['account'][-4:])}"
    return (identifier, customer_html(row, "orders"), f"<span class='number'>{vnd(row['amount'])}</span>",
            f"{escape(row['bank'])}<small>{account}</small>", state)


def transactions_page(orders, section, query):
    table, title, states, columns = SECTIONS[section]
    term = query.get("q", [""])[0][:100].strip()
    state = query.get("state", [""])[0]
    buyer = query.get("buyer", [""])[0]
    page = query.get("page", [""])[0]
    page = max(1, int(page)) if re.fullmatch(r"[0-9]{1,7}", page) else 1
    predicates, params = [], []
    if term:
        fields = ["t.code", "CAST(t.buyer AS TEXT)", "c.display_name", "c.username"]
        if section == "orders":
            fields += ["t.title", "t.provider_code", "t.transaction_id"]
        elif section == "wallet":
            fields += ["t.transaction_id"]
        else:
            fields += ["t.payout_reference", "t.bank"]
        orders.db.create_function("shop_search", 1, lambda value: search_text(value or ""), deterministic=True)
        normalized = search_text(term)
        predicates.append("(" + " OR ".join(f"instr(shop_search({field}),?)>0" for field in fields) + ")")
        params.extend([normalized] * len(fields))
    if state in states:
        predicates.append("t.state=?")
        params.append(state)
    if re.fullmatch(r"[0-9]{1,16}", buyer):
        predicates.append("t.buyer=?")
        params.append(int(buyer))
    where = "WHERE " + " AND ".join(predicates) if predicates else ""
    extra, join = (ORDER_EXTRA, ORDER_JOIN) if section == "orders" else ("", "")
    result = orders.db.execute(f"""
        SELECT t.*, c.display_name, c.username {extra}
        FROM {table} AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer {join}
        {where} ORDER BY t.created DESC, t.rowid DESC LIMIT ? OFFSET ?
    """, (*params, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)).fetchall()
    options = "".join(f"<option value='{key}'{' selected' if state == key else ''}>{escape(label)}</option>"
                      for key, label in states.items())
    clear = f"<a class='quiet-link' href='/{section}'>Bỏ lọc</a>" if term or state in states or buyer else ""
    control = (f"<form class='filters'><label class='search'>{icon('search')}"
               f"<input name='q' aria-label='Tìm giao dịch' value='{escape(term)}' "
               f"placeholder='Tìm mã, tên, @username hoặc Telegram ID'></label>"
               f"<input type='hidden' name='buyer' value='{escape(buyer)}'>"
               f"<select name='state' aria-label='Trạng thái'><option value=''>Mọi trạng thái</option>{options}</select>"
               f"<button>Lọc</button>{clear}</form>")
    links = []
    for target, label, show in ((page - 1, "Trang trước", page > 1), (page + 1, "Trang sau", len(result) > PAGE_SIZE)):
        if show:
            url = urlencode({"q": term, "state": state, "buyer": buyer, "page": target})
            links.append(f"<a href='/{section}?{escape(url)}'>{label}</a>")
    pager = f"<div class='pager'>{' '.join(links)}<span class='muted'>Trang {page}</span></div>" if links else ""
    scope = f"<p class='tag'>Telegram ID <code>{escape(buyer)}</code></p>" if re.fullmatch(r"[0-9]{1,16}", buyer) else ""
    empty = {"orders": "Chưa có đơn hàng.", "wallet": "Chưa có yêu cầu nạp ví.",
             "withdrawals": "Chưa có yêu cầu rút ví."}[section] if not clear else "Không có giao dịch phù hợp."
    return (page_heading(title) + scope + control
            + table_html(columns, (transaction_cells(row, section, states) for row in result[:PAGE_SIZE]),
                         empty=empty, kind=section) + pager)


def details_html(values):
    return "<dl class='details'>" + "".join(f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in values) + "</dl>"


def order_details(row):
    paid = -row["wallet_debit"] if row["wallet_debit"] is not None else row["received_amount"]
    method = "Ví Telegram" if row["wallet_debit"] is not None else "SePay"
    info = details_html((
        ("Khách hàng", customer_html(row, "wallet")),
        ("Sản phẩm", escape(row["title"])),
        ("Số lượng", row["quantity"]),
        ("Trạng thái", state_label(row["state"], STATES)),
        ("Tổng đơn", vnd(row["amount"])),
        ("Đã thu", optional_vnd(paid)),
        ("Phương thức", method),
        ("Thời gian tạo", date_label(row["created"])),
        ("Thời gian nhận tiền", date_label(row["paid_at"])),
        ("Mã giao dịch", escape(row["transaction_id"] or "—")),
        ("Mã đơn Canboso", escape(row["provider_code"] or "—")),
    ))
    delivery = "<p>Chưa có dữ liệu bàn giao.</p>"
    if row["state"] == "fulfilled" and row["delivery"]:
        delivery = (f"<p>{'Đã gửi qua Telegram.' if row['notified'] else 'Đang chờ gửi qua Telegram.'}</p>"
                    f"<pre>{escape(row['delivery'])}</pre>")
    return ("<a class='back-link' href='/orders'>← Đơn hàng</a>"
            + page_heading(f"Đơn {escape(row['code'])}")
            + f"<section class='panel'>{info}</section><section class='panel'><h2>Bàn giao</h2>{delivery}</section>")


def withdrawal_details(row, saved=False):
    code = escape(row["code"])
    status = state_label(row["state"], WITHDRAWAL_STATES)
    message = "<p class='notice' role='status'>Đã cập nhật yêu cầu rút.</p>" if saved else ""
    fields = details_html((
        ("Khách hàng", customer_html(row, "orders")),
        ("Số tiền", vnd(row["amount"])),
        ("Trạng thái", status),
        ("Ngân hàng", escape(row["bank"])),
        ("Số tài khoản", escape(row["account"])),
        ("Chủ tài khoản", escape(row["holder"])),
        ("Thời gian yêu cầu", date_label(row["created"])),
        ("Cập nhật gần nhất", date_label(row["updated"])),
        ("Mã chuyển khoản", escape(row["payout_reference"] or "—")),
    ))
    form = (f"<form method='post' action='/withdrawals/{code}'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>")
    actions = ""
    if row["state"] == "pending":
        actions = (form + "<button name='action' value='processing'>Nhận xử lý</button></form>"
                   + form + "<button class='secondary' name='action' value='rejected'>Từ chối và hoàn ví</button></form>")
    elif row["state"] == "processing":
        actions = (form + "<label>Mã chuyển khoản <input name='reference' required maxlength='80'></label>"
                   "<button name='action' value='paid'>Xác nhận đã chuyển</button></form>"
                   + form + "<label><input type='checkbox' name='not_sent' value='1' required> Chưa chuyển tiền</label>"
                   "<button class='secondary' name='action' value='rejected'>Hoàn lại ví</button></form>")
    return ("<a class='back-link' href='/withdrawals'>← Yêu cầu rút ví</a>"
            + page_heading(f"Yêu cầu {code}") + message +
            f"<section class='panel'>{fields}</section>"
            + (f"<section class='panel'><h2>Xử lý yêu cầu</h2><p>Chuyển thủ công qua ngân hàng, sau đó nhập mã giao dịch để báo khách.</p>"
               f"<div class='actions'>{actions}</div></section>" if actions else ""))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def allowed(self):
        return self.headers.get("Host") == f"127.0.0.1:{PORT}" and self.headers.get("Sec-Fetch-Site") != "cross-site"

    def page(self, content, code=200):
        active = "/" + urlsplit(self.path).path.split("/")[1]
        if active == "/products":
            active = "/"
        body = admin_shell(content, active, getattr(self.server, "shop_name", "GoKu Shop"),
                           getattr(self.server, "bot_username", "")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():
            self.send_error(403)
            return
        target = urlsplit(self.path)
        query = parse_qs(target.query)
        if target.path == "/sepay":
            try:
                summary = self.server.sepay.incoming() if self.server.sepay.ready else "Chưa kết nối SePay."
            except SepayError as error:
                summary = str(error)
            self.page(page_heading("Tiền vào SePay") + f"<section class='panel sepay-summary'>{escape(summary)}</section>")
            return
        with closing(ShopStore(self.server.database)) as store:
            orders = BankOrders(store)
            if target.path[1:] in SECTIONS:
                self.page(transactions_page(orders, target.path[1:], query))
                return
            if target.path != "/":
                section, _, code = target.path[1:].partition("/")
                if section == "orders" and ORDER_CODE.fullmatch(code):
                    row = orders.db.execute(f"""
                        SELECT t.*, c.display_name, c.username {ORDER_EXTRA}
                        FROM bank_orders AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer
                        {ORDER_JOIN} WHERE t.code=?
                    """, (code,)).fetchone()
                    if row is not None:
                        self.page(order_details(row))
                        return
                if section == "withdrawals" and WITHDRAWAL_CODE.fullmatch(code):
                    row = orders.db.execute("""
                        SELECT t.*, c.display_name, c.username FROM wallet_withdrawals AS t
                        LEFT JOIN bot_customers AS c ON c.user_id=t.buyer WHERE t.code=?
                    """, (code,)).fetchone()
                    if row is not None:
                        self.page(withdrawal_details(row, saved=query.get("saved") == ["1"]))
                        return
                self.page("<h1>Không tìm thấy giao dịch</h1>", 404)
                return
            updated, products = read_catalog(self.server.database)
            snapshot = date_label(updated) if updated else "Chưa có dữ liệu"
            term = query.get("q", [""])[0][:100].strip()
            brand = query.get("brand", [""])[0][:80]
            offers = orders.offers()
            on_sale = sum(sale_cost(product) is not None and
                          orders.remaining(product, offers.get(product.product_id)) >= product.purchase_requirements.get("quantityFixed", 1)
                          for product in products)
            message = "<p class='notice' role='status'>Đã lưu thiết lập sản phẩm.</p>" if query.get("saved") == ["1"] else ""
            self.page(page_heading("Quản lý cửa hàng", "Giá bán cập nhật từ Canboso. Điều chỉnh số lượng bán theo từng gói.", hero=True)
                      + message + "<section class='metrics' aria-label='Tình trạng danh mục'>"
                      + metric("Gói Canboso", f"{len(products):,}".replace(",", "."), "grid", "tone-green")
                      + metric("Gói đang bán", f"{on_sale:,}".replace(",", "."), "stock", "tone-gold")
                      + metric("Cập nhật gần nhất · GMT+7", snapshot, "clock", "tone-blue")
                      + "</section>" + product_table(products, orders, offers, term, brand))

    def do_POST(self):
        if not self.allowed() or self.headers.get("Origin") != ORIGIN:
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 1 <= length <= 2048:
                raise ValueError
            fields = parse_qs(self.rfile.read(length).decode("utf8"), keep_blank_values=True, max_num_fields=8)
            if fields.get("csrf") != [FORM_TOKEN]:
                self.send_error(403)
                return
        except ValueError:
            self.page("<h1>Dữ liệu biểu mẫu chưa hợp lệ</h1>", 400)
            return
        if self.path == "/products":
            self.save_product(fields)
            return
        prefix = "/withdrawals/"
        if self.path.startswith(prefix) and WITHDRAWAL_CODE.fullmatch(self.path[len(prefix):]):
            self.save_withdrawal(self.path[len(prefix):], fields)
            return
        self.send_error(404)

    def redirect(self, location):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def save_withdrawal(self, code, fields):
        action = fields.get("action", [""])[0]
        reference = fields.get("reference", [""])[0].strip()
        location = f"/withdrawals/{code}"
        try:
            with closing(ShopStore(self.server.database)) as store:
                orders = BankOrders(store)
                # A stale pending-page rejection must not release an in-progress payout.
                changed = orders.resolve_withdrawal(code, action, reference,
                                                    not_sent=fields.get("not_sent") == ["1"])
        except ValueError as error:
            self.page(f"<h1>{escape(str(error))}</h1><p><a href='{location}'>Về yêu cầu rút</a></p>", 400)
            return
        if not changed:
            self.page(f"<h1>Yêu cầu đã thay đổi</h1><p><a href='{location}'>Xem trạng thái hiện tại</a></p>", 409)
            return
        self.redirect(location + "?saved=1")

    def save_product(self, fields):
        try:
            product_id = fields["product"][0]
            cap = fields.get("limit", [""])[0]
            cap = int(cap) if cap else None
            if cap is not None and not 0 <= cap <= 100_000:
                raise ValueError
        except (ValueError, KeyError):
            self.page("<h1>Số lượng chưa hợp lệ</h1><p><a href='/'>Về danh mục</a></p>", 400)
            return
        _, products = read_catalog(self.server.database)
        product = next((p for p in products if p.product_id == product_id), None)
        if product is None:
            self.page("<h1>Không tìm thấy sản phẩm</h1><p><a href='/'>Về danh mục</a></p>", 409)
            return
        with closing(ShopStore(self.server.database)) as store:
            BankOrders(store).save_offer(product_id, sale_cost(product) or 0, cap)
        query = parse_qs(fields.get("return", [""])[0])
        location = "/?" + urlencode({"saved":"1", "q":query.get("q",[""])[0], "brand":query.get("brand",[""])[0]})
        self.redirect(location)


def read_config():
    config = ROOT / ".env"
    values = {}
    if config.is_file():
        for line in config.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.lstrip().startswith("#"):
                values[key.strip()] = value.strip()
    values.update(os.environ)
    return values


def main():
    values = read_config()
    configured = values.get("SHOP_DATABASE", "").strip()
    database = (ROOT / Path(configured).expanduser()).resolve() if configured else None
    if database is None or not database.is_file():
        raise SystemExit("Điền đường dẫn SQLite của bot vào SHOP_DATABASE trong .env.")
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        server.database = database
        server.shop_name = values.get("SHOP_NAME", "").strip() or "GoKu Shop"
        server.bot_username = values.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")
        server.sepay = Sepay(values.get("SEPAY_API_TOKEN", "").strip(),
                             values.get("SEPAY_BANK_ACCOUNT_ID", "").strip(),
                             values.get("SEPAY_SANDBOX", "0") == "1")
        print(f"Quản trị {server.shop_name} · {ORIGIN}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
