"""The gitops-repo side of deckhand (your fleetctl gitops repo, the "repo" setting): ship, push, preflight, sync (macOS and Windows).

One flow, no scripts to copy and no words to type:

  deckhand ship                 pick a ready staging folder from a numbered list
  deckhand ship teams           or name it (any part of the folder name)
  deckhand push "Title"         the changes already in your clone (after a fix)

ship: fresh main -> apply the staging folder -> pre-flight -> one card with the diff ->
[y/N] -> branch, commit, push, draft PR (gh, or GitHub's page in your browser) -> back on
main, and it lists what else is ready. Never pushes to main, never force-pushes, never
merges. A failed step leaves the clone clean: the applied changes go to `git stash`, never
deleted. Each run is logged to <log_dir>/ship-<time>.log.

A staging folder is either
  ship.json + files/   files/ mirrors the repo (files/platforms/windows/x.ps1 lands at
                       platforms/windows/x.ps1). ship.json: {"title": "...", "body": "...",
                       "delete": [repo paths], "must_not_exist": [repo paths],
                       "run": [["python", "ci/check.py", ...]]}  ("python" = this Python)
  apply.sh             older folders: run with bash (Git Bash on Windows); title from its
                       `<something>push.sh "..."` line.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

from . import browser, secrets, tidy
from .api import FleetError
from .ui import Abort, is_terminal

PLACEHOLDER = "deckhand-dry-run-placeholder"
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
TITLE_IN_APPLY = re.compile(r'[\w-]*push\.sh \\?"([^"\\]*)\\?"')


# ============================================================================ logging
class Tee(io.TextIOBase):
    """Writes to the terminal and, without colors, to the run's log file."""

    def __init__(self, stream, log):
        self.stream, self.log = stream, log

    def write(self, s):
        self.stream.write(s)
        self.log.write(ANSI.sub("", s).replace("\r\x1b[K", ""))
        return len(s)

    def flush(self):
        self.stream.flush()
        self.log.flush()

    def isatty(self):
        return self.stream.isatty()

    @property
    def encoding(self):
        return getattr(self.stream, "encoding", "utf-8")


class logged:
    """with logged(app, "ship") as path: everything printed also goes to the log file."""

    def __init__(self, app, prefix):
        self.app, self.prefix = app, prefix

    def __enter__(self):
        d = Path(self.app.cfg.log_dir)
        d.mkdir(parents=True, exist_ok=True)
        self.path = d / ("%s-%s.log" % (self.prefix, datetime.now().strftime("%Y%m%d-%H%M%S")))
        self.fh = open(self.path, "w", encoding="utf-8")
        ui = self.app.ui
        self.saved = (ui.err, sys.stdout)
        ui.err = Tee(ui.err, self.fh)
        sys.stdout = Tee(sys.stdout, self.fh)
        return self.path

    def __exit__(self, *exc):
        self.app.ui.err, sys.stdout = self.saved
        self.fh.close()
        return False


# ============================================================================ git
class Git:
    def __init__(self, repo, ui):
        self.repo, self.ui = Path(repo), ui
        self.auth = []  # extra -c options for GitHub device sign-in
        self.env = dict(os.environ, GIT_PAGER="cat", PAGER="cat")

    def __call__(self, *args, check=True, quiet=False):
        """Runs git and returns stdout. check=True stops with git's own message on failure."""
        cmd = ["git", "-C", str(self.repo), *self.auth, *args]
        self.ui.debug(" ".join(cmd))
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, env=self.env)
        except FileNotFoundError:
            self.ui.die("git is not installed.", "macOS: xcode-select --install   Windows: winget install Git.Git")
        if check and p.returncode:
            raise GitError(args, (p.stderr or p.stdout).strip())
        return p.stdout if check else p

    def live(self, *args):
        """Runs git with the terminal attached (sign-in prompts, progress). Returns the exit code."""
        cmd = ["git", "-C", str(self.repo), *self.auth, *args]
        self.ui.debug(" ".join(cmd))
        self.ui.err.flush()
        return subprocess.call(cmd, env=self.env)

    def dirty(self):
        return [line for line in self("status", "--porcelain").splitlines() if line.strip()]

    def branch(self):
        return self("rev-parse", "--abbrev-ref", "HEAD").strip()

    def base(self):
        self("remote", "set-head", "origin", "--auto", check=False)
        ref = self("symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
        b = ref.stdout.strip().replace("origin/", "", 1) if ref.returncode == 0 else ""
        return b or "main"

    def github_slug(self):
        url = self("remote", "get-url", "origin").strip()
        m = re.search(r"github\.com[:/]+(.+?)(?:\.git)?/?$", url)
        return m.group(1) if m else None

    def ensure_signed_in(self, cfg):
        """Git Credential Manager signs in through the default browser. When no sign-in is saved,
        use GitHub's device code instead, with the page opened in the configured browser."""
        url = self("remote", "get-url", "origin").strip()
        if not url.startswith("https://github.com"):
            return
        env = dict(self.env, GCM_INTERACTIVE="never", GIT_TERMINAL_PROMPT="0")
        p = subprocess.run(["git", "-C", str(self.repo), "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                           capture_output=True, text=True, env=env)
        if p.returncode == 0 and "password=" in p.stdout:
            return
        self.ui.info("GitHub sign-in needed. Opening GitHub's device sign-in page in %s:" % cfg.browser)
        self.ui.info("enter the code git prints below, then approve.")
        try:
            browser.open_url("https://github.com/login/device", cfg.browser)
        except browser.BrowserError as e:
            self.ui.warn("%s. Open it yourself: https://github.com/login/device" % e)
        self.env["GCM_GUI_PROMPT"] = "false"
        self.auth = ["-c", "credential.gitHubAuthModes=device"]


class GitError(Exception):
    def __init__(self, args, msg):
        super().__init__("git %s: %s" % (" ".join(args), msg))


# ============================================================================ staging folders
def staging_root(cfg):
    return Path(os.environ.get("DECKHAND_ROOT", str(Path(cfg.repo).parent)))


def title_of(d: Path):
    m = d / "ship.json"
    if m.is_file():
        try:
            return (json.loads(m.read_text(encoding="utf-8")).get("title") or "").strip()
        except ValueError:
            return ""
    a = d / "apply.sh"
    if a.is_file():
        found = TITLE_IN_APPLY.findall(a.read_text(encoding="utf-8", errors="replace"))
        return found[-1] if found else ""
    return ""


SHIPPED = ".deckhand-shipped.json"  # written into a staging folder once its PR is pushed


def pushed_record(d: Path):
    """The shipped record, also under an older name (any .<name>-shipped.json)."""
    for f in [d / SHIPPED] + sorted(d.glob(".*-shipped.json")):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


def ready_folders(cfg):
    """Staging folders not on main, not replaced and not already pushed as a PR, with their
    title. Newest first."""
    readable, items = tidy.classify_staging(staging_root(cfg), Path(cfg.repo).name)
    out = [dict(it, title=title_of(it["dir"])) for it in items if it["state"] == "active"
           and not pushed_record(it["dir"])
           and ((it["dir"] / "ship.json").is_file() or (it["dir"] / "apply.sh").is_file())]
    return sorted(out, key=lambda it: it["days"])


def load_manifest(d: Path):
    m = d / "ship.json"
    try:
        data = json.loads(m.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ManifestError("%s is not valid JSON: %s" % (m, e)) from e
    if not isinstance(data, dict):
        raise ManifestError("%s must hold a JSON object." % m)
    unknown = sorted(set(data) - {"title", "body", "delete", "must_not_exist", "run"})
    if unknown:
        raise ManifestError("%s has unknown key(s): %s" % (m, ", ".join(unknown)))
    if not isinstance(data.get("title"), str) or not data["title"].strip():
        raise ManifestError("%s needs a \"title\" (the PR title)." % m)
    for k in ("delete", "must_not_exist"):
        if not all(isinstance(x, str) for x in data.get(k) or []):
            raise ManifestError("%s: \"%s\" must be a list of repo paths." % (m, k))
    for r in data.get("run") or []:
        if not (isinstance(r, list) and r and all(isinstance(x, str) for x in r)):
            raise ManifestError("%s: each \"run\" entry is a command as a list, e.g. [\"python\", \"ci/x.py\"]." % m)
    if not (d / "files").is_dir() and not data.get("delete"):
        raise ManifestError("%s has no files/ folder and nothing to delete: it would change nothing." % d)
    return data


class ManifestError(Exception):
    pass


def inside(repo: Path, rel: str) -> Path:
    """repo/rel, refusing anything outside the clone or inside .git."""
    if os.path.isabs(rel) or rel.replace("\\", "/").split("/")[0] in ("..", ".git"):
        raise ManifestError("Path %r must be relative to the repo and not inside .git." % rel)
    p = (repo / rel).resolve()
    if repo.resolve() not in p.parents:
        raise ManifestError("Path %r points outside the repo." % rel)
    return p


def apply_manifest(ui, repo: Path, d: Path, data):
    for rel in data.get("must_not_exist") or []:
        if inside(repo, rel).exists():
            raise ManifestError("%s is already on main. Rebase this change onto main." % rel)
    files = d / "files"
    n = 0
    if files.is_dir():
        for src in sorted(files.rglob("*")):
            if src.is_file() and src.name != ".DS_Store":
                rel = src.relative_to(files).as_posix()
                dest = inside(repo, rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                n += 1
    ui.info("Copied %d file(s) from %s/files" % (n, d.name))
    for rel in data.get("delete") or []:
        p = inside(repo, rel)
        if not p.exists():
            raise ManifestError("%s is listed under delete but is not in the repo." % rel)
        shutil.rmtree(p) if p.is_dir() else p.unlink()
        ui.info("Deleted %s" % rel)
    for cmd in data.get("run") or []:
        argv = [sys.executable if (i == 0 and c in ("python", "python3")) else c for i, c in enumerate(cmd)]
        ui.info("Running: %s" % " ".join(cmd))
        rc, _ = stream(ui, argv, repo)
        if rc:
            raise ManifestError("%s exited with %d (above)." % (" ".join(cmd), rc))


def find_bash():
    """bash for older apply.sh folders. On Windows that is Git Bash (next to git.exe), never
    WSL's C:\\Windows\\System32\\bash.exe, which would run in a different Linux file system."""
    if sys.platform != "win32":
        return shutil.which("bash")
    git = shutil.which("git")
    if git:
        root = Path(git).resolve().parent.parent  # ...\Git\cmd\git.exe -> ...\Git
        for cand in (root / "bin" / "bash.exe", root / "usr" / "bin" / "bash.exe"):
            if cand.is_file():
                return str(cand)
    return None


def run_apply_sh(app, repo: Path, d: Path):
    bash = find_bash()
    if not bash:
        app.ui.die("%s has an apply.sh, which needs bash." % d.name,
                   "On Windows, install Git for Windows (brings Git Bash): winget install Git.Git",
                   "Or convert the folder to ship.json + files/ (no bash needed).")
    env = dict(os.environ, DECKHAND_REPO=str(repo), DECKHAND_GITOPS_DIR=str(repo))
    rc, _ = stream(app.ui, [bash, str(d / "apply.sh")], repo, env, prefix="  | ")
    return rc


def stream(ui, argv, cwd, env=None, prefix="  "):
    """Runs a command, printing its output as it comes (so it lands in the log too)."""
    ui.err.flush()
    try:
        p = subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return 127, "%s: not found" % argv[0]
    out = []
    for line in p.stdout:
        out.append(line)
        sys.stdout.write(prefix + line)
        sys.stdout.flush()
    return p.wait(), "".join(out)


# ============================================================================ pre-flight
def preflight(app, repo: Path, all_ps=False):
    """Repo checks, the repo's check_script (or PowerShell lint), fleetctl dry-run. Returns True when nothing
    FAILED. A check that cannot run is SKIPPED with what to install, never counted as a pass."""
    u = app.ui
    res = {}
    u.header("Pre-flight 1/3: repo checks")
    from . import repocheck
    res["Repo checks"] = "PASSED" if repocheck.run(str(repo)) == 0 else "FAILED"

    check = repo / app.cfg.check_script if app.cfg.check_script else None
    git = Git(repo, u)
    base = "origin/main" if git("rev-parse", "-q", "--verify", "origin/main", check=False).returncode == 0 else "HEAD"
    if check is not None and not check.is_file():
        u.warn("check_script %s is set but not in the repo; running PowerShell lint instead." % app.cfg.check_script)
    if check is not None and check.is_file():
        u.header("Pre-flight 2/3: %s" % app.cfg.check_script)
        argv = [sys.executable, str(check)] + ([] if all_ps else ["--changed-since", base])
        rc, out = stream(u, argv, repo, prefix="")
        m = re.search(r"^RESULT:.* (\d+) skipped", out, re.M)
        res["repo check / lint"] = "FAILED" if rc else (
            "PASSED, but %s check(s) SKIPPED (see SKIP lines)" % m.group(1) if m and m.group(1) != "0" else "PASSED")
    else:
        u.header("Pre-flight 2/3: PowerShell lint")
        res["repo check / lint"] = ps_lint(app, repo, git, base, all_ps)

    u.header("Pre-flight 3/3: fleetctl gitops --dry-run")
    rc = dry_run(app, repo)
    res["fleetctl dry-run"] = {0: "PASSED", 3: "SKIPPED (no Fleet API token: deckhand login)"}.get(rc, "FAILED")

    u.header("Pre-flight summary")
    for k, v in res.items():
        u.check("fail" if "FAILED" in v else "skip" if v.startswith("SKIPPED") else "warn" if "SKIPPED" in v else "ok", k, v)
    ok = not any("FAILED" in v for v in res.values())
    if not ok:
        u.error("Pre-flight FAILED. Fix the errors above, then run it again.")
    return ok


def ps_lint(app, repo, git, base, all_ps):
    if all_ps:
        files = git("ls-files", "--", "*.ps1").split()
    else:
        changed = git("diff", "--name-only", "--diff-filter=ACMR", base, "--", "*.ps1").splitlines()
        changed += git("ls-files", "--others", "--exclude-standard", "--", "*.ps1").splitlines()
        files = sorted({f for f in changed if (repo / f).is_file()})
    if not files:
        app.ui.info("No changed .ps1 files.")
        return "PASSED (nothing to lint)"
    ps = shutil.which("pwsh") or (shutil.which("powershell") if sys.platform == "win32" else None)
    if not ps:
        app.ui.warn("pwsh is not installed, so %d changed script(s) were NOT linted here." % len(files))
        app.ui.hint("Install: " + ("brew install powershell" if sys.platform == "darwin" else "winget install Microsoft.PowerShell"))
        return "SKIPPED (no pwsh)"
    lint = repo / app.cfg.lint_script if app.cfg.lint_script else None
    if lint is None or not lint.is_file():
        if lint is not None:
            app.ui.warn("lint_script %s is not in the repo; using the bundled lint." % app.cfg.lint_script)
        lint = Path(__file__).resolve().parent / "data" / "ps-lint.ps1"
    rc, _ = stream(app.ui, [ps, "-NoProfile", "-NonInteractive", "-File", str(lint), *files], repo)
    if rc == 0:
        return "PASSED"
    if rc == 3:
        return "PASSED parse/encoding only; PSScriptAnalyzer SKIPPED (pwsh -c 'Install-Module PSScriptAnalyzer -Scope CurrentUser')"
    return "FAILED"


def fleetctl_asset(ver):
    mach = platform.machine().lower()
    if sys.platform == "darwin":
        return "fleetctl_v%s_macos.tar.gz" % ver
    arch = "arm64" if mach in ("arm64", "aarch64") else "amd64"
    if sys.platform == "win32":
        return "fleetctl_v%s_windows_%s.zip" % (ver, arch)
    return "fleetctl_v%s_linux_%s.tar.gz" % (ver, arch)


def fleetctl_path(cfg, ver):
    return Path(cfg.tools_dir) / "bin" / ("fleetctl-%s" % ver) / ("fleetctl.exe" if sys.platform == "win32" else "fleetctl")


def get_fleetctl(app, ver):
    """fleetctl matching the server, downloaded once from Fleet's GitHub release and checked
    against the release's checksums.txt. No fallback to another version.
    The "fleetctl" setting names one to use as-is instead (nothing is downloaded)."""
    if app.cfg.fleetctl:
        own = Path(app.cfg.fleetctl)
        if not own.is_file():
            raise FleetError("The fleetctl setting points at %s, which is not there." % own,
                             "Fix the path, or set \"fleetctl\": \"\" to download the one matching the server.")
        return own
    exe = fleetctl_path(app.cfg, ver)
    if exe.is_file():
        return exe
    base = "https://github.com/fleetdm/fleet/releases/download/fleet-v%s/" % ver
    asset = fleetctl_asset(ver)
    app.ui.info("Downloading fleetctl %s (one time): %s" % (ver, asset))

    def fetch(name):
        with urllib.request.urlopen(base + name, timeout=300) as r:
            return r.read()
    try:
        sums = app.ui.spin("Downloading checksums", fetch, "checksums.txt").decode()
        blob = app.ui.spin("Downloading %s" % asset, fetch, asset)
    except OSError as e:
        raise FleetError("Could not download fleetctl %s from %s: %s" % (ver, base, e)) from e
    want = next((line.split()[0] for line in sums.splitlines() if line.split()[1:2] == [asset]), "")
    got = hashlib.sha256(blob).hexdigest()
    if not want or want != got:
        raise FleetError("fleetctl %s checksum mismatch (expected %r, got %r). Not installed." % (ver, want, got))
    exe.parent.mkdir(parents=True, exist_ok=True)
    if asset.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            for n in z.namelist():
                if n.endswith("/" + exe.name):
                    exe.write_bytes(z.read(n))
    else:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as t:
            for m in t.getmembers():
                if m.isfile() and m.name.endswith("/fleetctl"):
                    exe.write_bytes(t.extractfile(m).read())
    if not exe.is_file():
        raise FleetError("%s did not contain %s." % (asset, exe.name))
    exe.chmod(0o755)
    return exe


def dry_run(app, repo: Path):
    """0 passed, 1 failed, 3 skipped (no token). Always --dry-run: this cannot apply anything."""
    u = app.ui
    tok, src = secrets.load_token()
    if not tok:
        u.check("skip", "fleetctl dry-run", "no Fleet API token: run deckhand login")
        return 3
    u.info("Token: %s" % src)
    try:
        ver = (app.fleet.get("/api/v1/fleet/version", "Reading Fleet's version", label="Asking Fleet for its version") or {}).get("version") or ""
        ver = ver.split("+")[0]
        if not re.match(r"^\d+\.\d+\.\d+$", ver):
            raise FleetError("Fleet reports version %r, which has no matching fleetctl release." % ver)
        exe = get_fleetctl(app, ver)
    except FleetError as e:
        u.error(str(e), *e.hints)
        return 1
    if app.cfg.fleetctl:
        u.info("fleetctl from the fleetctl setting: %s (the server is %s; they should match)" % (exe, ver))
    else:
        u.info("fleetctl %s (matches the server)" % ver)
    import yaml
    wf = repo / ".github" / "workflows" / "workflow.yml"
    try:
        names = set()
        for job in ((yaml.safe_load(wf.read_text(encoding="utf-8")) or {}).get("jobs") or {}).values():
            for step in job.get("steps") or []:
                names.update((step.get("env") or {}).keys())
    except (OSError, yaml.YAMLError, AttributeError) as e:
        u.error("Could not read env: from %s: %s" % (wf, e))
        return 1
    env = dict(os.environ, FLEET_URL=app.cfg.fleet_url)
    held = []
    for n in sorted(names - {"FLEET_URL", "FLEET_API_TOKEN"}):
        if not env.get(n):
            env[n] = PLACEHOLDER
            held.append(n)
    env.pop("FLEET_API_TOKEN", None)  # fleetctl gets the token from its private config file
    if held:
        u.info("Placeholders (a dry-run only checks these are set): " + " ".join(held))
    args = ["-f", "default.yml"] + [x for f in sorted((repo / "fleets").glob("*.yml")) for x in ("-f", "fleets/" + f.name)]
    args += ["--delete-other-fleets", "--dry-run"]
    log = Path(app.cfg.log_dir) / ("dryrun-%s.log" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    log.parent.mkdir(parents=True, exist_ok=True)
    conf_dir = tempfile.mkdtemp(prefix="deckhandctl-")
    try:
        conf = os.path.join(conf_dir, "config")
        fd = os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write("contexts:\n  default:\n    address: %s\n    token: %s\n" % (app.cfg.fleet_url, tok))
        u.info("Running: fleetctl gitops %s" % " ".join(args))
        with open(log, "w", encoding="utf-8") as fh:
            rc = u.spin("fleetctl gitops --dry-run", subprocess.call, [str(exe), "gitops", "--config", conf, *args],
                        cwd=str(repo), env=env, stdout=fh, stderr=subprocess.STDOUT)
    finally:
        shutil.rmtree(conf_dir, ignore_errors=True)
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in lines[-(5 if rc == 0 else 25):]:
        u.dim("    " + line)
    if rc == 0:
        u.ok("fleetctl dry-run PASSED  %s(full output: %s)%s" % (u.D, log, u.R))
        return 0
    u.error("fleetctl dry-run FAILED (full output: %s)" % log)
    return 1


# ============================================================================ commands
def _fresh_main(app, git, why):
    u = app.ui
    dirty = git.dirty()
    if dirty:
        u.warn("The clone has uncommitted changes (on %s), not part of %s:" % (git.branch(), why))
        for line in dirty[:30]:
            u._e("     " + line)
        if not u.confirm("Set them aside with git stash (get them back with: git stash pop) and continue?"):
            u.die("Stopped. Nothing changed.", "Commit, push or discard those changes first.")
        git("stash", "push", "--include-untracked", "-q", "-m", "deckhand %s: set aside before %s" % (stamp(), why))
        u.ok("Stashed. Get them back later with: git stash list; git stash pop")
    git.ensure_signed_in(app.cfg)
    if git.live("fetch", "-q", "origin", "--prune"):
        u.die("git fetch failed (above).", "Check your sign-in to github.com and your network.")
    base = git.base()
    git("switch", "-q", base)
    p = git("pull", "-q", "--ff-only", "origin", base, check=False)
    if p.returncode:
        u.die("Local %s has commits that are not on GitHub." % base, "Look at: git --no-pager log origin/%s..%s" % (base, base))
    u.ok(git("log", "-1", "--format=%s is at %%h %%ad %%s" % base, "--date=short").strip())
    return base


def stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _set_aside(app, git, why):
    """Moves the applied changes to git stash, so the clone is clean and nothing is lost."""
    if git.dirty():
        git("stash", "push", "--include-untracked", "-q", "-m", "deckhand %s: %s" % (stamp(), why))
        app.ui.info("The changes are kept in git stash (%s). The clone is clean again." % why)


def pick_folder(app, want):
    u = app.ui
    ready = ready_folders(app.cfg)
    if want:
        p = Path(os.path.expanduser(want))
        if p.is_dir():
            return p.resolve()
        hits = [r for r in ready if want.lower() in r["dir"].name.lower()]
        if not hits:  # pushed before, but not merged yet: allowed when named, after a warning
            _, items = tidy.classify_staging(staging_root(app.cfg), Path(app.cfg.repo).name)
            hits = [dict(it, title=title_of(it["dir"])) for it in items
                    if it["state"] == "active" and pushed_record(it["dir"]) and want.lower() in it["dir"].name.lower()]
        if len(hits) == 1:
            return hits[0]["dir"]
        if not hits:
            u.die("No staging folder ready to ship matches '%s'." % want, "See them: deckhand ship --list")
        u.error("'%s' matches %d staging folders:" % (want, len(hits)))
        for r in hits:
            u._e("    %s" % r["dir"].name)
        u.hint("Use more of the name.")
        raise Abort(2)
    if not ready:
        u.info("Nothing is waiting to ship in %s." % staging_root(app.cfg))
        raise Abort(0)
    u.header("Ready to ship")
    for n, r in enumerate(ready, 1):
        u._e("  %s%2d%s  %-34s %s%s  %dd%s" % (u.CYN, n, u.R, r["dir"].name, r["title"] or "(no title)", u.D, r["days"], u.R))
    if not is_terminal(u.stdin):
        u.die("Picking needs a terminal.", "Name the folder: deckhand ship <name>")
    u.err.write("%s?%s Which one? %s[1-%d]%s " % (u.CYN + u.B, u.R, u.D, len(ready), u.R))
    u.err.flush()
    a = u.stdin.readline().strip()
    if not a.isdigit() or not 1 <= int(a) <= len(ready):
        u.info("Stopped. Nothing was shipped.")
        raise Abort(0)
    return ready[int(a) - 1]["dir"]


def list_ready(app):
    ready = ready_folders(app.cfg)
    if not ready:
        app.ui.info("Nothing is waiting to ship in %s." % staging_root(app.cfg))
        return 0
    from . import render
    render.table(["Folder", "Title", "Kind", "Age"], [[r["dir"].name, r["title"] or "-",
                 "ship.json" if (r["dir"] / "ship.json").is_file() else "apply.sh", "%dd" % r["days"]] for r in ready])
    return 0


def ship(app, want, title=None, all_ps=False):
    u = app.ui
    repo = Path(app.cfg.repo)
    if not (repo / ".git").exists():
        u.die("%s is not a git clone." % repo, "Clone your gitops repo there, or set \"repo\" in the config file / DECKHAND_REPO.")
    d = pick_folder(app, want)
    manifest = None
    if (d / "ship.json").is_file():
        try:
            manifest = load_manifest(d)
        except ManifestError as e:
            u.die(str(e))
    elif not (d / "apply.sh").is_file():
        u.die("%s has no ship.json or apply.sh, so deckhand does not know what it changes." % d)
    rec = pushed_record(d)
    if rec:
        u.warn("%s was already pushed on %s as branch %s%s." % (d.name, rec.get("at", "?"), rec.get("branch", "?"),
                                                                ("  PR: " + rec["pr"]) if rec.get("pr") else ""))
        if not u.confirm("Ship it again as a new PR?"):
            u.info("Stopped. Nothing changed.")
            return 0
    title = title or (manifest or {}).get("title") or title_of(d)
    if not title:
        u.die("%s has no PR title." % d.name, "Give one: deckhand ship %s \"<title>\"" % d.name)
    with logged(app, "ship") as log:
        u.header("Ship %s" % d.name)
        u.kv("PR title", title)
        u.kv("Log", str(log))
        git = Git(repo, u)
        try:
            u.header("1/4 Fresh main")
            base = _fresh_main(app, git, d.name)
            u.header("2/4 Apply %s" % d.name)
            try:
                if manifest:
                    apply_manifest(u, repo, d, manifest)
                elif run_apply_sh(app, repo, d):
                    _set_aside(app, git, "%s apply.sh failed" % d.name)
                    u.die("apply.sh failed (above).")
            except ManifestError as e:
                _set_aside(app, git, "%s did not apply" % d.name)
                u.die(str(e))
            if git.branch() != base:
                git("switch", "-q", base)  # an old apply.sh may switch branches itself
            if not git.dirty():
                u.die("%s made no changes. Already on main?" % d.name, "Check: deckhand tidy")
            body = (manifest or {}).get("body") or ""
            return _finish(app, git, base, title, body + "\n\nShipped with `deckhand ship` from %s." % d.name,
                           all_ps, retry="deckhand ship %s" % d.name, staged=d)
        except GitError as e:
            u.die(str(e))


def push(app, title, all_ps=False):
    """The changes already in the clone (or an unpushed commit on a branch) -> PR."""
    u = app.ui
    repo = Path(app.cfg.repo)
    if not (repo / ".git").exists():
        u.die("%s is not a git clone." % repo)
    git = Git(repo, u)
    with logged(app, "push") as log:
        try:
            u.kv("Log", str(log))
            cur = git.branch()
            if not git.dirty() and not _unpushed(git, cur):
                u.info("Nothing has changed in %s. Nothing to push." % repo)
                return 0
            if not title:
                u.die("A PR title is needed.", "deckhand push \"<title>\"")
            git.ensure_signed_in(app.cfg)
            if git.live("fetch", "-q", "origin", "--prune"):
                u.warn("git fetch failed: lint compares against your last fetch of origin/main.")
            base = git.base()
            state = _pr_state(git, cur) if cur not in (base, "HEAD") else ""
            if cur not in (base, "HEAD") and state == "CLOSED":
                new = _branch_name(app, title)
                u.info("The PR for %s was closed without merging. Its work goes on a new branch, %s, with a new PR." % (cur, new))
                git("switch", "-q", "-c", new)
            elif cur != base and (state == "MERGED" or git("merge-base", "--is-ancestor", "HEAD", "origin/" + base, check=False).returncode == 0) and git.dirty():
                u.info("Branch %s is already in %s (its PR merged). Moving the changes onto a fresh %s." % (cur, base, base))
                git("stash", "push", "--include-untracked", "-q", "-m", "deckhand %s: move off %s" % (stamp(), cur))
                git("switch", "-q", base)
                git("pull", "-q", "--ff-only", "origin", base)
                if git("stash", "pop", "-q", check=False).returncode:
                    u.die("Your changes conflict with the latest %s. They are kept in git stash list." % base)
            return _finish(app, git, base, title, "Pushed with `deckhand push`.", all_ps, retry="deckhand push \"%s\"" % title)
        except GitError as e:
            u.die(str(e))


def _branch_name(app, title):
    return "%s%s-%s" % (app.cfg.branch_prefix, (re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "change"),
                        datetime.now().strftime("%Y%m%d-%H%M"))


def _pr_state(git, branch):
    """MERGED, CLOSED or OPEN for the newest PR from branch, or "" when gh is missing, signed out or knows none."""
    gh = shutil.which("gh")
    if not gh or subprocess.run([gh, "auth", "status", "--hostname", "github.com"], capture_output=True).returncode:
        return ""
    p = subprocess.run([gh, "pr", "list", "--head", branch, "--state", "all", "--limit", "1", "--json", "state",
                        "--jq", ".[0].state // empty"], cwd=str(git.repo), capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def _unpushed(git, cur):
    """A branch (not main) with commits that are not on GitHub yet."""
    if cur in ("main", "HEAD"):
        return False
    for ref in ("@{u}", "origin/main"):
        p = git("rev-list", "--count", "%s..HEAD" % ref, check=False)
        if p.returncode == 0:
            return p.stdout.strip() != "0"
    return True


def _finish(app, git, base, title, body, all_ps, retry, staged=False):
    """Pre-flight, the review card, one [y/N], then branch, commit, push, PR."""
    u = app.ui
    repo = git.repo
    u.header("%sPre-flight" % ("3/4 " if staged else ""))
    if not preflight(app, repo, all_ps):
        if staged:
            _set_aside(app, git, "failed pre-flight")
            u.die("Nothing was committed or pushed.", "Fix the staging folder, then run: %s" % retry)
        u.die("Nothing was committed or pushed. The changes are still in the clone.", "Fix them, then run: %s" % retry)

    name, email = git("config", "user.name", check=False).stdout.strip(), git("config", "user.email", check=False).stdout.strip()
    if not name or not email:
        u.die("Git does not know your name and email yet.",
              "git config --global user.name \"Your Name\"", "git config --global user.email you@example.com")
    cur = git.branch()
    new_branch = cur in (base, "HEAD")
    branch = _branch_name(app, title) if new_branch else cur
    git("add", "-A")
    stat = git("diff", "--cached", "--stat").rstrip()
    patch = Path(app.cfg.log_dir) / ("push-%s.patch" % stamp())
    patch.write_text(git("diff", "--cached"), encoding="utf-8")
    slug = git.github_slug() or "?"

    u.header("%sReview" % ("4/4 " if staged else ""))
    u.kv("PR title", title)
    u.kv("Branch", "%s %s new, from %s" % (branch, u.S["sep"], base) if new_branch else "%s (adding to it)" % branch)
    u.kv("Repo", "%s, draft PR into %s" % (slug, base))
    u.kv("As", "%s <%s>" % (name, email))
    u.kv("Full diff", str(patch))
    if stat:
        for line in stat.splitlines():
            u._e("    " + line)
    u._e("")
    if not u.confirm("Commit and push this as a draft PR?"):
        git("reset", "-q")
        if staged:
            _set_aside(app, git, "not pushed")
        u.info("Stopped. Nothing was committed or pushed.")
        return 0
    if new_branch:
        git("stash", "push", "--include-untracked", "-q", "-m", "deckhand %s: to %s" % (stamp(), branch))
        git("switch", "-q", "-c", branch, "origin/" + base)
        if git("stash", "pop", "-q", check=False).returncode:
            u.die("Your changes conflict with the latest %s. They are kept in git stash list; resolve on %s." % (base, branch))
        git("add", "-A")
    if git.dirty():
        git("commit", "-q", "-m", title)
        u.ok(git("log", "-1", "--format=Committed %h  %s").strip())
    if git.live("push", "-q", "-u", "origin", branch):
        u.die("Push failed (above). Your commit is safe on %s." % branch, "Fix the sign-in, then run: deckhand push \"%s\"" % title)
    u.ok("Pushed %s" % branch)
    url = _open_pr(app, slug, base, branch, title, body)
    if staged:
        (staged / SHIPPED).write_text(json.dumps({"branch": branch, "pr": url, "title": title,
                                                  "at": datetime.now().strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")
    git("switch", "-q", base)
    u.ok("Back on %s, ready for the next change." % base)
    if url:
        u.kv("PR", url)
    more = ready_folders(app.cfg)
    if more:
        u.info("%d more staging folder(s) ready: %s. Next: deckhand ship" % (len(more), ", ".join(r["dir"].name for r in more[:5])))
    else:
        u.info("Nothing else is waiting to ship. After the PR merges, deckhand tidy clears the staging folder.")
    return 0


def _open_pr(app, slug, base, branch, title, body):
    u = app.ui
    gh = shutil.which("gh")
    if gh and subprocess.run([gh, "auth", "status", "--hostname", "github.com"], capture_output=True).returncode == 0:
        p = subprocess.run([gh, "pr", "create", "--repo", slug, "--base", base, "--head", branch, "--draft",
                            "--title", title, "--body", body.strip()], capture_output=True, text=True)
        if p.returncode == 0:
            url = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else ""
            u.ok("Draft PR created.")
            if url:
                try:
                    browser.open_url(url, app.cfg.browser)
                except browser.BrowserError as e:
                    u.warn("%s, so the PR was not opened." % e)
            return url
        u.warn("gh could not create the PR (%s). Using the browser." % (p.stderr.strip().splitlines() or ["?"])[-1])
    url = "https://github.com/%s/compare/%s...%s?expand=1" % (slug, base, branch)
    try:
        browser.open_url(url, app.cfg.browser)
        u.ok("Opened GitHub's new-PR page in %s. Mark it as a draft there if you like." % app.cfg.browser)
    except browser.BrowserError as e:
        u.warn("%s. Create the PR here: %s" % (e, url))
    return url


def sync(app):
    """Fresh main, and local branches git confirms are merged are deleted (git branch -d)."""
    u = app.ui
    repo = Path(app.cfg.repo)
    git = Git(repo, u)
    try:
        if git.dirty():
            u.error("Uncommitted changes in %s:" % repo)
            for line in git.dirty()[:30]:
                u._e("     " + line)
            u.hint("Commit, push or stash them first. Nothing changed.")
            return 1
        base = _fresh_main(app, git, "sync")
        for b in git("for-each-ref", "--format=%(refname:short)", "refs/heads/").split():
            if b == base:
                continue
            if git("branch", "-d", b, check=False).returncode == 0:
                u.ok("Deleted merged branch %s" % b)
            else:
                u.dim("  Kept %s (git does not see it as merged; squash-merged PRs look like this, deckhand tidy handles them)" % b)
    except GitError as e:
        u.die(str(e))
    return 0

