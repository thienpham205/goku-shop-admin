"""The operator console: web accounts, their bots and their market wallets."""

from contextlib import closing
import sqlite3

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

import re

from app.services.market import LEDGER_KINDS, SOURCE
from app.services.payments.binance import ADDRESS, PAY_ID, BinanceError
from app.services.supplier import CatalogError, fetch_balance

from ..auth import USERNAME, add_user, password_hash
from ..deposit_check import check_deposit
from .common import REVENUE_STATES, fail, marks, parse_price
from .context import Workspace, operator
from .market import TXID, deposit_json, withdrawal_json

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
    return entries(work)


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
            {"created": row["created"], "kind": LEDGER_KINDS[row["kind"]], "delta": row["delta"], "note": row["note"]}
            for row in market.history(username, 30)]}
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


@router.post("/users/{username}/wallet")
def wallet(username: str, body: WalletChange, work: Workspace = Depends(operator)):
    """Record money the operator paid out of the account's market wallet; money comes in only as approved USDT deposits."""
    entry_or_404(work, username)
    if body.action != "withdrawal":
        fail(400, "Ví chợ chỉ nhận tiền nạp qua BEP20 hoặc Binance ID ở trang Ví chợ.")
    with work.market() as market:
        try:
            market.adjust(username, -parse_price(body.amount), body.note.strip()[:200])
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
                    {"reference": row["reference"], "seller": row["seller"], "amount": row["amount"], "release_at": row["release_at"],
                     "state": row["state"], "name": row["name"] or "", "reseller": row["reseller"] or "", "code": row["code"] or ""}
                    for row in market.holds()]}


@router.get("/wallets/source")
def source(work: Workspace = Depends(operator)):
    """The admin's source: whether a key is saved, the balance there, the last sync, and what sellers paid for its goods."""
    with work.market() as market:
        settings = market.source_settings()
        fetched, products = market.source.load()
        listed = market.db.execute("SELECT count(*) FROM listings WHERE database=?", (SOURCE,)).fetchone()[0]
        earned = market.balance(settings["seller"]) if settings["seller"] else 0
    balance, error = None, ""
    if settings["key"]:
        try:
            balance = fetch_balance(settings["key"])
        except CatalogError as problem:
            error = str(problem)
    return {"key": bool(settings["key"]), "seller": settings["seller"], "synced": settings["synced"] or None,
            "fetched": fetched, "products": len(products or ()), "listed": listed, "balance": balance, "error": error,
            "earned": earned}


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
