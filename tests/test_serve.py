"""deckhand serve: the support file, the at-a-glance view, and the local server end to end
against the fake Fleet (key, host check, tiers, confirmations, runs)."""
import contextlib
import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from fakefleet import FakeFleet
from needsps import needs_powershell

from deckhand import change, cli, config, desklook, deskroutes, glance, serve, support, supportjobs, words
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
        g = words.fill(glance.read(self.sup, PC, [{"email": "jdoe@example.com"}], 2))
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
        g = words.fill(glance.read(self.sup, PC, [], 0))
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
        self.sw_status, self.installs, self.removals = "installed", 1, 0   # Fleet gives each install and removal its own id

        def software(fake):
            return 200, {"software": [self.package()]}

        def uninstall(fake):
            self.sw_status, self.removals = None, self.removals + 1
            return 202, {}

        def install(fake):
            self.sw_status, self.installs = "installed", self.installs + 1
            return 202, {}

        self.script = "# Read-only.\nGet-Service\n"
        done = {"output": "  PASS  All good\nRESULT: PASS  1 pass, 0 fail, 0 warn\n", "exit_code": 0, "message": ""}
        self.answers = [{"output": "", "exit_code": None, "message": "A script is running"}, done]   # what each poll finds

        self.me = {"user": {"name": "Pat", "email": "pat@example.com", "global_role": "technician", "teams": []}}
        self.fake = FakeFleet({
            ("GET", "/api/v1/fleet/me"): (lambda f: (200, self.me), None),
            ("GET", H + "?per_page=12&device_mapping=true&populate_end_users=true&query=jdoe"): (200, {"hosts": []}),
            ("GET", H + "?per_page=12&device_mapping=true&populate_end_users=true&query=jdoe%40example.com"): (200, {"hosts": [dict(PC, device_mapping=[{"email": "jdoe@example.com"}])]}),
            ("GET", H + "/7"): (200, {"host": PC}),
            ("GET", H + "/7/device_mapping"): (200, {"device_mapping": [{"email": "jdoe@example.com"}]}),
            ("GET", "/api/v1/fleet/reports?per_page=1000&fleet_id=3"): (200, {"queries": [{"id": 21, "name": "Support - Users"}]}),
            ("POST", "/api/v1/fleet/reports/21/run"): (200, {"responded_host_count": 1, "results": [{"host_id": 7, "rows": [{"user": "jdoe", "type": "active"}]}]}),
            ("GET", "/api/v1/fleet/scripts?fleet_id=3&per_page=500"): (200, {"scripts": [{"id": 31, "name": "Get-Triage.ps1"}]}),
            ("GET", "/api/v1/fleet/scripts/31?alt=media"): (lambda f: (200, self.script), None),
            ("POST", "/api/v1/fleet/scripts/run"): (202, {"host_id": 7, "execution_id": "e1"}),
            ("GET", "/api/v1/fleet/scripts/results/e1"): (lambda f: (200, self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]), None),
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
        tick = mock.patch.object(serve, "TICK_S", 0.02)   # how soon the server sees the stop
        tick.start()
        self.addCleanup(tick.stop)
        self.srv = serve.Server(self.desk)
        self.stop = threading.Event()
        self.t = threading.Thread(target=self.srv.serve, kwargs={"idle_s": 0, "stop": self.stop}, daemon=True)
        self.t.start()
        self.base = "http://127.0.0.1:%d" % self.srv.port

    def package(self, **kw):
        ids = {"last_install": {"install_uuid": "i%d" % self.installs} if self.installs else None,
               "last_uninstall": {"script_execution_id": "u%d" % self.removals} if self.removals else None}
        return dict({"id": 55, "name": "VPN Client", "status": self.sw_status, "installed_versions": None,
                     "software_package": dict(ids, name="vpn.msi", has_uninstall_script=True)}, **kw)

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

    def test_role_is_read_again(self):
        self.call("/api/host/7")
        n = len([r for r in self.fake.requests if r[1].endswith("/me")])
        self.call("/api/host/7")
        self.assertEqual(len([r for r in self.fake.requests if r[1].endswith("/me")]), n)   # not on every call
        self.me["user"]["global_role"] = "observer"
        self.desk.me_at -= serve.ROLE_S + 1
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
        self.assertEqual(s, 403, r)

    @needs_powershell
    def test_audit_line_says_whether_it_asked(self):
        for action, asked in (("triage", False), ("vpn-reinstall", True)):
            s, r = self.call("/api/run", {"host_id": 7, "action": action, **({"confirmed": True} if asked else {})})
            self.wait_job(r["job"])
            self.settle()
            self.assertEqual({x["asked"] for x in self.log_rows() if x["item"] == action}, {asked})
        self.assertEqual([x["state"] for x in change.fold(change.read(Path(self.tmp) / "logs")[0])], ["done", "done"])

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
        log = list((Path(self.tmp) / "logs").glob("changes-*.jsonl"))[0].read_text()
        row = json.loads(log.splitlines()[-1])
        self.assertEqual((row["who"], row["via"], row["host_id"]), ("pat@example.com", "serve", 7))

    @needs_powershell
    def test_script_run_uses_saved_script_in_host_fleet(self):
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
        j = self.wait_job(r["job"])
        self.assertEqual((j["state"], j["lines"][0]), ("done", ["ok", "PASS  1 pass, 0 fail, 0 warn"]))
        body = json.loads([x for x in self.fake.requests if x[1] == "/api/v1/fleet/scripts/run"][0][3])
        self.assertEqual(body, {"host_id": 7, "script_name": "Get-Triage.ps1", "fleet_id": 3})

    def test_changes_need_confirmation(self):
        s, r = self.call("/api/run", {"host_id": 7, "action": "vpn-repair"})
        self.assertEqual(s, 400)
        self.assertFalse([x for x in self.fake.requests if x[1] == "/api/v1/fleet/scripts/run"])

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
        srv = serve.Server(serve.Desk(self.fleet, self.desk.sup, key="x"))
        srv.desk.idle.seen = time.monotonic() - 1000
        self.assertEqual(srv.serve(idle_s=1), "closed")

    # --- 3.0.0: tickets, looks, routes, scripts by polling ---
    def raw(self, path, method="GET"):
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, method=method), timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_ticket_works_once_and_not_forever(self):
        link = self.srv.link()
        self.assertNotIn("k3y", link)
        t = link.split("#t=")[1]
        self.assertEqual(self.call("/api/session", {"ticket": t}, key=None), (200, {"key": "k3y"}))
        self.assertEqual(self.call("/api/session", {"ticket": t}, key=None)[0], 403)
        old = self.desk.ticket(ttl=-1)
        for bad in (old, "nope", None, ["x"], {"a": 1}):
            s, r = self.call("/api/session", {"ticket": bad}, key=None)
            self.assertEqual((s, "key" in r), (403, False), bad)
        self.assertEqual(self.call("/api/session", {"ticket": self.desk.ticket()}, key=None, host="evil.example:80")[0], 403)

    def test_only_the_session_route_is_open(self):
        self.assertEqual([r.path for r in deskroutes.ROUTES if r.open], ["/api/session"])
        for r in deskroutes.ROUTES:
            if not r.open:
                path = r.path.replace(r"(\d{1,18})", "7").replace("([0-9a-f]{1,32})", "ab")
                self.assertTrue(deskroutes.find(r.method, path)[0], path)
                self.assertEqual(self.call(path, {} if r.method == "POST" else None, key=None)[0], 403, path)
        self.assertEqual(self.call("/api/nope")[0], 404)
        self.assertEqual(self.call("/api/run")[0], 404)   # a GET on a POST route

    def test_classic_serves_only_its_file(self):
        self.assertEqual(self.raw("/")[2], desklook.CLASSIC.files["/"].read_bytes())
        for path in ("/support.html", "/../support.example.yml", "/%2e%2e/classic/support.html"):
            self.assertEqual(self.raw(path)[0], 404, path)
        for line in desklook.CLASSIC.files["/"].read_text(encoding="utf-8").splitlines():
            if "localStorage.setItem" in line:
                self.assertNotIn("recent", line)   # names never go to the disk

    def test_team_page(self):
        look = desklook.looks(support.load(team_page(self.tmp)))["ours"]
        self.desk.look = look
        self.assertEqual(look.window, (700, 200))
        for path, want in (("/", b"<p>ours</p>"), ("/a.js", b"1")):
            s, head, body = self.raw(path)
            self.assertEqual((s, body), (200, want))
            self.assertNotIn("unsafe-inline", head["Content-Security-Policy"])
        for path in ("/routes.py", "/page.json", "/b.js", "/../support.yml"):   # not on its list
            self.assertEqual(self.raw(path)[0], 404, path)
        self.assertEqual(self.call("/api/ours/7"), (200, {"n": 7}))
        self.assertEqual(self.call("/api/ours/7", key=None)[0], 403)
        self.desk.look = desklook.CLASSIC
        self.assertEqual(self.call("/api/ours/7")[0], 404)

    @needs_powershell
    def test_script_on_an_offline_pc_is_not_queued(self):
        self.fake.routes[("GET", H + "/7")] = (200, {"host": dict(PC, status="offline")})
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
        self.assertEqual(self.wait_job(r["job"])["state"], "failed")
        self.assertFalse(self.posts("/scripts/run"))

    @needs_powershell
    def test_script_without_an_answer_says_it_is_still_queued(self):
        self.answers = [{"output": "", "exit_code": None}]
        self.desk.jobs.script_max_s = 30
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
        j = self.wait_job(r["job"])
        self.assertEqual(j["state"], "failed")
        self.assertIn("still queued", j["lines"][0][1])
        self.assertIn("deckhand cancel PC-0001", j["lines"][1][1])

    @needs_powershell
    def test_one_failed_result_poll_does_not_end_the_script(self):
        good, n = self.fake.routes[("GET", "/api/v1/fleet/scripts/results/e1")][0], []

        def result(fake):
            n.append(1)
            return (500, {"message": "busy"}) if len(n) == 1 else good(fake)
        self.fake.routes[("GET", "/api/v1/fleet/scripts/results/e1")] = (result, None)
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
        self.assertEqual(self.wait_job(r["job"])["state"], "done")

    # --- 2.7.1: runs outlive the window, one change per PC, unmarked scripts are checked ---
    def posts(self, end):
        return [x for x in self.fake.requests if x[0] == "POST" and x[1].endswith(end)]

    def gate(self):
        """Makes the next software polls wait, so a run stays in flight until the event is set."""
        ev = threading.Event()
        self.desk.jobs.sleep = lambda s: ev.wait(10)
        self.addCleanup(ev.set)
        return ev

    def reinstall(self):
        s, r = self.call("/api/run", {"host_id": 7, "action": "vpn-reinstall", "confirmed": True})
        self.assertEqual(s, 200, r)
        return r["job"]

    def settle(self):
        for _ in range(200):
            if not self.desk.jobs.running():
                return
            time.sleep(0.02)
        self.fail("a run is still active")

    def log_rows(self):
        return [json.loads(x) for p in (Path(self.tmp) / "logs").glob("changes-*.jsonl") for x in p.read_text().splitlines()]

    def test_reinstall_finishes_after_the_page_is_gone(self):
        ev = self.gate()
        self.reinstall()
        srv = serve.Server(self.desk)
        self.desk.idle.seen = time.monotonic() - 1000   # the window closed long ago
        held, result = [], []
        t = threading.Thread(target=lambda: result.append(srv.serve(idle_s=1, on_hold=held.append)), daemon=True)
        t.start()
        time.sleep(1.3)
        self.assertEqual(result, [])
        self.assertEqual(held, [[{"title": "Reinstall VPN", "host": "PC-0001", "changes": True}]])   # told once
        self.assertFalse(self.posts("/install"))
        ev.set()
        t.join(5)
        self.assertEqual(result, ["closed"])
        self.assertEqual(len(self.posts("/install")), 1)
        self.assertEqual([r["state"] for r in self.log_rows()], ["started", "done"])   # the last line is in before it stops

    def test_ctrl_c_with_a_run_going(self):
        ev = self.gate()
        self.reinstall()
        for answer, want in (("stop", "stopped"), ("wait", "stopped")):
            srv, asked, n, here = serve.Server(self.desk), [], [], threading.current_thread()

            def tick(s, n=n, here=here):
                if threading.current_thread() is not here:   # the test's own server
                    return time.sleep(s)
                n.append(1)
                if len(n) == 1:
                    raise KeyboardInterrupt
                if len(n) == 3:
                    ev.set()
                    self.settle()

            def ask(runs, asked=asked, answer=answer):
                asked.append(runs[0]["title"])
                return answer
            with mock.patch.object(serve, "time", mock.Mock(sleep=tick, monotonic=time.monotonic)):
                self.assertEqual(srv.serve(idle_s=0, ask_stop=ask), want)
            self.assertEqual(asked, ["Reinstall VPN"])
            self.assertEqual(len(n) == 1, answer == "stop")

    def test_ctrl_c_without_a_run_stops_at_once(self):
        srv, n, here = serve.Server(self.desk), [], threading.current_thread()

        def tick(s):
            if threading.current_thread() is not here:
                return time.sleep(s)
            n.append(1)
            if len(n) == 1:
                raise KeyboardInterrupt
        with mock.patch.object(serve, "time", mock.Mock(sleep=tick, monotonic=time.monotonic)):
            self.assertEqual(srv.serve(idle_s=0, ask_stop=lambda runs: self.fail("nothing runs, so nothing to ask")), "stopped")
        self.assertEqual(len(n), 2)

    def test_a_run_says_when_and_what_comes_next(self):
        j = self.wait_job(self.call("/api/run", {"host_id": 7, "action": "vpn-reinstall", "confirmed": True})[1]["job"])
        self.assertEqual((j["state"], len(j["at"]), j["next"]), ("done", len(j["steps"]), []))
        self.assertEqual(j["at"], sorted(j["at"]))

    def test_second_change_on_a_pc_is_refused(self):
        ev = self.gate()
        jid = self.reinstall()
        s, r = self.call("/api/run", {"host_id": 7, "action": "vpn-repair", "confirmed": True})
        self.assertEqual(s, 409)
        self.assertIn("Reinstall VPN is still running on PC-0001", r["error"])
        self.assertNotIn("confirm", r)
        self.assertEqual(self.call("/api/run", {"host_id": 7, "action": "triage"})[0], 409)
        self.assertFalse(self.posts("/scripts/run"))
        for a in ("who", "refetch"):
            self.assertEqual(self.call("/api/run", {"host_id": 7, "action": a})[0], 200, a)
        self.assertTrue(self.call("/api/ping", {})[1]["changing"])
        ev.set()
        self.wait_job(jid)
        self.settle()
        self.assertFalse(self.call("/api/ping", {})[1]["changing"])
        self.assertEqual(self.call("/api/run", {"host_id": 7, "action": "vpn-repair", "confirmed": True})[0], 200)

    def test_another_pc_is_not_held_up(self):
        ev = self.gate()
        self.reinstall()
        a = self.desk.sup["actions"]["vpn-repair"]
        self.assertTrue(self.desk.jobs.start(a, dict(PC, id=8, display_name="PC-0002"), "x", changes=True))
        ev.set()

    def test_script_that_is_not_read_only_asks_first(self):
        self.script = "# Shows the tray icon\nSet-ItemProperty -Path HKCU:\\X -Name Y -Value 1\n"
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
        self.assertEqual(s, 409)
        self.assertIn("Set-ItemProperty", r["confirm"])
        self.assertFalse(self.posts("/scripts/run"))
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage", "confirmed": True})
        self.assertEqual((s, r["changes"]), (200, True))
        self.assertEqual(self.wait_job(r["job"])["state"], "done")

    def test_script_that_cannot_be_checked_asks_first(self):
        for answer in ((403, {"message": "forbidden"}), (200, {"not": "text"})):
            self.fake.routes[("GET", "/api/v1/fleet/scripts/31?alt=media")] = answer
            s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
            self.assertEqual(s, 409)
            self.assertTrue(r["confirm"])
        self.assertFalse(self.posts("/scripts/run"))

    def test_script_missing_from_the_library_is_an_error(self):
        self.fake.routes[("GET", "/api/v1/fleet/scripts?fleet_id=3&per_page=500")] = (200, {"scripts": []})
        s, r = self.call("/api/run", {"host_id": 7, "action": "triage"})
        self.assertEqual(s, 404)
        self.assertIn("not in Pilot's script library", r["error"])

    def test_install_is_asked_again_when_fleet_stumbles_after_the_removal(self):
        n = []

        def install(fake):
            n.append(1)
            if len(n) < 3:
                return 503, {"message": "busy"}
            self.sw_status, self.installs = "installed", self.installs + 1
            return 202, {}
        self.fake.routes[("POST", H + "/7/software/55/install")] = (install, None)
        self.assertEqual(self.wait_job(self.reinstall())["state"], "done")
        self.assertEqual(len(n), 3)

    def test_install_that_never_goes_through_says_the_app_is_gone(self):
        self.fake.routes[("POST", H + "/7/software/55/install")] = (503, {"message": "busy"})
        j = self.wait_job(self.reinstall())
        self.assertEqual(j["state"], "failed")
        self.assertIn("VPN Client was removed from PC-0001 and is not confirmed back", j["lines"][0][1])
        self.assertIn("could not be asked for", j["lines"][1][1])
        self.settle()
        self.assertIn("removed from PC-0001", self.log_rows()[-1]["result"])

    def test_lost_answer_to_the_removal_still_installs(self):
        def uninstall(fake):
            self.sw_status, self.removals = None, 1   # it worked, but the answer is an error
            return 502, {"message": "bad gateway"}
        self.fake.routes[("POST", H + "/7/software/55/uninstall")] = (uninstall, None)
        self.assertEqual(self.wait_job(self.reinstall())["state"], "done")
        self.assertEqual(len(self.posts("/install")), 1)

    def test_refused_removal_stops_there(self):
        self.fake.routes[("POST", H + "/7/software/55/uninstall")] = (403, {"message": "no"})
        self.assertEqual(self.wait_job(self.reinstall())["state"], "failed")
        self.assertFalse(self.posts("/install"))

    def test_one_failed_poll_does_not_end_the_wait(self):
        n = []

        def software(fake):
            n.append(1)
            return {2: (502, {}), 3: (200, "<html>"), 4: (200, {"software": []})}.get(len(n), (200, {"software": [self.package()]}))
        self.fake.routes[("GET", H + "/7/software?available_for_install=true&per_page=500")] = (software, None)
        self.assertEqual(self.wait_job(self.reinstall())["state"], "done")

    # --- 3.5.0: a reinstall that is safe to interrupt, and says what it left behind ---
    SW = ("GET", H + "/7/software?available_for_install=true&per_page=500")

    def changed(self):
        return self.posts("/install") + self.posts("/uninstall")

    def test_part_of_a_package_name_changes_nothing(self):
        for rows, say in (([self.package(name="VPN Client Pro")], "Close: VPN Client Pro"), ([self.package(), self.package(id=56)], "2 packages are called"),
                          ([self.package(name="Mail")], "must be in the host's fleet")):
            self.fake.routes[self.SW] = (200, {"software": rows})
            j = self.wait_job(self.reinstall())
            self.assertEqual(j["state"], "failed")
            self.assertIn(say, " ".join(x[1] for x in j["lines"]))
            self.settle()
        self.assertFalse(self.changed())

    def test_reinstall_removes_an_app_fleet_did_not_install(self):
        good = self.fake.routes[self.SW][0]
        for status in (None, "failed_install", "failed_uninstall"):   # on the PC, whatever the last run says
            self.sw_status, n = status, len(self.posts("/uninstall"))
            self.fake.routes[self.SW] = (lambda f: (200, {"software": [self.package(installed_versions=[{"version": "1"}])]}), None)
            j = self.wait_job(self.reinstall())
            self.assertEqual((j["state"], len(self.posts("/uninstall")) - n), ("done", 1), (status, j))
            self.settle()
        self.fake.routes[self.SW] = (good, None)

    def test_reinstall_says_when_there_is_nothing_to_remove(self):
        self.sw_status = None
        j = self.wait_job(self.reinstall())
        self.assertEqual(j["state"], "done")
        self.assertIn("nothing to remove", j["steps"][0])
        self.assertFalse(self.posts("/uninstall"))

    def test_nothing_starts_while_fleet_has_one_waiting_or_without_an_uninstall_script(self):
        for status, say in (("pending_install", "an install of VPN Client waiting"), ("pending_uninstall", "a removal of VPN Client waiting")):
            self.sw_status = status
            self.assertIn(say, self.wait_job(self.reinstall())["lines"][0][1])
            self.settle()
        self.sw_status = "installed"
        self.fake.routes[self.SW] = (200, {"software": [self.package(software_package={"has_uninstall_script": False})]})
        self.assertIn("no uninstall script", self.wait_job(self.reinstall())["lines"][0][1])
        self.assertFalse(self.changed())

    def test_an_old_result_is_not_the_answer(self):
        def nothing(fake):
            return 202, {}
        self.fake.routes[("POST", H + "/7/software/55/install")] = (nothing, None)
        self.desk.sup["actions"]["vpn-reinstall"]["do"] = "install"
        for status in ("installed", "failed_install"):   # both from the install before this one
            self.sw_status = status
            j = self.wait_job(self.reinstall())
            self.assertEqual(j["state"], "failed")
            self.assertIn("Still not finished", j["lines"][0][1])
            self.settle()
        self.desk.sup["actions"]["vpn-reinstall"]["do"] = "reinstall"
        self.fake.routes[("POST", H + "/7/software/55/uninstall")] = (nothing, None)
        self.sw_status = None
        self.fake.routes[self.SW] = (lambda f: (200, {"software": [self.package(installed_versions=[{"version": "1"}])]}), None)
        n = len(self.posts("/install"))
        j = self.wait_job(self.reinstall())
        self.assertIn("may be missing from PC-0001", j["lines"][0][1])
        self.assertIn("did not finish", j["lines"][1][1])
        self.assertEqual(len(self.posts("/install")), n)

    def test_fleets_own_second_try_is_waited_for(self):
        seen = []

        def software(fake):
            if self.posts("/install"):
                seen.append(1)
                self.installs, self.sw_status = {1: (2, "failed_install"), 2: (3, "pending_install"), 3: (3, "failed_install")}.get(len(seen), (4, "installed"))
            return 200, {"software": [self.package()]}
        self.fake.routes[self.SW] = (software, None)
        self.assertEqual(self.wait_job(self.reinstall())["state"], "done")

    def test_failed_install_after_a_removal_says_the_app_is_gone(self):
        def install(fake):
            self.sw_status, self.installs = "failed_install", self.installs + 1
            return 202, {}
        self.fake.routes[("POST", H + "/7/software/55/install")] = (install, None)
        j = self.wait_job(self.reinstall())
        self.assertEqual([x[1].split(" ")[2] for x in j["lines"][:2]], ["was", "failed"])
        self.assertEqual(j["state"], "failed")

    def test_token_refused_during_the_removal_says_what_may_be_missing(self):
        good = self.fake.routes[self.SW][0]
        self.fake.routes[self.SW] = (lambda f: (401, {}) if self.posts("/uninstall") else good(f), None)
        j = self.wait_job(self.reinstall())
        self.assertIn("may be missing from PC-0001", j["lines"][0][1])
        self.assertIn("401", j["lines"][1][1])

    def test_failed_removal_leaves_the_app_and_says_so(self):
        def uninstall(fake):
            self.sw_status, self.removals = "failed_uninstall", 1
            return 202, {}
        self.fake.routes[("POST", H + "/7/software/55/uninstall")] = (uninstall, None)
        j = self.wait_job(self.reinstall())
        self.assertIn("Removing VPN Client failed. Nothing was reinstalled", j["lines"][0][1])
        self.assertFalse(self.posts("/install"))

    def test_install_a_policy_asked_for_first_counts(self):
        def install(fake):   # Fleet refuses ours: the policy's own install is already there
            self.sw_status, self.installs = "installed", 2
            return 400, {"message": "Host already has a pending install/uninstall for this installer."}
        self.fake.routes[("POST", H + "/7/software/55/install")] = (install, None)
        self.assertEqual(self.wait_job(self.reinstall())["state"], "done")
        self.assertEqual(len(self.posts("/install")), 1)

    def test_nothing_starts_once_the_desk_is_closing(self):
        ev = self.gate()
        self.reinstall()
        self.assertFalse(self.desk.jobs.close_if_idle())   # a run is going
        ev.set()
        self.settle()
        n = len(self.changed())
        self.assertTrue(self.desk.jobs.close_if_idle())
        s, r = self.call("/api/run", {"host_id": 7, "action": "vpn-reinstall", "confirmed": True})
        self.assertEqual(s, 503)
        self.assertIn("closing", r["error"])
        self.assertEqual(len(self.changed()), n)

    def test_log_that_cannot_be_written_is_said_once(self):
        warned = []
        blocked = Path(self.tmp) / "file"
        blocked.write_text("x")
        self.desk.jobs.log_dir, self.desk.jobs.warn = blocked, warned.append
        s, r = self.call("/api/run", {"host_id": 7, "action": "who"})
        j = self.wait_job(r["job"])
        self.settle()
        self.assertEqual(j["state"], "done")
        self.assertIn("could not be written", j["log_error"])
        self.assertEqual(len(warned), 1)


class GlanceFactsTests(unittest.TestCase):
    """Facts of every PC, in words, and nothing Fleet did not give."""
    NOW = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
    FULL = dict(PC, primary_ip="10.0.0.5", primary_mac="aa:bb", build="26100.1", memory=16 * 2**30, seen_time="2026-11-17T11:59:30Z",
                batteries=[{"cycle_count": 5, "health": "Good"}], software=[{}, {}], uptime=20 * 86400 * 10**9,
                end_users=[{"idp_username": "jdoe@example.com", "idp_full_name": "Jane Doe"}],
                policies=[{"name": n, "response": "fail"} for n in "DCBAE"])

    def view(self, h, text=SUP):
        return words.fill(glance.read(support.load(write(tempfile.mkdtemp(), text)), h, [], 2, self.NOW))

    def about(self, g):
        return {f[0]: f[1] for f in g["extra"][-1]["facts"]}

    def test_about_shows_what_fleet_has(self):
        g = self.view(self.FULL)
        a = self.about(g)
        self.assertEqual((a["IP address"], a["MAC address"], a["Build"], a["Memory"], a["Battery health"], a["Apps installed"]),
                         ("10.0.0.5", "aa:bb", "26100.1", "16 GB", "Good", "2"))
        self.assertEqual(a["Failing policies"], "A, B, C and 2 more")
        self.assertEqual(a["Last seen"], "just now")
        self.assertEqual(g["host"]["full_name"], "Jane Doe")

    def test_missing_values_are_said_plainly(self):
        g = self.view({"id": 7, "display_name": "PC-0001", "status": "offline", "seen_time": "2000-01-01T00:00:00Z"})
        a = self.about(g)
        self.assertEqual({a[k] for k in ("Serial number", "Model", "IP address", "Memory", "Build")}, {"not reported to Fleet"})
        self.assertNotIn("Battery health", a)
        self.assertNotIn("Apps installed", a)
        self.assertEqual([(x["k"], x["v"]) for x in g["line"]], [("online", "Offline, last seen never"), ("model", "Model not reported"), ("uptime", "No uptime from Fleet yet")])

    def test_device_line(self):
        g = self.view(self.FULL, SUP + "\n")
        up = g["line"][-1]
        self.assertEqual((up["v"], up["note"], up["s"]), ("Up 20 days", "", "ok"))   # no uptime area, so no limit to name
        g = self.view(self.FULL, SUP.replace("actions:\n", "  - {id: uptime, name: Uptime, icon: clock, builtin: uptime}\nactions:\n", 1))
        up = g["line"][-1]
        self.assertEqual((up["s"], up["note"][:11], round(up["ring"], 2)), ("warn", "restart due", 0.67))

    def test_the_fact_behind_a_problem_is_marked(self):
        g = self.view(self.FULL)
        net, disk = g["areas"][1], g["areas"][2]
        self.assertEqual(net["facts"][0], ["VPN tunnel is down", "Found", {"s": "bad"}])
        self.assertEqual(disk["facts"][0][2], {"s": "bad"})
        self.assertEqual(len(disk["facts"][1]), 2)

    LADDER = SUP.replace("    ok: Connected\n", """    ok: Connected
    healthy: VPN - Healthy
    problems:
      - {label: VPN - Not installed, check: Installed, say: VPN is not installed}
      - {label: VPN - Not running, check: Running, say: VPN is not running}
      - {label: VPN - No user, check: Someone is signed in, say: Nobody is signed in, level: info}
      - {label: VPN - Tunnel down, check: Tunnel up, say: VPN tunnel is down}
  - id: old
    name: Old
""", 1)

    def ladder(self, *labels):
        a = self.view(dict(self.FULL, labels=[{"name": n} for n in labels]), self.LADDER)
        return a["areas"][1], [(f[1], f[2]["s"]) for f in a["areas"][1]["facts"]], [i["area"] for i in a["issues"]]

    def test_named_checks_read_as_yes_and_no(self):
        yes, dunno = ("Yes", "ok"), ("Not checked", "none")
        net, facts, issues = self.ladder("VPN - Healthy")
        self.assertEqual((net["s"], net["val"], net["ln"], facts), ("ok", "Connected", "All 4 checks passed", [yes] * 4))
        self.assertEqual([f[0] for f in net["facts"]], ["Installed", "Running", "Someone is signed in", "Tunnel up"])
        net, facts, issues = self.ladder("VPN - Not running")
        self.assertEqual((net["s"], facts), ("bad", [yes, ("No", "bad"), dunno, dunno]))   # not reached is never a Yes
        self.assertIn("network", issues)

    def test_no_problem_is_not_the_same_as_healthy(self):
        net, facts, issues = self.ladder()   # a device the labels never ran on
        self.assertEqual((net["s"], net["val"], facts), ("none", "Not confirmed", [("Not checked", "none")] * 4))
        self.assertNotIn("network", issues)
        net, facts, issues = self.ladder("VPN - No user")
        self.assertEqual((net["s"], net["val"], facts[2:]), ("none", "Nobody is signed in", [("No", "none"), ("Not checked", "none")]))
        self.assertNotIn("network", issues)

    def test_about_marks_failing_policies(self):
        def about(**k):
            p = self.view(dict(self.FULL, **k))["extra"][-1]
            return p["s"], next(f[1:] for f in p["facts"] if f[0] == "Failing policies")
        self.assertEqual(about(), ("warn", ["A, B, C and 2 more", {"s": "warn"}]))
        self.assertEqual(about(policies=[{"name": "A", "response": "pass"}]), ("ok", ["none", {"s": "ok"}]))
        self.assertEqual(about(policies=[{"name": "A", "response": ""}])[0], "none")
        self.assertEqual(about(policies=None), ("none", ["not reported to Fleet", {"s": "none"}]))

    GROUPS = SUP + 'policy_groups:\n  Security: ["Security - *"]\n  Apps: {match: ["App - *"], count: false}\n'

    def test_policy_groups(self):
        def about(text, **answers):
            p = self.view(dict(self.FULL, policies=[{"name": n.replace("_", " - "), "response": r} for n, r in answers.items()]), text)["extra"][-1]
            return p["s"], p["policies"]["failing"], [(g["name"], g["count"], g["total"], g["fail"]) for g in p["policies"]["groups"]]
        self.assertEqual(about(self.GROUPS, Security_A="fail", App_B="fail", C="fail", Security_D="pass"),
                         ("warn", 3, [("Security", True, 2, ["Security - A"]), ("Apps", False, 1, ["App - B"]), ("Other", False, 1, ["C"])]))
        self.assertEqual(about(self.GROUPS, Security_A="pass", App_B="fail", C="fail")[0], "ok")   # shown, not counted
        self.assertEqual(about(SUP, C="fail"), ("warn", 1, [("Policies", True, 1, ["C"])]))   # no groups: every one counts
        self.assertEqual(self.about(self.view(dict(self.FULL, policies=[{"name": n, "response": "fail"} for n in ("App - B", "Security - Z")]), self.GROUPS))["Failing policies"], "Security - Z, App - B")
        self.assertIsNone(self.view(dict(self.FULL, policies=None))["extra"][-1]["policies"])

    def test_hints_need_every_area(self):
        text = SUP + 'hints:\n  - {areas: [network, disk], say: "Start with the tunnel."}\n'
        low = dict(self.FULL, percent_disk_space_available=5)
        self.assertEqual(self.view(low, text)["hints"], ["Start with the tunnel."])
        self.assertEqual(self.view(dict(low, labels=[]), text)["hints"], [])

    def test_group_and_hint_mistakes(self):
        for more in ("policy_groups: [a]\n", "policy_groups:\n  A: {match: [1]}\n", "policy_groups:\n  A: {match: [x], counts: false}\n",
                     "hints:\n  - {areas: [nope], say: x}\n", "hints:\n  - {areas: [disk]}\n"):
            with self.assertRaises(support.SupportError, msg=more):
                self.view(self.FULL, SUP + more)

    def test_numbers_for_a_picture(self):
        g = self.view(self.FULL, SUP.replace("actions:\n", "  - {id: uptime, name: Uptime, icon: clock, builtin: uptime}\nactions:\n", 1))
        num = {a["id"]: a["num"] for a in g["areas"]}
        self.assertEqual((num["disk"]["kind"], num["disk"]["warn"], num["disk"]["bad"]), ("disk", 20, 10))
        self.assertEqual((int(num["uptime"]["days"]), num["uptime"]["warn"], num["uptime"]["bad"], num["network"]), (20, 14, 30, None))
        old = self.view(dict(self.FULL, uptime=31 * 86400 * 10**9), SUP.replace("actions:\n", "  - {id: uptime, name: Uptime, icon: clock, builtin: uptime}\nactions:\n", 1))
        self.assertEqual(old["line"][-1]["s"], "bad")

    def test_nothing_is_fine_before_the_first_details(self):
        g = self.view(dict(self.FULL, detail_updated_at="2000-01-01T00:00:00Z", labels=[], status="online"))
        self.assertFalse(g["host"]["confirmed"])
        self.assertEqual({p["s"] for p in g["areas"] + g["extra"]}, {"none"})
        self.assertEqual((g["issues"], g["line"][0]["s"], g["line"][0]["v"]), ([], "none", "Not confirmed"))

    def test_healthy_and_level_mistakes(self):
        for a, b in (("healthy: VPN - Healthy", "healthy: [a]"), ("level: info", "level: fine"), ("    builtin: user\n", "    builtin: user\n    healthy: X\n")):
            self.assertIn(a, self.LADDER)
            with self.assertRaises(support.SupportError, msg=b):
                self.view(self.FULL, self.LADDER.replace(a, b, 1))

    def test_person_part_only_when_no_area_shows_the_user(self):
        self.assertEqual([p["id"] for p in self.view(self.FULL)["extra"]], ["about"])
        g = self.view(self.FULL, SUP.replace("    builtin: user\n", "    ok: Fine\n").replace("icon: user\n    ok: Fine", "icon: user\n    builtin: encryption"))
        self.assertEqual([p["id"] for p in g["extra"]], ["person", "about"])

    def test_every_action_has_a_place(self):
        g = self.view(self.FULL)
        shown = {i for p in g["areas"] + g["extra"] for i in p["checks"] + p["fixes"] + p["more_fixes"]}
        self.assertEqual(shown, set(g["actions"]))

    def test_aliases(self):
        g = self.view(self.FULL, SUP.replace("    name: Network\n", "    name: Network\n    aliases: [wifi, tunnel]\n")
                      .replace("    title: Repair VPN\n", "    title: Repair VPN\n    aliases: [unstick]\n"))
        self.assertEqual(g["areas"][1]["aliases"], ["wifi", "tunnel"])
        self.assertEqual(g["actions"]["vpn-repair"]["aliases"], ["unstick"])
        for bad in ("aliases: [1]", "aliases: {wifi: yes}"):
            with self.assertRaises(support.SupportError, msg=bad):
                self.view(self.FULL, SUP.replace("    name: Network\n", "    name: Network\n    %s\n" % bad))

    def test_words_are_complete(self):
        src = Path(glance.__file__).read_text(encoding="utf-8")
        used = set(re.findall(r'\bT\("([^"%]+)"', src))
        used = {u for u in used if u[-1] != "."}
        self.assertFalse(used - set(words.EVERYDAY))
        with self.assertRaises(KeyError):
            words.fill(glance.T("no.such.code"))
        self.assertEqual([words.fill(glance.T("uptime.days", n=n)) for n in (1, 2)], ["Up 1 day", "Up 2 days"])


def team_page(folder, routes='ROUTES = [Route("GET", r"/api/ours/([0-9]+)", lambda desk, rq: {"n": int(rq.args[0])})]', **page):
    """A support file with a team page next to it."""
    d = Path(folder) / "page"
    d.mkdir(exist_ok=True)
    for name, text in (("index.html", "<p>ours</p>"), ("a.js", "1"), ("b.js", "2"), ("routes.py", "from deckhand.deskroutes import Route\n" + routes + "\n"),
                       ("page.json", json.dumps(dict({"name": "ours", "index": "index.html", "files": ["a.js"], "routes": "routes.py", "window": [700, 200]}, **page)))):
        (d / name).write_text(text)
    return write(folder, "page: ./page\n" + SUP)


class TeamPageTests(unittest.TestCase):
    def looks(self, *a, **k):
        return desklook.looks(support.load(team_page(tempfile.mkdtemp(), *a, **k)))

    def test_mistakes_stop_the_desk(self):
        ok = 'ROUTES = [Route("GET", "/api/x", print%s)]'
        self.assertEqual(list(self.looks(ok % "")), ["classic", "ours"])
        for bad in ({"name": "classic"}, {"name": "two words"}, {"name": 1}, {"files": ["gone.js"]}, {"files": ["../support.yml"]}, {"files": ["routes.py"]},
                    {"files": "a.js"}, {"index": None}, {"window": [1]}, {"extra": 1}, {"routes": "gone.py"}):
            if bad == {"files": ["routes.py"]}:
                bad["routes"] = "routes.py"
            with self.assertRaises(support.SupportError, msg=bad):
                self.looks(**bad)
        for routes in ("ROUTES = 1", "raise ValueError('x')", ok % ", True", ok.replace("/api/x", "/api/me") % "", "ROUTES = ['x']"):
            with self.assertRaises(support.SupportError, msg=routes):
                self.looks(routes)

    def test_no_folder(self):
        with self.assertRaises(support.SupportError):
            desklook.looks(support.load(write(tempfile.mkdtemp(), "page: ./gone\n" + SUP)))
        self.assertEqual(list(desklook.looks(support.load(write(tempfile.mkdtemp(), SUP)))), ["classic"])


class DelayTests(unittest.TestCase):
    def test_grows_to_the_cap_and_keeps_the_total(self):
        d = list(supportjobs.delays(2, 10, 60))
        self.assertEqual((d[0], max(d)), (2, 10))
        self.assertEqual(d, sorted(d[:-1]) + d[-1:])
        self.assertTrue(50 <= sum(d) <= 70, d)


class IdleTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.idle = serve.Idle(clock=lambda: self.now)

    def run_for(self, secs, step=0.5):
        gone = False
        for _ in range(int(secs / step)):
            self.now += step
            gone = self.idle.gone(90)
        return gone

    def test_waits_for_the_first_ping(self):
        self.assertFalse(self.run_for(500))

    def test_closed_window(self):
        self.idle.ping()
        self.assertFalse(self.run_for(89))
        self.assertTrue(self.run_for(3))

    def test_sleep_is_a_wake_not_a_closed_window(self):
        self.idle.ping()
        self.run_for(10)
        self.now += 8 * 3600                       # the support PC slept
        self.assertFalse(self.idle.gone(90))
        self.assertFalse(self.run_for(60))
        self.idle.ping()                           # the page is back
        self.assertFalse(self.run_for(80))

    def test_closed_during_sleep_still_stops(self):
        self.idle.ping()
        self.run_for(10)
        self.now += 8 * 3600
        self.assertTrue(self.run_for(95))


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

    @needs_powershell
    def test_check_warns_about_scripts_and_roles(self):
        tmp = tempfile.mkdtemp()
        sup = SUP.replace("    script: Repair-Vpn.ps1\n    who: engineer", "    script: Repair-Vpn.ps1\n    who: help-desk")
        repo = Path(tmp) / "repo" / "scripts"
        repo.mkdir(parents=True)
        for text, want in ((None, "was not checked"), ("# x\nRestart-Computer\n", "will ask first"), ("# read-only\nGet-Date\n", "")):
            if text:
                (repo / "Get-Triage.ps1").write_text(text)
            warn = dict(support.warnings(support.load(write(tmp, sup)), repo.parent))
            self.assertIn("Fleet refuses", warn["Repair VPN"])
            self.assertIn(want, warn.get("Device triage", ""))
            self.assertEqual("Device triage" in warn, bool(want))
        code, out, err = self.run_cli("--check", support_file=write(tmp, sup))
        self.assertEqual(code, 0)
        self.assertIn("Repair VPN is on the Help Desk list", err)

    def test_look(self):
        cfg = config.load(env={"DECKHAND_CONFIG": "/nonexistent/none.json", "DECKHAND_FLEET_URL": "https://fleet.example.com"})
        self.assertEqual(cfg.serve_look, "classic")
        tmp = tempfile.mkdtemp()
        code, _, err = self.run_cli("--check", "--look", "ours", support_file=team_page(tmp))
        self.assertEqual(code, 0, err)
        code, _, err = self.run_cli("--check", "--look", "ours", support_file=write(tempfile.mkdtemp(), SUP))   # no team page: said, never classic instead
        self.assertEqual(code, 2)
        self.assertIn("no page called ours", err)

    def test_ctrl_c_question(self):
        from deckhand.commands import desk
        runs = [{"title": "Reinstall VPN", "host": "PC-0001", "changes": True}]
        for tty, reply, want in ((False, None, "wait"), (True, True, "stop"), (True, False, "stay"), (True, KeyboardInterrupt, "stay")):
            me = mock.Mock()
            me.ui.confirm.side_effect = [reply]
            with mock.patch.object(desk, "is_terminal", return_value=tty):
                self.assertEqual(desk.DeskCommands._ask_stop(me, runs), want)
            self.assertIn("Reinstall VPN on PC-0001", me.ui.warn.call_args[0][0])

    def live(self, sup=SUP, **gone):
        """serve --check --live against a Fleet with two fleets; gone: what it lacks."""
        V = "/api/v1/fleet"
        s = lambda *names: (200, {"scripts": [{"id": n, "name": x} for n, x in enumerate(names, 1)]})
        pk = lambda *names: (200, {"software_titles": [{"id": n, "name": x} for n, x in enumerate(names, 1)]})
        routes = {
            ("GET", V + "/fleets?per_page=500"): (200, {"fleets": [{"id": 3, "name": "Desktops"}, {"id": 4, "name": "Laptops"}]}),
            ("GET", V + "/reports?per_page=1000"): (200, {"reports": [{"id": 1, "name": "Support - Users"}]}),
            ("GET", V + "/labels"): (200, {"labels": [{"id": 1, "name": "VPN - Tunnel down"}]})}
        for t in (3, 4):
            routes[("GET", V + "/reports?per_page=1000&fleet_id=%d" % t)] = (200, {"reports": []})
            routes[("GET", V + "/scripts?fleet_id=%d&per_page=500" % t)] = s("Get-Triage.ps1", "Repair-Vpn.ps1")
            routes[("GET", V + "/software/titles?fleet_id=%d&available_for_install=true&per_page=1000" % t)] = pk("VPN Client")
        fake = FakeFleet(routes)
        self.addCleanup(fake.close)
        for path, names in gone.get("scripts", {}).items():
            fake.routes[("GET", V + "/scripts?fleet_id=%d&per_page=500" % path)] = names if isinstance(names, tuple) else s(*names)
        for path, names in gone.get("packages", {}).items():
            fake.routes[("GET", V + "/software/titles?fleet_id=%d&available_for_install=true&per_page=1000" % path)] = pk(*names)
        with mock.patch.dict(os.environ, {"X": "1"}):
            real = dict(os.environ)
            os.environ["FLEET_API_TOKEN"] = "tok"
            out, err = io.StringIO(), io.StringIO()
            env = {k: v for k, v in real.items() if not k.startswith("DECKHAND_")}
            env.update({"DECKHAND_SUPPORT_FILE": str(write(tempfile.mkdtemp(), sup)), "DECKHAND_CONFIG": "/nonexistent/none.json", "NO_COLOR": "1",
                        "DECKHAND_FLEET_URL": fake.url, "FLEET_API_TOKEN": "tok"})
            with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(["serve", "--check", "--live"])
        self.assertEqual([r for r in fake.requests if r[0] != "GET"], [])   # reads only
        return code, err.getvalue()

    def test_live_all_there(self):
        code, err = self.live()
        self.assertEqual(code, 0, err)
        self.assertIn("Every name in it is in Fleet (2 fleets looked at)", err)

    def test_live_missing_everywhere_fails_and_in_one_fleet_warns(self):
        code, err = self.live(scripts={3: ["Get-Triage.ps1"], 4: ["get-triage.ps1"]})
        self.assertEqual(code, 1)
        self.assertIn("Repair VPN: script Repair-Vpn.ps1 is in no fleet", err)
        self.assertIn("Device triage: script Get-Triage.ps1 is not in: Laptops", err)
        code, err = self.live(scripts={4: ["Get-Triage.ps1"]})
        self.assertEqual(code, 0, err)
        self.assertIn("see the gaps above", err)

    def test_live_fleet_with_nothing_is_one_line(self):
        code, err = self.live(sup=SUP.replace('report: "Support - Users"', "script: Get-Triage.ps1"), scripts={4: []}, packages={4: []})
        self.assertEqual(code, 0, err)
        self.assertEqual(err.count("Laptops"), 1)
        self.assertIn("Laptops has none of these items", err)

    def test_live_packages_and_labels(self):
        self.assertIn("VPN Client is in no fleet", self.live(packages={3: ["VPN Client Pro"], 4: ["VPN Client Lite"]})[1])
        self.assertIn("close are: VPN Client Lite, VPN Client Pro", self.live(packages={3: ["VPN Client Pro"], 4: ["VPN Client Lite"]})[1])
        code, err = self.live(packages={3: ["VPN Client", "vpn client"]})
        self.assertEqual(code, 1)
        self.assertIn("2 packages have this name in Desktops", err)
        code, err = self.live(sup=SUP.replace("VPN - Tunnel down", "VPN - tunnel down"))
        self.assertEqual(code, 1)
        self.assertIn("label VPN - tunnel down does not exist", err)

    def test_live_unreadable_list_is_an_error_not_missing(self):
        code, err = self.live(scripts={4: (403, {"message": "forbidden"})})
        self.assertEqual(code, 1)
        self.assertNotIn("is in no fleet", err)
        self.assertNotIn("is not in:", err)

    def test_live_needs_check(self):
        self.assertEqual(self.run_cli("--live", support_file="x")[0], 2)

    def test_missing_file(self):
        code, out, err = self.run_cli("--check", support_file=Path(tempfile.mkdtemp()) / "nope.yml")
        self.assertEqual(code, 1)
        self.assertIn("No support file", err)


if __name__ == "__main__":
    unittest.main()
