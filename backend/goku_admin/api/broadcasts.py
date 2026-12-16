"""Messages the bot sends to every customer, with an optional photo and pin."""

from email.parser import BytesParser
from email.policy import HTTP
from time import time

from fastapi import APIRouter, Depends, Request

from .common import MAX_PHOTO, fail, image_type
from .context import Workspace, shop

router = APIRouter()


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
        if name not in {"text", "pin", "photo"} or name in fields:
            raise ValueError
        data = part.get_payload(decode=True) or b""
        fields[name] = data if name == "photo" else data.decode("utf-8")
    return fields


@router.get("/broadcasts")
def broadcasts(work: Workspace = Depends(shop)):
    with work.store() as store:
        audience = store.db.execute("""
            SELECT count(*) FROM bot_customers AS c WHERE NOT EXISTS (SELECT 1 FROM bot_blocked AS b WHERE b.user_id=c.user_id)
        """).fetchone()[0]
        jobs = store.db.execute("""
            SELECT id, text, photo IS NOT NULL AS photo, pin, state, sent, failed, created FROM broadcasts ORDER BY id DESC LIMIT 30
        """).fetchall()
    return {"audience": audience, "jobs": [dict(job) | {"photo": bool(job["photo"]), "pin": bool(job["pin"])} for job in jobs]}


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
    with work.store() as store:
        if store.db.execute("SELECT 1 FROM broadcasts WHERE text=? AND created>?", (text, int(time()) - 60)).fetchone():
            fail(400, "Thông báo giống hệt vừa được tạo trong 1 phút qua.")
        store.create_broadcast(text, photo, fields.get("pin") == "1")
    return {}


@router.post("/broadcasts/{job}/unpin")
def unpin(job: int, work: Workspace = Depends(shop)):
    with work.store() as store:
        store.request_unpin(job)
    return {}
