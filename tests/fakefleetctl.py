"""Stand-in for fleetctl in the gitops tests: records its arguments in $HOME/fleetctl.log,
fails if FLEET_SECRET_X is missing or FAIL_DRYRUN is set;
FAIL_DOWNLOAD=<cause> prints a failed package download with that cause. Runs on every OS."""
import os
import sys

with open(os.path.join(os.environ["HOME"], "fleetctl.log"), "a", encoding="utf-8") as f:
    f.write("fleetctl " + " ".join(sys.argv[1:]) + "\n")
if not os.environ.get("FLEET_SECRET_X"):
    print("missing FLEET_SECRET_X")
    sys.exit(1)
if os.environ.get("FAIL_DOWNLOAD"):  # a vendor server dropping the connection, as fleetctl prints it
    url = os.environ.get("DOWNLOAD_URL", "http://127.0.0.1:9/Tool-1.0-x64.msi")
    print("[+] downloading software package - Tool ...")
    print("Error: could not download software package Tool")
    print('Error: applying software installers for fleet "Test": performing request for URL "%s": '
          'Get "%s": %s' % (url, url, os.environ["FAIL_DOWNLOAD"]))
    sys.exit(1)
if os.environ.get("FAIL_DRYRUN"):
    print("dry-run error: bad thing")
    sys.exit(1)
print("[+] would have applied")
