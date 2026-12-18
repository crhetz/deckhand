"""deckhand run on several hosts: hosts by name, commas, --label and --hosts-file; one card and one
y/N for all of them; each host's result, log and a summary; nothing silently skipped."""
import json
import unittest

import test_commands as base
from test_commands import PC, OFF, H, ident

RUN = ("POST", "/api/v1/fleet/scripts/run/sync")
MAIN = dict(PC, id=10, display_name="PC-0004", hostname="pc-0004", hardware_serial="SER010", team_id=4, team_name="Main")
LABEL_HOSTS = "/api/v1/fleet/labels/11/hosts?per_page=500&device_mapping=true"


def by_host(answers):
    """A run route whose answer depends on the host in the request body."""
    def fn(fake):
        body = json.loads(fake.requests[-1][3])
        return answers[body["host_id"]]
    return (fn, None)


class RunManyTests(unittest.TestCase):
    # the fake Fleet, temp folders and helpers of the everyday command tests (not their tests)
    tearDown, deckhand, posts, script = base.CommandTests.tearDown, base.CommandTests.deckhand, base.CommandTests.posts, base.CommandTests.script

    def setUp(self):
        base.CommandTests.setUp(self)
        self.fake.routes[ident(MAIN)] = (200, {"host": MAIN})
        self.fake.routes[("GET", "/api/v1/fleet/scripts?fleet_id=4&per_page=500")] = (200, {"scripts": [{"id": 21, "name": "other.ps1"}]})
        self.fake.routes[RUN] = (200, {"output": "hello\n", "exit_code": 0})

    def run_hosts(self):
        return sorted(b["host_id"] for p, b in self.posts() if p.endswith("/run/sync"))

    def test_commas_and_words_one_confirm_each_host_logged(self):
        f = self.script("check.ps1", "Write-Output hello\n")
        for args in (("PC-0001,PC-0003", f), ("PC-0001", "PC-0003", f)):
            self.fake.requests.clear()
            rc, out, err = self.deckhand("run", *args, answers=["y"])
            self.assertEqual(rc, 0, err)
            self.assertIn("Run check.ps1 on 2 hosts", err)
            self.assertEqual(err.count("[y/N]"), 1)
            self.assertIn("1 of 2 is not online (PC-0003)", err)
            self.assertIn("All 2 hosts finished cleanly", err)
            self.assertEqual(self.run_hosts(), [7, 9])
        self.assertEqual(len(list(self.logs.glob("run-PC-0001-*.txt"))), 2)
        self.assertEqual(len(list(self.logs.glob("run-PC-0003-*.txt"))), 2)

    def test_enter_means_no_and_nothing_runs(self):
        f = self.script("check.ps1", "x\n")
        rc, _, err = self.deckhand("run", "PC-0001,PC-0003", f, answers=[""])
        self.assertEqual(rc, 0)
        self.assertIn("Stopped. Nothing ran.", err)
        self.assertEqual(self.run_hosts(), [])

    def test_a_failing_host_is_reported_not_hidden(self):
        f = self.script("check.ps1", "x\n")
        self.fake.routes[RUN] = by_host({7: (200, {"output": "ok\n", "exit_code": 0}),
                                         9: (200, {"output": "bad\n", "exit_code": 3}),
                                         10: (422, {"message": "Validation Failed", "errors": [{"name": "base", "reason": "host is offline"}]})})
        rc, out, err = self.deckhand("run", "PC-0001", "PC-0003", "PC-0004", f, "--parallel", "1", answers=["y"])
        self.assertEqual(rc, 1, err)
        self.assertIn("PC-0003: Script exited with code 3", err)
        self.assertIn("host is offline", err)
        self.assertIn("2 of 3 hosts did not finish cleanly", err)
        self.assertIn("exit 3", out)                 # the summary table
        self.assertIn("Fleet refused: host is offline", out)

    def test_timeouts_alone_exit_4(self):
        f = self.script("check.ps1", "x\n")
        self.fake.routes[RUN] = by_host({7: (200, {"output": "ok\n", "exit_code": 0}), 9: (200, {"host_timeout": True})})
        rc, out, err = self.deckhand("run", "PC-0001,PC-0003", f, "--parallel", "1", answers=["y"])
        self.assertEqual(rc, 4, err)
        self.assertIn("no answer in 5 min", out)

    def test_label_online_only_and_dupes(self):
        self.fake.routes[("GET", "/api/v1/fleet/labels")] = (200, {"labels": [{"id": 11, "name": "Pilot PCs"}]})
        self.fake.routes[("GET", LABEL_HOSTS)] = (200, {"hosts": [PC, OFF]})
        f = self.script("check.ps1", "x\n")
        rc, _, err = self.deckhand("run", "--label", "pilot", "PC-0001", f, "--online-only", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Left out (not online): PC-0003", err)
        self.assertEqual(self.run_hosts(), [7])   # PC-0001 named and in the label: runs once
        self.fake.routes[("GET", LABEL_HOSTS)] = (200, {"hosts": [OFF]})
        rc, _, err = self.deckhand("run", "--label", "pilot", f, "--online-only", answers=["y"])
        self.assertEqual(rc, 4)
        self.assertIn("None of the 1 host is online", err)

    def test_hosts_file(self):
        hf = self.tmp / "pcs.txt"
        hf.write_text("# pilot group\nPC-0001\n\nPC-0003   # Dana's\nPC-0001\n")
        rc, _, err = self.deckhand("run", "--hosts-file", str(hf), "--saved", "fix", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.run_hosts(), [7, 9])
        self.assertEqual(self.posts()[0][1]["script_name"], "fix.ps1")
        (self.tmp / "empty.txt").write_text("# nothing\n")
        rc, _, err = self.deckhand("run", "--hosts-file", str(self.tmp / "empty.txt"), "fix", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("lists no hosts", err)
        rc, _, err = self.deckhand("run", "--hosts-file", str(self.tmp / "nope.txt"), "fix", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("Could not read", err)

    def test_checks_before_asking(self):
        f = self.script("check.ps1", "x\n")
        rc, _, err = self.deckhand("run", "PC-0001,MAC-0002", f, answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("mix Windows and Mac/Linux", err)
        rc, _, err = self.deckhand("run", "PC-0001,PC-0003", self.script("big.ps1", "x" * 10001), answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("at most 10,000", err)
        rc, _, err = self.deckhand("run", "PC-0001,PC-0004", "--saved", "fix", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("Missing for: PC-0004 (Main)", err)
        self.fake.routes[("GET", H + "?query=pc&per_page=20&device_mapping=true&populate_end_users=true")] = (200, {"hosts": [PC, OFF]})
        rc, _, err = self.deckhand("run", "PC-0001,pc", f, answers=["y"])   # an unclear host stops everything
        self.assertEqual(rc, 1)
        self.assertIn("2 hosts match it", err)
        self.assertEqual(self.run_hosts(), [])

    def test_too_many_hosts(self):
        many = [dict(PC, id=100 + i, display_name="PC-%04d" % (100 + i)) for i in range(51)]
        self.fake.routes[("GET", "/api/v1/fleet/labels")] = (200, {"labels": [{"id": 11, "name": "Big"}]})
        self.fake.routes[("GET", LABEL_HOSTS)] = (200, {"hosts": many})
        rc, _, err = self.deckhand("run", "--label", "Big", self.script("c.ps1", "x\n"), answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("at most 50", err)

    def test_library_script_in_two_fleets_and_picker(self):
        self.fake.routes[("GET", "/api/v1/fleet/scripts?fleet_id=4&per_page=500")] = (200, {"scripts": [{"id": 21, "name": "fix.ps1"}]})
        rc, _, err = self.deckhand("run", "PC-0001,PC-0004", "fix.ps1", answers=["y"])
        self.assertEqual(rc, 0, err)
        bodies = sorted((b["host_id"], b["fleet_id"]) for p, b in self.posts())
        self.assertEqual(bodies, [(7, 3), (10, 4)])
        rc, _, err = self.deckhand("run", "PC-0001,PC-0004", answers=["1", "n"])   # no name: pick, then no
        self.assertEqual(rc, 0, err)
        self.assertIn("Pilot, Main library", err)


if __name__ == "__main__":
    unittest.main()
