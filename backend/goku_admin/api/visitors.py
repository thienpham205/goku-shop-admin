"""Bot visitors: wallets, top buyers, the block list and manual wallet adjustments."""

from decimal import ROUND_HALF_UP, Decimal, localcontext
import json
import re
from time import time

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.bot.navigation import search_text
from app.services.payments.sepay_orders import BankOrders

from .common import CUSTOMER_ID, PAGE_SIZE, REVENUE_STATES, fail
from .context import Workspace, shop

router = APIRouter()
VIEWS = ("", "top", "blocked")
ADJUSTMENT_REFERENCE = re.compile(r"ADMIN-[0-9a-f]{32}")
SPENT = f"""(SELECT coalesce(sum(o.amount), 0) FROM bank_orders AS o
              WHERE o.buyer=c.user_id AND o.state IN ({",".join(f"'{state}'" for state in REVENUE_STATES)}))"""


class Block(BaseModel):
    blocked: bool


class Ctv(BaseModel):
    ctv: bool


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
    vnd_rate: str = Field("", max_length=21)


def visitor_rows(db, term, view, limit, offset):
    db.create_function("shop_search", 1, lambda value: search_text(value or ""), deterministic=True)
    normalized = search_text(term[:100])
    raw = term.strip().casefold()[:100] if len(term.strip()) >= 4 else ""  # emails, accounts and order codes in the orders
    order = "spent DESC, c.user_id ASC" if view == "top" else "balance DESC, c.user_id ASC"
    return db.execute(f"""
        SELECT c.user_id AS buyer, c.display_name, c.username,
               (SELECT coalesce(sum(l.delta), 0) FROM wallet_ledger AS l WHERE l.buyer=c.user_id) AS balance,
               {SPENT} AS spent, EXISTS(SELECT 1 FROM bot_blocked AS b WHERE b.user_id=c.user_id) AS blocked, c.ctv
        FROM bot_customers AS c
        WHERE (?='' OR instr(shop_search(c.display_name), ?) > 0 OR instr(shop_search(c.username), ?) > 0
                  OR instr(CAST(c.user_id AS TEXT), ?) > 0
                  OR (?<>'' AND EXISTS(SELECT 1 FROM bank_orders AS o WHERE o.buyer=c.user_id AND (lower(o.code)=?
                      OR instr(lower(o.purchase_data), ?) > 0 OR instr(lower(coalesce(o.delivery, '')), ?) > 0))))
              AND (?<>'top' OR {SPENT} > 0)
              AND (?<>'blocked' OR EXISTS(SELECT 1 FROM bot_blocked AS b WHERE b.user_id=c.user_id))
        ORDER BY {order} LIMIT ? OFFSET ?
    """, (normalized, normalized, normalized, normalized, raw, raw, raw, raw, view, view, limit, offset)).fetchall()


def visitor_json(row):
    return {"buyer": row["buyer"], "name": row["display_name"] or "", "username": row["username"] or "",
            "balance": row["balance"], "spent": row["spent"], "blocked": bool(row["blocked"]), "ctv": bool(row["ctv"])}


@router.get("/visitors")
def visitors(work: Workspace = Depends(shop), q: str = "", view: str = "", page: int = Query(1, ge=1, le=10_000_000),
             buyer: str = ""):
    view = view if view in VIEWS else ""
    with work.store() as store:
        orders = BankOrders(store)
        rows = visitor_rows(store.db, q, view, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)
        count, balance = store.db.execute("""
            SELECT count(*), coalesce(sum((SELECT sum(l.delta) FROM wallet_ledger AS l WHERE l.buyer=c.user_id)), 0)
            FROM bot_customers AS c
        """).fetchone()
        selected = None
        if CUSTOMER_ID.fullmatch(buyer):
            found = store.db.execute("SELECT user_id, display_name, username FROM bot_customers WHERE user_id=?",
                                     (int(buyer),)).fetchone()
            if found:
                selected = {"buyer": found["user_id"], "name": found["display_name"] or "",
                            "username": found["username"] or "", "balance": orders.balance(found["user_id"])}
    return {"rows": [visitor_json(row) for row in rows[:PAGE_SIZE]], "more": len(rows) > PAGE_SIZE, "count": count,
            "balance": balance, "rate": work.usdt_rate(), "selected": selected}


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
            SELECT reference, delta, created FROM wallet_ledger
            WHERE buyer=? AND kind IN ('topup', 'withdrawal') AND reference GLOB 'ADMIN-*' ORDER BY id DESC LIMIT 10
        """, (buyer,)).fetchall()
        extra = store.db.execute("""
            SELECT c.ctv, c.referrer, r.display_name AS referrer_name, (SELECT count(*) FROM bot_customers WHERE referrer=c.user_id)
                   AS invited FROM bot_customers AS c LEFT JOIN bot_customers AS r ON r.user_id=c.referrer WHERE c.user_id=?
        """, (buyer,)).fetchone()
        return {"buyer": buyer, "name": row["display_name"] or "", "username": row["username"] or "",
                "ctv": bool(extra["ctv"]), "referrer": extra["referrer"], "referrer_name": extra["referrer_name"] or "",
                "invited": extra["invited"],
                "balance": BankOrders(store).balance(buyer), "rate": work.usdt_rate(),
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


def converted_amount(body):
    """(VND amount, description) for a USDT or CNY amount at the rates the form sent."""
    source, vnd_rate = positive_decimal(body.amount), positive_decimal(body.vnd_rate)
    with localcontext() as context:
        context.prec = 60
        usdt, description = source, f"{source:f} USDT"
        if body.currency == "cny":
            cny_rate = positive_decimal(body.cny_rate)
            usdt = source / cny_rate
            description = f"{source:f} CNY → {usdt:.8f} USDT với tỷ giá {cny_rate:f} CNY/USDT"
        converted = int((usdt * vnd_rate).to_integral_value(rounding=ROUND_HALF_UP))
    if not 1 <= converted <= 999_999_999_999:
        raise ValueError
    return converted, description + f" · tỷ giá {vnd_rate:f} VND/USDT"


@router.post("/visitors/{buyer}/wallet")
def adjust(buyer: int, body: Adjustment, work: Workspace = Depends(shop)):
    """VND changes the wallet now; USDT and CNY only return the VND amount to confirm."""
    if body.action not in {"credit", "debit"} or not ADJUSTMENT_REFERENCE.fullmatch(body.reference):
        fail(400, "Chọn thao tác và nhập số tiền hợp lệ.")
    with work.store() as store:
        customer_or_404(store.db, buyer)
        if body.currency in {"usdt", "cny"}:
            try:
                amount, description = converted_amount(body)
            except ValueError:
                fail(400, "Không thể quy đổi số tiền: hãy nhập số tiền và tỷ giá hợp lệ.")
            return {"preview": {"amount": amount, "description": description}}
        if body.currency != "vnd" or not re.fullmatch(r"[0-9]{1,12}", body.amount.strip()) or int(body.amount) == 0:
            fail(400, "Số tiền VND cần là số nguyên dương.")
        kind, delta = ("topup", int(body.amount)) if body.action == "credit" else ("withdrawal", -int(body.amount))
        orders = BankOrders(store)
        with store.transaction():
            existing = store.db.execute("""
                SELECT buyer, kind, delta FROM wallet_ledger WHERE kind IN ('topup', 'withdrawal') AND reference=?
            """, (body.reference,)).fetchone()
            if existing is not None:
                if tuple(existing) != (buyer, kind, delta):
                    fail(409, "Biểu mẫu này đã được dùng. Hãy nhập lại điều chỉnh mới.")
            else:
                balance = orders.balance(buyer) + delta
                if balance < 0:
                    fail(409, "Số dư ví không đủ để trừ số tiền này.")
                if balance > 2**63 - 1:
                    fail(409, "Số dư mới vượt giới hạn lưu trữ.")
                # Use existing ledger kinds so the running bot can display the activity.
                store.db.execute("INSERT INTO wallet_ledger(buyer, kind, reference, delta, created) VALUES (?, ?, ?, ?, ?)",
                                 (buyer, kind, body.reference, delta, int(time())))
        return {"balance": orders.balance(buyer)}
