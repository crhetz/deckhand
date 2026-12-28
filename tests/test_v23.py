"""deckhand 2.3: ask, software, csp, activity, access, the new hosts filters, drift, export,
doctor's fleetctl debug, the command registry and the addpath helper. In-process against FakeFleet."""
import json
import os
import shutil
import subprocess
import sys
import textwrap
import unittest

from test_commands import jdata
from pathlib import Path
from unittest import mock

import test_commands as tc
from test_commands import MAC, OFF, PC

from deckhand import endpoints as E
from deckhand import cli, helptext, questions, shellcomplete
from deckhand.commands.registry import COMMANDS_SPEC
from deckhand.gitops import addpath

L = ("GET", E.LABELS)


class V23(unittest.TestCase):
    setUp = tc.CommandTests.setUp
    tearDown = tc.CommandTests.tearDown
    deckhand = tc.CommandTests.deckhand
    posts = tc.CommandTests.posts

    def route(self, path, body, method="GET", status=200):
        self.fake.routes[(method, path)] = (status, body)

    # ------------------------------------------------------------------ ask
    def test_ask_saved_question_picks_platform_sql(self):
        self.route(E.host_live_query(7), {"status": "online", "rows": [{"days": "3", "hours": "4"}]}, "POST")
        rc, out, err = self.deckhand("ask", "PC-0001", "uptime")
        self.assertEqual(rc, 0, err)
        self.assertIn("3", out)
        sql = self.posts()[-1][1]["query"]
        self.assertEqual(sql, questions.sql_for(questions.BUILTIN["uptime"], "windows"))

    def test_ask_sql_json_and_offline(self):
        self.route(E.host_live_query(7), {"status": "online", "rows": [{"a": "1"}]}, "POST")
        rc, out, _ = self.deckhand("ask", "PC-0001", "SELECT 1 AS a", "--json")
        self.assertEqual(jdata(out), [{"a": "1"}])
        self.route(E.host_live_query(9), {"status": "offline", "rows": None}, "POST")
        self.assertEqual(self.deckhand("ask", "PC-0003", "uptime")[0], 4)

    def test_ask_unknown_question_suggests(self):
        rc, _, err = self.deckhand("ask", "PC-0001", "uptim")
        self.assertEqual(rc, 1)
        self.assertIn("Did you mean: uptime", err)

    def test_ask_list(self):
        rc, out, _ = self.deckhand("ask", "--list")
        self.assertEqual(rc, 0)
        for n in ("uptime", "network", "bitlocker"):
            self.assertIn(n, out)

    def test_ask_label_only_online_hosts(self):
        self.route(E.LABELS, {"labels": [{"id": 11, "name": "Pilot PCs"}]})
        self.route(E.label_hosts(11), {"hosts": [PC, OFF]})
        self.route(E.host_live_query(7), {"status": "online", "rows": [{"x": "y"}]}, "POST")
        rc, out, err = self.deckhand("ask", "--label", "pilot pcs", "SELECT 'y' AS x")
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0001", out)
        self.assertNotIn(E.host_live_query(9), [p for p, _ in self.posts()])

    def test_ask_report_partial_name_and_no_answers(self):
        self.route(E.reports(), {"reports": [{"id": 9, "name": "Uptime report"}]})
        self.route(E.reports(3), {"reports": []})
        self.route(E.report_run(9), {"results": [], "targeted_host_count": 1, "responded_host_count": 0}, "POST")
        rc, out, err = self.deckhand("ask", "PC-0001", "--report", "uptime")
        self.assertEqual(rc, 4, err)
        self.assertIn("No rows came back", err)
        self.assertIn(E.report_run(9), [p for p, _ in self.posts()])

    def test_questions_file_adds_and_rejects(self):
        f = self.tmp / "q.yml"
        f.write_text("disk-c:\n  about: C free\n  windows: SELECT 1\n")
        self.assertIn("disk-c", questions.load(str(f)))
        f.write_text("disk-c: [1, 2]\n")
        with self.assertRaises(questions.QuestionError):
            questions.load(str(f))

    # ------------------------------------------------------------------ software
    def test_software_versions_and_missing(self):
        t = {"id": 5, "name": "Google Chrome", "source": "programs", "hosts_count": 1,
             "versions": [{"id": 50, "version": "120.0.1"}, {"id": 51, "version": "99.0"}]}
        self.route(E.software_titles(None, query="chrome", per_page=50), {"software_titles": [t]})
        # 2.6.0: the title's own page has every version's count: one call, not one per version.
        self.route(E.software_title(5), {"software_title": dict(t, versions=[{"id": 50, "version": "120.0.1", "hosts_count": 1},
                                                                             {"id": 51, "version": "99.0", "hosts_count": 4}])})
        rc, out, err = self.deckhand("software", "chrome")
        self.assertEqual(rc, 0, err)
        self.assertLess(out.index("120.0.1"), out.index("99.0"))
        self.assertIn("4", out.split("99.0", 1)[1].split("\n")[0])
        self.assertFalse([r for r in self.fake.requests if "/hosts/count" in r[1]])
        rc, out, err = self.deckhand("software", "chrome", "--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(jdata(out, "software")[0]["Version"], "120.0.1")
        # A title page without counts (older Fleet): one count per version, as before.
        self.route(E.software_title(5), {"software_title": t})
        self.route(E.hosts_count(None, [("software_version_id", 50)]), {"count": 1})
        self.route(E.hosts_count(None, [("software_version_id", 51)]), {"count": 0})
        rc, out, err = self.deckhand("software", "chrome")
        self.assertEqual(rc, 0, err)
        self.assertTrue([r for r in self.fake.requests if "/hosts/count" in r[1]])
        self.route(E.hosts(500, extra=[("software_title_id", 5)]), {"hosts": [PC]})
        self.route(E.hosts(500, extra=[]), {"hosts": [PC, MAC, OFF]})
        rc, out, err = self.deckhand("sw", "chrome", "--missing", "--csv")
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0003", out)
        self.assertNotIn("MAC-0002", out)  # a Windows app: Macs don't count as missing it

    # ------------------------------------------------------------------ csp
    def test_csp_reads_value_and_refuses_bad_paths(self):
        raw = "<SyncML><SyncBody><Status><CmdID>2</CmdID><Cmd>Get</Cmd><Data>200</Data></Status></SyncBody></SyncML>"
        self.route(E.host_live_query(7), {"status": "online", "rows": [{"enrollment_status": "enrolled", "mdm_command_output": "1",
                                                                          "raw_mdm_command_output": raw}]}, "POST")
        rc, out, err = self.deckhand("csp", "PC-0001", "./Device/Vendor/MSFT/Policy/Result/Update/AllowAutoUpdate", "--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(jdata(out)["value"], "1")
        self.assertEqual(jdata(out)["status"], "200")
        self.assertEqual(self.deckhand("csp", "PC-0001", "./Device/x'; DROP")[0], 2)
        self.assertEqual(self.deckhand("csp", "MAC-0002", "./Device/Vendor/MSFT/A")[0], 1)

    # ------------------------------------------------------------------ activity / access
    def test_activity_merges_past_and_queued(self):
        self.route(E.host_activities(7, per_page=100), {"activities": [{"type": "ran_script", "created_at": "2026-12-01T10:00:00Z",
                                                                         "details": {"script_name": "Fix.ps1"}, "actor_full_name": "Ann"}]})
        self.route(E.host_upcoming_activities(7), {"activities": [{"type": "installed_software", "details": {"software_title": "Zoom"}}]})
        rc, out, err = self.deckhand("activity", "PC-0001")
        self.assertEqual(rc, 0, err)
        self.assertIn("Fix.ps1", out)
        self.assertIn("queued", out)
        rc, out, err = self.deckhand("activity", "PC-0001", "--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(jdata(out, "activity")["past"][0]["details"]["script_name"], "Fix.ps1")

    def test_access_filters_by_fleet_and_403(self):
        self.route(E.users(), {"users": [{"name": "Ann", "email": "ann@acme.test", "global_role": "admin"},
                                         {"name": "Bo", "email": "bo@acme.test", "teams": [{"id": 3, "name": "Pilot", "role": "observer"}]},
                                         {"name": "Cy", "email": "cy@acme.test", "teams": [{"id": 4, "name": "Main", "role": "maintainer"}]}]})
        rc, out, err = self.deckhand("access", "pilot")
        self.assertEqual(rc, 0, err)
        self.assertIn("Bo", out)
        self.assertNotIn("Cy", out)
        rc, out, err = self.deckhand("access", "pilot", "--json")
        self.assertEqual([r["Name"] for r in jdata(out, "access")], ["Ann", "Bo"])   # Ann is a global admin
        self.assertEqual(self.deckhand("access", "pilot", "--raw")[0], 2)   # --raw only where the data is Fleet's own answer
        self.route(E.users(), {"message": "forbidden"}, status=403)
        rc, _, err = self.deckhand("access")
        self.assertEqual(rc, 1)
        self.assertIn("can't list users", err)

    # ------------------------------------------------------------------ hosts filters
    def test_hosts_failing_policy_and_mdm(self):
        self.route(E.policies(None, 4), {"policies": [{"id": 21, "name": "Disk encryption on"}]})
        self.route(E.hosts("50", order_key="display_name", extra=[("policy_id", 21), ("policy_response", "failing")], end_users=True), {"hosts": [PC]})
        rc, out, err = self.deckhand("hosts", "--failing", "encryption")
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0001", out)
        self.route(E.hosts("50", order_key="display_name", extra=[("mdm_enrollment_status", "unenrolled")], end_users=True), {"hosts": [MAC]})
        rc, out, err = self.deckhand("hosts", "--mdm-off", "--csv")
        self.assertEqual(rc, 0, err)
        self.assertTrue(out.startswith("Name,"))
        self.assertIn("MAC-0002", out)
        self.assertEqual(self.deckhand("hosts", "--not-seen", "soon")[0], 2)

    def test_hosts_not_seen_filters_by_time(self):
        old = dict(OFF, seen_time="2020-01-01T00:00:00Z")
        new = dict(OFF, id=10, display_name="PC-0004", seen_time="2999-01-01T00:00:00Z")
        self.route(E.hosts(500, status="offline", order_key="display_name", extra=[], end_users=True), {"hosts": [old, new]})
        rc, out, err = self.deckhand("hosts", "--not-seen", "7d")
        self.assertEqual(rc, 0, err)
        self.assertIn("PC-0003", out)
        self.assertNotIn("PC-0004", out)

    # ------------------------------------------------------------------ drift / export
    def make_repo(self):
        repo = self.tmp / "root" / "fleet-gitops"
        (repo / "fleets").mkdir(parents=True)
        (repo / "lib").mkdir()
        (repo / "default.yml").write_text(textwrap.dedent("""\
            labels:
              - path: ./lib/labels.yml
            policies:
              - name: Global one
                query: SELECT 1
            reports:
            """))
        (repo / "lib" / "labels.yml").write_text("- name: Finance\n  query: SELECT 1\n")
        (repo / "fleets" / "pilot.yml").write_text(textwrap.dedent("""\
            name: Pilot
            policies:
              - paths: ../lib/pilot-policies/*.yml
            controls:
              scripts:
                - path: ../lib/scripts/Fix.ps1
            """))
        (repo / "lib" / "pilot-policies").mkdir()
        (repo / "lib" / "pilot-policies" / "a.yml").write_text("- name: Repo only\n  query: SELECT 1\n")
        os.environ["DECKHAND_REPO"] = str(repo)
        os.environ["DECKHAND_ROOT"] = str(repo.parent)
        self.route(E.LABELS, {"labels": [{"id": 1, "name": "All Hosts", "label_type": "builtin"},
                                         {"id": 2, "name": "Finance", "label_membership_type": "dynamic", "query": "SELECT 1"},
                                         {"id": 3, "name": "UI label", "label_membership_type": "dynamic", "description": "d",
                                          "query": "SELECT 1\nFROM os_version", "platform": "windows"}]})
        self.route(E.policies(None, 4), {"policies": [{"id": 1, "name": "Global one"}]})
        self.route(E.reports(None), {"reports": [{"id": 9, "name": "UI report", "query": "SELECT 2", "interval": 3600}]})
        self.route(E.policies(3, 4), {"policies": [{"id": 30, "name": "UI policy", "query": "SELECT 3", "resolution": "Do x"}],
                                      "inherited_policies": [{"id": 1, "name": "Global one"}]})
        self.route(E.scripts(3), {"scripts": [{"id": 77, "name": "Fix.ps1"}, {"id": 78, "name": "Made-in-UI.ps1"}]})
        return repo

    def test_drift_lists_both_sides(self):
        self.make_repo()
        rc, out, err = self.deckhand("drift", "--json")
        self.assertEqual(rc, 1, err)
        d = {(x["scope"], x["kind"], x["name"], x["side"]) for x in jdata(out)["differences"]}
        self.assertIn(("Global", "label", "UI label", "fleet"), d)
        self.assertIn(("Global", "report", "UI report", "fleet"), d)
        self.assertIn(("Pilot", "policy", "UI policy", "fleet"), d)
        self.assertIn(("Pilot", "policy", "Repo only", "repo"), d)
        self.assertIn(("Pilot", "script", "Made-in-UI.ps1", "fleet"), d)
        self.assertIn(("Main", "fleet", "Main", "fleet"), d)
        self.assertNotIn(("Global", "label", "All Hosts", "fleet"), d)
        self.assertNotIn(("Pilot", "policy", "Global one", "fleet"), d)  # inherited, not the fleet's own
        notes = jdata(out)["not_compared"]
        self.assertTrue(any("Pilot: reports" in n for n in notes))
        rc, out, err = self.deckhand("drift", "--fleet", "pilot")
        self.assertEqual(rc, 1, err)
        self.assertIn("Only in Fleet", out)
        self.assertIn("deckhand export", err)

    def test_export_policy_then_ship_run_adds_line(self):
        repo = self.make_repo()
        rc, out, err = self.deckhand("export", "policy", "UI policy", "--fleet", "Pilot")
        self.assertEqual(rc, 0, err)
        d = repo.parent / "staging" / "export-policy-ui-policy"
        m = json.loads((d / "ship.json").read_text())
        rel = "lib/exported/policies/ui-policy.yml"
        self.assertEqual(m["must_not_exist"], [rel])
        self.assertEqual(m["run"][0][-3:], ["fleets/pilot.yml", "policies", "../" + rel])
        self.assertIn("resolution: Do x", (d / "files" / rel).read_text())
        # the run step, as ship would do it, from inside the clone
        shutil.copytree(d / "files", repo, dirs_exist_ok=True)
        with mock.patch("sys.stdout"):
            self.assertEqual(addpath.main([str(repo / m["run"][0][3]), m["run"][0][4], m["run"][0][5]]), 0)
        self.assertIn("- path: ../" + rel, (repo / "fleets/pilot.yml").read_text())
        rc, _, err = self.deckhand("export", "policy", "UI policy", "--fleet", "Pilot")
        self.assertEqual(rc, 1)

    def test_export_label_script_and_refusals(self):
        repo = self.make_repo()
        rc, _, err = self.deckhand("export", "label", "UI label")
        self.assertEqual(rc, 0, err)
        text = (repo.parent / "staging" / "export-label-ui-label" / "files" / "lib/exported/labels/ui-label.yml").read_text()
        self.assertIn("query: |", text)
        self.route(E.script_contents(78), "Write-Output hi")
        rc, _, err = self.deckhand("export", "script", "Made-in-UI.ps1", "--fleet", "Pilot", "--as", "keep-ui-script")
        self.assertEqual(rc, 0, err)
        self.assertEqual((repo.parent / "staging/keep-ui-script/files/lib/exported/scripts/Made-in-UI.ps1").read_text(), "Write-Output hi")
        rc, _, err = self.deckhand("export", "report", "UI report", "--fleet", "Pilot")  # pilot.yml has no reports section
        self.assertEqual(rc, 1)
        (repo / "fleets" / "pilot.yml").write_text("name: Pilot\npolicies:\n  - paths: ../lib/exported/policies/*.yml\n")
        rc, _, err = self.deckhand("export", "policy", "UI policy", "--fleet", "Pilot", "--as", "x2")
        self.assertEqual(rc, 1)
        self.assertIn("go live by itself", err)
        self.assertEqual(self.deckhand("export", "thing", "x")[0], 2)

    def test_addpath_refuses_missing_section_and_duplicates(self):
        with self.assertRaises(addpath.AddPathError):
            addpath.add("name: Pilot\n", "policies", "../x.yml")
        t = addpath.add("policies: []\n", "policies", "../x.yml")
        self.assertEqual(t, "policies:\n  - path: ../x.yml\n")
        with self.assertRaises(addpath.AddPathError):
            addpath.add(t, "policies", "../x.yml")
        self.assertIn("- path: ./q.yml", addpath.add("queries:\n- name: a\n", "reports", "./q.yml"))

    # ------------------------------------------------------------------ doctor
    def test_doctor_runs_fleetctl_debug_when_fleet_is_down(self):
        os.environ["DECKHAND_FLEET_URL"] = "http://127.0.0.1:9"
        if sys.platform == "win32":
            self.skipTest("stand-in fleetctl is a shell script")
        fc = self.tmp / "fleetctl"
        fc.write_text("#!/bin/sh\necho \"debug $1 $2 $3\"\nexit 1\n")
        fc.chmod(0o755)
        os.environ["DECKHAND_FLEETCTL"] = str(fc)
        rc, out, err = self.deckhand("doctor")
        self.assertIn("debug debug connection http://127.0.0.1:9", err)
        self.assertIn("fleetctl debug", err)

    # ------------------------------------------------------------------ registry
    def test_every_command_has_code_help_and_completion(self):
        names = [c.name for c in COMMANDS_SPEC]
        for n in names:
            self.assertTrue(hasattr(cli.App, "c_" + n), n)
            self.assertTrue(hasattr(helptext, "_" + n), n)
        for shell in ("bash", "zsh", "powershell"):
            text = shellcomplete.generate(shell)
            for c in COMMANDS_SPEC:
                self.assertIn(c.name, text, (shell, c.name))
                for o in c.opts:
                    self.assertIn(o.flag, text, (shell, c.name, o.flag))
        for c in COMMANDS_SPEC:
            rc, out, _ = self.deckhand(c.name, "--help")
            self.assertEqual(rc, 0, c.name)
            for o in c.opts:  # the help names every option the command takes
                self.assertIn(o.flag, out, (c.name, o.flag))

    def test_bundled_data_files_are_found(self):
        # gitops became a package in 2.3; its lint script path must still reach deckhand/data
        import importlib
        preflight = importlib.import_module("deckhand.gitops.preflight")
        src = Path(preflight.__file__).read_text()
        self.assertIn('parent.parent / "data" / "ps-lint.ps1"', src)
        self.assertTrue((Path(preflight.__file__).resolve().parent.parent / "data" / "ps-lint.ps1").is_file())

    @unittest.skipUnless(shutil.which("bash") and sys.platform != "win32", "needs bash (on Windows, bash is often the WSL stub)")
    def test_bash_completion_offers_new_commands(self):
        script = self.tmp / "c.bash"
        script.write_text(shellcomplete.generate("bash"))
        probe = 'source "%s"; COMP_WORDS=(deckhand dr); COMP_CWORD=1; _deckhand; echo "${COMPREPLY[@]}"' % script
        out = subprocess.run(["bash", "-c", probe], capture_output=True, text=True).stdout
        self.assertIn("drift", out)


if __name__ == "__main__":
    unittest.main()
