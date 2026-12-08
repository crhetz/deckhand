"""deckhand gitops, pre-flight checks before a PR: repo checks, lint, dry-run."""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

from .fleetctl import dry_run
from .gitio import Git, stream


# ============================================================================ pre-flight
def preflight(app, repo: Path, all_ps=False):
    """Repo checks, the repo's check_script (or PowerShell lint), fleetctl dry-run. Returns True when nothing
    FAILED. A check that cannot run is SKIPPED with what to install, never counted as a pass."""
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
        lint = Path(__file__).resolve().parent.parent / "data" / "ps-lint.ps1"
    rc, _ = stream(app.ui, [ps, "-NoProfile", "-NonInteractive", "-File", str(lint), *files], repo)
    if rc == 0:
        return "PASSED"
    if rc == 3:
        return "PASSED parse/encoding only; PSScriptAnalyzer SKIPPED (pwsh -c 'Install-Module PSScriptAnalyzer -Scope CurrentUser')"
    return "FAILED"
