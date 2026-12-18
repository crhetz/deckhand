"""Fleet 5 compatibility: the same commands against a fake Fleet 5 server.

The fake answers with Fleet 5 names only (fleets, fleet_id, fleet_name, reports, os_name split
from os_version) and, like the real server, answers 410 Gone for paths Fleet 5 removed and 422
for the old team parameters. Every test also checks that deckhand never asked for an old path.
"""
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fakefleet import FakeFleet

from deckhand import cli, dex, support
from deckhand.api import Fleet, fleet_id_of, fleet_name_of, os_text
from deckhand.commands import actions

V = "/api/v1/fleet"
PC = {"id": 7, "display_name": "PC-0001", "hostname": "pc-0001", "hardware_serial": "SER123", "platform": "windows", "status": "online",
      "fleet_id": 3, "fleet_name": "Pilot", "os_name": "Windows 11 Enterprise", "os_version": "24H2"}
OLD = re.compile(r"/fleet/(teams|queries)\b|/hosts/identifier/|[?&]team_id=|/fleet/fleets/\d+/policies")
GONE = (410, {"message": "Gone", "errors": [{"name": "base", "reason": "Removed in Fleet 5. See the Fleet 5 upgrade guide."}]})


class Fleet5(FakeFleet):
    """A FakeFleet that refuses Fleet 4 paths and request names the way Fleet 5 does."""

    def __init__(self, routes):
        routes = dict(routes)
        routes.setdefault(("GET", V + "/version"), (200, {"version": "5.0.0"}))
        super().__init__(routes)

        class Strict(dict):
            def get(self_, key, default=None):
                method, path = key
                if OLD.search(path):
                    return GONE if "team_id=" not in path else (422, {"message": "team_id was removed; use fleet_id"})
                return dict.get(self_, key, default)

        self.routes = Strict(self.routes)

    def old_requests(self):
        return [p for m, p, _, b in self.requests if OLD.search(p) or (b and b'"team_id"' in b)]


class TTY(io.StringIO):
    def isatty(self):
        return True


class Fleet5Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="deckhand-f5-"))
        self.fake = Fleet5({
            ("GET", V + "/hosts/PC-0001"): (200, {"host": PC}),
            ("GET", V + "/hosts/7"): (200, {"host": PC}),
            ("GET", V + "/fleets?per_page=500"): (200, {"fleets": [{"id": 3, "name": "Pilot"}, {"id": 4, "name": "Main"}]}),
            ("GET", V + "/scripts?fleet_id=3&per_page=500"): (200, {"scripts": [{"id": 1, "name": "fix.ps1"}]}),
            ("POST", V + "/scripts/run/sync"): (200, {"output": "done", "exit_code": 0, "execution_id": "e-1"}),
            ("GET", V + "/me"): (200, {"user": {"name": "Pat", "global_role": None, "fleets": [{"id": 3, "name": "Pilot", "role": "observer_plus"}]}}),
        })
        env = {k: v for k, v in os.environ.items() if not k.startswith("DECKHAND_") and k != "FLEET_API_TOKEN"}
        env.update({"DECKHAND_FLEET_URL": self.fake.url, "FLEET_API_TOKEN": "tok", "NO_COLOR": "1", "DECKHAND_NO_SPINNER": "1",
                    "DECKHAND_CONFIG": str(self.tmp / "none.json"), "DECKHAND_CACHE_DIR": str(self.tmp / "cache"),
                    "DECKHAND_LOG_DIR": str(self.tmp / "logs"), "DECKHAND_DIAG_DIR": str(self.tmp / "diag")})
        self.patches = [mock.patch.dict(os.environ, env, clear=True), mock.patch.object(actions.time, "sleep", lambda s: None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.fake.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def deckhand(self, *args, answers=None):
        out, err = io.StringIO(), io.StringIO()
        stdin = TTY("\n".join(answers) + "\n") if answers is not None else io.StringIO("")
        with mock.patch("sys.stdin", stdin), mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            rc = cli.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def tearDownCheck(self):
        self.assertEqual(self.fake.old_requests(), [], "deckhand used a path or name that Fleet 5 removed")

    def test_host_card_finds_by_name_and_shows_fleet_and_os(self):
        rc, out, err = self.deckhand("host", "PC-0001")
        self.assertEqual(rc, 0, err)
        self.assertIn("Pilot", out)
        self.assertIn("Windows 11 Enterprise 24H2", out)
        self.tearDownCheck()

    def test_hosts_in_a_fleet_sends_fleet_id(self):
        self.fake.routes[("GET", V + "/hosts?per_page=50&device_mapping=true&populate_end_users=true&order_key=display_name&fleet_id=3")] = (200, {"hosts": [PC]})
        rc, out, err = self.deckhand("hosts", "--fleet", "Pilot")
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0001", out)
        self.tearDownCheck()

    def test_scripts_list_and_saved_run_use_fleet_id(self):
        rc, out, err = self.deckhand("scripts", "--fleet", "Pilot")
        self.assertEqual(rc, 0, err)
        self.assertIn("fix.ps1", out)
        rc, out, err = self.deckhand("run", "PC-0001", "--saved", "fix.ps1", "--no-log", answers=["y"])
        self.assertEqual(rc, 0, err)
        body = [json.loads(b) for m, p, _, b in self.fake.requests if m == "POST" and p.endswith("/scripts/run/sync")][0]
        self.assertEqual(body, {"host_id": 7, "script_name": "fix.ps1", "fleet_id": 3})
        self.tearDownCheck()

    def test_dex_reads_reports_and_policies_from_fleet5_paths(self):
        row = {"host_id": 7, "host_name": "PC-0001", "last_fetched": "2026-12-08T14:00:00Z",
               "columns": {"dex_status": "good", "reasons": "", "unknown": "", "app_crashes_7d": "0", "uptime_days": "1"}}
        self.fake.routes.update({
            ("GET", V + "/reports?per_page=1000&fleet_id=3"): (200, {"reports": [{"id": 7, "name": dex.REPORT}, {"id": 8, "name": dex.CRASH_REPORT}]}),
            ("GET", V + "/reports/7/report"): (200, {"results": [row]}),
            ("GET", V + "/reports/8/report"): (200, {"results": []}),
            ("GET", V + "/hosts?per_page=1000&device_mapping=true&populate_end_users=true&fleet_id=3"): (200, {"hosts": [PC]}),
            ("GET", V + "/policies?fleet_id=3&merge_inherited=true&per_page=500"): (200, {"policies": [
                {"name": "DEX - Disk space above 10% on C: (Windows)", "failing_host_count": 2}, {"name": "Other", "failing_host_count": 9}]}),
        })
        out = self.tmp / "dex.html"
        rc, _, err = self.deckhand("dex", "--no-open", "--fleet", "Pilot", "--logo", "none", "--out", str(out))
        self.assertEqual(rc, 0, err)
        html = out.read_text(encoding="utf-8")
        start = html.index("const DATA=") + len("const DATA=")
        data = json.loads(html[start:html.index(";</script>", start)])
        self.assertEqual(data["policies"], [{"name": "DEX - Disk space above 10% on C: (Windows)", "failing": 2}])
        self.tearDownCheck()

    def test_support_desk_role_comes_from_fleets(self):
        me = {"user": {"global_role": None, "fleets": [{"id": 3, "role": "technician"}]}}
        self.assertEqual(support.my_role(me, 3), 2)
        self.assertEqual(support.best_role(me), 2)

    def test_unknown_version_is_an_error_not_a_guess(self):
        self.fake.routes[("GET", V + "/version")] = (200, {"version": ""})
        rc, _, err = self.deckhand("host", "PC-0001")
        self.assertEqual(rc, 1)
        self.assertIn("did not say which version", err)


class HelperTests(unittest.TestCase):
    def test_fleet4_and_fleet5_host_shapes(self):
        f4 = {"team_id": 3, "team_name": "Pilot", "os_version": "Windows 11 Pro 24H2"}
        f5 = {"fleet_id": 3, "fleet_name": "Pilot", "os_name": "Windows 11 Pro", "os_version": "24H2"}
        for h in (f4, f5):
            self.assertEqual((fleet_id_of(h), fleet_name_of(h), os_text(h)), (3, "Pilot", "Windows 11 Pro 24H2"))
        self.assertEqual((fleet_id_of({}), fleet_name_of({})), (0, "Unassigned"))

    def test_host_lookup_path_follows_server_version(self):
        for ver, want in (("4.96.0", "/api/v1/fleet/hosts/identifier/SER%201"), ("5.0.0", "/api/v1/fleet/hosts/SER%201")):
            fake = FakeFleet({("GET", "/api/v1/fleet/version"): (200, {"version": ver})})
            try:
                cfg = mock.Mock(fleet_url=fake.url)
                self.assertEqual(Fleet(cfg, token="tok").host_by_identifier_path("SER 1"), want)
            finally:
                fake.close()


if __name__ == "__main__":
    unittest.main()
