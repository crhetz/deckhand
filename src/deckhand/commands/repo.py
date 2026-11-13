"""The gitops repo: ship, push, preflight, sync, upload, check, tidy."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .. import config


class RepoCommands:
    # ======================================================================== gitops repo
    def c_ship(self, args):
        from .. import gitops
        want, title, here, list_, all_ps = "", "", False, False, False
        for a in args:
            if a == "--here":
                here = True
            elif a in ("--list", "-l"):
                list_ = True
            elif a == "--all-ps":
                all_ps = True
            elif a.startswith("-"):
                self.bad_option(a)
            elif here and not title:
                title = a
            elif not want:
                want = a
            elif not title:
                title = a
            else:
                self.ui.usage_die("Too many arguments.", "Run: deckhand ship --help")
        if list_:
            return gitops.list_ready(self)
        if here:
            return gitops.push(self, title or want, all_ps)
        return gitops.ship(self, want, title or None, all_ps)

    def c_push(self, args):
        from .. import gitops
        all_ps = "--all-ps" in args
        rest = [a for a in args if a != "--all-ps"]
        for a in rest:
            if a.startswith("-"):
                self.bad_option(a)
        if len(rest) > 1:
            self.ui.usage_die("Put the title in quotes.", "deckhand push \"Fix label description\"")
        return gitops.push(self, rest[0] if rest else "", all_ps)

    def c_preflight(self, args):
        from .. import gitops
        for a in args:
            if a != "--all-ps":
                self.bad_option(a)
        repo = Path(self.cfg.repo)
        if not (repo / ".git").exists():
            self.ui.die("%s is not a git clone." % repo)
        return 0 if gitops.preflight(self, repo, "--all-ps" in args) else 1

    def c_sync(self, args):
        from .. import gitops
        if args:
            self.ui.usage_die("deckhand sync takes no arguments.", "Run: deckhand sync --help")
        return gitops.sync(self)

    def c_upload(self, args):
        from .. import upload
        if len(args) != 1 or args[0].startswith("-"):
            self.ui.usage_die("Which installer file?", "deckhand upload ~/Downloads/App-1.2.3.msi")
        return upload.upload(self, args[0])

    def c_check(self, args):
        if not self.cfg.check_script:
            self.ui.die("No check_script set.", "Set \"check_script\" in %s to the repo's check script (e.g. ci/check.py), or run: deckhand preflight" % config.config_path())
        chk = Path(self.cfg.repo) / self.cfg.check_script
        if not chk.is_file():
            self.ui.die("%s is not there." % chk, "Fix \"check_script\" in %s, or run: deckhand preflight" % config.config_path())
        return subprocess.call([sys.executable, str(chk), *args])

    def c_tidy(self, args):
        from .. import tidy
        apply = False
        for a in args:
            if a == "--apply":
                apply = True
            else:
                self.ui.usage_die("Unknown argument %s" % a, "deckhand tidy [--apply]")
        root = os.environ.get("DECKHAND_ROOT", str(Path(self.cfg.repo).parent))
        rc, plan = tidy.report(root, Path(self.cfg.repo).name)
        if not apply:
            return rc
        nm = sum("move" in i for i in plan)
        nb = sum("branch" in i for i in plan)
        if not nm and not nb:
            self.ui.ok("Nothing to tidy.")
            return rc
        if nm and nb:
            q = "Move %d item(s) to %s and delete %d merged local branch(es)?" % (nm, tidy.trash_name(), nb)
        elif nm:
            q = "Move %d item(s) to %s?" % (nm, tidy.trash_name())
        else:
            q = "Delete %d merged local branch(es)?" % nb
        self.ui.err.write("\n")
        if not self.ui.confirm(q):
            self.ui.info("Stopped. Nothing was changed.")
            return 0
        rc = tidy.apply(root, plan)
        if rc:
            self.ui.die("Some items were not tidied (see FAIL lines above).")
        return 0
