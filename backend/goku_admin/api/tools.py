"""Tool: what the shop owns against what it owes, and every refund the bot made."""

from datetime import datetime

from fastapi import APIRouter, Depends

from app.bot.navigation import search_text
from app.services.payments.sepay_orders import VN_TIME

from .common import REVENUE_STATES, customer_json, marks, money_label
from .context import Workspace, shop

router = APIRouter()
SNAPSHOTS = """CREATE TABLE IF NOT EXISTS asset_snapshots (
    day TEXT PRIMARY KEY, market INTEGER, wallets INTEGER NOT NULL, owed INTEGER NOT NULL, net INTEGER)"""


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
        vnd_wallets, usdt_wallets = store.db.execute("""
            SELECT coalesce(sum(CASE WHEN currency='vnd' THEN delta END), 0), coalesce(sum(CASE WHEN currency='usdt' THEN delta END), 0)
            FROM wallet_ledger
        """).fetchone()
        # What the shop owes its customers' wallets, the Global bot's USDT wallets counted in VND at the shop's rate.
        wallets = vnd_wallets + usdt_wallets * (work.usdt_rate() or 0) // 100
        owed, owed_count = store.db.execute("""
            SELECT coalesce(sum(cost), 0), count(*) FROM bank_orders
            WHERE state IN ('paid', 'sending', 'supplier_pending', 'awaiting_supplier_funds')
        """).fetchone()
    # The shop buys every product it does not stock itself through the market wallet.
    with work.market() as market:
        balance = market.balance(work.account.username)
    net = balance - wallets - owed
    # shortcut: a day is recorded only when someone opens this page; snapshot from the bot loop if days go missing
    with work.store() as store:
        with store.transaction():
            store.db.execute(SNAPSHOTS)
            store.db.execute("""
                INSERT INTO asset_snapshots VALUES (?, ?, ?, ?, ?) ON CONFLICT(day) DO UPDATE
                SET market=excluded.market, wallets=excluded.wallets, owed=excluded.owed, net=excluded.net
            """, (today.strftime("%Y-%m-%d"), balance, wallets, owed, net))
        history = [dict(row) for row in store.db.execute(
            "SELECT day, market, wallets, owed, net FROM asset_snapshots ORDER BY day DESC LIMIT 60")]
    return {"market": balance, "wallets": wallets, "owed": owed, "owed_count": owed_count,
            "net": net, "rate": work.usdt_rate(), "history": history,
            "revenue_day": revenue_day, "revenue_month": revenue_month, "profit_month": profit_month}


@router.get("/tools/refunds")
def refunds(work: Workspace = Depends(shop), q: str = ""):
    """Money the bot put back into customer wallets, searchable by order, product or customer."""
    normalized = search_text(q[:100])
    with work.store() as store:
        store.db.create_function("shop_search", 1, lambda value: search_text(value or ""), deterministic=True)
        rows = store.db.execute("""
            SELECT l.reference, l.delta, l.currency, l.created, l.buyer, o.title, c.display_name, c.username
            FROM wallet_ledger AS l LEFT JOIN bank_orders AS o ON o.code=l.reference
            LEFT JOIN bot_customers AS c ON c.user_id=l.buyer
            WHERE l.kind='refund' AND (?='' OR instr(shop_search(l.reference), ?) > 0 OR instr(shop_search(o.title), ?) > 0
                  OR instr(shop_search(c.display_name), ?) > 0 OR instr(shop_search(c.username), ?) > 0
                  OR instr(CAST(l.buyer AS TEXT), ?) > 0)
            ORDER BY l.id DESC LIMIT 200
        """, (normalized, *[normalized] * 5)).fetchall()
    rate = work.usdt_rate() or 0
    return [{"created": row["created"], "order": row["reference"], "title": row["title"] or "",
             "amount": row["delta"] if row["currency"] == "vnd" else row["delta"] * rate // 100,
             "label": money_label(row["delta"], row["currency"]), "customer": customer_json(row)} for row in rows]
