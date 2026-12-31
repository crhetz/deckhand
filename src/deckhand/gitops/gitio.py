"""deckhand gitops, git, process streaming and run logs for the gitops flow."""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from .. import browser


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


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


@contextmanager
def scratch_tree(git, commit):
    """commit checked out in a throwaway worktree, so the clone and its branch stay as they are."""
    tmp = Path(tempfile.mkdtemp(prefix="deckhand-tree-"))
    tree = tmp / "repo"
    try:
        git("worktree", "add", "-q", "--detach", str(tree), commit)
        yield tree
    finally:
        git("worktree", "remove", "--force", str(tree), check=False)
        shutil.rmtree(tmp, ignore_errors=True)
        git("worktree", "prune", check=False)


def staged_commit(git, message):
    """What is staged, as a commit on HEAD that no branch points at."""
    return git("commit-tree", git("write-tree").strip(), "-p", "HEAD", "-m", message).strip()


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
