"""Settings for deckhand.

Order (later wins): built-in defaults < config file < environment variables.
  macOS / Linux: ~/.config/deckhand/config.json  (XDG_CONFIG_HOME honored)
  Windows:       %APPDATA%\\deckhand\\config.json
  DECKHAND_CONFIG points at another file.

Environment variables are DECKHAND_* (DECKHAND_FLEET_URL, ...). Unknown keys in the file are
an error, not ignored: a typo should never silently fall back to a default.

Nothing organization-specific is built in: fleet_url and default_fleet start empty, and the
working folders live under DECKHAND_ROOT (default ~/deckhand). Put your organization's values
in the config file.
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, fields
from pathlib import Path

HOME = Path.home()


def _root() -> Path:
    return Path(os.environ.get("DECKHAND_ROOT", str(HOME / "deckhand")))


DEFAULTS = {
    "fleet_url": "",          # e.g. https://example.cloud.fleetdm.com (required for anything that talks to Fleet)
    "default_fleet": "",      # fleet (team) used when --fleet is not given
    "browser": "Microsoft Edge",
    "repo": str(_root() / "gitops"),        # your fleetctl gitops repo clone (ship, push, preflight, check)
    "tools_dir": str(_root() / "tools"),
    "diag_dir": str(_root() / "diag"),
    "log_dir": str(_root() / "logs"),
    "cache_dir": str(_root() / ".cache"),
    "logo": "none",           # deckhand dex header: "none" or the path to an image
    "support_file": str(_root() / "support.yml"),  # deckhand serve: the curated support list (YAML)
    "serve_look": "classic",  # deckhand serve: the page to open: "classic", or the name of your team's page
    "questions_file": str(_root() / "questions.yml"),  # deckhand ask: your team's saved questions (YAML), added to the built-in ones
    "branch_prefix": "deckhand/",           # branches made by ship / push
    "check_script": "",       # repo-relative Python script run by preflight and check (e.g. ci/check.py)
    "lint_script": "",        # repo-relative PowerShell lint script; empty = the bundled one
    "pr_label": "",           # ship/push: the PR label your repo asks for on some changes; set together with pr_label_script
    "pr_label_script": "",    # repo-relative Python script that says when (see gitops/prlabel.py)
    "fleetctl": "",           # path to a fleetctl to use as-is; empty = download the one matching the server
    "team_name": "",          # a team edition: shown as "<name> edition" in version, help, doctor and the TUI
    "team_color": "",         # its accent color, #RRGGBB
    "private_names": "",      # ship/push: names (comma-separated) that must not land in the repo, e.g. "jdoe, Doe"
    "tidy_layout": "",        # tidy: more top-level folders that belong in the root (comma-separated), e.g. "team-tools, recordings"
}
ENV = {k: "DECKHAND_" + k.upper() for k in DEFAULTS}
ENV.update({"tools_dir": "DECKHAND_TOOLS"})
OPTIONAL_EMPTY = {"fleet_url", "default_fleet", "check_script", "lint_script", "pr_label", "pr_label_script", "fleetctl", "team_name", "team_color", "private_names", "tidy_layout"}  # may be "" in the file


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    fleet_url: str
    default_fleet: str
    browser: str
    repo: str
    tools_dir: str
    diag_dir: str
    log_dir: str
    cache_dir: str
    logo: str
    support_file: str
    serve_look: str
    questions_file: str
    branch_prefix: str
    check_script: str
    lint_script: str
    pr_label: str
    pr_label_script: str
    fleetctl: str
    team_name: str
    team_color: str
    private_names: str
    tidy_layout: str
    source: dict  # key -> "default" | "<config file path>" | "$ENV_NAME"

    def host_url(self, host_id) -> str:
        return "%s/hosts/%s" % (self.fleet_url, host_id)


def config_path(env=None) -> Path:
    env = os.environ if env is None else env
    if env.get("DECKHAND_CONFIG"):
        return Path(env["DECKHAND_CONFIG"])
    if sys.platform == "win32":
        base = Path(env.get("APPDATA") or (HOME / "AppData" / "Roaming"))
    else:
        base = Path(env.get("XDG_CONFIG_HOME") or (HOME / ".config"))
    return base / "deckhand" / "config.json"


def _local_http(url: str) -> bool:
    """Plain http is allowed only to this computer (the tests' fake Fleet)."""
    for h in ("http://127.0.0.1", "http://localhost"):
        if url == h or url.startswith(h + ":") or url.startswith(h + "/"):
            return True
    return False


def load(env=None, path: Path | None = None) -> Config:
    env = os.environ if env is None else env
    path = path or config_path(env)
    values = dict(DEFAULTS)
    source = {k: "default" for k in DEFAULTS}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ConfigError("%s is not valid JSON: %s" % (path, e)) from e
        if not isinstance(data, dict):
            raise ConfigError("%s must hold a JSON object like {\"fleet_url\": \"https://example.cloud.fleetdm.com\"}" % path)
        unknown = sorted(set(data) - set(DEFAULTS))
        if unknown:
            raise ConfigError("%s has unknown setting(s): %s. Known: %s" % (path, ", ".join(unknown), ", ".join(DEFAULTS)))
        for k, v in data.items():
            if not isinstance(v, str) or (not v.strip() and k not in OPTIONAL_EMPTY):
                raise ConfigError("%s: %s must be a non-empty string" % (path, k))
            values[k], source[k] = v, str(path)
    for k, name in ENV.items():
        if env.get(name):
            values[k], source[k] = env[name], "$" + name
    values["fleet_url"] = values["fleet_url"].rstrip("/")
    if values["fleet_url"] and not (values["fleet_url"].startswith("https://") or _local_http(values["fleet_url"])):
        raise ConfigError("fleet_url must start with https:// (got %r from %s)" % (values["fleet_url"], source["fleet_url"]))
    if values["team_color"] and not re.match(r"^#[0-9A-Fa-f]{6}$", values["team_color"]):
        raise ConfigError("team_color must look like #1A3564 (got %r from %s)" % (values["team_color"], source["team_color"]))
    for k in ("repo", "tools_dir", "diag_dir", "log_dir", "cache_dir", "fleetctl", "support_file", "questions_file"):
        values[k] = os.path.expanduser(values[k])
    names = {f.name for f in fields(Config)} - {"source"}
    return Config(source=source, **{k: values[k] for k in names})


def read_file(path: Path) -> dict:
    """The settings in one config file, checked like load() checks them. {} when there is no file."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError("%s is not valid JSON: %s" % (path, e)) from e
    if not isinstance(data, dict):
        raise ConfigError("%s must hold one JSON object ({ ... })." % path)
    unknown = sorted(set(data) - set(DEFAULTS))
    if unknown:
        raise ConfigError("%s has unknown setting(s): %s. Known: %s" % (path, ", ".join(unknown), ", ".join(DEFAULTS)))
    for k, v in data.items():
        if not isinstance(v, str):
            raise ConfigError("%s: %s must be a string" % (path, k))
    return data


def save(updates: dict, path: Path | None = None) -> Path:
    """Merges updates into the config file and writes it back. A symlinked config file is
    written through to its target (the link stays). Returns the file written."""
    path = path or config_path()
    bad = sorted(set(updates) - set(DEFAULTS))
    if bad:
        raise ConfigError("Unknown setting(s): %s" % ", ".join(bad))
    data = read_file(path)
    data.update(updates)
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(target))
    return target
