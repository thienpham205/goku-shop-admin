"""Messages the bot sends to every customer, with an optional photo and pin."""

from email.parser import BytesParser
from email.policy import HTTP
import json
from time import time
from urllib.parse import urlencode
from urllib.request import Request as UrlRequest, urlopen

from fastapi import APIRouter, Depends, Request

from app.services.shop import GLOBAL_BOT, VN_BOT

from .common import MAX_PHOTO, fail, image_type
from .context import Workspace, shop

router = APIRouter()
# Who a message goes to: every bot of the shop, or one of them.
SCOPES = {"all": (VN_BOT, GLOBAL_BOT), "vn": (VN_BOT,), "global": (GLOBAL_BOT,)}


def parse_form(content_type, body):
    """The multipart form fields text, pin and photo; raises ValueError for anything a browser would not send."""
    if not content_type.startswith("multipart/form-data;"):
        raise ValueError
    message = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + content_type.encode("latin-1") + b"\r\n\r\n" + body)
    if not message.is_multipart():
        raise ValueError
    fields = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name not in {"text", "pin", "photo", "scope", "translate"} or name in fields:
            raise ValueError
        data = part.get_payload(decode=True) or b""
        fields[name] = data if name == "photo" else data.decode("utf-8")
    return fields


def global_bot(work):
    """The shop's Global bot, or None."""
    return work.site.tenants.global_bot(work.account.username) if work.site.tenants else None


@router.get("/broadcasts")
def broadcasts(work: Workspace = Depends(shop)):
    second = global_bot(work)
    with work.store() as store:
        vn, world = store.db.execute(f"""
            SELECT count(CASE WHEN bots & {VN_BOT} THEN 1 END), count(CASE WHEN bots & {GLOBAL_BOT} THEN 1 END)
            FROM bot_customers AS c WHERE NOT EXISTS (SELECT 1 FROM bot_blocked AS b WHERE b.user_id=c.user_id)
        """).fetchone()
        jobs = store.db.execute("""
            SELECT id, text, photo IS NOT NULL AS photo, pin, state, sent, failed, created, bot FROM broadcasts
            WHERE product_id IS NULL ORDER BY id DESC LIMIT 30 -- new-stock notices would push out what the shop wrote
        """).fetchall()
    return {"audience": {"vn": vn, "global": world if second else 0}, "bots": {"vn": work.workspace_name()[1], "global": second.username if second else ""},
            "jobs": [dict(job) | {"photo": bool(job["photo"]), "pin": bool(job["pin"]), "bot": "global" if job["bot"] == GLOBAL_BOT else "vn"}
                     for job in jobs]}


def english(text):
    """The message in English for customers who chose English in the bot, or None when the translation service does
    not answer: they then get the message as written."""
    request = UrlRequest("https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=en&dt=t",
                         data=urlencode({"q": text}).encode(), headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urlopen(request, timeout=8) as response:
            data = json.loads(response.read(500_000))
        translated = "".join(part[0] for part in data[0] if isinstance(part, list) and isinstance(part[0], str)).strip()
    except (OSError, ValueError, TypeError, IndexError, KeyError):
        return None
    return translated if translated and translated != text else None


@router.post("/broadcasts")
async def send(request: Request, work: Workspace = Depends(shop)):
    try:
        fields = parse_form(request.headers.get("content-type", ""), await request.body())
    except (ValueError, UnicodeError):
        fail(400, "Dữ liệu chưa hợp lệ. Ảnh tối đa 5 MB.")
    text = fields.get("text", "").replace("\r\n", "\n").strip()
    photo = fields.get("photo") or None
    limit = 1024 if photo else 4096
    if photo is not None and (len(photo) > MAX_PHOTO or image_type(photo) is None):
        fail(400, "Ảnh phải là JPG hoặc PNG, tối đa 5 MB.")
    if not text:
        fail(400, "Nhập nội dung thông báo.")
    if len(text.encode("utf-16-le")) // 2 > limit:  # Telegram counts UTF-16 code units
        fail(400, f"Nội dung dài quá {limit} ký tự" + (" khi kèm ảnh." if photo else "."))
    bots = SCOPES.get(fields.get("scope") or "all")
    if bots is None:
        fail(400, "Chọn phạm vi gửi.")
    if global_bot(work) is None:
        bots = tuple(bot for bot in bots if bot != GLOBAL_BOT)
        if not bots:
            fail(400, "Cửa hàng chưa có bot Global (Binance).")
    with work.store() as store:
        if store.db.execute("SELECT 1 FROM broadcasts WHERE text=? AND created>?", (text, int(time()) - 60)).fetchone():
            fail(400, "Thông báo giống hệt vừa được tạo trong 1 phút qua.")
    # Tự dịch: the text goes to the translation service once; the bots send each customer its language
    translated = english(text) if fields.get("translate") == "1" else None
    if translated and len(translated.encode("utf-16-le")) // 2 > limit:
        translated = None
    with work.store() as store:
        for bot in bots:  # one job per bot: each sends to the customers who chat with it
            store.create_broadcast(text, photo, fields.get("pin") == "1", bot, translated)
    return {"jobs": len(bots), "translated": translated is not None}


@router.post("/broadcasts/{job}/unpin")
def unpin(job: int, work: Workspace = Depends(shop)):
    with work.store() as store:
        store.request_unpin(job)
    return {}
