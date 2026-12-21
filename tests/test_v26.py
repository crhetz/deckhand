"""deckhand 2.6.0: lists read page by page (never cut at 500), one said-out-loud retry on 429,
a User-Agent, the fleet list read once per run, `move` (fleet transfer) and tidy keeping only
the fleetctl that matches the server."""
import contextlib
import dataclasses
import io
import json
import tempfile
import unittest
from pathlib import Path

import test_commands as tc

from deckhand import api, config, tidy
from deckhand import endpoints as E

from fakefleet import FakeFleet

V = "/api/v1/fleet"


def fleet_for(fake):
    cfg = config.load(env={}, path=config.Path("/nonexistent"))
    f = api.Fleet(dataclasses.replace(cfg, fleet_url=fake.url), token="tok")
    f.slept = []
    f._sleep = f.slept.append
    return f


class EngineTests(unittest.TestCase):
    fake = None

    def tearDown(self):
        if self.fake:
            self.fake.close()

    def test_get_all_reads_every_page(self):
        self.fake = FakeFleet({
            ("GET", V + "/labels/5/hosts?per_page=2&device_mapping=true"): (200, {"hosts": [{"id": 1}, {"id": 2}]}),
            ("GET", V + "/labels/5/hosts?per_page=2&page=1&device_mapping=true"): (200, {"hosts": [{"id": 3}, {"id": 4}]}),
            ("GET", V + "/labels/5/hosts?per_page=2&page=2&device_mapping=true"): (200, {"hosts": [{"id": 5}]}),
        })
        rows = fleet_for(self.fake).get_all(lambda pg, n: E.label_hosts(5, pg, n), "hosts", "Listing", per_page=2)
        self.assertEqual([r["id"] for r in rows], [1, 2, 3, 4, 5])

    def test_get_all_too_many_is_an_error_not_a_cut(self):
        self.fake = FakeFleet({("GET", V + "/labels/5/hosts?per_page=2%s&device_mapping=true" % p): (200, {"hosts": [{"id": 1}, {"id": 2}]})
                               for p in ("", "&page=1", "&page=2")})
        with self.assertRaises(api.FleetError) as e:
            fleet_for(self.fake).get_all(lambda pg, n: E.label_hosts(5, pg, n), "hosts", "Listing", per_page=2, max_rows=4)
        self.assertIn("more than 4 rows", str(e.exception))

    def test_429_waits_and_asks_once_more(self):
        answers = iter([(429, {"message": "slow down"}), (200, {"version": "5.0.0"})])
        self.fake = FakeFleet({("GET", V + "/version"): (lambda fake: next(answers), None)})
        f = fleet_for(self.fake)
        self.assertEqual(f.get(E.VERSION, "x"), {"version": "5.0.0"})
        self.assertEqual(f.slept, [5])
        self.assertEqual(len(self.fake.requests), 2)

    def test_429_twice_is_an_error(self):
        self.fake = FakeFleet({("GET", V + "/version"): (429, {"message": "slow down"})})
        f = fleet_for(self.fake)
        with self.assertRaises(api.FleetError):
            f.get(E.VERSION, "x")
        self.assertEqual(len(self.fake.requests), 2, "one retry, never a loop")

    def test_retry_after_is_capped(self):
        self.assertEqual(api._retry_after("3"), 3)
        self.assertEqual(api._retry_after("999"), api.RETRY_AFTER_MAX)
        self.assertEqual(api._retry_after(None), 5)
        self.assertEqual(api._retry_after("Wed, 21 Oct 2026 07:28:00 GMT"), 5)

    def test_user_agent_and_fleets_read_once(self):
        self.fake = FakeFleet({("GET", V + "/fleets?per_page=500"): (200, {"fleets": [{"id": 3, "name": "Pilot"}]})})
        f = fleet_for(self.fake)
        self.assertEqual(f.find_team("Pilot"), (3, "Pilot"))
        self.assertEqual(f.find_team("pilot"), (3, "Pilot"))
        self.assertEqual(len(self.fake.requests), 1)
        self.assertTrue(self.fake.requests[0][2].get("User-Agent", "").startswith("deckhand/"))


class MoveTests(unittest.TestCase):
    tearDown, deckhand, posts = tc.CommandTests.tearDown, tc.CommandTests.deckhand, tc.CommandTests.posts

    def setUp(self):  # the shared setUp plus the transfer route
        tc.CommandTests.setUp(self)
        self.fake.routes[("POST", V + "/hosts/transfer")] = (200, {})

    def test_move_after_yes_and_logged(self):
        rc, _, err = self.deckhand("move", "PC-0001", "--fleet", "Main", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Move PC-0001 to Main", err)
        self.assertEqual(self.posts(), [(V + "/hosts/transfer", {"fleet_id": 4, "hosts": [7]})])
        self.assertTrue(list(self.logs.glob("move-PC-0001-*.txt")))

    def test_enter_is_no(self):
        rc, _, err = self.deckhand("move", "PC-0001", "--fleet", "Main", answers=[""])
        self.assertEqual(rc, 0)
        self.assertEqual(self.posts(), [])
        self.assertIn("Nothing was moved", err)

    def test_no_terminal_moves_nothing(self):
        rc, _, _ = self.deckhand("move", "PC-0001", "--fleet", "Main")
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.posts(), [])

    def test_unassigned_sends_null(self):
        rc, _, err = self.deckhand("move", "PC-0001", "--fleet", "unassigned", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.posts(), [(V + "/hosts/transfer", {"fleet_id": None, "hosts": [7]})])

    def test_already_there_asks_nothing(self):
        rc, _, err = self.deckhand("move", "PC-0001", "--fleet", "Pilot")
        self.assertEqual(rc, 0, err)
        self.assertIn("already in Pilot", err)
        self.assertEqual(self.posts(), [])

    def test_needs_a_fleet(self):
        rc, _, err = self.deckhand("move", "PC-0001")
        self.assertNotEqual(rc, 0)
        self.assertIn("--fleet", err)

    def test_several_hosts_one_card(self):
        rc, _, err = self.deckhand("move", "PC-0001", "PC-0003", "--fleet", "Main", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(err.count("[y/N]"), 1)
        self.assertEqual(json.dumps(self.posts()[0][1]), json.dumps({"fleet_id": 4, "hosts": [7, 9]}))


class TidyFleetctlTests(unittest.TestCase):
    def test_keeps_server_and_newest_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bin_dir = root / "tools" / "bin"
            for v in ("4.94.0", "4.96.0", "5.0.0", "5.1.0"):
                (bin_dir / ("fleetctl-" + v)).mkdir(parents=True)
                (bin_dir / ("fleetctl-" + v) / "fleetctl").write_text("x")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                _, plan = tidy.report(root, "gitops", bin_dir, ("5.0.0",))
            moves = sorted(Path(p["move"]).name for p in plan if "move" in p and "fleetctl" in p["move"])
            self.assertEqual(moves, ["fleetctl-4.94.0", "fleetctl-4.96.0"])
            self.assertIn("keeping 5.0.0, 5.1.0", out.getvalue())

    def test_one_download_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            bin_dir = Path(d) / "tools" / "bin" / "fleetctl-5.0.0"
            bin_dir.mkdir(parents=True)
            with contextlib.redirect_stdout(io.StringIO()):
                _, plan = tidy.report(Path(d), "gitops", bin_dir.parent, ())
            self.assertFalse([p for p in plan if "fleetctl" in p.get("move", "")])


if __name__ == "__main__":
    unittest.main()
