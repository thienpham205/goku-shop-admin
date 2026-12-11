"""Trang quản trị cửa hàng chạy trên chính máy của bot."""

from contextlib import ExitStack, closing
import csv
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP, localcontext
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import os
from pathlib import Path
import re
from secrets import token_hex, token_urlsafe
from threading import Thread
from time import time
from urllib.parse import parse_qs, urlencode, urlsplit

from admin_auth import AdminAuth, session_cookie, session_from_cookie
from binance_topups import BINANCE_CHANNELS, usdt_label
from bot_configuration import BOT_DATABASE, BotConfigurationError, BotConfiguration, CONFIG_TABS
from catalog_navigation import BRANDS, product_brand, search_text
from sepay_orders import BankOrders, STATES, TOPUP_STATES, VN_TIME, WITHDRAWAL_CODE, WITHDRAWAL_STATES
from shop_store import ShopStore
from supplier import SupplierCatalog, sale_cost
from sepay import Sepay, SepayError, TOPUP_CODE
from tenant_bots import TenantBots

PORT = 4194
PUBLIC_PORT = 4195
PUBLIC_ADMIN_PORT = 4196
ROOT = Path(__file__).resolve().parent
ORIGIN = f"http://127.0.0.1:{PORT}"
FORM_TOKEN = token_urlsafe(24)
LOGIN_TOKEN = token_urlsafe(24)
PAGE_SIZE = 40
ORDER_PAGE_SIZES = (40, 100, 200)
ORDER_CODE = re.compile(r"TMS[0-9A-F]{12}")
CUSTOMER_PATH = re.compile(r"/visitors/([1-9][0-9]{0,15})")
CUSTOMER_ID = re.compile(r"[1-9][0-9]{0,15}")
ADJUSTMENT_REFERENCE = re.compile(r"ADMIN-[0-9a-f]{32}")
VISITORS_TITLE = "Người truy cập bot"
STYLES = Path(__file__).with_suffix(".css").read_text(encoding="utf-8")
NAVIGATION = (
    ("/bot-config", "Cấu hình bot", "telegram"),
    ("/", "Sản phẩm", "grid"),
    ("/orders", "Đơn hàng", "receipt"),
    ("/wallet", "Nạp ví", "deposit"),
    ("/withdrawals", "Rút ví", "withdraw"),
    ("/visitors", VISITORS_TITLE, "person"),
    ("/sepay", "Tiền vào SePay", "bank"),
)


def icon(name):
    return f"<span class='icon icon-{name}' aria-hidden='true'></span>"


def document(title, content):
    return ("<!doctype html><html lang='vi'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{escape(title)}</title><style>{STYLES}</style></head><body>{content}</body></html>")


def login_destination(value):
    if (not re.fullmatch(r"/[!-~]{0,1023}", value) or value.startswith("//") or "\\" in value
            or value.partition("?")[0] in {"/login", "/logout"}):
        return "/"
    return value


def admin_shell(content, active, shop_name, bot_username, *, onboarding=False):
    title = next((label for path, label, _ in NAVIGATION if path == active), "Quản trị")
    links = "".join(
        f"<a href='{path}'" + (" aria-current='page'" if path == active else "") + f">{icon(symbol)}{label}</a>"
        for path, label, symbol in NAVIGATION
        if not onboarding or path == "/bot-config"
    )
    bot = ""
    if re.fullmatch(r"[A-Za-z0-9_]{5,32}", bot_username):
        bot = (f"<a class='bot-link' href='https://t.me/{bot_username}' target='_blank' rel='noopener noreferrer'>"
               f"{icon('telegram')}<span>Mở bot Telegram<small>@{bot_username}</small></span><b aria-hidden='true'>↗</b></a>")
    shop = escape(shop_name)
    initial = escape(shop_name[:1].upper())
    logout = ("<form class='logout' method='post' action='/logout'>"
              f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'><button>Đăng xuất</button></form>")
    body = ("<a class='skip-link' href='#content'>Đến nội dung</a><div class='workspace'>"
            f"<aside class='sidebar'><a class='brand' href='/'><span class='brand-mark' aria-hidden='true'>{initial}</span>"
            f"<span><strong>{shop}</strong><small>Quản trị cửa hàng</small></span></a>"
            f"<nav aria-label='Quản trị'>{links}</nav><div class='sidebar-actions'>{bot}{logout}</div></aside>"
            f"<main id='content' class='content'>{content}</main></div>")
    return document(f"{title} · {shop_name}", body)


def page_heading(title, subtitle=""):
    description = f"<p>{subtitle}</p>" if subtitle else ""
    return f"<header class='page-heading'><h1>{title}</h1>{description}</header>"


def management_panel(title, body, *, controls="", summary=""):
    return ("<section class='panel management-panel'><div class='management-heading'>"
            f"<h2>{title}</h2>{controls}</div>{summary}{body}</section>")


def metric_strip(label, *cards):
    return f"<div class='metric-strip' aria-label='{label}'>" + "".join(cards) + "</div>"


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
    filters = (f'<form class="filters"><label class="search">{icon("search")}<input name="q" aria-label="Tìm sản phẩm" value="{escape(query)}" placeholder="Tìm theo tên sản phẩm"></label>'
               f'<select name="brand" aria-label="Thương hiệu"><option value="">Tất cả thương hiệu</option>{options}</select>'
               f'<button>Lọc</button>{clear}</form>')
    body = (f'<p class="context"><strong>{total} gói</strong> · Để trống giới hạn bán để dùng tồn Canboso hoặc nhập 0 để ẩn gói.</p>'
            + table_html(("Sản phẩm", "Giá nguồn", "Tồn nguồn", "Giới hạn bán"), rows,
                         empty="Không có sản phẩm phù hợp.", kind="products"))
    return management_panel("Sản phẩm và tồn kho", body, controls=filters)


ORDER_EXTRA = """, debit.delta AS wallet_debit"""
ORDER_JOIN = """LEFT JOIN wallet_ledger AS debit ON debit.kind='purchase' AND debit.reference=t.code"""
SECTIONS = {
    "orders": ("bank_orders", "Đơn hàng Telegram", STATES,
               ("Mã đơn", "Sản phẩm", "SL", "Tổng đơn", "Khách hàng", "Trạng thái", "Thanh toán", "Bàn giao")),
    "wallet": ("wallet_topups", "Nạp ví Telegram", TOPUP_STATES,
               ("Mã nạp", "Khách hàng", "Kênh nạp", "Yêu cầu", "Thực nhận", "Cộng vào ví", "Trạng thái")),
    "withdrawals": ("wallet_withdrawals", "Yêu cầu rút ví", WITHDRAWAL_STATES,
                    ("Mã rút", "Khách hàng", "Số tiền", "Ngân hàng", "Trạng thái")),
}
TRANSACTION_SUMMARIES = {
    "orders": ("Danh sách đơn hàng", "Đã giao", "fulfilled", "Cần đối soát", "review", "receipt"),
    "wallet": ("Yêu cầu nạp ví", "Đã cộng vào ví", "credited", "Chờ chuyển tiền", "pending", "deposit"),
    "withdrawals": ("Danh sách yêu cầu rút", "Đã chuyển", "paid", "Chờ xử lý", "pending", "withdraw"),
}


def date_label(stamp):
    return datetime.fromtimestamp(stamp, VN_TIME).strftime("%d/%m/%Y %H:%M") if stamp is not None else "—"


def optional_vnd(value):
    return "—" if value is None else vnd(value)


def customer_html(row, destination, *, profile=False):
    buyer = row["buyer"]
    name = row["display_name"] or ""
    username = f"@{row['username']}" if row["username"] else ""
    label = name or username or str(buyer)
    sub = " · ".join(part for part in (username if name else "", str(buyer) if name or username else "") if part)
    url = f"/{destination}?buyer={buyer}"
    if profile and row["display_name"] is not None:
        url = f"/visitors/{buyer}"
    return (f"<a class='customer-name' href='{url}'>{escape(label)}</a>"
            + (f"<small>{escape(sub)}</small>" if sub else ""))


def customer_activity_links(buyer, *, profile=False, active=None):
    views = [("orders", "Đơn hàng"), ("wallet", "Nạp ví"), ("withdrawals", "Rút ví")]
    links = [f"<a class='outline-button' href='/{section}?buyer={buyer}'>{label}</a>"
             for section, label in views if section != active]
    if profile:
        links.insert(0, f"<a class='outline-button' href='/visitors/{buyer}'>Hồ sơ ví</a>")
    return f"<nav class='related-tabs' aria-label='Hoạt động khách hàng'>{' '.join(links)}</nav>"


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
        payment = f"<strong class='number'>{optional_vnd(paid)}</strong><small>{method} · {date_label(row['paid_at'])}</small>"
        delivery = "Đã giao" if row["state"] == "fulfilled" else "Chưa giao"
        details = f"<div class='order-delivery'><small>{delivery}</small><a class='outline-button' href='/orders/{code}'>Xem chi tiết</a></div>"
        return (identifier, escape(row["title"]), row["quantity"], f"<span class='number'>{vnd(row['amount'])}</span>",
                customer_html(row, "wallet", profile=True), state, payment, details)
    if section == "wallet":
        is_crypto = row["channel"] in BINANCE_CHANNELS
        method = BINANCE_CHANNELS.get(row["channel"], "SePay")
        quote = usdt_label(row["crypto_units"]) if is_crypto else vnd(row["amount"])
        received = row["received_amount"]
        actual = usdt_label(received) if is_crypto and received is not None else optional_vnd(received)
        credited = optional_vnd(row["amount"] if row["state"] == "credited" else None)
        return (identifier, customer_html(row, "orders", profile=True), f"<span class='tag'>{method}</span>",
                quote, actual, f"<span class='number'>{credited}</span>", state)
    account = f"•••• {escape(row['account'][-4:])}"
    return (identifier, customer_html(row, "orders", profile=True), f"<span class='number'>{vnd(row['amount'])}</span>",
            f"{escape(row['bank'])}<small>{account}</small>", state)


def orders_csv(rows):
    def text_cell(value):
        return "'" + value if value.lstrip(" \r\n\t").startswith(("=", "+", "-", "@")) else value

    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("Mã đơn", "Sản phẩm", "Số lượng", "Tổng đơn (VND)", "Khách hàng", "Chat ID",
                     "Trạng thái", "Đã thu (VND)", "Thời điểm thanh toán"))
    for row in rows:
        paid = -row["wallet_debit"] if row["wallet_debit"] is not None else row["received_amount"]
        writer.writerow((row["code"], text_cell(row["title"]), row["quantity"], row["amount"],
                         text_cell(row["display_name"] or row["username"] or ""), row["buyer"],
                         STATES.get(row["state"], row["state"]), paid, date_label(row["paid_at"])))
    return output.getvalue()


def transactions_page(orders, section, query, *, export=False):
    table, title, states, columns = SECTIONS[section]
    term = query.get("q", [""])[0][:100].strip()
    state = query.get("state", [""])[0]
    buyer = query.get("buyer", [""])[0]
    page = query.get("page", [""])[0]
    page = max(1, int(page)) if re.fullmatch(r"[0-9]{1,7}", page) else 1
    limit = query.get("limit", [""])[0]
    page_size = next((size for size in ORDER_PAGE_SIZES if str(size) == limit), PAGE_SIZE) if section == "orders" else PAGE_SIZE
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
    if CUSTOMER_ID.fullmatch(buyer):
        predicates.append("t.buyer=?")
        params.append(int(buyer))
    else:
        buyer = ""
    where = "WHERE " + " AND ".join(predicates) if predicates else ""
    extra, join = (ORDER_EXTRA, ORDER_JOIN) if section == "orders" else ("", "")
    result = orders.db.execute(f"""
        SELECT t.*, c.display_name, c.username {extra}
        FROM {table} AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer {join}
        {where} ORDER BY t.created DESC, t.rowid DESC LIMIT ? OFFSET ?
    """, (*params, page_size + 1, (page - 1) * page_size)).fetchall()
    if export:
        return orders_csv(result[:page_size])
    panel_title, complete_label, complete_state, attention_label, attention_state, symbol = TRANSACTION_SUMMARIES[section]
    total, complete, attention = orders.db.execute(f"""
        SELECT count(*), count(CASE WHEN t.state=? THEN 1 END), count(CASE WHEN t.state=? THEN 1 END)
        FROM {table} AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer {where}
    """, (complete_state, attention_state, *params)).fetchone()
    summary = metric_strip("Tổng quan theo bộ lọc", metric("Tổng kết quả", total, symbol, "tone-blue"),
                           metric(complete_label, complete, "receipt", "tone-green"),
                           metric(attention_label, attention, "clock", "tone-gold"))
    options = "".join(f"<option value='{key}'{' selected' if state == key else ''}>{escape(label)}</option>"
                      for key, label in states.items())
    clear = f"<a class='quiet-link' href='/{section}'>Bỏ lọc</a>" if term or state in states or buyer else ""
    control = (f"<form class='filters'><label class='search'>{icon('search')}"
               f"<input name='q' aria-label='Tìm giao dịch' value='{escape(term)}' "
               f"placeholder='Tìm mã, tên, @username hoặc Telegram ID'></label>"
               f"<input type='hidden' name='buyer' value='{escape(buyer)}'>"
               f"<select name='state' aria-label='Trạng thái'><option value=''>Mọi trạng thái</option>{options}</select>")
    filters = {"q": term, "state": state, "buyer": buyer}
    shortcuts = ""
    if section == "orders":
        filters["limit"] = page_size
        size_options = "".join(f"<option{' selected' if size == page_size else ''}>{size}</option>" for size in ORDER_PAGE_SIZES)
        download = escape(urlencode(filters | {"page": page, "export": "csv"}))
        control += (f"<label class='page-limit'>Giới hạn <select name='limit'>{size_options}</select></label>"
                    f"<a class='outline-button' href='/orders?{download}'>Tải CSV trang này</a>")
        quick_states = (("", "Tất cả đơn"), ("pending", "Chờ chuyển khoản"), ("paid", "Chờ giao"),
                        ("fulfilled", "Đã giao"), ("review", "Cần đối soát"), ("refunded", "Đã hoàn ví"))
        buttons = []
        for key, label in quick_states:
            url = escape(urlencode(filters | {"state": key}))
            active = " aria-current='true'" if key == state else ""
            buttons.append(f"<a class='outline-button' href='/orders?{url}'{active}>{label}</a>")
        shortcuts = f"<nav class='related-tabs order-shortcuts' aria-label='Lọc nhanh đơn hàng'>{' '.join(buttons)}</nav>"
    control += f"<button>Lọc</button>{clear}</form>"
    links = []
    for target, label, show in ((page - 1, "Trang trước", page > 1), (page + 1, "Trang sau", len(result) > page_size)):
        if show:
            url = urlencode(filters | {"page": target})
            links.append(f"<a href='/{section}?{escape(url)}'>{label}</a>")
    pager = f"<div class='pager'>{' '.join(links)}<span class='muted'>Trang {page}</span></div>" if links else ""
    scope = ""
    if buyer:
        customer = orders.db.execute("SELECT display_name FROM bot_customers WHERE user_id=?", (int(buyer),)).fetchone()
        label = f"<strong>{escape(customer['display_name'])}</strong> · " if customer and customer["display_name"] else ""
        scope = (f"<section class='panel customer-scope'><p>{label}Telegram ID <code>{buyer}</code></p>"
                 + customer_activity_links(buyer, profile=customer is not None, active=section) + "</section>")
    elif section == "wallet":
        scope = ("<nav class='related-tabs page-actions' aria-label='Thao tác ví'>"
                 "<a class='outline-button' href='/visitors#adjust-wallet'>Điều chỉnh ví</a>"
                 "<a class='outline-button' href='/sepay'>Đối soát SePay</a></nav>")
    empty = {"orders": "Chưa có đơn hàng.", "wallet": "Chưa có yêu cầu nạp ví.",
             "withdrawals": "Chưa có yêu cầu rút ví."}[section] if not clear else "Không có giao dịch phù hợp."
    body = table_html(columns, (transaction_cells(row, section, states) for row in result[:page_size]),
                      empty=empty, kind=section) + pager
    return page_heading(title) + scope + management_panel(panel_title, body, controls=control, summary=shortcuts + summary)


def details_html(values):
    return "<dl class='details'>" + "".join(f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in values) + "</dl>"


def wallet_adjustment_form(path, customer_fields="", *, overview=False):
    form_class = "visitor-adjustment-form" if overview else "edit adjustment-form"
    currency = ("<label>Đơn vị nhập <select name='currency'><option value='vnd'>VND</option>"
                "<option value='usdt'>USDT → VND</option><option value='cny'>CNY → USDT → VND</option></select></label>")
    refresh = " <a class='outline-button' href='/visitors'>Làm mới danh sách</a>" if overview else ""
    return (f"<form class='{form_class}' method='post' action='{escape(path)}'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
            f"<input type='hidden' name='reference' value='ADMIN-{token_hex(16)}'>" + currency
            + "<label>Thao tác <select name='action' required><option value=''>Chọn thao tác</option>"
            "<option value='credit'>Nạp ví</option><option value='debit'>Trừ ví</option></select></label>"
            + customer_fields
            + "<label>Số tiền <input name='amount' inputmode='decimal' placeholder='Ví dụ 100000' maxlength='21' required></label>"
            "<div class='conversion-rates'><p>Nhập tỷ giá quy đổi. Ví của bot ghi số dư bằng VND.</p>"
            "<label class='rate-cny'>CNY cho 1 USDT <input name='cny_rate' inputmode='decimal' maxlength='21'></label>"
            "<label>VND cho 1 USDT <input name='vnd_rate' inputmode='decimal' maxlength='21'></label></div>"
            f"<div class='adjustment-buttons'><button>Lưu điều chỉnh</button>{refresh}</div></form>")


def conversion_preview(buyer, name, path, amount, currency, fields):
    def positive_decimal(value):
        value = value.strip()
        if not re.fullmatch(r"[0-9]{1,12}(?:[.,][0-9]{1,8})?", value):
            raise ValueError
        number = Decimal(value.replace(",", "."))
        if number <= 0:
            raise ValueError
        return number

    source = positive_decimal(amount)
    vnd_rate = positive_decimal(fields.get("vnd_rate", [""])[0])
    with localcontext() as context:
        context.prec = 60
        usdt = source
        description = f"{source:f} USDT"
        if currency == "cny":
            cny_rate = positive_decimal(fields.get("cny_rate", [""])[0])
            usdt = source / cny_rate
            description = f"{source:f} CNY → {usdt:.8f} USDT với tỷ giá {cny_rate:f} CNY/USDT"
        converted = int((usdt * vnd_rate).to_integral_value(rounding=ROUND_HALF_UP))
    if not 1 <= converted <= 999_999_999_999:
        raise ValueError
    action = fields["action"][0]
    label = "Nạp ví" if action == "credit" else "Trừ ví"
    reference = fields["reference"][0]
    return (page_heading("Xác nhận quy đổi")
            + "<section class='panel'><h2>Chi tiết điều chỉnh ví</h2>"
            + details_html((("Người mua", f"{escape(name)} · {buyer}"), ("Số tiền nhập", description),
                            ("Tỷ giá VND/USDT", f"{vnd_rate:f}"), (label, vnd(converted))))
            + f"<form class='edit adjustment-form' method='post' action='{escape(path)}'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
            f"<input type='hidden' name='reference' value='{reference}'>"
            f"<input type='hidden' name='buyer' value='{buyer}'>"
            f"<input type='hidden' name='action' value='{action}'>"
            f"<input type='hidden' name='amount' value='{converted}'>"
            f"<button>Xác nhận {label.lower()}</button><a class='outline-button' href='{escape(path)}'>Quay lại</a></form></section>")


def adjustment_notice(saved, error):
    if error:
        return f"<p class='notice notice-error' role='alert'>{escape(error)}</p>"
    if saved:
        return "<p class='notice' role='status'>Đã cập nhật số dư ví.</p>"
    return ""


def visitors_page(orders, query, *, error=""):
    term = query.get("q", [""])[0][:100].strip()
    page = query.get("page", [""])[0]
    page = max(1, int(page)) if re.fullmatch(r"[0-9]{1,7}", page) else 1
    buyer = query.get("buyer", [""])[0]
    selected = int(buyer) if CUSTOMER_ID.fullmatch(buyer) else None
    normalized = search_text(term)
    orders.db.create_function("shop_search", 1, search_text, deterministic=True)
    rows = orders.db.execute("""
        SELECT c.user_id AS buyer, c.display_name, c.username,
               (SELECT coalesce(sum(l.delta), 0) FROM wallet_ledger AS l WHERE l.buyer=c.user_id) AS balance
        FROM bot_customers AS c
        WHERE ?='' OR instr(shop_search(c.display_name), ?) > 0 OR instr(shop_search(c.username), ?) > 0
                  OR instr(CAST(c.user_id AS TEXT), ?) > 0
        ORDER BY balance DESC, c.user_id ASC LIMIT ? OFFSET ?
    """, (normalized, normalized, normalized, normalized, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)).fetchall()
    count, balance = orders.db.execute("""
        SELECT count(*), coalesce(sum((SELECT sum(l.delta) FROM wallet_ledger AS l WHERE l.buyer=c.user_id)), 0)
        FROM bot_customers AS c
    """).fetchone()
    options = rows[:PAGE_SIZE]
    if selected is not None and all(row["buyer"] != selected for row in options):
        customer = orders.db.execute("""
            SELECT user_id AS buyer, display_name, username FROM bot_customers WHERE user_id=?
        """, (selected,)).fetchone()
        if customer is not None:
            options.insert(0, dict(customer) | {"balance": orders.balance(selected)})
    picker = ("<label>Người mua <select name='buyer' required><option value=''>Chọn người mua</option>"
              + "".join(f"<option value='{row['buyer']}'{' selected' if row['buyer'] == selected else ''}>"
                        f"{escape('@' + row['username'] if row['username'] else row['display_name'])}"
                        f" · {row['buyer']} · {vnd(row['balance'])}</option>" for row in options) + "</select></label>")
    page_url = "/visitors?" + urlencode({"q": term, "page": page})
    notice = adjustment_notice(query.get("saved") == ["1"], error)
    adjust = ("<section class='panel visitor-adjustment' id='adjust-wallet'><h2>Điều chỉnh ví người mua</h2>"
              + notice + wallet_adjustment_form(page_url, picker, overview=True) + "</section>")
    control = (f"<form class='filters'><label class='search'>{icon('search')}"
               f"<input name='q' aria-label='Tìm người dùng' value='{escape(term)}' "
               "placeholder='Tìm tên, @username hoặc Telegram ID'></label><button>Tìm</button>"
               + ("<a class='quiet-link' href='/visitors'>Bỏ lọc</a>" if term else "") + "</form>")
    links = []
    for target, label, show in ((page - 1, "Trang trước", page > 1), (page + 1, "Trang sau", len(rows) > PAGE_SIZE)):
        if show:
            url = escape(urlencode({"q": term, "page": target, "buyer": selected or ""}))
            links.append(f"<a href='/visitors?{url}'>{label}</a>")
    pager = f"<div class='pager'>{' '.join(links)}<span class='muted'>Trang {page}</span></div>" if links else ""
    cells = []
    for row in rows[:PAGE_SIZE]:
        user_id = row["buyer"]
        username = f"<small>@{escape(row['username'])}</small>" if row["username"] else ""
        customer_name = f"<strong>{escape(row['display_name'] or 'Người dùng Telegram')}</strong>{username}"
        pick_url = escape(page_url + f"&buyer={user_id}#adjust-wallet")
        actions = (f"<div class='visitor-row-actions'><a class='outline-button' href='{pick_url}'>Chọn</a>"
                   f"<a href='/visitors/{user_id}'>Lịch sử ví</a></div>")
        usdt_balance = "<span class='muted' aria-label='Bot chưa lưu số dư USDT'>—</span>"
        cells.append((customer_name, f"<code>{user_id}</code>", f"<strong class='number'>{vnd(row['balance'])}</strong>",
                      usdt_balance, actions))
    empty = "Không tìm thấy người dùng phù hợp." if term else "Chưa có người dùng trên trang này."
    summary = metric_strip("Tổng quan ví", metric("Tổng số dư VND", vnd(balance), "deposit", "tone-green"),
                           metric("Người dùng đã tương tác", f"{count:,}".replace(",", "."), "person", "tone-blue"))
    body = (table_html(("Khách hàng", "Chat ID", "Số dư VND ↓", "Số dư USDT", "Thao tác"),
                       cells, empty=empty, kind="visitors") + pager)
    return page_heading(VISITORS_TITLE) + adjust + management_panel("Danh sách người truy cập", body, controls=control, summary=summary)


def visitor_details(orders, buyer, *, saved=False, error=""):
    row = orders.db.execute("""
        SELECT user_id AS buyer, display_name, username FROM bot_customers WHERE user_id=?
    """, (buyer,)).fetchone()
    if row is None:
        return None
    message = adjustment_notice(saved, error)
    fields = details_html((("Người dùng Telegram", customer_html(row, "orders")),
                           ("Số dư hiện tại", vnd(orders.balance(buyer)))))
    history = orders.db.execute("""
        SELECT reference, delta, created FROM wallet_ledger
        WHERE buyer=? AND kind IN ('topup', 'withdrawal') AND reference GLOB 'ADMIN-*'
        ORDER BY id DESC LIMIT 10
    """, (buyer,)).fetchall()
    cells = ((date_label(entry["created"]), f"<code>{escape(entry['reference'])}</code>",
              ("+" if entry["delta"] > 0 else "−") + vnd(abs(entry["delta"]))) for entry in history)
    return (f"<a class='back-link' href='/visitors'>← {VISITORS_TITLE}</a>"
            + page_heading("Điều chỉnh ví") + message + f"<section class='panel'>{fields}"
            + customer_activity_links(buyer) + "</section>"
            + "<section class='panel'><h2>Cộng hoặc trừ tiền</h2>"
            + wallet_adjustment_form(f"/visitors/{buyer}") + "</section>"
            "<section><h2 class='history-heading'>Điều chỉnh gần đây</h2>"
            + table_html(("Thời gian", "Mã điều chỉnh", "Thay đổi số dư"), cells,
                         empty="Chưa có điều chỉnh thủ công.", kind="visitors") + "</section>")


def order_details(row):
    paid = -row["wallet_debit"] if row["wallet_debit"] is not None else row["received_amount"]
    method = "Ví Telegram" if row["wallet_debit"] is not None else "SePay"
    info = details_html((
        ("Khách hàng", customer_html(row, "wallet", profile=True)),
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
        ("Khách hàng", customer_html(row, "orders", profile=True)),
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


def sepay_page(sepay):
    controls = ("<nav class='related-tabs' aria-label='Đối soát SePay'>"
                "<a class='outline-button' href='/wallet'>Yêu cầu nạp ví</a>"
                "<a class='outline-button' href='/sepay'>Làm mới</a></nav>")
    heading = page_heading("Tiền vào SePay", "Đối soát giao dịch nhận tiền theo mã đơn hoặc mã nạp ví.")
    title = "Giao dịch gần nhất · Sandbox" if sepay.sandbox else "Giao dịch gần nhất"
    rows = []
    total = 0
    empty = "Chưa kết nối SePay."
    if sepay.ready:
        try:
            transactions = sepay.transactions(per_page=5,
                fields="amount_in,transfer_type,bank_account_id,transaction_date,transaction_content,code")
        except SepayError as error:
            empty = escape(str(error))
        else:
            empty = "Chưa có giao dịch tiền vào."
            for item in transactions[:5]:
                amount = item.get("amount_in")
                if type(amount) is not int or amount <= 0:
                    continue
                try:
                    date = datetime.fromisoformat(item.get("transaction_date")).strftime("%d/%m/%Y %H:%M")
                except (ValueError, TypeError):
                    continue
                codes = {code.upper() for field in ("code", "transaction_content")
                         if isinstance(value := item.get(field), str) for code in TOPUP_CODE.findall(value)}
                reference = "—"
                if len(codes) == 1:
                    code = codes.pop()
                    destination = "wallet" if code.startswith("TMSW") else "orders"
                    reference = f"<a href='/{destination}?q={code}'><code>{code}</code></a>"
                rows.append((date, f"<strong class='number'>{vnd(amount)}</strong>", reference))
                total += amount
    summary = metric_strip("Giao dịch hiển thị", metric("Giao dịch hiển thị", len(rows), "receipt", "tone-blue"),
                           metric("Tổng tiền hiển thị", vnd(total), "bank", "tone-green")) if rows else ""
    table = table_html(("Thời gian", "Tiền vào", "Mã đối soát"), rows, empty=empty, kind="sepay")
    return heading + management_panel(title, table, controls=controls, summary=summary)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def allowed(self):
        if self.headers.get("Sec-Fetch-Site") == "cross-site" and (not self.public_origin or self.command != "GET"):
            return False
        if self.public_origin:
            return (self.client_address[0] == "127.0.0.1" and self.headers.get("X-Forwarded-Proto") == "https"
                    and self.headers.get("Host") == urlsplit(self.public_origin).netloc)
        return self.headers.get("Host") == f"127.0.0.1:{PORT}"

    @property
    def public_origin(self):
        return getattr(self.server, "public_origin", "")

    def select_workspace(self, account):
        self.account = account
        self.tenant = None if account.is_admin else self.server.tenants.find(account.username)

    @property
    def database(self):
        if self.account.is_admin:
            return self.server.database
        return self.tenant.database

    def bot_configuration(self):
        return BotConfiguration(self.database, managed=self.tenant is not None)

    def workspace_name(self):
        if self.account.is_admin:
            return getattr(self.server, "shop_name", "GoKu Shop"), getattr(self.server, "bot_username", "")
        if self.tenant is None:
            return self.account.username, ""
        try:
            name = self.bot_configuration().read().get("SHOP_NAME", "")
        except (OSError, UnicodeError):
            name = ""
        return name or f"@{self.tenant.username}", self.tenant.username

    def page(self, content, code=200):
        active = "/" + urlsplit(self.path).path.split("/")[1]
        if active == "/products":
            active = "/"
        name, username = self.workspace_name()
        onboarding = not self.account.is_admin and self.tenant is None
        self.send_html(admin_shell(content, active, name, username, onboarding=onboarding), code)

    def send_html(self, html, code=200):
        body = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def login_page(self, destination, code=200, error=""):
        notice = f"<p class='notice notice-error' role='alert'>{escape(error)}</p>" if error else ""
        shop = escape(getattr(self.server, "shop_name", "GoKu Shop"))
        heading = getattr(self.server, "login_heading", "Đăng nhập")
        content = (f"<main class='login-screen'><section class='panel login-panel'><p>{shop}</p>"
                   f"<h1>{escape(heading)}</h1>" + notice
                   + "<form class='config-form' method='post' action='/login'>"
                   f"<input type='hidden' name='csrf' value='{LOGIN_TOKEN}'>"
                   f"<input type='hidden' name='next' value='{escape(destination)}'>"
                   "<label>Tên đăng nhập <input name='username' autocomplete='username' maxlength='64' required></label>"
                   "<label>Mật khẩu <input type='password' name='password' autocomplete='current-password' maxlength='256' required></label>"
                   "<button>Đăng nhập</button></form></section></main>")
        self.send_html(document(heading, content), code)

    def bot_setup_page(self, code=200, error=""):
        notice = f"<p class='notice notice-error' role='alert'>{escape(error)}</p>" if error else ""
        form = ("<p class='context'>Tạo bot tại <a href='https://t.me/BotFather' target='_blank' rel='noopener noreferrer'>"
                "BotFather</a> bằng lệnh <code>/newbot</code>, rồi nhập token để chạy bot GoKu Shop.</p>"
                "<form class='config-form' method='post' action='/bot-connect'>"
                f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
                "<label>Token bot từ BotFather <input type='password' name='token' autocomplete='new-password' maxlength='128' required></label>"
                "<div><button>Kết nối và chạy bot</button></div></form>")
        self.page(page_heading("Cấu hình bot riêng") + notice + management_panel("Kết nối bot Telegram", form), code)

    def runtime_panel(self):
        tenant = self.tenant
        if tenant is None:
            return ""
        status = {"starting": "Đang khởi động", "running": "Đang nhận cập nhật Telegram", "stopping": "Đang dừng",
                  "stopped": "Đã dừng", "error": "Bot gặp lỗi khi chạy. Hệ thống sẽ thử lại."}.get(tenant.status, "Đang khởi động")
        action, label = ("stop", "Dừng bot") if tenant.enabled else ("start", "Chạy bot")
        return ("<section class='panel customer-scope'>"
                f"<p><strong>@{escape(tenant.username)}</strong> · {status}</p>"
                "<form class='related-tabs' method='post' action='/bot-runtime'>"
                f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
                f"<button name='action' value='{action}'>{label}</button>"
                "<a class='outline-button' href='/bot-config'>Làm mới trạng thái</a></form></section>")

    def bot_config_page(self, config, tab, *, saved=False, verify=False, error="", code=200):
        controls = "".join(
            f"<a class='outline-button' href='/bot-config?tab={key}'"
            + (" aria-current='page'" if key == tab else "") + f">{label}</a>"
            for key, (label, _) in CONFIG_TABS.items()
        )
        heading = page_heading("Cấu hình bot") + f"<nav class='related-tabs order-shortcuts' aria-label='Cấu hình'>{controls}</nav>"
        if not config.available:
            self.page(heading + management_panel("Kết nối dự án bot", "<p>Chưa tìm thấy tệp .env của bot cạnh thư mục dữ liệu SQLite.</p>"), code)
            return
        check = None
        try:
            values = config.read()
        except (OSError, UnicodeError):
            error = "Không đọc được cấu hình bot."
            values = {}
        else:
            if verify:
                try:
                    check = config.verify(values)
                except BotConfigurationError as failure:
                    error = str(failure)
        label, fields = CONFIG_TABS[tab]
        inputs = []
        advanced = []
        descriptions = {
            "SHOP_NAME": "Dòng tiêu đề khách thấy khi mở menu bot.",
            "ADMIN_IDS": "Cấp quyền dùng lệnh quản trị trong Telegram cho các ID này. Gửi /id trong chat với bot để xem ID của bạn.",
            "ANNOUNCE_CHAT": "Kênh dùng để gửi thông báo cửa hàng, nếu có.",
            "SUPPORT_USERNAME": "Nút Hỗ trợ mở chat Telegram của username này. Để trống sẽ ẩn nút.",
        }
        for key, field_label, kind, limit in fields:
            value = values.get(key, "")
            if kind == "password":
                placeholder = "Đã lưu · để trống để giữ nguyên" if value else "Chưa thiết lập"
                control = f"<input type='password' name='{key}' autocomplete='new-password' maxlength='{limit}' placeholder='{placeholder}'>"
            elif kind == "checkbox":
                default_on = key == "CATALOG_BRAND_LOGOS" and key not in values
                checked = " checked" if value == "1" or default_on else ""
                inputs.append(f"<label class='config-checkbox'><input type='checkbox' name='{key}' value='1'{checked}> {field_label}</label>")
                continue
            elif kind == "textarea":
                control = f"<textarea name='{key}' maxlength='{limit}' rows='4'>{escape(value)}</textarea>"
            else:
                control = f"<input name='{key}' maxlength='{limit}' value='{escape(value)}'>"
            help_text = f"<small>{descriptions[key]}</small>" if key in descriptions else ""
            if key == "SUPPORT_USERNAME" and re.fullmatch(r"@?[A-Za-z0-9_]{5,32}", value):
                username = value.lstrip("@")
                help_text += (f"<a class='config-contact' href='https://t.me/{username}' target='_blank' "
                              f"rel='noopener noreferrer'>Thử mở chat @{username}</a>")
            field = f"<label>{field_label}{control}{help_text}</label>"
            if key in {"SHOP_NAME", "ADMIN_IDS", "ANNOUNCE_CHAT"}:
                advanced.append(field)
            else:
                inputs.append(field)
        if advanced:
            inputs.append("<details class='config-advanced'><summary>Tùy chọn Telegram nâng cao</summary>"
                          + "".join(advanced) + "</details>")
        notice = (f"<p class='notice notice-error' role='alert'>{escape(error)}</p>" if error else
                  "<p class='notice' role='status'>Đã lưu cấu hình. Bot đang chạy sẽ đọc cấu hình mới ở chu kỳ tiếp theo.</p>" if saved else "")
        links = ""
        if tab == "telegram":
            username = check[0] if check else self.workspace_name()[1]
            if re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
                url = f"https://t.me/{username}"
                links = (f"<div class='panel config-share'><h2>Liên kết cho khách</h2><p>Gửi liên kết này để khách mở bot và bấm Start.</p>"
                         f"<a href='{url}' target='_blank' rel='noopener noreferrer'>{url}</a></div>")
            if check:
                status = "Telegram đã xác thực bot. Webhook đang bật, nên bot polling không nhận được cập nhật." if check[1] else "Telegram đã xác thực bot và không có webhook đang bật."
                links += f"<p class='notice' role='status'>{status}</p>"
        notes = {
            "telegram": "Token từ BotFather là trường duy nhất cần thiết để kết nối bot với Telegram.",
            "sepay": "Nhập mã ngân hàng và số tài khoản dùng để tạo QR. UUID và token dùng để đối soát giao dịch SePay.",
            "binance": "Dùng khóa có quyền đọc. Khi bật BEP20, bot lấy địa chỉ nhận từ chính tài khoản Binance đã kết nối.",
            "canboso": "Mỗi cửa hàng đồng bộ danh mục với khóa Canboso của chính tài khoản đó.",
        }
        verify_link = "<a class='outline-button' href='/bot-config?verify=1'>Kiểm tra Telegram</a>" if tab == "telegram" else ""
        form = (f"<p class='context'>{notes[tab]}</p><form method='post' action='/bot-config?tab={tab}' class='config-form'>"
                f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>" + "".join(inputs)
                + f"<div class='adjustment-buttons'><button>Lưu cấu hình</button>{verify_link}"
                f"<a class='outline-button' href='/bot-config?tab={tab}'>Tải lại</a></div></form>")
        self.page(heading + notice + self.runtime_panel() + links + management_panel(label, form), code)

    def do_GET(self):
        if not self.allowed():
            self.send_error(403)
            return
        target = urlsplit(self.path)
        query = parse_qs(target.query)
        account = self.server.auth.active(session_from_cookie(self.headers.get("Cookie", "")))
        if target.path == "/login":
            destination = login_destination(query.get("next", ["/"])[0])
            if account:
                self.redirect(destination if account.is_admin else "/bot-config")
            else:
                self.login_page(destination)
            return
        if not account:
            self.redirect("/login?" + urlencode({"next": login_destination(self.path)}))
            return
        self.select_workspace(account)
        if target.path == "/account":
            self.redirect("/" if account.is_admin else "/bot-config")
            return
        if not account.is_admin and self.tenant is None:
            if target.path == "/bot-config":
                self.bot_setup_page()
            else:
                self.redirect("/bot-config")
            return
        if target.path == "/bot-config":
            tab = query.get("tab", ["telegram"])[0]
            if tab not in CONFIG_TABS:
                self.send_error(404)
                return
            self.bot_config_page(self.bot_configuration(), tab, saved=query.get("saved") == ["1"],
                                 verify=tab == "telegram" and query.get("verify") == ["1"])
            return
        if target.path == "/sepay":
            fallback = self.server.sepay if self.account.is_admin else Sepay("", "")
            self.page(sepay_page(self.bot_configuration().sepay() or fallback))
            return
        with closing(ShopStore(self.database)) as store:
            orders = BankOrders(store)
            if target.path == "/visitors":
                self.page(visitors_page(orders, query))
                return
            if match := CUSTOMER_PATH.fullmatch(target.path):
                content = visitor_details(orders, int(match[1]), saved=query.get("saved") == ["1"])
                if content is None:
                    self.page("<h1>Không tìm thấy người dùng</h1>", 404)
                else:
                    self.page(content)
                return
            if target.path[1:] in SECTIONS:
                export = target.path == "/orders" and query.get("export") == ["csv"]
                content = transactions_page(orders, target.path[1:], query, export=export)
                if export:
                    body = content.encode("utf-8-sig")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Disposition", 'attachment; filename="don-hang.csv"')
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.page(content)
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
            updated, products = read_catalog(self.database)
            snapshot = date_label(updated) if updated else "Chưa có dữ liệu"
            term = query.get("q", [""])[0][:100].strip()
            brand = query.get("brand", [""])[0][:80]
            offers = orders.offers()
            on_sale = sum(sale_cost(product) is not None and
                          orders.remaining(product, offers.get(product.product_id)) >= product.purchase_requirements.get("quantityFixed", 1)
                          for product in products)
            message = "<p class='notice' role='status'>Đã lưu thiết lập sản phẩm.</p>" if query.get("saved") == ["1"] else ""
            summary = metric_strip("Tình trạng danh mục",
                                   metric("Gói Canboso", f"{len(products):,}".replace(",", "."), "grid", "tone-green"),
                                   metric("Gói đang bán", f"{on_sale:,}".replace(",", "."), "stock", "tone-gold"),
                                   metric("Cập nhật gần nhất · GMT+7", snapshot, "clock", "tone-blue"))
            self.page(page_heading("Sản phẩm", "Giá và tồn kho cập nhật từ Canboso.")
                      + message + summary + product_table(products, orders, offers, term, brand))

    def do_POST(self):
        if not self.allowed() or self.headers.get("Origin") != (self.public_origin or ORIGIN):
            self.send_error(403)
            return
        target = urlsplit(self.path)
        login = target.path == "/login"
        current = session_from_cookie(self.headers.get("Cookie", ""))
        account = None if login else self.server.auth.active(current)
        if not login and not account:
            self.send_error(403)
            return
        if account:
            self.select_workspace(account)
            if not account.is_admin and self.tenant is None and target.path not in {"/bot-connect", "/logout"}:
                self.send_error(403)
                return
        csrf = LOGIN_TOKEN if login else FORM_TOKEN
        config_request = target.path == "/bot-config"
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 1 <= length <= (16_384 if config_request else 2048):
                raise ValueError
            fields = parse_qs(self.rfile.read(length).decode("utf8"), keep_blank_values=True,
                              max_num_fields=12 if config_request else 8)
            if fields.get("csrf") != [csrf]:
                self.send_error(403)
                return
        except ValueError:
            if login:
                self.login_page("/", 400, "Dữ liệu đăng nhập chưa hợp lệ.")
            else:
                self.page("<h1>Dữ liệu biểu mẫu chưa hợp lệ</h1>", 400)
            return
        if login:
            destination = login_destination(fields.get("next", ["/"])[0])
            username = fields.get("username", [""])[0].strip()
            password = fields.get("password", [""])[0]
            if not (1 <= len(username) <= 64 and 1 <= len(password) <= 256):
                self.login_page(destination, 400, "Nhập tên đăng nhập và mật khẩu hợp lệ.")
                return
            token, status = self.server.auth.login(username, password)
            if token:
                account = self.server.auth.active(token)
                self.server.auth.logout(current)
                self.redirect(destination if account.is_admin else "/bot-config",
                              cookie=session_cookie(token, secure=bool(self.public_origin)))
            else:
                error = "Thử đăng nhập lại sau 30 giây." if status == 429 else "Tên đăng nhập hoặc mật khẩu chưa đúng."
                self.login_page(destination, status, error)
            return
        if target.path == "/logout":
            self.server.auth.logout(current)
            self.redirect("/login", cookie=session_cookie("", secure=bool(self.public_origin)))
            return
        if target.path == "/bot-connect" and not self.account.is_admin and self.tenant is None:
            tokens = fields.get("token", [])
            try:
                if len(tokens) != 1:
                    raise BotConfigurationError("Nhập một token từ BotFather.")
                self.server.tenants.attach(self.account.username, tokens[0])
            except BotConfigurationError as error:
                self.bot_setup_page(400, str(error))
            except OSError:
                self.bot_setup_page(500, "Không tạo được thư mục bot. Hãy thử lại.")
            else:
                self.redirect("/bot-config")
            return
        if target.path == "/bot-runtime" and self.tenant:
            action = fields.get("action")
            if action not in (["start"], ["stop"]):
                self.send_error(400)
                return
            self.server.tenants.set_enabled(self.account.username, action == ["start"])
            self.redirect("/bot-config")
            return
        if config_request:
            tab = parse_qs(target.query).get("tab", ["telegram"])[0]
            if tab not in CONFIG_TABS:
                self.send_error(404)
                return
            config = self.bot_configuration()
            try:
                config.save(tab, fields)
            except (OSError, UnicodeError, BotConfigurationError) as failure:
                error = str(failure) if isinstance(failure, BotConfigurationError) else "Không lưu được cấu hình bot."
                self.bot_config_page(config, tab, error=error, code=400)
            else:
                self.redirect(f"/bot-config?tab={tab}&saved=1")
            return
        if self.path == "/products":
            self.save_product(fields)
            return
        if target.path == "/visitors":
            buyer = fields.get("buyer", [""])[0]
            if not CUSTOMER_ID.fullmatch(buyer):
                self.page("<h1>Chưa chọn người mua</h1><p><a href='/visitors#adjust-wallet'>Chọn người mua</a></p>", 400)
                return
            self.save_wallet_adjustment(int(buyer), fields, list_query=parse_qs(target.query))
            return
        if match := CUSTOMER_PATH.fullmatch(self.path):
            self.save_wallet_adjustment(int(match[1]), fields)
            return
        prefix = "/withdrawals/"
        if self.path.startswith(prefix) and WITHDRAWAL_CODE.fullmatch(self.path[len(prefix):]):
            self.save_withdrawal(self.path[len(prefix):], fields)
            return
        self.send_error(404)

    def redirect(self, location, *, cookie=None):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def save_wallet_adjustment(self, buyer, fields, *, list_query=None):
        action = fields.get("action", [""])[0]
        amount = fields.get("amount", [""])[0].strip()
        currency = fields.get("currency", ["vnd"])[0]
        reference = fields.get("reference", [""])[0]
        return_path = f"/visitors/{buyer}"
        if list_query is not None:
            list_query["buyer"] = [str(buyer)]
            list_query.pop("saved", None)
            filters = {key: list_query[key][0] for key in ("q", "page", "buyer") if key in list_query}
            return_path = "/visitors?" + urlencode(filters)
        if action not in {"credit", "debit"} or not ADJUSTMENT_REFERENCE.fullmatch(reference):
            self.page("<h1>Điều chỉnh ví chưa hợp lệ</h1>"
                      f"<p><a href='{escape(return_path)}'>Quay lại nhập thao tác và số tiền hợp lệ</a></p>", 400)
            return
        if currency in {"usdt", "cny"}:
            with closing(ShopStore(self.database)) as store:
                customer = store.db.execute("SELECT display_name FROM bot_customers WHERE user_id=?", (buyer,)).fetchone()
            if customer is None:
                self.page("<h1>Không tìm thấy người dùng</h1>", 404)
                return
            try:
                preview = conversion_preview(buyer, customer["display_name"], return_path, amount, currency, fields)
            except ValueError:
                self.page("<h1>Không thể quy đổi số tiền</h1><p>Hãy nhập số tiền và tỷ giá hợp lệ.</p>"
                          f"<p><a href='{escape(return_path)}'>Quay lại điều chỉnh ví</a></p>", 400)
            else:
                self.page(preview)
            return
        if currency != "vnd" or not re.fullmatch(r"[0-9]{1,12}", amount) or int(amount) == 0:
            self.page("<h1>Số tiền VND chưa hợp lệ</h1>"
                      f"<p><a href='{escape(return_path)}'>Quay lại nhập số tiền nguyên dương</a></p>", 400)
            return
        kind, delta = ("topup", int(amount)) if action == "credit" else ("withdrawal", -int(amount))
        error = ""
        with closing(ShopStore(self.database)) as store:
            orders = BankOrders(store)
            with store.transaction():
                customer = orders.db.execute("SELECT 1 FROM bot_customers WHERE user_id=?", (buyer,)).fetchone()
                if customer is not None:
                    existing = orders.db.execute("""
                        SELECT buyer, kind, delta FROM wallet_ledger
                        WHERE kind IN ('topup', 'withdrawal') AND reference=?
                    """, (reference,)).fetchone()
                    if existing is not None:
                        if tuple(existing) != (buyer, kind, delta):
                            error = "Biểu mẫu này đã được dùng. Hãy nhập lại điều chỉnh mới."
                    else:
                        balance = orders.balance(buyer) + delta
                        if balance < 0:
                            error = "Số dư ví không đủ để trừ số tiền này."
                        elif balance > 2**63 - 1:
                            error = "Số dư mới vượt giới hạn lưu trữ."
                        else:
                            # Use existing ledger kinds so the running bot can display the activity.
                            orders.db.execute("""
                                INSERT INTO wallet_ledger(buyer, kind, reference, delta, created) VALUES (?, ?, ?, ?, ?)
                            """, (buyer, kind, reference, delta, int(time())))
            if customer is None:
                self.page("<h1>Không tìm thấy người dùng</h1>", 404)
                return
            if error:
                content = (visitor_details(orders, buyer, error=error) if list_query is None
                           else visitors_page(orders, list_query, error=error))
                self.page(content, 409)
                return
        self.redirect(f"{return_path}?saved=1" if list_query is None else f"{return_path}&saved=1#adjust-wallet")

    def save_withdrawal(self, code, fields):
        action = fields.get("action", [""])[0]
        reference = fields.get("reference", [""])[0].strip()
        location = f"/withdrawals/{code}"
        try:
            with closing(ShopStore(self.database)) as store:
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
        _, products = read_catalog(self.database)
        product = next((p for p in products if p.product_id == product_id), None)
        if product is None:
            self.page("<h1>Không tìm thấy sản phẩm</h1><p><a href='/'>Về danh mục</a></p>", 409)
            return
        with closing(ShopStore(self.database)) as store:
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
    try:
        auth = AdminAuth.from_config(values)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    tenant_root = (ROOT / Path(values.get("TENANT_ROOT") or "data/tenants").expanduser()).resolve()
    primary = BOT_DATABASE.fullmatch(database.name)
    tenants = TenantBots(tenant_root, primary_bot_id=primary[1] if primary else "")
    shop_origin = values.get("PUBLIC_WEB_ORIGIN", "").strip()
    operator_origin = values.get("PUBLIC_ADMIN_ORIGIN", "").strip()
    for origin in (shop_origin, operator_origin):
        if origin and not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", origin):
            raise SystemExit("Địa chỉ công khai phải là URL HTTPS không có đường dẫn.")
    if shop_origin and shop_origin == operator_origin:
        raise SystemExit("Cổng chủ cửa hàng và cổng quản trị cần hai địa chỉ riêng.")
    shop_name = values.get("SHOP_NAME", "").strip() or "GoKu Shop"
    bot_username = values.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")
    sepay = Sepay(values.get("SEPAY_API_TOKEN", "").strip(), values.get("SEPAY_BANK_ACCOUNT_ID", "").strip(),
                  values.get("SEPAY_SANDBOX", "0") == "1")

    def operator_workspace(server):
        server.database = database
        server.bot_username = bot_username
        server.sepay = sepay

    with ExitStack() as stack:
        server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", PORT), Handler))
        server.auth, server.tenants, server.shop_name = auth, tenants, shop_name
        operator_workspace(server)

        def start_https(port, origin, auth, heading, *, operator=False):
            endpoint = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", port), Handler))
            endpoint.auth = auth
            endpoint.tenants, endpoint.public_origin, endpoint.shop_name = tenants, origin, shop_name
            endpoint.login_heading = heading
            if operator:
                operator_workspace(endpoint)
            thread = Thread(target=endpoint.serve_forever, daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(endpoint.shutdown)
            print(f"{heading} · {origin}/", flush=True)

        if shop_origin:
            start_https(PUBLIC_PORT, shop_origin, AdminAuth.from_config(values, public=True), "Đăng nhập chủ cửa hàng")
        if operator_origin:
            operator_auth = AdminAuth(auth.admin.username, values["ADMIN_WEB_PASSWORD_HASH"])
            start_https(PUBLIC_ADMIN_PORT, operator_origin, operator_auth, "Đăng nhập quản trị", operator=True)
        print(f"Quản trị {shop_name} · {ORIGIN}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
