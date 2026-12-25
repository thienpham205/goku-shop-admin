"""Bot visitors: wallets, top buyers, the block list and manual wallet adjustments."""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
import json
import re
from time import time
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.bot.navigation import search_text
from app.services.payments.sepay_orders import VN_TIME, BankOrders
from app.services.shop import GLOBAL_BOT, VN_BOT

from .common import CUSTOMER_ID, PAGE_SIZE, REVENUE_STATES, fail
from .context import Workspace, shop

router = APIRouter()
VIEWS = ("", "ctv", "blocked", "top")
TOP_LIMITS = (20, 50, 100, 200)
# Sortable columns of the visitor list.
SORTS = {"name": "lower(coalesce(nullif(c.username, ''), c.display_name))", "buyer": "c.user_id", "seen": "c.seen",
         "balance": "balance", "usdt": "usdt", "currency": "currency"}
# The money a customer pays in by default: that of its last order, else of its last wallet change.
CURRENCY = """coalesce((SELECT o.currency FROM bank_orders AS o WHERE o.buyer=c.user_id ORDER BY o.created DESC LIMIT 1),
                       (SELECT l.currency FROM wallet_ledger AS l WHERE l.buyer=c.user_id ORDER BY l.id DESC LIMIT 1), 'vnd')"""
ADJUSTMENT_REFERENCE = re.compile(r"ADMIN-[0-9a-f]{32}")
PAID = ",".join(f"'{state}'" for state in REVENUE_STATES)
SPENT = f"(SELECT coalesce(sum(o.amount), 0) FROM bank_orders AS o WHERE o.buyer=c.user_id AND o.state IN ({PAID}))"
ORDERS = f"(SELECT count(*) FROM bank_orders AS o WHERE o.buyer=c.user_id AND o.state IN ({PAID}))"


class Block(BaseModel):
    blocked: bool


class Ctv(BaseModel):
    ctv: bool


class Promo(BaseModel):
    promo: bool


class ApiKey(BaseModel):
    renew: bool = False
    currency: Literal["vnd", "usdt"] = "vnd"


class Imported(BaseModel):
    telegram_id: int = Field(ge=1, le=10**15)
    name: str = Field("", max_length=160)
    username: str = Field("", max_length=64)
    blocked: bool = False


class Adjustment(BaseModel):
    """A wallet change; reference is a key the form makes once, so a repeated submit changes nothing."""
    action: str = Field(max_length=10)
    amount: str = Field(max_length=21)
    currency: str = Field("vnd", max_length=4)
    reference: str = Field(max_length=40)
    cny_rate: str = Field("", max_length=21)


def visitor_rows(db, term, view, limit, offset, sort="", descending=True):
    db.create_function("shop_search", 1, lambda value: search_text(value or ""), deterministic=True)
    normalized = search_text(term[:100])
    raw = term.strip().casefold()[:100] if len(term.strip()) >= 4 else ""  # emails, accounts and order codes in the orders
    if view == "top":
        order = "spent DESC, c.user_id ASC"
    else:
        order = f"{SORTS.get(sort, 'balance')} {'DESC' if descending else 'ASC'} NULLS LAST, c.user_id ASC"
    return db.execute(f"""
        SELECT c.user_id AS buyer, c.display_name, c.username, c.seen, {CURRENCY} AS currency, {ORDERS} AS orders,
               (SELECT coalesce(sum(l.delta), 0) FROM wallet_ledger AS l WHERE l.buyer=c.user_id AND l.currency='vnd') AS balance,
               (SELECT coalesce(sum(l.delta), 0) FROM wallet_ledger AS l WHERE l.buyer=c.user_id AND l.currency='usdt') AS usdt,
               {SPENT} AS spent, EXISTS(SELECT 1 FROM bot_blocked AS b WHERE b.user_id=c.user_id) AS blocked, c.ctv,
               c.promo, CASE {CURRENCY} WHEN 'usdt' THEN c.api_key_usdt ELSE c.api_key END IS NOT NULL AS has_key
        FROM bot_customers AS c
        WHERE (?='' OR instr(shop_search(c.display_name), ?) > 0 OR instr(shop_search(c.username), ?) > 0
                  OR instr(CAST(c.user_id AS TEXT), ?) > 0
                  OR (?<>'' AND EXISTS(SELECT 1 FROM bank_orders AS o WHERE o.buyer=c.user_id AND (lower(o.code)=?
                      OR instr(lower(o.purchase_data), ?) > 0 OR instr(lower(coalesce(o.delivery, '')), ?) > 0))))
              AND (?<>'top' OR {SPENT} > 0)
              AND (?<>'blocked' OR EXISTS(SELECT 1 FROM bot_blocked AS b WHERE b.user_id=c.user_id))
              AND (?<>'ctv' OR c.ctv)
        ORDER BY {order} LIMIT ? OFFSET ?
    """, (normalized, normalized, normalized, normalized, raw, raw, raw, raw, view, view, view, limit, offset)).fetchall()


def visitor_json(row):
    return {"buyer": row["buyer"], "name": row["display_name"] or "", "username": row["username"] or "",
            "balance": row["balance"], "usdt": row["usdt"], "spent": row["spent"], "blocked": bool(row["blocked"]), "ctv": bool(row["ctv"]),
            "seen": row["seen"], "currency": row["currency"], "orders": row["orders"], "promo": bool(row["promo"]),
            "has_key": bool(row["has_key"])}


@router.get("/visitors")
def visitors(work: Workspace = Depends(shop), q: str = "", view: str = "", page: int = Query(1, ge=1, le=10_000_000),
             buyer: str = "", sort: str = "", order: str = "desc", limit: int = 0):
    view = view if view in VIEWS else ""
    # the top buyers list is one page whose size the shop picks
    size = (limit if limit in TOP_LIMITS else TOP_LIMITS[0]) if view == "top" else PAGE_SIZE
    with work.store() as store:
        orders = BankOrders(store)
        rows = visitor_rows(store.db, q, view, size + 1, (page - 1) * size, sort, order != "asc")
        revenue = store.db.execute(f"SELECT coalesce(sum(amount), 0) FROM bank_orders WHERE state IN ({PAID})").fetchone()[0]
        # someone who uses both of the shop's bots counts in each
        in_vn, in_global = store.db.execute("SELECT coalesce(sum(bots & ? > 0), 0), coalesce(sum(bots & ? > 0), 0) FROM bot_customers",
                                            (VN_BOT, GLOBAL_BOT)).fetchone()
        balance, usdt = store.db.execute("""
            SELECT coalesce(sum(CASE WHEN currency='vnd' THEN delta END), 0), coalesce(sum(CASE WHEN currency='usdt' THEN delta END), 0)
            FROM wallet_ledger WHERE buyer IN (SELECT user_id FROM bot_customers)
        """).fetchone()
        selected = None
        if CUSTOMER_ID.fullmatch(buyer):
            found = store.db.execute("SELECT user_id, display_name, username FROM bot_customers WHERE user_id=?",
                                     (int(buyer),)).fetchone()
            if found:
                selected = {"buyer": found["user_id"], "name": found["display_name"] or "",
                            "username": found["username"] or "", "balance": orders.balance(found["user_id"]),
                            "usdt": BankOrders(store, "usdt").balance(found["user_id"])}
    return {"rows": [visitor_json(row) for row in rows[:size]], "more": len(rows) > size and view != "top",
            "counts": {"vn": in_vn, "global": in_global},
            "balance": balance, "usdt": usdt, "rate": work.usdt_rate(), "selected": selected, "revenue": revenue}


@router.get("/visitors/referrers")
def referrers(work: Workspace = Depends(shop), month: str = ""):
    """Who invited the most customers in a month (Vietnam time), and the referral rewards paid to them in it."""
    today = datetime.now(VN_TIME)
    match = re.fullmatch(r"(20[0-9]{2})-(0[1-9]|1[0-2])", month)
    year, number = (int(match[1]), int(match[2])) if match else (today.year, today.month)
    start = int(datetime(year, number, 1, tzinfo=VN_TIME).timestamp())
    end = int(datetime(year + number // 12, number % 12 + 1, 1, tzinfo=VN_TIME).timestamp())
    with work.store() as store:
        rows = store.db.execute("""
            SELECT r.user_id AS buyer, r.display_name, r.username, count(c.user_id) AS invited,
                   (SELECT coalesce(sum(delta), 0) FROM wallet_ledger WHERE buyer=r.user_id AND kind='bonus'
                    AND reference GLOB 'REF-*' AND created>=? AND created<?) AS earned
            FROM bot_customers AS c JOIN bot_customers AS r ON r.user_id=c.referrer
            WHERE c.referred>=? AND c.referred<? GROUP BY r.user_id ORDER BY invited DESC, earned DESC, r.user_id LIMIT 100
        """, (start, end, start, end)).fetchall()
    return {"month": f"{year}-{number:02d}", "total": sum(row["invited"] for row in rows),
            "rows": [{"buyer": row["buyer"], "name": row["display_name"], "username": row["username"],
                      "invited": row["invited"], "earned": row["earned"]} for row in rows]}


@router.get("/visitors/export")
def export(work: Workspace = Depends(shop), q: str = "", view: str = ""):
    with work.store() as store:
        rows = visitor_rows(store.db, q, view if view in VIEWS else "", -1, 0)
    body = json.dumps([{"telegram_id": row["buyer"], "name": row["display_name"], "username": row["username"],
                        "balance_vnd": row["balance"], "spent_vnd": row["spent"], "blocked": bool(row["blocked"])}
                       for row in rows], ensure_ascii=False, indent=1)
    return Response(body.encode("utf-8"), media_type="application/json; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="nguoi-dung.json"'})


def customer_or_404(db, buyer):
    row = db.execute("SELECT user_id, display_name, username FROM bot_customers WHERE user_id=?", (buyer,)).fetchone()
    if row is None:
        fail(404, "Không tìm thấy người dùng.")
    return row


@router.get("/visitors/{buyer}")
def visitor(buyer: int, work: Workspace = Depends(shop)):
    with work.store() as store:
        row = customer_or_404(store.db, buyer)
        history = store.db.execute("""
            SELECT reference, delta, created, currency FROM wallet_ledger
            WHERE buyer=? AND kind IN ('topup', 'withdrawal') AND reference GLOB 'ADMIN-*' ORDER BY id DESC LIMIT 10
        """, (buyer,)).fetchall()
        extra = store.db.execute("""
            SELECT c.ctv, c.promo, c.referrer, r.display_name AS referrer_name, (SELECT count(*) FROM bot_customers WHERE referrer=c.user_id)
                   AS invited FROM bot_customers AS c LEFT JOIN bot_customers AS r ON r.user_id=c.referrer WHERE c.user_id=?
        """, (buyer,)).fetchone()
        return {"buyer": buyer, "name": row["display_name"] or "", "username": row["username"] or "",
                "ctv": bool(extra["ctv"]), "promo": bool(extra["promo"]), "referrer": extra["referrer"], "referrer_name": extra["referrer_name"] or "",
                "invited": extra["invited"],
                "balance": BankOrders(store).balance(buyer), "usdt": BankOrders(store, "usdt").balance(buyer),
                "rate": work.usdt_rate(),
                "blocked": store.db.execute("SELECT 1 FROM bot_blocked WHERE user_id=?", (buyer,)).fetchone() is not None,
                "history": [dict(entry) for entry in history]}


@router.post("/visitors/import")
def import_visitors(body: list[Imported], work: Workspace = Depends(shop)):
    """Add customers from a Xuất JSON file of this or another bot; customers already known are left as they are."""
    if len(body) > 200_000:
        fail(400, "Tệp có quá nhiều người dùng.")
    with work.store() as store, store.db:
        before = store.db.total_changes
        store.db.executemany("INSERT INTO bot_customers (user_id, display_name, username) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                             [(row.telegram_id, row.name.strip() or str(row.telegram_id), row.username.strip().lstrip("@"))
                              for row in body])
        added = store.db.total_changes - before
        store.db.executemany("INSERT INTO bot_blocked VALUES (?, ?) ON CONFLICT DO NOTHING",
                             [(row.telegram_id, int(time())) for row in body if row.blocked])
    return {"added": added}


@router.post("/visitors/{buyer}/ctv")
def ctv(buyer: int, body: Ctv, work: Workspace = Depends(shop)):
    """A CTV pays the CTV price of every product that has one."""
    with work.store() as store:
        customer_or_404(store.db, buyer)
        store.set_ctv(buyer, body.ctv)
    return {}


@router.post("/visitors/{buyer}/promo")
def promo(buyer: int, body: Promo, work: Workspace = Depends(shop)):
    """Whether the shop's promotions (percent off, price and bonus tiers) apply to this customer."""
    with work.store() as store:
        customer_or_404(store.db, buyer)
        store.set_promo(buyer, body.promo)
    return {}


@router.post("/visitors/{buyer}/api-key")
def api_key(buyer: int, body: ApiKey, work: Workspace = Depends(shop)):
    """The customer's partner API key for one of its wallets, made on first view; renew makes a new one and the old one
    stops working."""
    with work.store() as store:
        customer_or_404(store.db, buyer)
        return {"key": store.api_key(buyer, work.account.username, body.renew, body.currency), "endpoint": f"{work.site.origin}/api/partner"}


@router.post("/visitors/{buyer}/block")
def block(buyer: int, body: Block, work: Workspace = Depends(shop)):
    with work.store() as store:
        customer_or_404(store.db, buyer)
        store.set_blocked(buyer, body.blocked)
    return {}


def positive_decimal(value):
    value = value.strip()
    if not re.fullmatch(r"[0-9]{1,12}(?:[.,][0-9]{1,8})?", value) or Decimal(value.replace(",", ".")) <= 0:
        raise ValueError
    return Decimal(value.replace(",", "."))


def usdt_cents(amount):
    """USDT cents for a CNY or USDT amount the form sent, rounded half up."""
    cents = int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP))
    if not 1 <= cents <= 999_999_999_999:
        raise ValueError
    return cents


@router.post("/visitors/{buyer}/wallet")
def adjust(buyer: int, body: Adjustment, work: Workspace = Depends(shop)):
    """Change the VND wallet, or the USDT wallet of the Global bot (in cents). A CNY amount is converted to USDT at
    the rate given and only returns the USDT amount to confirm."""
    if body.action not in {"credit", "debit"} or not ADJUSTMENT_REFERENCE.fullmatch(body.reference):
        fail(400, "Chọn thao tác và nhập số tiền hợp lệ.")
    with work.store() as store:
        customer_or_404(store.db, buyer)
        if body.currency == "cny":
            try:
                source, rate = positive_decimal(body.amount), positive_decimal(body.cny_rate)
                with localcontext() as context:
                    context.prec = 60
                    cents = usdt_cents(source / rate)
            except ValueError:
                fail(400, "Không thể quy đổi số tiền: hãy nhập số tiền và tỷ giá hợp lệ.")
            return {"preview": {"amount": cents, "description": f"{source:f} CNY với tỷ giá {rate:f} CNY/USDT"}}
        if body.currency == "usdt":
            try:
                amount = usdt_cents(positive_decimal(body.amount))
            except ValueError:
                fail(400, "Số USDT cần là số dương (làm tròn tới 0,01).")
        elif body.currency != "vnd" or not re.fullmatch(r"[0-9]{1,12}", body.amount.strip()) or int(body.amount) == 0:
            fail(400, "Số tiền VND cần là số nguyên dương.")
        else:
            amount = int(body.amount)
        kind, delta = ("topup", amount) if body.action == "credit" else ("withdrawal", -amount)
        orders = BankOrders(store, body.currency)
        with store.transaction():
            existing = store.db.execute("""
                SELECT buyer, kind, delta, currency FROM wallet_ledger WHERE kind IN ('topup', 'withdrawal') AND reference=?
            """, (body.reference,)).fetchone()
            if existing is not None:
                if tuple(existing) != (buyer, kind, delta, body.currency):
                    fail(409, "Biểu mẫu này đã được dùng. Hãy nhập lại điều chỉnh mới.")
            else:
                balance = orders.balance(buyer) + delta
                if balance < 0:
                    fail(409, "Số dư ví không đủ để trừ số tiền này.")
                if balance > 2**63 - 1:
                    fail(409, "Số dư mới vượt giới hạn lưu trữ.")
                # Use existing ledger kinds so the running bot can display the activity.
                store.db.execute("INSERT INTO wallet_ledger(buyer, kind, reference, delta, created, currency) VALUES (?, ?, ?, ?, ?, ?)",
                                 (buyer, kind, body.reference, delta, int(time()), body.currency))
        return {"balance": orders.balance(buyer)}
