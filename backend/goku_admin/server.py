"""Start the admin site: the loopback port, and the public HTTPS site when PUBLIC_WEB_ORIGIN is set."""

import asyncio
from contextlib import closing
from pathlib import Path
import re

import uvicorn

from app.services.market import Market

from . import ROOT, read_config
from .api import create_app
from .api.context import Site
from .auth import AdminAuth
from .tenants import registry_from_config

PORT = 4194
PUBLIC_PORT = 4195


async def serve(sites):
    servers = [uvicorn.Server(uvicorn.Config(create_app(site), host="127.0.0.1", port=site.port, log_level="warning",
                                             access_log=False, server_header=False,
                                             # allowed() needs the real peer: only the local reverse proxy may call
                                             proxy_headers=False))
               for site in sites]
    tasks = [asyncio.create_task(server.serve()) for server in servers]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for server in servers:  # a stop signal reaches one server; stop the other with it
        server.should_exit = True
    await asyncio.gather(*tasks)


def main():
    values = read_config()
    configured = values.get("SHOP_DATABASE", "").strip()
    database = (ROOT / Path(configured).expanduser()).resolve() if configured else None
    if database is None or not database.is_file():
        raise SystemExit("Điền đường dẫn SQLite của bot vào SHOP_DATABASE trong .env.")
    tenants = registry_from_config(values)
    try:
        auth = AdminAuth.from_config(values, tenants)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    public_origin = values.get("PUBLIC_WEB_ORIGIN", "").strip()
    if public_origin and not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", public_origin):
        raise SystemExit("Địa chỉ công khai phải là URL HTTPS không có đường dẫn.")
    shared = {"tenants": tenants, "database": database, "shop_owner": values.get("SHOP_OWNER", "").strip(),
              "shop_name": values.get("SHOP_NAME", "").strip() or "GoKu Shop",
              "bot_username": values.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")}
    sites = [Site(auth=auth, port=PORT, **shared)]
    if public_origin:
        # One public site for everyone: the account decides between operator and shop workspace.
        sites.append(Site(auth=AdminAuth.from_config(values, tenants, public=True), public_origin=public_origin,
                          port=PUBLIC_PORT, **shared))
        with closing(Market(tenants.root / "market.sqlite3")) as market:
            market.set_web_origin(public_origin)  # the bots tell their customers where the partner API is
        print(f"Đăng nhập công khai · {public_origin}/", flush=True)
    print(f"Quản trị {shared['shop_name']} · http://127.0.0.1:{PORT}/", flush=True)
    asyncio.run(serve(sites))
