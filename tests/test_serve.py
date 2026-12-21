"""deckhand serve: the support file, the at-a-glance view, and the local server end to end
against the fake Fleet (key, host check, tiers, confirmations, runs)."""
import contextlib
import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from fakefleet import FakeFleet

from deckhand import cli, config, serve, support, supportjobs
from deckhand.api import Fleet

H = "/api/v1/fleet/hosts"
PC = {"id": 7, "display_name": "PC-0001", "hardware_serial": "SER123", "platform": "windows", "status": "online", "team_id": 3,
      "team_name": "Pilot", "os_version": "Windows 11", "hardware_model": "Latitude 7450", "gigs_disk_space_available": 9.5,
      "percent_disk_space_available": 8, "gigs_total_disk_space": 237, "uptime": 3 * 86400 * 10**9, "disk_encryption_enabled": True,
      "labels": [{"name": "VPN - Tunnel down"}, {"name": "All Hosts"}],
      "policies": [{"name": "EDR running", "response": "pass"}], "detail_updated_at": "2026-11-17T10:00:00Z"}
SUP = """
title: Test Desk
email_domain: example.com
areas:
  - id: user
    name: Sign-in
    icon: user
    builtin: user
    checks: [who]
  - id: network
    name: Network
    icon: net
    ok: Connected
    problems:
      - label: "VPN - Tunnel down"
        say: VPN tunnel is down
        level: bad
        fix: [vpn-reinstall, vpn-repair]
    checks: [who, triage]
  - id: disk
    name: Disk
    icon: disk
    builtin: disk
actions:
  - id: who
    title: Who is signed in
    report: "Support - Users"
    who: help-desk
  - id: triage
    title: Device triage
    script: Get-Triage.ps1
    who: engineer
  - id: vpn-repair
    title: Repair VPN
    script: Repair-Vpn.ps1
    who: engineer
    asks_first: Restarts the VPN services.
  - id: vpn-reinstall
    title: Reinstall VPN
    software: VPN Client
    do: reinstall
    who: engineer
    asks_first: Removes and reinstalls the VPN client.
never: [Wipe.ps1]
"""


def write(tmp, text, name="support.yml"):
    p = Path(tmp) / name
    p.write_text(text, encoding="utf-8")
    return p


class SupportFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="deckhand-sup-")

    def test_example_is_valid(self):
        sup = support.load(support.EXAMPLE)
        self.assertGreaterEqual(len(sup["areas"]), 5)
        self.assertTrue(all(a["asks_first"] for a in sup["actions"].values() if a["kind"] == "software"))

    def test_loads(self):
        sup = support.load(write(self.tmp, SUP))
        self.assertEqual(sup["title"], "Test Desk")
        self.assertEqual(sup["actions"]["vpn-reinstall"]["do"], "reinstall")

    def bad(self, text, want):
        with self.assertRaises(support.SupportError) as c:
            support.load(write(self.tmp, text))
        self.assertIn(want, str(c.exception))

    def test_mistakes_are_errors(self):
        self.bad(SUP.replace("script: Get-Triage.ps1", "script: Wipe.ps1"), "never list")
        self.bad(SUP.replace("    asks_first: Removes and reinstalls the VPN client.\n", ""), "needs asks_first")
        self.bad(SUP.replace("who: help-desk", "who: everyone"), "who must be one of")
        self.bad(SUP.replace("checks: [who, triage]", "checks: [who, nope]"), "action 'nope'")
        self.bad(SUP.replace("title: Test Desk", "titel: Test Desk"), "unknown key")
        self.bad(SUP.replace('report: "Support - Users"', 'report: "Support - Users"\n    script: X.ps1'), "exactly one")
        self.bad("areas: []\nactions: []\n", "no areas")

    def test_missing_file_says_how_to_start(self):
        with self.assertRaises(support.SupportError) as c:
            support.load(Path(self.tmp) / "nope.yml")
        self.assertIn("--example", " ".join(c.exception.hints))


class GlanceTests(unittest.TestCase):
    def setUp(self):
        self.sup = support.load(write(tempfile.mkdtemp(), SUP))

    def test_roles(self):
        self.assertEqual(support.my_role({"user": {"global_role": "observer"}}, 3), 0)
        self.assertEqual(support.my_role({"user": {"global_role": None, "teams": [{"id": 3, "role": "technician"}]}}, 3), 2)
        self.assertEqual(support.my_role({"user": {"global_role": None, "teams": [{"id": 4, "role": "admin"}]}}, 3), -1)
        self.assertEqual(support.my_role({"user": {"global_role": "gitops"}}, 3), -1)

    def test_engineer_sees_fixes(self):
        g = support.glance(self.sup, PC, [{"email": "jdoe@example.com"}], 2)
        net = next(a for a in g["areas"] if a["id"] == "network")
        self.assertEqual((net["s"], net["val"]), ("bad", "VPN tunnel is down"))
        self.assertEqual(net["fixes"], ["vpn-reinstall", "vpn-repair"])
        disk = next(a for a in g["areas"] if a["id"] == "disk")
        self.assertEqual((disk["s"], disk["val"]), ("bad", "10 GB free"))
        self.assertEqual([i["area"] for i in g["issues"]], ["network", "disk"])
        self.assertTrue(g["actions"]["vpn-reinstall"]["changes"])
        self.assertEqual(g["suggested"][0], "who")
        self.assertEqual(g["host"]["user"], "jdoe@example.com")

    def test_help_desk_sees_no_fixes_and_no_engineer_items(self):
        g = support.glance(self.sup, PC, [], 0)
        net = next(a for a in g["areas"] if a["id"] == "network")
        self.assertEqual(net["fixes"], [])
        self.assertEqual(net["checks"], ["who"])
        self.assertTrue(g["issues"][0]["needs_engineer"])
        self.assertEqual(set(g["actions"]), {"who"})
        self.assertFalse(g["refetch"])

    def test_script_summary(self):
        out = "Network\n  PASS  Adapter  up\n  FAIL  Tunnel  down\nRESULT: FAIL  1 pass, 1 fail, 0 warn\n"
        self.assertEqual(support.summarize_script(out, 1), [["bad", "FAIL  1 pass, 1 fail, 0 warn"], ["bad", "Tunnel  down"]])
        self.assertEqual(support.summarize_script("hello\n", 0)[0], ["ok", "Exit code 0"])


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="deckhand-serve-")
        self.sw_status = "installed"

        def software(fake):
            return 200, {"software": [{"id": 55, "name": "VPN Client", "status": self.sw_status}]}

        def uninstall(fake):
            self.sw_status = None
            return 202, {}

        def install(fake):
            self.sw_status = "installed"
            return 202, {}

        self.me = {"user": {"name": "Pat", "email": "pat@example.com", "global_role": "technician", "teams": []}}
        self.fake = FakeFleet({
            ("GET", "/api/v1/fleet/me"): (lambda f: (200, self.me), None),
            ("GET", H + "?per_page=12&device_mapping=true&populate_end_users=true&query=jdoe"): (200, {"hosts": []}),
            ("GET", H + "?per_page=12&device_mapping=true&populate_end_users=true&query=jdoe%40example.com"): (200, {"hosts": [dict(PC, device_mapping=[{"email": "jdoe@example.com"}])]}),
            ("GET", H + "/7"): (200, {"host": PC}),
            ("GET", H + "/7/device_mapping"): (200, {"device_mapping": [{"email": "jdoe@example.com"}]}),
            ("GET", "/api/v1/fleet/reports?per_page=1000&fleet_id=3"): (200, {"queries": [{"id": 21, "name": "Support - Users"}]}),
            ("POST", "/api/v1/fleet/reports/21/run"): (200, {"responded_host_count": 1, "results": [{"host_id": 7, "rows": [{"user": "jdoe", "type": "active"}]}]}),
            ("POST", "/api/v1/fleet/scripts/run/sync"): (200, {"output": "  PASS  All good\nRESULT: PASS  1 pass, 0 fail, 0 warn\n", "exit_code": 0, "execution_id": "e1"}),
            ("POST", H + "/7/refetch"): (200, {}),
            ("GET", H + "/7/software?available_for_install=true&per_page=500"): (software, None),
            ("POST", H + "/7/software/55/uninstall"): (uninstall, None),
            ("POST", H + "/7/software/55/install"): (install, None),
        })
        cfg = config.load(env={"DECKHAND_FLEET_URL": self.fake.url, "DECKHAND_CONFIG": str(Path(self.tmp) / "none.json")})
        self.fleet = Fleet(cfg, token="tok")
        sup = support.load(write(self.tmp, SUP))
        jobs = supportjobs.Jobs(self.fleet, Path(self.tmp) / "logs", sleep=lambda s: None, poll_s=0, max_s=5)
        self.desk = serve.Desk(self.fleet, sup, key="k3y", jobs=jobs)
        self.srv = serve.Server(self.desk)
        import threading
        self.stop = threading.Event()
        self.t = threading.Thread(target=self.srv.serve, kwargs={"idle_s": 0, "stop": self.stop}, daemon=True)
        self.t.start()
        self.base = "http://127.0.0.1:%d" % self.srv.port

    def tearDown(self):
        self.stop.set()
        self.t.join(5)
        self.fake.close()

    def call(self, path, body=None, key="k3y", host=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET")
        if key:
            req.add_header("X-Deckhand-Key", key)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if r.headers.get_content_type() == "application/json" else raw.decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def wait_job(self, jid):
        for _ in range(100):
            s, j = self.call("/api/job/" + jid)
            if j["state"] != "running":
                return j
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_bad_content_length_is_400_at_once(self):
        import http.client
        for n in ("-1", "abc"):
            c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
            c.putrequest("POST", "/api/run")
            c.putheader("X-Deckhand-Key", "k3y")
            c.putheader("Content-Length", n)
            c.endheaders()
            self.assertEqual(c.getresponse().status, 400, n)
            c.close()

    def test_page_and_guards(self):
        s, page = self.call("/", key=None)
        self.assertEqual(s, 200)
        self.assertIn("Support Desk", page)
        self.assertEqual(self.call("/api/me", key=None)[0], 403)
        self.assertEqual(self.call("/api/me", key="wrong")[0], 403)
        self.assertEqual(self.call("/api/me", host="evil.example:80")[0], 403)
        s, me = self.call("/api/me")
        self.assertEqual((s, me["tier_name"], me["title"]), (200, "IT Support Engineer", "Test Desk"))
        for req in self.fake.requests:
            self.assertEqual(req[2].get("Authorization"), "Bearer tok")

    def test_search_falls_back_to_email_domain(self):
        s, r = self.call("/api/search?q=jdoe")
        self.assertEqual(s, 200)
        self.assertEqual([(h["name"], h["user"]) for h in r["hosts"]], [("PC-0001", "jdoe@example.com")])

    def test_host_glance(self):
        s, g = self.call("/api/host/7")
        self.assertEqual(s, 200)
        self.assertEqual(g["issues"][0]["say"], "VPN tunnel is down")
        self.assertTrue(g["fleet_link"].endswith("/hosts/7"))

    def test_report_run(self):
        s, r = self.call("/api/run", {"host_id": 7, "action": "who"})
        j = self.wait_job(r["job"])
        self.assertEqual(j["state"], "done")
        self.assertIn("user: jdoe", j["lines"][0][1])
        log = list((Path(self.tmp) / "logs").glob("support-*.log"))[0].read_text()
        self.assertIn('"who": "pat@example.com"', log)

    def test_script_run_uses_saved_script_in_host_fleet(self):
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
        j = self.wait_job(r["job"])
        self.assertEqual((j["state"], j["lines"][0]), ("done", ["ok", "PASS  1 pass, 0 fail, 0 warn"]))
        body = json.loads([x for x in self.fake.requests if x[1] == "/api/v1/fleet/scripts/run/sync"][0][3])
        self.assertEqual(body, {"host_id": 7, "script_name": "Get-Triage.ps1", "fleet_id": 3})

    def test_changes_need_confirmation(self):
        s, r = self.call("/api/run", {"host_id": 7, "action": "vpn-repair"})
        self.assertEqual(s, 400)
        self.assertFalse([x for x in self.fake.requests if x[1] == "/api/v1/fleet/scripts/run/sync"])

    def test_reinstall_removes_then_installs(self):
        s, r = self.call("/api/run", {"host_id": 7, "action": "vpn-reinstall", "confirmed": True})
        j = self.wait_job(r["job"])
        self.assertEqual(j["state"], "done", j)
        posts = [x[1] for x in self.fake.requests if x[0] == "POST"]
        self.assertEqual(posts[-2:], [H + "/7/software/55/uninstall", H + "/7/software/55/install"])

    def test_tier_is_enforced_server_side(self):
        self.me["user"]["global_role"] = "observer"
        self.desk.me = None
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
        self.assertEqual(s, 403)
        s, r = self.call("/api/run", {"host_id": 7, "action": "refetch"})
        self.assertEqual(s, 403)
        s, r = self.call("/api/run", {"host_id": 7, "action": "who"})
        self.assertEqual(s, 200)

    def test_unknown_action_and_bad_body(self):
        self.assertEqual(self.call("/api/run", {"host_id": 7, "action": "Wipe.ps1"})[0], 403)
        self.assertEqual(self.call("/api/run", {"host_id": "7; rm", "action": "who"})[0], 400)

    def test_refetch(self):
        s, r = self.call("/api/run", {"host_id": 7, "action": "refetch"})
        j = self.wait_job(r["job"])
        self.assertEqual(j["state"], "done")

    def test_closes_when_page_stops_pinging(self):
        self.desk.last_ping = time.time() - 1000
        srv = serve.Server(serve.Desk(self.fleet, self.desk.sup, key="x"))
        srv.desk.last_ping = time.time() - 1000
        self.assertEqual(srv.serve(idle_s=1), "closed")


class CliTests(unittest.TestCase):
    def run_cli(self, *args, support_file):
        out, err = io.StringIO(), io.StringIO()
        env = {k: v for k, v in os.environ.items() if not k.startswith("DECKHAND_")}
        env.update({"DECKHAND_SUPPORT_FILE": str(support_file), "DECKHAND_CONFIG": "/nonexistent/none.json", "NO_COLOR": "1"})
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["serve"] + list(args))
        return code, out.getvalue(), err.getvalue()

    def test_check_and_example(self):
        tmp = tempfile.mkdtemp()
        code, out, err = self.run_cli("--check", support_file=write(tmp, SUP))
        self.assertEqual(code, 0, err)
        self.assertIn("2 areas" if False else "3 areas", err)
        self.assertIn("Help Desk", err)
        code, out, err = self.run_cli("--example", support_file=Path(tmp) / "x.yml")
        self.assertEqual(code, 0)
        self.assertIn("areas:", out)

    def test_missing_file(self):
        code, out, err = self.run_cli("--check", support_file=Path(tempfile.mkdtemp()) / "nope.yml")
        self.assertEqual(code, 1)
        self.assertIn("No support file", err)


if __name__ == "__main__":
    unittest.main()
