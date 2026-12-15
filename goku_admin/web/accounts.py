"""Trang quản trị hệ thống: tài khoản người điều khiển bot và bot của họ."""

from contextlib import closing
from html import escape
import re
import sqlite3

from .layout import (FORM_TOKEN, date_label, details_html, management_panel, metric, metric_strip, page_heading,
                     status_html, table_html, vnd)
from .revenue import REVENUE_STATES

ACCOUNT_PATH = re.compile(r"/users/([A-Za-z0-9_.-]{1,64})(?:/(password|lock|bot))?")


BOT_STATES = {"starting": ("Đang khởi động", "progress"), "running": ("Đang chạy", "success"),
              "stopping": ("Đang dừng", "progress"), "stopped": ("Đã dừng", ""), "error": ("Lỗi · đang thử lại", "attention")}


SAVED = {"created": "Đã tạo tài khoản. Gửi tên đăng nhập và mật khẩu cho người dùng.",
         "password": "Đã đặt mật khẩu mới. Các phiên đăng nhập cũ của tài khoản này đã bị đăng xuất.",
         "lock": "Đã khóa tài khoản và đăng xuất các phiên đang mở.", "unlock": "Đã mở khóa tài khoản.",
         "start": "Đã yêu cầu chạy bot.", "stop": "Đã yêu cầu dừng bot."}


def shop_stats(database):
    """(customers, paid orders, revenue) read without writing; None while the shop has no data yet."""
    marks = ",".join("?" * len(REVENUE_STATES))
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            customers = db.execute("SELECT count(*) FROM bot_customers").fetchone()[0]
            orders, revenue = db.execute(f"""
                SELECT count(*), coalesce(sum(amount), 0) FROM bank_orders WHERE state IN ({marks})
            """, REVENUE_STATES).fetchone()
    except sqlite3.Error:
        return None
    return customers, orders, revenue


def workspaces(registry, owner, primary, only=None):
    """One entry per web account; primary is (database, bot username) of the bot the system service runs."""
    entries = []
    for username, locked, created in registry.accounts():
        if only is not None and username != only:
            continue
        tenant = None if username == owner else registry.find(username)
        if username == owner:
            database, bot, state = primary[0], primary[1], ("Bot chính · dịch vụ máy chủ", "success")
        elif tenant:
            database, bot, state = tenant.database, tenant.username, BOT_STATES.get(tenant.status, (tenant.status, ""))
        else:
            database, bot, state = None, "", ("Chưa kết nối bot", "")
        entries.append({"username": username, "locked": bool(locked), "created": created, "bot": bot, "tenant": tenant,
                        "state": state, "stats": shop_stats(database) if database else None})
    return entries


def notice(text, error=False):
    if not text:
        return ""
    return f"<p class='notice{' notice-error' if error else ''}' role='{'alert' if error else 'status'}'>{escape(text)}</p>"


def bot_html(entry):
    bot = escape(entry["bot"])
    return f"<a href='https://t.me/{bot}' target='_blank' rel='noopener noreferrer'>@{bot}</a>" if bot else "—"


def account_status(entry):
    return status_html("Đã khóa", "attention") if entry["locked"] else status_html("Hoạt động", "success")


def password_field(label):
    return (f"<label>{label} <input type='password' name='password' autocomplete='new-password' minlength='8' "
            "maxlength='256' required></label>")


def accounts_page(entries, *, error="", username=""):
    stats = [entry["stats"] for entry in entries if entry["stats"]]
    running = sum(entry["state"][1] == "success" for entry in entries)
    summary = metric_strip(
        "Tổng quan hệ thống",
        metric("Tài khoản", f"{len(entries)} · {sum(entry['locked'] for entry in entries)} bị khóa", "person", "tone-gold"),
        metric("Bot đang chạy", f"{running} / {sum(bool(entry['bot']) for entry in entries)}", "telegram", "tone-blue"),
        metric("Khách của mọi bot", f"{sum(row[0] for row in stats):,}".replace(",", "."), "person", "tone-green"),
        metric("Doanh thu mọi bot", vnd(sum(row[2] for row in stats)), "chart", "tone-green"))
    form = ("<form class='config-form' method='post' action='/users'>"
            f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
            f"<label>Tên đăng nhập <input name='username' value='{escape(username)}' maxlength='64' "
            "pattern='[A-Za-z0-9_.\\-]+' autocomplete='off' required>"
            "<small>Chữ không dấu, số, dấu chấm, gạch dưới hoặc gạch ngang.</small></label>"
            + password_field("Mật khẩu") + "<div><button>Tạo tài khoản</button></div></form>")
    cells = []
    for entry in entries:
        name = escape(entry["username"])
        customers, orders, revenue = entry["stats"] or ("—", "—", None)
        cells.append((f"<strong>{name}</strong><small>Tạo {date_label(entry['created'])}</small>", bot_html(entry),
                      status_html(*entry["state"]), customers, orders,
                      f"<span class='number'>{vnd(revenue) if revenue is not None else '—'}</span>",
                      account_status(entry), f"<a class='outline-button' href='/users/{name}'>Quản lý</a>"))
    body = table_html(("Tài khoản", "Bot Telegram", "Trạng thái bot", "Khách", "Đơn đã thu", "Doanh thu", "Đăng nhập", ""),
                      cells, empty="Chưa có tài khoản người dùng.", kind="accounts")
    return (page_heading("Người dùng", "Tài khoản của cộng tác viên điều khiển bot.") + notice(error, True)
            + management_panel("Danh sách tài khoản", body, summary=summary)
            + management_panel("Tạo tài khoản", "<p class='context'>Người dùng đăng nhập cùng địa chỉ web, rồi tự kết nối "
                               "bot của mình bằng token BotFather.</p>" + form))


def account_page(entry, *, saved="", error=""):
    name = escape(entry["username"])
    customers, orders, revenue = entry["stats"] or ("—", "—", None)
    info = details_html((("Tên đăng nhập", name), ("Ngày tạo", date_label(entry["created"])),
                         ("Đăng nhập", account_status(entry)), ("Bot Telegram", bot_html(entry)),
                         ("Trạng thái bot", status_html(*entry["state"])), ("Khách", customers),
                         ("Đơn đã thu tiền", orders), ("Doanh thu", vnd(revenue) if revenue is not None else "—")))

    def action_form(path, action, label, text):
        return (f"<p>{text}</p><form method='post' action='/users/{name}/{path}'>"
                f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>"
                f"<button name='action' value='{action}'>{label}</button></form>")

    password = (f"<form class='config-form' method='post' action='/users/{name}/password'>"
                f"<input type='hidden' name='csrf' value='{FORM_TOKEN}'>" + password_field("Mật khẩu mới")
                + "<div><button>Đặt mật khẩu mới</button></div></form>")
    lock = (action_form("lock", "unlock", "Mở khóa", "Tài khoản đang bị khóa và không đăng nhập được.") if entry["locked"] else
            action_form("lock", "lock", "Khóa tài khoản", "Khóa sẽ đăng xuất người dùng và chặn đăng nhập web. "
                        "Bot của họ vẫn chạy cho tới khi bạn dừng bot."))
    tenant = entry["tenant"]
    if tenant:
        bot = (action_form("bot", "stop", "Dừng bot", "Bot đang được bật.") if tenant.enabled else
               action_form("bot", "start", "Chạy bot", "Bot đang tắt."))
    elif entry["bot"]:
        bot = "<p>Bot chính của hệ thống chạy bằng dịch vụ trên máy chủ nên không bật tắt ở đây.</p>"
    else:
        bot = "<p>Người dùng chưa kết nối bot. Họ tự nhập token BotFather sau khi đăng nhập.</p>"
    return ("<a class='back-link' href='/'>← Người dùng</a>" + page_heading(f"Tài khoản {name}")
            + notice(error, True) + notice(SAVED.get(saved, "")) + f"<section class='panel'>{info}</section>"
            + management_panel("Đặt lại mật khẩu", password) + management_panel("Khóa đăng nhập", lock)
            + management_panel("Bot Telegram", bot))
