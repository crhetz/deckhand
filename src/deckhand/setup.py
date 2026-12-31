"""deckhand login: step-by-step setup.

Required steps: the Fleet URL, then the API token (checked with Fleet before anything is saved).
Then a short summary of where things stand, and one y/N to set up only what is missing:
default fleet, gitops repo, logo, optional tools (git, gh, PowerShell; each install asks first).

A team settings file (--from) supplies suggested answers: Enter accepts them, and settings that
are not asked about (branch_prefix, check_script, ...) are copied in as they are.
Nothing is guessed silently: every value that gets saved is shown, and failures say why.
"""
from __future__ import annotations

import dataclasses
import getpass
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import browser, config, secrets
from . import endpoints as E
from .api import Fleet, FleetError

ASKED = {"fleet_url", "default_fleet", "browser", "repo", "logo"}
LOGO_TYPES = (".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp")


def normalize_url(text: str) -> str:
    """'fleet.example.com/dashboard' -> 'https://fleet.example.com'. Raises ValueError with the reason."""
    s = text.strip()
    if not s:
        raise ValueError("No address given.")
    if "://" not in s:
        s = "https://" + s
    u = urllib.parse.urlsplit(s)
    if not u.netloc or " " in u.netloc:
        raise ValueError("%r is not a web address." % text)
    url = "%s://%s" % (u.scheme.lower(), u.netloc.lower())
    if u.scheme.lower() != "https" and not config._local_http(url):
        raise ValueError("Fleet must be reached over https:// (got %s)." % url)
    return url


def probe(url: str, timeout=15):
    """Asks url whether it is a Fleet server, without a token. Returns (looks_like_fleet, detail)."""
    import ssl
    req = urllib.request.Request(url + E.VERSION, headers={"Accept": "application/json"})
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with opener.open(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        return False, "no answer (%s). Check the address, VPN and proxy." % getattr(e, "reason", e)
    try:
        body = json.loads(raw.decode("utf-8", "replace") or "null")
    except ValueError:
        body = None
    if status in (200, 401) and isinstance(body, dict):
        return True, "Fleet answered"
    return False, "answered with HTTP %d, but not like a Fleet server" % status


class Setup:
    def __init__(self, app, team_file: Path | None = None, read_secret=None, run=None):
        self.app, self.u = app, app.ui
        self.cfg = app.cfg
        self.read_secret = read_secret or (lambda prompt: getpass.getpass(prompt))
        self.run = run or (lambda cmd, **kw: subprocess.run(cmd, **kw).returncode)
        self.path = config.config_path()
        self.team = {}
        self.team_file = team_file
        if team_file:
            self.team = config.read_file(team_file)
            if not self.team:
                raise config.ConfigError("%s has no settings in it (or is not there)." % team_file)
            for k in ("logo", "repo", "fleetctl", "support_file", "questions_file"):  # "./x" in a team file = next to that file
                v = self.team.get(k, "")
                if v.startswith("./") or v.startswith(".\\"):
                    self.team[k] = str(Path(team_file).resolve().parent / v[2:])
        self.saved = {}
        self.tok = None  # the checked token, handed to the Fleet client for the optional part

    # --- helpers ---------------------------------------------------------------------
    def suggest(self, key):
        """The answer Enter accepts: your current setting, else the team file's, else nothing."""
        cur = getattr(self.cfg, key)
        if self.cfg.source.get(key, "default") != "default" and cur:
            return cur
        return self.team.get(key) or (cur if key in ("browser", "repo") else "")

    def save(self, **updates):
        target = config.save(updates, self.path)
        self.saved.update(updates)
        self.cfg = dataclasses.replace(self.cfg, **{k: (os.path.expanduser(v) if k in ("repo", "logo") and v != "none" else v)
                                                    for k, v in updates.items() if k in {f.name for f in dataclasses.fields(self.cfg)}})
        for k in updates:
            env = config.ENV.get(k)
            if env and os.environ.get(env):
                self.u.warn("$%s is set in this shell and wins over the saved %s. Unset it to use the saved one." % (env, k))
        return target

    def step(self, n, total, title):
        self.u._e("")
        self.u.header("%s/%s  %s" % (n, total, title))

    # --- required ----------------------------------------------------------------------
    def fleet_url(self):
        u = self.u
        self.step(1, 2, "Your Fleet server")
        u.dim("  The address you open Fleet at, for example https://yourcompany.cloud.fleetdm.com")
        for _ in range(3):
            text = u.ask("Fleet URL", self.suggest("fleet_url"))
            try:
                url = normalize_url(text)
            except ValueError as e:
                u.error(str(e))
                continue
            ok, detail = self.app.ui.spin("Checking %s" % url, probe, url)
            if ok:
                u.ok("%s: %s." % (url, detail))
                return url
            u.error("%s: %s" % (url, detail))
            if u.confirm("Use this address anyway?"):
                return url
        u.die("No Fleet URL saved.", "Run deckhand login again when you have the address.")

    def token(self, url):
        u = self.u
        self.step(2, 2, "Your Fleet API token")
        if sys.platform not in ("darwin", "win32"):
            tok, src = secrets.load_token()
            if not tok:
                u.die("This system has no Keychain or Credential Manager to save a token in.",
                      "Set FLEET_API_TOKEN in your shell, then run deckhand login again.")
            u.info("Using the token from %s (nothing to save on this system)." % src)
            self.tok = tok
            return self.check_token(url, tok, quiet=False)
        tok_now, src = secrets.load_token()
        if tok_now and url == self.cfg.fleet_url:
            u.info("A token is already saved (%s)." % src)
            if not u.confirm("Replace it?"):
                self.tok = tok_now
                return self.check_token(url, tok_now, quiet=False)
        u.dim("  Get one in Fleet: avatar %s My account %s Get API token" % (u.S["menu"], u.S["menu"]))
        u.dim("  It is saved in %s and never shown." % secrets.store_name())
        for _ in range(3):
            tok = self.read_secret("Paste the token (hidden): ").strip()
            if not tok:
                u.error("No token given.")
                continue
            me = self.check_token(url, tok)
            if me is None:
                continue
            try:
                where = secrets.save_token(tok)
            except secrets.SecretError as e:
                u.die(str(e))
            u.ok("Token saved in %s." % where)
            self.tok = tok
            return me
        u.die("No token saved.", "Get a new token in Fleet (avatar > My account > Get API token), then run deckhand login.")

    def check_token(self, url, tok, quiet=True):
        test = Fleet(dataclasses.replace(self.cfg, fleet_url=url), self.u, token=tok)
        try:
            me = (test.get(E.ME, "Checking the token", label="Checking the token with Fleet") or {}).get("user") or {}
        except FleetError as e:
            self.u.error(str(e), *e.hints)
            if not quiet:
                self.u.die("The saved token does not work with %s." % url, "Run deckhand login again and replace it.")
            return None
        role = me.get("global_role") or ", ".join("%s on %s" % (t.get("role"), t.get("name")) for t in me.get("fleets") or me.get("teams") or []) or "no role"
        self.u.ok("Signed in to Fleet as %s (%s)." % (me.get("name") or me.get("email") or "?", role))
        return me

    # --- optional ------------------------------------------------------------------------
    def default_fleet(self):
        u = self.u
        u._e("")
        u.header("Default fleet")
        u.dim("  Used when a command has no --fleet. Enter skips.")
        try:
            teams = self.app.fleet.list_fleets()
        except FleetError as e:
            u.error(str(e), *e.hints)
            return
        if not teams:
            u.info("Your Fleet user sees no fleets. Skipped.")
            return
        for n, t in enumerate(teams, 1):
            u._e("  %s%2d%s  %-30s %s%s hosts%s" % (u.CYN, n, u.R, t.get("name", "?"), u.D, t.get("host_count", "?"), u.R))
        cur = self.suggest("default_fleet")
        while True:
            a = u.ask("Number or name", cur)
            if not a:
                u.info("No default fleet.")
                return
            hit = teams[int(a) - 1] if a.isdigit() and 1 <= int(a) <= len(teams) else \
                next((t for t in teams if t.get("name", "").lower() == a.lower()), None)
            if hit:
                self.save(default_fleet=hit["name"])
                u.ok("Default fleet: %s" % hit["name"])
                return
            u.error("%s is not in the list." % a)

    def pick_browser(self):
        u = self.u
        u._e("")
        u.header("Browser")
        u.dim("  Every link deckhand opens goes to this browser, never to your default one.")
        cur = self.suggest("browser")
        while True:
            name = u.ask("Browser", cur)
            try:
                browser.find(name)
            except browser.BrowserError as e:
                u.error(str(e))
                if u.confirm("Pick another browser?"):
                    continue
                u.info("Browser left as %s." % self.cfg.browser)
                return
            if name != self.cfg.browser or self.cfg.source.get("browser") == "default":
                self.save(browser=name)
            u.ok("Links open in %s." % name)
            return

    def gitops_repo(self):
        u = self.u
        u._e("")
        u.header("Your gitops repo")
        u.dim("  Only needed for ship, push, preflight and sync (changes to a fleetctl gitops repo).")
        if not u.confirm("Do you work in a fleetctl gitops repo?"):
            return
        path = Path(os.path.expanduser(u.ask("Where is (or should be) your clone", self.suggest("repo"))))
        if (path / ".git").exists():
            self.save(repo=str(path))
            u.ok("Repo: %s" % path)
            return
        if path.exists() and any(path.iterdir()):
            u.error("%s exists but is not a git clone." % path, "Pick an empty or new folder, or your existing clone.")
            return
        u.info("%s is not there yet." % path)
        if not u.confirm("Clone it now?"):
            self.save(repo=str(path))
            u.info("Saved the path. Clone it there later:  git clone <repo URL> %s" % path)
            return
        if not shutil.which("git"):
            u.error("git is not installed, so the repo cannot be cloned yet.", "Install git (offered below), then: git clone <repo URL> %s" % path)
            self.save(repo=str(path))
            return
        url = u.ask("Repo URL (https://github.com/...)")
        if not url:
            u.info("No URL given. Saved the path only.")
            self.save(repo=str(path))
            return
        rc = self.run(["git", "clone", url, str(path)])
        if rc != 0:
            u.error("git clone failed (exit %d, see above). The path is saved; try the clone again later." % rc)
        else:
            u.ok("Cloned into %s" % path)
        self.save(repo=str(path))

    def pick_logo(self):
        u = self.u
        u._e("")
        u.header("Logo for the DEX dashboard")
        cur = self.suggest("logo")
        if cur in ("", "none") and not u.confirm("Show a logo in the deckhand dex page header?"):
            return
        while True:
            a = u.ask("Image file (PNG, JPG, SVG; 'none' for no logo)", "" if cur == "none" else cur)
            if not a or a == "none":
                self.save(logo="none")
                u.info("No logo.")
                return
            p = Path(os.path.expanduser(a))
            if p.is_file() and p.suffix.lower() in LOGO_TYPES:
                self.save(logo=str(p))
                u.ok("Logo: %s" % p)
                return
            u.error("%s is not an image file deckhand can use." % p)
            if not u.confirm("Try another file?"):
                return

    # --- optional tools ---------------------------------------------------------------------
    def tools(self):
        u = self.u
        u._e("")
        u.header("Optional tools")
        mac, win = sys.platform == "darwin", sys.platform == "win32"
        items = [
            ("git", "ship, push and sync use it to work in your gitops repo",
             ["brew", "install", "git"] if mac else ["winget", "install", "--id", "Git.Git", "-e"] if win else None),
            ("gh", "GitHub's command: ship and push open the draft PR with it (without it they open GitHub's page)",
             ["brew", "install", "gh"] if mac else ["winget", "install", "--id", "GitHub.cli", "-e"] if win else None),
        ]
        if not win:
            items.append(("pwsh", "PowerShell: pre-flight lints your .ps1 scripts with it",
                          ["brew", "install", "--cask", "powershell"] if mac else None))
        for exe, why, cmd in items:
            if shutil.which(exe):
                u.check("ok", exe, "installed")
                if exe == "gh":
                    self.gh_login()
                continue
            u.check("skip", exe, "not installed: " + why)
            if not cmd:
                continue
            if mac and not shutil.which("brew"):
                u.hint("Homebrew is needed to install it: https://brew.sh  then: %s" % " ".join(cmd))
                continue
            if win and not shutil.which("winget"):
                u.hint("winget (App Installer from the Microsoft Store) is needed, then: %s" % " ".join(cmd))
                continue
            if not u.confirm("Install %s now (%s)?" % (exe, " ".join(cmd))):
                continue
            rc = self.run(cmd)
            if rc == 0:
                u.ok("%s installed. Open a new terminal if it is not found yet." % exe)
            else:
                u.error("Installing %s failed (exit %d, see above)." % (exe, rc))

    def gh_login(self):
        u = self.u
        if self.run(["gh", "auth", "status"], capture_output=True) == 0:
            u.check("ok", "gh sign-in", "signed in to GitHub")
            return
        u.check("skip", "gh sign-in", "not signed in to GitHub")
        if not u.confirm("Sign in to GitHub now (opens %s)?" % self.cfg.browser):
            return
        env = dict(os.environ)
        try:
            env["GH_BROWSER"] = " ".join('"%s"' % p if " " in p else p for p in browser.find(self.cfg.browser))
        except browser.BrowserError as e:
            u.warn("%s; gh will show the sign-in link instead." % e)
            env["GH_BROWSER"] = "echo"
        rc = self.run(["gh", "auth", "login", "--web", "--git-protocol", "https", "--hostname", "github.com"], env=env)
        if rc == 0:
            u.ok("Signed in to GitHub.")
        else:
            u.error("gh sign-in did not finish (exit %d)." % rc)

    def team_items(self):
        """What a team settings file brings, in words, for the 'edition loaded' moment."""
        t, out = self.team, []
        labels = [("fleet_url", "Fleet server %s"), ("default_fleet", "Default fleet %s"), ("browser", "Links open in %s"),
                  ("repo", "Gitops repo at %s"), ("branch_prefix", "Branches start with %s"),
                  ("check_script", "Repo checks: %s"), ("lint_script", "PowerShell lint: %s"),
                  ("pr_label", "ship asks before adding the PR label %s")]
        for k, text in labels:
            if t.get(k):
                out.append(text % t[k])
        if t.get("logo") and t["logo"] != "none":
            out.append("Logo on the DEX dashboard")
        if t.get("support_file"):
            out.append("Support desk list (deckhand serve)")
        if t.get("questions_file"):
            out.append("Saved questions (deckhand ask)")
        return out

    # --- the whole thing -----------------------------------------------------------------------
    def main(self, token_only=False):
        u = self.u
        u._e("%s==>%s %sdeckhand setup%s%s" % (u.BLU + u.B, u.R, u.B, u.R, u.edition(self.cfg.team_name, self.cfg.team_color)))
        u.dim("  Settings file: %s%s" % (self.path, "  (links to %s)" % self.path.resolve() if self.path.is_symlink() else ""))
        if self.team_file:
            u.dim("  Suggested answers from: %s" % self.team_file)
            if self.team.get("team_name"):
                u._e("")
                u.reveal("%s edition loaded" % self.team["team_name"], self.team_items(), self.team.get("team_color", ""))
        if token_only:
            if not self.cfg.fleet_url:
                u.die("No Fleet URL is set yet.", "Run deckhand login (without --token-only) to set it up.")
            self.token(self.cfg.fleet_url)
            return 0
        url = self.fleet_url()
        self.token(url)
        extra = {k: v for k, v in self.team.items() if k not in ASKED and v != getattr(self.cfg, k, None)}
        if url != self.cfg.fleet_url or self.cfg.source.get("fleet_url") == "default":
            self.save(fleet_url=url)
        else:
            self.cfg = dataclasses.replace(self.cfg, fleet_url=url)
        if extra:  # shown above as "<name> edition loaded"
            self.save(**extra)
        self.app.cfg = self.cfg
        self.app.fleet = Fleet(self.cfg, u, token=self.tok)
        # A team file's answers were shown as loaded, so they count, unless you set your own.
        keep = {k: self.team[k] for k in ("default_fleet", "browser", "repo", "logo")
                if self.team.get(k) and self.cfg.source.get(k, "default") == "default"}
        if keep:
            self.save(**keep)
        u.ok("Saved to %s. deckhand is ready to use." % self.path)
        todo = self.summary()
        if todo:
            q = "Set up %s now?" % ", ".join(name for name, _ in todo)
        else:  # everything is set: offer every step, with your answers as the defaults
            q = "Change any of these now?"
            todo = [("", f) for f in (self.default_fleet, self.pick_browser, self.gitops_repo, self.pick_logo, self.tools)]
        if u.confirm(q):
            for _, step in todo:
                step()
            u._e("")
            u.ok("Setup done.")
        else:
            u.info("Skipped. Run deckhand login again any time.")
        u.hint("Try:  deckhand doctor  %s  deckhand hosts  %s  deckhand dex" % (u.S["sep"], u.S["sep"]))
        return 0

    def summary(self):
        """Where things stand, one line each, and the steps still worth doing (name, step)."""
        u, c = self.u, self.cfg
        todo = []
        u._e("")
        u.check("ok", "Fleet", c.fleet_url)
        if c.default_fleet:
            u.check("ok", "Default fleet", c.default_fleet)
        else:
            u.check("skip", "Default fleet", "not set (commands then need --fleet)")
            todo.append(("default fleet", self.default_fleet))
        try:
            browser.find(c.browser)
            u.check("ok", "Browser", c.browser)
        except browser.BrowserError as e:
            u.check("warn", "Browser", str(e))
            todo.append(("browser", self.pick_browser))
        if c.source.get("repo", "default") != "default" or (Path(c.repo) / ".git").exists():
            u.check("ok", "Gitops repo", c.repo)
        else:
            u.check("skip", "Gitops repo", "not set (only for ship, push, preflight, sync)")
            todo.append(("gitops repo", self.gitops_repo))
        if c.logo and c.logo != "none":
            u.check("ok", "DEX logo", Path(c.logo).name)
        else:
            u.check("skip", "DEX logo", "none")
            todo.append(("logo", self.pick_logo))
        names = ["git", "gh"] + ([] if sys.platform == "win32" else ["pwsh"])
        missing = [x for x in names if not shutil.which(x)]
        signed_out = "gh" not in missing and self.run(["gh", "auth", "status"], capture_output=True) != 0
        state = ["%s %s" % (x, u.S["skip"] if x in missing else u.S["ok"]) for x in names]
        if missing or signed_out:
            u.check("skip", "Tools", "  ".join(state) + ("  (gh not signed in)" if signed_out else ""))
            todo.append(("tools", self.tools))
        else:
            u.check("ok", "Tools", "  ".join(state))
        u._e("")
        return todo
