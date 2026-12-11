"""Credentials and sessions for the loopback admin site."""

from hashlib import pbkdf2_hmac
from http.cookies import CookieError, SimpleCookie
import os
from pathlib import Path
import re
from secrets import compare_digest, token_bytes, token_urlsafe
from threading import Lock
from time import monotonic

from bot_configuration import parse_dotenv, update_dotenv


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


def session_cookie(token):
    attributes = "Path=/; HttpOnly; SameSite=Strict"
    return f"{COOKIE_NAME}={token}; {attributes}" if token else f"{COOKIE_NAME}=; Max-Age=0; {attributes}"


class AdminAuth:
    def __init__(self, username, verifier):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", username) or not re.fullmatch(r"[0-9a-f]{32}\$[0-9a-f]{64}", verifier):
            raise ValueError("Hãy chạy python -m admin_auth để cấp tài khoản quản trị.")
        salt, digest = verifier.split("$")
        self.username = username.encode()
        self.salt = bytes.fromhex(salt)
        self.digest = bytes.fromhex(digest)
        self.sessions = {}
        self.lock = Lock()
        self.failures = 0
        self.retry_at = 0

    def login(self, username, password):
        with self.lock:
            now = monotonic()
            if now < self.retry_at:
                return "", 429
            digest = pbkdf2_hmac("sha256", password.encode(), self.salt, ITERATIONS)
            if not (compare_digest(digest, self.digest) & compare_digest(username.encode(), self.username)):
                self.failures += 1
                if self.failures >= 5:
                    self.retry_at = now + 30
                    self.failures = 0
                return "", 401
            self.failures = 0
            self.sessions = {token: expiry for token, expiry in self.sessions.items() if min(expiry) > now}
            token = token_urlsafe(32)
            self.sessions[token] = (now + SESSION_LIFETIME, now + SESSION_IDLE)
            return token, 303

    def active(self, token):
        with self.lock:
            expiry = self.sessions.get(token)
            now = monotonic()
            if expiry is None or min(expiry) <= now:
                self.sessions.pop(token, None)
                return False
            self.sessions[token] = (expiry[0], now + SESSION_IDLE)
            return True

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)


def provision():
    root = Path(__file__).resolve().parent
    dotenv = root / ".env"
    if not dotenv.is_file():
        raise SystemExit("Tạo .env từ .env.example trước khi cấp tài khoản quản trị.")
    values = parse_dotenv(dotenv.read_text(encoding="utf-8-sig")) | dict(os.environ)
    if values.get("ADMIN_WEB_PASSWORD_HASH"):
        raise SystemExit("Tài khoản web đã được cấp.")
    username = values.get("ADMIN_WEB_USERNAME") or "admin"
    password = token_urlsafe(24)
    verifier = password_hash(password)
    AdminAuth(username, verifier)
    credentials = root / ".env.admin-login"
    fd = os.open(credentials, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(f"Username: {username}\nPassword: {password}\n")
        update_dotenv(dotenv, {"ADMIN_WEB_USERNAME": username, "ADMIN_WEB_PASSWORD_HASH": verifier})
    except Exception:
        credentials.unlink()
        raise
    print("Thông tin đăng nhập đã được lưu trong .env.admin-login.")


if __name__ == "__main__":
    provision()
