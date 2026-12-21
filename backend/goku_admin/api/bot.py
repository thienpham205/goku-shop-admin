"""Cấu hình bot: connecting a bot, its .env settings, running it, and the featured products of its catalog menu."""

import json
from dataclasses import replace

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.bot.navigation import (
    BRAND_KEYS, BRANDS, CUSTOM_FOLDER, MAX_FOLDER_ROW, brand_sort_key, folder_design, folder_look, listing_brands, listing_label,
)
from app.services.payments.sepay import SepayError
from app.services.payments.sepay_orders import QR_TEMPLATES, BankOrders, fetch_qr_image, qr_details, shop_price
from app.services.supplier import format_stock, sale_cost, source_ref

from ..bot_config import BOT_CONFIG_TABS, CONFIG_TABS, DEFAULT_ON, GLOBAL, BotConfiguration, BotConfigurationError
from .common import brand_label, fail, find_product, is_hidden
from .context import Workspace, shop, workspace
from .webhooks import PROVIDERS, endpoint

router = APIRouter()
SETTING_TABS = ("telegram", "binance")
QR_BANKS = ("MBBank", "Vietcombank", "TPBank", "Techcombank", "VietinBank", "BIDV", "ACB", "VPBank", "Sacombank",
            "VIB", "MSB", "SHB", "HDBank", "OCB", "SeABank", "Agribank", "LPBank", "Eximbank", "NamABank", "KienLongBank")
ADVANCED = {"SHOP_NAME", "ANNOUNCE_CHAT", "CATALOG_BRAND_LOGOS", "SEPAY_QR_PREFIX"}
JOIN_HELP = ("Nếu điền, khách phải tham gia mới dùng được bot; để trống thì bot dùng như bình thường. Thêm bot làm quản trị viên ở đó "
             "trước khi lưu. Link mời kín (t.me/+…) cần thêm ID ở phía sau, cách một dấu cách: admin thêm bot vào thì bot nhắn ID cho admin đó.")
HELP = {
    "JOIN_GROUP": JOIN_HELP,
    "GLOBAL_JOIN_GROUP": JOIN_HELP,
    "SHOP_NAME": "Dòng tiêu đề khách thấy khi mở menu bot.",
    "ADMIN_IDS": "@username hoặc Telegram ID của admin, cách nhau bằng dấu phẩy: nhận thông báo đơn hàng và dùng được lệnh quản trị. "
                 "Admin ghi bằng @username cần nhắn bot một lần để bot biết ID. "
                 "Nút Hỗ trợ của bot hiện @username đầu tiên ở ô này.",
    "ANNOUNCE_CHAT": "Kênh dùng để gửi thông báo cửa hàng, nếu có.",
    "SEPAY_QR_BANK": "Ưu tiên MBBank vì tốc độ nhanh.",
    "MARKET_BEP20_ADDRESS": "Địa chỉ ví USDT (BEP20) để nạp/rút ví chợ. Nạp ví chợ bắt buộc sử dụng USDT BEP20. "
                            "Khi rút ví chợ, tiền sẽ được chuyển về địa chỉ này.",
    "SEPAY_API_TOKEN": "Chuỗi bí mật bạn tự đặt ở phần chứng thực API Key khi tạo webhook SePay.",
    "PAYMENT_PROVIDER": "Bot xác nhận chuyển khoản qua SePay hoặc Pay2S. Chỉ lưu API key của loại đang chọn.",
    "PAY2S_TOKEN": "Token của webhook tạo trên Pay2S (chọn Tiền vào).",
    "GLOBAL_BOT_TOKEN": "Token phải của chính bot Global này (ví dụ sau khi /revoke).",
    "GLOBAL_BOT_WELCOME": "Khách thấy khi bấm Start ở bot Global. Để trống để dùng lời chào của bot Tele.",
    "GLOBAL_ADMIN_IDS": "@username hoặc Telegram ID nhận thông báo đơn của bot Global, cách nhau bằng dấu phẩy. Để trống để dùng Admin Telegram của bot Tele. Nút Hỗ trợ của bot Global hiện admin đầu tiên ở ô này.",
    "BINANCE_API_KEY": "Chỉ cần quyền Enable reading. Không bật quyền rút tiền.",
    "BINANCE_PAY_ID": "Để trống thì bot lấy Binance ID từ chính khóa API.",
    "BINANCE_TRC20_ENABLED": "Địa chỉ nhận BEP20 và TRC20 được lấy tự động từ tài khoản Binance của khóa API, không cần gõ tay.",
    "BINANCE_USDT_VND_RATE": "Bot Global đổi giá VND sang USDT theo tỷ giá này (làm tròn lên) khi sản phẩm chưa có giá USDT riêng, "
                             "và quy đổi doanh thu USDT về VND.",
}
NOTES = {
    "telegram": "Điền thông tin bot và tài khoản ngân hàng của bạn.",
    "binance": "Điền thông tin và API Binance cho bot Global. Lời chào và admin ở đây chỉ dùng cho bot Global: "
               "để trống thì bot Global dùng của bot Tele.",
}
RUN_STATES = {"starting": "Đang khởi động", "running": "Đang nhận cập nhật Telegram", "stopping": "Đang dừng",
              "stopped": "Đã dừng", "error": "Bot gặp lỗi khi chạy. Hệ thống sẽ thử lại."}


class Token(BaseModel):
    token: str = Field(max_length=256)


class Running(BaseModel):
    enabled: bool


class Settings(BaseModel):
    values: dict[str, str | bool]


class QrLook(BaseModel):
    template: str = Field("compact", max_length=10)
    show_account: bool = False
    note: str = Field("", max_length=300)  # a photo caption holds 1024 characters, the payment lines included


class FeaturedChange(BaseModel):
    action: str = Field(max_length=10)
    product: str = Field(max_length=40)
    position: int = Field(default=0, ge=0, le=10_000)  # action "move": the place to drag it to, from 1


@router.get("/bot")
def bot(work: Workspace = Depends(workspace)):
    """Whether the account has a bot yet, and the run state of a bot the tenant worker runs."""
    if work.account.is_admin:
        fail(404, "Không tìm thấy trang.")
    tenant = work.tenant
    runtime = None
    if tenant is not None:
        runtime = {"username": tenant.username, "enabled": tenant.enabled,
                   "status": RUN_STATES.get(tenant.status, "Đang khởi động")}
    second = work.site.tenants.global_bot(work.account.username) if work.has_shop else None
    world = second and {"username": second.username, "enabled": second.enabled,
                        "status": RUN_STATES.get(second.status, "Đang khởi động")}
    return {"connected": work.has_shop, "runtime": runtime, "tabs": BOT_CONFIG_TABS, "bot_username": work.workspace_name()[1],
            "global": world, "usdt_rate": work.usdt_rate() if work.has_shop else 0}


@router.post("/bot/connect")
def connect(body: Token, work: Workspace = Depends(workspace)):
    if work.account.is_admin or work.has_shop:
        fail(400, "Tài khoản này đã có bot.")
    try:
        work.site.tenants.attach(work.account.username, body.token.strip())
    except BotConfigurationError as error:
        fail(400, str(error))
    except OSError:
        fail(500, "Không tạo được thư mục bot. Hãy thử lại.")
    return {}


@router.post("/bot/runtime")
def runtime(body: Running, work: Workspace = Depends(shop)):
    if work.tenant is None:
        fail(400, "Bot chính chạy bằng dịch vụ trên máy chủ.")
    work.site.tenants.set_enabled(work.account.username, body.enabled)
    return {}


@router.post("/bot/global/connect")
def connect_global(body: Token, work: Workspace = Depends(shop)):
    """A second bot for the same shop that sells in USDT; it reads this bot's settings and sells from its stock."""
    config = configuration(work)
    try:
        work.site.tenants.attach_global(work.account.username, body.token.strip(), config.path, work.database)
    except BotConfigurationError as error:
        fail(400, str(error))
    except OSError:
        fail(500, "Không tạo được thư mục bot. Hãy thử lại.")
    return {}


@router.post("/bot/global/runtime")
def global_runtime(body: Running, work: Workspace = Depends(shop)):
    if work.site.tenants.global_bot(work.account.username) is None:
        fail(400, "Cửa hàng chưa có bot Global.")
    work.site.tenants.set_global_enabled(work.account.username, body.enabled)
    return {}


def global_configuration(work):
    """The Global bot's own .env (token, region and the settings it overrides), or None without a Global bot."""
    second = work.site.tenants.global_bot(work.account.username) if work.site.tenants else None
    config = second and BotConfiguration(second.directory / "data" / f"shop-{second.bot_id}.sqlite3", managed=True)
    return config if config and config.available else None


def configuration(work):
    config = work.bot_configuration()
    if not config.available:
        fail(409, "Chưa tìm thấy tệp .env của bot cạnh thư mục dữ liệu SQLite.")
    return config


@router.get("/bot/config/{tab}")
def settings(tab: str, work: Workspace = Depends(shop)):
    if tab not in SETTING_TABS:
        fail(404, "Không có mục cấu hình này.")
    second = global_configuration(work) if tab == "binance" else None
    try:
        values = configuration(work).read()
        if second:
            values |= {GLOBAL + key: value for key, value in second.read().items()}
    except (OSError, UnicodeError):
        fail(500, "Không đọc được cấu hình bot.")
    label, fields = CONFIG_TABS[tab]
    rows = []
    for key, field_label, kind, limit in fields:
        if key.startswith(GLOBAL) and not second:
            continue  # the Global bot's own settings appear once it is connected
        value = values.get(key, "")
        if kind == "checkbox":
            value = value == "1" or (key in DEFAULT_ON and key not in values)
        rows.append({"key": key, "label": field_label, "kind": kind, "limit": limit, "help": HELP.get(key, ""),
                     "advanced": key in ADVANCED,
                     # saved keys come back to the shop's own form, masked until it shows them
                     "value": value, "stored": kind == "password" and bool(value)})
    return {"label": label, "note": NOTES[tab], "fields": rows, "banks": QR_BANKS if tab == "telegram" else [],
            "endpoints": {provider: endpoint(work, provider) for provider in PROVIDERS}}


@router.put("/bot/config/{tab}")
def save(tab: str, body: Settings, work: Workspace = Depends(shop)):
    if tab not in SETTING_TABS:
        fail(404, "Không có mục cấu hình này.")
    fields = {key: ["1" if value is True else "0" if value is False else value] for key, value in body.values.items()}
    try:
        configuration(work).save(tab, fields, global_configuration(work) if tab == "binance" else None)
    except BotConfigurationError as error:
        fail(400, str(error))
    except (OSError, UnicodeError):
        fail(500, "Không lưu được cấu hình bot.")
    return {}


@router.get("/bot/qr")
def qr_look(work: Workspace = Depends(shop)):
    """Tùy chỉnh QR: how the payment QR the bot sends looks, and the lines under it."""
    with work.store() as store:
        values = store.settings()
    return {"template": values.get("qr_template") or "compact", "templates": QR_TEMPLATES,
            "show_account": values.get("qr_show_account") == "1", "note": values.get("qr_note", ""),
            "bank": work.bot_value("SEPAY_QR_BANK"), "account": work.bot_value("SEPAY_QR_ACCOUNT"),
            "prefix": work.bot_value("SEPAY_QR_PREFIX")}


@router.put("/bot/qr")
def save_qr_look(body: QrLook, work: Workspace = Depends(shop)):
    if body.template not in QR_TEMPLATES:
        fail(400, "Kiểu QR chưa hợp lệ.")
    with work.store() as store:
        store.save_settings({"qr_template": body.template, "qr_show_account": "1" if body.show_account else "0",
                             "qr_note": body.note.strip()})
    return {}


@router.get("/bot/qr/preview")
def qr_preview(work: Workspace = Depends(shop), template: str = "compact"):
    """The QR of a sample 100.000đ order, as the bot would send it."""
    bank, account = work.bot_value("SEPAY_QR_BANK"), work.bot_value("SEPAY_QR_ACCOUNT")
    if not bank or not account:
        fail(409, "Nhập ngân hàng và số tài khoản ở Cấu hình bot Tele trước.")
    url, _ = qr_details(account, bank, work.bot_value("SEPAY_QR_PREFIX"), {"code": "TMSDEMO", "amount": 100_000}, template)
    try:
        return Response(fetch_qr_image(url), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})
    except SepayError:
        fail(502, "Chưa tải được ảnh QR mẫu, hãy thử lại.")


@router.get("/bot/verify")
def verify(work: Workspace = Depends(shop)):
    config = configuration(work)
    try:
        username, webhook = config.verify(config.read())
    except BotConfigurationError as error:
        fail(400, str(error))
    except (OSError, UnicodeError):
        fail(500, "Không đọc được cấu hình bot.")
    return {"username": username, "webhook": webhook}


def bot_stock(products, own, orders, offers):
    """What the bot lists, as it counts it: (product, units left) for each product it still sells."""
    available = []
    for product in products:
        row = own.get(product.product_id)
        if row and not row["active"]:
            continue
        offer = offers.get(product.product_id)
        count = product.stock
        if count > 0 and (offer or row):
            count = orders.remaining(product, offer)
        if count >= product.purchase_requirements.get("quantityFixed", 1):
            available.append((product, count))
    return available


def price_label(product, offer):
    """The unit price as the bot's buttons show it."""
    custom = offer["sale_price"] if offer and shop_price(product, offer) is not None else None
    return replace(product, amount=str(custom)).compact_price() if custom else product.compact_price()


@router.get("/bot/featured")
def featured(work: Workspace = Depends(shop)):
    """The featured list and the featured buttons as the bot shows them under its folders."""
    with work.store() as store:
        orders = BankOrders(store)
        products, own, sources, _ = work.shop_products(store)
        offers, ids = orders.offers(), orders.featured()
        stock = bot_stock(products, own, orders, offers)
    by_id = {product.product_id: product for product in products}
    counts = dict((product.product_id, count) for product, count in stock)

    def brand(product):
        return brand_label(product, own.get(product.product_id) or sources.get(product.product_id))

    rows = []
    for product_id in ids:
        product = by_id.get(product_id)
        if product_id in counts:
            status = ""
        elif product and is_hidden(product, offers.get(product_id), own):
            status = "Đang ẩn"
        else:
            status = "Hết hàng" if product else "Không còn bán"
        rows.append({"ref": source_ref(product_id), "name": product.name if product else "Gói không còn trong nguồn hàng",
                     "brand": brand(product) if product else "", "status": status})
    picks = [{"brand": brand(product), "text": f"{listing_label(product.name)} | {price_label(product, offers.get(product.product_id))}"
              f" | 📦 {format_stock(counts[product.product_id])}"}
             for product in (by_id[product_id] for product_id in ids if product_id in by_id) if product.product_id in counts]
    return {"featured": rows, "preview": {"picks": picks}}


def natural_folders(product, own, sources):
    """The folders the bot files a product under by itself: the chosen category, else brands guessed from its name."""
    row = own.get(product.product_id) or sources.get(product.product_id)
    return (BRAND_KEYS[row["category"]],) if row and row["category"] in BRAND_KEYS else listing_brands(product.name)


@router.get("/bot/folders")
def folders(work: Workspace = Depends(shop)):
    """The catalog menu as the bot lays it out, the folders a product can go to, and where each product sits."""
    with work.store() as store:
        orders = BankOrders(store)
        products, own, sources, _ = work.shop_products(store)
        stock = bot_stock(products, own, orders, orders.offers())
        settings = store.settings()
        featured = set(orders.featured())
    rows, names, assign = folder_design(settings)
    icons, inside = folder_look(settings)
    order = (settings.get("brand_order") or "").split(",")
    welcome = work.bot_value("BOT_WELCOME")

    def title(key):
        return names.get(key) or BRANDS.get(key, key)

    items, counts = [], {}
    for product, _ in sorted(stock, key=lambda entry: entry[0].name.casefold()):
        natural = natural_folders(product, own, sources)
        placed = (assign[product.product_id],) if product.product_id in assign else natural
        for key in placed:
            counts[key] = counts.get(key, 0) + 1
        items.append({"ref": source_ref(product.product_id), "name": product.name, "brand": BRANDS[natural[0]],
                      "folder": placed[0], "moved": product.product_id in assign, "featured": product.product_id in featured})
    # Folders the shop made stay on the menu while empty, so products can be moved in; the bot shows only filled ones.
    present = set(counts) | {key for key in names if CUSTOM_FOLDER.fullmatch(key)}
    designed = [[key for key in row if key in present] for row in rows]
    placed_keys = {key for row in designed for key in row}
    rest = sorted(present - placed_keys, key=lambda key: (order.index(key) if key in order else len(order), brand_sort_key(key)))
    layout = [row for row in designed if row] + [rest[index:index + 3] for index in range(0, len(rest), 3)]
    choices = sorted({key for key in BRANDS} | {key for key in names if CUSTOM_FOLDER.fullmatch(key)}, key=lambda key: title(key).casefold())
    return {"welcome": welcome, "max_row": MAX_FOLDER_ROW, "names": names,
            "rows": [[{"key": key, "label": title(key), "brand": BRANDS.get(icons.get(key, key), ""), "icon": icons.get(key, ""),
                       "count": counts.get(key, 0), "custom": bool(CUSTOM_FOLDER.fullmatch(key))} for key in row] for row in layout],
            "folders": [{"key": key, "label": title(key)} for key in choices], "products": items,
            "brands": sorted(({"key": key, "label": label} for key, label in BRANDS.items()), key=lambda brand: brand["label"].casefold()),
            "icons": icons, "order": {key: [source_ref(product) for product in ids] for key, ids in inside.items()}}


class FolderDesign(BaseModel):
    rows: list[list[str]] = Field(max_length=200)
    names: dict[str, str]
    icons: dict[str, str] = {}  # folder -> the brand whose animated icon it shows


@router.put("/bot/folders")
def save_folders(body: FolderDesign, work: Workspace = Depends(shop)):
    """The menu rows and the folder names; a folder of the shop's own exists while it has a name."""
    names = {key: name.strip() for key, name in body.names.items()}
    if (len(names) > 300 or any(not (key in BRANDS or CUSTOM_FOLDER.fullmatch(key)) or len(name) > 40 for key, name in names.items())
            or any(len(row) > MAX_FOLDER_ROW for row in body.rows)
            or any(key not in BRANDS and not names.get(key) for row in body.rows for key in row)
            or any(brand not in BRANDS or not (key in BRANDS or names.get(key)) for key, brand in body.icons.items())):
        fail(400, f"Folder chưa hợp lệ: tên tối đa 40 ký tự, mỗi hàng tối đa {MAX_FOLDER_ROW} folder.")
    with work.store() as store:
        assign = folder_design(store.settings())[2]
        inside = folder_look(store.settings())[1]
        # A product left in a folder that was removed goes back to its own brand.
        kept = lambda key: key in BRANDS or names.get(key)
        assign = {product: key for product, key in assign.items() if kept(key)}
        store.save_settings({"folder_rows": json.dumps([row for row in body.rows if row]),
                             "folder_names": json.dumps({key: name for key, name in names.items() if name}, ensure_ascii=False),
                             "folder_assign": json.dumps(assign),
                             "folder_icons": json.dumps({key: brand for key, brand in body.icons.items() if brand != key}),
                             "folder_order": json.dumps({key: ids for key, ids in inside.items() if kept(key)})})
    return {}


class FolderMove(BaseModel):
    product: str = Field(max_length=200)
    folder: str = Field(max_length=40)


@router.post("/bot/folders/assign")
def move_to_folder(body: FolderMove, work: Workspace = Depends(shop)):
    """Move a product to another folder; an empty folder sends it back to the one the bot picks by itself."""
    with work.store() as store:
        product = find_product(body.product, work.shop_products(store)[0])
        if product is None:
            fail(404, "Không tìm thấy sản phẩm.")
        _, names, assign = folder_design(store.settings())
        if body.folder and body.folder not in BRANDS and body.folder not in names:
            fail(400, "Folder không tồn tại.")
        assign.pop(product.product_id, None)
        if body.folder:
            assign[product.product_id] = body.folder
        store.save_settings({"folder_assign": json.dumps(assign)})
    return {}


class FolderOrder(BaseModel):
    folder: str = Field(max_length=40)
    products: list[str] = Field(max_length=500)


@router.post("/bot/folders/order")
def order_folder(body: FolderOrder, work: Workspace = Depends(shop)):
    """The order of the products inside a folder, as the shop dragged them."""
    with work.store() as store:
        _, names, _ = folder_design(store.settings())
        if body.folder not in BRANDS and body.folder not in names:
            fail(400, "Folder không tồn tại.")
        products = work.shop_products(store)[0]
        ids = [found.product_id for ref in body.products if (found := find_product(ref, products))]
        if len(ids) != len(body.products):
            fail(404, "Không tìm thấy sản phẩm.")
        inside = folder_look(store.settings())[1] | {body.folder: ids}
        store.save_settings({"folder_order": json.dumps(inside)})
    return {}


@router.post("/bot/folders/reset")
def reset_folders(work: Workspace = Depends(shop)):
    """Back to the menu the bot builds by itself: folders by brand icon, in the usual order."""
    with work.store() as store:
        store.save_settings({"folder_rows": "", "folder_names": "", "folder_assign": "", "brand_order": "", "folder_icons": "",
                             "folder_order": ""})
    return {}


@router.post("/bot/featured")
def change_featured(body: FeaturedChange, work: Workspace = Depends(shop)):
    """Add a product to the featured list, move it up, down or to a position (dragged there), or take it out."""
    with work.store() as store:
        orders = BankOrders(store)
        ids = orders.featured()
        current = next((product_id for product_id in ids if source_ref(product_id) == body.product), None)
        if body.action == "add":
            product = find_product(body.product, work.shop_products(store)[0])
            if product is None:
                fail(404, "Không tìm thấy sản phẩm.")
            if current is None:
                offer = orders.offer(product.product_id)
                price, limit, sale_price = ((offer["price"], offer["stock_limit"], offer["sale_price"]) if offer
                                            else (sale_cost(product) or 0, None, None))
                orders.save_offer(product.product_id, price, limit, True, sale_price)
        elif current and body.action in {"up", "down", "move", "remove"}:
            index = ids.index(current)
            if body.action in {"remove", "move"}:
                ids.remove(current)
            if body.action == "move":
                ids.insert(max(body.position, 1) - 1, current)
            elif body.action in {"up", "down"} and 0 <= (other := index - 1 if body.action == "up" else index + 1) < len(ids):
                ids[index], ids[other] = ids[other], ids[index]
            with store.transaction():
                store.db.execute("UPDATE bank_offers SET featured=0 WHERE product_id=?", (current,))
                store.db.executemany("UPDATE bank_offers SET featured=? WHERE product_id=?",
                                     [(position, product_id) for position, product_id in enumerate(ids, 1)])
        else:
            fail(400, "Thao tác chưa hợp lệ.")
    return {}
