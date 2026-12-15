"""Trang người truy cập bot và điều chỉnh ví VND/USDT."""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from html import escape
import json
import re
from secrets import token_hex
from urllib.parse import urlencode

from app.bot.navigation import search_text

from .layout import (CUSTOMER_ID, FORM_TOKEN, PAGE_SIZE, VISITORS_TITLE, customer_activity_links, customer_html,
                     date_label, details_html, icon, management_panel, metric, metric_strip, page_heading,
                     status_html, table_html, vnd)
from .revenue import REVENUE_STATES

CUSTOMER_PATH = re.compile(r"/visitors/([1-9][0-9]{0,15})")


BLOCK_PATH = re.compile(r"/visitors/([1-9][0-9]{0,15})/block")


VISITOR_VIEWS = {"": "Tất cả", "top": "Top người mua", "blocked": "Danh sách chặn"}


SPENT = f"""(SELECT coalesce(sum(o.amount), 0) FROM bank_orders AS o
              WHERE o.buyer=c.user_id AND o.state IN ({",".join(f"'{state}'" for state in REVENUE_STATES)}))"""


def block_form(buyer, blocked, back=""):
    action, label = ("unblock", "Bỏ chặn") if blocked else ("block", "Chặn khỏi bot")
    return (f"<form method='post' action='/visitors/{buyer}/block'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'><input type='hidden' name='back' value='{back}'>"
            f"<button class='secondary' name='action' value='{action}'>{label}</button></form>")


ADJUSTMENT_REFERENCE = re.compile(r"ADMIN-[0-9a-f]{32}")


def usdt_equivalent(value, rate):
    if not rate:
        return "<span class='muted' aria-label='Chưa đặt tỷ giá USDT'>—</span>"
    return f"{Decimal(value) / rate:,.2f} USDT"


def wallet_adjustment_form(path, customer_fields="", *, overview=False, rate=None):
    form_class = "visitor-adjustment-form" if overview else "edit adjustment-form"
    currency = ("<label>Loại tiền <select name='currency'><option value='vnd'>VND</option>"
                "<option value='usdt'>USDT</option><option value='cny'>CNY → USDT</option></select></label>")
    refresh = " <a class='outline-button' href='/visitors'>Làm mới danh sách</a>" if overview else ""
    source = " Mặc định lấy từ cấu hình Binance." if rate else ""
    return (f"<form class='{form_class}' method='post' action='{escape(path)}'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
            f"<input type='hidden' name='reference' value='ADMIN-{token_hex(16)}'>" + currency
            + "<label>Thao tác <select name='action' required><option value=''>Chọn thao tác</option>"
            "<option value='credit'>Nạp vào ví</option><option value='debit'>Trừ khỏi ví</option></select></label>"
            + customer_fields
            + "<label>Số tiền <input name='amount' inputmode='decimal' placeholder='Ví dụ: 100000 hoặc 12,5' maxlength='21' required></label>"
            f"<div class='conversion-rates'><p>Ví bot lưu số dư bằng VND, số USDT/CNY được quy đổi theo tỷ giá dưới đây.{source}</p>"
            "<label class='rate-cny'>CNY cho 1 USDT <input name='cny_rate' inputmode='decimal' maxlength='21'></label>"
            f"<label>VND cho 1 USDT <input name='vnd_rate' inputmode='decimal' maxlength='21' value='{rate or ''}'></label></div>"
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


def visitor_rows(orders, term, view, limit, offset):
    orders.db.create_function("shop_search", 1, search_text, deterministic=True)
    normalized = search_text(term)
    order = "spent DESC, c.user_id ASC" if view == "top" else "balance DESC, c.user_id ASC"
    return orders.db.execute(f"""
        SELECT c.user_id AS buyer, c.display_name, c.username,
               (SELECT coalesce(sum(l.delta), 0) FROM wallet_ledger AS l WHERE l.buyer=c.user_id) AS balance,
               {SPENT} AS spent, EXISTS(SELECT 1 FROM bot_blocked AS b WHERE b.user_id=c.user_id) AS blocked
        FROM bot_customers AS c
        WHERE (?='' OR instr(shop_search(c.display_name), ?) > 0 OR instr(shop_search(c.username), ?) > 0
                  OR instr(CAST(c.user_id AS TEXT), ?) > 0)
              AND (?<>'top' OR {SPENT} > 0)
              AND (?<>'blocked' OR EXISTS(SELECT 1 FROM bot_blocked AS b WHERE b.user_id=c.user_id))
        ORDER BY {order} LIMIT ? OFFSET ?
    """, (normalized, normalized, normalized, normalized, view, view, limit, offset)).fetchall()


def visitors_json(orders, query):
    view = query.get("view", [""])[0]
    rows = visitor_rows(orders, query.get("q", [""])[0][:100].strip(), view if view in VISITOR_VIEWS else "", -1, 0)
    return json.dumps([{"telegram_id": row["buyer"], "name": row["display_name"], "username": row["username"],
                        "balance_vnd": row["balance"], "spent_vnd": row["spent"], "blocked": bool(row["blocked"])}
                       for row in rows], ensure_ascii=False, indent=1)


def visitors_page(orders, query, *, error="", rate=None):
    term = query.get("q", [""])[0][:100].strip()
    view = query.get("view", [""])[0]
    view = view if view in VISITOR_VIEWS else ""
    page = query.get("page", [""])[0]
    page = max(1, int(page)) if re.fullmatch(r"[0-9]{1,7}", page) else 1
    buyer = query.get("buyer", [""])[0]
    selected = int(buyer) if CUSTOMER_ID.fullmatch(buyer) else None
    rows = visitor_rows(orders, term, view, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)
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
    page_url = "/visitors?" + urlencode({"q": term, "page": page, "view": view})
    notice = adjustment_notice(query.get("saved") == ["1"], error)
    adjust = ("<section class='panel visitor-adjustment' id='adjust-wallet'><h2>Điều chỉnh ví người mua</h2>"
              + notice + wallet_adjustment_form(page_url, picker, overview=True, rate=rate) + "</section>")
    control = (f"<form class='filters'><label class='search'>{icon('search')}"
               f"<input name='q' aria-label='Tìm người dùng' value='{escape(term)}' "
               f"placeholder='Tìm tên, @username hoặc Telegram ID'></label><input type='hidden' name='view' value='{view}'>"
               "<button>Tìm</button>"
               f"<a class='outline-button' href='/visitors?{escape(urlencode({'q': term, 'view': view, 'export': 'json'}))}'>Xuất JSON</a>"
               + ("<a class='quiet-link' href='/visitors'>Bỏ lọc</a>" if term else "") + "</form>")
    tabs = "".join(f"<a class='outline-button' href='/visitors?{escape(urlencode({'view': key}))}'"
                   f"{' aria-current=true' if key == view else ''}>{label}</a>" for key, label in VISITOR_VIEWS.items())
    links = []
    for target, label, show in ((page - 1, "Trang trước", page > 1), (page + 1, "Trang sau", len(rows) > PAGE_SIZE)):
        if show:
            url = escape(urlencode({"q": term, "page": target, "buyer": selected or "", "view": view}))
            links.append(f"<a href='/visitors?{url}'>{label}</a>")
    pager = f"<div class='pager'>{' '.join(links)}<span class='muted'>Trang {page}</span></div>" if links else ""
    cells = []
    for row in rows[:PAGE_SIZE]:
        user_id = row["buyer"]
        username = f"<small>@{escape(row['username'])}</small>" if row["username"] else ""
        blocked = status_html("Đã chặn", "attention") if row["blocked"] else ""
        customer_name = f"<strong>{escape(row['display_name'] or 'Người dùng Telegram')}</strong>{username}{blocked}"
        pick_url = escape(page_url + f"&buyer={user_id}#adjust-wallet")
        unblock = block_form(user_id, True, "list") if view == "blocked" else ""
        actions = (f"<div class='visitor-row-actions'><a class='outline-button' href='{pick_url}'>Chọn</a>"
                   f"<a href='/visitors/{user_id}'>Lịch sử ví</a>{unblock}</div>")
        cells.append((customer_name, f"<code>{user_id}</code>", f"<strong class='number'>{vnd(row['balance'])}</strong>",
                      f"<span class='number'>{usdt_equivalent(row['balance'], rate)}</span>",
                      f"<span class='number'>{vnd(row['spent'])}</span>", actions))
    empty = ("Không tìm thấy người dùng phù hợp." if term else
             {"top": "Chưa có khách nào mua hàng.", "blocked": "Chưa chặn khách nào."}.get(view, "Chưa có người dùng trên trang này."))
    rate_note = f"Tỷ giá {vnd(rate)}/USDT" if rate else "Đặt tỷ giá trong Cấu hình bot › Binance"
    summary = metric_strip("Tổng quan ví", metric("Tổng số dư VND", vnd(balance), "deposit", "tone-green"),
                           metric(f"Quy đổi USDT · {rate_note}", usdt_equivalent(balance, rate), "deposit", "tone-blue"),
                           metric("Người dùng đã tương tác", f"{count:,}".replace(",", "."), "person", "tone-gold"))
    columns = ("Khách hàng", "Chat ID", "Số dư VND" + ("" if view == "top" else " ↓"), "Số dư USDT",
               "Đã mua" + (" ↓" if view == "top" else ""), "Thao tác")
    body = table_html(columns, cells, empty=empty, kind="visitors") + pager
    summary = f"<nav class='related-tabs order-shortcuts' aria-label='Nhóm khách'>{tabs}</nav>" + summary
    return page_heading(VISITORS_TITLE) + adjust + management_panel("Danh sách người truy cập", body, controls=control, summary=summary)


def visitor_details(orders, buyer, *, saved=False, error="", rate=None):
    row = orders.db.execute("""
        SELECT user_id AS buyer, display_name, username FROM bot_customers WHERE user_id=?
    """, (buyer,)).fetchone()
    if row is None:
        return None
    message = adjustment_notice(saved, error)
    balance = orders.balance(buyer)
    blocked = orders.db.execute("SELECT 1 FROM bot_blocked WHERE user_id=?", (buyer,)).fetchone() is not None
    fields = details_html((("Người dùng Telegram", customer_html(row, "orders")),
                           ("Số dư hiện tại", vnd(balance)), ("Quy đổi USDT", usdt_equivalent(balance, rate)),
                           ("Truy cập bot", ("Đã chặn · bot bỏ qua mọi tin nhắn của khách này" if blocked else "Bình thường")
                            + block_form(buyer, blocked))))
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
            + wallet_adjustment_form(f"/visitors/{buyer}", rate=rate) + "</section>"
            "<section><h2 class='history-heading'>Điều chỉnh gần đây</h2>"
            + table_html(("Thời gian", "Mã điều chỉnh", "Thay đổi số dư"), cells,
                         empty="Chưa có điều chỉnh thủ công.", kind="visitors") + "</section>")
