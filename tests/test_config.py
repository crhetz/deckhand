import json
import tempfile
import unittest
from pathlib import Path

from deckhand import config


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, data):
        self.path.write_text(json.dumps(data))

    def test_defaults(self):
        c = config.load(env={}, path=self.path)
        self.assertEqual(c.fleet_url, "")
        self.assertEqual(c.default_fleet, "")
        self.assertEqual(c.branch_prefix, "deckhand/")
        self.assertEqual(c.browser, "Microsoft Edge")
        self.assertEqual(c.source["default_fleet"], "default")

    def test_file_beats_default_and_env_beats_file(self):
        self.write({"default_fleet": "Production", "browser": "Google Chrome"})
        c = config.load(env={"DECKHAND_BROWSER": "Firefox"}, path=self.path)
        self.assertEqual(c.default_fleet, "Production")
        self.assertEqual(c.source["default_fleet"], str(self.path))
        self.assertEqual(c.browser, "Firefox")
        self.assertEqual(c.source["browser"], "$DECKHAND_BROWSER")

    def test_trailing_slash_trimmed(self):
        c = config.load(env={"DECKHAND_FLEET_URL": "https://x.example.com/"}, path=self.path)
        self.assertEqual(c.fleet_url, "https://x.example.com")
        self.assertEqual(c.host_url(7), "https://x.example.com/hosts/7")

    def test_unknown_key_is_an_error_not_ignored(self):
        self.write({"defualt_fleet": "Pilot"})
        with self.assertRaisesRegex(config.ConfigError, "unknown setting.*defualt_fleet"):
            config.load(env={}, path=self.path)

    def test_bad_json(self):
        self.path.write_text("{not json")
        with self.assertRaisesRegex(config.ConfigError, "not valid JSON"):
            config.load(env={}, path=self.path)

    def test_http_url_refused(self):
        with self.assertRaisesRegex(config.ConfigError, "https://"):
            config.load(env={"DECKHAND_FLEET_URL": "http://insecure"}, path=self.path)

    def test_config_path_override(self):
        self.assertEqual(config.config_path({"DECKHAND_CONFIG": "/x/y.json"}), Path("/x/y.json"))

    def test_empty_optional_values_are_allowed(self):
        self.write({"fleet_url": "", "check_script": ""})
        c = config.load(env={}, path=self.path)
        self.assertEqual((c.fleet_url, c.check_script), ("", ""))

    def test_required_values_cannot_be_empty(self):
        self.write({"browser": ""})
        with self.assertRaisesRegex(config.ConfigError, "browser must be a non-empty string"):
            config.load(env={}, path=self.path)

    def test_team_color_must_be_hex(self):
        self.path.write_text('{"team_name": "Acme", "team_color": "navy"}')
        with self.assertRaisesRegex(config.ConfigError, "team_color must look like"):
            config.load(env={}, path=self.path)
        self.path.write_text('{"team_name": "Acme", "team_color": "#009CDE"}')
        self.assertEqual(config.load(env={}, path=self.path).team_name, "Acme")


if __name__ == "__main__":
    unittest.main()
