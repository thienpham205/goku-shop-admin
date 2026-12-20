"""Orders from the bot, cancelling them, and warranty requests."""

import csv
from datetime import datetime
from io import StringIO
import json
import re

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.bot.navigation import search_text
from app.services.payments.binance import BINANCE_CHANNELS
from app.services.payments.sepay_orders import CANCELLABLE, STATES, VN_TIME, BankOrders
from app.services.supplier import MARKET_PREFIX, OWN_PREFIX

from .common import (ATTENTION_STATES, CUSTOMER_ID, PAGE_SIZE, STATE_TONES, customer_json, fail, marks, money_label,
                     telegram_photo)
from .context import Workspace, shop

router = APIRouter()
ORDER_CODE = re.compile(r"TMS[0-9A-F]{12}")
WARRANTY_CODE = re.compile(r"WRM[0-9A-F]{12}")
PAGE_SIZES = (40, 100, 200, 500)
ORDER_SELECT = """
    SELECT t.*, c.display_name, c.username, debit.delta AS wallet_debit, coalesce(debit.currency, 'vnd') AS debit_currency
    FROM bank_orders AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer
    LEFT JOIN wallet_ledger AS debit ON debit.kind='purchase' AND debit.reference=t.code
"""
# The list shows wallet deposits, and what the admin added or took by hand, among the orders. A deposit is credited by
# its ledger row: what the wallet got, in its currency.
ENTRY_SELECT = """
    SELECT t.*, c.display_name, c.username, debit.delta AS wallet_debit, coalesce(debit.currency, t.entry_currency) AS debit_currency
    FROM (
        SELECT code, buyer, product_id, title, quantity, amount, state, purchase_data, received_amount, created, paid_at,
            cancel_requested, delivery, delivered_at, transaction_id, provider_code, '' AS entry, 'vnd' AS entry_currency
        FROM bank_orders
        UNION ALL
        SELECT u.code, u.buyer, '', 'Nạp ví', 1, u.amount, u.state, '', l.delta, u.created, l.created,
            0, NULL, NULL, u.transaction_id, NULL, u.channel, u.currency
        FROM wallet_topups AS u LEFT JOIN wallet_ledger AS l ON l.kind='topup' AND l.reference=u.code
        UNION ALL
        SELECT reference, buyer, '', CASE WHEN delta>0 THEN 'Nạp ví bởi Admin' ELSE 'Trừ ví bởi Admin' END, 1,
            CASE WHEN currency='vnd' THEN delta END, CASE WHEN delta>0 THEN 'credited' ELSE 'debited' END, '', delta, created,
            created, 0, NULL, NULL, NULL, NULL, 'admin', currency
        FROM wallet_ledger WHERE kind IN ('topup', 'withdrawal') AND reference GLOB 'ADMIN-*'
    ) AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer
    LEFT JOIN wallet_ledger AS debit ON t.entry='' AND debit.kind='purchase' AND debit.reference=t.code
"""
ENTRY_METHODS = {"sepay": "SePay", "admin": "Admin"} | BINANCE_CHANNELS
LIST_STATES = STATES | {"credited": "Đã cộng ví", "debited": "Đã trừ ví"}


WARRANTY_OUTCOMES = {"fixed": "Đã sửa", "replaced": "Đã cấp bù", "refunded": "Đã hoàn tiền"}


class Reply(BaseModel):
    reply: str = Field(max_length=4000)
    outcome: str = Field("fixed", max_length=10)
    account: str = Field("", max_length=3000)


def state_json(state):
    return {"state": state, "state_label": LIST_STATES.get(state, state), "tone": STATE_TONES.get(state, "")}


def customer_inputs(row):
    """What the buyer typed at checkout, such as the email that receives a slot."""
    try:
        data = json.loads(row["purchase_data"] or "{}")
    except ValueError:
        return []
    lines = []
    if isinstance(data.get("customer_email"), str):
        lines.append(f"Email slot: {data['customer_email']}")
    if isinstance(data.get("customer_accounts"), list):
        lines.extend(f"Tài khoản: {account}" for account in data["customer_accounts"] if isinstance(account, str))
    return lines


def order_json(row):
    wallet = row["wallet_debit"] is not None
    paid = -row["wallet_debit"] if wallet else row["received_amount"]
    # A Global bot order: paid in USDT cents from its wallet; amount holds its VND value for the books.
    usdt = wallet and row["debit_currency"] == "usdt"
    return {"code": row["code"], "title": row["title"], "inputs": customer_inputs(row), "quantity": row["quantity"],
            "amount": row["amount"], "customer": customer_json(row), **state_json(row["state"]),
            "paid": row["amount"] if usdt else paid, "paid_label": money_label(paid, "usdt" if usdt else "vnd") if paid else "",
            "method": "Ví USDT · bot Global" if usdt else "Ví Telegram" if wallet else "SePay",
            "created": row["created"], "paid_at": row["paid_at"], "cancellable": row["state"] in CANCELLABLE,
            "cancel_requested": bool(row["cancel_requested"]),
            "delivery": row["delivery"] if row["state"] == "fulfilled" else "", "delivered_at": row["delivered_at"]}


def entry_json(row):
    """A row of the list: an order, or money put into or taken from a customer's bot wallet."""
    if not row["entry"]:
        return order_json(row) | {"entry": False}
    paid = row["received_amount"]
    return order_json(row) | {"entry": True, "paid": paid, "cancellable": False, "method": ENTRY_METHODS.get(row["entry"], row["entry"]),
                              "paid_label": money_label(paid, row["entry_currency"]) if paid else ""}


def market_facts(work, db, rows):
    """What the orders alone do not tell: (products among rows sold as "Tài khoản không có sẵn", {code: seller} of the
    orders another seller still has to hand over, which can still be cancelled)."""
    manual = {OWN_PREFIX + row[0] for row in db.execute("SELECT sku FROM products WHERE kind='manual'")}
    with work.market() as market:
        for product_id in {row["product_id"] for row in rows if row["product_id"].startswith(MARKET_PREFIX)}:
            number = product_id.removeprefix(MARKET_PREFIX)
            listing = market.listing(int(number)) if number.isdigit() else None
            if listing and market.supply(listing)[0] == "manual":
                manual.add(product_id)
        return manual, market.ordered(work.account.username)


def with_market(result, row, facts):
    manual, waiting = facts
    return result | {"manual": row["product_id"] in manual,
                     "cancellable": result["cancellable"] or (row["state"] == "supplier_pending" and row["code"] in waiting)}


def tab_counts(db):
    waiting = db.execute(f"SELECT count(*) FROM bank_orders WHERE state IN ({marks(ATTENTION_STATES)})",
                         ATTENTION_STATES).fetchone()[0]
    return {"waiting": waiting, "warranty": db.execute("SELECT count(*) FROM warranty_requests WHERE state='open'").fetchone()[0]}


def filtered(db, view, q, state, buyer, preorders=()):
    """(WHERE clause, parameters) for the order filters. preorders: market products this shop resells that their
    seller hands over by hand."""
    predicates, params = (["t.entry=''"] if view in {"waiting", "preorder"} else []), []
    if view == "waiting":  # orders the shop works on by hand: slots, and any that needs it now
        predicates.append(f"(t.state IN ({marks(ATTENTION_STATES)}) OR instr(t.purchase_data, '\"customer_email\"')>0)")
        params.extend(ATTENTION_STATES)
    elif view == "preorder":  # "Tài khoản không có sẵn": paid first, handed over later
        predicates.append(f"(t.product_id IN (SELECT ? || sku FROM products WHERE kind='manual') OR t.product_id IN ({marks(preorders)}))")
        params.extend((OWN_PREFIX, *preorders))
    term = search_text(q[:100])
    if term:
        fields = ["t.code", "CAST(t.buyer AS TEXT)", "c.display_name", "c.username", "t.title", "t.provider_code",
                  "t.transaction_id"]
        db.create_function("shop_search", 1, lambda value: search_text(value or ""), deterministic=True)
        predicates.append("(" + " OR ".join(f"instr(shop_search({field}),?)>0" for field in fields) + ")")
        params.extend([term] * len(fields))
    if CUSTOMER_ID.fullmatch(buyer):
        predicates.append("t.buyer=?")
        params.append(int(buyer))
    if state in LIST_STATES:
        predicates.append("t.state=?")
        params.append(state)
    return ("WHERE " + " AND ".join(predicates) if predicates else ""), params


def order_rows(db, view, q, state, buyer, page, limit, preorders=()):
    where, params = filtered(db, view, q, state, buyer, preorders)
    size = limit if limit in PAGE_SIZES else PAGE_SIZE
    rows = db.execute(f"{ENTRY_SELECT} {where} ORDER BY t.created DESC, t.code DESC LIMIT ? OFFSET ?",
                      (*params, size + 1, (max(page, 1) - 1) * size)).fetchall()
    return rows[:size], len(rows) > size, where, params


@router.get("/orders")
def orders(work: Workspace = Depends(shop), view: str = "", q: str = "", state: str = "", buyer: str = "",
           page: int = Query(1, ge=1, le=10_000_000), limit: int = PAGE_SIZE):
    sellers, preorders = market_sellers(work, view == "preorder")
    states = STATES if view in {"waiting", "preorder"} else LIST_STATES
    with work.store() as store:
        db = store.db
        rows, more, where, params = order_rows(db, view, q, state, buyer, page, limit, preorders)
        total, done, review = db.execute(f"""
            SELECT count(*), count(CASE WHEN state='fulfilled' THEN 1 END), count(CASE WHEN state='review' THEN 1 END)
            FROM ({ENTRY_SELECT} {where})
        """, params).fetchone()
        customer = None
        if CUSTOMER_ID.fullmatch(buyer):
            found = db.execute("SELECT display_name FROM bot_customers WHERE user_id=?", (int(buyer),)).fetchone()
            customer = {"buyer": int(buyer), "name": found["display_name"] if found else "", "known": found is not None}
        facts = market_facts(work, db, rows)
        return {"rows": [with_market(entry_json(row), row, facts) | {"seller": sellers.get(row["product_id"])} for row in rows], "more": more, "total": total, "fulfilled": done,
                "review": review, "states": states, "counts": tab_counts(db), "customer": customer}


def market_sellers(work, preorders):
    """({market product id: its seller's bot, "" for the admin's source}, market product ids whose seller hands them over by hand, when asked)."""
    with work.market() as market:
        sellers = {MARKET_PREFIX + str(listing["id"]): listing["bot"] for listing in market.listings()}
        manual = [MARKET_PREFIX + str(listing["id"]) for listing in market.resold(work.account.username)
                  if preorders and market.supply(listing)[0] == "manual"]
    return sellers, manual


@router.get("/orders/counts")
def counts(work: Workspace = Depends(shop)):
    with work.store() as store:
        return tab_counts(store.db)


@router.get("/orders/export")
def export(work: Workspace = Depends(shop), view: str = "", q: str = "", state: str = "", buyer: str = "",
           page: int = Query(1, ge=1, le=10_000_000), limit: int = PAGE_SIZE):
    def text_cell(value):  # keep spreadsheet apps from running a cell as a formula
        return "'" + value if value.lstrip(" \r\n\t").startswith(("=", "+", "-", "@")) else value

    def date(stamp):
        return datetime.fromtimestamp(stamp, VN_TIME).strftime("%d/%m/%Y %H:%M") if stamp is not None else "—"

    preorders = market_sellers(work, view == "preorder")[1]
    with work.store() as store:
        rows = order_rows(store.db, view, q, state, buyer, page, limit, preorders)[0]
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("Mã đơn", "Sản phẩm", "Số lượng", "Tổng đơn (VND)", "Khách hàng", "Chat ID", "Trạng thái",
                     "Đã thu (VND)", "Thời điểm thanh toán"))
    for row in rows:
        paid = -row["wallet_debit"] if row["wallet_debit"] is not None else row["received_amount"]
        writer.writerow((row["code"], text_cell(row["title"]), row["quantity"], row["amount"],
                         text_cell(row["display_name"] or row["username"] or ""), row["buyer"],
                         LIST_STATES.get(row["state"], row["state"]),
                         money_label(paid, "usdt") if row["debit_currency"] == "usdt" and paid else paid, date(row["paid_at"])))
    return Response(output.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="don-hang.csv"'})


def order_or_404(db, code):
    row = db.execute(f"{ORDER_SELECT} WHERE t.code=?", (code,)).fetchone() if ORDER_CODE.fullmatch(code) else None
    if row is None:
        fail(404, "Không tìm thấy đơn hàng.")
    return row


@router.get("/orders/{code}")
def order(code: str, work: Workspace = Depends(shop)):
    with work.store() as store:
        row = order_or_404(store.db, code)
        facts = market_facts(work, store.db, [row])
    return with_market(order_json(row), row, facts) | {"seller": market_sellers(work, False)[0].get(row["product_id"]),
                              "transaction_id": row["transaction_id"] or "", "provider_code": row["provider_code"] or "",
                              "delivery": row["delivery"] if row["state"] == "fulfilled" else "",
                              "notified": bool(row["notified"])}


@router.post("/orders/{code}/cancel")
def cancel(code: str, work: Workspace = Depends(shop)):
    with work.store() as store:
        order_or_404(store.db, code)
        if BankOrders(store).request_cancel(code):
            return {}
        # An order another seller still has to hand over: give the shop its market money back; its bot, asking about the
        # order right away, then refunds the customer. A source's API has no way to cancel what was bought there.
        with work.market() as market:
            seller = market.ordered(work.account.username).get(code)
            if not seller or not market.hand_over(seller, work.account.username, code, None):
                fail(409, "Đơn này không còn hủy được: đơn đã giao, đang giao, đã mua ở nguồn hàng hoặc đã hủy.")
        with store.db:
            store.db.execute("UPDATE bank_orders SET checked_after=0 WHERE code=? AND state='supplier_pending'", (code,))
    return {}


@router.post("/orders/{code}/complete")
def complete(code: str, body: Reply, work: Workspace = Depends(shop)):
    """Hand a slot order, or one the source took without returning accounts, over by hand: the text goes to the buyer."""
    delivery = body.reply.replace("\r\n", "\n").strip()
    if not 1 <= len(delivery) <= 3000:
        fail(400, "Nhập nội dung bàn giao cho khách, từ 1 đến 3000 ký tự.")
    with work.store() as store:
        order_or_404(store.db, code)
        if not BankOrders(store).complete_manual(code, delivery):
            fail(409, "Đơn này không còn chờ shop xử lý.")
    return {}


@router.get("/warranty")
def warranty(work: Workspace = Depends(shop), state: str = "open"):
    state = state if state in {"open", "resolved"} else "open"
    sellers = market_sellers(work, False)[0]
    with work.store() as store:
        counts = dict(store.db.execute("SELECT state, count(*) FROM warranty_requests GROUP BY state").fetchall())
        rows = store.db.execute("""
            SELECT w.*, w.buyer AS buyer, c.display_name, c.username, o.title, o.delivery, o.purchase_data, o.state AS order_state, o.product_id,
                coalesce(-debit.delta, o.received_amount) AS paid, coalesce(debit.currency, 'vnd') AS currency
            FROM warranty_requests AS w
            LEFT JOIN bot_customers AS c ON c.user_id=w.buyer LEFT JOIN bank_orders AS o ON o.code=w.order_code
            LEFT JOIN wallet_ledger AS debit ON debit.kind='purchase' AND debit.reference=o.code
            WHERE w.state=? ORDER BY CASE WHEN w.state='open' THEN w.created ELSE -w.created END LIMIT 100
        """, (state,)).fetchall()
        tabs = tab_counts(store.db)
    return {"rows": [{"code": row["code"], "created": row["created"], "order": row["order_code"], "title": row["title"] or "",
                      "inputs": customer_inputs(row), "delivery": row["delivery"] or "", "customer": customer_json(row), "note": row["note"],
                      "photo": bool(row["photo"]), "state": row["state"], "reply": row["reply"] or "",
                      "notified": bool(row["notified"]), "resolved": row["resolved"],
                      "outcome": WARRANTY_OUTCOMES.get(row["outcome"], "Đã xử lý"),
                      "refundable": row["order_state"] == "fulfilled" and bool(row["paid"]), "paid": row["paid"] or 0,
                      "paid_label": money_label(row["paid"] or 0, row["currency"]),
                      "seller": sellers.get(row["product_id"]), "own_stock": (row["product_id"] or "").startswith(OWN_PREFIX)} for row in rows],
            "open": counts.get("open", 0), "resolved": counts.get("resolved", 0), "counts": tabs}


@router.post("/warranty/{code}/reply")
def reply(code: str, body: Reply, work: Workspace = Depends(shop)):
    """Close a request: fixed, replaced with another account, or refunded to the buyer's bot wallet."""
    text = body.reply.replace("\r\n", "\n").strip()
    account = body.account.replace("\r\n", "\n").strip()
    if not 1 <= len(text) <= 1000:
        fail(400, "Nhập nội dung trả lời từ 1 đến 1000 ký tự.")
    if body.outcome not in WARRANTY_OUTCOMES:
        fail(400, "Chọn cách xử lý.")
    if not WARRANTY_CODE.fullmatch(code):
        fail(409, "Yêu cầu này đã được xử lý hoặc không tồn tại.")
    with work.store() as store:
        if body.outcome == "fixed":
            done = store.resolve_warranty(code, text)
        elif body.outcome == "refunded":
            done = BankOrders(store).refund_warranty(code, text)
            order = store.db.execute("SELECT o.code, o.product_id FROM warranty_requests AS w JOIN bank_orders AS o "
                                     "ON o.code=w.order_code WHERE w.code=?", (code,)).fetchone()
            if done and order["product_id"].startswith(MARKET_PREFIX):
                with work.market() as market:  # the money the market still holds for that sale comes back to this shop
                    market.refund_hold(work.account.username, order["code"])
        else:
            done = BankOrders(store).replace_warranty(code, text, account)
    if not done:
        fail(409, {"refunded": "Không hoàn được: yêu cầu đã đóng, đơn chưa giao xong hoặc đã được hoàn.",
                   "replaced": "Không cấp bù được: yêu cầu đã đóng, hoặc kho không còn tài khoản trống (dán tài khoản cấp bù)."
                   }.get(body.outcome, "Yêu cầu này đã được xử lý hoặc không tồn tại."))
    return {}


@router.get("/warranty/{code}/photo")
def photo(code: str, work: Workspace = Depends(shop)):
    with work.store() as store:
        row = store.db.execute("SELECT photo FROM warranty_requests WHERE code=?", (code,)).fetchone()
    if row is None or not row["photo"]:
        fail(404, "Yêu cầu này không có ảnh.")
    token = work.bot_value("BOT_TOKEN")
    try:
        if not token:
            raise ValueError
        body, kind = telegram_photo(token, row["photo"])
    except (OSError, ValueError):
        fail(502, "Không tải được ảnh từ Telegram.")
    return Response(body, media_type=kind)
