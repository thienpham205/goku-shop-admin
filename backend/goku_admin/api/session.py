"""Sign in, sign out and the signed-in account."""

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from ..auth import session_cookie, session_from_cookie
from .context import Workspace, site, workspace
from .common import fail

router = APIRouter()


class Credentials(BaseModel):
    username: str = Field(max_length=256)
    password: str = Field(max_length=1024)


def session_json(work):
    """What the app shell needs: the account, its shop and the sidebar badges."""
    if work.account.is_admin:
        with work.market() as market:
            waiting = market.db.execute("SELECT count(*) FROM deposits WHERE state='pending'").fetchone()[0]
        return {"username": work.account.username, "is_admin": True, "has_shop": False, "shop_name": "GoKu Shop",
                "bot_username": "", "attention": {"deposits": waiting}}
    name, bot = work.workspace_name()
    return {"username": work.account.username, "is_admin": False, "has_shop": work.has_shop, "shop_name": name,
            "bot_username": bot, "attention": work.attention()}


@router.get("/session")
def current(work: Workspace = Depends(workspace)):
    return session_json(work)


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    current_site = site(request)
    username = body.username.strip()
    if not (1 <= len(username) <= 64 and 1 <= len(body.password) <= 256):
        fail(400, "Nhập tên đăng nhập và mật khẩu hợp lệ.")
    token, status = current_site.auth.login(username, body.password)
    if not token:
        fail(status, {429: "Thử đăng nhập lại sau 30 giây.", 403: "Tài khoản đã bị khóa. Liên hệ quản trị viên."}.get(
            status, "Tên đăng nhập hoặc mật khẩu chưa đúng."))
    current_site.auth.logout(session_from_cookie(request.headers.get("cookie", "")))
    response.headers["Set-Cookie"] = session_cookie(token, secure=bool(current_site.public_origin))
    return session_json(Workspace(current_site, current_site.auth.active(token), token))


@router.post("/logout")
def logout(request: Request, response: Response):
    current_site = site(request)
    current_site.auth.logout(session_from_cookie(request.headers.get("cookie", "")))
    response.headers["Set-Cookie"] = session_cookie("", secure=bool(current_site.public_origin))
    return {}
