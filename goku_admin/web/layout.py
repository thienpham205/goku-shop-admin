"""Khung trang quản trị và các thành phần HTML dùng chung."""

from datetime import datetime
from html import escape
from pathlib import Path
import re
from secrets import token_urlsafe

from app.services.payments.sepay_orders import STATES, VN_TIME

FORM_TOKEN = token_urlsafe(24)


LOGIN_TOKEN = token_urlsafe(24)


PAGE_SIZE = 40


FONTS = "https://fonts.googleapis.com/css2?family=Manrope:wght@400;600;700;800&family=Space+Grotesk:wght@500;700&display=swap"


CUSTOMER_ID = re.compile(r"[1-9][0-9]{0,15}")


VISITORS_TITLE = "Người truy cập bot"


STYLES = Path(__file__).with_name("admin.css").read_text(encoding="utf-8")


NAVIGATION = (
    ("/bot-config", "Cấu hình bot", "telegram"),
    ("/", "Sản phẩm", "grid"),
    ("/orders", "Đơn hàng", "receipt"),
    ("/wallet", "Nạp ví", "deposit"),
    ("/visitors", VISITORS_TITLE, "person"),
    ("/warranty", "Bảo hành", "shield"),
    ("/broadcast", "Gửi thông báo", "send"),
    ("/notifications", "Biến động nguồn hàng", "bell"),
    ("/revenue", "Doanh thu", "chart"),
    ("/assets", "Tài sản", "safe"),
    ("/sepay", "Tiền vào SePay", "bank"),
)


ADMIN_NAVIGATION = (("/", "Người dùng", "person"),)


BADGES = {"/orders": "đơn cần xử lý", "/warranty": "yêu cầu bảo hành đang mở", "/notifications": "biến động chưa xem"}


def icon(name):
    return f"<span class='icon icon-{name}' aria-hidden='true'></span>"


def document(title, content):
    return ("<!doctype html><html lang='vi'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>"
            f"<link rel='stylesheet' href='{FONTS}'>"
            f"<title>{escape(title)}</title><style>{STYLES}</style></head><body>{content}</body></html>")


def admin_shell(content, active, shop_name, bot_username, *, onboarding=False, attention=None,
                navigation=NAVIGATION, role="Quản trị cửa hàng"):
    title = next((label for path, label, _ in navigation if path == active), "Quản trị")
    counts = attention or {}

    def badge(path):
        count = counts.get(path, 0)
        return f"<b class='nav-badge' aria-label='{count} {BADGES[path]}'>{count}</b>" if count else ""

    links = "".join(
        f"<a href='{path}'" + (" aria-current='page'" if path == active else "") + f">{icon(symbol)}{label}"
        + badge(path) + "</a>"
        for path, label, symbol in navigation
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
            f"<span><strong>{shop}</strong><small>{role}</small></span></a>"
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
    views = [("orders", "Đơn hàng"), ("wallet", "Nạp ví")]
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
    if mapping is STATES and state == "paid":
        style = "attention"  # an order that is paid but not delivered still needs the shop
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


def details_html(values):
    return "<dl class='details'>" + "".join(f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in values) + "</dl>"
