#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Merge sharded regression-test JUnit and result files
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Merge the per-shard outputs of qemu-regtest.py into one report.

Each input directory holds what one `qemu-regtest.py ISO ... --shard K/N`
invocation wrote: ``result.json`` and, when any test or start result exists,
``junit.xml``.  The merged report is
written to OUT_DIR as ``junit.xml`` (all test cases, totals summed) and
``result.json`` (``pass`` only when every input passed), so
``check-known-failures.py`` can run once on the whole result unchanged.

With ``--expected-modules`` (the checked-in ``module-durations.json``), the
merge also fails when a module that the ISO is expected to run has no test
case in any shard, which catches a shard that silently did not run.  With
``--excluded`` (the exclude list the run was given), a module is not required
when it has no test case left to run: its ``gating_cases`` in the durations
file is 0.  A module without that field is not required only when the exclude
list names it.

Usage:
    merge-regtest.py OUT_DIR DIR [DIR...] [--expected-modules file.json] \
        [--excluded exclude.txt]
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

from regtest_common import load_test_files, modules_of_test_files  # noqa: E402


def _load_gate_module():
    path = os.path.join(_HERE, "check-known-failures.py")
    spec = importlib.util.spec_from_file_location("check_known_failures", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load_gate_module()

TOTAL_ATTRIBUTES = ("tests", "failures", "errors", "executed", "skipped",
                    "todo")
FLOAT_ATTRIBUTES = ("time",)


def load_result(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_junit(path):
    try:
        return ET.parse(path).getroot()
    except (OSError, ET.ParseError) as e:
        raise ValueError("cannot read JUnit XML %s: %s" % (path, e))


def load_expected_modules(path):
    """Return {module: gating case count or None} from a durations file."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    modules = data.get("modules", data) if isinstance(data, dict) else {}
    expected = {}
    for module, info in modules.items():
        count = info.get("gating_cases") if isinstance(info, dict) else None
        expected[str(module)] = count if isinstance(count, int) else None
    return expected


def merge_junit(roots):
    """Return a new <testsuites> element holding every input's suites."""
    merged = ET.Element("testsuites")
    totals = {name: 0 for name in TOTAL_ATTRIBUTES}
    totals.update({name: 0.0 for name in FLOAT_ATTRIBUTES})
    for root in roots:
        for suite in root.findall("testsuite"):
            merged.append(suite)
        for name in TOTAL_ATTRIBUTES:
            totals[name] += int(root.get(name) or 0)
        for name in FLOAT_ATTRIBUTES:
            totals[name] += float(root.get(name) or 0.0)
    for name, value in totals.items():
        merged.set(name, str(value) if name in TOTAL_ATTRIBUTES
                   else "%.3f" % value)
    return merged


def _sum_phases(results):
    phases = {}
    for result in results:
        for name, seconds in (result.get("phases") or {}).items():
            phases[name] = round(phases.get(name, 0.0) + float(seconds or 0.0),
                                 2)
    return phases


def merge(input_dirs, expected_modules=None, installed_modules=None,
          excluded=None):
    """Merge result.json/junit.xml from each input directory.

    With both `expected_modules` and `installed_modules`, only modules that
    have a test binary on the ISO are required: a module that disappeared
    from the build is not reported missing, while a module whose binary exists
    but whose results vanished is.

    With `excluded` (the run's exclude list, a list of module:test keys), an
    expected module with no gating cases left is not required: a gating run
    excludes every known-failing case, so a module that consists only of such
    cases produces no results.  `expected_modules` may be a mapping of module
    to its gating case count (from the durations file); a module whose count
    is unknown is not required only when the exclude list names it.  A
    module that still has cases to run must produce results, so a module that
    silently stopped running is caught even though it has listed cases.
    """
    results = []
    roots = []
    inputs = []
    for directory in input_dirs:
        result_path = os.path.join(directory, "result.json")
        if not os.path.isfile(result_path):
            raise ValueError("no result.json in %s" % directory)
        result = load_result(result_path)
        results.append(result)
        junit_path = os.path.join(directory, "junit.xml")
        if os.path.isfile(junit_path):
            roots.append(load_junit(junit_path))
        elif result.get("pass") is True:
            raise ValueError(
                "%s passed but wrote no junit.xml" % directory)
        inputs.append({
            "directory": os.path.abspath(directory),
            "pass": result.get("pass") is True,
            "reason": result.get("reason"),
            "seconds": result.get("seconds"),
            "tests": (result.get("totals") or {}).get("tests"),
            "shard": result.get("shard"),
        })

    merged_junit = merge_junit(roots)

    cases = {}
    duplicates = []
    for case in merged_junit.iter("testcase"):
        key = "%s:%s" % (case.get("classname") or "",
                         case.get("name") or "")
        if key in cases:
            duplicates.append(key)
        cases[key] = True

    missing_modules = []
    if expected_modules is not None:
        expected = set(expected_modules)
        if installed_modules:
            expected &= set(installed_modules)
        if excluded is not None:
            counts = (expected_modules
                      if isinstance(expected_modules, dict) else {})
            named = {key.split(":", 1)[0] for key in excluded}
            expected = {
                module for module in expected
                if counts.get(module) != 0
                and not (counts.get(module) is None and module in named)}
        present = {case.get("classname") or ""
                   for case in merged_junit.iter("testcase")}
        missing_modules = sorted(expected - present)

    failing = [entry for entry in inputs if not entry["pass"]]
    passed = bool(inputs) and not failing and not duplicates \
        and not missing_modules
    if passed:
        reason = "checkpoint"
    elif not inputs:
        reason = "no_results"
    elif failing:
        reason = failing[0]["reason"] or "failed"
    elif duplicates:
        reason = "duplicate_test_cases"
    else:
        reason = "missing_modules"

    totals = {name: merged_junit.get(name) for name in TOTAL_ATTRIBUTES}
    return {
        "pass": passed,
        "reason": reason,
        "seconds": round(sum(float(result.get("seconds") or 0.0)
                             for result in results), 2),
        "phases": _sum_phases(results),
        "inputs": inputs,
        "totals": {
            "tests": int(totals["tests"] or 0),
            "failures": int(totals["failures"] or 0),
            "errors": int(totals["errors"] or 0),
            "executed": int(totals["executed"] or 0),
            "skipped": int(totals["skipped"] or 0),
            "todo": int(totals["todo"] or 0),
        },
        "missing_modules": missing_modules,
        "duplicate_test_cases": sorted(set(duplicates)),
    }, merged_junit


def write_outputs(out_dir, result, merged_junit):
    os.makedirs(out_dir, exist_ok=True)
    junit_path = os.path.join(out_dir, "junit.xml")
    tree = ET.ElementTree(merged_junit)
    if hasattr(ET, "indent"):
        ET.indent(tree, space="  ")
    tree.write(junit_path, encoding="utf-8", xml_declaration=True)
    result["junit"] = junit_path
    result_path = os.path.join(out_dir, "result.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    return result_path


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Merge per-shard qemu-regtest.py outputs into one report."
    )
    parser.add_argument("out", help="Output directory for junit.xml and "
                                    "result.json")
    parser.add_argument("inputs", nargs="*", metavar="DIR",
                        help="Per-shard or install output directories")
    parser.add_argument("--expected-modules", default=None,
                        help="JSON with a modules mapping; a module without "
                             "a test case fails the merge")
    parser.add_argument("--installed-test-files", default=None,
                        help="test-files.txt listed from the ISO; only "
                             "modules with a test binary are required")
    parser.add_argument("--excluded", default=None, metavar="FILE",
                        help="Exclude list the run was given, one "
                             "module:test per line; a module with no gating "
                             "cases left is not required to produce results")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    expected = None
    installed = None
    excluded = None
    if args.excluded:
        try:
            excluded = gate.load_excluded(args.excluded)
        except (OSError, UnicodeError) as e:
            print("error: cannot read %s: %s" % (args.excluded, e),
                  file=sys.stderr)
            return 2
        except gate.KnownFailuresError as e:
            print("error: %s: %s" % (args.excluded, e), file=sys.stderr)
            return 2
    if args.expected_modules:
        try:
            expected = load_expected_modules(args.expected_modules)
        except (OSError, ValueError, TypeError) as e:
            print("error: cannot read %s: %s" % (args.expected_modules, e),
                  file=sys.stderr)
            return 2
    if args.installed_test_files:
        try:
            installed = modules_of_test_files(
                load_test_files(args.installed_test_files))
        except (OSError, ValueError) as e:
            print("error: cannot read %s: %s"
                  % (args.installed_test_files, e), file=sys.stderr)
            return 2
    try:
        result, merged_junit = merge(args.inputs, expected, installed,
                                     excluded)
    except (OSError, ValueError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    write_outputs(args.out, result, merged_junit)

    for entry in result["inputs"]:
        if not entry["pass"]:
            print("error: %s did not pass: %s"
                  % (entry["directory"], entry["reason"]), file=sys.stderr)
    for key in result["duplicate_test_cases"]:
        print("error: test case in more than one shard: %s" % key,
              file=sys.stderr)
    for module in result["missing_modules"]:
        print("error: no results for module: %s" % module, file=sys.stderr)
    print(json.dumps({key: result[key] for key in (
        "pass", "reason", "seconds", "phases", "totals",
        "missing_modules")}))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
