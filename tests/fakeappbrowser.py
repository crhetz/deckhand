"""Stands in for Edge in the app window tests: answers DevTools calls on the pipe deckhand hands it.
FAKE_BROWSER: "ok", "refuse" (no install), "deaf" (never answers), "gone" (ends at once). FAKE_LOG: calls, one JSON per line.
FAKE_SHUT: a file; once it exists the window is closed."""
import json
import os
import sys

mode, log, shut = os.environ["FAKE_BROWSER"], os.environ["FAKE_LOG"], os.environ.get("FAKE_SHUT", "")
if mode == "gone":
    sys.exit(3)
if sys.platform == "win32":
    import msvcrt
    r, w = [a for a in sys.argv if a.startswith("--remote-debugging-io-pipes=")][0].split("=")[1].split(",")
    r, w = msvcrt.open_osfhandle(int(r), os.O_RDONLY), msvcrt.open_osfhandle(int(w), 0)
else:
    r, w = 3, 4
buf, url = b"", None
with open(log, "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:]}) + "\n")
while True:
    got = os.read(r, 4096)
    if not got:
        break
    buf += got
    while b"\0" in buf:
        raw, buf = buf.split(b"\0", 1)
        d = json.loads(raw)
        with open(log, "a") as f:
            f.write(raw.decode() + "\n")
        if mode == "deaf":
            continue
        a = {"id": d["id"], "result": {}}
        if d["method"] == "PWA.install" and mode == "refuse":
            a = {"id": d["id"], "error": {"message": "not allowed here"}}
        elif d["method"] == "PWA.launch":
            url = d["params"]["url"]
        elif d["method"] == "Target.getTargets":
            a["result"] = {"targetInfos": [{"type": "service_worker", "url": "http://127.0.0.1:1/"}] + ([{"type": "page", "url": url}] if url and not os.path.exists(shut) else [])}
        os.write(w, b'{"method":"Some.event"}\0' + json.dumps(a).encode() + b"\0")
        if d["method"] == "Browser.close":
            sys.exit(0)
