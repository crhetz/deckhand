"""The everyday commands (host, hosts, labels, scripts, open, refetch, run, install, diag), run
in-process through cli.main against the fake Fleet. Confirmations get scripted answers; waits
don't sleep. Runs the same on macOS, Windows and Linux."""
import io
import json
import os
import shutil
import tempfile
import unittest

import schemacheck
from pathlib import Path
from unittest import mock

from fakefleet import FakeFleet
from needsps import needs_powershell

from deckhand.commands import base as base_cmds
from deckhand import browser, cli
from deckhand.commands import actions


class TTY(io.StringIO):
    def isatty(self):
        return True


PC = {"id": 7, "display_name": "PC-0001", "hostname": "pc-0001", "hardware_serial": "SER123", "platform": "windows",
      "status": "online", "team_id": 3, "team_name": "Pilot", "os_version": "Windows 11 Enterprise 24H2"}
MAC = dict(PC, id=8, display_name="MAC-0002", hostname="mac-0002", hardware_serial="SER456", platform="darwin")
OFF = dict(PC, id=9, display_name="PC-0003", hostname="pc-0003", hardware_serial="SER789", status="offline")
H = "/api/v1/fleet/hosts"
SW = H + "/7/software?available_for_install=true&per_page=500"


def jdata(out, kind=None):
    """The data of deckhand's --json envelope ({"deckhand": 1, "kind": ..., "data": ...})."""
    env = json.loads(out)
    assert env["deckhand"] == 1 and (kind is None or env["kind"] == kind), env
    return env["data"]


def ident(h):
    return ("GET", H + "/identifier/" + h["display_name"])


SCRIPTS3 = "/api/v1/fleet/scripts?fleet_id=3&per_page=500"


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="deckhand-cmd-"))
        self.fake = FakeFleet({
            ident(PC): (200, {"host": PC}), ident(MAC): (200, {"host": MAC}), ident(OFF): (200, {"host": OFF}),
            ("GET", H + "/7"): (200, {"host": PC}),
            ("GET", "/api/v1/fleet/fleets?per_page=500"): (200, {"teams": [{"id": 3, "name": "Pilot"}, {"id": 4, "name": "Main"}]}),
            ("GET", SCRIPTS3): (200, {"scripts": [{"id": 11, "name": "fix.ps1"}, {"id": 12, "name": "gone.ps1"}, {"id": 13, "name": "mac.sh"}]}),
        })
        self.diag = self.tmp / "diag"
        self.diag.mkdir()
        self.logs = self.tmp / "logs"
        env = {k: v for k, v in os.environ.items() if not k.startswith("DECKHAND_") and k != "FLEET_API_TOKEN"}
        env.update({"DECKHAND_FLEET_URL": self.fake.url, "FLEET_API_TOKEN": "tok", "NO_COLOR": "1", "DECKHAND_NO_SPINNER": "1",
                    "DECKHAND_CONFIG": str(self.tmp / "none.json"), "DECKHAND_CACHE_DIR": str(self.tmp / "cache"),
                    "DECKHAND_LOG_DIR": str(self.logs), "DECKHAND_DIAG_DIR": str(self.diag), "DECKHAND_BROWSER": "Microsoft Edge"})
        self.opened = []
        orig_json = base_cmds.Base.out_json

        def checked_json(app, data, raw=None, kind=None):   # every --json any test prints must match its schema
            if not (getattr(app, "opts", None) or {}).get("--raw"):
                schemacheck.check_envelope(json.dumps({"deckhand": 1, "kind": kind or app.cmd, "data": data}))
            return orig_json(app, data, raw=raw, kind=kind)
        self.patches = [mock.patch.dict(os.environ, env, clear=True),
                        mock.patch.object(base_cmds.Base, "out_json", checked_json),
                        mock.patch.object(actions.time, "sleep", lambda s: None),
                        mock.patch.object(browser, "open_url", lambda url, b: self.opened.append((url, b)))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.fake.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def deckhand(self, *args, answers=None):
        """Runs deckhand in-process. answers=None: stdin is not a terminal. Returns (rc, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        stdin = TTY("\n".join(answers) + "\n") if answers is not None else io.StringIO("")
        with mock.patch("sys.stdin", stdin), mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            rc = cli.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def posts(self):
        return [(p, json.loads(b) if b else None) for m, p, _, b in self.fake.requests if m == "POST"]

    # ------------------------------------------------------------------ host / hosts
    def test_host_card_and_json(self):
        rc, out, err = self.deckhand("host", "PC-0001")
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0001", out)
        rc, out, _ = self.deckhand("host", "PC-0001", "--json")
        self.assertEqual(jdata(out)["host"]["hardware_serial"], "SER123")
        for _, path, headers, _ in self.fake.requests:
            self.assertNotIn("tok", path)
            self.assertEqual(headers.get("Authorization"), "Bearer tok")

    def test_host_search_with_one_match_says_so(self):
        self.fake.routes[("GET", H + "?query=pc-00&per_page=20&device_mapping=true&populate_end_users=true")] = (200, {"hosts": [PC]})
        rc, out, err = self.deckhand("host", "pc-00")
        self.assertEqual(rc, 0, err)
        self.assertIn("using the one host that matches: PC-0001", err)

    def test_host_search_with_many_matches_lists_and_stops(self):
        self.fake.routes[("GET", H + "?query=pc&per_page=20&device_mapping=true&populate_end_users=true")] = (200, {"hosts": [PC, OFF]})
        rc, out, err = self.deckhand("host", "pc")
        self.assertEqual(rc, 1)
        self.assertIn("2 hosts match it", err)
        self.assertIn("PC-0003", err)
        self.assertEqual(out, "")

    def test_host_unknown(self):
        self.fake.routes[("GET", H + "?query=nope&per_page=20&device_mapping=true&populate_end_users=true")] = (200, {"hosts": []})
        rc, _, err = self.deckhand("host", "nope")
        self.assertEqual(rc, 1)
        self.assertIn("No host matches 'nope'", err)

    def test_host_usage(self):
        self.assertEqual(self.deckhand("host")[0], 2)
        self.assertEqual(self.deckhand("host", "a", "b")[0], 2)
        self.assertEqual(self.deckhand("host", "--nope")[0], 2)

    def test_hosts_filters_build_the_query(self):
        path = H + "?per_page=10&device_mapping=true&populate_end_users=true&order_key=display_name&query=pc&status=online&fleet_id=3"
        self.fake.routes[("GET", path)] = (200, {"hosts": [PC]})
        rc, out, err = self.deckhand("hosts", "pc", "--status", "online", "--fleet", "pilot", "--limit", "10")
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0001", out)
        rc, out, _ = self.deckhand("hosts", "pc", "--status", "online", "--fleet", "Pilot", "--limit", "10", "--json")
        self.assertEqual(jdata(out)["hosts"][0]["id"], 7)

    def test_hosts_bad_options(self):
        self.assertEqual(self.deckhand("hosts", "--limit", "x")[0], 2)
        self.assertEqual(self.deckhand("hosts", "--status", "asleep")[0], 2)
        rc, _, err = self.deckhand("hosts", "--fleet", "Nowhere")
        self.assertEqual(rc, 1)
        self.assertIn("No single fleet matches 'Nowhere'", err)

    def test_hosts_none_found(self):
        self.fake.routes[("GET", H + "?per_page=50&device_mapping=true&populate_end_users=true&order_key=display_name&query=zzz")] = (200, {"hosts": []})
        rc, out, err = self.deckhand("hosts", "zzz")
        self.assertEqual(rc, 0)
        self.assertIn("No hosts matching 'zzz'", err)

    # ------------------------------------------------------------------ labels / scripts
    def test_labels_and_label_hosts(self):
        self.fake.routes[("GET", "/api/v1/fleet/labels")] = (200, {"labels": [
            {"id": 11, "name": "test-devices", "label_type": "regular", "host_count": 1},
            {"id": 12, "name": "test-devices-2", "label_type": "regular", "host_count": 0}]})
        self.fake.routes[("GET", "/api/v1/fleet/labels/11/hosts?per_page=500&device_mapping=true")] = (200, {"hosts": [PC]})
        rc, out, err = self.deckhand("labels")
        self.assertEqual(rc, 0, err)
        self.assertIn("test-devices-2", out)
        rc, out, err = self.deckhand("labels", "test-devices")   # exact name wins over the longer one
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0001", out)
        rc, out, _ = self.deckhand("hosts", "--label", "TEST-DEVICES", "--json")
        self.assertEqual(jdata(out)["hosts"][0]["id"], 7)
        rc, out, _ = self.deckhand("labels", "--json")
        self.assertEqual(jdata(out, "labels")["labels"][0]["id"], 11)
        rc, out, _ = self.deckhand("labels", "test-devices", "--json")
        self.assertEqual(jdata(out, "label-hosts")["hosts"][0]["id"], 7)
        rc, out, _ = self.deckhand("labels", "--raw")
        self.assertEqual(json.loads(out)["labels"][0]["id"], 11)       # --raw: Fleet's own answer, no envelope
        rc, _, err = self.deckhand("labels", "devices")
        self.assertEqual(rc, 1)
        self.assertIn("matches more than one label (2)", err)

    def test_scripts_by_fleet_and_by_host(self):
        self.fake.routes[("GET", "/api/v1/fleet/scripts?fleet_id=3&per_page=500")] = (200, {"scripts": [{"id": 1, "name": "fix.ps1"}]})
        self.fake.routes[("GET", H + "/7/scripts?per_page=500")] = (200, {"scripts": [{"script_id": 1, "name": "fix.ps1"}]})
        rc, out, err = self.deckhand("scripts", "--fleet", "Pilot")
        self.assertEqual(rc, 0, err)
        self.assertIn("fix.ps1", out)
        rc, out, err = self.deckhand("scripts", "--host", "PC-0001", "--json")
        self.assertEqual(jdata(out)["scripts"][0]["name"], "fix.ps1")
        self.assertEqual(self.deckhand("scripts", "--host", "PC-0001", "--fleet", "Pilot")[0], 2)
        rc, _, err = self.deckhand("scripts")
        self.assertEqual(rc, 2)
        self.assertIn("Which fleet?", err)

    # ------------------------------------------------------------------ open
    def test_open_dashboard_host_and_url(self):
        self.assertEqual(self.deckhand("open")[0], 0)
        self.assertEqual(self.deckhand("open", "PC-0001")[0], 0)
        self.assertEqual(self.deckhand("open", "--url", "https://example.com/x")[0], 0)
        self.assertEqual(self.opened, [(self.fake.url + "/dashboard", "Microsoft Edge"),
                                       (self.fake.url + "/hosts/7", "Microsoft Edge"),
                                       ("https://example.com/x", "Microsoft Edge")])

    def test_open_failure_is_said_not_hidden(self):
        def boom(url, b):
            raise browser.BrowserError("Microsoft Edge is not installed")
        with mock.patch.object(browser, "open_url", boom):
            rc, _, err = self.deckhand("open")
        self.assertEqual(rc, 1)
        self.assertIn("Microsoft Edge is not installed, so the link was not opened", err)

    # ------------------------------------------------------------------ refetch
    def test_refetch_waits_until_reported(self):
        self.fake.routes[("POST", H + "/7/refetch")] = (200, {})
        seen = []

        def host_now(fake):
            seen.append(1)
            return 200, {"host": dict(PC, refetch_requested=len(seen) < 2)}
        self.fake.routes[("GET", H + "/7")] = (host_now, None)
        rc, _, err = self.deckhand("refetch", "PC-0001")
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0001 reported back", err)
        self.assertEqual(len(seen), 2)

    def test_refetch_no_wait_and_offline(self):
        self.fake.routes[("POST", H + "/7/refetch")] = (200, {})
        self.fake.routes[("POST", H + "/9/refetch")] = (200, {})
        rc, _, err = self.deckhand("refetch", "PC-0001", "--no-wait")
        self.assertEqual(rc, 0, err)
        self.assertIn("Check in a minute", err)
        rc, _, err = self.deckhand("refetch", "PC-0003")
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0003 is offline", err)

    # ------------------------------------------------------------------ run
    def script(self, name, text):
        p = self.tmp / name
        p.write_text(text)
        return str(p)

    def test_run_asks_first_and_saves_a_log(self):
        self.fake.routes[("POST", "/api/v1/fleet/scripts/run/sync")] = (200, {
            "output": "hello\nRESULT: PASS  3 pass, 0 fail, 0 warn\n", "exit_code": 0, "execution_id": "e1"})
        f = self.script("check.ps1", "Write-Output hello\n")
        rc, out, err = self.deckhand("run", "PC-0001", f, answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Run check.ps1 on PC-0001", err)
        self.assertIn("Runs as", err)
        self.assertIn("All checks passed", err)
        self.assertIn("hello", out)
        self.assertEqual(self.posts(), [("/api/v1/fleet/scripts/run/sync", {"host_id": 7, "script_contents": "Write-Output hello\n"})])
        logs = list(self.logs.glob("run-PC-0001-*.txt"))
        self.assertEqual(len(logs), 1)
        self.assertIn("exit code 0, execution e1", logs[0].read_text())

    def test_run_enter_means_no(self):
        f = self.script("check.ps1", "Write-Output hello\n")
        rc, _, err = self.deckhand("run", "PC-0001", f, answers=[""])
        self.assertEqual(rc, 0)
        self.assertIn("Stopped. Nothing ran.", err)
        self.assertEqual(self.posts(), [])

    def test_run_without_a_terminal_refuses(self):
        f = self.script("check.ps1", "Write-Output hello\n")
        rc, _, err = self.deckhand("run", "PC-0001", f)
        self.assertEqual(rc, 1)
        self.assertIn("no terminal to ask on", err)
        self.assertEqual(self.posts(), [])

    def test_run_checks_the_script_before_asking(self):
        cases = [("PC-0001", self.script("a.sh", "echo hi\n"), "a .sh script needs a Mac or Linux host"),
                 ("MAC-0002", self.script("b.ps1", "x\n"), "a .ps1 script needs a Windows host"),
                 ("PC-0001", self.script("c.txt", "x\n"), "not c.txt"),
                 ("PC-0001", self.script("d.ps1", ""), "is empty"),
                 ("PC-0001", self.script("e.ps1", "x" * 10001), "at most 10,000"),
                 ("PC-0001", str(self.tmp / "missing.ps1"), "No file")]
        for host, f, msg in cases:
            rc, _, err = self.deckhand("run", host, f, answers=["y"])
            self.assertEqual(rc, 1, (f, err))
            self.assertIn(msg, err)
        self.assertEqual(self.posts(), [])

    def test_run_usage(self):
        self.assertEqual(self.deckhand("run")[0], 2)
        self.assertEqual(self.deckhand("run", "PC-0001")[0], 2)
        self.assertEqual(self.deckhand("run", "PC-0001", "--list", "x")[0], 2)
        self.assertEqual(self.deckhand("run", "PC-0001", "PC-0003", "--list")[0], 2)
        self.assertEqual(self.deckhand("run", "PC-0001", "x.ps1", "--online-only")[0], 2)
        self.assertEqual(self.deckhand("run", "PC-0001,PC-0003", "x.ps1", "--parallel", "0")[0], 2)

    def test_run_saved_script_and_failures(self):
        self.fake.routes[("POST", "/api/v1/fleet/scripts/run/sync")] = (200, {"output": "nope\n", "exit_code": 3})
        rc, _, err = self.deckhand("run", "PC-0001", "--saved", "fix.ps1", "--no-log", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("Script exited with code 3", err)
        self.assertEqual(self.posts()[0][1], {"host_id": 7, "script_name": "fix.ps1", "fleet_id": 3})
        self.assertEqual([f.name for f in self.logs.glob("run-*")], [])   # --no-log: no output file (the audit line is still kept)
        self.fake.routes[("POST", "/api/v1/fleet/scripts/run/sync")] = (404, {"message": "not found"})
        rc, _, err = self.deckhand("run", "PC-0001", "--saved", "gone.ps1", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("No script named 'gone.ps1' in Pilot", err)

    def test_run_host_timeout_and_broken_diagnostic(self):
        f = self.script("check.ps1", "x\n")
        self.fake.routes[("POST", "/api/v1/fleet/scripts/run/sync")] = (200, {"host_timeout": True, "message": "timed out"})
        rc, _, err = self.deckhand("run", "PC-0001", f, answers=["y"])
        self.assertEqual(rc, 4)
        self.assertIn("did not answer within about 5 minutes", err)
        self.fake.routes[("POST", "/api/v1/fleet/scripts/run/sync")] = (200, {
            "output": "At line:3 char:1\nRESULT: PASS  1 pass, 0 fail, 0 warn\n", "exit_code": 0})
        rc, _, err = self.deckhand("run", "PC-0001", f, answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("Diagnostic script broke", err)

    def test_run_offline_host_warns(self):
        f = self.script("check.ps1", "x\n")
        rc, _, err = self.deckhand("run", "PC-0003", f, answers=["n"])
        self.assertEqual(rc, 0)
        self.assertIn("PC-0003 is offline", err)

    # ------------------------------------------------------------------ install
    def software(self, status="-", uuid=None):
        last = {"install_uuid": uuid} if uuid else None
        return {"software": [
            {"id": 21, "name": "Notepad++", "status": status,
             "software_package": {"name": "npp.8.6.exe", "version": "8.6", "last_install": last}},
            {"id": 22, "name": "Zoom Workplace", "status": None, "software_package": {"name": "zoom.msi", "version": "6.2"}}]}

    def test_install_list_and_json(self):
        self.fake.routes[("GET", SW)] = (200, self.software())
        rc, out, err = self.deckhand("install", "PC-0001", "--list")
        self.assertEqual(rc, 0, err)
        self.assertIn("Zoom Workplace", out)
        rc, out, _ = self.deckhand("install", "PC-0001", "--json")
        self.assertEqual(len(jdata(out)["software"]), 2)
        rc, _, err = self.deckhand("install", "PC-0001")
        self.assertEqual(rc, 0)
        self.assertIn("Install one: deckhand install PC-0001", err)

    def test_install_waits_and_shows_the_output(self):
        answers = iter([self.software(), self.software("pending_install"), self.software("installed", "u-1")])
        self.fake.routes[("GET", SW)] = (lambda fake: (200, next(answers)), None)
        self.fake.routes[("POST", H + "/7/software/21/install")] = (202, {})
        self.fake.routes[("GET", "/api/v1/fleet/software/install/u-1/results")] = (200, {"results": {"output": "installed ok"}})
        rc, out, err = self.deckhand("install", "PC-0001", "notepad++", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Install Notepad++ on PC-0001", err)
        self.assertIn("Installed Notepad++", err)
        self.assertIn("# Install script\ninstalled ok", out)
        self.assertEqual([p for p, _ in self.posts()], [H + "/7/software/21/install"])
        self.assertEqual(len(list(self.logs.glob("install-PC-0001-*.txt"))), 1)

    def test_install_failed_is_exit_1(self):
        answers = iter([self.software(), self.software("failed_install", "u-2")])
        self.fake.routes[("GET", SW)] = (lambda fake: (200, next(answers)), None)
        self.fake.routes[("POST", H + "/7/software/21/install")] = (202, {})
        self.fake.routes[("GET", "/api/v1/fleet/software/install/u-2/results")] = (200, {"results": {"output": "exit 1603"}})
        rc, out, err = self.deckhand("install", "PC-0001", "npp.8.6.exe", "--no-wait", answers=["y"])
        self.assertEqual(rc, 0, err)  # --no-wait: queued is success
        self.assertIn("Queued in Fleet", err)
        answers = iter([self.software(), self.software("failed_install", "u-2")])
        rc, out, err = self.deckhand("install", "PC-0001", "Notepad", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("Notepad++ did not install", err)
        self.assertIn("exit 1603", out)

    def test_install_refuses_unknown_and_ambiguous_and_no(self):
        self.fake.routes[("GET", SW)] = (200, self.software())
        rc, _, err = self.deckhand("install", "PC-0001", "Chrome", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("Fleet offers no package called 'Chrome'", err)
        rc, _, err = self.deckhand("install", "PC-0001", "o", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("matches several packages", err)
        rc, _, err = self.deckhand("install", "PC-0001", "Zoom", answers=["n"])
        self.assertEqual(rc, 0)
        self.assertIn("Nothing was installed", err)
        self.assertEqual(self.posts(), [])
        self.assertEqual(self.deckhand("install", "PC-0001", "Zoom", "--json")[0], 2)
        self.assertEqual(self.deckhand("install", "PC-0001", "--timeout", "0")[0], 2)

    # ------------------------------------------------------------------ run by name (diag is an alias)
    def diags(self):
        (self.diag / "Get-Disk.ps1").write_text("# Get-Disk - Disk space and health (read-only)\nWrite-Output disk\n")
        (self.diag / "Invoke-Fix.ps1").write_text("# Invoke-Fix - Resets the cache\nRemove-Item C:\\x\n")
        self.fake.routes[("POST", "/api/v1/fleet/scripts/run/sync")] = (200, {"output": "disk\n", "exit_code": 0})

    def test_run_by_name_from_diag_folder(self):
        self.diags()
        for cmd in ("run", "diag"):
            rc, _, err = self.deckhand(cmd, "PC-0001", "disk", answers=["y"])
            self.assertEqual(rc, 0, err)
            self.assertIn("Run Get-Disk.ps1 on PC-0001", err)
        self.assertIn("Write-Output disk", self.posts()[0][1]["script_contents"])
        self.assertEqual(len(list(self.logs.glob("run-*"))), 2)

    def test_run_by_name_from_fleet_library(self):
        self.diags()
        rc, _, err = self.deckhand("run", "PC-0001", "fix.ps1", "--no-log", answers=["y"])   # exact library name wins over Invoke-Fix.ps1
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.posts()[0][1], {"host_id": 7, "script_name": "fix.ps1", "fleet_id": 3})
        self.assertEqual([f.name for f in self.logs.glob("run-*")], [])   # --no-log: no output file (the audit line is still kept)
        rc, _, err = self.deckhand("diag", "PC-0001", "gone", "--no-log", answers=["y"])     # part of a library name, via diag
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.posts()[1][1]["script_name"], "gone.ps1")
        self.assertEqual([f.name for f in self.logs.glob("run-*")], [])   # --no-log: no output file (the audit line is still kept)   # --no-log works the same for diag

    def test_run_pick_list_and_ambiguous(self):
        self.diags()
        rc, _, err = self.deckhand("run", "PC-0001", answers=["2", "n"])   # no name: pick from everything
        self.assertEqual(rc, 0, err)
        self.assertIn("Invoke-Fix.ps1", err)
        self.assertIn("(changes the PC)", err)
        self.assertNotIn("mac.sh", err)   # only Windows scripts for a Windows host
        rc, _, err = self.deckhand("run", "PC-0001", "fix", answers=["y"])   # Invoke-Fix.ps1 and fix.ps1 match: exact name wins
        self.assertEqual(rc, 0, err)
        self.assertIn("'fix' -> fix.ps1", err)
        self.assertIn("deckhand run PC-0001 Invoke-Fix", err)   # how to get the other one
        self.assertEqual(len(self.posts()), 1)
        for n in ("Invoke-PrinterReset.ps1", "Invoke-PrinterPurge.ps1"):
            (self.diag / n).write_text("Remove-Item C:\\x\n")
        rc, _, err = self.deckhand("run", "PC-0001", "printer")              # no terminal, nothing to go on: listed, never guessed
        self.assertEqual(rc, 1)
        self.assertIn("matches more than one script", err)
        rc, _, err = self.deckhand("run", "PC-0001", "printer", answers=["1", "n"])
        self.assertIn("matches 2 of them", err)
        self.assertIn("Enter=1", err)
        rc, _, err = self.deckhand("run", "PC-0001", "printer", answers=["n"])   # the pick is remembered for 'printer'
        self.assertIn("your last pick for 'printer'", err)
        self.assertIn("Run Invoke-PrinterPurge.ps1", err)
        self.assertEqual(self.deckhand("run", "PC-0001", "invoke", answers=["x"])[0], 2)   # nothing picked
        self.assertEqual(self.deckhand("run", "PC-0001", "nothing")[0], 1)
        self.assertEqual(self.deckhand("diag")[0], 2)
        self.assertEqual(self.deckhand("run", "PC-0001")[0], 2)                  # no name, no terminal
        self.assertEqual(len(self.posts()), 1)

    def test_run_saved_keeps_to_library(self):
        self.diags()
        self.assertEqual(self.deckhand("run", "PC-0001", "--saved", "disk")[0], 1)   # Get-Disk.ps1 is in the diag folder only
        rc, _, err = self.deckhand("run", "PC-0001", "--saved", "fix", "--no-log", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.posts()[0][1]["script_name"], "fix.ps1")

    @needs_powershell
    def test_run_list(self):
        self.diags()
        rc, out, err = self.deckhand("run", "--list")   # no host and no default fleet: the diag folder
        self.assertEqual(rc, 0, err)
        self.assertIn("Get-Disk.ps1\tdiag folder\tread-only\tDisk space and health (read-only)", out)
        self.assertIn("Invoke-Fix.ps1\tdiag folder\tchanges PC\tResets the cache", out)
        rc, out, err = self.deckhand("diag", "PC-0001", "-l")
        self.assertEqual(rc, 0, err)
        self.assertIn("fix.ps1\tfleet\t-\tPilot library", out)
        self.assertNotIn("mac.sh", out)
        self.assertEqual(self.deckhand("run", "PC-0001", "disk", "--list")[0], 2)

    def test_run_list_with_no_scripts(self):
        rc, _, err = self.deckhand("diag", "--list")
        self.assertEqual(rc, 1)
        self.assertIn("No scripts in", err)


if __name__ == "__main__":
    unittest.main()
