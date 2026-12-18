"""Credentials and sessions for the loopback admin site."""

from base64 import b32decode, b32encode
from dataclasses import dataclass
from getpass import getpass
import hmac
from hashlib import pbkdf2_hmac, sha256
from http.cookies import CookieError, SimpleCookie
import json
import os
import re
from secrets import compare_digest, token_bytes, token_urlsafe
import struct
import sys
from threading import Lock
from time import monotonic, time

from . import ROOT, read_config
from .bot_config import parse_dotenv, update_dotenv
from .tenants import registry_from_config


COOKIE_NAME = "goku_admin_session"
USERNAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
ITERATIONS = 600_000
SESSION_IDLE = 30 * 60
SESSION_LIFETIME = 8 * 60 * 60


def password_hash(password):
    salt = token_bytes(16)
    digest = pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"{salt.hex()}${digest.hex()}"


def new_totp_secret():
    return b32encode(token_bytes(20)).decode()


def totp_code(secret, step):
    """RFC 6238 code for one 30-second step: what authenticator apps show."""
    digest = hmac.digest(b32decode(secret), struct.pack(">Q", step), "sha1")
    offset = digest[-1] & 15
    return f"{struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF:010d}"[-6:]


def totp_valid(secret, code, now=None):
    """The code of this step or of the one before or after, to allow for a phone clock a little off."""
    code = (code or "").replace(" ", "")
    step = int((time() if now is None else now) // 30)
    return bool(re.fullmatch(r"[0-9]{6}", code)) and any(compare_digest(totp_code(secret, step + drift), code)
                                                         for drift in (-1, 0, 1))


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
    locked: bool = False

    @classmethod
    def from_hash(cls, username, verifier, *, is_admin=False, locked=False):
        if not USERNAME.fullmatch(username) or not re.fullmatch(r"[0-9a-f]{32}\$[0-9a-f]{64}", verifier):
            raise ValueError("Tên đăng nhập hoặc mã băm mật khẩu chưa hợp lệ.")
        salt, digest = verifier.split("$")
        return cls(username, bytes.fromhex(salt), bytes.fromhex(digest), is_admin, locked)


def configured_users(values):
    try:
        users = json.loads(values.get("ADMIN_WEB_USERS") or "{}")
    except ValueError:
        raise ValueError("ADMIN_WEB_USERS phải là một đối tượng JSON.") from None
    if not isinstance(users, dict) or not all(isinstance(verifier, str) for verifier in users.values()):
        raise ValueError("ADMIN_WEB_USERS phải chứa tên đăng nhập và mã băm mật khẩu.")
    return users


class AdminAuth:
    def __init__(self, username, verifier, registry, *, public=False):
        if not verifier:
            raise ValueError("Hãy chạy python -m goku_admin.auth để cấp tài khoản quản trị.")
        self.admin = WebAccount.from_hash(username, verifier, is_admin=True)
        self.registry = registry
        # Public sites throttle failed logins per account so one attacker cannot lock everyone out.
        self.public = public
        self.sessions = {}
        self.lock = Lock()
        self.login_lock = Lock()
        self.throttle = {}

    @classmethod
    def from_config(cls, values, registry, *, public=False):
        username = values.get("ADMIN_WEB_USERNAME") or "admin"
        users = configured_users(values)
        if username in users:
            raise ValueError("Tài khoản người dùng trùng tên tài khoản quản trị.")
        registry.seed_accounts(users)  # accounts from older .env files; the registry is the source from now on
        return cls(username, values.get("ADMIN_WEB_PASSWORD_HASH", ""), registry, public=public)

    def lookup(self, username):
        if username == self.admin.username:
            return self.admin
        row = self.registry.account(username)
        return WebAccount.from_hash(username, row[0], locked=bool(row[1])) if row else None

    def login(self, username, password, code="", agent="", *, two_step=True):
        """(token, 303) or ("", status): 401 wrong password, 403 locked, 428 two-step code needed, 412 wrong code.

        two_step=False skips the code, for a signed-in account proving its password again.
        """
        if not self.login_lock.acquire(blocking=False):
            return "", 429
        try:
            now = monotonic()
            account = self.lookup(username)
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
            if account.locked:
                return "", 403
            secret = self.registry.totp_secret(username) if two_step else ""
            if secret and not code:
                return "", 428
            if secret and not totp_valid(secret, code):
                failures += 1
                self.throttle[key] = (0, now + 30) if failures >= 5 else (failures, 0)
                return "", 412
            self.throttle.pop(key, None)
            token = token_urlsafe(32)
            with self.lock:
                self.sessions = {key: session for key, session in self.sessions.items() if min(session[1:3]) > now}
                self.sessions[token] = (account, now + SESSION_LIFETIME, now + SESSION_IDLE,
                                        {"created": int(time()), "seen": int(time()), "agent": agent[:200]})
            return token, 303
        finally:
            self.login_lock.release()

    def active(self, token, *, used=True):
        with self.lock:
            session = self.sessions.get(token)
            now = monotonic()
            if session is None or min(session[1:3]) <= now:
                self.sessions.pop(token, None)
                return None
            account, absolute_expiry, _, info = session
            if used:
                self.sessions[token] = (account, absolute_expiry, now + SESSION_IDLE, info | {"seen": int(time())})
        if not account.is_admin:
            # A locked account or a reset password ends sessions that are already open.
            current = self.lookup(account.username)
            if current is None or current.locked or current.digest != account.digest:
                self.logout(token)
                return None
        return account

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def sessions_of(self, username, current):
        """The account's signed-in devices; the id is a hash, never the token itself."""
        now = monotonic()
        with self.lock:
            return [{"id": sha256(token.encode()).hexdigest()[:12], "current": token == current, **info}
                    for token, (account, absolute, idle, info) in self.sessions.items()
                    if account.username == username and min(absolute, idle) > now]

    def logout_others(self, username, current):
        with self.lock:
            others = [token for token, session in self.sessions.items() if session[0].username == username and token != current]
            for token in others:
                del self.sessions[token]
        return len(others)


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
    WebAccount.from_hash(username, verifier, is_admin=True)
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


def add_user(registry, username, verifier, admin_username):
    WebAccount.from_hash(username, verifier)
    if username == admin_username:
        raise ValueError("Tài khoản người dùng trùng tên tài khoản quản trị.")
    registry.add_account(username, verifier)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        provision()
    elif len(sys.argv) == 3 and sys.argv[1] == "add-user":
        password = getpass("Mật khẩu tài khoản mới: ")
        if not 1 <= len(password) <= 256 or password != getpass("Nhập lại mật khẩu: "):
            raise SystemExit("Mật khẩu chưa hợp lệ hoặc không khớp.")
        try:
            values = read_config()
            add_user(registry_from_config(values), sys.argv[2], password_hash(password),
                     values.get("ADMIN_WEB_USERNAME") or "admin")
        except (OSError, ValueError) as error:
            raise SystemExit(str(error)) from None
        print("Đã cấp tài khoản chủ cửa hàng.")
    else:
        raise SystemExit("Cách dùng: python -m goku_admin.auth [add-user TÊN]")
