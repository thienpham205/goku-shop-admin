from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from goku_admin.bot_config import BotConfiguration
from goku_admin.tenant_import import import_shop
from goku_admin.tenant_worker import Supervisor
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
            updated = import_shop(registry, "owner", {"SUPPORT_USERNAME": "ExampleContact"})
            config = BotConfiguration(updated.database, managed=True).read()
            self.assertEqual(config["SUPPORT_USERNAME"], "ExampleContact")
            self.assertEqual(config["BOT_TOKEN"], "654321:fixture")
