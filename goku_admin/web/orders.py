"""Trang đơn hàng, nạp ví và rút ví."""

import csv
from html import escape
from io import StringIO
import re
from urllib.parse import urlencode

from binance_topups import BINANCE_CHANNELS, usdt_label
from catalog_navigation import search_text
from sepay_orders import STATES, TOPUP_STATES, WITHDRAWAL_STATES

from .layout import (CUSTOMER_ID, FORM_TOKEN, PAGE_SIZE, customer_activity_links, customer_html, date_label,
                     details_html, icon, management_panel, metric, metric_strip, optional_vnd, page_heading,
                     state_label, table_html, vnd)

ORDER_PAGE_SIZES = (40, 100, 200, 500)


ATTENTION_STATES = ("paid", "awaiting_supplier_funds", "review")


ORDER_CODE = re.compile(r"TMS[0-9A-F]{12}")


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
    if CUSTOMER_ID.fullmatch(buyer):
        predicates.append("t.buyer=?")
        params.append(int(buyer))
    else:
        buyer = ""
    # Shortcut counts ignore the state filter so every chip shows its own total.
    base_where, base_params = ("WHERE " + " AND ".join(predicates) if predicates else ""), list(params)
    if state in states:
        predicates.append("t.state=?")
        params.append(state)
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
                    f"<a class='outline-button' href='/orders?{download}'>Tải CSV trang này</a>"
                    f"<a class='outline-button' href='/orders?{escape(urlencode(filters | {'page': page}))}'>Làm mới</a>")
        counts = dict(orders.db.execute(f"""
            SELECT t.state, count(*) FROM bank_orders AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer
            {base_where} GROUP BY t.state
        """, base_params).fetchall())
        quick_states = (("", "Tất cả đơn"), ("pending", "Chờ chuyển khoản"), ("paid", "Chờ giao"),
                        ("fulfilled", "Đã giao"), ("review", "Cần đối soát"), ("refunded", "Đã hoàn ví"))
        buttons = []
        for key, label in quick_states:
            url = escape(urlencode(filters | {"state": key}))
            active = " aria-current='true'" if key == state else ""
            count = counts.get(key, 0) if key else sum(counts.values())
            buttons.append(f"<a class='outline-button' href='/orders?{url}'{active}>{label}"
                           f"<span class='chip-count'>{count}</span></a>")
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
