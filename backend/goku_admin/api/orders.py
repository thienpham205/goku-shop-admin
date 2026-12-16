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
from app.services.payments.sepay_orders import CANCELLABLE, STATES, VN_TIME, BankOrders
from app.services.supplier import MARKET_PREFIX, OWN_PREFIX

from .common import (ATTENTION_STATES, CUSTOMER_ID, PAGE_SIZE, STATE_TONES, customer_json, fail, marks,
                     telegram_photo)
from .context import Workspace, shop

router = APIRouter()
ORDER_CODE = re.compile(r"TMS[0-9A-F]{12}")
WARRANTY_CODE = re.compile(r"WRM[0-9A-F]{12}")
PAGE_SIZES = (40, 100, 200, 500)
ORDER_SELECT = """
    SELECT t.*, c.display_name, c.username, debit.delta AS wallet_debit
    FROM bank_orders AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer
    LEFT JOIN wallet_ledger AS debit ON debit.kind='purchase' AND debit.reference=t.code
"""


WARRANTY_OUTCOMES = {"fixed": "Đã sửa", "replaced": "Đã cấp bù", "refunded": "Đã hoàn tiền"}


class Reply(BaseModel):
    reply: str = Field(max_length=4000)
    outcome: str = Field("fixed", max_length=10)
    account: str = Field("", max_length=3000)


def state_json(state):
    return {"state": state, "state_label": STATES.get(state, state), "tone": STATE_TONES.get(state, "")}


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
    return {"code": row["code"], "title": row["title"], "inputs": customer_inputs(row), "quantity": row["quantity"],
            "amount": row["amount"], "customer": customer_json(row), **state_json(row["state"]),
            "paid": -row["wallet_debit"] if wallet else row["received_amount"], "method": "Ví Telegram" if wallet else "SePay",
            "created": row["created"], "paid_at": row["paid_at"], "cancellable": row["state"] in CANCELLABLE,
            "cancel_requested": bool(row["cancel_requested"])}


def tab_counts(db):
    waiting = db.execute(f"SELECT count(*) FROM bank_orders WHERE state IN ({marks(ATTENTION_STATES)})",
                         ATTENTION_STATES).fetchone()[0]
    return {"waiting": waiting, "warranty": db.execute("SELECT count(*) FROM warranty_requests WHERE state='open'").fetchone()[0]}


def filtered(db, view, q, state, buyer):
    """(WHERE clause, parameters) for the order filters."""
    predicates, params = [], []
    if view == "waiting":
        predicates.append(f"t.state IN ({marks(ATTENTION_STATES)})")
        params.extend(ATTENTION_STATES)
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
    if state in STATES:
        predicates.append("t.state=?")
        params.append(state)
    return ("WHERE " + " AND ".join(predicates) if predicates else ""), params


def order_rows(db, view, q, state, buyer, page, limit):
    where, params = filtered(db, view, q, state, buyer)
    size = limit if limit in PAGE_SIZES else PAGE_SIZE
    rows = db.execute(f"{ORDER_SELECT} {where} ORDER BY t.created DESC, t.rowid DESC LIMIT ? OFFSET ?",
                      (*params, size + 1, (max(page, 1) - 1) * size)).fetchall()
    return rows[:size], len(rows) > size, where, params


@router.get("/orders")
def orders(work: Workspace = Depends(shop), view: str = "", q: str = "", state: str = "", buyer: str = "",
           page: int = Query(1, ge=1, le=10_000_000), limit: int = PAGE_SIZE):
    with work.store() as store:
        db = store.db
        rows, more, where, params = order_rows(db, view, q, state, buyer, page, limit)
        total, done, review = db.execute(f"""
            SELECT count(*), count(CASE WHEN t.state='fulfilled' THEN 1 END), count(CASE WHEN t.state='review' THEN 1 END)
            FROM bank_orders AS t LEFT JOIN bot_customers AS c ON c.user_id=t.buyer {where}
        """, params).fetchone()
        customer = None
        if CUSTOMER_ID.fullmatch(buyer):
            found = db.execute("SELECT display_name FROM bot_customers WHERE user_id=?", (int(buyer),)).fetchone()
            customer = {"buyer": int(buyer), "name": found["display_name"] if found else "", "known": found is not None}
        return {"rows": [order_json(row) for row in rows], "more": more, "total": total, "fulfilled": done,
                "review": review, "states": STATES, "counts": tab_counts(db), "customer": customer}


@router.get("/orders/export")
def export(work: Workspace = Depends(shop), view: str = "", q: str = "", state: str = "", buyer: str = "",
           page: int = Query(1, ge=1, le=10_000_000), limit: int = PAGE_SIZE):
    def text_cell(value):  # keep spreadsheet apps from running a cell as a formula
        return "'" + value if value.lstrip(" \r\n\t").startswith(("=", "+", "-", "@")) else value

    def date(stamp):
        return datetime.fromtimestamp(stamp, VN_TIME).strftime("%d/%m/%Y %H:%M") if stamp is not None else "—"

    with work.store() as store:
        rows = order_rows(store.db, view, q, state, buyer, page, limit)[0]
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("Mã đơn", "Sản phẩm", "Số lượng", "Tổng đơn (VND)", "Khách hàng", "Chat ID", "Trạng thái",
                     "Đã thu (VND)", "Thời điểm thanh toán"))
    for row in rows:
        paid = -row["wallet_debit"] if row["wallet_debit"] is not None else row["received_amount"]
        writer.writerow((row["code"], text_cell(row["title"]), row["quantity"], row["amount"],
                         text_cell(row["display_name"] or row["username"] or ""), row["buyer"],
                         STATES.get(row["state"], row["state"]), paid, date(row["paid_at"])))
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
    return order_json(row) | {"transaction_id": row["transaction_id"] or "", "provider_code": row["provider_code"] or "",
                              "delivery": row["delivery"] if row["state"] == "fulfilled" else "",
                              "notified": bool(row["notified"])}


@router.post("/orders/{code}/cancel")
def cancel(code: str, work: Workspace = Depends(shop)):
    with work.store() as store:
        order_or_404(store.db, code)
        if not BankOrders(store).request_cancel(code):
            fail(409, "Đơn này không còn hủy được: đơn đã giao, đang giao hoặc đã hủy.")
    return {}


@router.post("/orders/{code}/complete")
def complete(code: str, body: Reply, work: Workspace = Depends(shop)):
    """Hand a slot order over by hand: what the shop did goes to the buyer as the delivery."""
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
    with work.store() as store:
        counts = dict(store.db.execute("SELECT state, count(*) FROM warranty_requests GROUP BY state").fetchall())
        rows = store.db.execute("""
            SELECT w.*, w.buyer AS buyer, c.display_name, c.username, o.title, o.delivery, o.state AS order_state, o.product_id,
                coalesce(-debit.delta, o.received_amount) AS paid FROM warranty_requests AS w
            LEFT JOIN bot_customers AS c ON c.user_id=w.buyer LEFT JOIN bank_orders AS o ON o.code=w.order_code
            LEFT JOIN wallet_ledger AS debit ON debit.kind='purchase' AND debit.reference=o.code
            WHERE w.state=? ORDER BY w.created DESC LIMIT 100
        """, (state,)).fetchall()
        tabs = tab_counts(store.db)
    return {"rows": [{"code": row["code"], "created": row["created"], "order": row["order_code"], "title": row["title"] or "",
                      "delivery": row["delivery"] or "", "customer": customer_json(row), "note": row["note"],
                      "photo": bool(row["photo"]), "state": row["state"], "reply": row["reply"] or "",
                      "notified": bool(row["notified"]), "resolved": row["resolved"],
                      "outcome": WARRANTY_OUTCOMES.get(row["outcome"], "Đã xử lý"),
                      "refundable": row["order_state"] == "fulfilled" and bool(row["paid"]), "paid": row["paid"] or 0,
                      "own_stock": (row["product_id"] or "").startswith(OWN_PREFIX)} for row in rows],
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
