"""Tool: what the shop owns against what it owes, and every refund the bot made."""

from datetime import datetime

from fastapi import APIRouter, Depends

from app.bot.navigation import search_text
from app.services.payments.sepay_orders import VN_TIME
from app.services.supplier import CatalogError, fetch_balance

from .common import REVENUE_STATES, customer_json, marks
from .context import Workspace, shop

router = APIRouter()


def supplier_balance(work):
    """The balance at the source in VND, or the reason it could not be read."""
    key = work.bot_value("CANBOSO_API_KEY")
    if not key:
        return None, "Chưa có khóa nguồn hàng trong Cấu hình bot › Nguồn hàng."
    try:
        return fetch_balance(key), ""
    except CatalogError as error:
        return None, str(error)


@router.get("/tools/assets")
def assets(work: Workspace = Depends(shop)):
    today = datetime.now(VN_TIME)
    day = int(datetime(today.year, today.month, today.day, tzinfo=VN_TIME).timestamp())
    month = int(datetime(today.year, today.month, 1, tzinfo=VN_TIME).timestamp())
    with work.store() as store:
        revenue_day, revenue_month, profit_month = store.db.execute(f"""
            SELECT coalesce(sum(CASE WHEN paid_at>=? THEN amount END), 0), coalesce(sum(amount), 0), coalesce(sum(amount-cost), 0)
            FROM bank_orders WHERE state IN ({marks(REVENUE_STATES)}) AND paid_at>=?
        """, (day, *REVENUE_STATES, month)).fetchone()
        wallets = store.db.execute("SELECT coalesce(sum(delta), 0) FROM wallet_ledger").fetchone()[0]
        owed, owed_count = store.db.execute("""
            SELECT coalesce(sum(cost), 0), count(*) FROM bank_orders
            WHERE state IN ('paid', 'sending', 'supplier_pending', 'awaiting_supplier_funds')
        """).fetchone()
    supplier, error = supplier_balance(work)
    return {"supplier": supplier, "error": error, "wallets": wallets, "owed": owed, "owed_count": owed_count,
            "net": supplier - wallets - owed if supplier is not None else None, "rate": work.usdt_rate(),
            "revenue_day": revenue_day, "revenue_month": revenue_month, "profit_month": profit_month}


@router.get("/tools/refunds")
def refunds(work: Workspace = Depends(shop), q: str = ""):
    """Money the bot put back into customer wallets, searchable by order, product or customer."""
    normalized = search_text(q[:100])
    with work.store() as store:
        store.db.create_function("shop_search", 1, lambda value: search_text(value or ""), deterministic=True)
        rows = store.db.execute("""
            SELECT l.reference, l.delta, l.created, l.buyer, o.title, c.display_name, c.username
            FROM wallet_ledger AS l LEFT JOIN bank_orders AS o ON o.code=l.reference
            LEFT JOIN bot_customers AS c ON c.user_id=l.buyer
            WHERE l.kind='refund' AND (?='' OR instr(shop_search(l.reference), ?) > 0 OR instr(shop_search(o.title), ?) > 0
                  OR instr(shop_search(c.display_name), ?) > 0 OR instr(shop_search(c.username), ?) > 0
                  OR instr(CAST(l.buyer AS TEXT), ?) > 0)
            ORDER BY l.id DESC LIMIT 200
        """, (normalized, *[normalized] * 5)).fetchall()
    return [{"created": row["created"], "order": row["reference"], "title": row["title"] or "", "amount": row["delta"],
             "customer": customer_json(row)} for row in rows]
