"""Credentials and sessions for the loopback admin site."""

from dataclasses import dataclass
from getpass import getpass
from hashlib import pbkdf2_hmac
from http.cookies import CookieError, SimpleCookie
import json
import os
import re
from secrets import compare_digest, token_bytes, token_urlsafe
import sys
from threading import Lock
from time import monotonic

from . import ROOT
from .bot_config import parse_dotenv, update_dotenv


COOKIE_NAME = "goku_admin_session"
ITERATIONS = 600_000
SESSION_IDLE = 30 * 60
SESSION_LIFETIME = 8 * 60 * 60


def password_hash(password):
    salt = token_bytes(16)
    digest = pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"{salt.hex()}${digest.hex()}"


def session_from_cookie(header):
    try:
        cookie = SimpleCookie(header).get(COOKIE_NAME)
    except CookieError:
        return ""
    return cookie.value if cookie and re.fullmatch(r"[A-Za-z0-9_-]{43}", cookie.value) else ""


def session_cookie(token, *, secure=False):
    attributes = "Path=/; HttpOnly; SameSite=Strict"
    if secure:
        attributes += "; Secure"
    return f"{COOKIE_NAME}={token}; {attributes}" if token else f"{COOKIE_NAME}=; Max-Age=0; {attributes}"


@dataclass(frozen=True)
class WebAccount:
    username: str
    salt: bytes
    digest: bytes
    is_admin: bool

    @classmethod
    def from_hash(cls, username, verifier, *, is_admin=False):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", username) or not re.fullmatch(r"[0-9a-f]{32}\$[0-9a-f]{64}", verifier):
            raise ValueError("Tên đăng nhập hoặc mã băm mật khẩu chưa hợp lệ.")
        salt, digest = verifier.split("$")
        return cls(username, bytes.fromhex(salt), bytes.fromhex(digest), is_admin)


def configured_users(values):
    try:
        users = json.loads(values.get("ADMIN_WEB_USERS") or "{}")
    except ValueError:
        raise ValueError("ADMIN_WEB_USERS phải là một đối tượng JSON.") from None
    if not isinstance(users, dict) or not all(isinstance(verifier, str) for verifier in users.values()):
        raise ValueError("ADMIN_WEB_USERS phải chứa tên đăng nhập và mã băm mật khẩu.")
    return users


class AdminAuth:
    def __init__(self, username, verifier, users=None, *, public=False):
        if not verifier:
            raise ValueError("Hãy chạy python -m goku_admin.auth để cấp tài khoản quản trị.")
        self.admin = WebAccount.from_hash(username, verifier, is_admin=True)
        users = users or {}
        if username in users:
            raise ValueError("Tài khoản người dùng trùng tên tài khoản quản trị.")
        self.accounts = {name: WebAccount.from_hash(name, value) for name, value in users.items()}
        self.accounts[username] = self.admin
        # Public sites throttle failed logins per account so one attacker cannot lock everyone out.
        self.public = public
        self.sessions = {}
        self.lock = Lock()
        self.login_lock = Lock()
        self.throttle = {}

    @classmethod
    def from_config(cls, values, *, public=False):
        return cls(values.get("ADMIN_WEB_USERNAME") or "admin", values.get("ADMIN_WEB_PASSWORD_HASH", ""),
                   configured_users(values), public=public)

    def login(self, username, password):
        if not self.login_lock.acquire(blocking=False):
            return "", 429
        try:
            now = monotonic()
            account = self.accounts.get(username)
            key = username if self.public and account else ""
            failures, retry_at = self.throttle.get(key, (0, 0))
            if now < retry_at:
                return "", 429
            verifier = account or self.admin
            digest = pbkdf2_hmac("sha256", password.encode(), verifier.salt, ITERATIONS)
            if not compare_digest(digest, verifier.digest) or account is None:
                failures += 1
                self.throttle[key] = (0, now + 30) if failures >= 5 else (failures, 0)
                return "", 401
            self.throttle.pop(key, None)
            token = token_urlsafe(32)
            with self.lock:
                self.sessions = {key: session for key, session in self.sessions.items() if min(session[1:]) > now}
                self.sessions[token] = (account, now + SESSION_LIFETIME, now + SESSION_IDLE)
            return token, 303
        finally:
            self.login_lock.release()

    def active(self, token):
        with self.lock:
            session = self.sessions.get(token)
            now = monotonic()
            if session is None or min(session[1:]) <= now:
                self.sessions.pop(token, None)
                return None
            account, absolute_expiry, _ = session
            self.sessions[token] = (account, absolute_expiry, now + SESSION_IDLE)
            return account

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)


def provision():
    dotenv = ROOT / ".env"
    if not dotenv.is_file():
        raise SystemExit("Tạo .env từ .env.example trước khi cấp tài khoản quản trị.")
    values = parse_dotenv(dotenv.read_text(encoding="utf-8-sig")) | dict(os.environ)
    if values.get("ADMIN_WEB_PASSWORD_HASH"):
        raise SystemExit("Tài khoản web đã được cấp.")
    username = values.get("ADMIN_WEB_USERNAME") or "admin"
    password = token_urlsafe(24)
    verifier = password_hash(password)
    AdminAuth(username, verifier)
    credentials = ROOT / ".env.admin-login"
    fd = os.open(credentials, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(f"Username: {username}\nPassword: {password}\n")
        update_dotenv(dotenv, {"ADMIN_WEB_USERNAME": username, "ADMIN_WEB_PASSWORD_HASH": verifier})
    except Exception:
        credentials.unlink()
        raise
    print("Thông tin đăng nhập đã được lưu trong .env.admin-login.")


def add_user(dotenv, username, verifier):
    stored = parse_dotenv(dotenv.read_text(encoding="utf-8-sig"))
    users = configured_users(stored)
    if username in users:
        raise ValueError("Tài khoản người dùng đã tồn tại.")
    users[username] = verifier
    values = stored | {"ADMIN_WEB_USERS": json.dumps(users, separators=(",", ":"))}
    AdminAuth.from_config(values)
    update_dotenv(dotenv, {"ADMIN_WEB_USERS": values["ADMIN_WEB_USERS"]})


if __name__ == "__main__":
    if len(sys.argv) == 1:
        provision()
    elif len(sys.argv) == 3 and sys.argv[1] == "add-user":
        password = getpass("Mật khẩu tài khoản mới: ")
        if not 1 <= len(password) <= 256 or password != getpass("Nhập lại mật khẩu: "):
            raise SystemExit("Mật khẩu chưa hợp lệ hoặc không khớp.")
        try:
            add_user(ROOT / ".env", sys.argv[2], password_hash(password))
        except (OSError, ValueError) as error:
            raise SystemExit(str(error)) from None
        print("Đã cấp tài khoản chủ cửa hàng. Khởi động lại web để áp dụng.")
    else:
        raise SystemExit("Cách dùng: python -m goku_admin.auth [add-user TÊN]")
