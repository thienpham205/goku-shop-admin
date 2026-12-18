"""Revenue, profit and order counts by day of a month or by month of a year."""

from datetime import datetime
import re

from fastapi import APIRouter, Depends

from app.services.payments.sepay_orders import VN_TIME

from .common import REVENUE_STATES, marks
from .context import Workspace, shop

router = APIRouter()


@router.get("/revenue")
def revenue(work: Workspace = Depends(shop), mode: str = "day", month: str = "", source: str = ""):
    """source=market counts only what the shop resold from the market, so profit is its margin over the market price."""
    only = "AND product_id GLOB 'mkt:*'" if source == "market" else ""
    today = datetime.now(VN_TIME)
    match = re.fullmatch(r"(20[0-9]{2})-(0[1-9]|1[0-2])", month)
    year, number = (int(match[1]), int(match[2])) if match else (today.year, today.month)
    if mode != "month":
        mode = "day"
        start = datetime(year, number, 1, tzinfo=VN_TIME)
        end = datetime(year + number // 12, number % 12 + 1, 1, tzinfo=VN_TIME)
        buckets = [f"{day:02d}" for day in range(1, (end - start).days + 1)]
        labels = [f"{int(day)}/{number}/{year}" for day in buckets]
        bucket, period = "%d", f"tháng {number:02d}/{year}"
    else:
        start, end = datetime(year, 1, 1, tzinfo=VN_TIME), datetime(year + 1, 1, 1, tzinfo=VN_TIME)
        buckets = [f"{m:02d}" for m in range(1, 13)]
        labels = [f"T{m}" for m in range(1, 13)]
        bucket, period = "%m", f"năm {year}"
    with work.store() as store:
        rows = {row[0]: row[1:] for row in store.db.execute(f"""
            SELECT strftime(?, paid_at + 25200, 'unixepoch'), sum(amount), sum(amount - cost), count(*), sum(quantity)
            FROM bank_orders WHERE state IN ({marks(REVENUE_STATES)}) AND paid_at >= ? AND paid_at < ? {only} GROUP BY 1
        """, (bucket, *REVENUE_STATES, int(start.timestamp()), int(end.timestamp())))}
        products = [{"title": row[0], "revenue": row[1], "profit": row[2], "orders": row[3], "sold": row[4]}
                    for row in store.db.execute(f"""
            SELECT max(title), sum(amount), sum(amount - cost), count(*), sum(quantity)
            FROM bank_orders WHERE state IN ({marks(REVENUE_STATES)}) AND paid_at >= ? AND paid_at < ? {only}
            GROUP BY product_id ORDER BY 2 DESC LIMIT 50
        """, (*REVENUE_STATES, int(start.timestamp()), int(end.timestamp())))]
        # what the shop earned in the period on goods it resold from the market: its bot price over the market price
        market_profit = store.db.execute(f"""
            SELECT coalesce(sum(amount - cost), 0) FROM bank_orders
            WHERE state IN ({marks(REVENUE_STATES)}) AND paid_at >= ? AND paid_at < ? AND product_id GLOB 'mkt:*'
        """, (*REVENUE_STATES, int(start.timestamp()), int(end.timestamp()))).fetchone()[0]
        lifetime, lifetime_profit = store.db.execute(f"""
            SELECT coalesce(sum(amount), 0), coalesce(sum(amount - cost), 0) FROM bank_orders WHERE state IN ({marks(REVENUE_STATES)}) {only}
        """, REVENUE_STATES).fetchone()
    empty = (0, 0, 0, 0)
    points = [{"label": label, "revenue": rows.get(key, empty)[0], "profit": rows.get(key, empty)[1],
               "orders": rows.get(key, empty)[2], "sold": rows.get(key, empty)[3]} for key, label in zip(buckets, labels)]
    return {"mode": mode, "month": f"{year}-{number:02d}", "period": period, "points": points, "lifetime": lifetime, "lifetime_profit": lifetime_profit, "products": products,
            "market_profit": market_profit, "sold": sum(point["sold"] for point in points),
            "revenue": sum(point["revenue"] for point in points), "profit": sum(point["profit"] for point in points),
            "orders": sum(point["orders"] for point in points)}
