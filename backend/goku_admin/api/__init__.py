"""JSON API of the admin site, and the built React app it serves."""

from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from .. import ROOT
from . import bot, broadcasts, market, notifications, orders, partner, products, revenue, session, settings, sources, tools, users, visitors, webhooks

FRONTEND = ROOT / "frontend" / "dist"
MAX_BODY = 6 * 1024 * 1024  # a broadcast photo is at most 5 MB
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; connect-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


def allowed(site, request):
    """Only the loopback address or the public site behind the local reverse proxy, never a cross-site write."""
    headers = request.headers
    if headers.get("sec-fetch-site") == "cross-site" and (not site.public_origin or request.method != "GET"):
        return False
    if site.public_origin:
        return (request.client is not None and request.client.host == "127.0.0.1"
                and headers.get("x-forwarded-proto") == "https" and headers.get("host") == urlsplit(site.public_origin).netloc)
    return headers.get("host") == f"127.0.0.1:{site.port}"


def create_app(site):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.site = site

    @app.middleware("http")
    async def guard(request, call_next):
        if not allowed(site, request):
            return PlainTextResponse("Forbidden", 403)
        if request.method not in {"GET", "HEAD"}:
            # The session cookie is SameSite=Strict; checking Origin as well stops any other site from writing. The
            # partner API and the bank webhooks take no cookie, only their key, so other programs may call them.
            if request.headers.get("origin") != site.origin and not request.url.path.startswith(("/api/partner/", "/api/sepay/", "/api/pay2s/")):
                return JSONResponse({"detail": "Yêu cầu không đến từ trang quản trị."}, 403)
            length = request.headers.get("content-length", "0")
            # a chunked body has no length to check up front
            if "transfer-encoding" in request.headers or not length.isdigit() or int(length) > MAX_BODY:
                return JSONResponse({"detail": "Dữ liệu gửi lên quá lớn."}, 413)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(_, error):
        return JSONResponse({"detail": "Dữ liệu gửi lên chưa hợp lệ.", "error": "invalid_request",
                             "fields": sorted({str(item["loc"][-1]) for item in error.errors()})}, 400)

    @app.exception_handler(partner.ApiError)
    async def refused(_, error):
        return JSONResponse({"detail": error.detail, "error": error.code}, error.status_code, error.headers)

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    for module in (session, products, market, orders, visitors, revenue, notifications, broadcasts, tools, settings, bot,
                   users, sources, partner, webhooks):
        app.include_router(module.router, prefix="/api")

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Không tìm thấy.")
        file = (FRONTEND / path).resolve()
        if path and file.is_file() and FRONTEND.resolve() in file.parents:
            # Vite puts a content hash in every asset name, so an asset never changes.
            immutable = path.startswith("assets/")
            return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable" if immutable else "no-cache"})
        if not (FRONTEND / "index.html").is_file():
            return PlainTextResponse("Chưa build giao diện: chạy npm run build trong thư mục frontend.", 503)
        return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})

    return app
