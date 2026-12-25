"""The operator console: web accounts, their bots and their market wallets."""

from contextlib import closing
import sqlite3

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

import re

from app.bot.navigation import BRAND_KEYS, BRANDS, product_brand, search_text
from app.services.market import SOURCE, provider_kind, unit_price
from app.services.payments.binance import ADDRESS, PAY_ID, BinanceError
from app.services.providers import PROVIDERS
from app.services.supplier import CatalogError, fetch_balance

from ..auth import USERNAME, add_user, password_hash
from ..deposit_check import check_deposit
from .common import PAGE_SIZE, REVENUE_STATES, fail, marks, parse_markup, parse_price
from .context import Workspace, operator
from .market import TRADE_STATES, TXID, deposit_json, ledger_label, withdrawal_json
from .products import Visibility

router = APIRouter()
BOT_STATES = {"starting": ("Đang khởi động", "progress"), "running": ("Đang chạy", "success"),
              "stopping": ("Đang dừng", "progress"), "stopped": ("Đã dừng", ""), "error": ("Lỗi · đang thử lại", "attention")}


class NewAccount(BaseModel):
    username: str = Field(max_length=256)
    password: str = Field(max_length=1024)


class Password(BaseModel):
    password: str = Field(max_length=1024)


class Lock(BaseModel):
    locked: bool


class Running(BaseModel):
    enabled: bool


class SourceShown(BaseModel):
    shown: bool


class FeeCharged(BaseModel):
    charged: bool


class WalletChange(BaseModel):
    action: str = Field(max_length=12)
    amount: str = Field(max_length=40)
    note: str = Field("", max_length=1000)


class DepositSettings(BaseModel):
    bep20: str = Field(max_length=100)
    binance_pay: str = Field(max_length=100)
    rate: str = Field(max_length=20)
    binance_key: str = Field("", max_length=200)
    binance_secret: str = Field("", max_length=200)
    forget_binance: bool = False


class Decision(BaseModel):
    approve: bool
    note: str = Field("", max_length=1000)


class HoldSettings(BaseModel):
    percent: str = Field(max_length=3)
    days: str = Field(max_length=3)


class Release(BaseModel):
    reference: str | None = Field(None, max_length=200)
    seller: str | None = Field(None, max_length=256)


class Trust(BaseModel):
    trusted: bool


class SourceKey(BaseModel):
    key: str = Field("", max_length=200)
    forget: bool = False


class SourcePrice(BaseModel):
    price: str = Field("", max_length=20)  # a fixed price; both empty follows the source's percentage
    markup: str = Field("", max_length=12)


class Payout(BaseModel):
    paid: bool
    txid: str = Field("", max_length=200)
    note: str = Field("", max_length=1000)


def shop_stats(database):
    """{customers, orders, revenue} read without writing; None while the shop has no data yet."""
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            customers = db.execute("SELECT count(*) FROM bot_customers").fetchone()[0]
            orders, revenue = db.execute(f"""
                SELECT count(*), coalesce(sum(amount), 0) FROM bank_orders WHERE state IN ({marks(REVENUE_STATES)})
            """, REVENUE_STATES).fetchone()
    except sqlite3.Error:
        return None
    return {"customers": customers, "orders": orders, "revenue": revenue}


def entries(work, only=None):
    """One entry per web account; the shop owner's bot is the one the system service runs."""
    site, result = work.site, []
    for username, locked, created in site.tenants.accounts():
        if only is not None and username != only:
            continue
        tenant = None if username == site.shop_owner else site.tenants.find(username)
        if username == site.shop_owner:
            database, bot, state = site.database, site.bot_username, ("Bot chính · dịch vụ máy chủ", "success")
        elif tenant:
            database, bot, state = tenant.database, tenant.username, BOT_STATES.get(tenant.status, (tenant.status, ""))
        else:
            database, bot, state = None, "", ("Chưa kết nối bot", "")
        result.append({"username": username, "locked": bool(locked), "created": created, "bot": bot,
                       "managed": tenant is not None, "enabled": bool(tenant and tenant.enabled), "state": state[0],
                       "tone": state[1], "stats": shop_stats(database) if database else None})
    return result


def entry_or_404(work, username):
    found = entries(work, username)
    if not found:
        fail(404, "Không tìm thấy tài khoản.")
    return found[0]


def check_password(password):
    if not 8 <= len(password) <= 256:
        fail(400, "Mật khẩu cần từ 8 đến 256 ký tự.")


@router.get("/users")
def users(work: Workspace = Depends(operator)):
    with work.market() as market:
        off = market.source_off()
        return [entry | {"balance": market.balance(entry["username"]), "source": entry["username"] not in off,
                         "fee": market.fee(entry["username"])}
                for entry in entries(work)]


@router.post("/users")
def create(body: NewAccount, work: Workspace = Depends(operator)):
    username = body.username.strip()
    if not USERNAME.fullmatch(username):
        fail(400, "Tên đăng nhập chỉ gồm chữ không dấu, số, dấu chấm, gạch dưới hoặc gạch ngang, tối đa 64 ký tự.")
    check_password(body.password)
    try:
        add_user(work.site.tenants, username, password_hash(body.password), work.site.auth.admin.username)
    except ValueError as error:
        fail(400, str(error))
    return {"username": username}


@router.get("/users/{username}")
def user(username: str, work: Workspace = Depends(operator)):
    entry = entry_or_404(work, username)
    with work.market() as market:
        entry["wallet"] = {"balance": market.balance(username), "history": [
            {"created": row["created"], "kind": ledger_label(row), "delta": row["delta"],
             "note": row["note"] or row["reference"]} for row in market.history(username)]}
        entry["fee"] = market.fee(username)
    return entry


@router.post("/users/{username}/password")
def reset_password(username: str, body: Password, work: Workspace = Depends(operator)):
    entry_or_404(work, username)
    check_password(body.password)
    work.site.tenants.update_account(username, verifier=password_hash(body.password))
    return {}


@router.post("/users/{username}/lock")
def lock(username: str, body: Lock, work: Workspace = Depends(operator)):
    entry_or_404(work, username)
    work.site.tenants.update_account(username, locked=body.locked)
    return {}


@router.post("/users/{username}/bot")
def run(username: str, body: Running, work: Workspace = Depends(operator)):
    if not entry_or_404(work, username)["managed"]:
        fail(400, "Bot chính chạy bằng dịch vụ trên máy chủ, hoặc người dùng chưa kết nối bot.")
    work.site.tenants.set_enabled(username, body.enabled)
    return {}


@router.post("/users/{username}/source")
def show_source(username: str, body: SourceShown, work: Workspace = Depends(operator)):
    """Show this account the source products, or keep them off its market page and out of its bots."""
    entry_or_404(work, username)
    with work.market() as market:
        market.show_source(username, body.shown)
    return {}


@router.post("/users/{username}/fee")
def charge_fee(username: str, body: FeeCharged, work: Workspace = Depends(operator)):
    """Charge this account for the web: it is closed until the fee is paid, and again each time the paid days run out."""
    entry_or_404(work, username)
    with work.market() as market:
        if body.charged and not market.fee_units():
            fail(400, "Điền địa chỉ BEP20 và tỷ giá ở Ví chợ › Cấu hình nạp trước khi thu phí.")
        market.charge_fee(username, body.charged)
    return {}


@router.post("/users/{username}/fee/paid")
def fee_paid(username: str, work: Workspace = Depends(operator)):
    """Note a fee that was paid another way, or whose transfer the check refused."""
    entry_or_404(work, username)
    with work.market() as market, market.transaction():
        market.extend_fee(username)
    return {}


@router.post("/users/{username}/wallet")
def wallet(username: str, body: WalletChange, work: Workspace = Depends(operator)):
    """Add money to a market wallet by hand (a deposit that missed its check) or take some; the account is told why."""
    entry_or_404(work, username)
    if body.action not in ("deposit", "withdrawal"):
        fail(400, "Thao tác ví chợ không hợp lệ.")
    note = body.note.strip()[:200]
    if not note:
        fail(400, "Ghi lý do để người dùng biết, ví dụ TxID của lần nạp quá hạn.")
    with work.market() as market:
        try:
            market.adjust(username, parse_price(body.amount) * (1 if body.action == "deposit" else -1), note)
        except ValueError as error:
            fail(400, str(error))
        return {"balance": market.balance(username)}


@router.get("/wallets")
def wallets(work: Workspace = Depends(operator)):
    """Deposit and withdrawal requests to handle, every account's market wallet, and where sellers send USDT."""
    with work.market() as market:
        market.release(due_only=True)
        trusted = market.trusted()
        balances = [{"username": username, "balance": market.balance(username), "held": market.held(username),
                     "trusted": username in trusted} for username, _, _ in work.site.tenants.accounts()]
        return {"settings": market.deposit_settings(), "binance_key": all(market.binance_keys()),
                "deposits": [deposit_json(row) for row in market.deposits()],
                "withdrawals": [withdrawal_json(row) for row in market.withdrawals()], "balances": balances,
                "hold": market.hold_settings(), "holds": [
                    {"reference": row["reference"], "seller": row["seller"], "amount": row["amount"] - (row["paid"] if row["state"] == "held" else 0), "release_at": row["release_at"],
                     "state": row["state"], "name": row["name"] or "", "reseller": row["reseller"] or "", "code": row["code"] or ""}
                    for row in market.holds()]}


def supplier_name(database, sku):
    """Where the goods of a market order came from: one of the admin's sources, or the seller's own stock."""
    if database != SOURCE:
        return "Kho người bán"
    kind = provider_kind(sku)
    return PROVIDERS[kind].name if kind else "Nguồn chính"


def shop_sales(work, username, codes):
    """{order code: what the customer paid} from one shop's own orders, read without writing."""
    tenant = None if username == work.site.shop_owner else work.site.tenants.find(username)
    database = work.site.database if username == work.site.shop_owner else tenant and tenant.database
    if not database:
        return {}
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            return dict(db.execute(f"SELECT code, amount FROM bank_orders WHERE code IN ({marks(codes)})", codes).fetchall())
    except sqlite3.Error:
        return {}


def source_cost(row, products):
    """(what the admin paid the source for a market order, whether that is only an estimate). Orders from before the
    cost was kept are estimated at the source's price now; (None, False) for a seller's own goods or when unknown."""
    if row["source_cost"] is not None or row["database"] != SOURCE:
        return row["source_cost"], False
    unit = unit_price(products[row["sku"]]) if row["sku"] in products else None
    return (None, False) if unit is None else (unit * row["quantity"], True)


@router.get("/wallets/trades")
def trades(work: Workspace = Depends(operator), q: str = "", state: str = "", page: int = Query(1, ge=1, le=10_000_000)):
    """Every order one account bought from another (or from the source) through the market, newest first. The accounts
    handed over stay with the shops: they are not sent here."""
    term, state = search_text(q[:100]), state if state in TRADE_STATES else ""
    with work.market() as market:
        market.db.create_function("shop_search", 1, lambda value: search_text(value or ""), deterministic=True)
        market.db.create_function("supplier_name", 2, supplier_name, deterministic=True)
        found = """
            SELECT t.code, t.name, t.quantity, t.cost, t.state, t.created, t.reseller, t.seller,
                   t.database, t.sku, t.source_cost, supplier_name(t.database, t.sku) AS supplier, coalesce(r.bot, '') AS reseller_bot, coalesce(l.bot, '') AS seller_bot
            FROM trades AS t LEFT JOIN listings AS l ON l.id = t.listing_id
            LEFT JOIN resales AS r ON r.listing_id = t.listing_id AND r.reseller = t.reseller
            WHERE (:state='' OR t.state=:state) AND (:term='' OR instr(shop_search(
                t.code || ' ' || t.name || ' ' || t.reseller || ' ' || t.seller || ' ' || coalesce(r.bot, '') || ' ' || coalesce(l.bot, '')
                || ' ' || supplier_name(t.database, t.sku)
            ), :term) > 0)
        """
        params = {"state": state, "term": term}
        rows = market.db.execute(f"{found} ORDER BY t.created DESC, t.rowid DESC LIMIT :size OFFSET :skip",
                                 params | {"size": PAGE_SIZE + 1, "skip": (page - 1) * PAGE_SIZE}).fetchall()
        totals = {row[0]: {"count": row[1], "cost": row[2]}
                  for row in market.db.execute(f"SELECT state, count(*), sum(cost) FROM ({found}) GROUP BY state", params)}
        products = market.source_products()
    shown, sales = rows[:PAGE_SIZE], {}
    for username in {row["reseller"] for row in shown}:
        codes = [row["code"] for row in shown if row["reseller"] == username]
        sales |= {(username, code): amount for code, amount in shop_sales(work, username, codes).items()}
    result = []
    for row in shown:
        paid, estimated = source_cost(row, products)
        result.append({key: row[key] for key in row.keys() if key not in {"database", "sku"}}
                      | {"state_label": TRADE_STATES[row["state"]], "source_cost": paid, "estimated": estimated,
                         "sale": sales.get((row["reseller"], row["code"]))})
    return {"rows": result,
            "more": len(rows) > PAGE_SIZE, "states": TRADE_STATES,
            "totals": {key: totals.get(key, {"count": 0, "cost": 0}) for key in TRADE_STATES}}


def source_items(market, kind=None):
    """What one source (None: the main one) has on the market, with its price there and the admin's own."""
    found, resellers = market.source_products(), {}
    for resale in market.db.execute("SELECT listing_id, reseller, bot FROM resales ORDER BY created"):
        resellers.setdefault(resale["listing_id"], []).append({"account": resale["reseller"], "bot": resale["bot"]})
    return [{"id": row["id"], "sku": row["sku"], "name": row["name"], "price": row["price"], "own_price": row["own_price"],
             "own_markup": row["own_markup"], "hidden": bool(row["hidden"]),
             # the brand the market page files it under
             "brand": row["category"] if row["category"] in BRAND_KEYS else BRANDS[product_brand(row["name"])],
             "source_price": unit_price(found[row["sku"]]) if row["sku"] in found else None,
             # an unlimited source stock is infinite, which JSON cannot carry
             "stock": min(found[row["sku"]].stock, 999_999) if row["sku"] in found else 0,
             "resellers": resellers.get(row["id"], [])}
            for row in market.listings() if row["database"] == SOURCE and provider_kind(row["sku"]) == kind]


@router.get("/wallets/source")
def source(work: Workspace = Depends(operator)):
    """The admin's source: whether a key is saved, the balance there, the last sync, and what sellers paid for its goods."""
    with work.market() as market:
        settings = market.source_settings()
        fetched, products = market.source.load()
        items, markup = source_items(market), market.markups().get(None, 0)
        earned = market.balance(settings["seller"]) if settings["seller"] else 0
    balance, error = None, ""
    if settings["key"]:
        try:
            balance = fetch_balance(settings["key"])
        except CatalogError as problem:
            error = str(problem)
    return {"key": bool(settings["key"]), "seller": settings["seller"], "synced": settings["synced"] or None,
            "fetched": fetched, "products": len(products or ()), "listed": len(items), "balance": balance, "error": error,
            "earned": earned, "markup": markup, "items": items}


@router.put("/wallets/source/{listing_id}/price")
def source_price(listing_id: int, body: SourcePrice, work: Workspace = Depends(operator)):
    """The market price shops pay for a source product; the admin keeps what it adds over the source price."""
    try:
        price, markup = parse_price(body.price, optional=True), parse_markup(body.markup, optional=True)
    except ValueError as error:
        fail(400, str(error))
    with work.market() as market:
        sold = market.set_source_price(listing_id, price, markup)
    if sold is None:
        fail(404, "Không tìm thấy sản phẩm nguồn.")
    return {"price": sold}


@router.put("/wallets/source/{listing_id}/visibility")
def source_visibility(listing_id: int, body: Visibility, work: Workspace = Depends(operator)):
    """Take a source product off the market and out of every seller's bot, or bring it back as they had it."""
    with work.market() as market:
        if not market.hide_source(listing_id, body.hidden):
            fail(404, "Không tìm thấy sản phẩm nguồn.")
    return {}


@router.put("/wallets/source")
def save_source(body: SourceKey, work: Workspace = Depends(operator)):
    """Save the source API key, never sent back to the browser, and list the source on the market at once."""
    key = body.key.strip()
    if not key and not body.forget:
        fail(400, "Dán khóa API nguồn hàng, hoặc chọn quên khóa.")
    if key and not re.fullmatch(r"[A-Za-z0-9_-]{8,200}", key):
        fail(400, "Khóa API chỉ gồm chữ, số, gạch dưới và gạch ngang.")
    with work.market() as market:
        previous = market.source_settings()
        market.configure_source(key, work.account.username)
        try:
            return {"products": market.sync_source() if key else None}
        except CatalogError as error:
            market.configure_source(previous["key"], previous["seller"] or work.account.username)
            fail(400, f"Chưa lưu: nguồn hàng chưa nhận khóa này ({error}).")


@router.post("/wallets/source/sync")
def sync_source(work: Workspace = Depends(operator)):
    with work.market() as market:
        try:
            count = market.sync_source()
        except CatalogError as error:
            fail(400, str(error))
    if count is None:
        fail(400, "Chưa có khóa API nguồn hàng.")
    return {"products": count}


@router.put("/wallets/holds")
def hold_settings(body: HoldSettings, work: Workspace = Depends(operator)):
    """How much of each market sale is kept back, and for how many days, before the seller gets it."""
    percent, days = body.percent.strip() or "0", body.days.strip() or "0"
    if not re.fullmatch(r"[0-9]{1,2}|100", percent) or not re.fullmatch(r"[0-9]{1,3}", days) or int(days) > 365:
        fail(400, "Phần trăm giữ từ 0 đến 100, số ngày từ 0 đến 365.")
    with work.market() as market:
        market.configure_holds(int(percent), int(days))
    return {}


@router.post("/wallets/holds/release")
def release(body: Release, work: Workspace = Depends(operator)):
    if not body.reference and not body.seller:
        fail(400, "Chọn khoản giữ hoặc người bán.")
    with work.market() as market:
        return {"released": market.release(body.reference, body.seller)}


@router.post("/wallets/trusted/{username}")
def trust(username: str, body: Trust, work: Workspace = Depends(operator)):
    """A trusted seller gets the whole sale at once, with nothing kept for the warranty."""
    entry_or_404(work, username)
    with work.market() as market:
        market.trust(username, body.trusted)
    return {}


@router.put("/wallets/settings")
def deposit_settings(body: DepositSettings, work: Workspace = Depends(operator)):
    bep20, pay_id, rate = body.bep20.strip(), body.binance_pay.strip(), body.rate.strip()
    if bep20 and not ADDRESS.fullmatch(bep20):
        fail(400, "Địa chỉ BEP20 cần dạng 0x và 40 ký tự hex.")
    if pay_id and not PAY_ID.fullmatch(pay_id):
        fail(400, "Binance ID chỉ gồm 4 đến 32 chữ số.")
    if not re.fullmatch(r"[1-9][0-9]{0,8}", rate):
        fail(400, "Nhập tỷ giá VND cho 1 USDT.")
    key, secret = body.binance_key.strip(), body.binance_secret.strip()
    if bool(key) != bool(secret) or not all(re.fullmatch(r"[A-Za-z0-9]{0,128}", value) for value in (key, secret)):
        fail(400, "Nhập cả API key và secret Binance (chỉ chữ và số), hoặc để trống cả hai để giữ khóa cũ.")
    with work.market() as market:
        market.configure_deposits(bep20, pay_id, int(rate))
        if key or body.forget_binance:  # blank keeps the stored key, which is never sent back to the browser
            market.configure_binance(key, secret)
    return {}


@router.get("/wallets/deposits/{deposit_id}/check")
def check(deposit_id: int, work: Workspace = Depends(operator)):
    """Look the TxID up on BNB Smart Chain or in the operator's Binance Pay history before approving."""
    with work.market() as market:
        row = market.db.execute("SELECT * FROM deposits WHERE id=?", (deposit_id,)).fetchone()
        settings, keys = market.deposit_settings(), market.binance_keys()
    if row is None:
        fail(404, "Không có yêu cầu nạp này.")
    try:
        return check_deposit(row, settings, keys)
    except BinanceError as error:
        fail(502, str(error))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        fail(502, "Chưa đọc được dữ liệu giao dịch, thử lại sau.")


@router.post("/wallets/deposits/{deposit_id}")
def settle(deposit_id: int, body: Decision, work: Workspace = Depends(operator)):
    with work.market() as market:
        try:
            market.settle_deposit(deposit_id, body.approve, body.note.strip()[:200])
        except ValueError as error:
            fail(409, str(error))
    return {}


@router.post("/wallets/withdrawals/{withdrawal_id}")
def payout(withdrawal_id: int, body: Payout, work: Workspace = Depends(operator)):
    """Mark the USDT sent, with its TxID if there is one, or reject the request and refund the wallet."""
    txid = body.txid.strip()
    with work.market() as market:
        row = market.db.execute("SELECT method FROM withdrawals WHERE id=?", (withdrawal_id,)).fetchone()
        if txid and row and not TXID[row["method"]].fullmatch(txid):
            fail(400, "TxID chưa đúng định dạng.")
        if txid and row and row["method"] == "bep20":
            txid = "0x" + txid.lower().removeprefix("0x")
        try:
            market.settle_withdrawal(withdrawal_id, body.paid, txid, body.note.strip()[:200])
        except ValueError as error:
            fail(409, str(error))
    return {}
