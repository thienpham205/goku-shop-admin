"""Settings: which messages the bot sends the shop's admins, and the account password."""

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from ..auth import password_hash, session_cookie
from ..bot_config import CONFIG_TABS, DEFAULT_ON, BotConfigurationError
from .common import fail
from .context import Workspace, shop

router = APIRouter()
NOTIFY_HELP = {
    "NOTIFY_ORDERS": "Thông báo đơn hàng thanh toán thành công, đơn cần đối soát và khách nạp ví.",
    "NOTIFY_WARRANTY": "Thông báo yêu cầu bảo hành mới của khách.",
    "NOTIFY_SOLDOUT": "Thông báo khi kho hàng tự nhập của bạn hết hàng sau khi bán.",
}


class Switches(BaseModel):
    values: dict[str, bool]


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


@router.post("/settings/password")
def change_password(body: PasswordChange, response: Response, work: Workspace = Depends(shop)):
    auth, username = work.site.auth, work.account.username
    if not 8 <= len(body.password) <= 256:
        fail(400, "Mật khẩu mới cần từ 8 đến 256 ký tự.")
    if body.password != body.confirm:
        fail(400, "Hai lần nhập mật khẩu mới chưa khớp.")
    token, status = auth.login(username, body.current)
    auth.logout(token)
    if not token:
        fail(429 if status == 429 else 400, "Thử lại sau 30 giây." if status == 429 else "Mật khẩu hiện tại chưa đúng.")
    work.site.tenants.update_account(username, verifier=password_hash(body.password))
    # The new password ends every open session, so sign this browser in again.
    token, _ = auth.login(username, body.password)
    auth.logout(work.token)
    response.headers["Set-Cookie"] = session_cookie(token, secure=bool(work.site.public_origin))
    return {}
