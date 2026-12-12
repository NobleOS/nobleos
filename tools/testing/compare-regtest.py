#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-3.0-or-later (https://spdx.org/licenses/GPL-3.0-or-later)
# PURPOSE:     Compare two merged regression-test JUnit reports for regressions
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Compare a baseline and a current merged rosautotest JUnit report.

The gate in ``check-known-failures.py`` only fails on test cases that are not
in ``known-failures.txt``, so a listed test can get much worse unnoticed: it
can fail more checks, start to crash or time out, stop early, or disappear
from the report.  This tool compares two reports produced by
``merge-regtest.py`` and reports those cases.

Per ``module:test`` it reports:

* failures that rose by more than a threshold (default: more than
  ``max(2, 10%)`` of the baseline failures);
* an ``error`` element (crash or timeout) where the baseline had none;
* executed checks that dropped by more than a threshold (default 20%),
  which catches a test that now stops early;
* a test that was present in the baseline but is missing now.

By default only tests listed in the known-failures file are considered,
because the gate already covers the rest; ``--all`` considers every test.
The known-failures file is parsed by ``check-known-failures.py`` itself.

Exit status is 0 when there is nothing to report, 1 when something
regressed and 2 on a usage or input error.

Usage:
    compare-regtest.py BASELINE_JUNIT CURRENT_JUNIT \
        [--known-failures known-failures.txt] [--all] [--json]
"""

import argparse
import importlib.util
import json
import os
import sys
import xml.etree.ElementTree as ET

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load_sibling(name, filename):
    """Import a sibling script whose filename is not a module name."""
    path = os.path.join(_HERE, filename)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_known_failures = _load_sibling(
    "check_known_failures", "check-known-failures.py")

DEFAULT_KNOWN_FAILURES = os.path.join(_HERE, "known-failures.txt")

RULE_FAILURES = "failures-increased"
RULE_NEW_ERROR = "new-error"
RULE_EXECUTED = "executed-dropped"
RULE_MISSING = "missing"

RULE_TITLES = {
    RULE_FAILURES: "More failures",
    RULE_NEW_ERROR: "New error",
    RULE_EXECUTED: "Fewer executed checks",
    RULE_MISSING: "Missing from the run",
}


class ReportCase:
    """The counts carried by one JUnit testcase."""

    __slots__ = ("executed", "failures", "skipped", "todo", "error",
                 "error_message")

    def __init__(self, executed=0, failures=0, skipped=0, todo=0,
                 error=False, error_message=""):
        self.executed = executed
        self.failures = failures
        self.skipped = skipped
        self.todo = todo
        self.error = error
        self.error_message = error_message

    def as_dict(self):
        return {
            "executed": self.executed,
            "failures": self.failures,
            "skipped": self.skipped,
            "todo": self.todo,
            "error": self.error,
            "error_message": self.error_message,
        }


def _int_attribute(case, name, key):
    raw = case.get(name)
    if raw is None or raw == "":
        return 0
    try:
        return int(raw)
    except ValueError:
        raise ValueError(
            "test case %r has a non-numeric %s attribute" % (key, name))


def parse_junit(path):
    """Return a dict mapping ``module:test`` to a ReportCase.

    Repeated test cases for the same key are ambiguous in a merged report,
    so they are rejected rather than silently collapsed.
    """
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as e:
        raise ValueError("cannot read JUnit XML %s: %s" % (path, e))

    cases = {}
    for case in root.iter("testcase"):
        key = "%s:%s" % (case.get("classname") or "", case.get("name") or "")
        if key in cases:
            raise ValueError(
                "test case %r appears more than once in %s" % (key, path))
        error = case.find("error")
        cases[key] = ReportCase(
            executed=_int_attribute(case, "executed", key),
            failures=_int_attribute(case, "failures", key),
            skipped=_int_attribute(case, "skipped", key),
            todo=_int_attribute(case, "todo", key),
            error=error is not None,
            error_message=(error.get("message") or "") if error is not None
            else "",
        )
    return cases


def _failure_threshold(baseline_failures, percent, minimum):
    return max(float(minimum), baseline_failures * percent / 100.0)


def _executed_drop_threshold(baseline_executed, percent):
    return baseline_executed * percent / 100.0


def compare(baseline, current, known, include_all=False, failure_percent=10.0,
            failure_min=2, executed_drop_percent=20.0):
    """Return the list of findings for the tests in scope.

    `baseline` and `current` map ``module:test`` to a ReportCase; `known` maps
    ``module:test`` to its known-failure reason.  With `include_all` every
    test is considered, otherwise only listed tests are.
    """
    findings = []
    for key in sorted(set(baseline) | set(current)):
        if not include_all and key not in known:
            continue

        base = baseline.get(key)
        cur = current.get(key)
        if base is None:
            # A test that did not exist in the baseline cannot have regressed.
            continue

        rules = []
        details = {}
        if cur is None:
            rules.append(RULE_MISSING)
        else:
            failures_delta = cur.failures - base.failures
            failures_threshold = _failure_threshold(
                base.failures, failure_percent, failure_min)
            if failures_delta > failures_threshold:
                rules.append(RULE_FAILURES)
                details["failures_delta"] = failures_delta
                details["failures_threshold"] = failures_threshold

            if cur.error and not base.error:
                rules.append(RULE_NEW_ERROR)
                details["new_error_message"] = cur.error_message

            executed_delta = cur.executed - base.executed
            executed_threshold = _executed_drop_threshold(
                base.executed, executed_drop_percent)
            if -executed_delta > executed_threshold:
                rules.append(RULE_EXECUTED)
                details["executed_delta"] = executed_delta
                details["executed_drop_threshold"] = executed_threshold

        if rules:
            findings.append({
                "test": key,
                "listed": key in known,
                "baseline": base.as_dict() if base is not None else None,
                "current": cur.as_dict() if cur is not None else None,
                "rules": rules,
                "details": details,
            })
    return findings


def _describe_baseline(entry):
    if entry is None:
        return "not present"
    parts = ["%d failures" % entry["failures"],
             "%d executed" % entry["executed"]]
    if entry["error"]:
        parts.append("error: %s" % (entry["error_message"] or "error"))
    return ", ".join(parts)


def _describe_current(entry):
    if entry is None:
        return "missing"
    parts = ["%d failures" % entry["failures"],
             "%d executed" % entry["executed"]]
    if entry["error"]:
        parts.append("error: %s" % (entry["error_message"] or "error"))
    return ", ".join(parts)


def render_markdown(report):
    """Render a readable Markdown summary suitable for a step summary."""
    lines = ["## Regression test comparison", ""]
    lines.append("- Baseline: `%s`" % report["baseline"])
    lines.append("- Current: `%s`" % report["current"])
    lines.append("- Scope: %s" % ("all tests" if report["all"]
                                  else "listed tests only"))
    lines.append(
        "- Failure threshold: more than max(%g, %g%% of baseline failures); "
        "executed-drop threshold: more than %g%% of baseline executed"
        % (report["failure_min"], report["failure_percent"],
           report["executed_drop_percent"]))
    lines.append("- Tests compared: %d" % report["compared"])
    lines.append("- Findings: %d" % len(report["findings"]))
    lines.append("")

    if not report["findings"]:
        lines.append("No regressions found.")
        lines.append("")
        return "\n".join(lines)

    lines.append("| Test | Rule | Baseline | Current |")
    lines.append("| --- | --- | --- | --- |")
    for finding in report["findings"]:
        for rule in finding["rules"]:
            lines.append("| `%s` | %s | %s | %s |" % (
                finding["test"], RULE_TITLES[rule],
                _describe_baseline(finding["baseline"]),
                _describe_current(finding["current"])))
    lines.append("")
    return "\n".join(lines)


def build_report(baseline_path, current_path, findings, known, include_all,
                 failure_percent, failure_min, executed_drop_percent,
                 compared):
    return {
        "baseline": baseline_path,
        "current": current_path,
        "all": include_all,
        "failure_percent": failure_percent,
        "failure_min": failure_min,
        "executed_drop_percent": executed_drop_percent,
        "known_failures": len(known),
        "compared": compared,
        "findings": findings,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Compare two merged regression-test JUnit reports and "
                    "report listed tests that got worse."
    )
    parser.add_argument("baseline", help="Baseline merged JUnit XML")
    parser.add_argument("current", help="Current merged JUnit XML")
    parser.add_argument(
        "--known-failures", default=DEFAULT_KNOWN_FAILURES,
        help="Known-failures file (default: %(default)s)")
    parser.add_argument(
        "--all", action="store_true",
        help="Consider every test, not only the listed ones")
    parser.add_argument(
        "--profile", choices=("core", "desktop"), default="core",
        help="Build profile of the runs; scopes '# reason (core):' entries "
             "(default: core)")
    parser.add_argument(
        "--firmware", choices=("bios", "uefi"), default="bios",
        help="Firmware of the runs; scopes '# reason (uefi):' and "
             "'# reason (bios):' entries (default: bios)")
    parser.add_argument(
        "--failure-percent", type=float, default=10.0,
        help="A failure rise is reported when it is more than this percentage "
             "of the baseline failures (default: 10)")
    parser.add_argument(
        "--failure-min", type=int, default=2,
        help="Minimum failure-rise threshold, used when the percentage is "
             "smaller (default: 2)")
    parser.add_argument(
        "--executed-drop-percent", type=float, default=20.0,
        help="An executed-check drop is reported when it is more than this "
             "percentage of the baseline executed checks (default: 20)")
    parser.add_argument(
        "--json", action="store_true",
        help="Print the comparison as JSON instead of Markdown")
    parser.add_argument(
        "--summary", default=None,
        help="Write the Markdown summary to this file")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    if args.failure_percent < 0 or args.failure_min < 0 \
            or args.executed_drop_percent < 0:
        print("error: thresholds must not be negative", file=sys.stderr)
        return 2

    try:
        with open(args.known_failures, "r", encoding="utf-8") as f:
            known_text = f.read()
        known = check_known_failures.parse_known_failures(
            known_text, args.profile, args.firmware)
    except (OSError, UnicodeError) as e:
        print("error: cannot read %s: %s" % (args.known_failures, e),
              file=sys.stderr)
        return 2
    except check_known_failures.KnownFailuresError as e:
        print("error: %s: %s" % (args.known_failures, e), file=sys.stderr)
        return 2

    try:
        baseline = parse_junit(args.baseline)
        current = parse_junit(args.current)
    except ValueError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2

    findings = compare(
        baseline, current, known, include_all=args.all,
        failure_percent=args.failure_percent,
        failure_min=args.failure_min,
        executed_drop_percent=args.executed_drop_percent)
    compared = len(baseline) if args.all else len(set(baseline) & set(known))
    report = build_report(
        args.baseline, args.current, findings, known, args.all,
        args.failure_percent, args.failure_min, args.executed_drop_percent,
        compared)
    summary = render_markdown(report)

    if args.summary:
        with open(args.summary, "w", encoding="utf-8") as f:
            f.write(summary)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(summary)

    for finding in findings:
        print("error: %s regressed: %s"
              % (finding["test"], ", ".join(finding["rules"])),
              file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
