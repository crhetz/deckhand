"""Checks deckhand's --json answers against tests/schemas/<kind>.json (a small subset of JSON Schema:
type, required, properties, items). CommandTests turns it on for every test, so every --json any test
prints is checked; test_schemas makes sure every kind is printed by some test."""
import json
from pathlib import Path

DIR = Path(__file__).resolve().parent / "schemas"
SEEN = set()
_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool, "null": type(None)}


def schema(kind):
    return json.loads((DIR / ("%s.json" % kind)).read_text())


def problems(value, sch, where="data"):
    out = []
    types = sch.get("type")
    if types:
        types = types if isinstance(types, list) else [types]
        ok = any(isinstance(value, _TYPES[t]) and not (t in ("integer", "number") and isinstance(value, bool)) for t in types)
        if not ok:
            return ["%s: expected %s, got %s" % (where, "/".join(types), type(value).__name__)]
    if isinstance(value, dict):
        for k in sch.get("required", []):
            if k not in value:
                out.append("%s: missing %s" % (where, k))
        for k, sub in sch.get("properties", {}).items():
            if k in value:
                out += problems(value[k], sub, "%s.%s" % (where, k))
    if isinstance(value, list) and "items" in sch:
        for i, v in enumerate(value[:50]):
            out += problems(v, sch["items"], "%s[%d]" % (where, i))
    return out


def check_envelope(text):
    env = json.loads(text)
    assert isinstance(env, dict) and env.get("deckhand") == 1 and set(env) == {"deckhand", "kind", "data"}, "not a deckhand envelope: %r" % text[:200]
    bad = problems(env["data"], schema(env["kind"]))
    assert not bad, "%s --json: %s" % (env["kind"], "; ".join(bad[:5]))
    SEEN.add(env["kind"])
