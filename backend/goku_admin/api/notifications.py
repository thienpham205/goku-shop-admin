"""What changed in goods this shop sells: the admin's source products, and listings other sellers changed or took off
the market."""

from fastapi import APIRouter, Depends

from app.services.market import SOURCE
from app.services.payments.sepay_orders import BankOrders
from app.services.supplier import MARKET_PREFIX, source_ref

from .context import Workspace, shop

router = APIRouter()
EVENT_HEADINGS = {"added": "Nguồn hàng có gói mới", "renamed": "Sản phẩm đã tự động thay đổi", "price": "Giá nguồn hàng đã thay đổi",
                  "soldout": "Nguồn hàng đã hết hàng", "restock": "Nguồn hàng có hàng lại", "removed": "Nguồn hàng ngừng bán"}
CHANGE_DAYS = 30


@router.get("/notifications")
def notifications(work: Workspace = Depends(shop)):
    account = work.account.username
    with work.market() as market:
        events = market.source.events()
        resold = {listing["id"]: listing for listing in market.resold(account)}
        taken = {listing["sku"]: MARKET_PREFIX + str(number) for number, listing in resold.items() if listing["database"] == SOURCE}
        # the source's own changes already come as catalog events
        changes = [change for change in market.changes(account, days=CHANGE_DAYS, limit=200) if change["database"] != SOURCE]
    with work.store() as store:
        offers, seen, market_seen = BankOrders(store).offers(), work.events_seen(store), work.changes_seen(store)

    def actions(product_id):
        # only goods this shop still resells have a page to open and a sale to stop or resume
        offer = offers.get(product_id)
        return {"ref": source_ref(product_id), "hidden": bool(offer and offer["stock_limit"] == 0)} if product_id else {"ref": None, "hidden": None}

    rows = []
    for number, created, kind, product_id, title, detail, _ in events:
        rows.append({"created": created, "heading": EVENT_HEADINGS.get(kind, kind), "title": title, "text": detail,
                     "seen": number <= seen, **actions(taken.get(product_id))})
    for change in changes:
        removed = change["kind"] == "removed"
        seller = "@" + change["bot"] if change["bot"] else "Seller"
        rows.append({"created": change["created"], "heading": "Sản phẩm chợ đã bị gỡ" if removed else "Sản phẩm chợ đã thay đổi",
                     "title": change["name"],
                     "text": f"Seller {seller} đã gỡ hoặc xóa gói này khỏi chợ." if removed
                     else f'Seller {seller} đã cập nhật: {change["note"]}.',
                     "seen": change["id"] <= market_seen,
                     **actions(None if removed or change["listing_id"] not in resold else MARKET_PREFIX + str(change["listing_id"]))})
    rows.sort(key=lambda row: row["created"], reverse=True)
    return {"events": rows, "unseen": sum(not row["seen"] for row in rows)}


@router.post("/notifications/seen")
def seen(work: Workspace = Depends(shop)):
    with work.market() as market:
        last = market.source.db.execute("SELECT coalesce(max(id), 0) FROM catalog_events").fetchone()[0]
        change = market.db.execute("SELECT coalesce(max(id), 0) FROM changes").fetchone()[0]
    with work.store() as store:
        store.save_settings({"events_seen": last, "changes_seen": change})
    return {}
