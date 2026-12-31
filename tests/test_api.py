import dataclasses
import unittest

from deckhand import api, config

from fakefleet import FakeFleet

HOST = {"id": 42, "display_name": "PC-AB12CD3", "hardware_serial": "AB12CD3", "team_id": 3, "team_name": "Pilot"}


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeFleet({
            ("GET", "/api/v1/fleet/hosts/identifier/PC-AB12CD3"): (200, {"host": HOST}),
            ("GET", "/api/v1/fleet/hosts/identifier/AB12"): (404, {"message": "not found"}),
            ("GET", "/api/v1/fleet/hosts?query=AB12&per_page=20&device_mapping=true&populate_end_users=true"): (200, {"hosts": [HOST]}),
            ("GET", "/api/v1/fleet/hosts/42"): (200, {"host": HOST}),
            ("GET", "/api/v1/fleet/hosts?query=zzz&per_page=20&device_mapping=true&populate_end_users=true"): (200, {"hosts": []}),
            ("GET", "/api/v1/fleet/hosts/identifier/PC"): (404, {}),
            ("GET", "/api/v1/fleet/hosts?query=PC&per_page=20&device_mapping=true&populate_end_users=true"): (200, {"hosts": [HOST, dict(HOST, id=43, display_name="PC-OTHER")]}),
            ("GET", "/api/v1/fleet/fleets?per_page=500"): (200, {"teams": [{"id": 3, "name": "Pilot"}, {"id": 4, "name": "Production"}, {"id": 5, "name": "Pilot Mac"}]}),
            ("GET", "/api/v1/fleet/me"): (401, {"message": "Authentication required", "errors": [{"name": "base", "reason": "Authentication required"}]}),
            ("GET", "/api/v1/fleet/boom"): (500, {"errors": [{"name": "base", "reason": "db down"}]}),
        })
        cfg = config.load(env={}, path=config.Path("/nonexistent"))
        # The fake is plain HTTP on localhost; config itself only accepts https.
        self.fleet = api.Fleet(dataclasses.replace(cfg, fleet_url=self.fake.url), token="tok-123")

    def tearDown(self):
        self.fake.close()

    def test_token_goes_in_header_not_url(self):
        self.fleet.get("/api/v1/fleet/hosts/identifier/PC-AB12CD3", "x")
        method, path, headers, _ = self.fake.requests[-1]
        self.assertEqual(headers.get("Authorization"), "Bearer tok-123")
        self.assertNotIn("tok-123", path)

    def test_exact_host(self):
        h, note, many = self.fleet.resolve_host("PC-AB12CD3")
        self.assertEqual((h["id"], note, many), (42, None, []))

    def test_search_single_match_says_so(self):
        h, note, many = self.fleet.resolve_host("AB12")
        self.assertEqual(h["id"], 42)
        self.assertIn("No exact match for 'AB12'", note)

    def test_search_many_matches_never_guesses(self):
        h, note, many = self.fleet.resolve_host("PC")
        self.assertIsNone(h)
        self.assertEqual(len(many), 2)

    def test_no_match(self):
        with self.assertRaisesRegex(api.FleetError, "No host matches 'zzz'"):
            self.fleet.resolve_host("zzz")

    def test_team_exact_beats_partial(self):
        self.assertEqual(self.fleet.find_team("pilot"), (3, "Pilot"))
        self.assertEqual(self.fleet.find_team("Unassigned"), (0, "Unassigned"))

    def test_team_ambiguous_is_an_error(self):
        with self.assertRaises(api.FleetError) as e:
            self.fleet.find_team("pil")
        self.assertIn("Be more specific", e.exception.hints[0])

    def test_401_explains_login(self):
        with self.assertRaises(api.FleetError) as e:
            self.fleet.get("/api/v1/fleet/me", "Checking you")
        self.assertEqual(e.exception.status, 401)
        self.assertIn("deckhand login", " ".join(e.exception.hints))

    def test_500_reason(self):
        with self.assertRaises(api.FleetError) as e:
            self.fleet.get("/api/v1/fleet/boom", "Boom")
        self.assertIn("server error (500)", str(e.exception))
        self.assertEqual(e.exception.reason, "db down")

    def test_no_answer(self):
        self.fake.close()
        with self.assertRaises(api.FleetError) as e:
            self.fleet.get("/api/v1/fleet/hosts/42", "Loading host", timeout=3)
        self.assertEqual(e.exception.status, 0)
        self.assertIn("no answer from", str(e.exception))
        self.fake = FakeFleet({})  # so tearDown has something to close

    def test_error_reason_names(self):
        self.assertEqual(api.error_reason({"errors": [{"name": "team_id", "reason": "bad"}]}), "team_id: bad")
        self.assertEqual(api.error_reason({"message": "m"}), "m")
        self.assertEqual(api.error_reason("plain text"), "plain text")



class HintTests(unittest.TestCase):
    def test_one_hint_given_as_text_stays_one_hint(self):
        self.assertEqual(api.FleetError("x", "Fix the path.").hints, ["Fix the path."])
        self.assertEqual(api.FleetError("x", ["a", ""]).hints, ["a"])


if __name__ == "__main__":
    unittest.main()
