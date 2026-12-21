"""Which hosts a command works on: names (A B or A,B), --label, --hosts-file, --online-only.
One rule for run, move, install and cancel: each name found exactly (an ambiguous one stops the
command), duplicates dropped, at most MAX_HOSTS."""
from __future__ import annotations

import os
from pathlib import Path

from .. import endpoints as E
from .base import host_info

MAX_HOSTS = 50      # one command reaches at most this many hosts; bigger groups belong in Fleet's batch run


def split_names(words):
    """Host names from command-line words: A B and A,B both work."""
    return [w.strip() for x in words for w in x.split(",") if w.strip()]


def names(hosts, most=8):
    ns = [h["name"] for h in hosts]
    return ", ".join(ns[:most]) + (", and %d more" % (len(ns) - most) if len(ns) > most else "")


def _os_kind(h):
    return "windows" if h["platform"] == "windows" else "unix"


class Targets:
    def gather_hosts(self, idents, label="", hfile="", online_only=False, verb="runs a script on", same_os=True):
        """Hosts named on the command line, in a label and in a hosts file, each found exactly
        (an ambiguous name stops the whole run), duplicates dropped. Returns (hosts, skipped offline)."""
        hosts = [self.resolve(i) for i in idents]
        if hfile:
            try:
                lines = Path(os.path.expanduser(hfile)).read_text(encoding="utf-8-sig").splitlines()
            except OSError as e:
                self.ui.die("Could not read %s: %s" % (hfile, e.strerror or e))
            listed = [ln.split("#", 1)[0].strip() for ln in lines]
            listed = [n for n in listed if n]
            if not listed:
                self.ui.die("%s lists no hosts." % hfile, "One host name or serial per line; # starts a comment.")
            distinct = {n.lower() for n in listed} | {i.lower() for i in idents}
            if len(distinct) > MAX_HOSTS:   # say so before looking up every line, one Fleet call each
                self.ui.die("%s and the command line name %d hosts; deckhand %s at most %d at once." % (hfile, len(distinct), verb, MAX_HOSTS),
                            "Split the file, or use Fleet's batch run (Scripts page) for a whole fleet.")
            hosts += [self.resolve(n) for n in listed]
        if label:
            lab = self.find_label(label)
            rows = self.get_all(lambda pg, n: E.label_hosts(lab["id"], pg, n), "hosts", "Listing hosts in %s" % lab["name"],
                                label="Loading hosts in %s" % lab["name"])
            if not rows:
                self.ui.die("%s has no hosts." % lab["name"], "See it: deckhand labels \"%s\"" % lab["name"])
            hosts += [host_info(r) for r in rows if r.get("id")]
        seen, uniq = set(), []
        for h in hosts:
            if h["id"] not in seen:
                seen.add(h["id"])
                uniq.append(h)
        skipped = [h for h in uniq if h["status"] != "online"] if online_only else []
        uniq = [h for h in uniq if h not in skipped]
        if len(uniq) > MAX_HOSTS:
            self.ui.die("That is %d hosts; deckhand %s at most %d at once." % (len(uniq), verb, MAX_HOSTS),
                        "Use a smaller label or list, or --online-only. For a whole fleet, use Fleet's batch run (Scripts page).")
        kinds = {_os_kind(h) for h in uniq}
        if same_os and len(kinds) > 1:
            self.ui.die("These hosts mix Windows and Mac/Linux; one script can't run on both.",
                        "Windows: %s" % names([h for h in uniq if _os_kind(h) == "windows"]),
                        "Mac/Linux: %s" % names([h for h in uniq if _os_kind(h) != "windows"]),
                        "Run them in two goes.")
        return uniq, skipped
