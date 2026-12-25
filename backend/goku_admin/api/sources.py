"""The admin's other sources: one tab each, with its key, balance and what it has on the market."""

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.services.providers import PROVIDERS, vnd_price
from app.services.supplier import CatalogError

from .common import fail, parse_markup
from .context import Workspace, operator
from .users import source_items

router = APIRouter()


class ProviderKey(BaseModel):
    key: str = Field("", max_length=300)
    forget: bool = False


class SourceMarkup(BaseModel):
    markup: str = Field(max_length=12)


def kind_or_404(kind):
    if kind not in PROVIDERS:
        fail(404, "Không có nguồn hàng này.")
    return PROVIDERS[kind]


@router.get("/sources")
def sources(work: Workspace = Depends(operator)):
    """Every source with whether its key is saved, for the tabs."""
    with work.market() as market:
        return [{"kind": kind, "name": provider.name, "key": bool(market.provider_key(kind))} for kind, provider in PROVIDERS.items()]


@router.get("/sources/{kind}")
def source(kind: str, work: Workspace = Depends(operator)):
    provider = kind_or_404(kind)
    with work.market() as market:
        state, rate = market.provider_state(kind), market.deposit_settings()["rate"]
        products, items = state.pop("products"), source_items(market, kind)
        markup = market.markups().get(kind, 0)
    prices = {f"{kind}:{product['sku']}": product["price"] for product in products}
    return {"name": provider.name, "currency": provider.currency, "rate": rate, **state, "products": len(products),
            "markup": markup,
            # an empty balance is 0 đ; without a rate it cannot be told in VND
            "balance_vnd": (vnd_price(state["balance"], provider.currency, rate) or 0)
                           if state["balance"] is not None and (rate or provider.currency == "VND") else None,
            "items": [item | {"amount": prices.get(item["sku"])} for item in items]}


@router.put("/sources/{kind}")
def save(kind: str, body: ProviderKey, work: Workspace = Depends(operator)):
    """Save the key, never sent back to the browser, after one read shows the source takes it."""
    kind_or_404(kind)
    key = body.key.strip()
    if not key and not body.forget:
        fail(400, "Dán khóa API của nguồn này, hoặc chọn quên khóa.")
    if key and not re.fullmatch(r"[\x21-\x7e]{8,300}", key):
        fail(400, "Khóa API không có dấu cách hay ký tự có dấu.")
    with work.market() as market:
        previous = market.provider_key(kind)
        market.configure_provider(kind, key, work.account.username)
        if not key:
            return {"products": None}
        try:
            return {"products": market.sync_provider(kind)}
        except CatalogError as error:
            market.configure_provider(kind, previous, work.account.username)
            fail(400, f"Chưa lưu: nguồn chưa nhận khóa này ({error}).")


@router.put("/sources/{kind}/markup")
def save_markup(kind: str, body: SourceMarkup, work: Workspace = Depends(operator)):
    """The percentage every product of a source ("main": the main one) is sold over its price there."""
    kind = None if kind == "main" else kind
    if kind:
        kind_or_404(kind)
    try:
        markup = parse_markup(body.markup)
    except ValueError as error:
        fail(400, str(error))
    with work.market() as market:
        if not (market.provider_key(kind) if kind else market.source_settings()["key"]):
            fail(400, "Chưa lưu khóa API của nguồn này.")
        market.set_source_markup(kind, markup)
    return {"markup": markup}


@router.post("/sources/{kind}/sync")
def sync(kind: str, work: Workspace = Depends(operator)):
    kind_or_404(kind)
    with work.market() as market:
        if not market.provider_key(kind):
            fail(400, "Chưa lưu khóa API của nguồn này.")
        try:
            return {"products": market.sync_provider(kind)}
        except CatalogError as error:
            fail(400, str(error))
