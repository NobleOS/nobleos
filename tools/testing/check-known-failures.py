#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Fail a regression-test run on tests that are not known failures
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Compare a rosautotest JUnit report with the known-failures list.

The gate fails (exit 1) when a test case failed, errored, crashed, timed out
or produced no result and is not listed in the known-failures file, when the
run did not reach its checkpoint (``result.json`` has ``pass`` false), or when
a module named in the known-failures file produced no results at all.  It
warns but still exits 0 for listed tests that now pass, so they can be
removed from the list.

The known-failures file holds one ``module:test`` per line.  A line
``# reason: ...`` applies to every entry below it until the next reason line;
blank lines and other comments are ignored.  A line ``# reason (core): ...``
starts entries that are known failures only in core runs, because the test
needs a component that only the desktop profile ships; a desktop run treats
them as unlisted.  The same form scopes entries to one firmware:
``# reason (uefi): ...`` lists failures that only a UEFI run has, and
``# reason (bios): ...`` the opposite.  Scopes may be combined, for example
``# reason (core, uefi): ...``.  An entry before any reason, a duplicate
entry, an unknown scope or a malformed line is rejected (exit 2).

With ``--excluded FILE`` the gate runs in gating mode: the run was given the
same ``module:test`` lines as its exclude list, so those cases have no
results.  Excluded entries are not reported as listed tests with no results,
and a module whose every listed case was excluded is not reported missing.
The ``newly passing`` list is left out, since the excluded tests never ran.

Usage:
    check-known-failures.py junit.xml --result result.json \
        --known-failures known-failures.txt [--firmware bios] \
        [--excluded exclude.txt] [--summary summary.md]
"""

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

REASON_RE = re.compile(
    r"^#\s*reason(?:\s*\((?P<scopes>[^)]*)\))?:\s*(?P<reason>.*)$")
ABSENT_RE = re.compile(r"^#\s*absent-on-core:\s*(?P<module>[^\s:]+)$")
ENTRY_RE = re.compile(r"^[^\s:]+:[^\s:]+$")

# A scope names the profile or the firmware an entry applies to.  An entry
# without one applies everywhere.
PROFILE_SCOPES = ("core", "desktop")
FIRMWARE_SCOPES = ("bios", "uefi")
SCOPES = PROFILE_SCOPES + FIRMWARE_SCOPES


class KnownFailuresError(Exception):
    """The known-failures file is malformed."""


def _parse_scopes(text, lineno):
    """Split a ``# reason (...)`` scope list and reject unknown names."""
    scopes = [scope.strip() for scope in text.split(",")]
    if not any(scopes):
        raise KnownFailuresError("line %d: empty scope" % lineno)
    for scope in scopes:
        if not scope:
            raise KnownFailuresError(
                "line %d: empty scope name" % lineno)
        if scope not in SCOPES:
            raise KnownFailuresError(
                "line %d: unknown scope %r" % (lineno, scope))
    return scopes


def _scope_matches(scopes, profile, firmware):
    """Return True when an entry with `scopes` applies to this run.

    Only the dimensions the scope names are checked, so ``(core, uefi)``
    needs both to match while ``(uefi)`` matches any profile.  `profile` or
    `firmware` may be None, which means the caller accepts every value of
    that dimension.
    """
    profiles = [scope for scope in scopes if scope in PROFILE_SCOPES]
    firmwares = [scope for scope in scopes if scope in FIRMWARE_SCOPES]
    if profiles and profile is not None and profile not in profiles:
        return False
    if firmwares and firmware is not None and firmware not in firmwares:
        return False
    return True


def parse_known_failures(text, profile=None, firmware=None):
    """Return an ordered dict mapping ``module:test`` to its reason.

    Entries under a ``# reason (core):`` line are left out when `profile`
    is given and is not ``core``.  Entries under a ``# reason (uefi):`` or
    ``# reason (bios):`` line are left out when `firmware` is given and does
    not match.
    """
    entries = {}
    skipped = set()
    reason = None
    scopes = []
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            match = REASON_RE.match(line)
            if match:
                reason = match.group("reason").strip()
                raw_scopes = match.group("scopes")
                scopes = (_parse_scopes(raw_scopes, lineno)
                          if raw_scopes is not None else [])
                if not reason:
                    raise KnownFailuresError(
                        "line %d: empty reason" % lineno)
            continue
        if reason is None:
            raise KnownFailuresError(
                "line %d: %r has no reason" % (lineno, line))
        if not ENTRY_RE.match(line):
            raise KnownFailuresError(
                "line %d: %r is not module:test" % (lineno, line))
        if line in entries or line in skipped:
            raise KnownFailuresError(
                "line %d: duplicate entry %r" % (lineno, line))
        if not _scope_matches(scopes, profile, firmware):
            skipped.add(line)
            continue
        entries[line] = reason
    return entries


def parse_excluded(text):
    """Return the ``module:test`` keys of an exclude list, in file order.

    Blank lines and comments are ignored; a malformed entry is rejected.
    Duplicates are kept once, at their first position.
    """
    entries = []
    seen = set()
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if not ENTRY_RE.match(line):
            raise KnownFailuresError(
                "line %d: %r is not module:test" % (lineno, line))
        if line not in seen:
            entries.append(line)
            seen.add(line)
    return entries


def load_excluded(path):
    """Read an exclude list from `path`; see `parse_excluded`."""
    with open(path, "r", encoding="utf-8") as f:
        return parse_excluded(f.read())


def parse_absent_modules(text):
    """Return the modules marked ``# absent-on-core: <module>``.

    These are suites that the core testcd does not contain because their
    component is desktop-only. The gate must not report their known-failure
    entries as missing, but every other absent module is still an error.
    """
    absent = set()
    for raw_line in text.splitlines():
        match = ABSENT_RE.match(raw_line.strip())
        if match:
            absent.add(match.group("module"))
    return absent


def parse_junit(path):
    """Return a dict mapping ``module:test`` to whether it failed.

    A test case fails when it has a ``failure`` or ``error`` child or a
    nonzero rosautotest ``failures`` attribute.  Repeated test cases for the
    same key (for example from two modules merged under one name) are
    recorded as failing if any of them failed.
    """
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as e:
        raise ValueError("cannot read JUnit XML %s: %s" % (path, e))

    cases = {}
    for case in root.iter("testcase"):
        key = "%s:%s" % (case.get("classname") or "", case.get("name") or "")
        failing = any(child.tag in ("failure", "error") for child in case)
        try:
            failing = failing or int(case.get("failures") or 0) > 0
        except ValueError:
            raise ValueError(
                "test case %r has a non-numeric failures attribute" % key)
        cases[key] = cases.get(key, False) or failing
    return cases


def load_result(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def module_of(key):
    return key.split(":", 1)[0]


def evaluate(cases, known, result, absent_modules=(), excluded=None):
    """Compare a run with the known-failures entries.

    `cases` maps module:test to a passed/failed boolean, `known` maps
    module:test to a reason, `result` is the parsed result.json and
    `absent_modules` names suites that the profile does not ship. When
    `excluded` is given (gating mode), it holds the module:test keys the run
    was told to skip; those cases have no results and a module whose every
    listed case was excluded may have none either. Returns a dict with the
    derived lists and whether the gate passes.
    """
    gating = excluded is not None
    excluded = set(excluded or ())
    absent = set(absent_modules or ())
    effective_known = {key: reason for key, reason in known.items()
                       if module_of(key) not in absent}
    failing = sorted(key for key, failed in cases.items() if failed)
    new_failures = [key for key in failing if key not in effective_known]
    # Excluded tests never run in gating mode, so nothing can be said about
    # whether they now pass.
    newly_passing = [] if gating else sorted(
        key for key in effective_known if key in cases and not cases[key])

    reached_checkpoint = result.get("pass") is True
    # A run that never reached its checkpoint did not execute the suite, so
    # every entry is absent; report the checkpoint failure instead of listing
    # all of them.
    listed_missing = []
    missing_modules = []
    if reached_checkpoint:
        listed_missing = sorted(
            key for key in effective_known
            if key not in cases and key not in excluded)
        known_by_module = {}
        for key in effective_known:
            known_by_module.setdefault(module_of(key), []).append(key)
        result_modules = {module_of(key) for key in cases}
        missing_modules = sorted(
            module for module, keys in known_by_module.items()
            if module not in result_modules
            and not all(key in excluded for key in keys))

    passed = (reached_checkpoint and not new_failures and not missing_modules)
    return {
        "passed": passed,
        "reached_checkpoint": reached_checkpoint,
        "run_reason": result.get("reason"),
        "gating": gating,
        "excluded_tests": len(excluded) if gating else 0,
        "tests": len(cases),
        "failing": failing,
        "new_failures": new_failures,
        "newly_passing": newly_passing,
        "listed_missing": listed_missing,
        "missing_modules": missing_modules,
    }


def render_summary(report):
    lines = ["## Regression test gate", ""]
    lines.append("- Result: **%s**" % ("pass" if report["passed"] else "fail"))
    if not report["reached_checkpoint"]:
        lines.append(
            "- The run did not reach its checkpoint (reason: `%s`)"
            % (report["run_reason"] or "unknown"))
    lines.append("- Test cases: %d" % report["tests"])
    if report.get("gating"):
        lines.append("- Excluded test cases: %d" % report["excluded_tests"])
    lines.append(
        "- Failing test cases: %d (listed %d, new %d)"
        % (len(report["failing"]),
           len(report["failing"]) - len(report["new_failures"]),
           len(report["new_failures"])))
    if report["missing_modules"]:
        lines.append(
            "- Modules with no results: %s"
            % ", ".join("`%s`" % module
                        for module in report["missing_modules"]))
    lines.append("")
    lines.append("### New failures")
    lines.append("")
    if report["new_failures"]:
        lines.extend("- `%s`" % key for key in report["new_failures"])
    else:
        lines.append("None.")
    if not report.get("gating"):
        lines.append("")
        lines.append("### Newly passing tests")
        lines.append("")
        if report["newly_passing"]:
            lines.append(
                "Remove these from the known-failures list:")
            lines.append("")
            lines.extend("- `%s`" % key for key in report["newly_passing"])
        else:
            lines.append("None.")
    if report["listed_missing"]:
        lines.append("")
        lines.append("### Listed tests with no results")
        lines.append("")
        lines.extend("- `%s`" % key for key in report["listed_missing"])
    lines.append("")
    return "\n".join(lines)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Gate a rosautotest run against the known-failures list."
    )
    parser.add_argument("junit", help="JUnit XML written by rosautotest-junit.py")
    parser.add_argument(
        "--known-failures", required=True,
        help="Known-failures file (module:test with # reason lines)")
    parser.add_argument(
        "--result", required=True,
        help="result.json written by qemu-regtest.py")
    parser.add_argument(
        "--summary", default=None,
        help="Write a Markdown summary to this file")
    parser.add_argument(
        "--profile", choices=("core", "desktop"), default="core",
        help="Build profile of the run; core ignores suites marked "
             "'# absent-on-core', desktop ignores entries under "
             "'# reason (core):' (default: core)")
    parser.add_argument(
        "--firmware", choices=("bios", "uefi"), default="bios",
        help="Firmware of the run; entries under '# reason (uefi):' or "
             "'# reason (bios):' that name the other firmware are ignored "
             "(default: bios)")
    parser.add_argument(
        "--excluded", default=None, metavar="FILE",
        help="Exclude list the run was given, one module:test per line; "
             "turns on gating mode")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    try:
        with open(args.known_failures, "r", encoding="utf-8") as f:
            known_text = f.read()
        known = parse_known_failures(known_text, args.profile, args.firmware)
        absent = parse_absent_modules(known_text)
    except (OSError, UnicodeError) as e:
        print("error: cannot read %s: %s" % (args.known_failures, e),
              file=sys.stderr)
        return 2
    except KnownFailuresError as e:
        print("error: %s: %s" % (args.known_failures, e), file=sys.stderr)
        return 2

    excluded = None
    if args.excluded:
        try:
            excluded = load_excluded(args.excluded)
        except (OSError, UnicodeError) as e:
            print("error: cannot read %s: %s" % (args.excluded, e),
                  file=sys.stderr)
            return 2
        except KnownFailuresError as e:
            print("error: %s: %s" % (args.excluded, e), file=sys.stderr)
            return 2

    try:
        result = load_result(args.result)
    except (OSError, ValueError) as e:
        print("error: cannot read %s: %s" % (args.result, e),
              file=sys.stderr)
        return 2

    # qemu-regtest.py writes no JUnit report when the run fails before any
    # test starts, for example when the unattended setup does not complete.
    # That is a checkpoint failure, not an unreadable report.
    if not os.path.exists(args.junit) and result.get("pass") is not True:
        cases = {}
    else:
        try:
            cases = parse_junit(args.junit)
        except ValueError as e:
            print("error: %s" % e, file=sys.stderr)
            return 2

    report = evaluate(cases, known, result,
                      absent if args.profile == "core" else (), excluded)
    summary = render_summary(report)

    if args.summary:
        with open(args.summary, "w", encoding="utf-8") as f:
            f.write(summary)

    for key in report["newly_passing"]:
        print("warning: listed test now passes: %s" % key, file=sys.stderr)
    for key in report["new_failures"]:
        print("error: unlisted failing test: %s" % key, file=sys.stderr)
    for module in report["missing_modules"]:
        print("error: no results for module: %s" % module, file=sys.stderr)
    if not report["reached_checkpoint"]:
        print("error: the run did not reach its checkpoint (reason: %s)"
              % (report["run_reason"] or "unknown"), file=sys.stderr)

    print(summary)
    if not report["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
