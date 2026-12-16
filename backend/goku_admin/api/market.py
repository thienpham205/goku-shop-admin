"""Chợ: own stock sellers list for each other, what the shop took into its bot, and the market wallet."""

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.bot.navigation import BRAND_KEYS, BRANDS, product_brand
from app.services.market import DEPOSIT_METHODS, DEPOSIT_STATES, LEDGER_KINDS, SOURCE, WITHDRAWAL_STATES
from app.services.payments.binance import ADDRESS, PAY_ID, usdt_label, usdt_units
from app.services.payments.sepay_orders import BankOrders
from app.services.supplier import MARKET_PREFIX, source_ref

from .common import REVENUE_STATES, fail, marks, own_products, parse_price, stock_json
from .context import Workspace, shop

router = APIRouter()


DEPOSIT_TONES = {"pending": "progress", "approved": "success", "rejected": "attention", "paid": "success"}
PAYOUT_ADDRESS = {"bep20": ADDRESS, "binance_pay": PAY_ID}
TXID = {"bep20": re.compile(r"(?:0x)?[0-9a-fA-F]{64}"), "binance_pay": re.compile(r"[A-Za-z0-9_-]{4,128}")}


class Deposit(BaseModel):
    method: str = Field(max_length=20)
    amount: str = Field(max_length=40)
    txid: str = Field(max_length=200)


class Withdrawal(BaseModel):
    method: str = Field(max_length=20)
    address: str = Field(max_length=100)
    amount: str = Field(max_length=40)


def withdrawal_json(row):
    return {"id": row["id"], "account": row["account"], "method": row["method"], "method_label": DEPOSIT_METHODS[row["method"]],
            "address": row["address"], "usdt": usdt_label(row["usdt_units"]), "amount": row["amount"],
            "state": row["state"], "state_label": WITHDRAWAL_STATES[row["state"]], "tone": DEPOSIT_TONES[row["state"]],
            "txid": row["txid"], "note": row["note"], "created": row["created"]}


def deposit_json(row):
    return {"id": row["id"], "account": row["account"], "method": row["method"], "method_label": DEPOSIT_METHODS[row["method"]],
            "txid": row["txid"], "usdt": usdt_label(row["usdt_units"]), "amount": row["amount"],
            "state": row["state"], "state_label": DEPOSIT_STATES[row["state"]], "tone": DEPOSIT_TONES[row["state"]],
            "note": row["note"], "created": row["created"]}


class Resale(BaseModel):
    price: str = Field("", max_length=40)


class Listing(BaseModel):
    sku: str = Field(max_length=40)
    price: str = Field(max_length=40)
    min_price: str = Field(max_length=40)


def listing_json(market, listing):
    brand = listing["category"] if listing["category"] in BRAND_KEYS else BRANDS[product_brand(listing["name"])]
    return {"id": listing["id"], "seller": listing["seller"], "bot": listing["bot"], "sku": listing["sku"],
            "name": listing["name"], "description": listing["description"], "brand": brand, "price": listing["price"],
            "min_price": listing["min_price"], "updated": listing["updated"], "stock": stock_json(market.stock(listing)),
            "source": listing["database"] == SOURCE}


def parse_listing_prices(body):
    price, min_price = parse_price(body.price), parse_price(body.min_price)
    if min_price < price:
        raise ValueError("Giá tối thiểu treo cần bằng hoặc cao hơn giá chợ.")
    return price, min_price


def bot_name(work):
    return work.workspace_name()[1] or work.account.username


@router.get("/market/listings")
def listings(work: Workspace = Depends(shop)):
    """Other sellers' listings, marked when this shop already resells them."""
    account = work.account.username
    with work.market() as market:
        resold = {listing["id"] for listing in market.resold(account)}
        return [listing_json(market, listing) | {"resold": listing["id"] in resold}
                for listing in market.listings() if listing["seller"] != account]


@router.get("/market/mine")
def mine(work: Workspace = Depends(shop)):
    account = work.account.username
    with work.market() as market, work.store() as store:
        resellers = market.resellers()
        rows = [listing_json(market, listing) | {"resellers": resellers.get(listing["id"], [])}
                for listing in market.listings() if listing["seller"] == account]
        listed = {row["sku"] for row in rows}
        choices = [{"sku": row["sku"], "name": row["name"], "price": row["price"]}
                   for row in own_products(store)[1].values() if row["sku"] not in listed]
    return {"listings": rows, "choices": choices}


@router.get("/market/reselling")
def reselling(work: Workspace = Depends(shop)):
    with work.market() as market, work.store() as store:
        orders = BankOrders(store)
        rows = []
        for listing in market.resold(work.account.username):
            product_id = MARKET_PREFIX + str(listing["id"])
            offer = orders.offer(product_id)
            count, revenue = store.db.execute(f"""
                SELECT count(*), coalesce(sum(amount), 0) FROM bank_orders WHERE product_id=? AND state IN ({marks(REVENUE_STATES)})
            """, (product_id, *REVENUE_STATES)).fetchone()
            rows.append(listing_json(market, listing) | {
                "ref": source_ref(product_id), "sale_price": offer["sale_price"] if offer else None,
                "orders": count, "revenue": revenue})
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
                "history": [{"created": row["created"], "kind": LEDGER_KINDS[row["kind"]], "delta": row["delta"],
                             "note": row["note"] or row["reference"]} for row in market.history(account)],
                "deposit": market.deposit_settings(), "deposits": [deposit_json(row) for row in market.deposits(account)],
                "withdrawals": [withdrawal_json(row) for row in withdrawals],
                "withdrawing": sum(row["amount"] for row in withdrawals if row["state"] == "pending")}


@router.get("/market/trades")
def trades(work: Workspace = Depends(shop)):
    """What this shop bought from the market and sold through it, with the profit on what it resold."""
    account = work.account.username
    with work.market() as market, work.store() as store:
        rows = market.trades(account)
        codes = [row["code"] for row in rows if row["reseller"] == account]
        sold = dict(store.db.execute(f"SELECT code, amount FROM bank_orders WHERE code IN ({marks(codes)})", codes)
                    .fetchall()) if codes else {}
    result = []
    for row in rows:
        buying = row["reseller"] == account
        amount = sold.get(row["code"]) if buying else None
        result.append({"code": row["code"], "name": row["name"], "quantity": row["quantity"], "cost": row["cost"],
                       "created": row["created"], "role": "Nhập" if buying else "Bán", "state": row["state"],
                       "other": row["seller"] if buying else row["reseller"], "sale": amount,
                       "profit": amount - row["cost"] if buying and amount is not None and row["state"] == "done" else None,
                       "held": row["held"] or 0, "hold_state": row["hold_state"] or ""})
    done = [row for row in result if row["profit"] is not None]
    return {"rows": result, "profit": sum(row["profit"] for row in done),
            "sales": sum(row["cost"] for row in result if row["role"] == "Bán" and row["state"] == "done")}


@router.get("/market/ranking")
def ranking(work: Workspace = Depends(shop)):
    with work.market() as market:
        return [dict(row) for row in market.ranking()]


@router.get("/market/changes")
def changes(work: Workspace = Depends(shop)):
    """Recent name and price changes sellers made to listings this shop resells."""
    with work.market() as market:
        return [{"name": row["name"], "note": row["note"], "created": row["created"]} for row in market.changes(work.account.username)]


@router.post("/market/deposits")
def deposit(body: Deposit, work: Workspace = Depends(shop)):
    """Send the TxID of a USDT transfer; the operator checks it before the wallet is credited."""
    txid = body.txid.strip()
    units = usdt_units(body.amount.strip().replace(",", "."))
    if body.method not in TXID:
        fail(400, "Chọn BEP20 hoặc Binance ID.")
    if not units:
        fail(400, "Nhập số USDT đã chuyển, tối đa 6 chữ số thập phân.")
    if not TXID[body.method].fullmatch(txid):
        fail(400, "TxID chưa đúng định dạng." if body.method == "bep20" else "Mã giao dịch Binance chưa đúng định dạng.")
    if body.method == "bep20":
        txid = "0x" + txid.lower().removeprefix("0x")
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


def listing_or_404(market, identifier):
    listing = market.listing(identifier)
    if listing is None:
        fail(404, "Gói này không còn trên chợ.")
    return listing


@router.delete("/market/listings/{identifier}")
def unlist(identifier: int, work: Workspace = Depends(shop)):
    with work.market() as market:
        listing = listing_or_404(market, identifier)
        if listing["seller"] != work.account.username:
            fail(403, "Chỉ người bán gỡ được gói của mình.")
        market.remove(work.account.username, identifier)
    return {}


@router.post("/market/listings/{identifier}/resell")
def resell(identifier: int, body: Resale | None = None, work: Workspace = Depends(shop)):
    """Show another seller's listing in this shop's bot at the price the shop gives, else at the seller's minimum."""
    with work.market() as market, work.store() as store:
        listing = listing_or_404(market, identifier)
        if listing["seller"] == work.account.username:
            fail(400, "Không lấy được gói của chính bạn.")
        try:
            price = parse_price(body.price, optional=True) if body else None
        except ValueError as error:
            fail(400, str(error))
        if price is not None and price < listing["min_price"]:
            fail(400, f"Giá bán trong bot cần từ {listing['min_price']:,} đ trở lên.".replace(",", "."))
        market.resell(identifier, work.account.username, bot_name(work))
        orders, product_id = BankOrders(store), MARKET_PREFIX + str(identifier)
        offer = orders.offer(product_id)
        if not offer or price is not None:
            orders.save_offer(product_id, listing["price"], offer["stock_limit"] if offer else None, None,
                              price or (offer["sale_price"] if offer else listing["min_price"]))
    return {"ref": source_ref(MARKET_PREFIX + str(identifier))}


@router.delete("/market/listings/{identifier}/resell")
def drop(identifier: int, work: Workspace = Depends(shop)):
    with work.market() as market, work.store() as store:
        market.drop(identifier, work.account.username)
        with store.db:
            store.db.execute("DELETE FROM bank_offers WHERE product_id=?", (MARKET_PREFIX + str(identifier),))
    return {}
