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

from sepay import Sepay
from sepay_orders import BankOrders, VN_TIME, WITHDRAWAL_CODE
from shop_store import ShopStore
from supplier import sale_cost

from .. import ROOT, read_config
from ..auth import AdminAuth, session_cookie, session_from_cookie
from ..bot_config import BOT_DATABASE, BotConfiguration, BotConfigurationError, CONFIG_TABS
from ..tenants import TenantBots
from .catalog import product_table, read_catalog
from .layout import (CUSTOMER_ID, FORM_TOKEN, LOGIN_TOKEN, admin_shell, date_label, document, management_panel,
                     metric, metric_strip, page_heading)
from .orders import (ATTENTION_STATES, ORDER_CODE, ORDER_EXTRA, ORDER_JOIN, SECTIONS, order_details,
                     transactions_page, withdrawal_details)
from .revenue import revenue_page
from .sepay_page import sepay_page
from .wallet import ADJUSTMENT_REFERENCE, CUSTOMER_PATH, conversion_preview, visitor_details, visitors_page

PORT = 4194


PUBLIC_PORT = 4195


PUBLIC_ADMIN_PORT = 4196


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
        attention = 0
        if not onboarding and self.database.is_file():
            marks = ",".join("?" * len(ATTENTION_STATES))
            with closing(ShopStore(self.database)) as store:
                attention = BankOrders(store).db.execute(
                    f"SELECT count(*) FROM bank_orders WHERE state IN ({marks})", ATTENTION_STATES).fetchone()[0]
        self.send_html(admin_shell(content, active, name, username, onboarding=onboarding, attention=attention), code)

    def usdt_rate(self):
        config = self.bot_configuration()
        try:
            value = config.read().get("BINANCE_USDT_VND_RATE", "") if config.available else ""
        except (OSError, UnicodeError):
            value = ""
        return int(value) if re.fullmatch(r"[1-9][0-9]{0,8}", value) else None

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
                default_on = key == "CATALOG_BRAND_LOGOS" and key not in values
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
                self.page(visitors_page(orders, query, rate=self.usdt_rate()))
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
                rate = self.usdt_rate()
                content = (visitor_details(orders, buyer, error=error, rate=rate) if list_query is None
                           else visitors_page(orders, list_query, error=error, rate=rate))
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
