"""Cấu hình bot: connecting a bot, its .env settings, running it, and the featured products of its catalog menu."""

from dataclasses import replace

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.bot.navigation import BRAND_KEYS, BRANDS, brand_sort_key, listing_brands, listing_label
from app.services.payments.sepay_orders import BankOrders, shop_price
from app.services.supplier import format_stock, sale_cost, source_ref

from ..bot_config import BOT_CONFIG_TABS, CONFIG_TABS, DEFAULT_ON, BotConfigurationError
from .common import brand_label, fail, find_product, is_hidden
from .context import Workspace, shop, workspace

router = APIRouter()
SETTING_TABS = ("telegram", "sepay", "binance")
QR_BANKS = ("MBBank", "Vietcombank", "TPBank", "Techcombank", "VietinBank", "BIDV", "ACB", "VPBank", "Sacombank",
            "VIB", "MSB", "SHB", "HDBank", "OCB", "SeABank", "Agribank", "LPBank", "Eximbank", "NamABank", "KienLongBank")
ADVANCED = {"SHOP_NAME", "ADMIN_IDS", "ANNOUNCE_CHAT"}
HELP = {
    "SHOP_NAME": "Dòng tiêu đề khách thấy khi mở menu bot.",
    "ADMIN_IDS": "Cấp quyền dùng lệnh quản trị trong Telegram cho các ID này. Gửi /id trong chat với bot để xem ID của bạn.",
    "ANNOUNCE_CHAT": "Kênh dùng để gửi thông báo cửa hàng, nếu có.",
    "SUPPORT_USERNAME": "Nút Hỗ trợ mở chat Telegram của username này. Để trống sẽ ẩn nút.",
    "SEPAY_QR_BANK": "Chọn trong danh sách hoặc gõ mã ngân hàng SePay hỗ trợ. Ưu tiên MBBank vì xác nhận nhanh.",
    "SEPAY_API_TOKEN": "Chỉ lưu khi nhập mới. Để trống để giữ API key đang dùng.",
    "BINANCE_USDT_VND_RATE": "Dùng khi khách nạp USDT và để quy đổi số dư USDT ở trang Người truy cập bot.",
}
NOTES = {
    "telegram": "Token từ BotFather là trường duy nhất cần thiết để kết nối bot với Telegram.",
    "sepay": "Nhập mã ngân hàng và số tài khoản dùng để tạo QR. UUID và token dùng để đối soát giao dịch SePay.",
    "binance": "Dùng khóa có quyền đọc. Khi bật BEP20, bot lấy địa chỉ nhận từ chính tài khoản Binance đã kết nối.",
}
RUN_STATES = {"starting": "Đang khởi động", "running": "Đang nhận cập nhật Telegram", "stopping": "Đang dừng",
              "stopped": "Đã dừng", "error": "Bot gặp lỗi khi chạy. Hệ thống sẽ thử lại."}


class Token(BaseModel):
    token: str = Field(max_length=256)


class Running(BaseModel):
    enabled: bool


class Settings(BaseModel):
    values: dict[str, str | bool]


class FeaturedChange(BaseModel):
    action: str = Field(max_length=10)
    product: str = Field(max_length=40)


class FolderOrder(BaseModel):
    order: list[str] = Field(max_length=len(BRANDS))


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
    return {"connected": work.has_shop, "runtime": runtime, "tabs": BOT_CONFIG_TABS, "bot_username": work.workspace_name()[1]}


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


def configuration(work):
    config = work.bot_configuration()
    if not config.available:
        fail(409, "Chưa tìm thấy tệp .env của bot cạnh thư mục dữ liệu SQLite.")
    return config


@router.get("/bot/config/{tab}")
def settings(tab: str, work: Workspace = Depends(shop)):
    if tab not in SETTING_TABS:
        fail(404, "Không có mục cấu hình này.")
    try:
        values = configuration(work).read()
    except (OSError, UnicodeError):
        fail(500, "Không đọc được cấu hình bot.")
    label, fields = CONFIG_TABS[tab]
    rows = []
    for key, field_label, kind, limit in fields:
        value = values.get(key, "")
        if kind == "checkbox":
            value = value == "1" or (key in DEFAULT_ON and key not in values)
        rows.append({"key": key, "label": field_label, "kind": kind, "limit": limit, "help": HELP.get(key, ""),
                     "advanced": key in ADVANCED,
                     # stored credentials never go back to the browser
                     "value": "" if kind == "password" else value, "stored": kind == "password" and bool(value)})
    return {"label": label, "note": NOTES[tab], "fields": rows, "banks": QR_BANKS if tab == "sepay" else []}


@router.put("/bot/config/{tab}")
def save(tab: str, body: Settings, work: Workspace = Depends(shop)):
    if tab not in SETTING_TABS:
        fail(404, "Không có mục cấu hình này.")
    fields = {key: ["1" if value is True else "0" if value is False else value] for key, value in body.values.items()}
    try:
        configuration(work).save(tab, fields)
    except BotConfigurationError as error:
        fail(400, str(error))
    except (OSError, UnicodeError):
        fail(500, "Không lưu được cấu hình bot.")
    return {}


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
    """The featured list, the bot's catalog menu as customers see it, and the products that can be added."""
    with work.store() as store:
        orders = BankOrders(store)
        products, own, sources, _ = work.shop_products(store)
        offers, ids = orders.offers(), orders.featured()
        stock = bot_stock(products, own, orders, offers)
        order = (store.settings().get("brand_order") or "").split(",")
    by_id = {product.product_id: product for product in products}
    counts = dict((product.product_id, count) for product, count in stock)

    def brand(product):
        return brand_label(product, own.get(product.product_id) or sources.get(product.product_id))

    keys = set()
    for product, _ in stock:
        row = own.get(product.product_id) or sources.get(product.product_id)
        keys.update((BRAND_KEYS[row["category"]],) if row and row["category"] in BRAND_KEYS else listing_brands(product.name))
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
    choices = [{"ref": source_ref(product.product_id), "name": product.name, "brand": brand(product),
                "price_label": price_label(product, offers.get(product.product_id))}
               for product, _ in sorted(stock, key=lambda item: item[0].name.casefold()) if product.product_id not in ids]
    brands = sorted(keys, key=lambda key: (order.index(key) if key in order else len(order), brand_sort_key(key)))
    return {"featured": rows, "preview": {"brands": [{"key": key, "label": BRANDS[key]} for key in brands], "picks": picks},
            "choices": choices}


@router.put("/bot/folders")
def save_folders(body: FolderOrder, work: Workspace = Depends(shop)):
    """The order of the brand buttons in the bot's catalog menu; brands left out follow in the default order."""
    if any(key not in BRANDS for key in body.order):
        fail(400, "Thương hiệu không hợp lệ.")
    with work.store() as store:
        store.save_settings({"brand_order": ",".join(dict.fromkeys(body.order))})
    return {}


@router.post("/bot/featured")
def change_featured(body: FeaturedChange, work: Workspace = Depends(shop)):
    """Add a product to the featured list, move it up or down, or take it out."""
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
        elif current and body.action in {"up", "down", "remove"}:
            index = ids.index(current)
            if body.action == "remove":
                ids.remove(current)
            elif 0 <= (other := index - 1 if body.action == "up" else index + 1) < len(ids):
                ids[index], ids[other] = ids[other], ids[index]
            with store.transaction():
                store.db.execute("UPDATE bank_offers SET featured=0 WHERE product_id=?", (current,))
                store.db.executemany("UPDATE bank_offers SET featured=? WHERE product_id=?",
                                     [(position, product_id) for position, product_id in enumerate(ids, 1)])
        else:
            fail(400, "Thao tác chưa hợp lệ.")
    return {}
