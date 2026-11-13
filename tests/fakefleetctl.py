"""Stand-in for fleetctl in the gitops tests: records its arguments in $HOME/fleetctl.log,
fails if FLEET_SECRET_X is missing or FAIL_DRYRUN is set. Runs on every OS."""
import os
import sys

with open(os.path.join(os.environ["HOME"], "fleetctl.log"), "a", encoding="utf-8") as f:
    f.write("fleetctl " + " ".join(sys.argv[1:]) + "\n")
if not os.environ.get("FLEET_SECRET_X"):
    print("missing FLEET_SECRET_X")
    sys.exit(1)
if os.environ.get("FAIL_DRYRUN"):
    print("dry-run error: bad thing")
    sys.exit(1)
print("[+] would have applied")
