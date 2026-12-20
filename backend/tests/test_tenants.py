from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from goku_admin.bot_config import BotConfiguration
from goku_admin.tenant_import import import_shop
from contextlib import closing

from app.services.market import Market
from goku_admin.deposit_check import verdict
from goku_admin.tenant_worker import Supervisor, approve_deposits
from goku_admin.tenants import TenantBots


class TenantTests(TestCase):
    def test_worker_starts_and_stops_only_the_requested_bot(self):
        with TemporaryDirectory() as directory:
            registry = TenantBots(Path(directory))
            with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "OwnerShopBot", False)):
                registry.attach("owner", "654321:fixture")
            supervisor = Supervisor(registry, Path(directory))
            bot = Mock()
            bot.poll.return_value = None
            with patch("goku_admin.tenant_worker.subprocess.Popen", return_value=bot) as start, patch.dict("os.environ", {"BOT_TOKEN": "primary"}):
                supervisor.reconcile()
                env = start.call_args.kwargs["env"]
                self.assertEqual(env["GOKU_BOT_ROOT"], str(registry.find("owner").directory))
                self.assertNotIn("BOT_TOKEN", env)
                registry.find("owner").ready_file.touch()
                supervisor.reconcile()
                self.assertEqual(registry.find("owner").status, "running")
                registry.set_enabled("owner", False)
                with patch.object(supervisor, "stop_process") as stop:
                    supervisor.reconcile()
                    stop.assert_called_once_with(bot)
                bot.poll.return_value = 0
                supervisor.reconcile()
                self.assertEqual(registry.find("owner").status, "stopped")
                start.assert_called_once()

    def test_global_bot_runs_on_the_shop_of_its_vietnam_bot(self):
        with TemporaryDirectory() as directory:
            registry = TenantBots(Path(directory))
            with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "OwnerShopBot", False)):
                registry.attach("owner", "654321:fixture")
            shop = registry.find("owner")
            with patch("goku_admin.tenants.telegram_identity", return_value=("777777", "OwnerGlobalBot", False)):
                with self.assertRaises(Exception):
                    registry.attach_global("owner", "654321:fixture", shop.directory / ".env", shop.database)
                registry.attach_global("owner", "777777:fixture", shop.directory / ".env", shop.database)
                with self.assertRaises(Exception):
                    registry.attach_global("owner", "888888:fixture", shop.directory / ".env", shop.database)
            bot = registry.global_bot("owner")
            self.assertIn("BOT_REGION=global", (bot.directory / ".env").read_text(encoding="utf-8"))
            # The Binance tab keeps the Global bot's own welcome and admins in its .env; empty falls back to the shop's.
            shop_config = BotConfiguration(shop.database, managed=True)
            own = BotConfiguration(bot.directory / "data" / "shop-777777.sqlite3", managed=True)
            shop_config.save("binance", {"GLOBAL_BOT_WELCOME": ["Welcome!"], "GLOBAL_ADMIN_IDS": ["42"],
                                         "BINANCE_PAY_ID": ["12345678"]}, own)
            self.assertEqual((own.read()["BOT_WELCOME"], own.read()["ADMIN_IDS"]), ("Welcome!", "42"))
            self.assertEqual(shop_config.read()["BINANCE_PAY_ID"], "12345678")
            self.assertNotIn("GLOBAL_", (shop.directory / ".env").read_text(encoding="utf-8"))
            shop_config.save("binance", {"GLOBAL_ADMIN_IDS": [""]}, own)
            self.assertNotIn("ADMIN_IDS", own.read())
            self.assertEqual(own.read()["BOT_REGION"], "global")
            # A group or channel to join is kept only where the bot is an administrator; each bot has its own.
            with patch("goku_admin.bot_config.Telegram") as telegram:
                telegram.return_value.call.return_value = {"status": "left"}
                with self.assertRaisesRegex(Exception, "quản trị viên"):
                    shop_config.save("telegram", {"JOIN_GROUP": ["https://t.me/nhom_shop"]})
                telegram.return_value.call.return_value = {"status": "administrator"}
                shop_config.save("telegram", {"JOIN_GROUP": ["https://t.me/nhom_shop"]})
                shop_config.save("binance", {"GLOBAL_JOIN_CHANNEL": ["@global_news"]}, own)
                self.assertEqual(telegram.return_value.call.call_args.kwargs, {"chat_id": "@global_news", "user_id": 777777})
            with self.assertRaisesRegex(Exception, "thêm ID"):
                shop_config.save("telegram", {"JOIN_CHANNEL": ["https://t.me/+AbCdEf123456"]})
            self.assertEqual((shop_config.read()["JOIN_GROUP"], own.read()["JOIN_CHANNEL"]), ("https://t.me/nhom_shop", "@global_news"))
            shop_config.save("telegram", {"JOIN_GROUP": [""]})
            self.assertFalse(shop_config.read()["JOIN_GROUP"])
            # The Global token field keeps the token when empty and takes only a new token of the same bot.
            shop_config.save("binance", {"GLOBAL_BOT_TOKEN": [""]}, own)
            self.assertEqual(own.read()["BOT_TOKEN"], "777777:fixture")
            with self.assertRaises(Exception):
                shop_config.save("binance", {"GLOBAL_BOT_TOKEN": ["888888:other"]}, own)
            with patch("goku_admin.bot_config.telegram_identity", return_value=("777777", "OwnerGlobalBot", False)):
                shop_config.save("binance", {"GLOBAL_BOT_TOKEN": ["777777:rotated"]}, own)
            self.assertEqual(own.read()["BOT_TOKEN"], "777777:rotated")
            self.assertNotIn("BOT_TOKEN=777777", (shop.directory / ".env").read_text(encoding="utf-8"))
            supervisor = Supervisor(registry, Path(directory))
            process = Mock()
            process.poll.return_value = None
            with patch("goku_admin.tenant_worker.subprocess.Popen", return_value=process) as start:
                supervisor.reconcile()
            envs = [call.kwargs["env"] for call in start.call_args_list]
            self.assertEqual(len(envs), 2)
            glob = next(env for env in envs if env["GOKU_BOT_ID"] == "777777")
            self.assertEqual(glob["GOKU_SHOP_DB"], str(shop.database))
            self.assertEqual(glob["GOKU_SHARED_ENV"], str(shop.directory / ".env"))
            self.assertEqual(glob["MARKET_ACCOUNT"], "owner")
            registry.set_global_enabled("owner", False)
            self.assertFalse(registry.global_bot("owner").enabled)
            self.assertTrue(registry.find("owner").enabled)

    def test_import_shop_applies_aliases_before_the_worker_can_start(self):
        with TemporaryDirectory() as directory:
            registry = TenantBots(Path(directory))
            values = {"TELEGRAM_BOT_TOKEN": "654321:fixture", "SHOP_NAME": "Imported shop",
                      "ADMIN_IDS": "750000", "SEPAY_ACCOUNT": "00123456", "SEPAY_BANK": "MBBank",
                      "SEPAY_WEBHOOK_SECRET": "webhook-only", "BINANCE_PAY_API_KEY": "fixture-key",
                      "BINANCE_PAY_API_SECRET": "fixture-secret", "BINANCE_VND_PER_USDT": "25000",
                      "CATALOG_BRAND_LOGOS": "0"}
            with patch("goku_admin.tenants.telegram_identity", return_value=("654321", "ImportedShopBot", False)):
                tenant = import_shop(registry, "owner", values)
            self.assertTrue(tenant.enabled)
            config = BotConfiguration(tenant.database, managed=True).read()
            self.assertEqual(config["BOT_TOKEN"], "654321:fixture")
            self.assertEqual(config["CATALOG_BRAND_LOGOS"], "0")
            self.assertEqual(config["SEPAY_QR_BANK"], "MBBank")
            self.assertNotIn("SEPAY_API_TOKEN", config)
            self.assertEqual(config["BINANCE_API_SECRET"], "fixture-secret")
            self.assertEqual(config["BINANCE_USDT_VND_RATE"], "25000")
            updated = import_shop(registry, "owner", {"SHOP_NAME": "Example Shop"})
            config = BotConfiguration(updated.database, managed=True).read()
            self.assertEqual(config["SHOP_NAME"], "Example Shop")
            self.assertEqual(config["BOT_TOKEN"], "654321:fixture")

    def test_deposits_are_approved_refused_or_closed_without_the_operator(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with closing(Market(root / "market.sqlite3")) as market:
                market.configure_deposits("0x" + "1a" * 20, "", 26_000)
                market.request_deposit("ctv", "bep20", "0x" + "ab" * 32, 2_000_000)
                market.request_deposit("ctv", "bep20", "0x" + "cd" * 32, 3_000_000)
                market.request_deposit("ctv", "bep20", "0x" + "ef" * 32, 1_000_000)
                market.request_deposit("ctv", "bep20", "0x" + "12" * 32, 1_000_000)
                market.db.execute("UPDATE deposits SET created = created - 3600 WHERE txid LIKE '0x12%'")
                market.db.commit()
            unknown = verdict("unknown", "Chưa xác nhận")
            answers = {"0x" + "ab" * 32: verdict("match", "Khớp"), "0x" + "cd" * 32: unknown,
                       "0x" + "ef" * 32: verdict("mismatch", "Sai địa chỉ"), "0x" + "12" * 32: unknown}
            with patch("goku_admin.tenant_worker.check_deposit", side_effect=lambda row, *_: answers[row["txid"]]):
                approve_deposits(root)
                approve_deposits(root)  # credits once
            with closing(Market(root / "market.sqlite3")) as market:
                states = {row["txid"][:4]: (row["state"], row["note"]) for row in market.deposits()}
                self.assertEqual(market.balance("ctv"), 52_000)
                self.assertEqual(states, {"0xab": ("approved", "Tự duyệt: Khớp"), "0xcd": ("pending", ""),
                                          "0xef": ("rejected", "Tự từ chối: Sai địa chỉ"), "0x12": ("rejected", "Hết hạn: Chưa xác nhận")})
