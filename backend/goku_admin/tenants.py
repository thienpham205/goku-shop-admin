"""Allocate and look up bot workspaces by the authenticated account."""

from contextlib import closing
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
from time import time

from . import ROOT
from .bot_config import BOT_DATABASE, BOT_TOKEN, BotConfigurationError, telegram_identity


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


@dataclass(frozen=True)
class GlobalBot(TenantBot):
    """A shop's second bot, selling in USDT from the shop of its Vietnam bot: that bot's .env and database."""
    shop_env: Path
    shop_db: Path

    @property
    def database(self):
        return self.shop_db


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
            # Web sign-in accounts live here, next to their bots, so the admin site can change them while running.
            db.execute("""
                CREATE TABLE IF NOT EXISTS accounts (
                    username TEXT PRIMARY KEY,
                    verifier TEXT NOT NULL,
                    locked INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1)),
                    created INTEGER NOT NULL
                )
            """)
            # Two-step sign-in secrets of any account, the operator's included.
            db.execute("CREATE TABLE IF NOT EXISTS totp (username TEXT PRIMARY KEY, secret TEXT NOT NULL)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS global_bots (
                    owner TEXT PRIMARY KEY,
                    bot_id TEXT NOT NULL UNIQUE,
                    username TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                    status TEXT NOT NULL DEFAULT 'starting',
                    shop_env TEXT NOT NULL,
                    shop_db TEXT NOT NULL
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

    def global_bot(self, owner):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM global_bots WHERE owner=?", (owner,)).fetchone()
        return self.global_from_row(row) if row else None

    def global_bots(self):
        with closing(self.connect()) as db:
            return [self.global_from_row(row) for row in db.execute("SELECT * FROM global_bots")]

    def global_from_row(self, row):
        owner, bot_id, username, enabled, status, shop_env, shop_db = row
        return GlobalBot(owner, bot_id, username, bool(enabled), status, self.root / ('bot-' + bot_id),
                         Path(shop_env), Path(shop_db))

    def attach_global(self, owner, token, shop_env, shop_db):
        """Give the owner's shop a Global bot: its own folder holds only the token and the region."""
        token = token.strip()
        match = BOT_TOKEN.fullmatch(token) if len(token) <= 128 else None
        if not match:
            raise BotConfigurationError("Nhập token hợp lệ từ BotFather.")
        with closing(self.connect()) as db:
            taken = db.execute("SELECT 1 FROM tenants WHERE bot_id=? UNION ALL SELECT 1 FROM global_bots WHERE bot_id=?",
                               (match[1], match[1])).fetchone()
        shop_bot = BOT_DATABASE.fullmatch(Path(shop_db).name)
        if taken or match[1] in {self.primary_bot_id, shop_bot and shop_bot[1]}:
            raise BotConfigurationError("Bot này đã được kết nối với một cửa hàng.")
        if self.global_bot(owner) is not None:
            raise BotConfigurationError("Cửa hàng này đã có bot Global.")
        bot_id, username, webhook = telegram_identity(token)
        if webhook:
            raise BotConfigurationError("Bot đang dùng webhook. Tắt webhook cũ trước khi kết nối.")
        directory = self.root / ('bot-' + bot_id)
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("INSERT INTO global_bots (owner, bot_id, username, enabled, shop_env, shop_db) VALUES (?, ?, ?, 1, ?, ?)",
                           (owner, bot_id, username, str(shop_env), str(shop_db)))
                directory.mkdir(mode=0o700)
                fd = os.open(directory / ".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as config:
                    config.write(f"BOT_TOKEN={token}\nBOT_REGION=global\n")
                db.commit()
            except sqlite3.IntegrityError:
                raise BotConfigurationError("Bot hoặc cửa hàng này đã có bot Global.") from None
            except Exception:
                (directory / ".env").unlink(missing_ok=True)
                if directory.exists():
                    directory.rmdir()
                raise

    def set_global_enabled(self, owner, enabled):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE global_bots SET enabled=?, status=? WHERE owner=? AND enabled<>?",
                       (enabled, "starting" if enabled else "stopping", owner, enabled))

    def account(self, username):
        with closing(self.connect()) as db:
            return db.execute("SELECT verifier, locked FROM accounts WHERE username=?", (username,)).fetchone()

    def totp_secret(self, username):
        with closing(self.connect()) as db:
            row = db.execute("SELECT secret FROM totp WHERE username=?", (username,)).fetchone()
        return row[0] if row else ""

    def set_totp(self, username, secret):
        with closing(self.connect()) as db, db:
            if secret:
                db.execute("INSERT INTO totp VALUES (?, ?) ON CONFLICT(username) DO UPDATE SET secret=excluded.secret",
                           (username, secret))
            else:
                db.execute("DELETE FROM totp WHERE username=?", (username,))

    def accounts(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT username, locked, created FROM accounts ORDER BY created, username").fetchall()

    def add_account(self, username, verifier):
        try:
            with closing(self.connect()) as db, db:
                db.execute("INSERT INTO accounts VALUES (?, ?, 0, ?)", (username, verifier, int(time())))
        except sqlite3.IntegrityError:
            raise ValueError("Tài khoản người dùng đã tồn tại.") from None

    def seed_accounts(self, users):
        with closing(self.connect()) as db, db:
            db.executemany("INSERT OR IGNORE INTO accounts VALUES (?, ?, 0, ?)",
                           [(name, verifier, int(time())) for name, verifier in users.items()])

    def update_account(self, username, *, verifier=None, locked=None):
        with closing(self.connect()) as db, db:
            return db.execute("""
                UPDATE accounts SET verifier=coalesce(?, verifier), locked=coalesce(?, locked) WHERE username=?
            """, (verifier, locked, username)).rowcount == 1

    def set_enabled(self, owner, enabled):
        with closing(self.connect()) as db, db:
            status = "starting" if enabled else "stopping"
            db.execute("UPDATE tenants SET enabled=?, status=? WHERE owner=? AND enabled<>?",
                       (enabled, status, owner, enabled))

    def set_status(self, tenant, status):
        if tenant.status != status:
            table = "global_bots" if isinstance(tenant, GlobalBot) else "tenants"
            with closing(self.connect()) as db, db:
                db.execute(f"UPDATE {table} SET status=? WHERE owner=? AND enabled=?", (status, tenant.owner, tenant.enabled))


def registry_from_config(values):
    database = values.get("SHOP_DATABASE", "").strip()
    primary = BOT_DATABASE.fullmatch(Path(database).name) if database else None
    root = (ROOT / Path(values.get("TENANT_ROOT") or "data/tenants").expanduser()).resolve()
    return TenantBots(root, primary_bot_id=primary[1] if primary else "")
