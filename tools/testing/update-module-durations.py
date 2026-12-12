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
- each module's ``seconds`` are the suite's time, plus ``--crash-seconds``
  for every test case that ended in a guest crash, since the restart that
  follows is time the shard spends on that module;
- each module's ``gating_seconds`` are the times of its test cases that are
  not listed in ``known-failures.txt``, plus the same crash cost for the
  unlisted crashes.  An excluding run balances shards with that value;
- each module keeps the test binaries listed for it in the current file, or
  gets them from ``--test-files`` (the run's test-files.txt).  A module
  without a list gets an empty one and a warning.

Usage:
    update-module-durations.py JUNIT --source TEXT [--durations PATH] \
        [--known-failures PATH] [--test-files PATH]
"""

import argparse
import importlib.util
import json
import os
import sys
import xml.etree.ElementTree as ET

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from regtest_common import load_test_files, module_of_test_file  # noqa: E402
DEFAULT_DURATIONS = os.path.join(_HERE, "module-durations.json")
DEFAULT_KNOWN_FAILURES = os.path.join(_HERE, "known-failures.txt")
DEFAULT_CRASH_SECONDS = 40.0

COMMENT = (
    "Per-module wall time (seconds) from the merged JUnit report of a "
    "regression run, plus a fixed cost for each guest crash, and the test "
    "binaries each module owns on the installed disk. 'seconds' is the "
    "whole module; 'gating_seconds' counts only the test cases that are not "
    "in known-failures.txt, and 'gating_cases' is how many such cases the "
    "module has; merge-regtest.py lets a gating run skip only the modules "
    "with none. qemu-regtest.py balances shards by 'seconds', "
    "and by 'gating_seconds' when it excludes those cases; the file list "
    "lets 'run' work without --test-files. Regenerate with "
    "update-module-durations.py."
)


def _load_gate_module():
    path = os.path.join(_HERE, "check-known-failures.py")
    spec = importlib.util.spec_from_file_location("check_known_failures", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load_gate_module()


def load_known_failures(path):
    """Return the known-failures entries from `path`, whatever their reason."""
    with open(path, "r", encoding="utf-8") as f:
        return gate.parse_known_failures(f.read())


def module_durations(junit_path, crash_seconds=DEFAULT_CRASH_SECONDS,
                     known=()):
    """Return (full, gating, crash counts, gating case counts) per module.

    `known` holds the ``module:test`` keys of the known-failures list; their
    time is left out of the gating seconds, and they are not counted as
    gating cases.
    """
    known = set(known)
    root = ET.parse(junit_path).getroot()
    seconds = {}
    gating = {}
    crashes = {}
    gating_cases = {}
    for suite in root.iter("testsuite"):
        name = suite.get("name") or ""
        if not name or name == "setup":
            continue
        total = float(suite.get("time") or 0.0)
        gating_total = 0.0
        gating_count = 0
        count = 0
        for case in suite.iter("testcase"):
            key = "%s:%s" % (case.get("classname") or "",
                             case.get("name") or "")
            error = case.find("error")
            crashed = (error is not None
                       and (error.get("message") or "") == "crash")
            if crashed:
                count += 1
            if key not in known:
                gating_count += 1
                gating_total += float(case.get("time") or 0.0)
                if crashed:
                    gating_total += crash_seconds
        seconds[name] = seconds.get(name, 0.0) + total + count * crash_seconds
        gating[name] = gating.get(name, 0.0) + gating_total
        crashes[name] = crashes.get(name, 0) + count
        gating_cases[name] = gating_cases.get(name, 0) + gating_count
    return seconds, gating, crashes, gating_cases


def module_seconds(junit_path, crash_seconds=DEFAULT_CRASH_SECONDS):
    """Return {module: seconds} and {module: crash count} from a report."""
    seconds, _, crashes, _ = module_durations(junit_path, crash_seconds)
    return seconds, crashes


def files_by_module(test_files):
    """Map each module to the test binaries rosautotest derives from it."""
    mapping = {}
    for name in test_files:
        mapping.setdefault(module_of_test_file(name), []).append(name)
    return {module: sorted(names) for module, names in mapping.items()}


def build(junit_path, current, source, crash_seconds=DEFAULT_CRASH_SECONDS,
          known=(), test_files=None):
    """Return the new file's data and the modules missing a file list.

    With `test_files` (the run's test-files.txt), the binaries of each module
    come from that list and `files_from` describes it.  Without it the lists
    of the current file are kept.
    """
    seconds, gating, _, gating_cases = module_durations(
        junit_path, crash_seconds, known)
    old_modules = current.get("modules", {}) if isinstance(current, dict) else {}
    installed = files_by_module(test_files) if test_files is not None else None
    modules = {}
    missing = []
    for name in sorted(seconds):
        if installed is not None:
            files = installed.get(name, [])
        else:
            old = old_modules.get(name)
            files = list(old.get("files", [])) if isinstance(old, dict) else []
        if not files:
            missing.append(name)
        modules[name] = {
            "seconds": round(seconds[name], 2),
            "gating_seconds": round(gating.get(name, 0.0), 2),
            "gating_cases": gating_cases.get(name, 0),
            "files": files,
        }
    if test_files is not None:
        files_from = ("the test-files.txt of the run (%d binaries, %d modules)"
                      % (len(test_files), len(installed)))
    elif isinstance(current, dict):
        files_from = current.get("files_from", "")
    else:
        files_from = ""
    data = {
        "_comment": COMMENT,
        "generated_from": source,
        "files_from": files_from,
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
    parser.add_argument("--known-failures", default=DEFAULT_KNOWN_FAILURES,
                        help="known-failures file that defines the gating set "
                             "(default: %(default)s)")
    parser.add_argument("--test-files", default=None,
                        help="test-files.txt of the run, used to fill each "
                             "module's binary list")
    parser.add_argument("--crash-seconds", type=float, default=DEFAULT_CRASH_SECONDS,
                        help="added per crashed test case (default: %(default)s)")
    args = parser.parse_args(argv)

    with open(args.durations, "r", encoding="utf-8") as f:
        current = json.load(f)
    try:
        known = load_known_failures(args.known_failures)
    except (OSError, UnicodeError, gate.KnownFailuresError) as e:
        print("error: cannot read %s: %s" % (args.known_failures, e),
              file=sys.stderr)
        return 2
    test_files = None
    if args.test_files:
        try:
            test_files = load_test_files(args.test_files)
        except (OSError, UnicodeError) as e:
            print("error: cannot read %s: %s" % (args.test_files, e),
                  file=sys.stderr)
            return 2
    data, missing = build(args.junit, current, args.source, args.crash_seconds,
                          known, test_files)
    for name in missing:
        print("warning: no test binaries listed for module %s" % name, file=sys.stderr)
    with open(args.durations, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, sort_keys=False)
        f.write("\n")
    total = sum(m["seconds"] for m in data["modules"].values())
    gating_total = sum(m["gating_seconds"] for m in data["modules"].values())
    print("%d modules, %.0f s (%.0f s gating)"
          % (len(data["modules"]), total, gating_total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
