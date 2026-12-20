"""Sign in, sign out and the signed-in account."""

import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from ..auth import new_totp_secret, session_cookie, session_from_cookie, totp_valid
from .context import Workspace, site, workspace
from .common import fail

router = APIRouter()


class Credentials(BaseModel):
    username: str = Field(max_length=256)
    password: str = Field(max_length=1024)
    code: str = Field("", max_length=12)


class TwoStep(BaseModel):
    secret: str = Field("", max_length=64)
    code: str = Field(max_length=12)


def session_json(work):
    """What the app shell needs: the account, its shop and the sidebar badges."""
    if work.account.is_admin:
        with work.market() as market:
            waiting = market.db.execute("""
                SELECT (SELECT count(*) FROM deposits WHERE state='pending') + (SELECT count(*) FROM withdrawals WHERE state='pending')
            """).fetchone()[0]
        return {"username": work.account.username, "is_admin": True, "has_shop": False, "shop_name": "GoKu Shop",
                "bot_username": "", "attention": {"deposits": waiting}}
    name, bot = work.workspace_name()
    with work.market() as market:
        fee = market.fee(work.account.username)
    due = bool(fee and fee["due"])  # the page then only asks for the fee
    return {"username": work.account.username, "is_admin": False, "has_shop": work.has_shop, "shop_name": name,
            "bot_username": bot, "attention": {} if due else work.attention(), "fee_due": due}


@router.get("/session")
def current(work: Workspace = Depends(workspace)):
    return session_json(work)


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    current_site = site(request)
    username = body.username.strip()
    if not (1 <= len(username) <= 64 and 1 <= len(body.password) <= 256):
        fail(400, "Nhập tên đăng nhập và mật khẩu hợp lệ.")
    token, status = current_site.auth.login(username, body.password, body.code, request.headers.get("user-agent", ""))
    if not token:
        fail(status, {429: "Thử đăng nhập lại sau 30 giây.", 403: "Tài khoản đã bị khóa. Liên hệ quản trị viên.",
                      428: "Nhập mã 6 số trong ứng dụng xác thực.", 412: "Mã xác thực chưa đúng."}.get(
            status, "Tên đăng nhập hoặc mật khẩu chưa đúng."))
    current_site.auth.logout(session_from_cookie(request.headers.get("cookie", "")))
    response.headers["Set-Cookie"] = session_cookie(token, secure=bool(current_site.public_origin))
    return session_json(Workspace(current_site, current_site.auth.active(token), token))


@router.get("/security")
def security(work: Workspace = Depends(workspace)):
    """Two-step sign-in and the devices signed in to this account."""
    auth = work.site.auth
    return {"totp": bool(work.site.tenants.totp_secret(work.account.username)),
            "sessions": auth.sessions_of(work.account.username, work.token)}


@router.post("/security/totp/start")
def totp_start(work: Workspace = Depends(workspace)):
    """A new secret to add to an authenticator app; nothing changes until a code from it is confirmed."""
    secret = new_totp_secret()
    label = quote(f"GoKu Shop:{work.account.username}")
    return {"secret": secret, "uri": f"otpauth://totp/{label}?secret={secret}&issuer=GoKu%20Shop"}


@router.post("/security/totp")
def totp_enable(body: TwoStep, work: Workspace = Depends(workspace)):
    secret = body.secret.strip().upper()
    if not re.fullmatch(r"[A-Z2-7]{32}", secret) or not totp_valid(secret, body.code):
        fail(400, "Mã xác thực chưa đúng. Kiểm tra giờ trên điện thoại rồi nhập mã mới.")
    work.site.tenants.set_totp(work.account.username, secret)
    return {}


@router.delete("/security/totp")
def totp_disable(body: TwoStep, work: Workspace = Depends(workspace)):
    secret = work.site.tenants.totp_secret(work.account.username)
    if secret and not totp_valid(secret, body.code):
        fail(400, "Mã xác thực chưa đúng.")
    work.site.tenants.set_totp(work.account.username, None)
    return {}


@router.post("/security/logout-others")
def logout_others(work: Workspace = Depends(workspace)):
    return {"ended": work.site.auth.logout_others(work.account.username, work.token)}


@router.post("/logout")
def logout(request: Request, response: Response):
    current_site = site(request)
    current_site.auth.logout(session_from_cookie(request.headers.get("cookie", "")))
    response.headers["Set-Cookie"] = session_cookie("", secure=bool(current_site.public_origin))
    return {}
