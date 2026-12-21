"""The gitops repo: ship, push, preflight, sync, upload, check, tidy."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .. import config
from .. import endpoints as E
from ..api import FleetError


class RepoCommands:
    # ======================================================================== gitops repo
    def c_ship(self, args):
        from .. import gitops
        opts, pos = self.parse(args)
        here, list_, all_ps = opts.get("--here"), opts.get("--list"), opts.get("--all-ps")
        if len(pos) > (1 if here else 2):
            self.ui.usage_die("Too many arguments.", "Run: deckhand ship --help")
        want, title = ("", pos[0] if pos else "") if here else (pos + ["", ""])[:2]
        if list_:
            return gitops.list_ready(self)
        if here:
            return gitops.push(self, title or want, all_ps)
        return gitops.ship(self, want, title or None, all_ps)

    def c_push(self, args):
        from .. import gitops
        opts, rest = self.parse(args)
        all_ps = opts.get("--all-ps")
        if len(rest) > 1:
            self.ui.usage_die("Put the title in quotes.", "deckhand push \"Fix label description\"")
        return gitops.push(self, rest[0] if rest else "", all_ps)

    def c_preflight(self, args):
        from .. import gitops
        opts, _ = self.parse(args, max_pos=0)
        repo = Path(self.cfg.repo)
        if not (repo / ".git").exists():
            self.ui.die("%s is not a git clone." % repo)
        return 0 if gitops.preflight(self, repo, opts.get("--all-ps")) else 1

    def c_sync(self, args):
        from .. import gitops
        self.parse(args, max_pos=0)
        return gitops.sync(self)

    def c_upload(self, args):
        from .. import upload
        _, pos = self.parse(args)
        if len(pos) != 1:
            self.ui.usage_die("Which installer file?", "deckhand upload ~/Downloads/App-1.2.3.msi")
        return upload.upload(self, pos[0])

    def c_check(self, args):
        if not self.cfg.check_script:
            self.ui.die("No check_script set.", "Set \"check_script\" in %s to the repo's check script (e.g. ci/check.py), or run: deckhand preflight" % config.config_path())
        chk = Path(self.cfg.repo) / self.cfg.check_script
        if not chk.is_file():
            self.ui.die("%s is not there." % chk, "Fix \"check_script\" in %s, or run: deckhand preflight" % config.config_path())
        return subprocess.call([sys.executable, str(chk), *args])

    def _server_fleetctl(self):
        """The fleetctl version tidy keeps besides the newest: the server's. Fleet not answering is said
        (tidy then keeps the newest only), never hidden."""
        try:
            v = str((self.fleet.get(E.VERSION, "Reading Fleet's version", label="Checking Fleet's version") or {}).get("version") or "")
        except FleetError as e:
            self.ui.info("Could not ask Fleet its version (%s); tidy keeps the newest fleetctl only." % e)
            return ()
        return (v.split("+")[0].lstrip("v"),) if v else ()

    def c_tidy(self, args):
        from .. import tidy
        opts, _ = self.parse(args, max_pos=0)
        apply = opts.get("--apply")
        root = os.environ.get("DECKHAND_ROOT", str(Path(self.cfg.repo).parent))
        rc, plan = tidy.report(root, Path(self.cfg.repo).name, Path(self.cfg.tools_dir) / "bin", self._server_fleetctl(),
                               tidy.extra_names(self.cfg.tidy_layout))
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
