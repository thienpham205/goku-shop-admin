"""Bank transfer webhooks: SePay or Pay2S (Cấu hình bot Tele › Loại API key) posts each transfer to the shop's
"Endpoint nhận thông tin chuyển khoản", and a transfer whose content names an order or top-up code pays it."""

from datetime import datetime
import hmac
from time import time
from types import SimpleNamespace

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.services.payments.sepay import TOPUP_CODE
from app.services.payments.sepay_orders import VN_TIME, BankOrders

from .context import Workspace

router = APIRouter()
# provider: (.env key the shop pastes the key into, the Authorization scheme the provider sends it with)
PROVIDERS = {"sepay": ("SEPAY_API_TOKEN", "Apikey "), "pay2s": ("PAY2S_TOKEN", "Bearer ")}


def answer(status, success):
    return JSONResponse({"success": success}, status)


def endpoint(work, provider):
    return f"{work.site.origin}/api/{provider}/{work.account.username}"


def paid_time(value):
    """transactionDate ("2026-10-03 03:43:57", Vietnam time) as a timestamp; now when it comes in another form."""
    try:
        return int(datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=VN_TIME).timestamp())
    except ValueError:
        return int(time())


async def receive(request, shop, provider):
    work = Workspace(request.app.state.site, SimpleNamespace(username=shop[:64], is_admin=False), "")
    if not work.has_shop or not work.database.is_file() or (work.bot_value("PAYMENT_PROVIDER") or "sepay") != provider:
        return answer(404, False)
    key, scheme = PROVIDERS[provider]
    token = work.bot_value(key)
    sent = request.headers.get("authorization", "").removeprefix(scheme).strip()
    if not token or not hmac.compare_digest(sent.encode(), token.encode()):
        return answer(401, False)
    try:
        body = await request.json()
        transactions = body["transactions"] if provider == "pay2s" else [body]  # SePay posts one transfer a call
        assert isinstance(transactions, list)
    except (ValueError, KeyError, TypeError, AssertionError):
        return answer(400, False)
    with work.store() as store:
        orders = BankOrders(store)
        for item in transactions[:50]:
            amount = item.get("transferAmount") if isinstance(item, dict) else None
            if (not isinstance(item, dict) or str(item.get("transferType")).lower() != "in" or type(amount) is not int
                    or amount <= 0 or not item.get("id")):
                continue
            codes = {code.upper() for field in ("code", "content") for code in TOPUP_CODE.findall(str(item.get(field) or ""))}
            if len(codes) != 1:
                continue  # not one of the bot's codes: the shop matches it by hand
            code = codes.pop()
            # a retried webhook names the same transfer id, which can pay only once
            transfer = (f"{provider}:{item['id']}", amount, paid_time(item.get("transactionDate")))
            if code.startswith("TMSW"):
                orders.record_topup(code, transfer)
            else:
                orders.record_transfer(code, transfer)
    return answer(200, True)


@router.post("/sepay/{shop}")
async def sepay(shop: str, request: Request):
    return await receive(request, shop, "sepay")


@router.post("/pay2s/{shop}")
async def pay2s(shop: str, request: Request):
    return await receive(request, shop, "pay2s")
