"""Changes the admin's source made to its products, which every shop finds on the market."""

from fastapi import APIRouter, Depends

from app.services.market import SOURCE
from app.services.payments.sepay_orders import BankOrders
from app.services.supplier import MARKET_PREFIX, source_ref

from .context import Workspace, shop

router = APIRouter()
EVENT_LABELS = {"added": "Gói mới", "renamed": "Đổi tên", "price": "Đổi giá", "soldout": "Hết hàng",
                "restock": "Có hàng lại", "removed": "Ngừng bán"}


@router.get("/notifications")
def notifications(work: Workspace = Depends(shop)):
    with work.market() as market:
        events = market.source.events()
        taken = {listing["sku"]: MARKET_PREFIX + str(listing["id"])
                 for listing in market.resold(work.account.username) if listing["database"] == SOURCE}
    with work.store() as store:
        offers, seen = BankOrders(store).offers(), work.events_seen(store)
    rows = []
    for number, created, kind, product_id, title, detail, _ in events:
        taken_id = taken.get(product_id)
        offer = offers.get(taken_id)
        rows.append({"created": created, "kind": EVENT_LABELS.get(kind, kind), "title": title, "detail": detail,
                     "seen": number <= seen, "ref": source_ref(taken_id) if taken_id else None,
                     # only goods this shop took from the market have a sale to stop or resume
                     "hidden": bool(offer and offer["stock_limit"] == 0) if taken_id else None})
    return {"events": rows, "unseen": sum(not row["seen"] for row in rows)}


@router.post("/notifications/seen")
def seen(work: Workspace = Depends(shop)):
    with work.market() as market:
        last = market.source.db.execute("SELECT coalesce(max(id), 0) FROM catalog_events").fetchone()[0]
    with work.store() as store:
        store.save_settings({"events_seen": last})
    return {}
