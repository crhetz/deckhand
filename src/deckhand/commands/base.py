"""What every command shares: output, option parsing, finding a host, logs."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

from .. import config, render
from .. import endpoints as E
from ..api import Fleet, FleetError, host_name, match_name
from ..ui import UI, Abort, is_terminal


JSON_VERSION = 1   # the --json envelope's version; bump only when a shape changes in a breaking way


class Base:
    def __init__(self, ui: UI, cfg: config.Config):
        self.ui, self.cfg = ui, cfg
        self.fleet = Fleet(cfg, ui)
        render.setup(ui.color_out, ui.utf8, cfg.fleet_url)
        self.host = None  # set by resolve()

    # --- helpers -------------------------------------------------------------------
    def out(self, s=""):
        sys.stdout.write(s + "\n")
        sys.stdout.flush()

    def need_val(self, flag, args, i):
        if i + 1 >= len(args) or not args[i + 1] or args[i + 1].startswith("-"):
            self.ui.usage_die("%s needs a value." % flag, "Run: deckhand %s --help" % self.cmd)
        return args[i + 1]

    def parse(self, args, max_pos=None):
        """Options from the command's entry in registry.py: switches -> True, valued options -> their value.
        Returns (opts, positionals). Unknown options and missing values stop with a usage message."""
        from .registry import BY_NAME
        spec = BY_NAME[self.cmd]
        by_flag = {o.flag: o for o in spec.opts}
        by_flag.update({o.short: o for o in spec.opts if o.short})
        opts, pos, i = {}, [], 0
        while i < len(args):
            a = args[i]
            if a == "--":
                pos.extend(args[i + 1:])
                break
            o = by_flag.get(a)
            if o is None and a.startswith("-") and len(a) > 1 and not a[1:].replace(".", "").isdigit():
                self.bad_option(a)
            if o is None:
                pos.append(a)
            elif o.value:
                opts[o.flag] = self.need_val(a, args, i)
                if o.value == "number" and not opts[o.flag].isdigit():
                    self.ui.usage_die("%s takes a number." % o.flag, "Run: deckhand %s --help" % self.cmd)
                if o.value == "choice" and opts[o.flag] not in o.choices:
                    self.ui.usage_die("%s is one of: %s." % (o.flag, ", ".join(o.choices)), "Run: deckhand %s --help" % self.cmd)
                i += 1
            else:
                opts[o.flag] = True
            i += 1
        if max_pos is not None and len(pos) > max_pos:
            self.ui.usage_die("Too many arguments: %s" % " ".join(pos[max_pos:]), "Run: deckhand %s --help" % self.cmd)
        if opts.get("--raw"):
            opts["--json"] = True   # --raw is --json without the envelope
        self.opts = opts
        return opts, pos

    def out_json(self, data, raw=None, kind=None):
        """--json: {"deckhand": 1, "kind": <command>, "data": ...}, the shape tests/schemas/<kind>.json
        describes. --raw (where offered): Fleet's own answer, as it sent it."""
        if (getattr(self, "opts", None) or {}).get("--raw"):
            if raw is None:
                self.ui.usage_die("--raw is only for answers that come straight from Fleet.", "Use --json.")
            self.out(json.dumps(raw))
            return
        self.out(json.dumps({"deckhand": JSON_VERSION, "kind": kind or self.cmd, "data": data}))

    def emit(self, headers, rows, opts, footer="", flex=None, raw=None, kind=None):
        """One table out: --json (raw, or the rows as objects), --csv, or render.table."""
        if opts.get("--json") or opts.get("--raw"):
            self.out_json(raw if raw is not None else [dict(zip(headers, r)) for r in rows], raw=raw, kind=kind)
        elif opts.get("--csv"):
            import csv
            w = csv.writer(sys.stdout, lineterminator="\n")
            w.writerow(headers)
            w.writerows([["" if c is None else c for c in r] for r in rows])
        else:
            render.table(headers, rows, flex=flex, footer=footer)

    def pick_named(self, items, want, what, see="", choose=None):
        """One item by name or a unique part of it (api.match_name), or stop: none matches, or
        several do (they are listed). what is e.g. "policy"; see is where to list them all.
        With choose (a label function) and a terminal, several matches become a pick list instead."""
        hits = match_name(items, want)
        if len(hits) == 1:
            return hits[0]
        if not hits:
            self.ui.die("No %s matches '%s'." % (what, want), see or "Use the name as Fleet shows it, or a unique part of it.")
        if choose and is_terminal(self.ui.stdin):
            self.ui.info("'%s' matches %d of them:" % (want, len(hits)))
            return self.pick("Which %s?" % what, hits, choose)
        names = sorted(x.get("name", "?") for x in hits)
        self.ui.die("'%s' matches more than one %s (%d): %s%s" % (want, what, len(hits), ", ".join(names[:8]), ", ..." if len(names) > 8 else ""),
                    "Use more of the name (in quotes if it has spaces).")

    def find_label(self, name):
        """A label by name or a unique part of it."""
        labels = self.get(E.LABELS, "Listing labels", label="Finding label %s" % name).get("labels") or []
        return self.pick_named(labels, name, "label", "See them all: deckhand labels")

    def bad_option(self, a):
        self.ui.usage_die("Unknown option %s" % a, "Run: deckhand %s --help" % self.cmd)

    def fail(self, e: FleetError):
        self.ui.die(str(e), *e.hints)

    def get(self, path, what, label=None, **kw):
        try:
            return self.fleet.get(path, what, label=label, **kw) or {}
        except FleetError as e:
            self.fail(e)

    def get_all(self, make_path, key, what, label=None):
        """Every row of a paged Fleet list (Fleet.get_all), or stop with the error."""
        try:
            return self.fleet.get_all(make_path, key, what, label=label)
        except FleetError as e:
            self.fail(e)

    def resolve(self, ident):
        """Finds one host or stops with a clear message (several matches are listed, never guessed)."""
        if not ident:
            self.ui.usage_die("Which host? Give a hostname or serial number.", "Run: deckhand %s --help" % self.cmd)
        try:
            h, note, many = self.fleet.resolve_host(ident)
        except FleetError as e:
            self.fail(e)
        if many:
            self.ui.error("'%s' is not an exact name or serial, and %d hosts match it:" % (ident, len(many)))
            with render.to_stream(sys.stderr, self.ui.color_err):
                render.cmd_hosts_table({"hosts": many})
            self.ui.hint("Use the full NAME or SERIAL from the list.")
            raise Abort(1)
        if not h.get("id"):
            self.ui.die("Fleet's answer for %s was not what deckhand expected." % ident, "Run with -v and check %s" % self.cfg.fleet_url)
        if note:
            self.ui.info(note)
        self.host = host_info(h)
        self.cache_hosts([self.host["name"]])
        return self.host

    def cache_hosts(self, names):
        """Remembers host names for shell completion (names only)."""
        try:
            d = Path(self.cfg.cache_dir)
            d.mkdir(parents=True, exist_ok=True)
            f = d / "hosts"
            have = set(f.read_text().split("\n")) if f.is_file() else set()
            (d / "hosts.tmp").write_text("\n".join(sorted((have | set(names)) - {""})) + "\n")
            os.replace(d / "hosts.tmp", f)
        except OSError:
            pass

    def host_card_line(self):
        h, u = self.host, self.ui
        stat = "%s%s online%s" % (u.GRN, u.S["dot"], u.R) if h["status"] == "online" else "%s%s %s%s" % (u.YEL, u.S["skip"], h["status"], u.R)
        user = render.user_of(h.get("json") or {})
        who = "  %s%s%s" % (u.CYN, user, u.R) if user else ""
        return "%s%s%s  %s%s  %sfleet %s %s id %s%s" % (u.B, h["name"], u.R, stat, who, u.D, h["team"], u.S["sep"], h["id"], u.R)

    def rule(self, title=""):
        u = self.ui
        cols = min(_cols(), 100)
        n = max(4, cols - len(title) - 4) if title else cols
        line = u.S["rule"] * n
        if title:
            u._e("%s%s%s %s %s%s" % (u.D, u.S["rule"] * 2, u.R, title, u.D + line, u.R))
        else:
            u._e("%s%s%s" % (u.D, line, u.R))

    def log_file(self, prefix, name):
        d = Path(self.cfg.log_dir)
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        stem = "%s-%s-%s" % (prefix, re.sub(r"[^A-Za-z0-9._-]", "_", name), datetime.now().strftime("%Y%m%d-%H%M%S"))
        f, n = d / (stem + ".txt"), 2
        while f.exists():  # two runs in the same second keep both logs
            f, n = d / ("%s-%d.txt" % (stem, n)), n + 1
        return f

    def pick(self, q, items, label, usage=None, default=None):
        """A numbered list on stderr and one answer from the terminal. With no terminal: usage=(message, hint)
        stops with a usage error, else it says to pass the name. default: the number Enter picks."""
        u = self.ui
        if not is_terminal(u.stdin):
            if usage:
                u.usage_die(*usage)
            u.die("Pick needs a terminal.", "Pass the name on the command line.")
        for n, it in enumerate(items, 1):
            u._e("  %s%2d%s  %s" % (u.CYN, n, u.R, label(it)))
        u.err.write("%s?%s %s %s[1-%d%s]%s " % (u.CYN + u.B, u.R, q, u.D, len(items), ", Enter=%d" % default if default else "", u.R))
        u.err.flush()
        a = u.stdin.readline().strip() or (str(default) if default else "")
        if not a.isdigit() or not 1 <= int(a) <= len(items):
            u.usage_die("Nothing picked.", "Run: deckhand %s --help" % self.cmd)
        return items[int(a) - 1]


def host_info(h):
    """The host dict commands work with, from Fleet's host JSON (a host page or a list row)."""
    return {"json": h, "id": h["id"], "name": host_name(h), "team_id": render.team_id(h), "team": render.team_name(h),
            "status": h.get("status") or "-", "platform": h.get("platform") or "-"}


def _cols():
    try:
        return int(os.environ.get("COLUMNS") or shutil.get_terminal_size((80, 24)).columns)
    except ValueError:
        return 80
