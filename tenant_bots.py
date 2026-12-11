"""Allocate and look up bot workspaces by the authenticated account."""

from contextlib import closing
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3

from bot_configuration import BOT_TOKEN, BotConfigurationError, telegram_identity


@dataclass(frozen=True)
class TenantBot:
    owner: str
    bot_id: str
    username: str
    enabled: bool
    status: str
    directory: Path

    @property
    def database(self):
        return self.directory / "data" / f"shop-{self.bot_id}.sqlite3"

    @property
    def ready_file(self):
        return self.directory / ".polling-ready"


class TenantBots:
    def __init__(self, root, *, primary_bot_id=""):
        self.root = root.resolve()
        self.primary_bot_id = primary_bot_id
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS tenants (
                    owner TEXT PRIMARY KEY,
                    bot_id TEXT NOT NULL UNIQUE,
                    username TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                    status TEXT NOT NULL DEFAULT 'starting'
                )
            """)

    def connect(self):
        return sqlite3.connect(self.root / "tenants.sqlite3", timeout=5)

    def from_row(self, row):
        owner, bot_id, username, enabled, status = row
        return TenantBot(owner, bot_id, username, bool(enabled), status, self.root / ('bot-' + bot_id))

    def find(self, owner):
        with closing(self.connect()) as db:
            row = db.execute("SELECT owner, bot_id, username, enabled, status FROM tenants WHERE owner=?", (owner,)).fetchone()
            return self.from_row(row) if row else None

    def all(self):
        with closing(self.connect()) as db:
            return [self.from_row(row) for row in db.execute("SELECT owner, bot_id, username, enabled, status FROM tenants")]

    def attach(self, owner, token, *, settings=None):
        token = token.strip()
        match = BOT_TOKEN.fullmatch(token) if len(token) <= 128 else None
        if not match:
            raise BotConfigurationError("Nhập token hợp lệ từ BotFather.")
        if match[1] == self.primary_bot_id:
            raise BotConfigurationError("Bot này đã được kết nối với một cửa hàng.")
        if self.find(owner) is not None:
            raise BotConfigurationError("Tài khoản này đã có bot riêng.")
        bot_id, username, webhook = telegram_identity(token)
        if webhook:
            raise BotConfigurationError("Bot đang dùng webhook. Tắt webhook cũ trước khi kết nối.")
        directory = self.root / ('bot-' + bot_id)
        created = False
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("INSERT INTO tenants (owner, bot_id, username, enabled) VALUES (?, ?, ?, 1)",
                           (owner, bot_id, username))
                directory.mkdir(mode=0o700)
                created = True
                (directory / "data").mkdir(mode=0o700)
                fd = os.open(directory / ".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as config:
                    initial = {"SHOP_NAME": f"@{username}"} | (settings or {}) | {"BOT_TOKEN": token}
                    for key, value in initial.items():
                        config.write(f"{key}={value}\n")
                db.commit()
            except sqlite3.IntegrityError:
                raise BotConfigurationError("Bot hoặc tài khoản này đã được kết nối với một cửa hàng.") from None
            except Exception:
                if created:
                    (directory / ".env").unlink(missing_ok=True)
                    data = directory / "data"
                    if data.exists():
                        data.rmdir()
                    directory.rmdir()
                raise

    def set_enabled(self, owner, enabled):
        with closing(self.connect()) as db, db:
            status = "starting" if enabled else "stopping"
            db.execute("UPDATE tenants SET enabled=?, status=? WHERE owner=? AND enabled<>?",
                       (enabled, status, owner, enabled))

    def set_status(self, tenant, status):
        if tenant.status != status:
            with closing(self.connect()) as db, db:
                db.execute("UPDATE tenants SET status=? WHERE owner=? AND enabled=?", (status, tenant.owner, tenant.enabled))
