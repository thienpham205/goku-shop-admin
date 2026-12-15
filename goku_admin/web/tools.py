"""Bảo hành, gửi thông báo hàng loạt, biến động nguồn hàng và tài sản cửa hàng."""

from datetime import datetime
from email.parser import BytesParser
from email.policy import HTTP
from html import escape
import json
import re
from urllib.parse import urlencode
from urllib.request import build_opener

from app.bot.navigation import search_text
from app.services.supplier import NoRedirect, sale_cost, source_ref

from .layout import (FORM_TOKEN, customer_html, date_label, management_panel, metric, metric_strip, page_heading,
                     status_html, table_html, vnd)
from .catalog import usdt, visibility_form
from .orders import order_tabs
from .revenue import REVENUE_STATES

WARRANTY_PATH = re.compile(r"/warranty/(WRM[0-9A-F]{12})(/photo)?")


UNPIN_PATH = re.compile(r"/broadcast/([1-9][0-9]{0,9})/unpin")


MAX_PHOTO = 5 * 1024 * 1024


BROADCAST_BODY = MAX_PHOTO + 64 * 1024


IMAGE_TYPES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}


EVENT_LABELS = {"added": "Gói mới", "renamed": "Đổi tên", "price": "Đổi giá", "soldout": "Hết hàng",
                "restock": "Có hàng lại", "removed": "Ngừng bán"}


BROADCAST_STATES = {"sending": ("Đang gửi", "progress"), "done": ("Đã gửi xong", "success"),
                    "unpinning": ("Đang bỏ ghim", "progress"), "unpinned": ("Đã bỏ ghim", "")}


def notice(text, error=False):
    if not text:
        return ""
    return f"<p class='notice{' notice-error' if error else ''}' role='{'alert' if error else 'status'}'>{escape(text)}</p>"


def image_type(data):
    return next((kind for magic, kind in IMAGE_TYPES.items() if data.startswith(magic)), None)


def warranty_page(store, query, *, error=""):
    state = query.get("state", ["open"])[0]
    state = state if state in {"open", "resolved"} else "open"
    counts = dict(store.db.execute("SELECT state, count(*) FROM warranty_requests GROUP BY state").fetchall())
    rows = store.db.execute("""
        SELECT w.*, c.display_name, c.username, o.title, o.delivery FROM warranty_requests AS w
        LEFT JOIN bot_customers AS c ON c.user_id=w.buyer LEFT JOIN bank_orders AS o ON o.code=w.order_code
        WHERE w.state=? ORDER BY w.created DESC LIMIT 100
    """, (state,)).fetchall()
    tabs = "".join(
        f"<a class='outline-button' href='/warranty?state={key}'{' aria-current=true' if key == state else ''}>"
        f"{label}<span class='chip-count'>{counts.get(key, 0)}</span></a>"
        for key, label in (("open", "Đang chờ xử lý"), ("resolved", "Đã xử lý")))
    cells = []
    for row in rows:
        code = escape(row["code"])
        request = f"<code class='record-code'>{code}</code><small>{date_label(row['created'])}</small>"
        order = (f"<a class='record-link' href='/orders/{escape(row['order_code'])}'><code>{escape(row['order_code'])}</code></a>"
                 f"<small>{escape(row['title'] or '')}</small>")
        account = f"<pre>{escape(row['delivery'])}</pre>" if row["delivery"] else "—"
        note = f"<p>{escape(row['note'])}</p>"
        if row["photo"]:
            note += f"<a href='/warranty/{code}/photo' target='_blank' rel='noopener'>Xem ảnh lỗi (1)</a>"
        if row["state"] == "open":
            action = (f"<form class='config-form' method='post' action='/warranty/{code}'>"
                      f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
                      "<label>Trả lời khách <textarea name='reply' maxlength='1000' rows='3' required "
                      "placeholder='Ví dụ: Đã đổi tài khoản mới: ...'></textarea></label>"
                      "<div><button>Gửi và đóng yêu cầu</button></div></form>")
        else:
            sent = "Đã gửi cho khách" if row["notified"] else "Đang chờ bot gửi"
            action = f"<p>{escape(row['reply'] or '')}</p><small>{sent} · {date_label(row['resolved'])}</small>"
        cells.append((request, order, account, customer_html(row, "orders", profile=True), note, action))
    message = notice(error, True) or notice("Đã gửi trả lời. Bot sẽ chuyển cho khách trong vài giây."
                                            if query.get("saved") == ["1"] else "")
    body = ("<p class='context'>Khách bấm Bảo hành trong bot, chọn đơn đã giao rồi mô tả lỗi (có thể kèm ảnh). "
            "Mỗi đơn chỉ có một yêu cầu mở cùng lúc.</p>"
            + table_html(("Mã yêu cầu", "Đơn nguồn", "Tài khoản / slot", "Người mua", "Ghi chú người mua", "Hành động"),
                         cells, empty="Chưa có yêu cầu bảo hành.", kind="warranty"))
    return (page_heading("Đơn hàng của bạn", "Danh sách đơn hàng được tạo từ bot Telegram của bạn.")
            + order_tabs(store.db, "warranty") + message
            + management_panel("Đơn bảo hành", body,
                               controls=f"<nav class='related-tabs' aria-label='Lọc bảo hành'>{tabs}</nav>"))


def telegram_photo(token, file_id):
    opener = build_opener(NoRedirect())
    with opener.open(f"https://api.telegram.org/bot{token}/getFile?" + urlencode({"file_id": file_id}),
                     timeout=5) as response:
        data = json.load(response)
    path = data.get("result", {}).get("file_path", "") if isinstance(data, dict) and data.get("ok") else ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}/[A-Za-z0-9_.-]{1,128}", path) or ".." in path:
        raise ValueError("Telegram không trả về tệp ảnh.")
    with opener.open(f"https://api.telegram.org/file/bot{token}/{path}", timeout=10) as response:
        body = response.read(MAX_PHOTO + 1)
    kind = image_type(body)
    if len(body) > MAX_PHOTO or kind is None:
        raise ValueError("Tệp ảnh không hợp lệ.")
    return body, kind


def parse_broadcast(content_type, body):
    """Read the multipart form; raises ValueError for anything a browser would not send."""
    if not content_type.startswith("multipart/form-data;"):
        raise ValueError
    message = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + content_type.encode("latin-1") + b"\r\n\r\n" + body)
    if not message.is_multipart():
        raise ValueError
    fields = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name not in {"csrf", "text", "pin", "photo"} or name in fields:
            raise ValueError
        data = part.get_payload(decode=True) or b""
        fields[name] = data if name == "photo" else data.decode("utf-8")
    return fields


def broadcast_page(store, query, *, error="", text=""):
    audience = store.db.execute("""
        SELECT count(*) FROM bot_customers AS c WHERE NOT EXISTS (SELECT 1 FROM bot_blocked AS b WHERE b.user_id=c.user_id)
    """).fetchone()[0]
    jobs = store.db.execute("""
        SELECT id, text, photo IS NOT NULL AS has_photo, pin, state, sent, failed, created FROM broadcasts
        ORDER BY id DESC LIMIT 30
    """).fetchall()
    form = (f"<form class='config-form' method='post' action='/broadcast' enctype='multipart/form-data'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
            f"<label>Nội dung <textarea name='text' maxlength='4096' rows='6' required>{escape(text)}</textarea>"
            "<small>Tối đa 4096 ký tự, hoặc 1024 ký tự khi kèm ảnh.</small></label>"
            "<label>Ảnh kèm theo (không bắt buộc) <input type='file' name='photo' accept='image/jpeg,image/png'>"
            "<small>JPG hoặc PNG, tối đa 5 MB.</small></label>"
            "<label class='config-checkbox'><input type='checkbox' name='pin' value='1'> Ghim tin nhắn trong chat của khách</label>"
            f"<div><button>Gửi cho {audience:,} khách</button></div></form>".replace(",", "."))
    cells = []
    for job in jobs:
        label, style = BROADCAST_STATES[job["state"]]
        preview = escape(job["text"][:160] + ("…" if len(job["text"]) > 160 else ""))
        extras = " · ".join(part for part in ("Có ảnh" if job["has_photo"] else "", "Ghim" if job["pin"] else "") if part)
        action = "—"
        if job["state"] == "done" and job["pin"]:
            action = (f"<form method='post' action='/broadcast/{job['id']}/unpin'>"
                      f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
                      "<button class='secondary'>Bỏ ghim</button></form>")
        cells.append((date_label(job["created"]), f"<p>{preview}</p><small>{extras}</small>",
                      status_html(label, style), f"<span class='number'>{job['sent']}</span>",
                      f"<span class='number'>{job['failed']}</span>", action))
    message = notice(error, True) or notice({"1": "Đã xếp lịch gửi. Bot gửi dần khoảng 20 khách mỗi giây.",
                                             "unpin": "Bot sẽ bỏ ghim tin nhắn này ở mọi chat."}.get(
                                                query.get("saved", [""])[0], ""))
    history = table_html(("Thời gian", "Nội dung", "Trạng thái", "Đã gửi", "Không gửi được", "Thao tác"), cells,
                         empty="Chưa gửi thông báo nào.", kind="broadcasts")
    return (page_heading("Gửi thông báo", "Gửi tin nhắn tới mọi khách đã mở bot, trừ khách bị chặn.") + message
            + management_panel("Soạn thông báo", form) + management_panel("Lịch sử gửi", history))


def notifications_page(catalog, products, offers):
    """Changes the source made to products the shop sells, each with a way to look or to stop selling it."""
    events = catalog.events()
    unseen = catalog.unseen()
    current = {product.product_id: product for product in products}
    cells = []
    for _, created, kind, product_id, title, detail, seen in events:
        product = current.get(product_id)
        if product is None:
            actions = f"<a class='outline-button' href='/?{escape(urlencode({'q': title}))}'>Tìm sản phẩm</a>"
        else:
            offer = offers.get(product_id)
            actions = f"<a class='outline-button' href='/products/{source_ref(product_id)}'>Xem ngay thay đổi</a>"
            if sale_cost(product) is not None:
                hidden = bool(offer and offer["stock_limit"] == 0)
                actions += visibility_form(product, hidden, "notifications", ("Gỡ treo", "Treo lại"))
        cells.append((date_label(created), status_html(EVENT_LABELS.get(kind, kind), "attention" if not seen else ""),
                      f"<strong>{escape(title)}</strong><small>{escape(detail)}</small>",
                      f"<div class='visitor-row-actions'>{actions}</div>"))
    controls = "<div class='related-tabs'><a class='outline-button' href='/notifications'>Làm mới</a>"
    if unseen:
        controls += ("<form method='post' action='/notifications'>"
                     f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
                     f"<button class='secondary'>Đánh dấu đã đọc tất cả ({unseen})</button></form>")
    controls += "</div>"
    body = ("<p class='context'>Các cập nhật từ nguồn hàng với sản phẩm bạn đang bán: gói mới, đổi tên, đổi giá, hết hàng, "
            "có hàng lại hoặc ngừng bán. Gỡ treo để ẩn gói khỏi bot, Treo lại để bán tiếp. Lưu trong 30 ngày.</p>"
            + table_html(("Thời gian", "Loại", "Sản phẩm", "Hành động"), cells,
                         empty="Chưa có thông báo nào kể từ lần đồng bộ đầu tiên.", kind="events"))
    return (page_heading("Thông báo", "Cập nhật hệ thống liên quan đến sản phẩm bạn đang bán.")
            + management_panel("Thông báo", body, controls=controls))


TOOL_TABS = {"": "Tổng tài sản", "refunds": "Refund Finder"}


def tool_tabs(active):
    links = "".join(f"<a class='outline-button' href='/assets{'?tab=' + key if key else ''}'"
                    f"{' aria-current=true' if key == active else ''}>{label}</a>" for key, label in TOOL_TABS.items())
    return f"<nav class='related-tabs order-shortcuts' aria-label='Tool'>{links}</nav>"


def refunds_page(orders, query):
    """Money the bot put back into customer wallets, searchable by order, product or customer."""
    term = query.get("q", [""])[0][:100].strip()
    orders.db.create_function("shop_search", 1, lambda value: search_text(value or ""), deterministic=True)
    normalized = search_text(term)
    rows = orders.db.execute("""
        SELECT l.reference, l.delta, l.created, l.buyer, o.title, o.state, c.display_name, c.username
        FROM wallet_ledger AS l LEFT JOIN bank_orders AS o ON o.code=l.reference
        LEFT JOIN bot_customers AS c ON c.user_id=l.buyer
        WHERE l.kind='refund' AND (?='' OR instr(shop_search(l.reference), ?) > 0 OR instr(shop_search(o.title), ?) > 0
              OR instr(shop_search(c.display_name), ?) > 0 OR instr(shop_search(c.username), ?) > 0
              OR instr(CAST(l.buyer AS TEXT), ?) > 0)
        ORDER BY l.id DESC LIMIT 200
    """, (normalized, *[normalized] * 5)).fetchall()
    total = sum(row["delta"] for row in rows)
    cells = [(date_label(row["created"]),
              f"<a class='record-link' href='/orders/{escape(row['reference'])}'><code>{escape(row['reference'])}</code></a>"
              f"<small>{escape(row['title'] or '')}</small>",
              customer_html(row, "orders", profile=True), f"<strong class='number'>{vnd(row['delta'])}</strong>")
             for row in rows]
    controls = (f"<form class='filters'><input type='hidden' name='tab' value='refunds'><label class='search'>"
                f"<input name='q' aria-label='Tìm hoàn tiền' value='{escape(term)}' placeholder='Mã đơn, sản phẩm, khách hoặc Telegram ID'>"
                "</label><button>Tìm</button><a class='outline-button' href='/assets?tab=refunds'>Làm mới</a></form>")
    summary = metric_strip("Hoàn tiền", metric("Lượt hoàn hiển thị", len(rows), "receipt", "tone-blue"),
                           metric("Tổng tiền đã hoàn vào ví", vnd(total), "deposit", "tone-gold"))
    body = ("<p class='context'>Mọi khoản bot hoàn vào ví khách: đơn bị hủy, nguồn hàng từ chối, chuyển khoản sai số tiền "
            "hoặc trễ hạn. Hiện tối đa 200 khoản gần nhất.</p>"
            + table_html(("Thời gian", "Đơn hàng", "Khách hàng", "Đã hoàn"), cells,
                         empty="Không có khoản hoàn tiền phù hợp.", kind="refunds"))
    return (page_heading("Tool", "Công cụ tra cứu tài sản và hoàn tiền của cửa hàng.") + tool_tabs("refunds")
            + management_panel("Refund Finder", body, controls=controls, summary=summary))


def assets_page(orders, today, supplier, rate=None):
    """supplier is the balance at the source in VND, or an error message when it could not be read."""
    marks = ",".join("?" * len(REVENUE_STATES))
    day = int(datetime(today.year, today.month, today.day, tzinfo=today.tzinfo).timestamp())
    month = int(datetime(today.year, today.month, 1, tzinfo=today.tzinfo).timestamp())
    revenue_day, revenue_month, profit_month = orders.db.execute(f"""
        SELECT coalesce(sum(CASE WHEN paid_at>=? THEN amount END), 0), coalesce(sum(amount), 0), coalesce(sum(amount-cost), 0)
        FROM bank_orders WHERE state IN ({marks}) AND paid_at>=?
    """, (day, *REVENUE_STATES, month)).fetchone()
    wallets = orders.db.execute("SELECT coalesce(sum(delta), 0) FROM wallet_ledger").fetchone()[0]
    owed, owed_count = orders.db.execute("""
        SELECT coalesce(sum(cost), 0), count(*) FROM bank_orders
        WHERE state IN ('paid', 'sending', 'supplier_pending', 'awaiting_supplier_funds')
    """).fetchone()
    known = isinstance(supplier, int)
    summary = metric_strip(
        "Tài sản cửa hàng",
        metric("Số dư nhập hàng", vnd(supplier) if known else "—", "deposit", "tone-green"),
        metric("Tiền trong ví khách", vnd(wallets), "person", "tone-gold"),
        metric(f"Giá vốn {owed_count} đơn chưa giao", vnd(owed), "clock", "tone-blue"),
        metric("Tài sản ròng tại nguồn", vnd(supplier - wallets - owed) if known else "—", "chart", "tone-green"),
        metric(f"Quy đổi tham khảo · {vnd(rate)}/USDT" if rate else "Quy đổi USDT · chưa đặt tỷ giá",
               usdt(supplier - wallets - owed, rate) if known else "—", "deposit", "tone-blue"))
    revenue = metric_strip(
        "Doanh thu",
        metric("Doanh thu hôm nay", vnd(revenue_day), "receipt", "tone-blue"),
        metric("Doanh thu tháng này", vnd(revenue_month), "chart", "tone-green"),
        metric("Lợi nhuận tháng này", vnd(profit_month), "stock", "tone-gold"))
    body = ("<p class='context'>Tài sản ròng = số dư nhập hàng − tiền khách đang giữ trong ví − giá vốn các đơn đã thu "
            "tiền nhưng chưa giao. Số âm nghĩa là cần nạp thêm tiền nhập hàng.</p>"
            + ("" if known else notice(supplier, True)))
    return (page_heading("Tool", "Công cụ tra cứu tài sản và hoàn tiền của cửa hàng.") + tool_tabs("")
            + management_panel("Tổng tài sản", body, summary=summary + revenue,
                               controls="<a class='outline-button' href='/assets'>Làm mới dữ liệu</a>"))
