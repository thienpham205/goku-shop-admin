"""Provision an existing shop account from environment settings on stdin."""

import argparse
import json
from pathlib import Path
import sys

from admin_auth import AdminAuth
from admin_web import ROOT, read_config
from bot_configuration import BOT_DATABASE, CONFIG_TABS, BotConfiguration, BotConfigurationError, clean_settings, parse_dotenv
from tenant_bots import TenantBots


ALIASES = {
    "TELEGRAM_BOT_TOKEN": "BOT_TOKEN",
    "SEPAY_ACCOUNT": "SEPAY_QR_ACCOUNT",
    "SEPAY_BANK": "SEPAY_QR_BANK",
    "BINANCE_PAY_API_KEY": "BINANCE_API_KEY",
    "BINANCE_PAY_API_SECRET": "BINANCE_API_SECRET",
    "BINANCE_VND_PER_USDT": "BINANCE_USDT_VND_RATE",
}


def normalized_settings(values):
    if any(values.get(key, "0") != "0" for key in ("TELEGRAM_TEST", "TELEGRAM_TEST_MODE")):
        raise BotConfigurationError("Tệp nhập cho cửa hàng cần dùng Telegram Production.")
    normalized = {}
    for key, value in values.items():
        target = ALIASES.get(key, key)
        if target in normalized and normalized[target] != value:
            raise BotConfigurationError(f"Có hai giá trị khác nhau cho {target}.")
        normalized[target] = value
    changes = {}
    for tab, (_, fields) in CONFIG_TABS.items():
        submitted = {key: [normalized[key]] for key, *_ in fields if key in normalized}
        validated = clean_settings(tab, submitted)
        changes.update({key: value for key, value in validated.items() if key in submitted})
    return changes


def import_shop(registry, owner, values):
    changes = normalized_settings(values)
    current = registry.find(owner)
    if current:
        BotConfiguration(current.database, managed=True).apply(changes)
        registry.set_enabled(owner, True)
    else:
        token = changes.pop("BOT_TOKEN", "")
        if "BOT_WELCOME" in changes:
            changes["BOT_WELCOME"] = json.dumps(changes["BOT_WELCOME"])
        registry.attach(owner, token, settings=changes)
    return registry.find(owner)


def main():
    parser = argparse.ArgumentParser(description="Nhập cấu hình cho tài khoản chủ cửa hàng đã cấp")
    parser.add_argument("owner", help="Tên đăng nhập của chủ cửa hàng")
    args = parser.parse_args()
    config = read_config()
    try:
        account = AdminAuth.from_config(config).accounts.get(args.owner)
        if account is None or account.is_admin:
            raise BotConfigurationError("Chọn một tài khoản chủ cửa hàng đã cấp.")
        database = (ROOT / Path(config.get("SHOP_DATABASE", ""))).resolve()
        primary = BOT_DATABASE.fullmatch(database.name)
        tenant_root = (ROOT / Path(config.get("TENANT_ROOT") or "data/tenants").expanduser()).resolve()
        registry = TenantBots(tenant_root, primary_bot_id=primary[1] if primary else "")
        source = sys.stdin.read(32_769)
        if len(source) > 32_768:
            raise BotConfigurationError("Tệp cấu hình vượt giới hạn 32 KiB.")
        tenant = import_shop(registry, account.username, parse_dotenv(source))
    except (BotConfigurationError, ValueError, OSError) as error:
        raise SystemExit(str(error)) from None
    print(f"Đã nhập cấu hình @{tenant.username} cho {account.username}.")


if __name__ == "__main__":
    main()
