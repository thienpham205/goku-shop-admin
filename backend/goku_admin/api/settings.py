"""Settings: which messages the bot sends the shop's admins, and the account password."""

from datetime import datetime
import re

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from app.services.payments.sepay_orders import VN_TIME

from ..auth import password_hash, session_cookie
from ..bot_config import CONFIG_TABS, DEFAULT_ON, BotConfigurationError
from .common import fail
from .context import Workspace, shop

router = APIRouter()
NOTIFY_HELP = {
    "NOTIFY_ORDERS": "Thông báo đơn slot, đơn giao tay và đơn cần đối soát. Khách mua hàng giao ngay hoặc nạp ví thì không báo.",
    "NOTIFY_WARRANTY": "Thông báo yêu cầu bảo hành mới của khách.",
    "NOTIFY_SOLDOUT": "Thông báo khi kho hàng tự nhập của bạn hết hàng sau khi bán.",
}


class Switches(BaseModel):
    values: dict[str, bool]


class Sales(BaseModel):
    """Fields left out keep their saved value, so each dialog saves only its own."""
    topup_bonus_percent: str | None = Field(None, max_length=3)
    topup_bonus_min: str | None = Field(None, max_length=20)
    topup_bonus_until: str | None = Field(None, max_length=10)
    referral_percent: str | None = Field(None, max_length=3)
    referral_amount: str | None = Field(None, max_length=20)
    restock_notice: bool | None = None
    market_notice: bool | None = None


class PasswordChange(BaseModel):
    current: str = Field(max_length=1024)
    password: str = Field(max_length=1024)
    confirm: str = Field(max_length=1024)


@router.get("/settings")
def settings(work: Workspace = Depends(shop)):
    config = work.bot_configuration()
    values, error = {}, ""
    if config.available:
        try:
            values = config.read()
        except (OSError, UnicodeError):
            error = "Không đọc được cấu hình bot."
    return {"username": work.account.username, "available": config.available, "error": error, "switches": [
        {"key": key, "label": label, "help": NOTIFY_HELP[key], "on": values.get(key, "1" if key in DEFAULT_ON else "") == "1"}
        for key, label, _, _ in CONFIG_TABS["notifications"][1]]}


@router.put("/settings/notifications")
def save(body: Switches, work: Workspace = Depends(shop)):
    try:
        work.bot_configuration().save("notifications", {key: ["1" if on else "0"] for key, on in body.values.items()})
    except BotConfigurationError as error:
        fail(400, str(error))
    except (OSError, UnicodeError):
        fail(500, "Không lưu được cấu hình bot.")
    return {}


@router.get("/settings/sales")
def sales(work: Workspace = Depends(shop)):
    """Wallet top-up promotion, referral reward, new-stock alerts and the customers who invited the most."""
    with work.store() as store:
        values = store.settings()
        referrers = store.db.execute("""
            SELECT r.user_id AS buyer, r.display_name, r.username, count(c.user_id) AS invited,
                   (SELECT coalesce(sum(delta), 0) FROM wallet_ledger WHERE buyer=r.user_id AND kind='bonus' AND reference GLOB 'REF-*')
                   AS earned
            FROM bot_customers AS c JOIN bot_customers AS r ON r.user_id=c.referrer
            GROUP BY r.user_id ORDER BY invited DESC, earned DESC LIMIT 50
        """).fetchall()
    until = int(values.get("topup_bonus_until") or 0)
    return {"topup_bonus_percent": values.get("topup_bonus_percent", ""), "topup_bonus_min": values.get("topup_bonus_min", ""),
            "topup_bonus_until": datetime.fromtimestamp(until, VN_TIME).strftime("%Y-%m-%d") if until else "",
            "referral_percent": values.get("referral_percent", ""), "referral_amount": values.get("referral_amount", ""),
            "restock_notice": values.get("restock_notice") == "1", "market_notice": values.get("market_notice") == "1",
            "bot_username": work.workspace_name()[1], "referrers": [
                {"buyer": row["buyer"], "name": row["display_name"], "username": row["username"], "invited": row["invited"],
                 "earned": row["earned"]} for row in referrers]}


@router.put("/settings/sales")
def save_sales(body: Sales, work: Workspace = Depends(shop)):
    changes = {}
    for key in ("topup_bonus_percent", "referral_percent"):
        if (value := getattr(body, key)) is not None:
            value = value.strip() or "0"
            if not re.fullmatch(r"[0-9]{1,2}|100", value):
                fail(400, "Phần trăm cần là số nguyên từ 0 đến 100.")
            changes[key] = int(value)
    for key in ("topup_bonus_min", "referral_amount"):
        if (value := getattr(body, key)) is not None:
            value = value.strip().replace(".", "") or "0"
            if not re.fullmatch(r"[0-9]{1,10}", value):
                fail(400, "Số tiền cần là số VND.")
            changes[key] = int(value)
    if body.topup_bonus_until is not None:
        changes["topup_bonus_until"] = 0
        if body.topup_bonus_until.strip():
            try:
                day = datetime.strptime(body.topup_bonus_until.strip(), "%Y-%m-%d").replace(tzinfo=VN_TIME)
            except ValueError:
                fail(400, "Ngày hết hạn khuyến mãi chưa đúng.")
            changes["topup_bonus_until"] = int(day.timestamp()) + 86_399  # through the end of that day
    for key in ("restock_notice", "market_notice"):
        if (value := getattr(body, key)) is not None:
            changes[key] = int(value)
    with work.store() as store:
        store.save_settings(changes)
    return {}


@router.post("/settings/password")
def change_password(body: PasswordChange, response: Response, work: Workspace = Depends(shop)):
    auth, username = work.site.auth, work.account.username
    if not 8 <= len(body.password) <= 256:
        fail(400, "Mật khẩu mới cần từ 8 đến 256 ký tự.")
    if body.password != body.confirm:
        fail(400, "Hai lần nhập mật khẩu mới chưa khớp.")
    token, status = auth.login(username, body.current, two_step=False)
    auth.logout(token)
    if not token:
        fail(429 if status == 429 else 400, "Thử lại sau 30 giây." if status == 429 else "Mật khẩu hiện tại chưa đúng.")
    work.site.tenants.update_account(username, verifier=password_hash(body.password))
    # The new password ends every open session, so sign this browser in again.
    token, _ = auth.login(username, body.password, two_step=False)
    auth.logout(work.token)
    response.headers["Set-Cookie"] = session_cookie(token, secure=bool(work.site.public_origin))
    return {}
