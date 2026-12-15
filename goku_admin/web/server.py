"""Máy chủ HTTP của trang quản trị cửa hàng."""

from contextlib import ExitStack, closing
from datetime import datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from threading import Thread
from time import time
from urllib.parse import parse_qs, urlencode, urlsplit

from secrets import token_hex

from app.services.payments.sepay_orders import BankOrders, VN_TIME
from app.services.shop import ShopStore
from app.services.supplier import OWN_PREFIX, CatalogError, fetch_balance, sale_cost, source_ref

from .. import ROOT, read_config
from ..auth import USERNAME, AdminAuth, add_user, password_hash, session_cookie, session_from_cookie
from ..bot_config import BOT_CONFIG_TABS, CONFIG_TABS, DEFAULT_ON, BotConfiguration, BotConfigurationError
from ..tenants import registry_from_config
from .accounts import ACCOUNT_PATH, account_page, accounts_page, workspaces
from .featured import featured_page, offer_values
from .catalog import (PRODUCT_PATH, find_product, new_product_page, open_catalog, own_products, parse_details, parse_items,
                      parse_name, parse_price, product_page, products_page, read_catalog, return_query)
from .layout import (ADMIN_NAVIGATION, CUSTOMER_ID, FORM_TOKEN, LOGIN_TOKEN, NAVIGATION_PARENTS, admin_shell, date_label,
                     document, management_panel, metric, metric_strip, page_heading)
from .orders import (ATTENTION_STATES, CANCEL_PATH, ORDER_CODE, ORDER_EXTRA, ORDER_JOIN, SECTIONS, order_details,
                     transactions_page)
from .revenue import revenue_page
from .settings import BOT_GUIDE, settings_page
from .tools import (BROADCAST_BODY, MAX_PHOTO, UNPIN_PATH, WARRANTY_PATH, assets_page, broadcast_page, image_type,
                    notifications_page, parse_broadcast, refunds_page, telegram_photo, warranty_page)
from .wallet import (ADJUSTMENT_REFERENCE, BLOCK_PATH, CUSTOMER_PATH, conversion_preview, visitor_details,
                     visitors_json, visitors_page)

PORT = 4194


PUBLIC_PORT = 4195




ORIGIN = f"http://127.0.0.1:{PORT}"


QR_BANKS = ("MBBank", "Vietcombank", "TPBank", "Techcombank", "VietinBank", "BIDV", "ACB", "VPBank", "Sacombank",
            "VIB", "MSB", "SHB", "HDBank", "OCB", "SeABank", "Agribank", "LPBank", "Eximbank", "NamABank", "KienLongBank")


def login_destination(value):
    if (not re.fullmatch(r"/[!-~]{0,1023}", value) or value.startswith("//") or "\\" in value
            or value.partition("?")[0] in {"/login", "/logout"}):
        return "/"
    return value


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
        # SHOP_OWNER signs in to the bot that SHOP_DATABASE belongs to; the operator account only manages accounts.
        self.primary = not account.is_admin and account.username == getattr(self.server, "shop_owner", "")
        self.tenant = None if account.is_admin or self.primary else self.server.tenants.find(account.username)

    @property
    def has_shop(self):
        return self.primary or self.tenant is not None

    @property
    def database(self):
        if self.primary:
            return self.server.database
        return self.tenant.database

    def bot_configuration(self):
        return BotConfiguration(self.database, managed=self.tenant is not None)

    def workspace_name(self):
        if self.primary:
            return getattr(self.server, "shop_name", "GoKu Shop"), getattr(self.server, "bot_username", "")
        if self.tenant is None:
            return self.account.username, ""
        try:
            name = self.bot_configuration().read().get("SHOP_NAME", "")
        except (OSError, UnicodeError):
            name = ""
        return name or f"@{self.tenant.username}", self.tenant.username

    def page(self, content, code=200):
        if self.account.is_admin:
            self.send_html(admin_shell(content, "/", "GoKu Shop", "", navigation=ADMIN_NAVIGATION,
                                       role="Quản trị hệ thống"), code)
            return
        active = "/" + urlsplit(self.path).path.split("/")[1]
        active = NAVIGATION_PARENTS.get(active, active)
        name, username = self.workspace_name()
        onboarding = not self.has_shop
        attention = {}
        if not onboarding and self.database.is_file():
            marks = ",".join("?" * len(ATTENTION_STATES))
            with closing(ShopStore(self.database)) as store:
                attention["/orders"] = BankOrders(store).db.execute(
                    f"SELECT count(*) FROM bank_orders WHERE state IN ({marks})", ATTENTION_STATES).fetchone()[0]
                attention["/orders"] += store.db.execute(
                    "SELECT count(*) FROM warranty_requests WHERE state='open'").fetchone()[0]
            with closing(open_catalog(self.database)) as catalog:
                attention["/notifications"] = catalog.unseen()
        self.send_html(admin_shell(content, active, name, username, onboarding=onboarding, attention=attention), code)

    def entries(self, only=None):
        server = self.server
        return workspaces(server.tenants, getattr(server, "shop_owner", ""),
                          (server.database, getattr(server, "bot_username", "")), only)

    def admin_get(self, path, query):
        saved = query.get("saved", [""])[0]
        match = ACCOUNT_PATH.fullmatch(path)
        if path == "/":
            self.page(accounts_page(self.entries()))
        elif match and not match[2] and (entry := self.entries(match[1])):
            self.page(account_page(entry[0], saved=saved))
        else:
            self.page("<h1>Không tìm thấy trang</h1><p><a href='/'>Về Người dùng</a></p>", 404)

    def admin_post(self, path, fields):
        registry = self.server.tenants
        password = fields.get("password", [""])[0]
        error = "" if 8 <= len(password) <= 256 else "Mật khẩu cần từ 8 đến 256 ký tự."
        if path == "/users":
            username = fields.get("username", [""])[0].strip()
            if not USERNAME.fullmatch(username):
                error = "Tên đăng nhập chỉ gồm chữ không dấu, số, dấu chấm, gạch dưới hoặc gạch ngang, tối đa 64 ký tự."
            if not error:
                try:
                    add_user(registry, username, password_hash(password), self.server.auth.admin.username)
                except ValueError as failure:
                    error = str(failure)
            if error:
                self.page(accounts_page(self.entries(), error=error, username=username), 400)
            else:
                self.redirect(f"/users/{username}?saved=created")
            return
        match = ACCOUNT_PATH.fullmatch(path)
        entry = self.entries(match[1]) if match and match[2] else []
        if not entry:
            self.send_error(404)
            return
        entry, action = entry[0], fields.get("action", [""])[0]
        username = entry["username"]
        if match[2] == "password":
            if error:
                self.page(account_page(entry, error=error), 400)
                return
            registry.update_account(username, verifier=password_hash(password))
            saved = "password"
        elif match[2] == "lock" and action in {"lock", "unlock"}:
            registry.update_account(username, locked=action == "lock")
            saved = action
        elif match[2] == "bot" and action in {"start", "stop"} and entry["tenant"]:
            registry.set_enabled(username, action == "start")
            saved = action
        else:
            self.send_error(400)
            return
        self.redirect(f"/users/{username}?saved={saved}")

    def usdt_rate(self):
        config = self.bot_configuration()
        try:
            value = config.read().get("BINANCE_USDT_VND_RATE", "") if config.available else ""
        except (OSError, UnicodeError):
            value = ""
        return int(value) if re.fullmatch(r"[1-9][0-9]{0,8}", value) else None

    def bot_value(self, key):
        config = self.bot_configuration()
        try:
            return config.read().get(key, "") if config.available else ""
        except (OSError, UnicodeError):
            return ""

    def supplier_balance(self):
        key = self.bot_value("CANBOSO_API_KEY")
        if not key:
            return "Chưa có khóa nguồn hàng trong Cấu hình bot › Nguồn hàng."
        try:
            return fetch_balance(key)
        except CatalogError as error:
            return str(error)

    def warranty_photo(self, store, code):
        row = store.db.execute("SELECT photo FROM warranty_requests WHERE code=?", (code,)).fetchone()
        if row is None or not row["photo"]:
            self.send_error(404)
            return
        token = self.bot_value("BOT_TOKEN")
        try:
            if not token:
                raise ValueError
            body, kind = telegram_photo(token, row["photo"])
        except (OSError, ValueError):
            self.page("<h1>Không tải được ảnh từ Telegram</h1><p><a href='/warranty'>Về Bảo hành</a></p>", 502)
            return
        self.send_download(body, kind)

    def send_download(self, body, content_type, filename=None):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, html, code=200):
        body = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
                         "font-src https://fonts.gstatic.com; form-action 'self'; frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def login_page(self, destination, code=200, error=""):
        notice = f"<p class='notice notice-error' role='alert'>{escape(error)}</p>" if error else ""
        shop = escape(getattr(self.server, "shop_name", "GoKu Shop"))
        heading = "Đăng nhập"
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

    def bot_config_page(self, config, tab, *, saved=False, verify=False, error="", code=200, query=None):
        controls = "".join(
            f"<a class='outline-button' href='/bot-config?tab={key}'"
            + (" aria-current='page'" if key == tab else "") + f">{label}</a>"
            for key, label in BOT_CONFIG_TABS.items()
        )
        heading = page_heading("Cấu hình bot") + f"<nav class='related-tabs order-shortcuts' aria-label='Cấu hình'>{controls}</nav>"
        if tab == "guide":
            self.page(heading + BOT_GUIDE)
            return
        if tab == "featured":
            with closing(ShopStore(self.database)) as store:
                mine, own = own_products(store)
                self.page(heading + featured_page(mine + read_catalog(self.database)[1], own, BankOrders(store), query or {},
                                                  error=error), code)
            return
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
            "SEPAY_QR_BANK": "Chọn trong danh sách hoặc gõ mã ngân hàng SePay hỗ trợ. Ưu tiên MBBank vì xác nhận nhanh.",
            "SEPAY_API_TOKEN": "Chỉ lưu khi nhập mới. Để trống để giữ API key đang dùng.",
            "BINANCE_USDT_VND_RATE": "Dùng khi khách nạp USDT và để quy đổi số dư USDT ở trang Người truy cập bot.",
        }
        for key, field_label, kind, limit in fields:
            value = values.get(key, "")
            if kind == "password":
                placeholder = "Đã lưu · để trống để giữ nguyên" if value else "Chưa thiết lập"
                control = f"<input type='password' name='{key}' autocomplete='new-password' maxlength='{limit}' placeholder='{placeholder}'>"
            elif kind == "checkbox":
                default_on = key in DEFAULT_ON and key not in values
                checked = " checked" if value == "1" or default_on else ""
                inputs.append(f"<label class='config-checkbox'><input type='checkbox' name='{key}' value='1'{checked}> {field_label}</label>")
                continue
            elif kind == "textarea":
                control = f"<textarea name='{key}' maxlength='{limit}' rows='5'>{escape(value)}</textarea>"
            elif key == "SEPAY_QR_BANK":
                control = (f"<input name='{key}' maxlength='{limit}' value='{escape(value)}' list='bank-codes' placeholder='MBBank'>"
                           "<datalist id='bank-codes'>" + "".join(f"<option value='{bank}'>" for bank in QR_BANKS) + "</datalist>")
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
            "supplier": "Mỗi cửa hàng đồng bộ danh mục với khóa nguồn hàng của chính tài khoản đó.",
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
        if account.is_admin:
            self.admin_get(target.path, query)
            return
        if not self.has_shop:
            if target.path == "/bot-config":
                self.bot_setup_page()
            else:
                self.redirect("/bot-config")
            return
        if target.path == "/settings":
            self.page(settings_page(self.bot_configuration(), query.get("tab", [""])[0], self.account.username,
                                    saved=query.get("saved", [""])[0]))
            return
        if target.path == "/bot-config":
            tab = query.get("tab", ["telegram"])[0]
            if tab not in BOT_CONFIG_TABS:
                self.send_error(404)
                return
            self.bot_config_page(self.bot_configuration(), tab, saved=query.get("saved") == ["1"],
                                 verify=tab == "telegram" and query.get("verify") == ["1"], query=query)
            return
        with closing(ShopStore(self.database)) as store:
            orders = BankOrders(store)
            if target.path == "/visitors":
                if query.get("export") == ["json"]:
                    self.send_download(visitors_json(orders, query).encode("utf-8"), "application/json; charset=utf-8",
                                       "nguoi-dung.json")
                else:
                    self.page(visitors_page(orders, query, rate=self.usdt_rate()))
                return
            if target.path == "/warranty":
                self.page(warranty_page(store, query))
                return
            if (match := WARRANTY_PATH.fullmatch(target.path)) and match[2]:
                self.warranty_photo(store, match[1])
                return
            if target.path == "/broadcast":
                self.page(broadcast_page(store, query))
                return
            if target.path == "/notifications":
                _, products = read_catalog(self.database)
                with closing(open_catalog(self.database)) as catalog:
                    self.page(notifications_page(catalog, products, orders.offers()))
                return
            if target.path == "/assets":
                if query.get("tab") == ["refunds"]:
                    self.page(refunds_page(orders, query))
                else:
                    self.page(assets_page(orders, datetime.now(VN_TIME), self.supplier_balance(), self.usdt_rate()))
                return
            if target.path == "/products/new":
                self.page(new_product_page())
                return
            if match := PRODUCT_PATH.fullmatch(target.path):
                entry = None if match[2] else self.product_entry(store, match[1])
                if entry is None:
                    self.page("<h1>Không tìm thấy sản phẩm</h1><p><a href='/'>Về Sản phẩm</a></p>", 404)
                else:
                    self.page(product_page(*entry, orders, saved=query.get("saved", [""])[0], rate=self.usdt_rate()))
                return
            if target.path == "/revenue":
                self.page(revenue_page(orders, query, datetime.now(VN_TIME)))
                return
            if match := CUSTOMER_PATH.fullmatch(target.path):
                content = visitor_details(orders, int(match[1]), saved=query.get("saved") == ["1"], rate=self.usdt_rate())
                if content is None:
                    self.page("<h1>Không tìm thấy người dùng</h1>", 404)
                else:
                    self.page(content)
                return
            if target.path[1:] in SECTIONS:
                export = target.path == "/orders" and query.get("export") == ["csv"]
                content = transactions_page(orders, target.path[1:], query, export=export)
                if export:
                    self.send_download(content.encode("utf-8-sig"), "text/csv; charset=utf-8", "don-hang.csv")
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
                self.page("<h1>Không tìm thấy giao dịch</h1>", 404)
                return
            updated, products = read_catalog(self.database)
            mine, own = own_products(store)
            products = mine + products
            snapshot = date_label(updated) if updated else "Chưa có dữ liệu"
            offers = orders.offers()
            on_sale = sum(sale_cost(product) is not None and not (product.product_id in own and not own[product.product_id]["active"])
                          and orders.remaining(product, offers.get(product.product_id)) >= product.purchase_requirements.get("quantityFixed", 1)
                          for product in products)
            message = {"1": "Đã lưu thiết lập sản phẩm.", "deleted": "Đã xóa sản phẩm."}.get(query.get("saved", [""])[0], "")
            message = f"<p class='notice' role='status'>{message}</p>" if message else ""
            summary = metric_strip("Tình trạng danh mục",
                                   metric("Sản phẩm", f"{len(products):,}".replace(",", "."), "grid", "tone-green"),
                                   metric("Đang bán trong bot", f"{on_sale:,}".replace(",", "."), "stock", "tone-gold"),
                                   metric("Nguồn hàng cập nhật · GMT+7", snapshot, "clock", "tone-blue"))
            self.page(products_page(products, own, orders, query, rate=self.usdt_rate(), summary=summary, message=message))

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
            if not account.is_admin and not self.has_shop and target.path not in {"/bot-connect", "/logout"}:
                self.send_error(403)
                return
        csrf = LOGIN_TOKEN if login else FORM_TOKEN
        if target.path == "/broadcast" and account and self.has_shop:
            self.save_broadcast()
            return
        config_request = target.path == "/bot-config"
        stock_request = target.path == "/products/new" or target.path.endswith("/stock")
        limit = 16_384 if config_request or WARRANTY_PATH.fullmatch(target.path) else 2048
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 1 <= length <= (2_200_000 if stock_request else limit):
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
                error = {429: "Thử đăng nhập lại sau 30 giây.", 403: "Tài khoản đã bị khóa. Liên hệ quản trị viên."}.get(
                    status, "Tên đăng nhập hoặc mật khẩu chưa đúng.")
                self.login_page(destination, status, error)
            return
        if target.path == "/logout":
            self.server.auth.logout(current)
            self.redirect("/login", cookie=session_cookie("", secure=bool(self.public_origin)))
            return
        if self.account.is_admin:
            self.admin_post(target.path, fields)
            return
        if target.path == "/bot-connect" and not self.has_shop:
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
        if target.path == "/settings/password":
            self.change_password(fields)
            return
        if target.path == "/settings":
            config = self.bot_configuration()
            try:
                config.save("notifications", fields)
            except (OSError, UnicodeError, BotConfigurationError) as failure:
                error = str(failure) if isinstance(failure, BotConfigurationError) else "Không lưu được cấu hình bot."
                self.page(settings_page(config, "", self.account.username, error=error), 400)
            else:
                self.redirect("/settings?saved=1")
            return
        if config_request:
            tab = parse_qs(target.query).get("tab", ["telegram"])[0]
            if tab not in BOT_CONFIG_TABS or tab not in CONFIG_TABS:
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
        if target.path == "/products/new":
            self.create_product(fields)
            return
        if target.path == "/bot-config/featured":
            self.save_featured(fields)
            return
        if match := PRODUCT_PATH.fullmatch(target.path):
            self.save_product(match[1], match[2], fields)
            return
        if match := CANCEL_PATH.fullmatch(target.path):
            with closing(ShopStore(self.database)) as store:
                cancelled = BankOrders(store).request_cancel(match[1])
            if cancelled:
                self.redirect(f"/orders/{match[1]}#cancel")
            else:
                self.page("<h1>Đơn này không còn hủy được</h1><p>Đơn đã giao, đang giao hoặc đã hủy.</p>"
                          f"<p><a href='/orders/{match[1]}'>Xem lại đơn</a></p>", 409)
            return
        if match := BLOCK_PATH.fullmatch(target.path):
            self.save_block(int(match[1]), fields)
            return
        if match := WARRANTY_PATH.fullmatch(target.path):
            if not match[2]:
                self.save_warranty_reply(match[1], fields)
                return
        if match := UNPIN_PATH.fullmatch(target.path):
            with closing(ShopStore(self.database)) as store:
                store.request_unpin(int(match[1]))
            self.redirect("/broadcast?saved=unpin")
            return
        if target.path == "/notifications":
            with closing(open_catalog(self.database)) as catalog:
                catalog.mark_seen()
            self.redirect("/notifications")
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
        self.send_error(404)

    def redirect(self, location, *, cookie=None):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def save_block(self, buyer, fields):
        action = fields.get("action", [""])[0]
        if action not in {"block", "unblock"}:
            self.send_error(400)
            return
        with closing(ShopStore(self.database)) as store:
            if store.db.execute("SELECT 1 FROM bot_customers WHERE user_id=?", (buyer,)).fetchone() is None:
                self.page("<h1>Không tìm thấy người dùng</h1>", 404)
                return
            store.set_blocked(buyer, action == "block")
        self.redirect("/visitors?view=blocked" if fields.get("back") == ["list"] else f"/visitors/{buyer}")

    def save_warranty_reply(self, code, fields):
        reply = fields.get("reply", [""])[0].replace("\r\n", "\n").strip()
        with closing(ShopStore(self.database)) as store:
            if not 1 <= len(reply) <= 1000:
                self.page(warranty_page(store, {}, error="Nhập nội dung trả lời từ 1 đến 1000 ký tự."), 400)
            elif not store.resolve_warranty(code, reply):
                self.page(warranty_page(store, {}, error="Yêu cầu này đã được xử lý hoặc không tồn tại."), 409)
            else:
                self.redirect("/warranty?saved=1")

    def save_broadcast(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 1 <= length <= BROADCAST_BODY:
                raise ValueError
            fields = parse_broadcast(self.headers.get("Content-Type", ""), self.rfile.read(length))
        except ValueError:
            self.page("<h1>Dữ liệu biểu mẫu chưa hợp lệ</h1><p>Ảnh tối đa 5 MB.</p><p><a href='/broadcast'>Quay lại</a></p>", 400)
            return
        if fields.get("csrf") != FORM_TOKEN:
            self.send_error(403)
            return
        text = fields.get("text", "").replace("\r\n", "\n").strip()
        photo = fields.get("photo") or None
        limit = 1024 if photo else 4096
        error = ""
        if photo is not None and (len(photo) > MAX_PHOTO or image_type(photo) is None):
            error = "Ảnh phải là JPG hoặc PNG, tối đa 5 MB."
        elif not text:
            error = "Nhập nội dung thông báo."
        elif len(text.encode("utf-16-le")) // 2 > limit:  # Telegram counts UTF-16 code units
            error = f"Nội dung dài quá {limit} ký tự" + (" khi kèm ảnh." if photo else ".")
        with closing(ShopStore(self.database)) as store:
            if not error and store.db.execute("SELECT 1 FROM broadcasts WHERE text=? AND created>?",
                                              (text, int(time()) - 60)).fetchone():
                error = "Thông báo giống hệt vừa được tạo trong 1 phút qua."
            if error:
                self.page(broadcast_page(store, {}, error=error, text=text), 400)
                return
            store.create_broadcast(text, photo, fields.get("pin") == "1")
        self.redirect("/broadcast?saved=1")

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
                rate = self.usdt_rate()
                content = (visitor_details(orders, buyer, error=error, rate=rate) if list_query is None
                           else visitors_page(orders, list_query, error=error, rate=rate))
                self.page(content, 409)
                return
        self.redirect(f"{return_path}?saved=1" if list_query is None else f"{return_path}&saved=1#adjust-wallet")

    def product_entry(self, store, reference):
        """The product a page or form names, with its offer and, for the shop's own stock, its stored row."""
        mine, own = own_products(store)
        product = find_product(reference, mine + read_catalog(self.database)[1])
        if product is None:
            return None
        return product, BankOrders(store).offer(product.product_id), own.get(product.product_id)

    def create_product(self, fields):
        try:
            title, amount = parse_name(fields.get("name", [""])[0]), parse_price(fields.get("price", [""])[0])
            details = parse_details(fields)
            items = parse_items(fields.get("items", [""])[0], optional=True)
        except ValueError as error:
            self.page(new_product_page(error=str(error), form=fields), 400)
            return
        sku = f"sp{token_hex(5)}"
        with closing(ShopStore(self.database)) as store:
            store.upsert_product(sku, title, amount)
            store.set_details(sku, *details)
            if items:
                store.add_stock(sku, items)
        self.redirect(f"/products/{source_ref(OWN_PREFIX + sku)}?saved=created")

    def save_featured(self, fields):
        """Add a product to the featured list, move it up or down, or take it out."""
        action, reference = fields.get("action", [""])[0], fields.get("product", [""])[0]
        back = parse_qs(fields.get("back", [""])[0])
        query = {key: back[key][:1] for key in ("view", "q") if key in back}
        with closing(ShopStore(self.database)) as store:
            orders = BankOrders(store)
            ids = orders.featured()
            current = next((product_id for product_id in ids if source_ref(product_id) == reference), None)
            if action == "add":
                mine, _ = own_products(store)
                product = find_product(reference, mine + read_catalog(self.database)[1])
                if product is None:
                    self.bot_config_page(None, "featured", error="Không tìm thấy sản phẩm.", code=404, query=query)
                    return
                if current is None:
                    price, limit, sale_price = offer_values(product, orders.offer(product.product_id))
                    orders.save_offer(product.product_id, price, limit, True, sale_price)
            elif current and action in {"up", "down", "remove"}:
                index = ids.index(current)
                if action == "remove":
                    ids.remove(current)
                elif 0 <= (other := index - 1 if action == "up" else index + 1) < len(ids):
                    ids[index], ids[other] = ids[other], ids[index]
                with store.transaction():
                    store.db.execute("UPDATE bank_offers SET featured=0 WHERE product_id=?", (current,))
                    store.db.executemany("UPDATE bank_offers SET featured=? WHERE product_id=?",
                                         [(position, product_id) for position, product_id in enumerate(ids, 1)])
            else:
                self.bot_config_page(None, "featured", error="Thao tác chưa hợp lệ.", code=400, query=query)
                return
        self.redirect("/bot-config?" + urlencode({"tab": "featured"} | {key: value[0] for key, value in query.items()}))

    def save_product(self, reference, action, fields):
        with closing(ShopStore(self.database)) as store:
            entry = self.product_entry(store, reference)
            if entry is None:
                self.page("<h1>Không tìm thấy sản phẩm</h1><p><a href='/'>Về Sản phẩm</a></p>", 404)
                return
            product, offer, row = entry
            orders = BankOrders(store)
            location = f"/products/{reference}?saved=1"
            try:
                if action == "visibility":
                    choice = fields.get("action", [""])[0]
                    if choice not in {"hide", "show"}:
                        raise ValueError("Thao tác chưa hợp lệ.")
                    if row:
                        with store.db:
                            store.db.execute("UPDATE products SET active=? WHERE sku=?", (int(choice == "show"), row["sku"]))
                    else:
                        orders.save_offer(product.product_id, sale_cost(product) or 0, 0 if choice == "hide" else None,
                                          None, offer["sale_price"] if offer else None)
                    back = fields.get("back", [""])[0]
                    location = {"product": f"/products/{reference}", "notifications": "/notifications"}.get(
                        back, "/?" + return_query(back))
                elif action == "stock" and row:
                    store.add_stock(row["sku"], parse_items(fields.get("items", [""])[0]))
                    location = f"/products/{reference}?saved=stock#stock"
                elif action == "items" and row:
                    item = fields.get("item", [""])[0]
                    with store.db:
                        store.db.execute("""
                            DELETE FROM inventory WHERE id=? AND sku=? AND NOT EXISTS(SELECT 1 FROM orders WHERE item_id=inventory.id)
                        """, (int(item) if item.isdigit() else 0, row["sku"]))
                    location = f"/products/{reference}?saved=item#stock"
                elif action == "delete" and row:
                    with store.transaction():
                        if store.db.execute("""
                            SELECT 1 FROM orders WHERE sku=? UNION ALL SELECT 1 FROM bank_orders WHERE product_id=? LIMIT 1
                        """, (row["sku"], product.product_id)).fetchone():
                            raise ValueError("Sản phẩm đã có đơn nên chỉ ẩn được, không xóa được.")
                        store.db.execute("DELETE FROM inventory WHERE sku=?", (row["sku"],))
                        store.db.execute("DELETE FROM products WHERE sku=?", (row["sku"],))
                        store.db.execute("DELETE FROM bank_offers WHERE product_id=?", (product.product_id,))
                    location = "/?saved=deleted"
                elif action is None:
                    featured = None  # chosen in Cấu hình bot › Sản phẩm nổi bật
                    if row:
                        name, price = parse_name(fields.get("name", [""])[0]), parse_price(fields.get("price", [""])[0])
                        details = parse_details(fields)
                        with store.db:
                            store.db.execute("UPDATE products SET name=?, price=? WHERE sku=?", (name, price, row["sku"]))
                        store.set_details(row["sku"], *details)
                        orders.save_offer(product.product_id, price, None, featured)
                    else:
                        cap = fields.get("limit", [""])[0].strip()
                        if cap and (not cap.isdigit() or int(cap) > 100_000):
                            raise ValueError("Giới hạn bán cần là số từ 0 đến 100.000.")
                        orders.save_offer(product.product_id, sale_cost(product) or 0, int(cap) if cap else None, featured,
                                          parse_price(fields.get("sale_price", [""])[0], optional=True))
                else:
                    raise ValueError("Thao tác chưa hợp lệ.")
            except ValueError as error:
                product, offer, row = self.product_entry(store, reference)
                self.page(product_page(product, offer, row, orders, error=str(error), rate=self.usdt_rate()), 400)
                return
        self.redirect(location)

    def change_password(self, fields):
        auth, username = self.server.auth, self.account.username
        current, new, again = (fields.get(key, [""])[0] for key in ("current", "password", "confirm"))
        error = ""
        if not 8 <= len(new) <= 256:
            error = "Mật khẩu mới cần từ 8 đến 256 ký tự."
        elif new != again:
            error = "Hai lần nhập mật khẩu mới chưa khớp."
        else:
            token, status = auth.login(username, current)
            if not token:
                error = "Thử lại sau 30 giây." if status == 429 else "Mật khẩu hiện tại chưa đúng."
            auth.logout(token)
        if error:
            self.page(settings_page(self.bot_configuration(), "account", username, error=error), 400)
            return
        self.server.tenants.update_account(username, verifier=password_hash(new))
        # The new password ends every open session, so sign this browser in again.
        token, _ = auth.login(username, new)
        auth.logout(session_from_cookie(self.headers.get("Cookie", "")))
        self.redirect("/settings?tab=account&saved=password", cookie=session_cookie(token, secure=bool(self.public_origin)))


def main():
    values = read_config()
    configured = values.get("SHOP_DATABASE", "").strip()
    database = (ROOT / Path(configured).expanduser()).resolve() if configured else None
    if database is None or not database.is_file():
        raise SystemExit("Điền đường dẫn SQLite của bot vào SHOP_DATABASE trong .env.")
    tenants = registry_from_config(values)
    try:
        auth = AdminAuth.from_config(values, tenants)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    shop_owner = values.get("SHOP_OWNER", "").strip()
    public_origin = values.get("PUBLIC_WEB_ORIGIN", "").strip()
    if public_origin and not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", public_origin):
        raise SystemExit("Địa chỉ công khai phải là URL HTTPS không có đường dẫn.")
    shop_name = values.get("SHOP_NAME", "").strip() or "GoKu Shop"
    bot_username = values.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")

    if values.get("PUBLIC_ADMIN_ORIGIN", "").strip():
        print("PUBLIC_ADMIN_ORIGIN không còn dùng: quản trị viên đăng nhập qua PUBLIC_WEB_ORIGIN.", flush=True)

    def workspace(server, auth, origin=""):
        server.auth, server.tenants, server.shop_name, server.public_origin = auth, tenants, shop_name, origin
        server.database, server.bot_username, server.shop_owner = database, bot_username, shop_owner

    with ExitStack() as stack:
        server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", PORT), Handler))
        workspace(server, auth)
        if public_origin:
            # One public site for everyone: the account decides between operator and shop workspace.
            endpoint = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", PUBLIC_PORT), Handler))
            workspace(endpoint, AdminAuth.from_config(values, tenants, public=True), public_origin)
            thread = Thread(target=endpoint.serve_forever, daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(endpoint.shutdown)
            print(f"Đăng nhập công khai · {public_origin}/", flush=True)
        print(f"Quản trị {shop_name} · {ORIGIN}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
