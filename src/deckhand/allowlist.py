"""The read-only check as an allow-list (deckhand 3): a script is read-only only when everything it
calls is on the list in data/readonly-allow.json. Everything else gets a named reason
("line 12: Remove-Item is not on the read-only list"), which `deckhand lint` shows.

PowerShell: reads the syntax facts from PowerShell's own parser (psparse.py).
Shell: a word-level reader here (quotes, $( ), backticks, pipes, redirects, heredocs, case).
readonly.check runs this and the 2.6 text rules together: a script must pass both."""
from __future__ import annotations

import json
import re
from importlib import resources
from pathlib import PurePosixPath, PureWindowsPath

_DATA = None


def data():
    global _DATA
    if _DATA is None:
        _DATA = json.loads(resources.files("deckhand").joinpath("data/readonly-allow.json").read_text(encoding="utf-8"))
    return _DATA


def _unq(s):
    s = (s or "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    return s


def _any(rxs, s):
    return any(re.search(r, s, re.I) for r in rxs)


def native_ok(rule, args, raw=""):
    """Whether a native tool's arguments fit its rule. Returns "" or what is wrong."""
    if rule.get("any"):
        return ""
    a = [x for x in args if x != ""]
    if "only" in rule:
        bad = [x for x in a if not _any(rule["only"], x)]
        if bad:
            return "only with: %s" % (", ".join(r.strip("^$").replace("\\", "") for r in rule["only"]) or "no arguments")
    if "first" in rule and (not a or not _any(rule["first"], a[0])):
        return "only as: %s" % ", ".join(r.strip("^$").replace("\\", "") for r in rule["first"])
    if "need" in rule and not any(_any(rule["need"], x) for x in a):
        return "only with: %s" % ", ".join(r.strip("^$").replace("\\", "") for r in rule["need"])
    for k, need in (rule.get("need_for") or {}).items():
        if a and a[0].lower() == k and not (len(a) > 1 and _any(need, a[1])):
            return "%s only with: %s" % (k, ", ".join(r.strip("^$") for r in need))
    bad = [x for x in a if _any(rule.get("deny", []), x)]
    if bad:
        return "not with %s" % bad[0]
    if "max_plain" in rule and sum(1 for x in a if not x.startswith("-")) > rule["max_plain"]:
        return "with at most %d file name" % rule["max_plain"]
    if raw and _any(rule.get("raw_deny", []), raw):
        return "not with code that writes or runs things"
    return ""


# --------------------------------------------------------------------------------------- PowerShell
def _type(name):
    t = (name or "").strip().strip("[]").lower()
    t = re.sub(r"\[.*$", "", t)            # generic arguments
    if t.startswith("system."):
        t = t[7:]
    return {"hashtable": "collections.hashtable", "ordered": "collections.specialized.ordereddictionary"}.get(t, t)


def _value_after(args, flag):
    for i, a in enumerate(args):
        if a.lower() == flag or a.lower().startswith(flag + ":"):
            if ":" in a:
                return _unq(a.split(":", 1)[1])
            return _unq(args[i + 1]) if i + 1 < len(args) else ""
    return None


def check_ps(p):
    """Reasons a parsed PowerShell script (psparse.parse) is not read-only; [] when it is."""
    d = data()["ps"]
    verbs = {v.lower() for v in d["verbs"]}
    cmdlets = {c.lower(): c for c in d["cmdlets"]}
    aliases = {k.lower(): v for k, v in d["aliases"].items()}
    methods = {m.lower() for m in d["methods"]}
    static = {k: (v if v == "*" else {x.lower() for x in v}) for k, v in d["static"].items()}
    new_types = set(d["new_types"])
    deny_args = {k.lower(): v for k, v in d["deny_args"].items()}
    native = d["native"]
    own = {f.lower() for f in p["functions"]}
    reasons = []

    def why(line, text):
        reasons.append("line %s: %s" % (line, text))

    for e in p["errors"]:
        why(e.get("line"), "PowerShell can't parse it (%s)" % e.get("msg"))

    sb_vars = {}
    for a in p["assigns"]:
        left = (a.get("left") or "").strip()
        m = re.match(r"^\$\{?([A-Za-z]+):", left)
        if m and m.group(1).lower() not in d["scope_drives"]:
            why(a["line"], "writes to %s (a drive path)" % left)
        prop = re.search(r"\.(\w+)\s*$", left)
        if prop and prop.group(1).lower() in {x.lower() for x in d["writing_properties"]}:
            why(a["line"], "sets .%s, which changes a file" % prop.group(1))
        v = re.match(r"^\$(?:script:|local:|private:)?(\w+)$", left)
        if v:
            sb_vars.setdefault(v.group(1).lower(), []).append(a.get("right_kind"))
    sb_params = {(x.get("name") or "").lower() for x in p.get("params", []) if x.get("type") == "System.Management.Automation.ScriptBlock"}
    safe_sb = {k for k, kinds in sb_vars.items() if all(x == "ScriptBlockExpressionAst" for x in kinds)}
    safe_sb |= {k for k in sb_params if all(x == "ScriptBlockExpressionAst" for x in sb_vars.get(k, []))}
    rights = {}
    for a in p["assigns"]:
        v = re.match(r"^\$(?:script:|local:|private:)?(\w+)$", (a.get("left") or "").strip())
        if v:
            rights.setdefault(v.group(1).lower(), []).append(a.get("right") or "")
    member_deny = re.compile(d["member_deny"], re.I)

    def method_name_ok(line, name):
        if name.lower() not in methods:
            why(line, ".%s() is not on the read-only list" % name)

    def member_ok(line, name):
        """ForEach-Object Name / .ForEach('Name'): a property read, or a method call. Only method names
        that can change something are refused (member_deny); a property can't be told apart from here."""
        if member_deny.match(name):
            why(line, "ForEach-Object %s calls a method that may change the PC" % name)

    for c in p["commands"]:
        line, name, first, args = c["line"], c.get("name"), c.get("first"), c.get("args") or []
        ftext = (c.get("first_text") or "").strip()
        if not name and first == "ExpandableStringExpressionAst":
            path = _unq(ftext)
            base = PureWindowsPath(path).name
            folder = path[: len(path) - len(base)].rstrip("\\/")
            if "$" not in base and re.fullmatch(r"\$env:(SystemRoot|windir)\\System32", folder, re.I):
                name = base
        if not name:
            if first == "ScriptBlockExpressionAst":
                continue
            v = re.match(r"^\$(?:script:|local:)?(\w+)$", ftext)
            if first == "VariableExpressionAst" and v and v.group(1).lower() in safe_sb:
                continue
            why(line, "runs a command chosen when it runs (%s)%s" % (ftext[:40], "; if it holds a script block, declare it [scriptblock]" if v else ""))
            continue
        if ("\\" in name or "/" in name):
            base = PureWindowsPath(name).name
            folder = name[: len(name) - len(base)].rstrip("\\/").lower()
            if folder not in ("c:\\windows\\system32", "c:\\windows", "c:\\windows\\syswow64"):
                why(line, "runs %s from %s (only tools in C:\\Windows\\System32 count)" % (base, folder or "a relative path"))
                continue
            name = base
        low = re.sub(r"\.(exe|com)$", "", name.lower())
        if low in own:
            continue
        canon = aliases.get(low, name)
        clow = canon.lower()
        if "-" in canon and "." not in canon and low not in native:
            verb = clow.split("-", 1)[0]
            if clow not in cmdlets and verb not in verbs:
                why(line, "%s is not on the read-only list" % canon)
                continue
            for a in args:
                if _any(deny_args.get(clow, []), a):
                    why(line, "%s %s may change the PC" % (canon, a))
            if clow in {x.lower() for x in d["get_only_methods"]}:
                mname = _value_after(args, "-methodname") or _value_after(args, "-name")
                if not mname or not mname.lower().startswith("get"):
                    why(line, "%s runs %s (only Get... methods count)" % (canon, mname or "a method it doesn't name"))
            if clow in ("invoke-webrequest", "invoke-restmethod"):
                meth = _value_after(args, "-method")
                if meth is not None and meth.upper() not in d["web_methods"]:
                    why(line, "%s -Method %s may change something" % (canon, meth))
            if clow == "new-object":
                com = _value_after(args, "-comobject")
                if com is not None:
                    if com.lower() not in {x.lower() for x in d["com_objects"]}:
                        why(line, "New-Object -ComObject %s is not on the read-only list" % com)
                else:
                    tname = _value_after(args, "-typename") or next((_unq(a) for a in args if not a.startswith("-")), "")
                    if _type(tname) not in new_types:
                        why(line, "New-Object %s is not on the read-only list" % tname)
            if clow == "foreach-object":
                kinds = c.get("arg_kinds") or []
                mn = _value_after(args, "-membername")
                if mn:
                    member_ok(line, mn)
                for a, k in zip(args, kinds):
                    if k == "StringConstantExpressionAst" and not a.startswith("-") and a != mn:
                        member_ok(line, _unq(a))
            continue
        rule = native.get(low)
        if rule is None:
            why(line, "runs %s, which is not on the read-only list" % name)
            continue
        bad = native_ok(rule, [_unq(a) for a in args])
        if bad:
            why(line, "%s is read-only %s" % (low, bad))

    for m in p["methods"]:
        line, name = m["line"], m.get("name")
        if not name:
            why(line, "calls a method chosen when it runs (%s)" % (m.get("member_text") or "?"))
            continue
        if m.get("static"):
            t = _type(m.get("type"))
            if name.lower() == "new":
                if t not in new_types:
                    why(line, "[%s]::new is not on the read-only list" % m.get("type"))
                continue
            allowed = static.get(t)
            cond = d["static_args"].get("%s::%s" % (t, name.lower()))
            if cond is not None:
                margs = [_unq(x) for x in m.get("args") or []]
                if all(i < len(margs) and re.search(rx, margs[i], re.I) for i, rx in cond):
                    continue
                why(line, "[%s]::%s is read-only only to read (%s)" % (m.get("type"), name, ", ".join(_unq(x) for x in m.get("args") or [])[:60]))
                continue
            if not (allowed == "*" or (allowed and name.lower() in allowed)):
                why(line, "[%s]::%s is not on the read-only list" % (m.get("type"), name))
            continue
        on = d["methods_on"].get(name)
        if on:
            t = re.match(r"^\$(?:script:|local:)?(\w+)$", (m.get("target") or "").strip())
            src = rights.get(t.group(1).lower()) if t else None
            if src and all(re.search(on, r, re.I) for r in src):
                continue
            why(line, ".%s() is read-only only on a %s" % (name, on))
            continue
        into = d["methods_into"].get(name)
        if into:
            margs = [x.strip() for x in m.get("args") or []]
            vs = [re.match(r"^\$(\w+)$", x) for x in margs]
            if margs and all(v and rights.get(v.group(1).lower()) and all(re.search(into, r, re.I) for r in rights[v.group(1).lower()]) for v in vs):
                continue
            why(line, ".%s() is read-only only into a %s" % (name, into))
            continue
        method_name_ok(line, name)
        if name.lower() == "foreach" and m.get("args"):
            a0 = m["args"][0].strip()
            if a0[:1] in "'\"":
                member_ok(line, _unq(a0))

    for r in p["redirects"]:
        t = (r.get("target") or "").strip()
        if t.lower() != "$null":
            why(r["line"], "writes to a file (> %s)" % t)
    return _dedupe(reasons)


def _dedupe(reasons):
    seen, out = set(), []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


# --------------------------------------------------------------------------------------- shell
_OPS = ["&&", "||", ";;", "|&", ";", "|", "&", "(", ")", "\n"]
_REDIR = re.compile(r"(\d*)(&>>|&>|>>|>\||>&|<<<|<<-|<<|<>|<&|>|<)")
_SH_DIRS = {"/bin", "/usr/bin", "/sbin", "/usr/sbin", "/usr/local/bin", "/opt/homebrew/bin"}


def _lex(text):
    """Tokens of a shell script: ("w", word, line), ("op", op, line), ("r", redirect, line).
    Quotes are removed from words (their content kept). $( ), backticks and <( ) are cut out and
    returned in subs [(text, line)] to be checked as code of their own. Heredoc bodies are skipped,
    except $( ) and backticks in an unquoted one."""
    toks, subs, heredocs = [], [], []
    i, n, line = 0, len(text), 1
    word, wline, quoted = None, 1, False

    def flush():
        nonlocal word, quoted
        if word is not None:
            toks.append(("w", word, wline, quoted))
        word, quoted = None, False

    def take_sub(j, open_s, close_s):
        """From text[j] (just past the opener): the inner text up to the matching closer."""
        depth, k, q = 1, j, None
        while k < n:
            ch = text[k]
            if q:
                if ch == "\\" and q == '"':
                    k += 2
                    continue
                if ch == q:
                    q = None
            elif ch in "'\"":
                q = ch
            elif text.startswith(open_s, k):
                depth += 1
                k += len(open_s)
                continue
            elif ch == close_s:
                depth -= 1
                if depth == 0:
                    return text[j:k], k + 1
            k += 1
        return text[j:], n

    while i < n:
        ch = text[i]
        if ch == "\n":
            flush()
            toks.append(("op", "\n", line, False))
            line += 1
            i += 1
            for delim, strip_tabs, expands in heredocs:
                body_start = i
                while i < n:
                    j = text.find("\n", i)
                    j = n if j < 0 else j
                    row = text[i:j]
                    if (row.lstrip("\t") if strip_tabs else row) == delim:
                        i = min(j + 1, n)
                        line += 1
                        break
                    i = j + 1
                    line += 1
                if expands:
                    body = text[body_start:i]
                    for m in re.finditer(r"\$\(|`", body):
                        if m.group(0) == "`":
                            end = body.find("`", m.end())
                            if end > 0:
                                subs.append((body[m.end():end], line))
                        else:
                            inner, _ = _match(body, m.end())
                            subs.append((inner, line))
            heredocs = []
            continue
        if ch in " \t":
            flush()
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            if text[i + 1] == "\n":
                i += 2
                line += 1
                continue
            if word is None:
                word, wline = "", line
            word += text[i + 1]
            i += 2
            continue
        if ch == "#" and word is None:
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch == "'":
            j = text.find("'", i + 1)
            j = n if j < 0 else j
            if word is None:
                word, wline = "", line
            word += text[i + 1:j]
            quoted = True
            line += text[i:j].count("\n")
            i = j + 1
            continue
        if ch == '"':
            k, buf = i + 1, ""
            while k < n and text[k] != '"':
                if text[k] == "\\" and k + 1 < n:
                    buf += text[k + 1]
                    k += 2
                    continue
                if text.startswith("$(", k) and not text.startswith("$((", k):
                    inner, k = take_sub(k + 2, "$(", ")")
                    subs.append((inner, line))
                    buf += "$(...)"
                    continue
                if text[k] == "`":
                    e = text.find("`", k + 1)
                    e = n if e < 0 else e
                    subs.append((text[k + 1:e], line))
                    buf += "`...`"
                    k = e + 1
                    continue
                buf += text[k]
                k += 1
            if word is None:
                word, wline = "", line
            word += buf
            quoted = True
            line += text[i:k].count("\n")
            i = k + 1
            continue
        if text.startswith("$((", i):
            inner, i = take_sub(i + 3, "((", ")")
            i = text.find(")", i) + 1 if text.find(")", i) >= 0 else n
            if word is None:
                word, wline = "", line
            word += "$((...))"
            continue
        if text.startswith("$(", i) or text.startswith("<(", i) or text.startswith(">(", i):
            inner, i = take_sub(i + 2, "(", ")")
            subs.append((inner, line))
            if word is None:
                word, wline = "", line
            word += "$(...)"
            continue
        if ch == "`":
            e = text.find("`", i + 1)
            e = n if e < 0 else e
            subs.append((text[i + 1:e], line))
            if word is None:
                word, wline = "", line
            word += "`...`"
            i = e + 1
            continue
        m = _REDIR.match(text, i)
        if m and (word is None or word.isdigit()):
            if word is not None and word.isdigit():
                word = None
            flush()
            op = m.group(2)
            i = m.end()
            if op in (">&", "<&") or (op == "&>" and False):
                d = re.match(r"\s*(\d+|-)", text[i:])
                if d:
                    i += d.end()
                    continue
            toks.append(("r", op, line, False))
            if op in ("<<", "<<-"):
                d = re.match(r"\s*(['\"]?)([\w.-]+)\1", text[i:])
                if d:
                    heredocs.append((d.group(2), op == "<<-", not d.group(1)))
                    i += d.end()
                    toks.append(("w", d.group(2), line, True))
            continue
        op = next((o for o in _OPS if text.startswith(o, i)), None)
        if op and op != "\n":
            flush()
            toks.append(("op", op, line, False))
            i += len(op)
            continue
        if word is None:
            word, wline = "", line
        word += ch
        i += 1
    flush()
    return toks, subs


def _match(s, j):
    depth, k = 1, j
    while k < len(s):
        if s[k] == "(":
            depth += 1
        elif s[k] == ")":
            depth -= 1
            if depth == 0:
                return s[j:k], k + 1
        k += 1
    return s[j:], len(s)


def check_sh(text, line0=0, own=None):
    """Reasons a shell script is not read-only; [] when it is."""
    d = data()["sh"]
    keywords, builtins, runs_next, native = set(d["keywords"]), set(d["builtins"]), set(d["runs_next"]), d["native"]
    if own is None:
        own = set(re.findall(r"(?m)^\s*(?:function\s+)?([A-Za-z_][\w.-]*)\s*\(\s*\)", text)) | set(re.findall(r"(?m)^\s*function\s+([A-Za-z_][\w.-]*)", text))
    toks, subs = _lex(text)
    reasons = []

    def why(line, t):
        reasons.append("line %d: %s" % (line + line0, t))

    # redirects
    for k, (kind, v, ln, _q) in enumerate(toks):
        if kind == "r" and v not in ("<", "<<", "<<-", "<<<", "<&"):
            tgt = toks[k + 1][1] if k + 1 < len(toks) and toks[k + 1][0] == "w" else ""
            if tgt not in ("/dev/null", "/dev/stdout", "/dev/stderr"):
                why(ln, "writes to a file (%s %s)" % (v, tgt))
    # segments
    seg, segs, parens = [], [], 0
    case_depth, until_in, pattern = 0, False, False
    for k, t in enumerate(toks):
        if t[0] == "w" and not t[3] and t[1] == "case" and not seg:
            case_depth, until_in = case_depth + 1, True
            continue
        if until_in:                  # case WORD in
            if t[0] == "w" and not t[3] and t[1] == "in":
                until_in, pattern = False, True
            continue
        if case_depth and t[0] == "w" and not t[3] and t[1] == "esac" and not seg:
            case_depth, pattern = case_depth - 1, False
            continue
        if pattern:                   # a|b) : patterns, not commands
            if t[0] == "op" and t[1] == ")":
                pattern = False
            elif t[0] == "w" and not t[3] and t[1] == "esac":
                case_depth, pattern = case_depth - 1, False
            continue
        if case_depth and t[0] == "op" and t[1] == ";;":
            if seg:
                segs.append(seg)
            seg, pattern = [], True
            continue
        if t[0] == "op":
            if t[1] == ")" and parens == 0:
                seg = []          # a case pattern: "a|b)" is not a command
                continue
            parens += t[1] == "("
            parens -= t[1] == ")" and parens > 0
            if seg:
                segs.append(seg)
            seg = []
            if t[1] == "(" and segs and len(segs[-1]) == 1 and k + 1 < len(toks) and toks[k + 1][1] == ")":
                segs.pop()        # name() { ...: a function definition
            continue
        if t[0] == "r":
            continue
        if k > 0 and toks[k - 1][0] == "r":
            continue          # a redirect's target
        seg.append(t)
    if seg:
        segs.append(seg)
    for seg in segs:
        words = [w for _, w, _, _ in seg]
        line = seg[0][2]
        while words and (words[0] in keywords or re.match(r"^[A-Za-z_]\w*(\[[^\]]*\])?\+?=", words[0])):
            if words[0] in ("for", "select", "function"):
                words = []
                break
            if words[0] in ("[[", "["):
                words = []
                break
            words = words[1:]
        while words and words[0] in runs_next:
            words = words[1:]
            while words and (words[0].startswith("-") or "=" in words[0]):
                words = words[1:]
        if not words:
            continue
        cmd = words[0]
        if cmd in ("[", "test") or cmd in own:
            continue
        if "$" in cmd or "`" in cmd:
            why(line, "runs a command chosen when it runs (%s)" % cmd)
            continue
        if "/" in cmd:
            folder = str(PurePosixPath(cmd).parent)
            if folder not in _SH_DIRS:
                why(line, "runs %s from %s (only tools in /bin, /usr/bin, /sbin, /usr/sbin count)" % (PurePosixPath(cmd).name, folder))
                continue
            cmd = PurePosixPath(cmd).name
        if cmd in builtins:
            continue
        rule = native.get(cmd)
        if rule is None:
            why(line, "runs %s, which is not on the read-only list" % cmd)
            continue
        bad = native_ok(rule, words[1:], " ".join(words[1:]))
        if bad:
            why(line, "%s is read-only %s" % (cmd, bad))
    for inner, ln in subs:
        reasons += check_sh(inner, line0 + ln - 1, own)
    return _dedupe(reasons)
