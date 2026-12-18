"""deckhand tui, headless: it starts, lists hosts from the fake Fleet (through the real
`python -m deckhand ... --json` calls), filters, shows a host's details, and quits.
Skipped when Textual (the [tui] extra) is not installed."""
import asyncio
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fakefleet import FakeFleet

try:
    import textual  # noqa: F401
    from deckhand import config, tui
except ImportError:
    tui = None

ROOT = Path(__file__).resolve().parent.parent
PC = {"id": 7, "display_name": "PC-0001", "hardware_serial": "SER123", "platform": "windows", "status": "online",
      "team_id": 3, "team_name": "Pilot", "os_version": "Windows 11", "seen_time": "2026-11-13T10:00:00Z",
      "policies": [{"name": "Disk encrypted", "response": "pass", "critical": True}], "labels": [{"name": "test-devices"}]}
MAC = dict(PC, id=8, display_name="MAC-0002", hardware_serial="SER456", platform="darwin", status="offline", team_name="Main")


@unittest.skipIf(tui is None, "Textual is not installed (pip install textual)")
class TuiSmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="deckhand-tui-"))
        hosts = "/api/v1/fleet/hosts?per_page=500&device_mapping=true&populate_end_users=true&order_key=display_name"
        self.fake = FakeFleet({
            ("GET", hosts): (200, {"hosts": [PC, MAC]}),
            ("GET", "/api/v1/fleet/hosts/identifier/SER123"): (200, {"host": PC}),
            ("GET", "/api/v1/fleet/hosts/7/software?available_for_install=true&per_page=500"): (200, {"software": [
                {"id": 21, "name": "Notepad++", "status": "installed", "software_package": {"version": "8.6"}}]}),
            ("GET", "/api/v1/fleet/hosts/7/scripts?per_page=500"): (200, {"scripts": [{"script_id": 1, "name": "fix.ps1"}]}),
        })
        env = {k: v for k, v in os.environ.items() if not k.startswith("DECKHAND_") and k != "FLEET_API_TOKEN"}
        env.update({"DECKHAND_FLEET_URL": self.fake.url, "FLEET_API_TOKEN": "tok", "DECKHAND_CONFIG": str(self.tmp / "none.json"),
                    "DECKHAND_CACHE_DIR": str(self.tmp / "cache"), "PYTHONPATH": str(ROOT / "src")})
        self.env = mock.patch.dict(os.environ, env, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.fake.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_lists_filters_shows_details_and_quits(self):
        cfg = config.load()
        tui.CACHE_DIR = Path(cfg.cache_dir)
        tui.STATE_FILE = tui.CACHE_DIR / "tui.json"
        tui.FLEET_URL = cfg.fleet_url
        tui.CACHE_DIR.mkdir(parents=True)
        seen = {}

        async def drive():
            app = tui.DeckhandTui()
            async with app.run_test(size=(140, 45)) as pilot:
                table = app.query_one("#hosts")
                for _ in range(200):          # the host list loads in a thread, through deckhand itself
                    await pilot.pause(0.05)
                    if table.row_count:
                        break
                seen["rows"] = table.row_count
                for _ in range(200):          # the first row is highlighted, so its details load
                    await pilot.pause(0.05)
                    if app.detail.get("scripts"):
                        break
                seen["summary"] = str(app.query_one("#summary").render())
                seen["software"] = app.query_one("#software").row_count
                seen["scripts"] = app.query_one("#scripts").row_count
                await pilot.press("slash", *"mac")
                await pilot.pause(0.1)
                seen["filtered"] = table.row_count
                await pilot.press("escape", "q")
            seen["state"] = tui.STATE_FILE.read_text() if tui.STATE_FILE.exists() else ""

        asyncio.run(drive())
        self.assertEqual(seen["rows"], 2)
        self.assertIn("PC-0001", seen["summary"])
        self.assertEqual((seen["software"], seen["scripts"]), (1, 1))
        self.assertEqual(seen["filtered"], 1)
        self.assertIn('"query": "mac"', seen["state"])
        auth = {h.get("Authorization") for _, _, h, _ in self.fake.requests}
        self.assertEqual(auth, {"Bearer tok"})


if __name__ == "__main__":
    unittest.main()
