"""3.0: one safety path (commands/changes.py) and one audit log (change.py) for every change to a PC."""
import re
import unittest

from test_commands import jdata
from pathlib import Path

import test_commands as tc
from test_cancel import INSTALL, Q, SCRIPT1
from test_commands import SW

from deckhand import change
from deckhand import endpoints as E

V = "/api/v1/fleet"
RUN = ("POST", V + "/scripts/run/sync")
SRC = Path(__file__).resolve().parent.parent / "src" / "deckhand" / "commands"


class OnePlaceTests(unittest.TestCase):
    def test_only_changes_py_shows_a_card_or_asks(self):
        for f in SRC.glob("*.py"):
            if f.name in ("changes.py", "repo.py"):   # repo.py: tidy --apply asks about local files, not a PC
                continue
            text = f.read_text(encoding="utf-8")
            if f.name == "desk.py":   # "Stop anyway?" on Ctrl+C is about the desk itself, not a change to a PC
                text = text.replace('u.confirm("Stop anyway?")', "", 1)
            for pat in (r"\.confirm\(", r"go_ahead\(", r"dry_stop\(", r"u\.quiet\s*=\s*False", r"u_quiet"):
                self.assertIsNone(re.search(pat, text), "%s: %s" % (f.name, pat))


class AuditTests(unittest.TestCase):
    tearDown, deckhand, posts = tc.CommandTests.tearDown, tc.CommandTests.deckhand, tc.CommandTests.posts

    def setUp(self):
        tc.CommandTests.setUp(self)
        self.fake.routes[("GET", V + "/me")] = (200, {"user": {"email": "pat@example.com", "name": "Pat"}})
        (self.diag / "Fix-Acme.ps1").write_text("# Fix-Acme.ps1 - fixes\nRemove-Item C:\\acme\\x\n", encoding="utf-8")

    def audit(self):
        return change.read(self.logs)[0]

    def test_run_writes_one_line_with_who_and_result(self):
        self.fake.routes[RUN] = (200, {"output": "done\n", "exit_code": 0})
        rc, _, err = self.deckhand("run", "PC-0001", "Fix-Acme", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Undo", err)
        [row] = self.audit()
        self.assertEqual((row["who"], row["via"], row["action"], row["target"], row["host"], row["host_id"]),
                         ("pat@example.com", "cli", "run", "Fix-Acme.ps1", "PC-0001", 7))
        self.assertIn("run-PC-0001-", row["log"])
        self.assertTrue(row["result"])

    def test_no_audit_when_nothing_happens(self):
        rc, _, _ = self.deckhand("run", "PC-0001", "Fix-Acme", answers=[""])
        self.assertEqual(rc, 0)
        rc, _, _ = self.deckhand("run", "PC-0001", "Fix-Acme", "--dry-run")
        self.assertEqual(rc, 0)
        rc, _, _ = self.deckhand("run", "PC-0001", "Fix-Acme")      # no terminal: refused
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.audit(), [])
        self.assertEqual(self.posts(), [])

    def test_refused_run_is_audited_as_refused(self):
        self.fake.routes[RUN] = (409, {"message": "x", "errors": [{"name": "script_id", "reason": "A script is already running on this host."}]})
        rc, _, _ = self.deckhand("run", "PC-0001", "Fix-Acme", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("Fleet refused", self.audit()[0]["result"])

    def test_move_install_cancel_are_audited(self):
        self.fake.routes[("POST", V + "/hosts/transfer")] = (200, {})
        self.assertEqual(self.deckhand("move", "PC-0001", "--fleet", "Main", answers=["y"])[0], 0)
        self.fake.routes[("GET", SW)] = (200, {"software": [{"id": 22, "name": "Zoom Workplace", "status": None,
                                                              "software_package": {"name": "zoom.msi", "version": "6.2"}}]})
        self.fake.routes[("POST", E.host_software_install(7, 22))] = (202, {})
        self.assertEqual(self.deckhand("install", "PC-0001", "zoom", "--no-wait", answers=["y"])[0], 0)
        self.fake.routes[("GET", Q)] = (200, {"activities": [SCRIPT1, INSTALL], "meta": {}})
        for u in ("e-1", "i-2"):
            self.fake.routes[("DELETE", E.host_upcoming_activity(7, u))] = (204, {})
        self.assertEqual(self.deckhand("cancel", "PC-0001", answers=["y"])[0], 0)
        rows = {r["action"]: r for r in self.audit()}
        self.assertEqual(rows["move"]["result"], "moved from Pilot")
        self.assertEqual(rows["install"]["result"], "queued")
        self.assertEqual(rows["cancel"]["result"], "canceled 2 of 2")
        self.assertEqual({r["who"] for r in rows.values()}, {"pat@example.com"})

    def test_several_hosts_one_line_each(self):
        self.fake.routes[("POST", V + "/hosts/transfer")] = (200, {})
        self.deckhand("move", "PC-0001", "PC-0003", "--fleet", "Main", answers=["y"])
        self.assertEqual(sorted(r["host"] for r in self.audit()), ["PC-0001", "PC-0003"])

    def test_logs_changes_for_a_host(self):
        self.fake.routes[("POST", V + "/hosts/transfer")] = (200, {})
        self.deckhand("move", "PC-0001", "PC-0003", "--fleet", "Main", answers=["y"])
        rc, out, _ = self.deckhand("logs", "PC-0003", "--changes", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual([r["host"] for r in jdata(out)], ["PC-0003"])
        rc, _, err = self.deckhand("logs", "PC-0009", "--changes")
        self.assertEqual(rc, 4)
        self.assertIn("No changes on PC-0009", err)

    def test_fx_change_is_audited_without_values(self):
        from unittest import mock
        from deckhand.commands.fx import FxCommands
        args = ("fx", "user", "create", "--email", "new@example.com", "--password=hunter2")
        with mock.patch.object(FxCommands, "_fx_fleetctl", return_value=("fleetctl", "5.0.0")), mock.patch.object(FxCommands, "_fx_run", return_value=0) as run:
            self.assertEqual(self.deckhand(*args, answers=[""])[0], 1)
            self.assertFalse(run.called)
            self.assertEqual(self.audit(), [])
            rc, _, err = self.deckhand(*args, answers=["y"])
        self.assertEqual(rc, 0, err)
        [row] = self.audit()
        self.assertEqual((row["action"], row["target"], row["host"], row["result"], row["asked"]),
                         ("fx", "fleetctl user create --email --password", None, "exit 0", True))
        self.assertNotIn("hunter2", next(self.logs.glob("changes-*.jsonl")).read_text())

    def test_unreadable_me_still_audits(self):
        self.fake.routes[("GET", V + "/me")] = (403, {"message": "no"})
        self.fake.routes[("POST", V + "/hosts/transfer")] = (200, {})
        self.deckhand("move", "PC-0001", "--fleet", "Main", answers=["y"])
        self.assertIn("unknown", self.audit()[0]["who"])


class RecordTests(unittest.TestCase):
    def test_bad_lines_are_counted_not_fatal(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        ch = change.Change("move", "Main", "t", [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}], "q")
        ch.done({"id": 1}, "moved")
        change.record(d, change.entries(ch, "pat", 130))
        with open(change.file_for(d), "a", encoding="utf-8") as f:
            f.write("not json\n")
        rows, bad = change.read(d)
        self.assertEqual(bad, 1)
        self.assertEqual({r["host"]: r["result"] for r in rows}, {"A": "moved", "B": "cancelled (Ctrl+C) before a result"})


if __name__ == "__main__":
    unittest.main()
