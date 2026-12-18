"""Run the same GoKu Shop bot code for each configured workspace."""

from contextlib import closing
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
from threading import Event
from time import monotonic, time

from app.services.market import Market
from app.services.payments.binance import BinanceError
from app.services.supplier import CatalogError

from .deposit_check import check_deposit
from .tenants import GlobalBot, TenantBots

SOURCE_SYNC_SECONDS = 300
DEPOSIT_CHECK_SECONDS = 30
# A transfer is on the chain or in Binance within minutes; past this an unmatched request is closed, and money
# that really came later is credited by hand with Cộng tiền.
DEPOSIT_EXPIRE_SECONDS = 30 * 60


def bot_environment(tenant):
    allowed = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "TZ"}
    shared = {"GOKU_SHARED_ENV": str(tenant.shop_env), "GOKU_SHOP_DB": str(tenant.shop_db)} if isinstance(tenant, GlobalBot) else {}
    return {key: value for key, value in os.environ.items() if key.upper() in allowed} | shared | {
        "GOKU_BOT_ROOT": str(tenant.directory), "GOKU_BOT_ID": tenant.bot_id, "PYTHONUNBUFFERED": "1",
        # The market database sits beside the tenant directories, in the registry root.
        "MARKET_DB": str(tenant.directory.parent / "market.sqlite3"), "MARKET_ACCOUNT": tenant.owner,
    }


def sync_source(root):
    """Refresh the admin's source catalogs and the main source's market listings; returns how long to wait extra."""
    try:
        with closing(Market(root / "market.sqlite3")) as market:
            market.sync_providers()  # each other source keeps its own error, shown on its tab
            market.sync_source()
    except CatalogError as error:
        print(f"Chưa đồng bộ được nguồn hàng: {error}", flush=True)
        return error.retry_after
    except sqlite3.Error as error:
        print(f"Chưa đồng bộ được nguồn hàng: {error}", flush=True)
    return 0


def approve_deposits(root):
    """Settle every waiting market deposit without the operator: credit one the chain or Binance shows paid in full,
    refuse one that shows a different transfer, and close one still not found after DEPOSIT_EXPIRE_SECONDS."""
    try:
        with closing(Market(root / "market.sqlite3")) as market:
            settings, keys = market.deposit_settings(), market.binance_keys()
            for row in [row for row in market.deposits() if row["state"] == "pending"]:
                try:
                    result = check_deposit(row, settings, keys)
                except (BinanceError, OSError, ValueError, KeyError, TypeError, AttributeError):
                    continue  # the chain or Binance did not answer: next time
                if result["result"] == "match":
                    approve, note = True, "Tự duyệt: " + result["message"]
                elif result["result"] == "mismatch":
                    approve, note = False, "Tự từ chối: " + result["message"]
                elif time() - row["created"] > DEPOSIT_EXPIRE_SECONDS:
                    approve, note = False, "Hết hạn: " + result["message"]
                else:
                    continue  # not confirmed or not found yet: next time
                try:
                    market.settle_deposit(row["id"], approve, note)
                except ValueError:
                    pass  # the operator settled it meanwhile
    except sqlite3.Error as error:
        print(f"Chưa tự duyệt được tiền nạp ví chợ: {error}", flush=True)


class Supervisor:
    def __init__(self, registry, bot_source):
        self.registry = registry
        self.bot_source = bot_source
        self.processes = {}
        self.retry_at = {}
        self.stopping = {}

    def reconcile(self):
        now = monotonic()
        # A shop's Global bot runs beside its Vietnam bot, under its own key.
        bots = [(tenant.owner, tenant) for tenant in self.registry.all()]
        bots += [(bot.owner + "@global", bot) for bot in self.registry.global_bots()]
        for owner, tenant in bots:
            process = self.processes.get(owner)
            if process and process.poll() is not None:
                del self.processes[owner]
                requested_stop = self.stopping.pop(owner, None) is not None
                if tenant.enabled and not requested_stop:
                    self.retry_at[owner] = now + 30
                    self.registry.set_status(tenant, "error")
                    continue
                process = None
            if process and owner in self.stopping:
                if now - self.stopping[owner] > 30:
                    process.kill()
                self.registry.set_status(tenant, "stopping")
                continue
            if not tenant.enabled:
                self.retry_at.pop(owner, None)
                if process:
                    self.stop_process(process)
                    self.stopping[owner] = now
                self.registry.set_status(tenant, "stopping" if process else "stopped")
                continue
            if process:
                self.registry.set_status(tenant, "running" if tenant.ready_file.is_file() else "starting")
                continue
            if self.retry_at.get(owner, 0) > now:
                continue
            try:
                tenant.ready_file.unlink(missing_ok=True)
                self.processes[owner] = subprocess.Popen(
                    [sys.executable, "-X", "utf8", "-B", "-m", "app.main"],
                    cwd=self.bot_source, env=bot_environment(tenant), stdin=subprocess.DEVNULL,
                )
            except OSError:
                self.retry_at[owner] = now + 30
                self.registry.set_status(tenant, "error")
            else:
                self.retry_at.pop(owner, None)
                self.registry.set_status(tenant, "starting")

    @staticmethod
    def stop_process(process):
        try:
            if os.name == "nt":
                process.terminate()
            else:
                process.send_signal(signal.SIGINT)
        except ProcessLookupError:
            pass

    def close(self):
        for process in self.processes.values():
            if process.poll() is None:
                self.stop_process(process)
        deadline = monotonic() + 30
        for process in self.processes.values():
            try:
                process.wait(timeout=max(0, deadline - monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    registry = TenantBots(Path(os.environ["TENANT_ROOT"]))
    bot_source = Path(os.environ["BOT_SOURCE"]).resolve()
    if not (bot_source / "app" / "main.py").is_file():
        raise SystemExit("BOT_SOURCE phải trỏ tới thư mục chứa app/main.py của GoKu Shop Bot.")
    shutdown = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: shutdown.set())
    with closing(sqlite3.connect(registry.root / "worker-lock.sqlite3", timeout=0)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        supervisor = Supervisor(registry, bot_source)
        next_sync = next_deposits = 0
        try:
            while not shutdown.is_set():
                supervisor.reconcile()
                if monotonic() >= next_sync:
                    next_sync = monotonic() + SOURCE_SYNC_SECONDS + sync_source(registry.root)
                if monotonic() >= next_deposits:
                    approve_deposits(registry.root)
                    next_deposits = monotonic() + DEPOSIT_CHECK_SECONDS
                shutdown.wait(2)
        finally:
            supervisor.close()


if __name__ == "__main__":
    main()
