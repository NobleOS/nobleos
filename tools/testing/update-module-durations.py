#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Regenerate module-durations.json from a merged regression run
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Regenerate the shard-balancing data from a merged regression report.

qemu-regtest.py splits the test modules over shards by the seconds in
``module-durations.json``, and merge-regtest.py uses its module list to
report modules that never ran.  Both should describe the profile the
regression job tests, so this tool rebuilds the file from the merged
``junit.xml`` of one run of that job:

- the modules are the test suites of the report (``setup`` excluded);
- each module's seconds are the suite's time, plus ``--crash-seconds`` for
  every test case that ended in a guest crash, since the restart that
  follows is time the shard spends on that module;
- each module keeps the test binaries listed for it in the current file.
  A module without a list there gets an empty one and a warning.

Usage:
    update-module-durations.py JUNIT --source TEXT [--durations PATH]
"""

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DURATIONS = os.path.join(_HERE, "module-durations.json")
DEFAULT_CRASH_SECONDS = 40.0

COMMENT = (
    "Per-module wall time (seconds) from the merged JUnit report of a "
    "regression run, plus a fixed cost for each guest crash, and the test "
    "binaries each module owns on the installed disk. qemu-regtest.py "
    "balances shards by seconds; the file list lets 'run' work without "
    "--test-files. Regenerate with update-module-durations.py."
)


def module_seconds(junit_path, crash_seconds=DEFAULT_CRASH_SECONDS):
    """Return {module: seconds} and {module: crash count} from a report."""
    root = ET.parse(junit_path).getroot()
    seconds = {}
    crashes = {}
    for suite in root.iter("testsuite"):
        name = suite.get("name") or ""
        if not name or name == "setup":
            continue
        total = float(suite.get("time") or 0.0)
        count = 0
        for case in suite.iter("testcase"):
            error = case.find("error")
            if error is not None and (error.get("message") or "") == "crash":
                count += 1
        seconds[name] = seconds.get(name, 0.0) + total + count * crash_seconds
        crashes[name] = crashes.get(name, 0) + count
    return seconds, crashes


def build(junit_path, current, source, crash_seconds=DEFAULT_CRASH_SECONDS):
    """Return the new file's data and the modules missing a file list."""
    seconds, _ = module_seconds(junit_path, crash_seconds)
    old_modules = current.get("modules", {}) if isinstance(current, dict) else {}
    modules = {}
    missing = []
    for name in sorted(seconds):
        old = old_modules.get(name)
        files = list(old.get("files", [])) if isinstance(old, dict) else []
        if not files:
            missing.append(name)
        modules[name] = {"seconds": round(seconds[name], 2), "files": files}
    data = {
        "_comment": COMMENT,
        "generated_from": source,
        "files_from": current.get("files_from", "") if isinstance(current, dict) else "",
        "modules": modules,
    }
    return data, missing


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("junit", help="merged junit.xml of a regression run")
    parser.add_argument("--source", required=True,
                        help="text for 'generated_from', e.g. the run that produced the report")
    parser.add_argument("--durations", default=DEFAULT_DURATIONS,
                        help="file to read the file lists from and rewrite (default: %(default)s)")
    parser.add_argument("--crash-seconds", type=float, default=DEFAULT_CRASH_SECONDS,
                        help="added per crashed test case (default: %(default)s)")
    args = parser.parse_args(argv)

    with open(args.durations, "r", encoding="utf-8") as f:
        current = json.load(f)
    data, missing = build(args.junit, current, args.source, args.crash_seconds)
    for name in missing:
        print("warning: no test binaries listed for module %s" % name, file=sys.stderr)
    with open(args.durations, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, sort_keys=False)
        f.write("\n")
    total = sum(m["seconds"] for m in data["modules"].values())
    print("%d modules, %.0f s" % (len(data["modules"]), total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
