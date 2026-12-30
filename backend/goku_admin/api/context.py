"""Who is signed in and which shop a request works on."""

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import re
from time import time

from fastapi import Depends, Request

from app.services.market import SOURCE, Market
from app.services.payments.sepay_orders import BankOrders
from app.services.shop import ShopStore

from ..auth import AdminAuth, session_from_cookie
from ..bot_config import BotConfiguration
from ..tenants import TenantBots
from .common import ATTENTION_STATES, fail, marks, own_products


@dataclass
class Site:
    """One listening address: the loopback port, or the public HTTPS site behind the reverse proxy."""
    auth: AdminAuth
    tenants: TenantBots
    database: Path  # SQLite of the bot the system service runs, owned by shop_owner
    shop_owner: str = ""
    shop_name: str = "GoKu Shop"
    bot_username: str = ""
    public_origin: str = ""
    port: int = 4194

    @property
    def origin(self):
        return self.public_origin or f"http://127.0.0.1:{self.port}"


class Workspace:
    def __init__(self, site, account, token):
        self.site, self.account, self.token = site, account, token
        # SHOP_OWNER signs in to the bot that SHOP_DATABASE belongs to; the operator account only manages accounts.
        self.primary = not account.is_admin and account.username == site.shop_owner
        self.tenant = None if account.is_admin or self.primary else site.tenants.find(account.username)

    @property
    def has_shop(self):
        return self.primary or self.tenant is not None

    @property
    def database(self):
        return self.site.database if self.primary else self.tenant.database

    def store(self):
        return closing(ShopStore(self.database))

    def market(self):
        return closing(Market(self.site.tenants.root / "market.sqlite3"))

    def events_seen(self, store):
        """The last source catalog event this shop has seen: the catalog is shared, so each shop keeps its own mark."""
        return int(store.settings().get("events_seen") or 0)

    def news(self, market):
        """(source catalog events, market changes, market wallet entries) of the last 30 days: goods this shop resells,
        and money put into or taken from its wallet. Names and prices of source goods come as market changes, with the
        price this shop pays."""
        account = self.account.username
        taken = {listing["sku"] for listing in market.resold(account) if listing["database"] == SOURCE}
        events = [event for event in market.source.events(limit=3000)
                  if event[2] in {"soldout", "restock", "removed"} and event[3] in taken]
        wallet = market.db.execute("""
            SELECT * FROM ledger WHERE account=? AND kind IN ('deposit','withdrawal') AND reference NOT GLOB 'withdrawal:*' AND created>?
            ORDER BY id DESC LIMIT 200
        """, (account, int(time()) - 30 * 86400)).fetchall()  # not the withdrawals the account asked for itself
        return events, market.changes(account, days=30, limit=200), wallet

    def changes_seen(self, store):
        """The last market change (another seller's edit or removal) this shop has seen."""
        return int(store.settings().get("changes_seen") or 0)

    def wallet_seen(self, store):
        """The last entry of the market ledger this shop has seen."""
        return int(store.settings().get("wallet_seen") or 0)

    def bot_configuration(self):
        return BotConfiguration(self.database, managed=self.tenant is not None)

    def bot_value(self, key):
        config = self.bot_configuration()
        try:
            return config.read().get(key, "") if config.available else ""
        except (OSError, UnicodeError):
            return ""

    def usdt_rate(self):
        value = self.bot_value("BINANCE_USDT_VND_RATE")
        return int(value) if re.fullmatch(r"[1-9][0-9]{0,8}", value) else None

    def workspace_name(self):
        """(shop name, bot username) shown in the sidebar."""
        if self.primary:
            return self.site.shop_name, self.site.bot_username
        if self.tenant is None:
            return self.account.username, ""
        return self.bot_value("SHOP_NAME") or f"@{self.tenant.username}", self.tenant.username

    def shop_products(self, store):
        """(products, own rows, market listings by product id, source catalog time): own stock, then what the shop
        took from the market, the admin's source goods included."""
        mine, own = own_products(store)
        with self.market() as market:
            resold = market.products(self.account.username)
            updated = market.source.load()[0]
        BankOrders(store).follow_market(resold)
        return mine + [product for product, _ in resold], own, {p.product_id: l for p, l in resold}, updated

    def attention(self):
        """Badge counts for the sidebar."""
        if not self.has_shop or not self.database.is_file():
            return {}
        with self.store() as store:
            waiting = store.db.execute(f"SELECT count(*) FROM bank_orders WHERE state IN ({marks(ATTENTION_STATES)})",
                                       ATTENTION_STATES).fetchone()[0]
            warranty = store.db.execute("SELECT count(*) FROM warranty_requests WHERE state='open'").fetchone()[0]
            seen, changes_seen, wallet_seen = self.events_seen(store), self.changes_seen(store), self.wallet_seen(store)
        with self.market() as market:
            events, changes, wallet = self.news(market)
            unseen = (sum(event[0] > seen for event in events) + sum(change["id"] > changes_seen for change in changes)
                      + sum(entry["id"] > wallet_seen for entry in wallet))
            hand_overs = len(market.waiting(self.account.username))
        return {"orders": waiting + warranty, "notifications": unseen, "market": hand_overs}


def site(request: Request) -> Site:
    return request.app.state.site


# what an account that owes the fee for the web may still call
FEE_FREE = {"/api/session", "/api/fee"}


def workspace(request: Request) -> Workspace:
    current = request.app.state.site
    token = session_from_cookie(request.headers.get("cookie", ""))
    # The app shell asks for the session by itself every half minute: that alone must not keep it signed in.
    account = current.auth.active(token, used=request.url.path != "/api/session")
    if not account:
        fail(401, "Phiên đăng nhập đã hết. Hãy đăng nhập lại.")
    work = Workspace(current, account, token)
    if not account.is_admin and request.url.path not in FEE_FREE:
        with work.market() as market:
            fee = market.fee(account.username)
        if fee and fee["due"]:
            fail(402, "Tài khoản cần đóng phí để dùng tiếp.")
    return work


def shop(work: Workspace = Depends(workspace)) -> Workspace:
    """A shop account with a bot; the operator account has no shop pages."""
    if work.account.is_admin:
        fail(404, "Không tìm thấy trang.")
    if not work.has_shop:
        fail(403, "Hãy kết nối bot trong Cấu hình bot trước.")
    return work


def operator(work: Workspace = Depends(workspace)) -> Workspace:
    if not work.account.is_admin:
        fail(404, "Không tìm thấy trang.")
    return work
