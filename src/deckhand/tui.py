"""deckhand tui - a full-screen host browser for Fleet, built with Textual.

Started by `deckhand tui` (Textual is the optional [tui] extra). Every Fleet read goes
through the deckhand CLI itself (`python -m deckhand ... --json`), in the same Python.

This file never sees the API token and never calls Fleet itself. Anything that
changes a PC (install, run, diag) leaves the screen and runs the normal deckhand
command, so the host card and its [y/N] prompt stay the only way to say yes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.command import DiscoveryHit, Hit, Hits, Provider
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.suggester import SuggestFromList
from textual.widgets import (DataTable, Footer, Header, Input, Label, OptionList, Select,
                             Static, TabbedContent, TabPane)
from textual.widgets.option_list import Option

from . import __version__
from .render import full_name_of, os_of, user_of

BIN = [sys.executable, "-m", "deckhand"]
CACHE_DIR = Path.home() / "deckhand/.cache"  # set by main()
STATE_FILE = CACHE_DIR / "tui.json"
VERSION = __version__
FLEET_URL = ""  # set by main()
HOST_LIMIT = 500
ANY = "__any__"


# --------------------------------------------------------------------------- helpers
class CliError(Exception):
    """A deckhand command failed. The message is its own error text."""


def cli(*args: str, timeout: int = 120) -> str:
    """Run `deckhand -q --no-color <args>` and return stdout. Raises CliError with
    deckhand's own message on failure: no retries, no fallbacks."""
    env = dict(os.environ, NO_COLOR="1", DECKHAND_NO_SPINNER="1")
    try:
        p = subprocess.run([*BIN, "-q", "--no-color", *args], capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        raise CliError("deckhand %s did not finish in %ds." % (args[0], timeout)) from None
    except OSError as e:
        raise CliError("Could not start deckhand (%s): %s" % (" ".join(BIN), e)) from e
    if p.returncode != 0:
        msg = "\n".join(l.strip() for l in p.stderr.strip().splitlines() if l.strip())
        raise CliError(msg or "deckhand %s failed (exit %d)." % (args[0], p.returncode))
    return p.stdout


def cli_json(*args: str, timeout: int = 120) -> dict:
    out = cli(*args, "--json", timeout=timeout)
    try:
        env = json.loads(out)
    except ValueError:
        raise CliError("deckhand %s --json did not return JSON." % args[0]) from None
    if not isinstance(env, dict) or env.get("deckhand") != 1 or "data" not in env:
        raise CliError("deckhand %s --json sent an answer this TUI does not know (expected {\"deckhand\": 1, ...})." % args[0])
    return env["data"]


def name_of(h: dict) -> str:
    return h.get("display_name") or h.get("computer_name") or h.get("hostname") or "?"


def ident_of(h: dict) -> str:
    """What to pass to deckhand: serial first (unique), then UUID, then name."""
    return h.get("hardware_serial") or h.get("uuid") or name_of(h)


def team_of(h: dict) -> str:
    return h.get("fleet_name") or h.get("team_name") or "Unassigned"


def parse_ts(ts):
    if not ts or str(ts).startswith("0001"):
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None


def ago(ts) -> str:
    t = parse_ts(ts)
    if not t:
        return "-"
    s = int((datetime.now(timezone.utc) - t).total_seconds())
    if s < 60:
        return "just now"
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n:
            return "%d%s ago" % (s // n, unit)
    return "-"


def local_time(ts) -> str:
    t = parse_ts(ts)
    return t.astimezone().strftime("%a %b %d %H:%M") if t else ""


def dur(secs: float) -> str:
    secs = int(secs)
    return "%dm %02ds" % (secs // 60, secs % 60) if secs >= 60 else "%ds" % secs


def status_text(st: str) -> Text:
    if st == "online":
        return Text("● online", style="green")
    return Text("○ " + (st or "unknown"), style="dim")


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(d: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(d))
    except OSError:
        pass  # remembering the last filter is a convenience only


def cache_names(names) -> None:
    """Add host names to deckhand's completion cache (names only)."""
    f = CACHE_DIR / "hosts"
    try:
        old = set(f.read_text().split("\n")) if f.exists() else set()
        new = sorted((old | set(names)) - {""})
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        f.write_text("\n".join(new) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- pick dialog
class PickScreen(ModalScreen):
    """A list to pick one item from. Dismisses with the item's id, or None."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    PickScreen { align: center middle; }
    PickScreen > Vertical { width: 80%; max-width: 100; height: auto; max-height: 80%;
                            border: solid $primary; background: $surface; padding: 0 1; }
    PickScreen Label { padding: 1 0 0 0; }
    PickScreen .hint { color: $text-muted; padding: 0 0 1 0; }
    PickScreen OptionList { height: auto; max-height: 24; border: none; }
    """

    def __init__(self, title: str, hint: str, options: list[tuple[str, str]]):
        super().__init__()
        self.title_text, self.hint, self.options = title, hint, options

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(Text(self.title_text, style="bold"))
            yield Label(self.hint, classes="hint")
            yield OptionList(*[Option(label, id=oid) for oid, label in self.options])

    @on(OptionList.OptionSelected)
    def picked(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)


# --------------------------------------------------------------------------- Ctrl+P: jump to a host
class HostCommands(Provider):
    """Command palette entries: 'Go to <host>' for every loaded host."""

    def _items(self):
        app = self.app
        return [(name_of(h), h) for h in getattr(app, "hosts", [])]

    async def discover(self) -> Hits:
        for name, h in self._items()[:20]:
            yield DiscoveryHit("Go to host " + name, self._go(h), help=self._help(h))

    async def search(self, query: str) -> Hits:
        m = self.matcher(query)
        for name, h in self._items():
            text = "Go to host %s %s" % (name, h.get("hardware_serial") or "")
            score = m.match(text)
            if score > 0:
                yield Hit(score, m.highlight("Go to host " + name), self._go(h), help=self._help(h))

    def _help(self, h):
        return " · ".join(x for x in (h.get("hardware_serial"), team_of(h), h.get("status"), user_of(h)) if x)

    def _go(self, h):
        return lambda: self.app.go_to_host(h)


# --------------------------------------------------------------------------- the app
class DeckhandTui(App):
    TITLE = "deckhand"
    SUB_TITLE = FLEET_URL.replace("https://", "")
    COMMANDS = App.COMMANDS | {HostCommands}

    CSS = """
    #filters { height: 3; }
    #search { width: 1fr; }
    #fleet { width: 26; }
    #status { width: 20; }
    #hosts { height: 45%; border: solid $panel; }
    #hosts:focus { border: solid $primary; }
    #detail { height: 1fr; }
    #summary { padding: 0 1; }
    TabPane DataTable { height: 1fr; }
    .note { color: $text-muted; padding: 0 1; height: auto; }
    #jobs { height: 1; padding: 0 1; color: $warning; }
    """

    BINDINGS = [
        Binding("slash", "focus_search", "Filter"),
        Binding("r", "refetch", "Refetch"),
        Binding("i", "install", "Install"),
        Binding("x", "run_script", "Run script"),
        Binding("d", "diag", "Diag"),
        Binding("o", "open", "Open in Fleet"),
        Binding("f5", "reload", "Reload"),
        Binding("q", "quit", "Quit"),
        Binding("escape", "focus_hosts", show=False),
    ]

    def __init__(self):
        super().__init__()
        self.hosts: list[dict] = []
        self.shown: list[dict] = []
        self.current: dict | None = None      # the selected host's list row
        self.detail: dict = {}                # host JSON, software JSON, scripts JSON
        self.jobs: dict[str, float] = {}      # background job label -> start time
        self.state = load_state()
        self._detail_timer = None

    # ---------------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="filters"):
            yield Input(value=self.state.get("query", ""), id="search",
                        placeholder="Filter by name, serial, user, OS, IP  (Enter searches all of Fleet)")
            yield Select([], prompt="Any fleet", id="fleet")
            yield Select([("Online", "online"), ("Offline", "offline")], prompt="Any status", id="status")
        yield DataTable(id="hosts", cursor_type="row", zebra_stripes=True)
        with TabbedContent(id="detail"):
            with TabPane("Summary", id="tab-summary"):
                yield Static("Pick a host above.", id="summary")
            with TabPane("Policies", id="tab-policies"):
                yield Static("", id="pol-note", classes="note")
                yield DataTable(id="policies", cursor_type="row")
            with TabPane("Software", id="tab-software"):
                yield Static("", id="sw-note", classes="note")
                yield DataTable(id="software", cursor_type="row")
            with TabPane("Labels", id="tab-labels"):
                yield DataTable(id="labels", cursor_type="row")
            with TabPane("Scripts", id="tab-scripts"):
                yield Static("", id="sc-note", classes="note")
                yield DataTable(id="scripts", cursor_type="row")
        yield Static("", id="jobs")
        yield Footer()

    def on_mount(self) -> None:
        t = self.query_one("#hosts", DataTable)
        t.add_columns("Name", "Serial", "OS", "Fleet", "Status", "Last seen", "User")
        self.query_one("#policies", DataTable).add_columns("Policy", "Result", "Critical")
        self.query_one("#software", DataTable).add_columns("Software", "Version", "Status", "Self-service")
        self.query_one("#labels", DataTable).add_columns("Label", "Type")
        self.query_one("#scripts", DataTable).add_columns("Script", "Last run", "When")
        try:
            names = (CACHE_DIR / "hosts").read_text().split()
            self.query_one("#search", Input).suggester = SuggestFromList(names, case_sensitive=False)
        except OSError:
            pass
        self.set_interval(1, self.show_jobs)
        t.focus()
        self.load_hosts(self.state.get("server_query", ""))

    # ---------------------------------------------------------------- host list
    @work(thread=True, exclusive=True, group="hosts")
    def load_hosts(self, server_query: str = "") -> None:
        args = ["hosts", "--limit", str(HOST_LIMIT)]
        if server_query:
            args.insert(1, server_query)
        # No loading overlay on the list: it would take keyboard focus away from it.
        label = "Loading hosts" + (" matching '%s'" % server_query if server_query else "")
        self.jobs[label] = time.time()
        try:
            data = cli_json(*args)
        except CliError as e:
            self.jobs.pop(label, None)
            self.call_from_thread(self.notify, str(e), title="Could not load hosts", severity="error", timeout=15)
            return
        self.jobs.pop(label, None)
        self.call_from_thread(self.hosts_loaded, data.get("hosts") or [], server_query)

    def hosts_loaded(self, hosts: list[dict], server_query: str) -> None:
        self.hosts = hosts
        self.state["server_query"] = server_query
        names = [name_of(h) for h in hosts]
        cache_names(names)
        self.query_one("#search", Input).suggester = SuggestFromList(
            sorted(set(names) | {h.get("hardware_serial") for h in hosts if h.get("hardware_serial")}),
            case_sensitive=False)
        fleets = sorted({team_of(h) for h in hosts}, key=str.lower)
        sel = self.query_one("#fleet", Select)
        keep = self.state.get("fleet")
        sel.set_options([(f, f) for f in fleets])
        if keep in fleets:
            sel.value = keep
        st = self.state.get("status")
        if st in ("online", "offline"):
            self.query_one("#status", Select).value = st
        self.apply_filter()
        where = ("matching '%s' " % server_query) if server_query else ""
        if len(hosts) >= HOST_LIMIT:
            self.notify("Showing the first %d hosts %sin Fleet. Type a search and press Enter to narrow it."
                        % (HOST_LIMIT, where), timeout=8)
        else:
            self.sub_title = "%s · %d host%s %s" % (FLEET_URL.replace("https://", ""), len(hosts),
                                                     "" if len(hosts) == 1 else "s", where.strip())

    def apply_filter(self) -> None:
        q = self.query_one("#search", Input).value.strip().lower()
        # A Select with nothing picked holds a non-string marker (Select.BLANK / NULL by version).
        fleet = self.query_one("#fleet", Select).value
        fleet = fleet if isinstance(fleet, str) else None
        status = self.query_one("#status", Select).value
        status = status if isinstance(status, str) else None
        self.state.update(query=q, fleet=fleet, status=status)
        out = []
        for h in self.hosts:
            if fleet and team_of(h) != fleet:
                continue
            if status and (h.get("status") or "") != status:
                continue
            if q:
                hay = " ".join(str(x) for x in (name_of(h), h.get("hardware_serial"), user_of(h), full_name_of(h), os_of(h),
                                                  team_of(h), h.get("primary_ip"), h.get("hostname")) if x).lower()
                if q not in hay:
                    continue
            out.append(h)
        self.shown = out
        t = self.query_one("#hosts", DataTable)
        t.clear()
        for h in out:
            t.add_row(Text(name_of(h), style="bold"), h.get("hardware_serial") or "-", os_of(h) or "-",
                      team_of(h), status_text(h.get("status") or ""), ago(h.get("seen_time")),
                      user_of(h) or Text("not mapped", style="dim"), key=str(h.get("id")))
        last = self.state.get("host")
        if last:
            for i, h in enumerate(out):
                if str(h.get("id")) == str(last):
                    t.move_cursor(row=i)
                    break
        if not out:
            self.show_detail_empty("No hosts match the filter." if self.hosts else "No hosts.")

    @on(Input.Changed, "#search")
    def search_changed(self) -> None:
        self.apply_filter()

    @on(Input.Submitted, "#search")
    def search_submitted(self, event: Input.Submitted) -> None:
        """Enter: ask Fleet (its search covers every host, not just the loaded ones)."""
        q = event.value.strip()
        self.query_one("#search", Input).value = ""
        self.load_hosts(q)
        self.query_one("#hosts").focus()

    @on(Select.Changed)
    def select_changed(self) -> None:
        self.apply_filter()

    @on(DataTable.RowHighlighted, "#hosts")
    def host_highlighted(self, event: DataTable.RowHighlighted) -> None:
        hid = event.row_key.value if event.row_key else None
        h = next((x for x in self.shown if str(x.get("id")) == hid), None)
        if not h:
            return
        self.current = h
        self.state["host"] = h.get("id")
        if self._detail_timer:
            self._detail_timer.stop()
        # Wait a moment so scrolling through the list does not fire a call per row.
        self._detail_timer = self.set_timer(0.35, lambda: self.load_detail(h))

    @on(DataTable.RowSelected, "#hosts")
    def host_selected(self) -> None:
        self.query_one("#detail", TabbedContent).focus()

    # ---------------------------------------------------------------- host detail
    def show_detail_empty(self, msg: str) -> None:
        self.query_one("#summary", Static).update(msg)
        for t in ("#policies", "#software", "#labels", "#scripts"):
            self.query_one(t, DataTable).clear()

    @work(thread=True, exclusive=True, group="detail")
    def load_detail(self, h: dict) -> None:
        ident = ident_of(h)
        self.call_from_thread(self.query_one("#summary", Static).update,
                              Text("Loading %s..." % name_of(h), style="dim"))
        result = {}
        for key, args in (("host", ("host", ident)), ("software", ("install", ident, "--list")),
                          ("scripts", ("scripts", "--host", ident))):
            try:
                result[key] = cli_json(*args)
            except CliError as e:
                result[key] = e
        if self.current is h:
            self.call_from_thread(self.detail_loaded, h, result)

    def detail_loaded(self, row: dict, result: dict) -> None:
        self.detail = result
        hd = result.get("host")
        if isinstance(hd, CliError):
            self.show_detail_empty("")
            self.query_one("#summary", Static).update(Text("Could not load %s:\n%s" % (name_of(row), hd), style="red"))
            return
        h = hd.get("host") or {}
        self.fill_summary(h)
        self.fill_policies(h)
        self.fill_labels(h)
        self.fill_software(result.get("software"))
        self.fill_scripts(result.get("scripts"))

    def fill_summary(self, h: dict) -> None:
        t = Text()

        def kv(k, val, style=""):
            t.append("  %-12s " % k, style="dim")
            t.append(val if isinstance(val, Text) else Text(str(val), style=style))
            t.append("\n")

        t.append(name_of(h), style="bold")
        t.append("  ")
        t.append(status_text(h.get("status") or ""))
        t.append("\n")
        kv("Serial", h.get("hardware_serial") or "-")
        kv("Model", " ".join(x for x in (h.get("hardware_vendor"), h.get("hardware_model")) if x) or "-")
        kv("OS", os_of(h) or "-")
        kv("Fleet", team_of(h))
        u, full = user_of(h), full_name_of(h)
        kv("User", Text.assemble(u, ("  " + full, "dim")) if u and full else (u or Text("not mapped", style="dim")))
        kv("Last seen", "%s  %s" % (ago(h.get("seen_time")), local_time(h.get("seen_time"))))
        kv("IP", h.get("primary_ip") or "-")
        agent = " · ".join(x for x in (("fleetd " + h["orbit_version"]) if h.get("orbit_version") else "",
                                       ("osquery " + h["osquery_version"]) if h.get("osquery_version") else "") if x)
        if agent:
            kv("Agent", agent)
        mdm = h.get("mdm") or {}
        if mdm:
            kv("MDM", (mdm.get("enrollment_status") or "Off") + ("  " + mdm["name"] if mdm.get("name") else ""))
        disk = Text("%s GB free" % (int(h["gigs_disk_space_available"]) if h.get("gigs_disk_space_available") is not None else "-"))
        if h.get("disk_encryption_enabled") is True:
            disk.append("  encrypted", style="green")
        elif h.get("disk_encryption_enabled") is False:
            disk.append("  not encrypted", style="yellow")
        kv("Disk", disk)
        pols = h.get("policies") or []
        fail = sum(1 for p in pols if p.get("response") == "fail")
        ok = sum(1 for p in pols if p.get("response") == "pass")
        ps = Text("%d passing" % ok, style="green")
        if fail:
            ps.append("  %d failing" % fail, style="red")
        if len(pols) - ok - fail:
            ps.append("  %d no answer yet" % (len(pols) - ok - fail), style="dim")
        kv("Policies", ps if pols else Text("none", style="dim"))
        kv("Link", Text("%s/hosts/%s" % (FLEET_URL, h.get("id")), style="cyan"))
        self.query_one("#summary", Static).update(t)

    def fill_policies(self, h: dict) -> None:
        t = self.query_one("#policies", DataTable)
        t.clear()
        pols = h.get("policies") or []
        order = {"fail": 0, "": 1, "pass": 2}
        for p in sorted(pols, key=lambda p: (order.get(p.get("response") or "", 1), (p.get("name") or "").lower())):
            r = p.get("response") or ""
            res = {"pass": Text("✔ pass", style="green"), "fail": Text("✖ fail", style="red")}.get(r, Text("no answer yet", style="dim"))
            t.add_row(p.get("name") or "?", res, Text("critical", style="yellow") if p.get("critical") else "")
        self.query_one("#pol-note", Static).update(
            "%d polic%s, failing first." % (len(pols), "y" if len(pols) == 1 else "ies") if pols else "No policies apply to this host.")

    def fill_labels(self, h: dict) -> None:
        t = self.query_one("#labels", DataTable)
        t.clear()
        for l in sorted(h.get("labels") or [], key=lambda l: (l.get("label_type") == "builtin", (l.get("name") or "").lower())):
            kind = "built-in" if l.get("label_type") == "builtin" else (l.get("label_membership_type") or "dynamic")
            t.add_row(l.get("name") or "?", Text(kind, style="dim") if kind == "built-in" else kind)

    def fill_software(self, sw) -> None:
        t = self.query_one("#software", DataTable)
        t.clear()
        note = self.query_one("#sw-note", Static)
        if isinstance(sw, CliError):
            note.update(Text("Could not load software: %s" % sw, style="red"))
            return
        titles = (sw or {}).get("software") or []
        for x in sorted(titles, key=lambda x: (x.get("display_name") or x.get("name") or "").lower()):
            pkg = x.get("package") or x.get("software_package") or x.get("app_store_app") or {}
            st = x.get("status") or ("installed" if x.get("installed_versions") else "")
            style = {"installed": "green", "failed_install": "red", "pending_install": "yellow"}.get(st, "dim")
            t.add_row(x.get("display_name") or x.get("name") or "?", pkg.get("version") or "-",
                      Text((st or "not installed").replace("_", " "), style=style), "yes" if pkg.get("self_service") else "-",
                      key=str(x.get("id")))
        note.update("%d package%s Fleet offers this host. Press i to install one." % (len(titles), "" if len(titles) == 1 else "s"))

    def fill_scripts(self, sc) -> None:
        t = self.query_one("#scripts", DataTable)
        t.clear()
        note = self.query_one("#sc-note", Static)
        if isinstance(sc, CliError):
            note.update(Text("Could not load scripts: %s" % sc, style="red"))
            return
        scripts = (sc or {}).get("scripts") or []
        for x in sorted(scripts, key=lambda x: (x.get("name") or "").lower()):
            last = x.get("last_execution") or {}
            st = last.get("status") or ""
            shown = {"ran": Text("ran", style="green"), "error": Text("error", style="red"),
                     "pending": Text("pending", style="yellow")}.get(st, Text("never run" if not last else st, style="dim"))
            t.add_row(x.get("name") or "?", shown, ago(last.get("executed_at")) if last else "-")
        note.update("%d script%s in this host's fleet. Press x to run one." % (len(scripts), "" if len(scripts) == 1 else "s"))

    # ---------------------------------------------------------------- background jobs
    def show_jobs(self) -> None:
        now = time.time()
        txt = "   ".join("⟳ %s  %s" % (k, dur(now - t0)) for k, t0 in self.jobs.items())
        self.query_one("#jobs", Static).update(txt)

    def need_host(self) -> dict | None:
        if not self.current:
            self.notify("Pick a host first.", severity="warning")
        return self.current

    def action_refetch(self) -> None:
        h = self.need_host()
        if h:
            self.refetch(h)

    @work(thread=True, group="jobs")
    def refetch(self, h: dict) -> None:
        """Refetch is harmless (no prompt in the CLI either); it waits in the background."""
        label = "Refetch %s" % name_of(h)
        if label in self.jobs:
            self.call_from_thread(self.notify, "%s is already running." % label)
            return
        self.jobs[label] = time.time()
        try:
            cli("refetch", ident_of(h), timeout=240)
            msg, sev = "%s reported back with fresh data." % name_of(h), "information"
            if (h.get("status") or "") != "online":
                msg = "%s is %s. It sends fresh data when it comes back online." % (name_of(h), h.get("status"))
        except CliError as e:
            msg, sev = str(e), "warning"
        finally:
            self.jobs.pop(label, None)
        self.call_from_thread(self.notify, msg, title="Refetch", severity=sev, timeout=10)
        if self.current is h:
            self.call_from_thread(self.load_detail, h)

    @work(thread=True, group="jobs")
    def watch_install(self, h: dict, title_id: str, name: str) -> None:
        """After an install was queued (and confirmed in the CLI), poll until it finishes."""
        label = "Install %s on %s" % (name, name_of(h))
        self.jobs[label] = time.time()
        deadline = time.time() + 15 * 60
        final, err = None, None
        try:
            while time.time() < deadline:
                time.sleep(10)
                try:
                    sw = cli_json("install", ident_of(h), "--list")
                except CliError as e:
                    err = e
                    break
                t = next((x for x in sw.get("software") or [] if str(x.get("id")) == title_id), None)
                st = (t or {}).get("status") or ""
                if st in ("installed", "failed_install"):
                    final = st
                    break
        finally:
            self.jobs.pop(label, None)
        if err:
            self.call_from_thread(self.notify, "Stopped checking %s: %s" % (label, err), severity="warning", timeout=15)
        elif final == "installed":
            self.call_from_thread(self.notify, "%s installed on %s." % (name, name_of(h)), title="Install", timeout=10)
        elif final:
            self.call_from_thread(self.notify, "%s failed to install on %s. Output: deckhand install %s --list, or the host's Activity in Fleet."
                                  % (name, name_of(h), ident_of(h)), title="Install", severity="error", timeout=20)
        else:
            self.call_from_thread(self.notify, "%s is still pending after 15 minutes. It keeps going in Fleet." % label,
                                  severity="warning", timeout=15)
        if self.current is h:
            self.call_from_thread(self.load_detail, h)

    # ---------------------------------------------------------------- actions that change a PC
    def run_in_terminal(self, args: list[str]) -> int | None:
        """Leave the screen and run a normal deckhand command, prompts and all."""
        try:
            with self.suspend():
                print("\n\033[2m$ deckhand %s\033[0m\n" % " ".join(('"%s"' % a) if " " in a else a for a in args))
                try:
                    rc = subprocess.call([*BIN, *args])
                except KeyboardInterrupt:
                    rc = 130
                try:
                    input("\n\033[2mPress Enter to go back to deckhand tui \033[0m")
                except (EOFError, KeyboardInterrupt):
                    pass
            return rc
        except Exception as e:  # SuspendNotSupported (e.g. inside a test harness)
            self.notify("Could not leave the screen to run deckhand %s: %s" % (args[0], e), severity="error")
            return None

    def action_install(self) -> None:
        h = self.need_host()
        if not h:
            return
        sw = self.detail.get("software")
        if isinstance(sw, CliError) or sw is None:
            self.notify("Software for this host is not loaded%s." % (": %s" % sw if sw else " yet"), severity="warning")
            return
        titles = sorted(sw.get("software") or [], key=lambda x: (x.get("display_name") or x.get("name") or "").lower())
        if not titles:
            self.notify("Fleet offers %s nothing to install." % name_of(h), severity="warning")
            return
        opts = []
        for x in titles:
            pkg = x.get("package") or x.get("software_package") or x.get("app_store_app") or {}
            st = (x.get("status") or ("installed" if x.get("installed_versions") else "not installed")).replace("_", " ")
            opts.append((str(x.get("id")), "%s  %s  (%s)" % (x.get("display_name") or x.get("name"), pkg.get("version") or "", st)))

        def done(tid):
            if not tid:
                return
            t = next(x for x in titles if str(x.get("id")) == tid)
            name = t.get("display_name") or t.get("name")
            rc = self.run_in_terminal(["install", ident_of(h), name, "--no-wait"])
            if rc == 0:
                self.after_install(h, tid, name)

        self.push_screen(PickScreen("Install on %s" % name_of(h),
                                    "Next, deckhand shows the host card and asks y/N. It then runs in the background here.",
                                    opts), done)

    @work(thread=True, group="jobs")
    def after_install(self, h: dict, tid: str, name: str) -> None:
        """The CLI exits 0 both when you said yes and when you said no; Fleet's status tells which."""
        try:
            sw = cli_json("install", ident_of(h), "--list")
        except CliError as e:
            self.call_from_thread(self.notify, "Could not check the install: %s" % e, severity="warning")
            return
        t = next((x for x in sw.get("software") or [] if str(x.get("id")) == tid), None)
        if (t or {}).get("status") == "pending_install":
            self.call_from_thread(self.watch_install, h, tid, name)
        if self.current is h:
            self.call_from_thread(self.load_detail, h)

    def action_run_script(self) -> None:
        h = self.need_host()
        if not h:
            return
        sc = self.detail.get("scripts")
        if isinstance(sc, CliError) or sc is None:
            self.notify("Scripts for this host are not loaded%s." % (": %s" % sc if sc else " yet"), severity="warning")
            return
        names = sorted({x.get("name") for x in sc.get("scripts") or [] if x.get("name")}, key=str.lower)
        if not names:
            self.notify("%s's fleet has no saved scripts." % name_of(h), severity="warning")
            return

        def done(name):
            if name:
                self.run_in_terminal(["run", ident_of(h), "--saved", name])
                self.load_detail(h)

        self.push_screen(PickScreen("Run a saved script on %s" % name_of(h),
                                    "Next, deckhand shows the host card, asks y/N unless the script is read-only, and waits for the output.",
                                    [(n, n) for n in names]), done)

    def action_diag(self) -> None:
        h = self.need_host()
        if h:
            self.run_in_terminal(["diag", ident_of(h)])
            self.load_detail(h)

    def open_url(self, url: str, *, new_tab: bool = True) -> None:
        """Every link the TUI opens goes through `deckhand open --url`, so it lands in
        Microsoft Edge (or $DECKHAND_BROWSER) like the CLI, never the default browser."""
        p = subprocess.run([*BIN, "--no-color", "open", "--url", url], capture_output=True, text=True)
        if p.returncode:
            msg = (p.stderr or p.stdout).strip().splitlines()
            self.notify("Could not open the link: %s" % (msg[0] if msg else url), severity="error", timeout=10)

    def action_open(self) -> None:
        h = self.need_host()
        if h:
            self.open_url("%s/hosts/%s" % (FLEET_URL, h.get("id")))

    def action_doctor(self) -> None:
        self.run_in_terminal(["doctor"])

    # ---------------------------------------------------------------- navigation
    def action_reload(self) -> None:
        self.load_hosts(self.state.get("server_query", ""))

    def action_show_all(self) -> None:
        self.load_hosts("")

    def action_focus_search(self) -> None:
        self.query_one("#search", Input).focus()

    def action_focus_hosts(self) -> None:
        self.query_one("#hosts").focus()

    def go_to_host(self, h: dict) -> None:
        """From Ctrl+P: clear filters that would hide the host, then select it."""
        if h not in self.shown:
            self.query_one("#search", Input).value = ""
            self.query_one("#fleet", Select).clear()
            self.query_one("#status", Select).clear()
            self.apply_filter()
        for i, x in enumerate(self.shown):
            if x is h:
                t = self.query_one("#hosts", DataTable)
                t.move_cursor(row=i)
                t.focus()
                break

    def get_system_commands(self, screen):
        yield from super().get_system_commands(screen)
        name = name_of(self.current) if self.current else "the selected host"
        yield SystemCommand("Refetch " + name, "Ask the host for fresh data (runs in the background)", self.action_refetch)
        yield SystemCommand("Install on " + name, "Pick a package; deckhand asks y/N", self.action_install)
        yield SystemCommand("Run a saved script on " + name, "Pick a script; deckhand asks y/N unless it is read-only", self.action_run_script)
        yield SystemCommand("Run a diagnostic on " + name, "From your diag folder; deckhand asks y/N unless it is read-only", self.action_diag)
        yield SystemCommand("Open %s in Fleet" % name, "In your browser", self.action_open)
        yield SystemCommand("Reload hosts", "Ask Fleet for the host list again (F5)", self.action_reload)
        yield SystemCommand("Show all hosts", "Clear a Fleet search (Enter in the filter box searches)", self.action_show_all)
        yield SystemCommand("Doctor", "Check token, Fleet access and tools (deckhand doctor)", self.action_doctor)

    def on_unmount(self) -> None:
        save_state(self.state)



def main(cfg) -> int:
    global CACHE_DIR, STATE_FILE, FLEET_URL
    CACHE_DIR = Path(cfg.cache_dir)
    STATE_FILE = CACHE_DIR / "tui.json"
    FLEET_URL = cfg.fleet_url
    if cfg.team_name:
        DeckhandTui.TITLE = "deckhand · %s edition" % cfg.team_name
    DeckhandTui().run()
    return 0
