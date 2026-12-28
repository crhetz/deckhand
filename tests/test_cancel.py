"""deckhand cancel: lists a host's queue, asks y/N, cancels last first, reports what it could not cancel."""
import unittest

from test_commands import jdata

import test_commands as tc

from deckhand import endpoints as E

SCRIPT1 = {"uuid": "e-1", "type": "ran_script", "created_at": "2026-12-12T18:00:00Z", "fleet_initiated": True,
           "details": {"script_name": "Setup-Step.ps1"}}
INSTALL = {"uuid": "i-2", "type": "installed_software", "created_at": "2026-12-12T18:01:00Z", "actor_full_name": "Ann",
           "details": {"software_title": "Zoom"}}
SCRIPT3 = {"uuid": "e-3", "type": "ran_script", "created_at": "2026-12-12T18:02:00Z", "actor_full_name": "Ann",
           "details": {"script_name": "Fix.ps1"}}
Q = E.host_upcoming_activities(7, per_page=500)


class CancelTests(unittest.TestCase):
    setUp = tc.CommandTests.setUp
    tearDown = tc.CommandTests.tearDown
    deckhand = tc.CommandTests.deckhand

    def queue(self, *first, after=()):
        """The queue Fleet answers: `first` until a DELETE has happened, then `after`."""
        def answer(fake):
            deleted = any(m == "DELETE" for m, *_ in fake.requests)
            return 200, {"activities": list(after if deleted else first), "meta": {"has_next_results": False}}
        self.fake.routes[("GET", Q)] = (answer, None)

    def deletes(self):
        return [p for m, p, *_ in self.fake.requests if m == "DELETE"]

    def ok_delete(self, *uuids, status=204):
        for u in uuids:
            self.fake.routes[("DELETE", E.host_upcoming_activity(7, u))] = (status, {} if status != 400 else
                                                                            {"message": "Bad request", "errors": [{"name": "base", "reason": "Lock and wipe can't be canceled"}]})

    def test_cancels_everything_last_first(self):
        self.queue(SCRIPT1, INSTALL, SCRIPT3)
        self.ok_delete("e-1", "i-2", "e-3")
        rc, _, err = self.deckhand("cancel", "PC-0001", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Cancel queued work on PC-0001", err)
        self.assertIn("first in line", err)
        self.assertEqual(self.deletes(), [E.host_upcoming_activity(7, u) for u in ("e-3", "i-2", "e-1")])
        self.assertIn("Canceled #1", err)
        self.assertIn("still running there", err)
        self.assertIn("queue is clear", err)

    def test_enter_means_no(self):
        self.queue(SCRIPT1)
        rc, _, err = self.deckhand("cancel", "PC-0001", answers=[""])
        self.assertEqual(rc, 0)
        self.assertIn("Nothing was canceled", err)
        self.assertEqual(self.deletes(), [])

    def test_no_terminal_refuses(self):
        self.queue(SCRIPT1)
        rc, _, err = self.deckhand("cancel", "PC-0001")
        self.assertEqual(rc, 1)
        self.assertIn("no terminal to ask on", err)
        self.assertEqual(self.deletes(), [])

    def test_scripts_only_leaves_installs(self):
        self.queue(SCRIPT1, INSTALL, SCRIPT3, after=(INSTALL,))
        self.ok_delete("e-1", "e-3")
        rc, _, err = self.deckhand("cancel", "PC-0001", "--scripts-only", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertNotIn("i-2", " ".join(self.deletes()))
        self.assertEqual(len(self.deletes()), 2)
        self.assertIn("clear of scripts", err)

    def test_reports_what_could_not_be_canceled(self):
        self.queue(SCRIPT1, INSTALL, SCRIPT3, after=(SCRIPT1,))
        self.ok_delete("e-3", status=404)
        self.ok_delete("i-2")
        self.ok_delete("e-1", status=400)
        rc, _, err = self.deckhand("cancel", "PC-0001", answers=["y"])
        self.assertEqual(rc, 1)
        self.assertIn("finished or left the queue", err)
        self.assertIn("was NOT canceled", err)
        self.assertIn("still queued", err)

    def test_nothing_queued(self):
        self.queue()
        rc, _, err = self.deckhand("cancel", "PC-0001")
        self.assertEqual(rc, 0, err)
        self.assertIn("Nothing queued", err)

    def test_list_and_json_cancel_nothing(self):
        self.queue(SCRIPT1, INSTALL)
        rc, out, err = self.deckhand("cancel", "PC-0001", "--list")
        self.assertEqual(rc, 0, err)
        self.assertIn("Setup-Step.ps1", out)
        self.assertIn("Zoom", out)
        rc, out, _ = self.deckhand("cancel", "PC-0001", "--scripts-only", "--json")
        self.assertEqual([a["uuid"] for a in jdata(out)], ["e-1"])
        self.assertEqual(self.deletes(), [])

    def test_needs_a_host(self):
        self.assertEqual(self.deckhand("cancel")[0], 2)


if __name__ == "__main__":
    unittest.main()
