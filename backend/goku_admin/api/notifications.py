"""What changed in goods this shop sells: the admin's source products, and listings other sellers changed or took off
the market; and money put into or taken from its market wallet."""

import json
import re

from fastapi import APIRouter, Depends

from app.services.market import SOURCE
from app.services.payments.sepay_orders import BankOrders
from app.services.supplier import MARKET_PREFIX, source_ref

from .common import vnd
from .context import Workspace, shop

router = APIRouter()
EVENT_HEADINGS = {"soldout": "Nguồn hàng đã hết hàng", "restock": "Nguồn hàng có hàng lại", "removed": "Nguồn hàng ngừng bán"}
OLD_NOTE = re.compile(r"(Tên|Giá chợ|Giá tối thiểu treo): (.*?) → (.*?)(?= · (?:Giá chợ|Giá tối thiểu treo|Đổi mô tả)|$)")


def change_detail(change):
    """[[what, before, after], ...]; changes logged before both texts were kept only have their note."""
    detail = json.loads(change["detail"])
    if not detail:
        detail = [list(found) for found in OLD_NOTE.findall(change["note"])]
        if change["note"].endswith("Đổi mô tả"):
            detail.append(["Mô tả", None, None])
    return detail


@router.get("/notifications")
def notifications(work: Workspace = Depends(shop)):
    account = work.account.username
    with work.market() as market:
        events, changes, wallet = work.news(market)
        resold = {listing["id"]: listing for listing in market.resold(account)}
        taken = {listing["sku"]: MARKET_PREFIX + str(number) for number, listing in resold.items() if listing["database"] == SOURCE}
    with work.store() as store:
        offers, seen, market_seen = BankOrders(store).offers(), work.events_seen(store), work.changes_seen(store)
        wallet_seen = work.wallet_seen(store)

    def actions(product_id):
        # only goods this shop still resells have a page to open and a sale to stop or resume
        offer = offers.get(product_id)
        return {"ref": source_ref(product_id), "hidden": bool(offer and offer["stock_limit"] == 0)} if product_id else {"ref": None, "hidden": None}

    rows = []
    for number, created, kind, product_id, title, detail, _ in events:
        rows.append({"created": created, "heading": EVENT_HEADINGS[kind], "text": f"{title} · {detail}", "title": title,
                     "seller": "", "changes": [], "seen": number <= seen, **actions(taken.get(product_id))})
    for change in changes:
        removed = change["kind"] == "removed"
        seller, name = "Seller @" + change["bot"] if change["bot"] else "Nguồn hàng", change["name"]
        detail = [] if removed else change_detail(change)
        listing = resold.get(change["listing_id"])
        own = {"Tên": listing["own_name"], "Mô tả": listing["own_description"], "Hướng dẫn sử dụng": listing["guide"]} if listing else {}
        if removed:
            heading, text = "Sản phẩm chợ đã bị gỡ", f'{seller} đã gỡ hoặc xóa "{name}" khỏi chợ.'
        elif any(own.get(what) for what, _, _ in detail):
            heading, text = "Sản phẩm chợ đã thay đổi", f'{seller} đã cập nhật "{name}". Bot của bạn giữ phần bạn tự đặt.'
        else:
            heading = "Sản phẩm đã tự động cập nhật"
            text = f'{seller} đã thay đổi nội dung của "{name}". Các nội dung thay đổi đã được tự động cập nhật vào sản phẩm của bạn.'
        rows.append({"created": change["created"], "heading": heading, "text": text, "title": name,
                     "seller": change["bot"] or "", "changes": detail, "seen": change["id"] <= market_seen,
                     **actions(None if removed or change["listing_id"] not in resold else MARKET_PREFIX + str(change["listing_id"]))})
    for entry in wallet:
        heading, done = ("Ví chợ được cộng tiền", "cộng {} vào") if entry["delta"] > 0 else ("Ví chợ bị trừ tiền", "trừ {} khỏi")
        rows.append({"created": entry["created"], "heading": heading, "title": "", "seller": "", "changes": [],
                     "text": f"Đã {done.format(vnd(abs(entry['delta'])))} ví chợ của bạn." + (f" Lý do: {entry['note']}" if entry["note"] else ""),
                     "seen": entry["id"] <= wallet_seen, **actions(None)})
    rows.sort(key=lambda row: row["created"], reverse=True)
    return {"events": rows[:200], "unseen": sum(not row["seen"] for row in rows)}


@router.post("/notifications/seen")
def seen(work: Workspace = Depends(shop)):
    with work.market() as market:
        last = market.source.db.execute("SELECT coalesce(max(id), 0) FROM catalog_events").fetchone()[0]
        change = market.db.execute("SELECT coalesce(max(id), 0) FROM changes").fetchone()[0]
        entry = market.db.execute("SELECT coalesce(max(id), 0) FROM ledger").fetchone()[0]
    with work.store() as store:
        store.save_settings({"events_seen": last, "changes_seen": change, "wallet_seen": entry})
    return {}
