"""Trang quản trị cửa hàng chạy trên chính máy của bot."""

from contextlib import closing
from datetime import datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from secrets import token_urlsafe
from urllib.parse import parse_qs, urlencode, urlsplit

from bot import DATA, Settings, Telegram
from catalog_navigation import BRANDS, product_brand, search_text
from sepay_orders import BankOrders, STATES, TOPUP_STATES, VN_TIME
from shop_store import ShopStore
from supplier import SupplierCatalog, sale_cost
from sepay import SepayError

PORT = 4194
ORIGIN = f"http://127.0.0.1:{PORT}"
FORM_TOKEN = token_urlsafe(24)
STYLES = """
:root{color-scheme:dark;font:15px system-ui,sans-serif;background:#11111a;color:#f1edf8}
*{box-sizing:border-box}body{margin:0}main{max-width:1220px;margin:auto;padding:32px 22px}
header{background:#1e1930;border-bottom:1px solid #39304c;padding:21px max(22px,calc((100vw - 1176px)/2));font-weight:750}
nav{display:flex;flex-wrap:wrap;gap:10px;margin:20px 0}a{color:#d9c8ff;text-decoration:none}
nav a{background:#28233a;border-radius:8px;padding:9px 12px}h1,h2,p{margin:0 0 13px}
h1{font-size:34px;letter-spacing:-.04em}h2{font-size:22px}
p,small{color:#bfb6cd}section{margin-bottom:22px}
.panel,.metric{background:#1b1927;border:1px solid #352d45;border-radius:12px;padding:16px}
.metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:11px}
.metric span{display:block;margin-bottom:4px;color:#bfb6cd}.metric strong{font-size:23px}
.table{overflow:auto;border:1px solid #352d45;border-radius:12px;background:#191723}
table{border-collapse:collapse;width:100%;text-align:left;min-width:650px}
td,th{padding:10px 13px;border-bottom:1px solid #332a43}
th{color:#daccf3;background:#242037;font-size:13px}tr:last-child td{border-bottom:0}
tbody tr:hover{background:#242033}td small{display:block;padding-top:3px}td code{color:#cdbbf2}
input,select,button{font:inherit;color:inherit;background:#161322;border:1px solid #514466;border-radius:8px;padding:7px 9px}
button{background:#b69cff;color:#181027;border:0;font-weight:700;cursor:pointer;white-space:nowrap}
input[type=number]{width:100px}.filters,.edit{display:flex;gap:7px;align-items:center;flex-wrap:wrap}
.filters{margin-bottom:13px}.filters input{width:min(310px,100%)}
.status{font-size:13px;white-space:nowrap}.success{color:#9fe0ba}.attention{color:#ffd0a6}
@media(max-width:640px){main{padding:21px 14px}.metrics{grid-template-columns:1fr}h1{font-size:26px}}
"""


def vnd(value):
    return f"{value:,}".replace(",", ".") + " ₫"


def status_html(text, css=""):
    return f'<span class="status {css}">{escape(text)}</span>'


def read_catalog():
    with closing(SupplierCatalog(DATA / "canboso.sqlite3")) as catalog:
        return catalog.load()


def product_table(products, orders, query, brand):
    by_id = orders.offers()
    rows = []
    for product in products:
        name = BRANDS[product_brand(product.name)]
        if (brand and name != brand) or (query and query not in search_text(product.name + " " + name)):
            continue
        offer = by_id.get(product.product_id)
        cap = offer["stock_limit"] if offer and offer["stock_limit"] is not None else ""
        edit = status_html("Chưa hỗ trợ giao tự động")
        if sale_cost(product) is not None or offer:
            edit = (f'<form method="post" class="edit" action="/products">'
                    f'<input type="hidden" name="csrf" value="{FORM_TOKEN}">'
                    f'<input type="hidden" name="product" value="{escape(product.product_id, quote=True)}">'
                    f'<input type="hidden" name="return" value="{escape(urlencode({"q":query,"brand":brand}),quote=True)}">'
                    f'<label><small>Giới hạn bán</small><input type="number" min="0" max="100000" name="limit" value="{cap}" placeholder="Theo kho"></label>'
                    '<button type="submit">Lưu</button></form>')
        rows.append(f'<tr><td><strong>{escape(product.name)}</strong><small>{escape(name)}</small></td>'
                    f'<td>{escape(product.price_label())}</td><td>{product.stock_label()}<small>'
                    f'Có thể bán {orders.remaining(product, offer)}</small></td><td>{edit}</td></tr>')
    options = "".join(f'<option{" selected" if name == brand else ""}>{escape(name)}</option>'
                      for name in sorted({BRANDS[product_brand(p.name)] for p in products}))
    return (f'<h2>Sản phẩm và tồn kho</h2><p>{len(rows)} kết quả. Giá bán tự cập nhật theo API Canboso. '
            'Để trống giới hạn bán để dùng tồn kho Canboso, hoặc nhập 0 để ẩn gói.</p>'
            f'<form class="filters"><input name="q" aria-label="Tìm sản phẩm" value="{escape(query,quote=True)}" placeholder="Tìm sản phẩm">'
            f'<select name="brand" aria-label="Thương hiệu"><option value="">Tất cả thương hiệu</option>{options}</select>'
            '<button>Lọc</button></form><div class="table"><table><thead><tr>'
            '<th>Sản phẩm</th><th>Giá nguồn</th><th>Tồn nguồn</th><th>Thiết lập bán</th></tr></thead><tbody>'
            + ("".join(rows) or '<tr><td colspan="4">Không có sản phẩm phù hợp.</td></tr>')
            + "</tbody></table></div>")


def transaction_table(orders):
    result = []
    for order in orders.history():
        timestamp = datetime.fromtimestamp(order["created"], VN_TIME).strftime("%d/%m %H:%M")
        state = STATES[order["state"]]
        style = {"fulfilled":"success", "review":"attention"}.get(order["state"], "")
        code = escape(order["code"])
        provider = escape(order["provider_code"] or "")
        result.append(f"<tr><td><code>{code}</code><small>{timestamp}</small></td>"
                      f"<td>{escape(order['title'])}<small>Số lượng {order['quantity']}</small></td><td>{vnd(order['amount'])}"
                      f"<small>{'Ví' if order['from_wallet'] else 'SePay'}</small></td>"
                      f"<td>{status_html(state, style)}<small>{provider}</small></td></tr>")
    return ("<h2>Giao dịch Telegram</h2><div class='table'><table><thead><tr>"
            "<th>Mã đơn</th><th>Sản phẩm</th><th>Số tiền</th><th>Trạng thái</th></tr></thead><tbody>"
            + ("".join(result) or "<tr><td colspan='4'>Chưa có đơn Telegram.</td></tr>") + "</tbody></table></div>")


def wallet_table(orders):
    rows = []
    for topup in orders.topups():
        date = datetime.fromtimestamp(topup["created"], VN_TIME).strftime("%d/%m %H:%M")
        style = {"credited":"success", "review":"attention"}.get(topup["state"], "")
        received = "—" if topup["received_amount"] is None else vnd(topup["received_amount"])
        rows.append(f"<tr><td><code>{escape(topup['code'])}</code><small>{date}</small></td>"
                    f"<td>{topup['buyer']}</td><td>{vnd(topup['amount'])}</td><td>{received}</td>"
                    f"<td>{status_html(TOPUP_STATES[topup['state']], style)}</td></tr>")
    return ("<h1>Nạp ví Telegram</h1><div class='table'><table><thead><tr>"
            "<th>Mã nạp</th><th>Telegram ID</th><th>Yêu cầu</th><th>Đã nhận</th><th>Trạng thái</th>"
            "</tr></thead><tbody>" + ("".join(rows) or "<tr><td colspan='5'>Chưa có yêu cầu nạp ví.</td></tr>")
            + "</tbody></table></div>")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def allowed(self):
        return self.headers.get("Host") == f"127.0.0.1:{PORT}" and self.headers.get("Sec-Fetch-Site") != "cross-site"

    def page(self, content, code=200):
        body = ("<!doctype html><html lang='vi'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<title>Quản trị Tiệm Mã Số</title><style>{STYLES}</style><body>"
                "<header>Tiệm Mã Số · Quản trị</header><main>"
                "<nav aria-label='Quản trị'><a href='/'>Sản phẩm</a><a href='/orders'>Giao dịch</a>"
                "<a href='/wallet'>Nạp ví</a><a href='/sepay'>Tiền vào SePay</a></nav>" + content + "</main></body></html>").encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():
            self.send_error(403)
            return
        target = urlsplit(self.path)
        if target.path == "/sepay":
            try:
                summary = self.server.settings.sepay.incoming() if self.server.settings.sepay.ready else "Chưa kết nối SePay."
            except SepayError as error:
                summary = str(error)
            self.page(f"<h1>Tiền vào SePay</h1><section class='panel'>{escape(summary).replace(chr(10),'<br>')}</section>")
            return
        with closing(ShopStore(self.server.database)) as store:
            orders = BankOrders(store)
            if target.path == "/orders":
                self.page("<h1>Đơn hàng Telegram</h1>" + transaction_table(orders))
                return
            if target.path == "/wallet":
                self.page(wallet_table(orders))
                return
            if target.path != "/":
                self.send_error(404)
                return
            updated, products = read_catalog()
            snapshot = datetime.fromtimestamp(updated, VN_TIME).strftime("%d/%m/%Y %H:%M") if updated else "Chưa có dữ liệu"
            query = parse_qs(target.query)
            term = search_text(query.get("q", [""])[0][:100])
            brand = query.get("brand", [""])[0][:80]
            offers = orders.offers()
            on_sale = sum(sale_cost(product) is not None and
                          orders.remaining(product, offers.get(product.product_id)) >= product.purchase_requirements.get("quantityFixed", 1)
                          for product in products)
            message = "<p class='success'>Đã lưu thiết lập sản phẩm.</p>" if query.get("saved") == ["1"] else ""
            self.page("<h1>Quản lý cửa hàng</h1>" + message + "<section class='metrics'>"
                      f"<div class='metric'><span>Gói Canboso</span><strong>{len(products)}</strong></div>"
                      f"<div class='metric'><span>Gói đang bán</span><strong>{on_sale}</strong></div>"
                      f"<div class='metric'><span>Cập nhật danh mục</span><strong>{snapshot}</strong></div></section>"
                      + product_table(products, orders, term, brand))

    def do_POST(self):
        if not self.allowed() or self.headers.get("Origin") != ORIGIN or self.path != "/products":
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 1 <= length <= 2048:
                raise ValueError
            fields = parse_qs(self.rfile.read(length).decode("utf8"), keep_blank_values=True)
            if fields.get("csrf") != [FORM_TOKEN]:
                self.send_error(403)
                return
            product_id = fields["product"][0]
            cap = fields.get("limit", [""])[0]
            cap = int(cap) if cap else None
            if cap is not None and not 0 <= cap <= 100_000:
                raise ValueError
        except (ValueError, KeyError):
            self.page("<h1>Số lượng chưa hợp lệ</h1><p><a href='/'>Về danh mục</a></p>", 400)
            return
        _, products = read_catalog()
        product = next((p for p in products if p.product_id == product_id), None)
        if product is None:
            self.page("<h1>Không tìm thấy sản phẩm</h1><p><a href='/'>Về danh mục</a></p>", 409)
            return
        with closing(ShopStore(self.server.database)) as store:
            BankOrders(store).save_offer(product_id, sale_cost(product) or 0, cap)
        query = parse_qs(fields.get("return", [""])[0])
        location = "/?" + urlencode({"saved":"1", "q":query.get("q",[""])[0], "brand":query.get("brand",[""])[0]})
        self.send_response(303)
        self.send_header("Location", location)
        self.end_headers()


if __name__ == "__main__":
    settings = Settings.load()
    identity = Telegram(settings).call("getMe")
    name = ("shop-test-" if settings.test else "shop-") + str(identity["id"]) + ".sqlite3"
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        server.database = DATA / name
        server.settings = settings
        print(f"Quản trị Tiệm Mã Số {ORIGIN}/", flush=True)
        server.serve_forever()
