"""The support desk as an installed app: the browser is fakeappbrowser.py, so nothing opens."""
import contextlib
import io
import json
import os
import socket
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from deckhand import appwindow, cli, desklook, serve, support
from test_serve import ServerTests, team_page

FAKE = Path(__file__).resolve().parent / "fakeappbrowser.py"
MANIFEST = {"name": "Ours", "id": "/", "start_url": "/", "scope": "/", "icons": [{"src": "/i.png"}]}


def app_page(manifest=None, **page):
    d = tempfile.mkdtemp()
    p = Path(d) / "page"
    p.mkdir(exist_ok=True)
    (p / "app.json").write_text(json.dumps(MANIFEST if manifest is None else manifest))
    (p / "i.png").write_bytes(b"\x89PNG")
    return team_page(d, **dict({"files": ["a.js", "app.json", "i.png"], "manifest": "app.json"}, **page))


class Fake(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log, self.shut = self.tmp / "log", self.tmp / "shut"
        self.mode("ok")
        real = appwindow._start
        p = mock.patch.object(appwindow, "_start", lambda cmd: real([sys.executable, str(FAKE)] + cmd[1:]))
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(appwindow, "program", lambda b: "browser")
        p.start()
        self.addCleanup(p.stop)

    def mode(self, m):
        p = mock.patch.dict(os.environ, {"FAKE_BROWSER": m, "FAKE_LOG": str(self.log), "FAKE_SHUT": str(self.shut)})
        p.start()
        self.addCleanup(p.stop)

    def calls(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()]


class WindowTests(Fake):
    BASE = "http://127.0.0.1:8731/"

    def open(self):
        w = appwindow.open_window(self.BASE, self.BASE + "#t=secret", "Microsoft Edge", self.tmp / "p", (680, 100))
        self.addCleanup(w.close)
        return w

    def test_installs_then_opens_the_link(self):
        w = self.open()
        argv, *calls = self.calls()
        self.assertEqual([c["method"] for c in calls[:3]], ["PWA.install", "PWA.changeAppUserSettings", "PWA.launch"])
        self.assertEqual((calls[1]["params"]["displayMode"], calls[2]["params"]["url"]), ("standalone", self.BASE + "#t=secret"))
        self.assertNotIn("secret", json.dumps(argv))      # the ticket is never on the command line
        self.assertFalse([a for a in argv["argv"] if a.startswith("--remote-debugging-port")])
        self.assertIn("--user-data-dir=%s" % (self.tmp / "p"), argv["argv"])
        self.assertIn("--disable-component-update", argv["argv"])
        self.assertIn("--disable-background-networking", argv["argv"])
        self.assertIn("--disable-features=msImplicitSignin", argv["argv"])
        w.close()
        w.close()   # closing twice is safe and releases pipe FDs
        self.assertIsNone(w._in)
        self.assertIsNone(w._out)
        self.assertEqual(w.proc.wait(5), 0)

    def test_the_profile_is_private_and_signed_out(self):
        self.open()
        f = self.tmp / "p" / "Default" / "Preferences"
        self.assertEqual(json.loads(f.read_text())["signin"], {"allowed": False, "allowed_on_next_startup": False})
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE((self.tmp / "p").stat().st_mode), 0o700)
        f.write_text('{"mine": 1}')                       # the browser's own later settings are kept
        self.open()
        self.assertEqual(f.read_text(), '{"mine": 1}')

    def test_says_when_the_window_closes(self):
        seen = []
        with mock.patch.object(appwindow, "LOOK_S", 0.05):
            self.open().watch(self.BASE, lambda: seen.append(1))
            time.sleep(0.3)
            self.assertFalse(seen)
            self.shut.write_text("")
            for _ in range(100):
                if seen:
                    break
                time.sleep(0.05)
        self.assertEqual(seen, [1])

    def test_failures_have_a_reason(self):
        for mode, why in (("refuse", "PWA.install: not allowed here"), ("gone", "the browser closed"), ("deaf", "did not answer")):
            self.mode(mode)
            with mock.patch.object(appwindow, "ANSWER_S", 1 if mode == "deaf" else 10), self.assertRaisesRegex(appwindow.AppWindowError, why):
                self.open()

    def test_only_browsers_that_can(self):
        mock.patch.stopall()
        with self.assertRaisesRegex(appwindow.AppWindowError, "Edge or Chrome can"):
            appwindow.program("Safari")


class PageTests(unittest.TestCase):
    def test_a_manifest_makes_it_an_app(self):
        look = desklook.looks(support.load(app_page()))["ours"]
        self.assertTrue(look.app)
        self.assertIn("manifest-src 'self'", look.csp)
        self.assertIn("img-src data: 'self'", look.csp)
        self.assertFalse(desklook.CLASSIC.app)
        self.assertNotIn("manifest-src", desklook.CLASSIC.csp)

    def test_mistakes_stop_the_desk(self):
        for page in ({"manifest": "other.json"}, {"files": ["a.js", "app.json"]}):
            with self.assertRaises(support.SupportError, msg=page):
                desklook.looks(support.load(app_page(**page)))
        for change in ({"name": ""}, {"id": "/x"}, {"start_url": "https://example.com/"}, {"icons": []}, {"icons": 3}):
            with self.assertRaises(support.SupportError, msg=change):
                desklook.looks(support.load(app_page(dict(MANIFEST, **change))))


class ServeTests(Fake):
    """`deckhand serve` from start to end with a page that is an app."""

    def setUp(self):
        super().setUp()
        self.t = ServerTests("test_refetch")
        self.t.setUp()
        self.addCleanup(self.t.tearDown)
        with socket.socket() as s:                        # any free port, so a desk that is open here doesn't matter
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.shut.write_text("")                          # the window closes right after it opened

    def serve(self, *args):
        out, err, plain = io.StringIO(), io.StringIO(), []
        env = {k: v for k, v in os.environ.items() if not k.startswith("DECKHAND_")}
        env.update({"DECKHAND_SUPPORT_FILE": str(app_page()), "DECKHAND_CONFIG": "/nonexistent/none.json", "NO_COLOR": "1", "DECKHAND_FLEET_URL": self.t.fake.url,
                    "FLEET_API_TOKEN": "t", "DECKHAND_CACHE_DIR": str(self.tmp / "cache"), "DECKHAND_LOG_DIR": str(self.tmp / "logs")})

        def plain_window(url, browser, size):
            plain.append(url)
            raise KeyboardInterrupt
        real = appwindow.AppWindow.up
        first = []

        def up(w, base):   # there once, then as the fake browser says
            first.append(1)
            return len(first) == 1 or real(w, base)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(appwindow, "PORT", self.port), mock.patch("deckhand.browser.open_app", plain_window), \
                mock.patch.object(appwindow.AppWindow, "up", up), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(["serve", "--look", "ours"] + list(args))
            except KeyboardInterrupt:
                code = 130
        return code, err.getvalue(), plain

    def test_ends_with_its_window(self):
        began = time.monotonic()
        code, err, plain = self.serve()
        self.assertEqual((code, plain), (0, []), err)
        self.assertIn("http://127.0.0.1:%d" % self.port, err)
        self.assertIn("Opened as an app", err)
        self.assertIn("closed with its window", err)
        self.assertLess(time.monotonic() - began, 15)     # not the minute and a half of missing pings
        self.assertEqual(self.calls()[-1]["method"], "Browser.close")

    def test_says_why_and_opens_the_plain_window(self):
        self.mode("refuse")
        code, err, plain = self.serve()
        self.assertIn("Could not open the desk as an app: PWA.install: not allowed here. Opening the plain window.", err)
        self.assertEqual(len(plain), 1)

    def test_a_taken_port_is_said(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", self.port))
            s.listen()
            code, err, plain = self.serve()
        self.assertIn("Port %d is taken" % self.port, err)
        self.assertEqual(len(plain), 1)
        self.assertFalse(self.log.exists())


class IdleClose(unittest.TestCase):
    def test_known_to_be_closed(self):
        i = serve.Idle()
        i.ping()
        i.close()
        self.assertTrue(i.gone(90))
        self.assertFalse(i.gone(0))                       # --keep
        i.ping()                                          # another window is still there
        self.assertFalse(i.gone(90))


if __name__ == "__main__":
    unittest.main()
