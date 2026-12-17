"""deckhand gitops, telling an upstream download outage apart from a real dry-run error.

fleetctl gitops --dry-run downloads every software package that is not in Fleet's storage yet
(Fleet-maintained apps and url: packages) from the vendor's own server. When that server drops
the connection, the dry run fails although nothing in the change is wrong. This module only
reads the dry-run output and answers three questions; it never decides to go on by itself:

- classify(output): did the dry run fail ONLY because one package download hit a network error?
- mentioned_in_change(...): does the change itself touch that package (then it is not upstream)?
- probe(url): does the URL answer right now (one small ranged GET, for information only)?
"""
from __future__ import annotations

import http.client
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

_PKG = re.compile(r"^Error: could not download software package (?P<name>.+?)\s*$")
_URL = re.compile(r"performing request for URL \"(?P<url>https?://[^\"]+)\": (?:\w+ \"[^\"]+\": )?(?P<cause>.+?)\s*$")
# Network-level failures only. A 404/403 or a hash mismatch is not an outage: it stays a real error.
_NETWORK = re.compile(
    r"^(?:unexpected )?EOF$|i/o timeout|context deadline exceeded|Client\.Timeout|TLS handshake timeout"
    r"|connection reset by peer|connection refused|no such host|server misbehaving|network is unreachable"
    r"|broken pipe|status(?: code)?:? (?:5\d\d|429)\b|\b(?:5\d\d|429) (?:Service Unavailable|Bad Gateway"
    r"|Gateway Timeout|Internal Server Error|Too Many Requests)",
    re.I)


@dataclass(frozen=True)
class DownloadFailure:
    package: str
    url: str
    cause: str


def classify(output: str) -> DownloadFailure | None:
    """A DownloadFailure when every "Error:" line in the dry-run output belongs to one package
    download that failed with a network error. None for anything else (any other error, an HTTP
    404, no URL in the output), so a real error is never mistaken for an outage."""
    errors = [ln.strip() for ln in output.splitlines() if ln.strip().startswith("Error:")]
    if not errors:
        return None
    name = url = cause = ""
    for ln in errors:
        p, u = _PKG.match(ln), _URL.search(ln)
        if p and not name:
            name = p.group("name")
        elif u and not url:
            url, cause = u.group("url"), u.group("cause")
        else:
            return None  # another error, or a second failed download: not a single outage
    if not url or not _NETWORK.search(cause):
        return None
    return DownloadFailure(name or url.rsplit("/", 1)[-1], url, cause)


def mentioned_in_change(diff_text: str, new_files: dict, failure: DownloadFailure) -> list[str]:
    """Files the change adds, removes or edits lines in that name the package, its URL or the URL's
    file. diff_text is a unified diff against the base; new_files maps untracked path -> text."""
    needles = [n.lower() for n in (failure.package, failure.url, failure.url.rsplit("/", 1)[-1]) if n]
    hits, cur = [], ""
    for ln in diff_text.splitlines():
        if ln.startswith("+++ ") or ln.startswith("--- "):
            path = ln[4:].strip()
            if path != "/dev/null":
                cur = path[2:] if path[:2] in ("a/", "b/") else path
            continue
        if ln[:1] in "+-" and any(n in ln.lower() for n in needles) and cur not in hits:
            hits.append(cur)
    for path, text in sorted(new_files.items()):
        if any(n in text.lower() for n in needles) and path not in hits:
            hits.append(path)
    return hits


def probe(url: str, timeout: float = 15) -> str:
    """One ranged GET (the first byte only) to see whether the server answers now. Information
    for the person, never a reason to go on by itself."""
    req = urllib.request.Request(url, headers={"Range": "bytes=0-0", "User-Agent": "deckhand-probe"})
    t = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read(1)
            return "answers now (HTTP %s in %.1fs)" % (r.status, time.monotonic() - t)
    except urllib.error.HTTPError as e:
        return "still failing (HTTP %s %s)" % (e.code, e.reason)
    except (OSError, ValueError, http.client.HTTPException) as e:
        reason = getattr(e, "reason", None) or e
        return "still failing (%s)" % reason
