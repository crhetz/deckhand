"""deckhand gitops, pre-flight checks before a PR: repo checks, lint, dry-run."""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

from . import upstream
from .fleetctl import dry_run
from .gitio import Git, stream
from ..ui import is_terminal


# ============================================================================ pre-flight
def preflight(app, repo: Path, all_ps=False, notes=None):
    """Repo checks, the repo's check_script (or PowerShell lint), fleetctl dry-run. Returns True when nothing
    FAILED. A check that cannot run is SKIPPED with what to install, never counted as a pass.
    notes (a list) gets a line for the PR body when the person chose to go on past an upstream download error."""
    u = app.ui
    res = {}
    u.header("Pre-flight 1/3: repo checks")
    from .. import repocheck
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
    rc, log = dry_run(app, repo)
    res["fleetctl dry-run"] = {0: "PASSED", 3: "SKIPPED (no Fleet API token: deckhand login)"}.get(rc, "FAILED")
    if rc == 1 and log is not None and not any("FAILED" in v for k, v in res.items() if k != "fleetctl dry-run"):
        res["fleetctl dry-run"] = upstream_outage(app, git, base, log, notes)

    u.header("Pre-flight summary")
    for k, v in res.items():
        u.check("fail" if "FAILED" in v else "skip" if v.startswith("SKIPPED") else "warn" if "SKIPPED" in v else "ok", k, v)
    ok = not any("FAILED" in v for v in res.values())
    if not ok:
        u.error("Pre-flight FAILED. Fix the errors above, then run it again.")
    return ok


def upstream_outage(app, git, base, log: Path, notes=None):
    """The dry run failed. When the only error is one package download that hit a network error
    (the vendor's server, not the change), say so, probe that one URL and ask y/N to go on.
    Returns the summary value: FAILED unless the person says yes."""
    u = app.ui
    failure = upstream.classify(log.read_text(encoding="utf-8", errors="replace"))
    if failure is None:
        return "FAILED"
    changed = git("diff", base)
    new = {}
    for f in git("ls-files", "--others", "--exclude-standard").splitlines():
        try:
            new[f] = (git.repo / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    u.header("The dry run stopped at a download from the vendor's server")
    u.kv("Package", failure.package)
    u.kv("URL", failure.url)
    u.kv("Error", failure.cause)
    ours = upstream.mentioned_in_change(changed, new, failure)
    if ours:
        u.error("This change touches %s (%s), so this can't be called an upstream problem. It stays FAILED."
                % (failure.package, ", ".join(ours)))
        return "FAILED"
    u.warn("Upstream download failed, not your change: nothing in this change mentions %s." % failure.package)
    now = u.spin("Trying %s once more" % failure.url, upstream.probe, failure.url)
    u.kv("Right now", now)
    u.warn("fleetctl stops at the first error, so the rest of the dry run after %s was NOT checked here." % failure.package)
    u.hint("The PR's own dry-run check runs it again on GitHub; it must pass before you merge.")
    if now.startswith("answers"):
        u.hint("The server answers again: say N and run the same command to get a full dry run.")
    if not is_terminal(u.stdin):
        u.error("No terminal to ask on, so this stays FAILED.")
        return "FAILED"
    if not u.confirm("Go on without a full local dry run?"):
        return "FAILED"
    if notes is not None:
        notes.append("Local pre-flight: the fleetctl dry run stopped at an upstream download error, not this change "
                     "(%s, %s: %s), and was not finished locally. This PR's dry-run check is the full test."
                     % (failure.package, failure.url, failure.cause))
    return "SKIPPED past an upstream download error (%s); the rest was not dry-run here" % failure.package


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
        lint = Path(__file__).resolve().parent.parent / "data" / "ps-lint.ps1"
    rc, _ = stream(app.ui, [ps, "-NoProfile", "-NonInteractive", "-File", str(lint), *files], repo)
    if rc == 0:
        return "PASSED"
    if rc == 3:
        return "PASSED parse/encoding only; PSScriptAnalyzer SKIPPED (pwsh -c 'Install-Module PSScriptAnalyzer -Scope CurrentUser')"
    return "FAILED"
