"""The operator console: web accounts, their bots and their market wallets."""

from contextlib import closing
import sqlite3

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

import re

from app.services.market import LEDGER_KINDS
from app.services.payments.binance import ADDRESS, PAY_ID

from ..auth import USERNAME, add_user, password_hash
from .common import REVENUE_STATES, fail, marks, parse_price
from .context import Workspace, operator
from .market import deposit_json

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


class Decision(BaseModel):
    approve: bool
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
    """Deposit requests to check, every account's market wallet, and where sellers send USDT."""
    with work.market() as market:
        balances = [{"username": username, "balance": market.balance(username)} for username, _, _ in work.site.tenants.accounts()]
        return {"settings": market.deposit_settings(), "deposits": [deposit_json(row) for row in market.deposits()],
                "balances": balances}


@router.put("/wallets/settings")
def deposit_settings(body: DepositSettings, work: Workspace = Depends(operator)):
    bep20, pay_id, rate = body.bep20.strip(), body.binance_pay.strip(), body.rate.strip()
    if bep20 and not ADDRESS.fullmatch(bep20):
        fail(400, "Địa chỉ BEP20 cần dạng 0x và 40 ký tự hex.")
    if pay_id and not PAY_ID.fullmatch(pay_id):
        fail(400, "Binance ID chỉ gồm 4 đến 32 chữ số.")
    if not re.fullmatch(r"[1-9][0-9]{0,8}", rate):
        fail(400, "Nhập tỷ giá VND cho 1 USDT.")
    with work.market() as market:
        market.configure_deposits(bep20, pay_id, int(rate))
    return {}


@router.post("/wallets/deposits/{deposit_id}")
def settle(deposit_id: int, body: Decision, work: Workspace = Depends(operator)):
    with work.market() as market:
        try:
            market.settle_deposit(deposit_id, body.approve, body.note.strip()[:200])
        except ValueError as error:
            fail(409, str(error))
    return {}
