"""Trang đơn hàng."""

import csv
from html import escape
from io import StringIO
import json
import re
from urllib.parse import urlencode

from app.bot.navigation import search_text
from app.services.payments.sepay_orders import CANCELLABLE, STATES

from .layout import (CUSTOMER_ID, FORM_TOKEN, PAGE_SIZE, customer_activity_links, customer_html, date_label,
                     details_html, icon, management_panel, metric, metric_strip, optional_vnd, page_heading,
                     state_label, table_html, vnd)

ORDER_PAGE_SIZES = (40, 100, 200, 500)


ATTENTION_STATES = ("paid", "awaiting_supplier_funds", "review")


ORDER_CODE = re.compile(r"TMS[0-9A-F]{12}")


CANCEL_PATH = re.compile(r"/orders/(TMS[0-9A-F]{12})/cancel")


ORDER_EXTRA = """, debit.delta AS wallet_debit"""


ORDER_JOIN = """LEFT JOIN wallet_ledger AS debit ON debit.kind='purchase' AND debit.reference=t.code"""


SECTIONS = {
    "orders": ("bank_orders", "Đơn hàng của bạn", STATES,
               ("Mã đơn", "Sản phẩm", "SL", "Số tiền", "Khách hàng", "Trạng thái", "Thanh toán", "Hành động")),
}


TRANSACTION_SUMMARIES = {
    "orders": ("Danh sách đơn hàng", "Đã giao", "fulfilled", "Cần đối soát", "review", "receipt"),
}


ORDER_VIEWS = {"": "Tất cả đơn hàng", "waiting": "Đơn hàng chờ"}


def order_tabs(db, active):
    """The tabs of the orders section; warranty requests live on their own page."""
    marks = ",".join("?" * len(ATTENTION_STATES))
    waiting = db.execute(f"SELECT count(*) FROM bank_orders WHERE state IN ({marks})", ATTENTION_STATES).fetchone()[0]
    warranty = db.execute("SELECT count(*) FROM warranty_requests WHERE state='open'").fetchone()[0]
    tabs = (("/orders", "Tất cả đơn hàng", 0, active == ""), ("/orders?view=waiting", "Đơn hàng chờ", waiting, active == "waiting"),
            ("/warranty", "Đơn bảo hành", warranty, active == "warranty"))
    links = "".join(f"<a class='outline-button' href='{url}'{' aria-current=true' if current else ''}>{label}"
                    + (f"<span class='chip-count'>{count}</span>" if count else "") + "</a>"
                    for url, label, count, current in tabs)
    return f"<nav class='related-tabs order-shortcuts' aria-label='Nhóm đơn hàng'>{links}</nav>"


def customer_inputs(row):
    """What the buyer typed at checkout, such as the email that receives a slot."""
    try:
        data = json.loads(row["purchase_data"] or "{}")
    except ValueError:
        return ""
    lines = []
    if isinstance(data.get("customer_email"), str):
        lines.append(f"Email slot: {data['customer_email']}")
    if isinstance(data.get("customer_accounts"), list):
        lines.extend(f"Tài khoản: {account}" for account in data["customer_accounts"] if isinstance(account, str))
    return "".join(f"<small>{escape(line)}</small>" for line in lines)


def transaction_cells(row, section, states):
    code = escape(row["code"])
    date = date_label(row["created"])
    identifier = f"<a class='record-link' href='/{section}/{code}'><code>{code}</code></a><small>{date}</small>"
    state = state_label(row["state"], states)
    paid = -row["wallet_debit"] if row["wallet_debit"] is not None else row["received_amount"]
    method = "Ví Telegram" if row["wallet_debit"] is not None else "SePay"
    payment = f"<strong class='number'>{optional_vnd(paid)}</strong><small>{method} · {date_label(row['paid_at'])}</small>"
    delivery = "Đã giao" if row["state"] == "fulfilled" else "Chưa giao"
    cancel = ""
    if row["state"] in CANCELLABLE:
        if row["cancel_requested"]:
            delivery = "Đang hủy"
        else:
            cancel = f"<a class='outline-button' href='/orders/{code}#cancel'>Hủy</a>"
    details = (f"<div class='order-delivery'><small>{delivery}</small>"
               f"<a class='outline-button' href='/orders/{code}'>Xem chi tiết</a>{cancel}</div>")
    return (identifier, escape(row["title"]) + customer_inputs(row), row["quantity"],
            f"<span class='number'>{vnd(row['amount'])}</span>", customer_html(row, "orders", profile=True),
            state, payment, details)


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
    view = query.get("view", [""])[0]
    view = view if view in ORDER_VIEWS else ""
    buyer = query.get("buyer", [""])[0]
    page = query.get("page", [""])[0]
    page = max(1, int(page)) if re.fullmatch(r"[0-9]{1,7}", page) else 1
    limit = query.get("limit", [""])[0]
    page_size = next((size for size in ORDER_PAGE_SIZES if str(size) == limit), PAGE_SIZE)
    predicates, params = [], []
    if view == "waiting":
        predicates.append(f"t.state IN ({','.join('?' * len(ATTENTION_STATES))})")
        params.extend(ATTENTION_STATES)
    if term:
        fields = ["t.code", "CAST(t.buyer AS TEXT)", "c.display_name", "c.username",
                  "t.title", "t.provider_code", "t.transaction_id"]
        orders.db.create_function("shop_search", 1, lambda value: search_text(value or ""), deterministic=True)
        normalized = search_text(term)
        predicates.append("(" + " OR ".join(f"instr(shop_search({field}),?)>0" for field in fields) + ")")
        params.extend([normalized] * len(fields))
    if CUSTOMER_ID.fullmatch(buyer):
        predicates.append("t.buyer=?")
        params.append(int(buyer))
    else:
        buyer = ""
    if state in states:
        predicates.append("t.state=?")
        params.append(state)
    where = "WHERE " + " AND ".join(predicates) if predicates else ""
    result = orders.db.execute(f"""
        SELECT t.*, c.display_name, c.username {ORDER_EXTRA}
        FROM {table} AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer {ORDER_JOIN}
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
    clear = f"<a class='quiet-link' href='/{section}'>Bỏ lọc</a>" if term or state in states or buyer or view else ""
    control = (f"<form class='filters'><label class='search'>{icon('search')}"
               f"<input name='q' aria-label='Tìm giao dịch' value='{escape(term)}' "
               f"placeholder='Tìm mã, tên, @username hoặc Telegram ID'></label>"
               f"<input type='hidden' name='buyer' value='{escape(buyer)}'><input type='hidden' name='view' value='{view}'>"
               f"<label class='page-limit'>Trạng thái <select name='state'><option value=''>Tất cả</option>{options}</select></label>")
    filters = {"q": term, "state": state, "buyer": buyer, "view": view, "limit": page_size}
    size_options = "".join(f"<option{' selected' if size == page_size else ''}>{size}</option>" for size in ORDER_PAGE_SIZES)
    download = escape(urlencode(filters | {"page": page, "export": "csv"}))
    control += (f"<label class='page-limit'>Giới hạn <select name='limit'>{size_options}</select></label>"
                f"<button>Lọc</button><a class='outline-button' href='/orders?{download}'>Tải xuống</a>"
                f"<a class='outline-button' href='/orders?{escape(urlencode(filters | {'page': page}))}'>Làm mới</a>{clear}</form>")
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
    empty = "Không có đơn hàng phù hợp." if clear else "Chưa có đơn hàng."
    body = table_html(columns, (transaction_cells(row, section, states) for row in result[:page_size]),
                      empty=empty, kind=section) + pager
    return (page_heading(title, "Danh sách đơn hàng được tạo từ bot Telegram của bạn.") + order_tabs(orders.db, view) + scope
            + management_panel(panel_title, body, controls=control, summary=summary))


def order_details(row, *, message=""):
    paid = -row["wallet_debit"] if row["wallet_debit"] is not None else row["received_amount"]
    method = "Ví Telegram" if row["wallet_debit"] is not None else "SePay"
    info = details_html((
        ("Khách hàng", customer_html(row, "orders", profile=True)),
        ("Sản phẩm", escape(row["title"]) + customer_inputs(row)),
        ("Số lượng", row["quantity"]),
        ("Trạng thái", state_label(row["state"], STATES)),
        ("Tổng đơn", vnd(row["amount"])),
        ("Đã thu", optional_vnd(paid)),
        ("Phương thức", method),
        ("Thời gian tạo", date_label(row["created"])),
        ("Thời gian nhận tiền", date_label(row["paid_at"])),
        ("Mã giao dịch", escape(row["transaction_id"] or "—")),
        ("Mã đơn nguồn hàng", escape(row["provider_code"] or "—")),
    ))
    delivery = "<p>Chưa có dữ liệu bàn giao.</p>"
    if row["state"] == "fulfilled" and row["delivery"]:
        delivery = (f"<p>{'Đã gửi qua Telegram.' if row['notified'] else 'Đang chờ gửi qua Telegram.'}</p>"
                    f"<pre>{escape(row['delivery'])}</pre>")
    cancel = ""
    if row["state"] in CANCELLABLE:
        if row["cancel_requested"]:
            body = "<p>Đã gửi yêu cầu hủy. Bot đang chạy sẽ hủy đơn trong vài giây.</p>"
        else:
            effect = (f"Bot sẽ hoàn {vnd(paid)} vào ví Telegram của khách và báo cho khách." if paid
                      else "Đơn chưa nhận tiền sẽ chuyển sang Đã hết hạn.")
            body = (f"<p>{effect}</p><form method='post' action='/orders/{escape(row['code'])}/cancel'>"
                    f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'><button>Hủy đơn này</button></form>")
        cancel = f"<section class='panel' id='cancel'><h2>Hủy đơn</h2>{body}</section>"
    return ("<a class='back-link' href='/orders'>← Đơn hàng</a>"
            + page_heading(f"Đơn {escape(row['code'])}") + message
            + f"<section class='panel'>{info}</section>{cancel}<section class='panel'><h2>Bàn giao</h2>{delivery}</section>")

