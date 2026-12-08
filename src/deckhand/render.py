"""render.py - turns Fleet API JSON into terminal output for deckhand.

Ported from the bash version's lib/render.py. Each function takes parsed JSON instead of
reading stdin. Colors only when setup(color=True); symbols fall back to ASCII when utf8 is
off. Tables become plain tab-separated rows when stdout is not a terminal, so they pipe
cleanly into grep/cut/findstr.
"""
import datetime as dt
import json
import os
import re
import sys
import unicodedata

COLOR = False
UTF8 = True
FLEET_URL = ""  # set by setup()
SYM = {}


def setup(color, utf8, fleet_url):
    global COLOR, UTF8, FLEET_URL, SYM
    COLOR, UTF8, FLEET_URL = color, utf8, fleet_url.rstrip("/")
    SYM.clear()
    SYM.update({
        "ok": "✔" if UTF8 else "ok", "err": "✖" if UTF8 else "x", "warn": "⚠" if UTF8 else "!",
        "on": "●" if UTF8 else "*", "off": "○" if UTF8 else "o", "ell": "…" if UTF8 else "...",
        "dot": "·" if UTF8 else "|",
    })


setup(False, True, FLEET_URL)

def sgr(code, text):
    return "\033[%sm%s\033[0m" % (code, text) if COLOR and text else text


def bold(t): return sgr("1", t)
def dim(t): return sgr("2", t)
def red(t): return sgr("31", t)
def green(t): return sgr("32", t)
def yellow(t): return sgr("33", t)
def cyan(t): return sgr("36", t)





def v(x, default="-"):
    if x is None or x == "" or x == []:
        return default
    return str(x)


def width(s):
    w = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def trunc(s, w):
    if width(s) <= w:
        return s
    ell = SYM["ell"]
    out = ""
    for ch in s:
        if width(out + ch) > w - width(ell):
            break
        out += ch
    return out + ell


def parse_ts(ts):
    """Fleet's RFC 3339 times (any number of fraction digits) -> aware datetime, or None.
    Python 3.9's fromisoformat only takes 0, 3 or 6 fraction digits and no 'Z'."""
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:?\d\d)?$", ts or "")
    if not m:
        return None
    frac = (m.group(2) or "0")[:6].ljust(6, "0")
    tz = m.group(3) or "Z"
    tz = "+00:00" if tz == "Z" else (tz if ":" in tz else tz[:3] + ":" + tz[3:])
    try:
        return dt.datetime.fromisoformat("%s.%s%s" % (m.group(1), frac, tz))
    except ValueError:
        return None


def ago(ts):
    """'2026-11-09T14:03:00Z' -> '3m ago'."""
    if not ts or ts.startswith("0001") or ts.startswith("1970"):
        return "never"
    t = parse_ts(ts)
    if t is None:
        return ts
    s = int((dt.datetime.now(dt.timezone.utc) - t).total_seconds())
    if s < 0:
        s = 0
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n:
            return "%d%s ago" % (s // n, unit)
    return "just now"


def local_time(ts):
    t = parse_ts(ts)
    if t is None or t.year < 1971:
        return "-"
    return t.astimezone().strftime("%Y-%m-%d %H:%M")


STATUS_COLORS = {
    "online": green, "offline": dim, "pass": green, "passing": green, "yes": green, "on": green,
    "fail": red, "failing": red, "no": yellow, "off": yellow, "missing": dim,
    "dynamic": cyan, "manual": yellow, "builtin": dim, "read-only": green, "changes pc": yellow,
    "installed": green, "pending install": yellow, "failed install": red, "not installed": dim,
    "ran": green, "error": red, "pending": yellow, "never run": dim,
}


def table(headers, rows, flex=None, footer=""):
    """Prints rows. TTY: aligned, colored, fitted to the terminal. Else TSV, no header."""
    rows = [[v(c) for c in r] for r in rows]
    if not sys.stdout.isatty() and os.environ.get("DECKHAND_FORCE_TABLE") != "1":
        for r in rows:
            print("\t".join(c.replace("\t", " ") for c in r))
        return
    if not rows:
        return
    try:
        cols = int(os.environ.get("COLUMNS") or os.get_terminal_size().columns)
    except (OSError, ValueError):
        cols = 100
    w = [max([width(h)] + [width(r[i]) for r in rows]) for i, h in enumerate(headers)]
    gap = 2
    total = sum(w) + gap * (len(w) - 1) + 2
    if total > cols:
        i = flex if flex is not None else max(range(len(w)), key=lambda k: w[k])
        w[i] = max(8, w[i] - (total - cols))
    pad = lambda s, n: s + " " * max(0, n - width(s))
    hdr = [pad(h.upper(), w[i]) if i < len(headers) - 1 else h.upper() for i, h in enumerate(headers)]
    print("  " + dim((" " * gap).join(hdr)))
    for r in rows:
        cells = []
        for i, c in enumerate(r):
            t = trunc(c, w[i])
            if i < len(r) - 1:
                t = pad(t, w[i])
            f = STATUS_COLORS.get(c.strip().lower())
            if i == 0:
                t = bold(t)
            elif f:
                t = f(t)
            elif c == "-":
                t = dim(t)
            cells.append(t)
        print("  " + (" " * gap).join(cells).rstrip())
    if footer:
        print("  " + dim(footer))


# ---------------------------------------------------------------- commands
def cmd_errors(d):
    parts = []
    for e in d.get("errors") or []:
        r = e.get("reason") or ""
        n = e.get("name") or ""
        parts.append(r if n in ("", "base") else "%s: %s" % (n, r))
    if not parts and d.get("message"):
        parts.append(d["message"])
    print("; ".join(p for p in parts if p))


def team_name(h):
    return h.get("fleet_name") or h.get("team_name") or "Unassigned"


def team_id(h):
    t = h.get("fleet_id")
    if t is None:
        t = h.get("team_id")
    return 0 if t is None else t


def host_name(h):
    return h.get("display_name") or h.get("computer_name") or h.get("hostname") or "?"


def cmd_host_brief(d):
    h = d.get("host") or {}
    if not h.get("id"):
        sys.exit(1)
    fields = [h["id"], host_name(h), team_id(h), team_name(h), h.get("status"), h.get("platform")]
    print("\t".join(v(f).replace("\t", " ") for f in fields))


def cmd_host_ids(d):
    for h in d.get("hosts") or []:
        print("%s\t%s" % (h.get("id"), host_name(h)))


def user_of(h):
    for u in h.get("end_users") or []:
        e = u.get("idp_username") or ""
        if e:
            return e
    for m in h.get("device_mapping") or []:
        if m.get("email"):
            return m["email"]
    return ""


def os_of(h):
    name, ver = h.get("os_name") or "", h.get("os_version") or ""  # Fleet 5 splits them; Fleet 4 has it all in os_version
    if name and not ver.startswith(name):
        return ("%s %s" % (name, ver)).strip()
    return ver or name or h.get("platform") or ""


def cmd_hosts_table(d):
    hosts = d.get("hosts") or []
    rows = []
    for h in hosts:
        rows.append([host_name(h), h.get("hardware_serial"), os_of(h), team_name(h),
                     h.get("status"), ago(h.get("seen_time")), user_of(h)])
    table(["Name", "Serial", "OS", "Fleet", "Status", "Last seen", "User"], rows, flex=2)


def cmd_host_names(d):
    for h in d.get("hosts") or []:
        print(host_name(h))


def gb(x):
    try:
        return "%.0f GB" % float(x)
    except (TypeError, ValueError):
        return "-"


def cmd_host_card(d, argv):
    show_all = "--all" in argv
    h = d.get("host") or {}
    out = []
    kv = lambda k, val: out.append("  %s %s" % (dim(k.ljust(12)), val))
    st = h.get("status") or "unknown"
    badge = green(SYM["on"] + " online") if st == "online" else dim(SYM["off"] + " " + st)
    out.append("")
    out.append("%s  %s" % (bold(host_name(h)), badge))
    kv("Serial", v(h.get("hardware_serial")))
    model = " ".join(x for x in (h.get("hardware_vendor"), h.get("hardware_model")) if x)
    kv("Model", v(model))
    kv("OS", v(os_of(h)) + (dim("  " + h.get("code_name")) if h.get("code_name") else ""))
    kv("Fleet", team_name(h))
    u = user_of(h)
    names = [x.get("idp_full_name") for x in h.get("end_users") or [] if x.get("idp_full_name")]
    kv("User", (u + (dim("  " + names[0]) if names else "")) if u else dim("not mapped"))
    kv("Last seen", "%s  %s" % (ago(h.get("seen_time")), dim(local_time(h.get("seen_time")))))
    ip = v(h.get("primary_ip"))
    if h.get("public_ip"):
        ip += dim("  public " + h["public_ip"])
    kv("IP", ip)
    agent = []
    if h.get("orbit_version"):
        agent.append("fleetd " + h["orbit_version"])
    if h.get("osquery_version"):
        agent.append("osquery " + h["osquery_version"])
    if agent:
        kv("Agent", (" %s " % SYM["dot"]).join(agent))
    mdm = h.get("mdm") or {}
    if mdm:
        m = v(mdm.get("enrollment_status"), "Off")
        if mdm.get("name"):
            m += dim("  " + mdm["name"])
        kv("MDM", m)
    disk = "%s free" % gb(h.get("gigs_disk_space_available"))
    if h.get("percent_disk_space_available") is not None:
        disk += " (%s%%)" % int(h.get("percent_disk_space_available"))
    enc = h.get("disk_encryption_enabled")
    if enc is True:
        disk += "  " + green("encrypted")
    elif enc is False:
        disk += "  " + yellow("not encrypted")
    kv("Disk", disk)

    pols = h.get("policies") or []
    fail = [p for p in pols if p.get("response") == "fail"]
    passing = [p for p in pols if p.get("response") == "pass"]
    pend = len(pols) - len(fail) - len(passing)
    if pols:
        summ = green("%d passing" % len(passing))
        if fail:
            summ += "  " + red("%d failing" % len(fail))
        if pend:
            summ += "  " + dim("%d no answer yet" % pend)
        kv("Policies", summ)
        for p in fail:
            crit = yellow(" (critical)") if p.get("critical") else ""
            out.append("  %s %s %s%s" % (" " * 12, red(SYM["err"]), p.get("name"), crit))
    labels = h.get("labels") or []
    named = [l.get("name") for l in labels if show_all or l.get("label_type") != "builtin"]
    if named:
        shown = named if show_all or len(named) <= 8 else named[:8]
        extra = "" if len(shown) == len(named) else dim("  +%d more (--all)" % (len(named) - len(shown)))
        kv("Labels", ", ".join(sorted(shown, key=str.lower)) + extra)
    kv("Link", cyan("%s/hosts/%s" % (FLEET_URL, h.get("id"))))
    out.append("")
    print("\n".join(out))


def cmd_team_find(d, argv):
    want = argv[0].lower()
    teams = d.get("fleets") or d.get("teams") or []
    exact = [t for t in teams if (t.get("name") or "").lower() == want]
    part = [t for t in teams if want in (t.get("name") or "").lower()]
    pick = exact or part
    if len(pick) == 1:
        print("%s\t%s" % (pick[0]["id"], pick[0]["name"]))
    elif not pick:
        print("ERR:Fleets: " + ", ".join(t.get("name", "?") for t in teams))
    else:
        print("ERR:It matches " + ", ".join(t.get("name", "?") for t in pick) + ". Be more specific.")


def cmd_labels_table(d, argv):
    show_all = "--all" in argv
    labels = d.get("labels") or []
    rows = []
    for l in sorted(labels, key=lambda x: (x.get("name") or "").lower()):
        if l.get("label_type") == "builtin" and not show_all:
            continue
        kind = l.get("label_type") if l.get("label_type") == "builtin" else (l.get("label_membership_type") or "dynamic")
        rows.append([l.get("name"), kind, l.get("host_count"), l.get("id"), (l.get("description") or "").replace("\n", " ")])
    table(["Label", "Type", "Hosts", "ID", "Description"], rows, flex=4)


def cmd_label_find(d, argv):
    want = argv[0].lower()
    labels = d.get("labels") or []
    exact = [l for l in labels if (l.get("name") or "").lower() == want]
    part = [l for l in labels if want in (l.get("name") or "").lower()]
    pick = exact or part
    if len(pick) == 1:
        print("%s\t%s" % (pick[0]["id"], pick[0]["name"]))
    elif not pick:
        print("ERR:none")
    else:
        print("ERR:" + ", ".join(sorted(l.get("name", "?") for l in pick)))


def cmd_scripts_table(d):
    scripts = d.get("scripts") or []
    rows = [[s.get("name"), ago(s.get("updated_at")), s.get("id")] for s in sorted(scripts, key=lambda x: (x.get("name") or "").lower())]
    table(["Script", "Updated", "ID"], rows, flex=0)


def cmd_host_scripts_table(d):
    scripts = d.get("scripts") or []
    rows = []
    for x in sorted(scripts, key=lambda y: (y.get("name") or "").lower()):
        last = x.get("last_execution") or {}
        st = last.get("status") or ""
        shown = st if last else "never run"  # colored by STATUS_COLORS in table()
        rows.append([x.get("name"), shown, ago(last.get("executed_at")) if last else "-", x.get("script_id")])
    table(["Script", "Last run", "When", "ID"], rows, flex=0,
          footer="%d script%s" % (len(rows), "" if len(rows) == 1 else "s"))


def cmd_run_body(argv):
    host_id, mode, val = int(argv[0]), argv[1], argv[2]
    body = {"host_id": host_id}
    if mode == "file":
        with open(val, encoding="utf-8-sig") as f:
            body["script_contents"] = f.read()
    else:
        body["script_name"] = val
        body["fleet_id"] = int(argv[3])
    print(json.dumps(body))


def cmd_run_result(d):
    """Line 1: status summary for bash (tab-separated); then the script output."""
    r = d
    output = r.get("output")
    code = r.get("exit_code")
    timeout = bool(r.get("host_timeout"))
    msg = r.get("message") or ""
    # First line: machine-readable summary for the bash side.
    print("%s\t%s\t%s\t%s\t%s" % ("timeout" if timeout else "done", "-" if code is None else code,
                                  r.get("execution_id") or "-", len(output or ""), (msg or "-").replace("\n", " ").replace("\t", " ")))
    sys.stdout.write(output or "")


def cmd_me(d):
    u = d.get("user") or {}
    role = u.get("global_role")
    if not role:
        teams = u.get("fleets") or u.get("teams") or []
        role = ", ".join("%s on %s" % (t.get("role"), t.get("name")) for t in teams) or "no role"
    print("%s\t%s" % (u.get("name") or u.get("email") or "?", role))


def cmd_version(d):
    print(d.get("version") or "?")


# ---------------------------------------------------------------- host software (install)
def _sw_name(t):
    return t.get("display_name") or t.get("name") or "?"


def _sw_pkg(t):
    return t.get("software_package") or t.get("app_store_app") or {}


def cmd_hostsw_find(d, argv):
    want = argv[0].strip().lower()
    titles = d.get("software") or []
    names = lambda t: {(t.get("display_name") or "").lower(), (t.get("name") or "").lower(), (_sw_pkg(t).get("name") or "").lower()} - {""}
    exact = [t for t in titles if want in names(t)]
    part = [t for t in titles if any(want in n for n in names(t))]
    pick = exact or part
    if len(pick) == 1:
        t = pick[0]
        p = _sw_pkg(t)
        print("\t".join(v(x).replace("\t", " ") for x in (t.get("id"), _sw_name(t), p.get("version"), t.get("status") or "-",
                                                       p.get("name") or p.get("app_store_id"), "app" if t.get("app_store_app") else "package")))
    elif not pick:
        print("ERR:none")
    else:
        print("ERR:" + ", ".join(sorted(_sw_name(t) for t in pick)))


def cmd_hostsw_table(d):
    titles = d.get("software") or []
    rows = []
    for t in sorted(titles, key=lambda x: _sw_name(x).lower()):
        p = _sw_pkg(t)
        st = (t.get("status") or "").replace("_", " ") or "not installed"
        if not t.get("status") and t.get("installed_versions"):
            st = "installed"
        rows.append([_sw_name(t), p.get("version"), st, "yes" if p.get("self_service") else "-", t.get("id")])
    table(["Software", "Version", "Status", "Self-service", "ID"], rows, flex=0,
          footer="%d available to install on this host" % len(rows))


def cmd_hostsw_status(d, argv):
    """Status of one title on the host: 'status<TAB>install_uuid'."""
    tid = int(argv[0])
    for t in d.get("software") or []:
        if t.get("id") == tid:
            last = (_sw_pkg(t).get("last_install") or {})
            print("%s\t%s" % (t.get("status") or "-", last.get("install_uuid") or "-"))
            return
    print("-\t-")


def cmd_install_result(d):
    r = d.get("results") or {}
    print("%s\t%s" % (r.get("status") or "-", (r.get("software_package") or "-").replace("\t", " ")))
    parts = []
    for label, key in (("Pre-install check", "pre_install_query_output"), ("Install script", "output"),
                       ("Post-install script", "post_install_script_output")):
        out = (r.get(key) or "").rstrip()
        if out:
            parts.append("# " + label + "\n" + out)
    sys.stdout.write("\n\n".join(parts))


def cmd_refetch_state(d):
    h = d.get("host") or {}
    print("%s\t%s\t%s" % ("yes" if h.get("refetch_requested") else "no", h.get("detail_updated_at") or "-",
                          ago(h.get("detail_updated_at"))))



# ---------------------------------------------------------------- diag output format
# Diag scripts print "  PASS  <check>  <detail>" (FAIL, WARN, INFO too), section titles
# on their own unindented lines, and a last "RESULT: PASS|FAIL ..." line. Color those;
# leave any other output untouched.
_TAG = re.compile(r"^(\s*)(PASS|FAIL|WARN|INFO)(\s{2}.*)$")


def diag_color(text):
    """Colors diag output (PASS/FAIL/WARN/INFO lines, RESULT line); other text is returned untouched."""
    lines = text.split("\n")
    if not any(_TAG.match(l) for l in lines):
        return text
    paint = {"PASS": green, "FAIL": lambda t: bold(red(t)), "WARN": yellow, "INFO": dim}
    out = []
    for i, l in enumerate(lines):
        m = _TAG.match(l)
        if m:
            tag = m.group(2)
            rest = m.group(3)
            out.append(m.group(1) + paint[tag](tag) + (bold(rest) if tag == "FAIL" else dim(rest) if tag == "INFO" else rest))
        elif l.startswith("RESULT:"):
            out.append(bold(green(l)) if "RESULT: PASS" in l else bold(red(l)))
        elif l and not l[0].isspace() and i > 0:
            out.append(bold(l))
        else:
            out.append(l)
    return "\n".join(out)
