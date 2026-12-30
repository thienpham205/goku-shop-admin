"""Chợ: own stock sellers list for each other, what the shop took into its bot, and the market wallet."""

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.bot.navigation import BRAND_KEYS, BRANDS, product_brand
from app.services.market import DEPOSIT_METHODS, DEPOSIT_STATES, FEE, FEE_DAYS, LEDGER_KINDS, SOURCE, WITHDRAWAL_STATES
from app.services.payments.binance import ADDRESS, PAY_ID, usdt_label, usdt_units
from app.services.payments.sepay_orders import BankOrders, margin_price
from app.services.shop import HANDMADE
from app.services.supplier import MARKET_PREFIX, source_ref

from .common import (
    REVENUE_STATES, check_usdt_floor, fail, marks, own_products, parse_details, parse_margin, parse_name, parse_price, parse_usdt,
    stock_json,
)
from .context import Workspace, shop, workspace

router = APIRouter()


DEPOSIT_TONES = {"pending": "progress", "approved": "success", "rejected": "attention", "paid": "success"}
PAYOUT_ADDRESS = {"bep20": ADDRESS, "binance_pay": PAY_ID}
TXID = {"bep20": re.compile(r"(?:0x)?[0-9a-fA-F]{64}"), "binance_pay": re.compile(r"[A-Za-z0-9_-]{4,128}")}


class Deposit(BaseModel):
    method: str = Field(max_length=20)
    amount: str = Field(max_length=40)
    txid: str = Field(max_length=200)


class FeePayment(BaseModel):
    txid: str = Field(max_length=200)


class HoldRelease(BaseModel):
    """One held order by its code, or every held order bought from one seller."""
    code: str = Field("", max_length=40)
    seller: str = Field("", max_length=64)


class HandOver(BaseModel):
    """A waiting "manual" order the seller hands over (delivery), or cancels to refund the reseller."""
    reseller: str = Field(max_length=64)
    code: str = Field(max_length=40)
    delivery: str = Field("", max_length=20000)
    cancel: bool = False


class Withdrawal(BaseModel):
    method: str = Field(max_length=20)
    address: str = Field(max_length=100)
    amount: str = Field(max_length=40)


def ledger_label(row):
    """A market wallet entry's kind; money the operator took by hand is not a withdrawal the account asked for."""
    by_hand = row["kind"] == "withdrawal" and not row["reference"].startswith("withdrawal:")
    return "Trừ ví chợ" if by_hand else LEDGER_KINDS[row["kind"]]


def withdrawal_json(row):
    return {"id": row["id"], "account": row["account"], "method": row["method"], "method_label": DEPOSIT_METHODS[row["method"]],
            "address": row["address"], "usdt": usdt_label(row["usdt_units"]), "amount": row["amount"],
            "state": row["state"], "state_label": WITHDRAWAL_STATES[row["state"]], "tone": DEPOSIT_TONES[row["state"]],
            "txid": row["txid"], "note": row["note"], "created": row["created"]}


def deposit_json(row):
    return {"id": row["id"], "account": row["account"], "method": row["method"], "method_label": DEPOSIT_METHODS[row["method"]],
            "txid": row["txid"], "usdt": usdt_label(row["usdt_units"]), "amount": row["amount"],
            "state": row["state"], "tone": DEPOSIT_TONES[row["state"]], "fee": bool(row["fee"]),
            "state_label": "Đã nhận phí" if row["fee"] and row["state"] == "approved" else DEPOSIT_STATES[row["state"]],
            "note": row["note"], "created": row["created"]}


class Resale(BaseModel):
    price: str = Field("", max_length=40)
    usdt_price: str = Field("", max_length=20)
    featured: bool = False
    # auto_update: the bot follows the seller's name and description; otherwise it keeps the ones given here
    auto_update: bool = True
    name: str = Field("", max_length=1000)
    description: str = ""
    trust: bool = False
    # the bot price follows the market price instead of price: "percent" or "amount" (VND) over it, see parse_margin
    margin_kind: str = Field("", max_length=10)
    margin: str = Field("", max_length=20)


class Listing(BaseModel):
    sku: str = Field(max_length=40)
    price: str = Field(max_length=40)
    min_price: str = Field(max_length=40)


class ListingChange(BaseModel):
    """The seller's own product as other sellers see it on the market."""
    name: str = Field(max_length=1000)
    price: str = Field(max_length=40)
    min_price: str = Field(max_length=40)
    kind: str = Field("account", max_length=10)
    description: str = ""
    guide: str = ""


class ResaleChange(BaseModel):
    """How this shop shows a listing it resells: its own name, brand, description, guide and bot price."""
    name: str = Field("", max_length=1000)
    category: str = Field("", max_length=200)
    description: str = ""
    guide: str = ""
    price: str = Field("", max_length=40)
    usdt_price: str = Field("", max_length=20)
    trust: bool = False
    margin_kind: str = Field("", max_length=10)
    margin: str = Field("", max_length=20)


def listing_json(market, listing):
    brand = listing["category"] if listing["category"] in BRAND_KEYS else BRANDS[product_brand(listing["name"])]
    kind, count = market.supply(listing)
    return {"id": listing["id"], "seller": listing["seller"], "bot": listing["bot"],
            # a source product's code would tell shops which supplier the admin buys from
            "sku": None if listing["database"] == SOURCE else listing["sku"],
            "name": listing["name"], "description": listing["description"], "brand": brand, "price": listing["price"],
            "min_price": listing["min_price"], "updated": listing["updated"], "stock": stock_json(count),
            "source": listing["database"] == SOURCE,
            "kind": kind,  # "slot": the buyer leaves an email; "manual": "Tài khoản không có sẵn"
            # the seller hands each order over by hand
            "manual": kind in HANDMADE and listing["database"] != SOURCE}


def parse_listing_prices(body):
    price, min_price = parse_price(body.price), parse_price(body.min_price)
    if min_price < price:
        raise ValueError("Giá tối thiểu treo cần bằng hoặc cao hơn giá chợ.")
    return price, min_price


def bot_name(work):
    return work.workspace_name()[1] or work.account.username


@router.get("/market/listings")
def listings(work: Workspace = Depends(shop)):
    """Every listing, marked when it is this shop's own or already resold, with how many accounts its seller sold."""
    account = work.account.username
    with work.market() as market:
        resold = {listing["id"] for listing in market.resold(account)}
        source = account not in market.source_off()
        sold = dict(market.db.execute("SELECT seller, sum(quantity) FROM trades WHERE state='done' GROUP BY seller").fetchall())
        return [listing_json(market, listing) | {"resold": listing["id"] in resold, "mine": listing["seller"] == account,
                                                 "seller_sold": sold.get(listing["seller"], 0)}
                for listing in market.listings() if not listing["hidden"] and (source or listing["database"] != SOURCE)]


@router.get("/market/mine")
def mine(work: Workspace = Depends(shop)):
    account = work.account.username
    with work.market() as market, work.store() as store:
        resellers = market.resellers()
        rows = []
        for listing in market.listings():
            if listing["seller"] != account:
                continue
            row = store.product(listing["sku"])
            rows.append(listing_json(market, listing) | {"resellers": resellers.get(listing["id"], []), "own": row and {
                "name": row["name"], "price": row["price"], "kind": row["kind"], "description": row["description"],
                "guide": row["guide"]}})
        listed = {row["sku"] for row in rows}
        choices = [{"sku": row["sku"], "name": row["name"], "price": row["price"]}
                   for row in own_products(store)[1].values() if row["sku"] not in listed]
    return {"listings": rows, "choices": choices}


@router.get("/market/reselling")
def reselling(work: Workspace = Depends(shop)):
    with work.market() as market, work.store() as store:
        orders = BankOrders(store)
        orders.follow_market(market.products(work.account.username))
        rows = []
        for listing in market.resold(work.account.username):
            product_id = MARKET_PREFIX + str(listing["id"])
            offer = orders.offer(product_id)
            count, revenue = store.db.execute(f"""
                SELECT count(*), coalesce(sum(amount), 0) FROM bank_orders WHERE product_id=? AND state IN ({marks(REVENUE_STATES)})
            """, (product_id, *REVENUE_STATES)).fetchone()
            rows.append(listing_json(market, listing) | {
                "ref": source_ref(product_id), "sale_price": offer["sale_price"] if offer else None,
                "usdt_price": offer["usdt_price"] if offer else None, "margin": offer["margin"] if offer else None,
                "orders": count, "revenue": revenue,
                "display_name": listing["own_name"] or listing["name"],
                "trust": bool(listing["trust"]),
                "own": {"name": listing["own_name"] or "", "category": listing["own_category"] or "",
                        "description": listing["own_description"] or "", "guide": listing["guide"] or ""}}
                        | ({"brand": listing["own_category"]} if listing["own_category"] in BRAND_KEYS else {}))
    return rows


@router.get("/market/wallet")
def wallet(work: Workspace = Depends(shop)):
    account = work.account.username
    with work.market() as market:
        market.release(due_only=True)
        totals = dict(market.db.execute("SELECT kind, sum(delta) FROM ledger WHERE account=? GROUP BY kind", (account,)))
        withdrawals = market.withdrawals(account)
        return {"balance": market.balance(account), "held": market.held(account), "hold": market.hold_settings(),
                "trusted": account in market.trusted(), "sales": totals.get("sale", 0),
                "purchases": -(totals.get("purchase", 0) + totals.get("refund", 0)),
                "history": [{"created": row["created"], "kind": ledger_label(row), "delta": row["delta"],
                             "note": row["note"] or row["reference"]} for row in market.history(account)],
                "deposit": market.deposit_settings(), "deposits": [deposit_json(row) for row in market.deposits(account)],
                "withdrawals": [withdrawal_json(row) for row in withdrawals],
                "payout": work.bot_value("MARKET_BEP20_ADDRESS"),
                "withdrawing": sum(row["amount"] for row in withdrawals if row["state"] == "pending")}


TRADE_STATES = {"taking": "Chờ người bán giao", "done": "Hoàn tất", "failed": "Thất bại · đã hoàn"}


@router.get("/market/trades")
def trades(work: Workspace = Depends(shop)):
    """What this shop bought from the market and sold through it, with the profit on what it resold, and its market
    balance (and money still held from its sales) right after each trade."""
    account = work.account.username
    with work.market() as market, work.store() as store:
        rows = market.trades(account)
        codes = [row["code"] for row in rows if row["reseller"] == account]
        sold = dict(store.db.execute(f"SELECT code, amount FROM bank_orders WHERE code IN ({marks(codes)})", codes)
                    .fetchall()) if codes else {}
        bots = {(row["listing_id"], row["reseller"]): (row["bot"], row["trust"]) for row in market.db.execute("SELECT * FROM resales")}
        sellers = {row["id"]: row["bot"] for row in market.listings()}
        trusted = set(market.trusted())
        after = {}
        for row in rows:
            reference = f"{row['reseller']}:{row['code']}"
            last = market.db.execute("SELECT max(id) FROM ledger WHERE account=? AND reference=?", (account, reference)).fetchone()[0]
            balance = market.db.execute("SELECT sum(delta) FROM ledger WHERE account=? AND id<=?", (account, last)).fetchone()[0]
            held = market.db.execute("""
                SELECT coalesce(sum(h.amount), 0) FROM holds AS h JOIN trades AS t ON h.reference = t.reseller || ':' || t.code
                WHERE h.seller=? AND t.created<=? AND (h.settled IS NULL OR h.settled>?)
            """, (account, row["created"], row["created"])).fetchone()[0]
            after[reference] = (balance, held)
    result = []
    for row in rows:
        buying = row["reseller"] == account
        amount = sold.get(row["code"]) if buying else None
        bot, trust = bots.get((row["listing_id"], row["reseller"]), (row["reseller"], 0))
        balance, held = after[f"{row['reseller']}:{row['code']}"]
        result.append({"code": row["code"], "name": row["name"], "quantity": row["quantity"], "cost": row["cost"],
                       "email": row["email"], "created": row["created"], "role": "Nhập" if buying else "Bán", "state": row["state"],
                       "state_label": TRADE_STATES[row["state"]],
                       "other": row["seller"] if buying else row["reseller"], "sale": amount,
                       "seller_bot": sellers.get(row["listing_id"], row["seller"]), "buyer_bot": bot,
                       "trusted": bool(trust) or row["seller"] in trusted,
                       "profit": amount - row["cost"] if buying and amount is not None and row["state"] == "done" else None,
                       "held": row["held"] or 0, "hold_state": row["hold_state"] or "",
                       "balance_after": balance, "held_after": held})
    done = [row for row in result if row["profit"] is not None]
    return {"rows": result, "profit": sum(row["profit"] for row in done),
            "sales": sum(row["cost"] for row in result if row["role"] == "Bán" and row["state"] == "done")}


@router.get("/market/waiting")
def waiting(work: Workspace = Depends(shop)):
    """Resellers' orders of this shop's "manual" and slot products, waiting for it to hand them over by hand."""
    with work.market() as market:
        bots = {(row["listing_id"], row["reseller"]): row["bot"] for row in market.db.execute("SELECT * FROM resales")}
        return [{"reseller": row["reseller"], "bot": bots.get((row["listing_id"], row["reseller"]), row["reseller"]),
                 "code": row["code"], "name": row["name"], "quantity": row["quantity"], "cost": row["cost"],
                 "email": row["email"], "created": row["created"]} for row in market.waiting(work.account.username)]


@router.post("/market/waiting")
def hand_over(body: HandOver, work: Workspace = Depends(shop)):
    """Hand a waiting order over, or cancel it: the reseller's bot then delivers to, or refunds, its customer."""
    delivery = None if body.cancel else body.delivery.strip()
    if delivery == "":
        fail(400, "Nhập tài khoản giao cho khách.")
    with work.market() as market:
        if not market.hand_over(work.account.username, body.reseller, body.code, delivery):
            fail(409, "Đơn này không còn chờ giao.")
    return {}


HOLD_STATES = {"held": "Đang hold", "released": "Đã release", "refunded": "Đã refund"}


@router.get("/market/holds")
def holds(work: Workspace = Depends(shop), side: str = "bought"):
    """Orders this shop bought from other sellers whose payment is partly held for the warranty period; with
    side=sold, its own sales to other sellers whose money the market still holds for it."""
    with work.market() as market:
        market.release(due_only=True)
        rows = market.db.execute(f"""
            SELECT t.code, t.name, t.seller, coalesce(l.bot, t.seller) AS bot, coalesce(r.bot, t.reseller) AS buyer_bot,
                   t.quantity, t.cost, t.created, h.amount, h.release_at, h.state, h.settled, h.months, h.done, h.paid AS released
            FROM trades AS t JOIN holds AS h ON h.reference = t.reseller || ':' || t.code
            LEFT JOIN listings AS l ON l.id = t.listing_id
            LEFT JOIN resales AS r ON r.listing_id = t.listing_id AND r.reseller = t.reseller
            WHERE {"t.seller" if side == "sold" else "t.reseller"}=? ORDER BY t.created DESC, t.rowid DESC LIMIT 1000
        """, (work.account.username,)).fetchall()
    # paid: what the seller got at once; released: the held part paid out since; left: what is still held
    return [dict(row) | {"paid": row["cost"] - row["amount"], "state_label": HOLD_STATES[row["state"]],
                         "left": row["amount"] - row["released"] if row["state"] == "held" else 0,
                         "refunded": row["amount"] - row["released"] if row["state"] == "refunded" else 0} for row in rows]


@router.post("/market/holds/release")
def release_holds(body: HoldRelease, work: Workspace = Depends(shop)):
    """Pay the held part to the seller now: the buyer is happy with what it got."""
    account = work.account.username
    with work.market() as market:
        references = [row[0] for row in market.db.execute("""
            SELECT h.reference FROM holds AS h JOIN trades AS t ON h.reference = t.reseller || ':' || t.code
            WHERE t.reseller=? AND h.state='held' AND (t.code=? OR (?<>'' AND t.seller=?))
        """, (account, body.code, body.seller, body.seller))]
        if not references:
            fail(409, "Không còn tiền hold nào để release.")
        for reference in references:
            market.release(reference)
    return {"released": len(references)}


@router.get("/market/ranking")
def ranking(work: Workspace = Depends(shop)):
    with work.market() as market:
        return [dict(row) for row in market.ranking()]


def bep20_txid(value):
    value = value.strip()
    if not TXID["bep20"].fullmatch(value):
        fail(400, "TxID chưa đúng định dạng.")
    return "0x" + value.lower().removeprefix("0x")


@router.get("/fee")
def fee(work: Workspace = Depends(workspace)):
    """What an account owes for the web, where to send it, and the transfers it has sent for it."""
    account = work.account.username
    with work.market() as market:
        units = market.fee_units()
        return {"amount": FEE, "days": FEE_DAYS, "usdt": usdt_label(units) if units else "", "bep20": market.deposit_settings()["bep20"],
                "paid_until": (market.fee(account) or {"paid_until": 0})["paid_until"],
                "payments": [deposit_json(row) for row in market.deposits(account) if row["fee"]][:5]}


@router.post("/fee")
def pay_fee(body: FeePayment, work: Workspace = Depends(workspace)):
    """Send the TxID of the fee; the account opens by itself once the transfer is found on the chain."""
    account, txid = work.account.username, bep20_txid(body.txid)
    with work.market() as market:
        if not (market.fee(account) or {}).get("due"):
            fail(409, "Tài khoản không cần đóng phí lúc này.")
        units = market.fee_units()
        if not units:
            fail(400, "Quản trị viên chưa cấu hình địa chỉ nhận BEP20.")
        try:
            market.request_deposit(account, "bep20", txid, units, fee=True)
        except ValueError as error:
            fail(400, str(error))
    return {}


@router.post("/market/deposits")
def deposit(body: Deposit, work: Workspace = Depends(shop)):
    """Send the TxID of a USDT transfer; the operator checks it before the wallet is credited."""
    txid = body.txid.strip()
    units = usdt_units(body.amount.strip().replace(",", "."))
    if body.method not in TXID:
        fail(400, "Chọn BEP20 hoặc Binance ID.")
    if not units:
        fail(400, "Nhập số USDT đã chuyển, tối đa 6 chữ số thập phân.")
    if body.method == "bep20":
        txid = bep20_txid(txid)
    elif not TXID[body.method].fullmatch(txid):
        fail(400, "Mã giao dịch Binance chưa đúng định dạng.")
    with work.market() as market:
        try:
            market.request_deposit(work.account.username, body.method, txid, units)
        except ValueError as error:
            fail(400, str(error))
    return {}


@router.post("/market/withdrawals")
def withdraw(body: Withdrawal, work: Workspace = Depends(shop)):
    """Ask the operator to send USDT out of the market wallet; the money leaves the wallet now and returns if rejected."""
    address = body.address.strip()
    units = usdt_units(body.amount.strip().replace(",", "."))
    if body.method not in PAYOUT_ADDRESS:
        fail(400, "Chọn BEP20 hoặc Binance ID.")
    if not PAYOUT_ADDRESS[body.method].fullmatch(address):
        fail(400, "Địa chỉ BEP20 cần dạng 0x và 40 ký tự hex." if body.method == "bep20" else "Binance ID chỉ gồm 4 đến 32 chữ số.")
    if not units:
        fail(400, "Nhập số USDT muốn rút, tối đa 6 chữ số thập phân.")
    with work.market() as market:
        try:
            market.request_withdrawal(work.account.username, body.method, address, units)
        except ValueError as error:
            fail(400, str(error))
    return {}


@router.post("/market/listings")
def put(body: Listing, work: Workspace = Depends(shop)):
    """List one of the shop's own products, or change the prices of one already listed."""
    with work.market() as market, work.store() as store:
        row = store.product(body.sku)
        if row is None:
            fail(400, "Chọn một sản phẩm tự nhập của bạn.")
        try:
            market.put(work.account.username, bot_name(work), work.database, row, *parse_listing_prices(body))
        except ValueError as error:
            fail(400, str(error))
    return {}


@router.put("/market/listings/{identifier}")
def change(identifier: int, body: ListingChange, work: Workspace = Depends(shop)):
    """Edit an own product and its market prices together: resellers' bots pick up the new name and details."""
    with work.market() as market, work.store() as store:
        listing = listing_or_404(market, identifier, work.account.username)
        row = store.product(listing["sku"]) if listing["seller"] == work.account.username else None
        if row is None:
            fail(403, "Chỉ sửa được gói tự nhập của bạn.")
        try:
            name = parse_name(body.name)
            category, description, guide = parse_details(row["category"] or "", body.description, body.guide)
            prices = parse_listing_prices(body)
        except ValueError as error:
            fail(400, str(error))
        with store.db:
            store.db.execute("UPDATE products SET name=? WHERE sku=?", (name, row["sku"]))
        store.set_details(row["sku"], category, description, guide)
        store.set_kind(row["sku"], body.kind)
        try:
            market.put(work.account.username, bot_name(work), work.database, store.product(row["sku"]), *prices)
        except ValueError as error:
            fail(400, str(error))
    return {}


def listing_or_404(market, identifier, account):
    listing = market.listing(identifier)
    if listing is None or listing["hidden"] or (listing["database"] == SOURCE and account in market.source_off()):
        fail(404, "Gói này không còn trên chợ.")
    return listing


@router.delete("/market/listings/{identifier}")
def unlist(identifier: int, work: Workspace = Depends(shop)):
    with work.market() as market:
        listing = listing_or_404(market, identifier, work.account.username)
        if listing["seller"] != work.account.username:
            fail(403, "Chỉ người bán gỡ được gói của mình.")
        market.remove(work.account.username, identifier)
    return {}


@router.post("/market/listings/{identifier}/resell")
def resell(identifier: int, body: Resale | None = None, work: Workspace = Depends(shop)):
    """Show another seller's listing in this shop's bot at the price the shop gives, else at the seller's minimum."""
    with work.market() as market, work.store() as store:
        listing = listing_or_404(market, identifier, work.account.username)
        if listing["seller"] == work.account.username:
            fail(400, "Không lấy được gói của chính bạn.")
        body = body or Resale()
        try:
            margin = parse_margin(body.margin_kind, body.margin)
            price = margin_price(margin, listing["price"], listing["min_price"]) if margin else parse_price(body.price, optional=True)
            usdt_price = None if margin else parse_usdt(body.usdt_price)
            check_usdt_floor(usdt_price, work.usdt_rate(), listing["min_price"])
            own = None if body.auto_update else (parse_name(body.name), parse_details("", body.description, "")[1])
        except ValueError as error:
            fail(400, str(error))
        if price is not None and price < listing["min_price"]:
            fail(400, f"Giá bán trong bot cần từ {listing['min_price']:,} đ trở lên.".replace(",", "."))
        market.resell(identifier, work.account.username, bot_name(work))
        if own:
            market.rename(identifier, work.account.username, own[0], "", own[1], "")
        market.set_trust(identifier, work.account.username, body.trust)
        orders, product_id = BankOrders(store), MARKET_PREFIX + str(identifier)
        offer = orders.offer(product_id)
        if not offer or price is not None:
            orders.save_offer(product_id, listing["price"], offer["stock_limit"] if offer else None, True if body.featured else None,
                              price or (offer["sale_price"] if offer else listing["min_price"]),
                              usdt_price=usdt_price if usdt_price is not None or margin else "keep", margin=margin)
    return {"ref": source_ref(MARKET_PREFIX + str(identifier))}


@router.put("/market/listings/{identifier}/resell")
def change_resale(identifier: int, body: ResaleChange, work: Workspace = Depends(shop)):
    with work.market() as market, work.store() as store:
        listing = listing_or_404(market, identifier, work.account.username)
        try:
            name = parse_name(body.name) if body.name.strip() else ""
            category, description, guide = parse_details(body.category, body.description, body.guide)
            margin = parse_margin(body.margin_kind, body.margin)
            price = margin_price(margin, listing["price"], listing["min_price"]) if margin else parse_price(body.price)
            usdt_price = None if margin else parse_usdt(body.usdt_price)  # a fixed USDT price would not follow
            check_usdt_floor(usdt_price, work.usdt_rate(), listing["min_price"])
        except ValueError as error:
            fail(400, str(error))
        if price < listing["min_price"]:
            fail(400, f"Giá bán trong bot cần từ {listing['min_price']:,} đ trở lên.".replace(",", "."))
        if not market.rename(identifier, work.account.username, name, category, description, guide):
            fail(404, "Bạn không còn treo gói này.")
        market.set_trust(identifier, work.account.username, body.trust)
        orders, product_id = BankOrders(store), MARKET_PREFIX + str(identifier)
        offer = orders.offer(product_id)
        orders.save_offer(product_id, listing["price"], offer["stock_limit"] if offer else None, None, price, "keep", usdt_price, margin)
    return {}


@router.delete("/market/listings/{identifier}/resell")
def drop(identifier: int, work: Workspace = Depends(shop)):
    with work.market() as market, work.store() as store:
        market.drop(identifier, work.account.username)
        with store.db:
            store.db.execute("DELETE FROM bank_offers WHERE product_id=?", (MARKET_PREFIX + str(identifier),))
    return {}
