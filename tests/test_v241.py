"""deckhand 2.4.1: a RESULT: FAIL line fails the run whatever the exit code, csp never passes quietly,
a clear word when the last word isn't a script, the 50-host cap before any look-up, cancel with no id."""
import unittest

from test_commands import jdata

import test_commands as base
import test_cancel as tcan
import test_run_many as many
import test_v23 as v23

from deckhand import endpoints as E

FAIL_OUT = "  FAIL  thing  broken\nRESULT: FAIL  0 pass, 1 fail, 0 warn  (failing: thing)\n"


class RunFailTests(unittest.TestCase):
    setUp, tearDown = many.RunManyTests.setUp, many.RunManyTests.tearDown
    deckhand, posts, script = base.CommandTests.deckhand, base.CommandTests.posts, base.CommandTests.script

    def test_result_fail_with_exit_0_fails_one_host(self):
        self.fake.routes[many.RUN] = (200, {"output": FAIL_OUT, "exit_code": 0})
        rc, _, err = self.deckhand("run", "PC-0001", self.script("check.ps1", "x\n"), answers=["y"])
        self.assertEqual(rc, 1, err)
        self.assertIn("Checks failed", err)
        self.assertIn("RESULT line says FAIL", err)

    def test_result_fail_with_exit_0_is_not_clean_in_the_summary(self):
        self.fake.routes[many.RUN] = many.by_host({7: (200, {"output": "ok\n", "exit_code": 0}),
                                                   9: (200, {"output": FAIL_OUT, "exit_code": 0})})
        rc, out, err = self.deckhand("run", "PC-0001,PC-0003", self.script("check.ps1", "x\n"), "--parallel", "1", answers=["y"])
        self.assertEqual(rc, 1, err)
        self.assertNotIn("finished cleanly.", err)
        self.assertIn("1 of 2 hosts did not finish cleanly", err)
        self.assertIn("checks failed", out)

    def test_two_hosts_and_no_script_gets_a_hint(self):
        rc, _, err = self.deckhand("run", "PC-0001", "PC-0003", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("No script matches 'PC-0003'", err)
        self.assertIn("deckhand run PC-0001,PC-0003", err)
        self.assertEqual(self.posts(), [])

    def test_hosts_file_cap_before_lookups(self):
        hf = self.tmp / "big.txt"
        hf.write_text("\n".join("PC-%04d" % i for i in range(60)) + "\n")
        self.fake.requests.clear()
        rc, _, err = self.deckhand("run", "--hosts-file", str(hf), "fix", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("name 60 hosts", err)
        self.assertEqual([r for r in self.fake.requests if "/hosts" in r[1]], [])   # no look-ups at all


class CspTests(unittest.TestCase):
    setUp, tearDown, deckhand, route = v23.V23.setUp, v23.V23.tearDown, v23.V23.deckhand, v23.V23.route

    def test_no_status_is_an_error_not_a_quiet_pass(self):
        self.route(E.host_live_query(7), {"status": "online", "rows": [{"enrollment_status": "enrolled", "mdm_command_output": "",
                                                                          "raw_mdm_command_output": "<SyncML>garbled"}]}, "POST")
        rc, out, err = self.deckhand("csp", "PC-0001", "./Device/Vendor/MSFT/Policy/Result/Update/AllowAutoUpdate")
        self.assertEqual(rc, 1)
        self.assertIn("could not read a status", err)
        self.assertIn("<SyncML>garbled", err)
        self.assertNotIn("(no value)", out)
        rc, out, _ = self.deckhand("csp", "PC-0001", "./Device/Vendor/MSFT/Policy/Result/Update/AllowAutoUpdate", "--json")
        self.assertEqual(rc, 1)
        self.assertIsNone(jdata(out)["status"])

    def test_not_found_status_exits_1(self):
        raw = "<SyncML><SyncBody><Status><CmdID>2</CmdID><Cmd>Get</Cmd><Data>404</Data></Status></SyncBody></SyncML>"
        self.route(E.host_live_query(7), {"status": "online", "rows": [{"enrollment_status": "enrolled", "raw_mdm_command_output": raw}]}, "POST")
        rc, out, err = self.deckhand("csp", "PC-0001", "./Device/Vendor/MSFT/Policy/Result/Update/AllowAutoUpdate")
        self.assertEqual(rc, 1, err)


class CancelNoIdTests(unittest.TestCase):
    setUp, tearDown, deckhand = tcan.CancelTests.setUp, tcan.CancelTests.tearDown, tcan.CancelTests.deckhand
    queue, deletes, ok_delete = tcan.CancelTests.queue, tcan.CancelTests.deletes, tcan.CancelTests.ok_delete

    def test_item_without_id_is_reported_not_called_gone(self):
        no_id = dict(tcan.SCRIPT3)
        del no_id["uuid"]
        self.queue(tcan.SCRIPT1, no_id, after=[no_id])
        self.ok_delete("e-1")
        rc, _, err = self.deckhand("cancel", "PC-0001", answers=["y"])
        self.assertEqual(rc, 1, err)
        self.assertIn("was NOT canceled", err)
        self.assertIn("has no id", err)
        self.assertNotIn("left the queue before", err)
        self.assertEqual(len(self.deletes()), 1)


if __name__ == "__main__":
    unittest.main()
