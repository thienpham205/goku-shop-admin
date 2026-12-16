"""Changes the source made to products the shop sells."""

from contextlib import closing

from fastapi import APIRouter, Depends

from app.services.payments.sepay_orders import BankOrders
from app.services.supplier import sale_cost, source_ref

from .common import open_catalog, read_catalog
from .context import Workspace, shop

router = APIRouter()
EVENT_LABELS = {"added": "Gói mới", "renamed": "Đổi tên", "price": "Đổi giá", "soldout": "Hết hàng",
                "restock": "Có hàng lại", "removed": "Ngừng bán"}


@router.get("/notifications")
def notifications(work: Workspace = Depends(shop)):
    current = {product.product_id: product for product in read_catalog(work.database)[1]}
    with work.store() as store:
        offers = BankOrders(store).offers()
    with closing(open_catalog(work.database)) as catalog:
        events, unseen = catalog.events(), catalog.unseen()
    rows = []
    for _, created, kind, product_id, title, detail, seen in events:
        product, offer = current.get(product_id), offers.get(product_id)
        rows.append({"created": created, "kind": EVENT_LABELS.get(kind, kind), "title": title, "detail": detail,
                     "seen": bool(seen), "ref": source_ref(product_id) if product else None,
                     # only products the bot can deliver have a sale to stop or resume
                     "hidden": bool(offer and offer["stock_limit"] == 0) if product and sale_cost(product) is not None else None})
    return {"events": rows, "unseen": unseen}


@router.post("/notifications/seen")
def seen(work: Workspace = Depends(shop)):
    with closing(open_catalog(work.database)) as catalog:
        catalog.mark_seen()
    return {}
