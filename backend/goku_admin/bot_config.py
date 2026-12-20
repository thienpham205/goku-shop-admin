"""Edit the local Telegram bot's settings without rendering stored credentials."""

import json
import os
import re
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
from threading import Lock
from urllib.error import URLError
from urllib.request import build_opener

from app.bot.handlers import Telegram, TelegramError
from app.config import JOIN_KEYS, join_place
from app.services.payments.sepay import Sepay
from app.services.supplier import NoRedirect


CONFIG_TABS = {
    # The bot, the bank account its QR pays into and the market wallet address, in one form.
    "telegram": ("Cấu hình bot Telegram", (
        ("BOT_TOKEN", "Token bot (Lấy từ BotFather)", "password", 128),
        ("BOT_WELCOME", "Tin nhắn giới thiệu bot (tùy chỉnh)", "textarea", 600),
        ("JOIN_GROUP", "Link nhóm khách phải tham gia (không bắt buộc)", "text", 120),
        ("JOIN_CHANNEL", "Link kênh khách phải tham gia (không bắt buộc)", "text", 120),
        ("SEPAY_QR_BANK", "Ngân hàng", "text", 32),
        ("SEPAY_QR_ACCOUNT", "Số tài khoản ngân hàng", "text", 40),
        ("PAYMENT_PROVIDER", "Loại API key", "text", 5),
        ("SEPAY_API_TOKEN", "API KEY Sepay", "password", 384),
        ("PAY2S_TOKEN", "API KEY Pay2s", "password", 256),
        ("MARKET_BEP20_ADDRESS", "Địa chỉ ví BEP20 (Nạp/Rút ví chợ)", "text", 42),
        ("ADMIN_IDS", "Admin Telegram", "text", 220),
        ("SHOP_NAME", "Tên cửa hàng", "text", 64),
        ("ANNOUNCE_CHAT", "Kênh thông báo", "text", 33),
        ("CATALOG_BRAND_LOGOS", "Hiển thị logo thương hiệu tùy chỉnh", "checkbox", 1),
        ("SEPAY_QR_PREFIX", "Tiền tố nội dung QR (nếu có)", "text", 24),
    )),
    # GLOBAL_* fields belong to the Global bot alone and are kept in its own .env (see GLOBAL).
    "binance": ("Cấu hình Binance Bot", (
        ("GLOBAL_BOT_TOKEN", "Telegram Bot Token (Dành riêng cho Binance)", "password", 128),
        ("GLOBAL_BOT_WELCOME", "Tin nhắn giới thiệu bot (tùy chỉnh)", "textarea", 600),
        ("GLOBAL_JOIN_GROUP", "Link nhóm khách phải tham gia (không bắt buộc)", "text", 120),
        ("GLOBAL_JOIN_CHANNEL", "Link kênh khách phải tham gia (không bắt buộc)", "text", 120),
        ("BINANCE_API_KEY", "Binance API Key", "password", 256),
        ("BINANCE_API_SECRET", "Binance Secret Key", "password", 256),
        ("GLOBAL_ADMIN_IDS", "Admin Telegram ID (nhận thông báo đơn hàng)", "text", 220),
        ("BINANCE_PAY_ID", "Binance ID", "text", 32),
        ("BINANCE_BEP20_ENABLED", "Nhận nạp USDT BEP20", "checkbox", 1),
        ("BINANCE_TRC20_ENABLED", "Nhận nạp USDT TRC20", "checkbox", 1),
        ("BINANCE_USDT_VND_RATE", "Tỷ giá: số VND cho 1 USDT", "text", 9),
    )),
    # Shown on the Settings page; the bot sends these to the admin IDs in Telegram.
    "notifications": ("Thông báo cho quản trị viên", (
        ("NOTIFY_ORDERS", "Đơn cần shop xử lý", "checkbox", 1),
        ("NOTIFY_WARRANTY", "Đơn bảo hành", "checkbox", 1),
        ("NOTIFY_SOLDOUT", "Sản phẩm hết hàng", "checkbox", 1),
    )),
}
# The tabs of the bot configuration page; featured products and the guide are not .env settings.
BOT_CONFIG_TABS = {"telegram": "Cấu hình bot Tele", "binance": "Cấu hình bot Binance", "qr": "Tùy chỉnh QR",
                   "featured": "Thiết kế folder", "guide": "Hướng dẫn nhanh"}
# Switches the bot treats as on while the .env does not mention them.
# Settings of this prefix are the Global bot's own, saved without it in that bot's .env over the shop's values.
GLOBAL = "GLOBAL_"
DEFAULT_ON = frozenset({"CATALOG_BRAND_LOGOS", "NOTIFY_ORDERS", "NOTIFY_WARRANTY", "NOTIFY_SOLDOUT"})
BOT_DATABASE = re.compile(r"shop-(?:test-)?([1-9][0-9]*)\.sqlite3")
BOT_TOKEN = re.compile(r"([1-9][0-9]*):[A-Za-z0-9_-]+")
BOT_USERNAME = re.compile(r"[A-Za-z0-9_]{5,32}")
CONFIG_LOCK = Lock()
ADMINS = r"(?:[1-9][0-9]{0,15}|@[A-Za-z0-9_]{5,32})(?:\s*,\s*(?:[1-9][0-9]{0,15}|@[A-Za-z0-9_]{5,32}))*"
FIELD_PATTERNS = {
    # Telegram IDs or @usernames, separated by commas
    "ADMIN_IDS": ADMINS,
    "GLOBAL_ADMIN_IDS": ADMINS,
    "ANNOUNCE_CHAT": r"(?:@[A-Za-z0-9_]{5,32}|-?[1-9][0-9]{0,15})",
    "SEPAY_QR_BANK": r"[A-Za-z0-9_-]+",
    "SEPAY_QR_ACCOUNT": r"[0-9]+",
    "SEPAY_QR_PREFIX": r"[A-Za-z0-9_-]+",
    "MARKET_BEP20_ADDRESS": r"0x[0-9a-fA-F]{40}",
    "PAYMENT_PROVIDER": r"sepay|pay2s",
    "BINANCE_PAY_ID": r"[0-9]{4,32}",
    "BINANCE_USDT_VND_RATE": r"[1-9][0-9]{0,8}",
}


class BotConfigurationError(ValueError):
    pass


def telegram_identity(token, *, test=False):
    match = BOT_TOKEN.fullmatch(token) if len(token) <= 128 else None
    if not match:
        raise BotConfigurationError("Nhập token bot hợp lệ từ BotFather.")
    scope = "test/" if test else ""
    base = f"https://api.telegram.org/bot{token}/{scope}"
    opener = build_opener(NoRedirect())
    try:
        results = []
        for method in ("getMe", "getWebhookInfo"):
            with opener.open(base + method, timeout=5) as response:
                payload = json.loads(response.read(65_536))
            if not isinstance(payload, dict) or not payload.get("ok") or not isinstance(payload.get("result"), dict):
                raise BotConfigurationError("Telegram không xác thực được cấu hình bot.")
            results.append(payload["result"])
    except BotConfigurationError:
        raise
    except (URLError, OSError, ValueError):
        raise BotConfigurationError("Telegram không xác thực được token. Kiểm tra token và kết nối mạng.") from None
    identity, webhook = results
    username = identity.get("username", "")
    if (not identity.get("is_bot") or str(identity.get("id")) != match[1]
            or not isinstance(username, str) or not BOT_USERNAME.fullmatch(username)):
        raise BotConfigurationError("Telegram không xác nhận được danh tính bot.")
    return match[1], username, bool(webhook.get("url"))


def check_join(token, value, *, test=False):
    """Refuse a group or channel the bot could not check: only its administrators may look up who has joined."""
    try:
        link, chat = join_place(value)
    except ValueError as error:
        raise BotConfigurationError(str(error)) from None
    try:
        member = Telegram(SimpleNamespace(token=token, test=test)).call("getChatMember", chat_id=chat, user_id=int(token.partition(":")[0]))
    except TelegramError as error:
        if error.code not in {400, 403}:
            raise BotConfigurationError("Chưa hỏi được Telegram về nhóm/kênh này. Hãy thử lưu lại.") from None
        member = {}
    if member.get("status") != "administrator":
        raise BotConfigurationError(f"Bot chưa là quản trị viên của {link}. Thêm bot làm quản trị viên ở đó rồi lưu lại.")


def parse_dotenv(content):
    values = {}
    for line in content.splitlines():
        key, separator, value = line.partition("=")
        if separator and not key.lstrip().startswith("#"):
            values[key.strip()] = value.strip()
    return values


def update_dotenv(dotenv, changes):
    with NamedTemporaryFile(dir=dotenv.parent, prefix=".env.", suffix=".tmp", delete=False) as pending:
        path = pending.name
        try:
            original = dotenv.read_bytes()
            text = original.decode("utf-8-sig")
            newline = "\r\n" if "\r\n" in text else "\n"
            updated = []
            remaining = changes.copy()
            for line in text.splitlines(keepends=True):
                key = line.partition("=")[0].strip()
                if key in changes:
                    if key in remaining and (value := remaining.pop(key)) is not None:  # None removes the line
                        updated.append(f"{key}={value}{newline}")
                else:
                    updated.append(line)
            if remaining:
                if updated and not updated[-1].endswith(("\r", "\n")):
                    updated.append(newline)
                updated.extend(f"{key}={value}{newline}" for key, value in remaining.items() if value is not None)
            encoding = "utf-8-sig" if original.startswith(b"\xef\xbb\xbf") else "utf-8"
            pending.write("".join(updated).encode(encoding))
            pending.close()
            if dotenv.read_bytes() != original:
                raise BotConfigurationError("Tệp cấu hình vừa thay đổi. Hãy tải lại trang rồi lưu lại.")
            os.replace(path, dotenv)
        finally:
            pending.close()
            if os.path.exists(path):
                os.unlink(path)


def clean_settings(tab, fields):
    changes = {}
    for key, label, kind, limit in CONFIG_TABS[tab][1]:
        entries = fields.get(key, [])
        if not entries:
            continue
        if len(entries) != 1:
            raise BotConfigurationError(f"{label} có nhiều giá trị.")
        value = entries[0].strip()
        if kind == "password" and not value:
            continue
        pattern = FIELD_PATTERNS.get(key)
        if (len(value) > limit or "\x00" in value or (kind != "textarea" and len(value.splitlines()) > 1)
                or (kind == "checkbox" and value not in {"0", "1"})
                or (pattern and value and not re.fullmatch(pattern, value))):
            raise BotConfigurationError(f"{label} chưa đúng định dạng.")
        changes[key] = value
    return changes


class BotConfiguration:
    def __init__(self, database, *, managed=False):
        self.path = database.parent.parent / ".env"
        self.bot_folder = database.parent.parent
        self.identity = BOT_DATABASE.fullmatch(database.name)
        self.available = bool(database.parent.name == "data" and self.identity and self.path.is_file()
                              and (managed or (self.bot_folder / "app" / "main.py").is_file()))

    def read(self):
        values = parse_dotenv(self.path.read_text(encoding="utf-8-sig"))
        try:
            welcome = json.loads(values.get("BOT_WELCOME", '""'))
        except ValueError:
            welcome = ""
        values["BOT_WELCOME"] = welcome if isinstance(welcome, str) else ""
        return values

    def sepay(self):
        if self.available:
            try:
                values = self.read()
            except (OSError, UnicodeError):
                return None
            return Sepay(values.get("SEPAY_API_TOKEN", ""), values.get("SEPAY_BANK_ACCOUNT_ID", ""),
                         values.get("SEPAY_SANDBOX") == "1")
        return None

    def verify(self, values):
        token = values.get("BOT_TOKEN", "")
        match = BOT_TOKEN.fullmatch(token)
        if not match or match[1] != self.identity[1]:
            raise BotConfigurationError("Token phải thuộc bot đang dùng cơ sở dữ liệu này.")
        _, username, webhook = telegram_identity(token, test=values.get("TELEGRAM_TEST") == "1")
        return username, webhook

    def save(self, tab, fields, global_config=None):
        """Save a tab; its GLOBAL_* settings go to global_config, the Global bot's own, where empty drops the override."""
        # The browser omits unchecked boxes from a submitted form.
        for key, _, kind, _ in CONFIG_TABS[tab][1]:
            if kind == "checkbox":
                fields.setdefault(key, ["0"])
        changes = clean_settings(tab, fields)
        own = {key.removeprefix(GLOBAL): value or None for key, value in changes.items() if key.startswith(GLOBAL)}
        if own:
            if global_config is None:
                raise BotConfigurationError("Cửa hàng chưa có bot Global.")
            global_config.apply(own)
        self.apply({key: value for key, value in changes.items() if not key.startswith(GLOBAL)})

    def apply(self, changes):
        if not self.available:
            raise BotConfigurationError("Chưa tìm thấy tệp cấu hình bot.")
        with CONFIG_LOCK:
            current = self.read()
            changes = {key: value for key, value in changes.items() if current.get(key, "") != value}
            merged = current | changes
            if ({"BINANCE_API_KEY", "BINANCE_API_SECRET"} & changes.keys() and merged.get("BINANCE_API_KEY")
                    and merged.get("BINANCE_API_KEY") == merged.get("BINANCE_API_SECRET")):
                raise BotConfigurationError("Secret Key đang trùng API Key. Hãy dán Secret Key Binance hiện ra lúc tạo khóa API.")
            if "BOT_TOKEN" in changes:
                _, webhook = self.verify(current | changes)
                if webhook:
                    raise BotConfigurationError("Telegram đang bật webhook cho bot này. Hãy tắt webhook trước khi lưu token để chạy polling.")
            for key in JOIN_KEYS:
                if changes.get(key):
                    check_join(merged.get("BOT_TOKEN", ""), changes[key], test=merged.get("TELEGRAM_TEST") == "1")
            if changes.get("BOT_WELCOME") is not None:
                changes["BOT_WELCOME"] = json.dumps(changes["BOT_WELCOME"])
            if changes:
                update_dotenv(self.path, changes)
