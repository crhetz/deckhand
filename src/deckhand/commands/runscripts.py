"""Which script `deckhand run` runs: the diag folder and the fleet library, matched by name
(scriptmatch.py has the rules), listed with each one's Kind, and read from disk with the size check.
A mixin of RunCommands; the card, the runs and the results stay in run.py."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .. import render
from .. import endpoints as E
from .. import readonly
from .. import scriptmatch
from ..ui import is_terminal, size


class ScriptChooser:
    def choose_script(self, hosts, want, saved):
        """The script to run on these hosts (all one platform): a name matched in the diag folder and
        the hosts' fleet libraries, or picked from a list. A library script must be in every host's
        fleet; when it isn't, the hosts that can't run it are named and nothing runs."""
        h, many = hosts[0], len(hosts) > 1
        fleets = sorted({x["team"] for x in hosts})
        where = "%s's library" % fleets[0] if len(fleets) == 1 else "the libraries of %s" % ", ".join(fleets)
        items = self.script_items(hosts, diag=not saved)
        if saved and not items:
            self.ui.die("No saved scripts for %s in %s." % (h["platform"], where), "See them: deckhand scripts --fleet \"%s\"" % fleets[0])
        if not items:
            self.ui.die("No scripts for %s: none in %s and none in %s." % (h["platform"], self.cfg.diag_dir, where),
                        "Put .ps1 or .sh files in the diag folder (diag_dir / DECKHAND_DIAG_DIR), or give a file path.")
        first = "deckhand run %s" % (h["name"] if not many else "%s,..." % h["name"])
        if want:
            it = self.match_script(items, want, h["name"])
        else:
            it = self.pick("Which script?", items, _script_line,
                           usage=("Which script?", "%s <name>   or   deckhand run %s --list" % (first, h["name"])))
        if it["from"] == "diag":
            desc = it["desc"] if it["desc"] != "-" else ""
            if it["kind"] == "changes PC":
                desc = (desc + "  " if desc else "") + "%s(changes the PC)%s" % (self.ui.YEL, self.ui.R)
            return {"path": it["path"], "does": desc}
        lacking = [x for x in hosts if x["team"] not in it["fleets"]]
        if lacking:
            self.ui.die("%s is not in the library of every host's fleet; nothing ran." % it["name"],
                        "Missing for: %s" % ", ".join("%s (%s)" % (x["name"], x["team"]) for x in lacking),
                        "Run those separately, or add the script to their fleet.")
        return {"name": it["name"]}

    def match_script(self, items, want, host):
        """One script for a name (scriptmatch rules), or a list best first; a pick from the list is
        remembered for the next time the same name matches several."""
        hits = scriptmatch.matches(items, want)
        if not hits:
            close = scriptmatch.suggest(items, want)
            self.ui.die("No script matches '%s'." % want,
                        ("Did you mean: %s" % ", ".join(close)) if close else "See them: deckhand run %s --list" % host,
                        "The last word is the script. Several hosts and no script? Join them with commas: deckhand run %s,%s"
                        % (host, want))
        picks = scriptmatch.Picks(self.cfg.cache_dir)
        it, why = scriptmatch.choose(hits, want, picks.get(want))
        if it:
            others = [x["name"] for x in hits if x is not it]
            if others:
                self.ui.info("'%s' -> %s  %s(%s; also matches %s)%s" % (want, it["name"], self.ui.D, why, ", ".join(others[:4])
                                                                     + (", ..." if len(others) > 4 else ""), self.ui.R))
                self.ui.hint("For another one, give more of its name: deckhand run %s %s" % (host, self.short_name(items, others[0])))
            return it
        hits = scriptmatch.ordered(hits, want)
        if not is_terminal(self.ui.stdin):
            names = [x["name"] for x in hits]
            self.ui.die("'%s' matches more than one script (%d): %s%s" % (want, len(names), ", ".join(names[:8]), ", ..." if len(names) > 8 else ""),
                        "Use more of the name.")
        self.ui.info("'%s' matches %d of them:" % (want, len(hits)))
        it = self.pick("Which script?", hits, _script_line, default=1)
        picks.put(want, it["name"])
        return it

    @staticmethod
    def short_name(items, name):
        """The shortest thing to type that picks name: without its verb if that is enough, else its full stem."""
        for cand in (_short(name), re.sub(r"\.(ps1|sh)$", "", name, flags=re.I)):
            it, _ = scriptmatch.choose(scriptmatch.matches(items, cand), cand)
            if it and it["name"] == name:
                return cand
        return name

    def script_items(self, hosts=None, diag=True):
        """What deckhand run can run: the diag folder and the fleet libraries (the hosts' fleets, or the
        default fleet with no host), as dicts with name, from, kind, desc (path for diag files, fleets for
        library scripts). With hosts, only scripts for their platform (.ps1 on Windows, .sh elsewhere)."""
        if isinstance(hosts, dict):
            hosts = [hosts]
        items = []
        if diag:
            items += [{"name": os.path.basename(r[0]), "path": r[0], "from": "diag", "kind": r[3], "desc": r[2]} for r in self.diag_rows()]
        if hosts:
            teams = list({x["team_id"]: x["team"] for x in hosts}.items())
        elif self.cfg.default_fleet:
            teams = [self.fleet.find_team(self.cfg.default_fleet)]
        else:
            teams = []
        lib = {}
        for tid, tname in teams:
            body = self.get(E.scripts(tid), "Listing scripts in %s" % tname, label="Loading scripts in %s" % tname)
            for s in body.get("scripts") or []:
                if s.get("name"):
                    lib.setdefault(s["name"], []).append(tname)
        items += [{"name": n, "from": "fleet", "kind": "-", "desc": "%s library" % ", ".join(t), "fleets": t} for n, t in lib.items()]
        if hosts:
            ext = ".ps1" if hosts[0]["platform"] == "windows" else ".sh"
            items = [x for x in items if x["name"].lower().endswith(ext)]
        return items

    def list_scripts(self, ident):
        h = self.resolve(ident) if ident else None
        items = self.script_items(h)
        if not items:
            self.ui.die("No scripts in %s%s." % (self.cfg.diag_dir, " or %s's library" % h["team"] if h else ""),
                        "Put .ps1 or .sh files there (diag_dir / DECKHAND_DIAG_DIR), or set default_fleet to list a fleet library.")
        if h:
            self.ui.header("Scripts %s can run  %s(%s)%s" % (h["name"], self.ui.D, h["platform"], self.ui.R))
        render.table(["Name", "From", "Kind", "What it does"],
                     [[x["name"], "diag folder" if x["from"] == "diag" else "fleet", x["kind"], x["desc"]] for x in items])
        return 0

    def script_text(self, file, hosts):
        """Checks a script file before the card: right kind for every host, not empty, UTF-8 text, and
        within Fleet's 10,000-character limit for ad-hoc scripts. Returns (text, size)."""
        u, base = self.ui, os.path.basename(file)
        if not file.endswith((".ps1", ".sh")):
            u.die("Fleet runs .ps1 (Windows) and .sh (Mac/Linux) scripts, not %s." % base)
        want_win = file.endswith(".ps1")
        wrong = [h for h in hosts if (h["platform"] == "windows") != want_win]
        if wrong and len(hosts) == 1:
            h = wrong[0]
            if want_win:
                u.die("%s is %s; a .ps1 script needs a Windows host." % (h["name"], h["platform"]))
            u.die("%s is Windows; a .sh script needs a Mac or Linux host." % h["name"])
        if wrong:
            u.die("A %s script needs %s hosts; these are not: %s" % (
                ".ps1" if want_win else ".sh", "Windows" if want_win else "Mac or Linux",
                ", ".join("%s (%s)" % (h["name"], h["platform"]) for h in wrong)), "Nothing ran.")
        nbytes = os.path.getsize(file)
        if nbytes == 0:
            u.die("%s is empty." % file)
        try:
            text = Path(file).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            u.die("Could not read %s as UTF-8 text." % file)
        if len(text) > 10000:
            u.die("%s is %d characters; Fleet runs at most 10,000 in an ad-hoc script." % (base, len(text)),
                  "Trim it, or add it as a saved script in the repo and run it by name: deckhand run <host> <name>")
        return text, size(nbytes)

    # ======================================================================== diag
    def diag_rows(self):
        d = Path(self.cfg.diag_dir)
        rows = []
        if not d.is_dir():
            return rows
        files = sorted(d.glob("*.ps1")) + sorted(d.glob("*.sh"))
        for f in files:
            if not f.is_file():
                continue
            short = re.sub(r"^(Get|Test|Invoke)-", "", f.stem)
            try:
                text = f.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            first = re.sub(r"^#\s*", "", (text.split("\n") or [""])[0])
            desc = first.split(" - ", 1)[1] if " - " in first else ""
            ro = readonly.check(text, readonly.kind_of(f.name))[0]
            rows.append((str(f), short, desc or "-", "read-only" if ro else "changes PC"))
        return rows


def _script_line(x):
    tag = "diag" if x["from"] == "diag" else "fleet"
    kind = x["kind"] if x["kind"] != "-" else ""
    desc = x["desc"] if x["desc"] != "-" else ""
    return "%-34s %-6s %-10s %s" % (x["name"], tag, kind, desc)


def _short(name):
    """The name without its verb and extension: what to type to get it."""
    return re.sub(r"^(Get|Test|Invoke|Show)-", "", re.sub(r"\.(ps1|sh)$", "", name, flags=re.I))
