"""3.0: every --json answer is {"deckhand": 1, "kind": ..., "data": ...} and its data matches
tests/schemas/<kind>.json. The check itself runs inside every command test (test_commands.setUp);
this makes sure each kind is printed by at least one of them, and that the checker works."""
import unittest
from pathlib import Path

import schemacheck

from deckhand.commands.registry import BY_NAME

KINDS = {"host", "hosts", "label-hosts", "activity", "ask", "software", "csp", "install", "cancel", "lint", "scripts",
         "labels", "access", "drift", "logs", "changes"}
COVER = ["test_commands.CommandTests.test_host_card_and_json", "test_commands.CommandTests.test_hosts_filters_build_the_query",
         "test_commands.CommandTests.test_labels_and_label_hosts", "test_commands.CommandTests.test_scripts_by_fleet_and_by_host",
         "test_commands.CommandTests.test_install_list_and_json", "test_v23.V23.test_activity_merges_past_and_queued",
         "test_v23.V23.test_ask_sql_json_and_offline", "test_v23.V23.test_software_versions_and_missing",
         "test_v23.V23.test_csp_reads_value_and_refuses_bad_paths", "test_v23.V23.test_access_filters_by_fleet_and_403",
         "test_v23.V23.test_drift_lists_both_sides", "test_cancel.CancelTests.test_list_and_json_cancel_nothing",
         "test_v27.LintCommandTests.test_lint_json_and_fail_exit", "test_v27.LogsAndVerboseTests.test_logs_list_filter_last",
         "test_changes.AuditTests.test_logs_changes_for_a_host"]


class SchemaTests(unittest.TestCase):
    def test_a_schema_for_every_kind(self):
        self.assertEqual({p.stem for p in schemacheck.DIR.glob("*.json")}, KINDS)

    def test_every_json_command_is_covered(self):
        with_json = {n for n, c in BY_NAME.items() if any(o.flag == "--json" for o in c.opts)}
        self.assertTrue(with_json <= KINDS, with_json - KINDS)

    def test_every_kind_is_printed_and_valid(self):
        schemacheck.SEEN.clear()
        result = unittest.TextTestRunner(stream=open(Path("/dev/null") if Path("/dev/null").exists() else "nul", "w"), verbosity=0).run(
            unittest.defaultTestLoader.loadTestsFromNames(COVER))
        self.assertTrue(result.wasSuccessful(), [str(e[1])[-300:] for e in result.errors + result.failures])
        self.assertEqual(schemacheck.SEEN, KINDS)

    def test_checker_finds_problems(self):
        sch = schemacheck.schema("csp")
        self.assertEqual(schemacheck.problems({"host": "A", "path": "x", "status": None, "value": "1", "enrollment": None}, sch), [])
        self.assertIn("data: missing value", schemacheck.problems({"host": "A", "path": "x", "status": None, "enrollment": None}, sch))
        self.assertTrue(schemacheck.problems({"host": 1, "path": "x", "status": None, "value": "1", "enrollment": None}, sch))
        with self.assertRaises(AssertionError):
            schemacheck.check_envelope('{"hosts": []}')


if __name__ == "__main__":
    unittest.main()
