import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from deckhand import cli, dex

from fakefleet import FakeFleet

ROW = {"host_id": 42, "host_name": "PC-AB12CD3", "last_fetched": "2026-11-13T14:00:00Z",
       "columns": {"dex_status": "needs_attention", "reasons": "app_crashes not_restarted_14d", "unknown": "", "dex_schema": "1",
                   "app_crashes_7d": "12", "uptime_days": "15.2", "boot_s": "", "c_free_pct": "40", "model": "Latitude 7450",
                   "os_build": "26100.7019"}}
ROW2 = {"host_id": 43, "host_name": "PC-OK", "last_fetched": "2026-11-13T14:00:00Z",
        "columns": {"dex_status": "good", "reasons": "", "unknown": "", "app_crashes_7d": "0", "uptime_days": "1"}}
CRASH = {"host_id": 42, "columns": {"apps": json.dumps([{"app": "OUTLOOK.EXE", "crashes": 9, "module": "mso.dll", "version": "16.0.1"},
                                                         {"app": "ms-teams.exe", "crashes": 3}])}}
HOSTS = [{"id": 42, "display_name": "PC-AB12CD3", "seen_time": "2026-11-13T14:20:00Z", "hardware_model": "Latitude 7450", "platform": "windows",
          "device_mapping": [{"email": "jdoe@example.com", "source": "idp"}]},
         {"id": 43, "display_name": "PC-OK", "seen_time": "2026-11-13T13:00:00Z", "device_mapping": None, "platform": "windows"},
         {"id": 44, "display_name": "A-MAC", "platform": "darwin"}]


def routes(with_crash=True):
    qs = [{"id": 7, "name": dex.REPORT}] + ([{"id": 8, "name": dex.CRASH_REPORT}] if with_crash else [])
    return {
        ("GET", "/api/v1/fleet/fleets?per_page=500"): (200, {"teams": [{"id": 3, "name": "Pilot"}]}),
        ("GET", "/api/v1/fleet/reports?per_page=1000&fleet_id=3"): (200, {"queries": qs}),
        ("GET", "/api/v1/fleet/reports/7/report"): (200, {"results": [ROW, ROW2]}),
        ("GET", "/api/v1/fleet/reports/8/report"): (200, {"results": [CRASH]}),
        ("GET", "/api/v1/fleet/hosts?per_page=1000&device_mapping=true&populate_end_users=true&fleet_id=3"): (200, {"hosts": HOSTS}),
        ("GET", "/api/v1/fleet/fleets/3/policies"): (200, {"policies": [{"name": "DEX - Disk space above 10% on C: (Windows)", "failing_host_count": 1},
                                                                      {"name": "Other", "failing_host_count": 9}]}),
    }


class DexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, fake, *args):
        env = {"DECKHAND_FLEET_URL": fake.url, "FLEET_API_TOKEN": "tok", "DECKHAND_CACHE_DIR": str(self.dir),
               "DECKHAND_CONFIG": str(self.dir / "none.json"), "DECKHAND_DEFAULT_FLEET": "Pilot"}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["dex", "--no-open", *args])
        return code, out.getvalue(), err.getvalue()

    def page_data(self, path):
        html = Path(path).read_text(encoding="utf-8")
        start = html.index("const DATA=") + len("const DATA=")
        return html, json.loads(html[start:html.index(";</script>", start)])

    def test_builds_page_from_live_report(self):
        fake = FakeFleet(routes())
        try:
            logo = self.dir / "logo.png"
            logo.write_bytes(b"\x89PNG\r\n\x1a\n fake")
            code, out, err = self.run_cli(fake, "--logo", str(logo))
        finally:
            fake.close()
        self.assertEqual(code, 0, err)
        html, d = self.page_data(out.strip().splitlines()[-1])
        self.assertNotIn("/*DATA*/", html)
        self.assertEqual(d["source"], "live")
        self.assertEqual(d["team_hosts"], 2)  # the Mac is left out
        h = {x["host"]: x for x in d["hosts"]}
        self.assertEqual(h["PC-AB12CD3"]["reason_codes"], ["app_crashes", "not_restarted_14d"])
        self.assertEqual(h["PC-AB12CD3"]["user"], "jdoe")
        self.assertEqual(h["PC-AB12CD3"]["uptime_days"], 15.2)
        self.assertIsNone(h["PC-AB12CD3"]["boot_s"])  # empty stays empty, never 0
        self.assertEqual(h["PC-OK"]["user"], "")
        self.assertEqual(d["apps"][0], {"app": "OUTLOOK.EXE", "crashes": 9, "hosts": 1, "module": "mso.dll", "version": "16.0.1"})
        self.assertEqual(d["policies"], [{"name": "DEX - Disk space above 10% on C: (Windows)", "failing": 1}])
        self.assertTrue(d["logo"].startswith("data:image/png;base64,"))
        self.assertEqual(d["trend"]["needs_attention"], [1])
        self.assertIn("1 of 2 PCs need attention", err)
        self.assertTrue((self.dir / "dex" / "history-Pilot.json").is_file())
        # the token never lands in the page
        self.assertNotIn("tok", json.dumps(d).replace("stock", ""))

    def test_no_logo_by_default(self):
        fake = FakeFleet(routes())
        try:
            code, out, err = self.run_cli(fake)
        finally:
            fake.close()
        self.assertEqual(code, 0, err)
        self.assertIsNone(self.page_data(out.strip().splitlines()[-1])[1]["logo"])

    def test_missing_crash_report_is_said_not_hidden(self):
        fake = FakeFleet(routes(with_crash=False))
        try:
            code, out, err = self.run_cli(fake)
        finally:
            fake.close()
        self.assertEqual(code, 0, err)
        self.assertIn("No app-crash list", err)
        self.assertIn("no report named", self.page_data(out.strip().splitlines()[-1])[1]["apps_note"])

    def test_missing_logo_file_is_an_error(self):
        fake = FakeFleet(routes())
        try:
            code, out, err = self.run_cli(fake, "--logo", str(self.dir / "nope.png"))
        finally:
            fake.close()
        self.assertEqual(code, 1)
        self.assertIn("Logo file not found", err)

    def test_no_fleet_is_a_usage_error(self):
        env = {"DECKHAND_FLEET_URL": "https://example.invalid", "DECKHAND_CONFIG": str(self.dir / "none.json")}
        err = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.dict(os.environ, {"DECKHAND_DEFAULT_FLEET": ""}), contextlib.redirect_stderr(err):
            code = cli.main(["dex", "--no-open"])
        self.assertEqual(code, 2)
        self.assertIn("Which fleet?", err.getvalue())

    def test_history_keeps_one_point_per_day(self):
        p = self.dir / "h.json"
        dex.update_history(p, "2026-11-12", 5, 50)
        dex.update_history(p, "2026-11-13", 4, 40)
        t = dex.update_history(p, "2026-11-13", 3, 30)
        self.assertEqual(t, {"dates": ["2026-11-12", "2026-11-13"], "needs_attention": [5, 3], "crashes": [50, 30]})

    def test_script_end_in_data_is_escaped(self):
        page = dex.render({"hosts": [{"host": "</script><b>x"}]})
        self.assertNotIn("</script><b>", page)

    def test_minutes_since(self):
        now = datetime(2026, 11, 13, 14, 30, tzinfo=timezone.utc)
        self.assertEqual(dex.minutes_since("2026-11-13T14:20:00Z", now), 10)
        self.assertIsNone(dex.minutes_since("", now))


if __name__ == "__main__":
    unittest.main()
