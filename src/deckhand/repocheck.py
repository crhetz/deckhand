"""Repo checks for a fleetctl gitops repo that need no Fleet sign-in (pre-flight step 1).

run(repo) prints what it finds and returns 0 or 1.

Errors (exit 1):
  * a YAML file that does not parse
  * a path: reference (followed from default.yml and fleets/*.yml)
    that points at nothing (an empty paths: glob is fine)
  * a label name or description over 255 characters (Fleet 4.94 enforces this
    in fleetctl gitops --dry-run), or a label name defined twice
  * a software display_name over 255 characters
  * a $FLEET_SECRET_X used anywhere in the repo but not passed to fleetctl in
    .github/workflows/workflow.yml (the Action would fail on merge)
Warnings (reported, exit 0):
  * labels_include_any / _all / labels_exclude_any naming a label the repo does
    not define (fine for Fleet built-in labels, such as "MS Windows")
"""
import glob
import os
import re

import yaml

MAX = 255
SKIP_DIRS = {".git", "node_modules"}
SECRET_RE = re.compile(r"\$\{?(FLEET_SECRET_[A-Za-z0-9_]+)\}?")
LABEL_REF_KEYS = ("labels_include_any", "labels_include_all", "labels_exclude_any")

errors, warnings = [], []
REPO = ""


def rel(p):
    return os.path.relpath(p, REPO)


class Loader(yaml.SafeLoader):
    pass


def load(path):
    with open(path, "rb") as fh:
        return yaml.load(fh, Loader=Loader)


def run(repo):
    global REPO
    REPO = os.path.abspath(repo)
    errors.clear()
    warnings.clear()

    # 1. Every YAML file parses.
    parsed = {}
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f.endswith((".yml", ".yaml")):
                p = os.path.join(root, f)
                try:
                    parsed[p] = load(p)
                except yaml.YAMLError as e:
                    errors.append("YAML does not parse: %s\n      %s" % (rel(p), str(e).replace("\n", "\n      ")))
    print("   YAML: %d files parsed, %d failed" % (len(parsed), sum(1 for e in errors if e.startswith("YAML"))))

    # 2. Follow default.yml and fleets/*.yml the way fleetctl gitops does.
    labels = {}        # name -> file that defines it
    refs = []          # (label name, file)
    seen = set()
    loaded_yaml = []

    def check_label(item, src):
        name = item.get("name")
        if not isinstance(name, str):
            errors.append("Label without a name in %s" % rel(src))
            return
        desc = item.get("description") or ""
        if len(name) > MAX:
            errors.append("Label name is %d characters (max %d): %s\n      in %s" % (len(name), MAX, name[:60] + "...", rel(src)))
        if isinstance(desc, str) and len(desc) > MAX:
            errors.append("Label description is %d characters (max %d): %s\n      in %s" % (len(desc), MAX, name, rel(src)))
        if name in labels:
            errors.append("Label '%s' is defined twice: %s and %s" % (name, labels[name], rel(src)))
        else:
            labels[name] = rel(src)

    def follow(target, src, ctx):
        """Load a referenced file (if YAML) and walk it."""
        if target in seen:
            return
        seen.add(target)
        if not target.endswith((".yml", ".yaml")):
            return
        data = parsed.get(target)
        if data is None and target not in parsed:
            try:
                data = load(target)
            except Exception as e:  # already reported in step 1 if inside the repo
                errors.append("Cannot read %s: %s" % (rel(target), e))
                return
        loaded_yaml.append(target)
        if ctx == "labels":
            for item in data if isinstance(data, list) else [data]:
                if isinstance(item, dict):
                    check_label(item, target)
        walk(data, target, None)

    def resolve(value, src, key, ctx):
        if "$" in value:
            return
        base = os.path.dirname(src)
        if key == "path":
            target = os.path.normpath(os.path.join(base, value))
            if not os.path.exists(target):
                errors.append("path: %s points at nothing\n      in %s" % (value, rel(src)))
            else:
                follow(target, src, ctx)
        else:
            # An empty glob is fine for fleetctl (fleet files often have several).
            for m in sorted(glob.glob(os.path.join(base, value))):
                follow(os.path.normpath(m), src, ctx)

    def walk(node, src, ctx):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("path", "paths") and isinstance(v, str):
                    resolve(v, src, k, ctx)
                elif k == "labels" and isinstance(v, list):
                    for item in v:
                        if isinstance(item, dict) and ("path" in item or "paths" in item):
                            for kk in ("path", "paths"):
                                if isinstance(item.get(kk), str):
                                    resolve(item[kk], src, kk, "labels")
                        elif isinstance(item, dict):
                            check_label(item, src)
                elif k in LABEL_REF_KEYS and isinstance(v, list):
                    for name in v:
                        refs.append((name, src))
                elif k == "display_name" and isinstance(v, str) and len(v) > MAX:
                    errors.append("display_name is %d characters (max %d) in %s" % (len(v), MAX, rel(src)))
                else:
                    walk(v, src, None)
        elif isinstance(node, list):
            for item in node:
                walk(item, src, ctx)

    roots = [os.path.join(REPO, "default.yml")] + sorted(glob.glob(os.path.join(REPO, "fleets", "*.yml")))
    for r in roots:
        if os.path.exists(r):
            follow(r, r, None)
    print("   Gitops files: %d YAML files reached from default.yml and fleets/*.yml" % len(loaded_yaml))
    print("   Labels: %d defined; names and descriptions checked against %d characters" % (len(labels), MAX))

    for name, src in refs:
        if name not in labels:
            warnings.append("Label '%s' is used in %s but not defined in the repo (fine only if it is a Fleet built-in label)" % (name, rel(src)))

    # 3. Secrets and variables vs. what workflow.yml passes to fleetctl.
    wf = os.path.join(REPO, ".github", "workflows", "workflow.yml")
    passed = set()
    try:
        for job in (parsed.get(wf) or {}).get("jobs", {}).values():
            for step in job.get("steps", []) or []:
                passed.update((step.get("env") or {}).keys())
    except AttributeError:
        pass
    if not passed:
        errors.append("Could not read the env: list of the gitops step in .github/workflows/workflow.yml")
    else:
        for root, dirs, files in os.walk(REPO):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and d != ".github"]
            for f in files:
                p = os.path.join(root, f)
                try:
                    text = open(p, encoding="utf-8", errors="ignore").read()
                except OSError:
                    continue
                for s in sorted(set(SECRET_RE.findall(text))):
                    if s not in passed:
                        errors.append("%s is used in %s but .github/workflows/workflow.yml does not pass it to fleetctl (add it under env:, and add the GitHub secret)" % (s, rel(p)))
        print("   Secrets: every $FLEET_SECRET_ in the repo checked against workflow.yml env (%d passed)" % len(passed))

    for w in warnings:
        print("   WARNING: " + w)
    for e in errors:
        print("   ERROR: " + e)
    return 1 if errors else 0

