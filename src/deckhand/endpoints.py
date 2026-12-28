"""Every Fleet REST API path deckhand uses, in one place.

Commands never build Fleet URLs themselves: they call these functions, so the next Fleet
rename (like teams -> fleets in Fleet 5) is a change to this file only. Paths that differ
between Fleet 4 and Fleet 5 take the server's major version (Fleet.server_major()).
Names follow Fleet 5 (fleets, fleet_id, reports); Fleet 4 accepts them too.
"""
from __future__ import annotations

from urllib.parse import quote as _q, urlencode

BASE = "/api/v1/fleet"


def quote(s):
    return _q(str(s), safe="")


def _qs(**params):
    """Query string from keyword arguments, in the given order; None values are left out."""
    items = [(k, v) for k, v in params.items() if v is not None]
    return ("?" + urlencode(items, safe=",")) if items else ""


# --- server and you -------------------------------------------------------------
VERSION = BASE + "/version"
ME = BASE + "/me"


# --- fleets -------------------------------------------------------------------------
def fleets():
    return BASE + "/fleets?per_page=500"


def fleet_policies(fleet_id, major):
    """A fleet's policies plus the global ones it inherits."""
    if major >= 5:
        return BASE + "/policies?fleet_id=%d&merge_inherited=true&per_page=500" % fleet_id
    return BASE + "/fleets/%d/policies" % fleet_id


def policies(fleet_id, major):
    """Only this fleet's own policies (fleet_id None = the global "All fleets" ones)."""
    if major >= 5:
        return BASE + "/policies?per_page=500" + ("" if fleet_id is None else "&fleet_id=%d" % fleet_id)
    if fleet_id is None:
        return BASE + "/global/policies"
    return BASE + "/fleets/%d/policies" % fleet_id


# --- hosts --------------------------------------------------------------------------
def host(host_id):
    return BASE + "/hosts/%s" % host_id


def host_by_identifier(ident, major):
    """Fleet 5 finds a host by serial, UUID or hostname in /hosts/:id; Fleet 4 needs /hosts/identifier/."""
    if major >= 5:
        return BASE + "/hosts/" + quote(ident)
    return BASE + "/hosts/identifier/" + quote(ident)


def hosts(per_page, query=None, fleet_id=None, status=None, order_key=None, device_mapping=True, extra=None, page=None,
          end_users=True):
    """List hosts. extra = more Fleet filters as (name, value) pairs, e.g. [("policy_id", 5)].
    end_users adds each host's IdP user (end_users[]; Fleet 4.96+, older Fleet ignores it)."""
    path = BASE + "/hosts?per_page=%s" % per_page
    if page:
        path += "&page=%d" % page
    if device_mapping:
        path += "&device_mapping=true"
    if end_users:
        path += "&populate_end_users=true"
    if order_key:
        path += "&order_key=" + order_key
    if query:
        path += "&query=" + quote(query)
    if status:
        path += "&status=" + status
    for k, v in extra or []:
        path += "&%s=%s" % (k, quote(v))
    if fleet_id is not None:
        path += "&fleet_id=%s" % fleet_id
    return path


def hosts_count(fleet_id=None, extra=None):
    """Count hosts with the same filters as hosts() (GET /hosts/count)."""
    path = BASE + "/hosts/count?"
    parts = ["%s=%s" % (k, quote(v)) for k, v in extra or []]
    if fleet_id is not None:
        parts.append("fleet_id=%s" % fleet_id)
    return path + "&".join(parts)


def host_search(query, per_page=20):
    return BASE + "/hosts?query=%s&per_page=%d&device_mapping=true&populate_end_users=true" % (quote(query), per_page)


def host_device_mapping(host_id):
    return BASE + "/hosts/%s/device_mapping" % host_id


# Moves hosts to a fleet (Fleet 5 source, fleet-v5.0.0 server/service/hosts.go addHostsToTeamRequest:
# {"fleet_id": <id or null for Unassigned>, "hosts": [host ids]}).
HOSTS_TRANSFER = BASE + "/hosts/transfer"


def host_refetch(host_id):
    return BASE + "/hosts/%s/refetch" % host_id


def host_scripts(host_id):
    return BASE + "/hosts/%s/scripts?per_page=500" % host_id


def host_software(host_id, installable=True):
    return BASE + "/hosts/%s/software?%sper_page=500" % (host_id, "available_for_install=true&" if installable else "")


def host_software_install(host_id, title_id):
    return BASE + "/hosts/%s/software/%s/install" % (host_id, title_id)


def host_software_uninstall(host_id, title_id):
    return BASE + "/hosts/%s/software/%s/uninstall" % (host_id, title_id)


def host_activities(host_id, per_page=50):
    return BASE + "/hosts/%s/activities?per_page=%d" % (host_id, per_page)


def host_upcoming_activities(host_id, per_page=50):
    return BASE + "/hosts/%s/activities/upcoming?per_page=%d" % (host_id, per_page)


def host_upcoming_activity(host_id, execution_id):
    """DELETE cancels one queued item (204); 404 = no longer queued; 400 = a lock/wipe about to run."""
    return BASE + "/hosts/%s/activities/upcoming/%s" % (host_id, execution_id)


def host_live_query(host_id):
    """Ad hoc live query on one host (POST {"query": sql}); Fleet waits for the answer."""
    return BASE + "/hosts/%s/query" % host_id


def host_mdm_commands(ident):
    return BASE + "/commands" + _qs(host_identifier=ident, per_page=50)


# --- labels -------------------------------------------------------------------------
LABELS = BASE + "/labels"


def label_hosts(label_id, page=0, per_page=500):
    """One page of a label's hosts; read them all with Fleet.get_all."""
    return BASE + "/labels/%s/hosts?per_page=%d%s&device_mapping=true" % (label_id, per_page, "&page=%d" % page if page else "")


# --- scripts ------------------------------------------------------------------------
def scripts(fleet_id):
    return BASE + "/scripts?fleet_id=%s&per_page=500" % fleet_id


SCRIPT_RUN_SYNC = BASE + "/scripts/run/sync"
# Queues a script and answers at once with {"host_id", "execution_id"} (fleet-v5.0.0 server/fleet/api_scripts.go
# RunScriptResponse). Unlike run/sync it also queues for an offline host; the caller must refuse that.
SCRIPT_RUN = BASE + "/scripts/run"


def script_result(execution_id):
    """GetScriptResultResponse: exit_code is null until the host has answered."""
    return BASE + "/scripts/results/" + quote(execution_id)


def script_contents(script_id):
    return BASE + "/scripts/%s?alt=media" % script_id


# --- reports (queries before Fleet 5) ------------------------------------------------
def reports(fleet_id=None):
    return BASE + "/reports?per_page=1000" + ("&fleet_id=%d" % fleet_id if fleet_id else "")


def report_results(report_id):
    return BASE + "/reports/%d/report" % report_id


def report_run(report_id):
    return BASE + "/reports/%d/run" % report_id


# --- software -----------------------------------------------------------------------
def software_titles(fleet_id=None, query=None, installable=False, sha256=None, per_page=1000):
    path = BASE + "/software/titles?"
    parts = []
    if fleet_id is not None:
        parts.append("fleet_id=%s" % fleet_id)
    if installable:
        parts.append("available_for_install=true")
    if query:
        parts.append("query=" + quote(query))
    parts.append("per_page=%d" % per_page)
    if sha256:
        parts.append("hash_sha256=%s" % sha256)
    return path + "&".join(parts)


def software_title(title_id, fleet_id=None):
    return BASE + "/software/titles/%s" % quote(title_id) + ("?fleet_id=%s" % fleet_id if fleet_id is not None else "")


def software_title_remove(title_id, fleet_id=0):
    return BASE + "/software/titles/%s/available_for_install?fleet_id=%s" % (quote(title_id), fleet_id)


SOFTWARE_PACKAGE = BASE + "/software/package"


def software_install_result(install_uuid):
    return BASE + "/software/install/%s/results" % install_uuid


# --- users ----------------------------------------------------------------------------
def users():
    return BASE + "/users?per_page=500"
