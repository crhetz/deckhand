"""2.7: lint (size, read-only, diag format, split, strip), --dry-run, several hosts on install/cancel/move,
run --wait-busy, logs, the -v call summary, the tidy_layout setting and FakeFleet's headers."""
import json
import unittest

from test_commands import jdata
import urllib.request
from pathlib import Path

import test_commands as tc
from fakefleet import FakeFleet
from needsps import needs_powershell
from test_cancel import INSTALL, SCRIPT1, SCRIPT3, Q
from test_commands import H, OFF, PC, SW, ident

from deckhand import endpoints as E
from deckhand import lint, tidy

V = "/api/v1/fleet"
RUN = ("POST", V + "/scripts/run/sync")
BUSY = (409, {"message": "Validation Failed", "errors": [{"name": "script_id", "reason":
        "A script is already running on this host. Please wait about 5 minutes to let it finish."}]})
SECTION_DIAG = """# Get-AcmeBigDiag.ps1 - READ-ONLY check of the ACME widget
$ErrorActionPreference = 'Continue'
$fail = 0
function Out-Section($t) { Write-Output $t }
function Out-Check($s, $c, $d) { Write-Output ("  {0,-4}  {1}  {2}" -f $s, $c, $d); if ($s -eq 'FAIL') { $script:fail++ } }
Out-Section 'One'
%s
Out-Section 'Two'
%s
# ---- Result
$Verdict = if ($fail) { 'FAIL' } else { 'PASS' }
Write-Output "RESULT: $Verdict"
if ($fail) { exit 1 }
"""


def big_diag():
    body = "\n".join("Out-Check 'PASS' 'check %d' (Get-Item 'C:\\Acme\\%d' -ErrorAction SilentlyContinue)" % (i, i) for i in range(70))
    return SECTION_DIAG % (body, body)


class LintTests(unittest.TestCase):
    @needs_powershell
    def test_small_read_only_diag_passes(self):
        text = SECTION_DIAG % ("Out-Check 'PASS' 'a' 'b'", "Out-Check 'PASS' 'c' 'd'")
        r = lint.lint(text, "Get-AcmeDiag.ps1")
        self.assertTrue(r.ok, r.checks)
        self.assertTrue(r.diag)

    @needs_powershell
    def test_too_big_fails_and_split_fits(self):
        text = big_diag()
        self.assertGreater(len(text), lint.LIMIT)
        r = lint.lint(text, "Get-AcmeBigDiag.ps1")
        self.assertFalse(r.ok)
        self.assertIn("size", [c for s, c, _ in r.checks if s == "FAIL"])
        parts = lint.split(text, "Get-AcmeBigDiag.ps1")
        self.assertEqual([n for n, _ in parts], ["Get-AcmeBigDiag-part1.ps1", "Get-AcmeBigDiag-part2.ps1"])
        for name, t in parts:
            self.assertLess(len(t), lint.AIM, name)
            self.assertIn("RESULT:", t)
            self.assertTrue(lint.lint(t, name).ok, (name, lint.lint(t, name).checks))
            self.assertIn("(part ", t.splitlines()[0])

    def test_a_changing_diag_fails_a_preview_only_informs(self):
        text = "# Get-AcmeDiag.ps1 - checks\nRemove-Item C:\\x\nWrite-Output 'RESULT: PASS'\n"
        self.assertIn("read-only", [c for s, c, _ in lint.lint(text, "Get-AcmeDiag.ps1").checks if s == "FAIL"])
        other = lint.lint(text.replace("RESULT", "Done"), "Show-AcmePreview.ps1")
        self.assertIn(("INFO", "read-only"), [(s, c) for s, c, _ in other.checks])

    def test_no_section_calls_cannot_split(self):
        with self.assertRaises(lint.SplitError):
            lint.split("# x\n" + "Write-Output 1\n" * 2000, "Get-AcmeDiag.ps1")

    def test_strip_keeps_header_and_here_strings(self):
        text = "# Header - read-only\n# a comment\n\n$x = @'\n# kept\n'@\nWrite-Output $x\n"
        out = lint.strip(text, "ps1")
        self.assertTrue(out.startswith("# Header"))
        self.assertIn("# kept", out)
        self.assertNotIn("# a comment", out)


class LintCommandTests(unittest.TestCase):
    setUp, tearDown, deckhand = tc.CommandTests.setUp, tc.CommandTests.tearDown, tc.CommandTests.deckhand

    @needs_powershell
    def test_lint_by_name_in_diag_folder_no_fleet_call(self):
        (self.diag / "Get-AcmeDiag.ps1").write_text(SECTION_DIAG % ("Out-Check 'PASS' 'a' 'b'", ""), encoding="utf-8")
        rc, out, err = self.deckhand("lint", "Get-AcmeDiag")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("RESULT: PASS", out)
        self.assertEqual(self.fake.requests, [])

    def test_lint_json_and_fail_exit(self):
        f = self.tmp / "Get-AcmeBigDiag.ps1"
        f.write_text(big_diag(), encoding="utf-8")
        rc, out, _ = self.deckhand("lint", str(f), "--json")
        self.assertEqual(rc, 1)
        self.assertFalse(jdata(out, "lint")[0]["ok"])

    @needs_powershell
    def test_split_writes_parts_and_never_overwrites(self):
        f = self.tmp / "Get-AcmeBigDiag.ps1"
        f.write_text(big_diag(), encoding="utf-8")
        rc, _, err = self.deckhand("lint", str(f), "--split")
        self.assertEqual(rc, 0, err)
        p1 = self.tmp / "Get-AcmeBigDiag-part1.ps1"
        self.assertTrue(p1.is_file())
        before = p1.read_text(encoding="utf-8")
        rc, _, err = self.deckhand("lint", str(f), "--split")
        self.assertNotEqual(rc, 0)
        self.assertIn("Already there", err)
        self.assertEqual(p1.read_text(encoding="utf-8"), before)

    def test_missing_script(self):
        rc, _, err = self.deckhand("lint", "nope")
        self.assertNotEqual(rc, 0)
        self.assertIn("No script nope", err)


class DryRunTests(unittest.TestCase):
    setUp, tearDown, deckhand, posts = tc.CommandTests.setUp, tc.CommandTests.tearDown, tc.CommandTests.deckhand, tc.CommandTests.posts

    def test_run_dry_run_shows_card_sends_nothing_without_terminal(self):
        (self.diag / "Fix-Acme.ps1").write_text("# Fix-Acme.ps1 - fixes\nRemove-Item C:\\x\n", encoding="utf-8")
        rc, _, err = self.deckhand("run", "PC-0001", "Fix-Acme", "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("Run Fix-Acme.ps1 on PC-0001", err)
        self.assertIn("Nothing was sent", err)
        self.assertEqual(self.posts(), [])
        self.assertFalse(self.logs.exists() and list(self.logs.iterdir()))

    def test_move_dry_run(self):
        rc, _, err = self.deckhand("move", "PC-0001", "--fleet", "Main", "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("Move PC-0001 to Main", err)
        self.assertEqual(self.posts(), [])

    def test_install_dry_run(self):
        self.fake.routes[("GET", SW)] = (200, {"software": [{"id": 22, "name": "Zoom Workplace", "status": None,
                                                              "software_package": {"name": "zoom.msi", "version": "6.2"}}]})
        rc, _, err = self.deckhand("install", "PC-0001", "zoom", "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.posts(), [])
        self.assertIn("Nothing was sent", err)

    def test_cancel_dry_run(self):
        self.fake.routes[("GET", Q)] = (200, {"activities": [SCRIPT1], "meta": {}})
        rc, _, err = self.deckhand("cancel", "PC-0001", "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertFalse([r for r in self.fake.requests if r[0] == "DELETE"])


class ManyHostsTests(unittest.TestCase):
    setUp, tearDown, deckhand, posts = tc.CommandTests.setUp, tc.CommandTests.tearDown, tc.CommandTests.deckhand, tc.CommandTests.posts

    def zoom(self, hid):
        self.fake.routes[("GET", E.host_software(hid))] = (200, {"software": [{"id": 22, "name": "Zoom Workplace", "status": None,
                                                                              "software_package": {"name": "zoom.msi", "version": "6.2"}}]})
        self.fake.routes[("POST", E.host_software_install(hid, 22))] = (202, {})

    def test_install_on_two_hosts_one_question_queued_and_logged(self):
        self.zoom(7)
        self.zoom(9)
        rc, _, err = self.deckhand("install", "PC-0001,PC-0003", "zoom", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(err.count("[y/N]"), 1)
        self.assertEqual([p for p, _ in self.posts()], [E.host_software_install(7, 22), E.host_software_install(9, 22)])
        self.assertTrue(list(self.logs.glob("install-2-hosts-*.txt")))

    def test_install_leaves_out_a_host_without_the_package(self):
        self.zoom(7)
        self.fake.routes[("GET", E.host_software(9))] = (200, {"software": []})
        rc, _, err = self.deckhand("install", "PC-0001,PC-0003", "zoom", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Left out PC-0003", err)
        self.assertEqual([p for p, _ in self.posts()], [E.host_software_install(7, 22)])

    def test_install_many_enter_is_no(self):
        self.zoom(7)
        self.zoom(9)
        rc, _, _ = self.deckhand("install", "PC-0001,PC-0003", "zoom", answers=[""])
        self.assertEqual(rc, 0)
        self.assertEqual(self.posts(), [])

    def test_cancel_two_hosts_one_question(self):
        q9 = E.host_upcoming_activities(9, per_page=500)
        self.fake.routes[("GET", Q)] = (200, {"activities": [SCRIPT1, INSTALL], "meta": {}})
        self.fake.routes[("GET", q9)] = (200, {"activities": [SCRIPT3], "meta": {}})
        for hid, u in ((7, "e-1"), (7, "i-2"), (9, "e-3")):
            self.fake.routes[("DELETE", E.host_upcoming_activity(hid, u))] = (204, {})
        rc, _, err = self.deckhand("cancel", "PC-0001", "PC-0003", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(err.count("[y/N]"), 1)
        deletes = [p for m, p, *_ in self.fake.requests if m == "DELETE"]
        self.assertEqual(deletes, [E.host_upcoming_activity(7, "i-2"), E.host_upcoming_activity(7, "e-1"), E.host_upcoming_activity(9, "e-3")])

    def test_cancel_many_no_terminal_cancels_nothing(self):
        self.fake.routes[("GET", Q)] = (200, {"activities": [SCRIPT1], "meta": {}})
        self.fake.routes[("GET", E.host_upcoming_activities(9, per_page=500))] = (200, {"activities": [], "meta": {}})
        rc, _, _ = self.deckhand("cancel", "PC-0001,PC-0003")
        self.assertNotEqual(rc, 0)
        self.assertFalse([r for r in self.fake.requests if r[0] == "DELETE"])

    def test_move_by_hosts_file(self):
        self.fake.routes[("POST", V + "/hosts/transfer")] = (200, {})
        f = self.tmp / "pcs.txt"
        f.write_text("PC-0001\n# a comment\nPC-0003\n", encoding="utf-8")
        rc, _, err = self.deckhand("move", "--hosts-file", str(f), "--fleet", "Main", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.posts(), [(V + "/hosts/transfer", {"fleet_id": 4, "hosts": [7, 9]})])


class WaitBusyTests(unittest.TestCase):
    tearDown, deckhand, posts = tc.CommandTests.tearDown, tc.CommandTests.deckhand, tc.CommandTests.posts

    def setUp(self):
        tc.CommandTests.setUp(self)
        (self.diag / "Get-AcmeDiag.ps1").write_text("# Get-AcmeDiag.ps1 - read-only\nWrite-Output 'RESULT: PASS'\n", encoding="utf-8")

    @needs_powershell
    def test_busy_without_wait_says_how(self):
        self.fake.routes[RUN] = BUSY
        rc, _, err = self.deckhand("run", "PC-0001", "Get-AcmeDiag", "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("--wait-busy", err)
        self.assertEqual(len(self.posts()), 1)

    @needs_powershell
    def test_busy_then_free_runs(self):
        answers = iter([BUSY, BUSY, (200, {"output": "  PASS  a  b\nRESULT: PASS  1 pass, 0 fail, 0 warn\n", "exit_code": 0})])
        self.fake.routes[RUN] = (lambda fake: next(answers), None)
        rc, _, err = self.deckhand("run", "PC-0001", "Get-AcmeDiag", "--yes", "--wait-busy", "10m")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.posts()), 3)
        self.assertIn("Trying again in a minute", err)

    def test_wait_busy_needs_a_time(self):
        rc, _, err = self.deckhand("run", "PC-0001", "Get-AcmeDiag", "--yes", "--wait-busy", "5h")
        self.assertNotEqual(rc, 0)
        self.assertIn("1m to 2h", err)
        self.assertEqual(self.posts(), [])


class LogsAndVerboseTests(unittest.TestCase):
    setUp, tearDown, deckhand = tc.CommandTests.setUp, tc.CommandTests.tearDown, tc.CommandTests.deckhand

    def test_logs_list_filter_last(self):
        self.logs.mkdir()
        (self.logs / "run-PC-0001-20261218-205523.txt").write_text("# Get-AcmeDiag.ps1 on PC-0001 (id 7) at x\n# exit code 0\nRESULT: PASS  3 pass\n", encoding="utf-8")
        (self.logs / "move-PC-0003-20261219-080000.txt").write_text("# move\n", encoding="utf-8")
        (self.logs / "notes.txt").write_text("not a log", encoding="utf-8")
        rc, out, _ = self.deckhand("logs", "--json")
        rows = jdata(out)
        self.assertEqual([r["kind"] for r in rows], ["move", "run"])
        self.assertEqual(rows[1]["result"], "PASS  3 pass")
        rc, out, _ = self.deckhand("logs", "PC-0001", "--last")
        self.assertEqual(rc, 0)
        self.assertIn("Get-AcmeDiag.ps1 on PC-0001", out)
        self.assertEqual(self.fake.requests, [])

    def test_logs_none_for_a_host(self):
        rc, _, err = self.deckhand("logs", "PC-0009")
        self.assertEqual(rc, 4)
        self.assertIn("No logs", err)

    def test_verbose_ends_with_call_count(self):
        rc, _, err = self.deckhand("-v", "host", "PC-0001")
        self.assertEqual(rc, 0, err)
        n = sum(1 for _ in self.fake.requests)
        self.assertIn("Fleet: %d call" % n, err.strip().splitlines()[-1])

    def test_no_summary_without_verbose(self):
        _, _, err = self.deckhand("host", "PC-0001")
        self.assertNotIn("Fleet: ", err)


class TidyLayoutTests(unittest.TestCase):
    def test_setting_names_extra_folders(self):
        self.assertEqual(tidy.extra_names(" team-tools, recordings/ ,,"), ["team-tools", "recordings"])
        lay = tidy.layout("gitops", ["team-tools"])
        self.assertIn("team-tools", lay)
        self.assertIn("gitops", lay)


class FakeFleetTests(unittest.TestCase):
    def test_headers_and_put(self):
        fake = FakeFleet({("PUT", "/x"): (200, {"ok": 1}, {"Retry-After": "3"})})
        try:
            req = urllib.request.Request(fake.url + "/x", data=b"{}", method="PUT")
            with urllib.request.urlopen(req) as r:
                self.assertEqual(r.headers["Retry-After"], "3")
                self.assertEqual(json.loads(r.read()), {"ok": 1})
        finally:
            fake.close()


del PC, OFF, ident, H, Path  # imported for the shared setUp's names only

if __name__ == "__main__":
    unittest.main()
