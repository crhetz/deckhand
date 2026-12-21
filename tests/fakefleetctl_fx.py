"""Stand-in for fleetctl in the fx tests: prints what fleetctl would see (its arguments, whether
the CONFIG file exists, its mode and context, whether it holds the token) and writes the
CONFIG path to $HOME/fx-config-path so the test can check the file is gone afterwards."""
import os
import stat
import sys

conf = os.environ.get("CONFIG", "")
with open(os.path.join(os.environ["HOME"], "fx-config-path"), "w", encoding="utf-8") as f:
    f.write(conf)
print("ARGS " + " ".join(sys.argv[1:]))
print("CONTEXT " + os.environ.get("CONTEXT", ""))
print("API_TOKEN_ENV " + ("set" if os.environ.get("FLEET_API_TOKEN") else "unset"))
if conf and os.path.isfile(conf):
    text = open(conf, encoding="utf-8").read()
    print("CONFIG exists")
    print("HAS_TOKEN " + ("yes" if "token: tok" in text else "no"))
    if os.name != "nt":
        print("MODE %o" % stat.S_IMODE(os.stat(conf).st_mode))
        print("DIRMODE %o" % stat.S_IMODE(os.stat(os.path.dirname(conf)).st_mode))
else:
    print("CONFIG none")
sys.exit(int(os.environ.get("FX_EXIT", "0")))
