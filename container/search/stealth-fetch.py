#!/usr/bin/env python3
"""Download the stealth browser this image names (CAMOUFOX_BROWSER_VERSION,
CAMOUFOX_BROWSER_SHA256) into $XDG_CACHE_HOME.

The host runs it once, as root, in a container of rs-search-stealth with the
download's folder mounted there (cli/rscore.py _search_stealth_fetch); the
stealth sidecars mount the same folder read-only. The folder is empty when this
starts and nothing here removes anything: the host removes a download that was
cut off, or one of another version, before it runs this again. camoufox checks
the file against the checksum its release index lists; this checks that
checksum is the pinned one.

What camoufox says goes to stdout; stderr holds the reason of a failure, alone.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

VERSION = os.environ["CAMOUFOX_BROWSER_VERSION"]
SHA256 = os.environ["CAMOUFOX_BROWSER_SHA256"]
CACHE = Path(os.environ["XDG_CACHE_HOME"])


# camoufox breaks its lines at the terminal's width (80 without a terminal), and
# its reason for a failure is one line. The longest, a refused connection with its
# address and cause, is about 250 characters; four times that keeps any whole.
LINE_WIDTH = 1000


def fetch() -> None:
    said = ""
    with subprocess.Popen(["camoufox", "fetch", f"official/{VERSION}"], text=True,
                          env={**os.environ, "COLUMNS": str(LINE_WIDTH)},
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        for line in proc.stdout:
            print(line, end="", flush=True)
            if line.startswith("Error"):
                said = line.strip()
    if proc.returncode != 0:
        sys.exit(said or f"camoufox's download ended with exit {proc.returncode}")


def main() -> None:
    if any(CACHE.iterdir()):
        sys.exit("the folder for the download is not empty")
    fetch()
    found = [json.loads(p.read_text()).get("sha256") for p in
             CACHE.glob(f"camoufox/browsers/official/{VERSION}-*/version.json")]
    if found != [SHA256]:
        sys.exit(f"the browser {VERSION} was downloaded with the checksum "
                 f"{', '.join(map(str, found)) or '(none)'}, and this version of RS names "
                 f"{SHA256}: the release or its index changed, so the download is not used; "
                 "a newer version of RS may name the new one")
    subprocess.run(["chmod", "-R", "a+rX", str(CACHE)], check=True)
    # Last: the folder says that the download is complete (service.py
    # FONTCONFIG_DIR — MIRROR). Each sidecar mounts one of its own over it.
    (CACHE / "camoufox" / "fontconfig").mkdir()
    print(f"the stealth browser {VERSION} is downloaded, and its checksum is the pinned one")


if __name__ == "__main__":
    main()
