#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Parse rosautotest serial output into JUnit XML
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Turn the serial log of a rosautotest run into JUnit XML.

rosautotest runs each test binary once per test and passes its output through
DbgPrint, so the serial log contains:

    Running Wine Test, Module: kernel32, Test: actctx
    ...test output...
    actctx: 42 tests executed (0 marked as todo, 1 failure), 2 skipped.
    Test actctx completed in 0.12 seconds.

A test that spawns child processes prints one summary per child and one for
the parent at the end, all with the test's name. When the parent dies (a
crash, a reboot or rosautotest's test timeout) rosautotest still prints the
completion line, and the last summary may be a child's. A test with no
completion line, with a timeout marker, or with check output after its last
summary did not complete and is reported as JUnit <error>; the counts from
the last summary are kept.
"""

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

RUNNING_RE = re.compile(
    r"^Running Wine Test, Module: (?P<module>[^,]+), Test: (?P<test>.+?)\s*$"
)
SUMMARY_RE = re.compile(
    r"^(?P<name>.+?): (?P<executed>\d+) tests executed "
    r"\((?P<todo>\d+) marked as todo, (?P<failures>\d+) failures?\), "
    r"(?P<skipped>\d+) skipped\.$"
)
COMPLETED_RE = re.compile(
    r"^Test (?P<test>.+) completed in (?P<seconds>[0-9.]+) seconds\.$"
)
CRASH_MARKERS = (
    "*** Fatal System Error",
    "unhandled exception",
    "Assertion failed",
)
TIMEOUT_MARKER = "Timeout while waiting for the test process"
# A Wine check line, for example "dde.c:1789: Test failed: ...". The test's
# summary is the last thing a normally exiting test process prints, so check
# output after the last summary means another process was still running.
CHECK_RE = re.compile(r"^[^\s()]+:\d+: ")

DETAIL_LINES = 20


def _has_crash_marker(text):
    """True when the text contains a marker the guest prints on a crash.

    The KDBG dump spells it "Unhandled exception", so compare without case.
    """
    lowered = text.lower()
    return any(marker.lower() in lowered for marker in CRASH_MARKERS)


PASSED = "passed"
FAILED = "failed"
ERROR = "error"

# XML 1.0 allows only tab, LF, CR and printable characters.
_XML_INVALID = re.compile(
    r"[^\u0009\u000a\u000d\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]"
)


def xml_safe(text):
    """Drop characters that XML 1.0 cannot represent."""
    if text is None:
        return ""
    return _XML_INVALID.sub("", text)


@dataclass
class TestResult:
    module: str
    test: str
    status: str = PASSED
    executed: int = 0
    failures: int = 0
    skipped: int = 0
    todo: int = 0
    seconds: float = None
    message: str = ""
    detail: str = ""
    attempts: int = 1

    @property
    def key(self):
        return (self.module, self.test)


@dataclass
class _Block:
    module: str
    test: str
    lines: list = field(default_factory=list)
    summary_seen: bool = False
    timeout_seen: bool = False
    after_summary: bool = False
    result: TestResult = None


def _blank_result(module, test):
    return TestResult(module=module, test=test)


def _finish_block(block, completed=False):
    """Turn a block that did not complete into an error TestResult.

    rosautotest prints "Test <name> completed in ..." after every test, so a
    block without it was cut short: the guest crashed or the test hung. A
    summary seen earlier in the block doesn't change that. It may come from
    a child process, or the crash may have happened after the summary.

    rosautotest also prints the completion line after it kills a test whose
    process stopped responding, and after the test process itself crashes.
    So a completion line is not proof of a complete test either: a timeout,
    or check output after the last summary, means the summary came from a
    child process and the parent never printed its own. The counts from the
    last summary are kept.
    """
    text = "\n".join(block.lines)
    detail = "\n".join(block.lines[-DETAIL_LINES:])

    if block.summary_seen:
        result = block.result
    else:
        result = _blank_result(block.module, block.test)

    result.status = ERROR
    result.detail = detail
    if block.timeout_seen:
        result.message = "timeout"
    elif _has_crash_marker(text):
        result.message = ("crash after summary" if block.summary_seen
                          else "crash")
    elif block.summary_seen:
        result.message = ("test continued after its summary" if completed
                          else "no completion line (crashed or hung)")
    else:
        result.message = "no result (crashed or hung)"
    return result


def parse_serial_log(text):
    """Parse serial output into a list of TestResult, one per module:test.

    Repeated runs of the same test (for example when a crashed module is
    retried without a journal) are collapsed into one entry; the last result
    wins and `attempts` records how many times the test was seen.
    """
    results = []
    block = None

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")

        running = RUNNING_RE.match(line)
        if running:
            if block is not None:
                result = _finish_block(block)
                results.append(result)
            block = _Block(running.group("module"), running.group("test"))
            continue

        if block is None:
            continue

        block.lines.append(line)
        if TIMEOUT_MARKER in line:
            block.timeout_seen = True

        summary = SUMMARY_RE.match(line)
        if summary and summary.group("name") == block.test:
            result = _blank_result(block.module, block.test)
            result.executed = int(summary.group("executed"))
            result.failures = int(summary.group("failures"))
            result.skipped = int(summary.group("skipped"))
            result.todo = int(summary.group("todo"))
            if result.failures:
                result.status = FAILED
                result.message = "%d failure%s" % (
                    result.failures,
                    "" if result.failures == 1 else "s",
                )
                result.detail = "\n".join(block.lines[-DETAIL_LINES:])
            block.summary_seen = True
            block.result = result
            block.after_summary = False
            continue

        if block.summary_seen and (
                CHECK_RE.match(line)
                or _has_crash_marker(line)):
            block.after_summary = True

        completed = COMPLETED_RE.match(line)
        if completed and completed.group("test") == block.test:
            seconds = float(completed.group("seconds"))
            if (block.timeout_seen or block.after_summary
                    or not block.summary_seen):
                result = _finish_block(block, completed=True)
                result.seconds = seconds
                results.append(result)
            else:
                block.result.seconds = seconds
                results.append(block.result)
            block = None

    if block is not None:
        results.append(_finish_block(block))

    # Collapse repeated attempts, keeping the last result in its original slot.
    deduped = []
    position = {}
    for result in results:
        if result.key in position:
            previous = deduped[position[result.key]]
            result.attempts = previous.attempts + 1
            if previous.status == ERROR and result.status != ERROR:
                # A test that crashed on one attempt is still of interest even
                # if a later attempt produced a summary.
                result.status = ERROR
                result.message = previous.message
                result.detail = previous.detail or result.detail
            else:
                result.detail = result.detail or previous.detail
            deduped[position[result.key]] = result
        else:
            position[result.key] = len(deduped)
            deduped.append(result)
    return deduped


def parse_serial_file(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return parse_serial_log(f.read())


def summarize(results):
    """Aggregate counts for a list of TestResult objects."""
    return {
        "tests": len(results),
        "executed": sum(r.executed for r in results),
        "failed_tests": sum(1 for r in results if r.failures),
        "failures": sum(r.failures for r in results),
        "skipped": sum(r.skipped for r in results),
        "todo": sum(r.todo for r in results),
        "errors": sum(1 for r in results if r.status == ERROR),
    }


def _group_by_module(results):
    modules = {}
    order = []
    for result in results:
        if result.module not in modules:
            modules[result.module] = []
            order.append(result.module)
        modules[result.module].append(result)
    return [(module, modules[module]) for module in order]


def _fmt_time(seconds):
    return "%.3f" % (seconds or 0.0)


def results_to_junit(results):
    """Build a JUnit <testsuites> Element from parsed TestResults.

    Standard JUnit attributes are `tests`, `failures` and `errors` (testcase
    counts). rosautotest's own counters are carried as `executed`, `failed`,
    `skipped` and `todo` on each testcase and aggregated on each testsuite.
    """
    suites = ET.Element("testsuites")
    totals = summarize(results)
    suites.set("tests", str(totals["tests"]))
    suites.set("failures", str(totals["failed_tests"]))
    suites.set("errors", str(totals["errors"]))
    suites.set("executed", str(totals["executed"]))
    suites.set("skipped", str(totals["skipped"]))
    suites.set("todo", str(totals["todo"]))
    suites.set("time", _fmt_time(sum(r.seconds or 0.0 for r in results)))

    for module, module_results in _group_by_module(results):
        counts = summarize(module_results)
        suite = ET.SubElement(suites, "testsuite", {
            "name": xml_safe(module),
            "tests": str(counts["tests"]),
            "failures": str(counts["failed_tests"]),
            "errors": str(counts["errors"]),
            "executed": str(counts["executed"]),
            "skipped": str(counts["skipped"]),
            "todo": str(counts["todo"]),
            "time": _fmt_time(sum(r.seconds or 0.0 for r in module_results)),
        })
        for result in module_results:
            case = ET.SubElement(suite, "testcase", {
                "name": xml_safe(result.test),
                "classname": xml_safe(module),
                "time": _fmt_time(result.seconds),
                "executed": str(result.executed),
                "failures": str(result.failures),
                "skipped": str(result.skipped),
                "todo": str(result.todo),
            })
            if result.status == ERROR:
                error = ET.SubElement(case, "error", {
                    "message": xml_safe(result.message) or "error",
                })
                error.text = xml_safe(result.detail)
            elif result.failures:
                failure = ET.SubElement(case, "failure", {
                    "message": xml_safe(result.message),
                })
                failure.text = xml_safe(result.detail)
    return suites


def write_junit(results, out_path=None):
    tree = ET.ElementTree(results_to_junit(results))
    if hasattr(ET, "indent"):
        ET.indent(tree, space="  ")
    if out_path is None:
        tree.write(sys.stdout.buffer, encoding="utf-8", xml_declaration=True)
        sys.stdout.write("\n")
    else:
        tree.write(out_path, encoding="utf-8", xml_declaration=True)
    return out_path


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Convert rosautotest serial output into JUnit XML."
    )
    parser.add_argument("serial_log", help="Serial log captured from the VM")
    parser.add_argument(
        "--out",
        default=None,
        help="Output XML file (default: write to stdout)",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    results = parse_serial_file(args.serial_log)
    if not results:
        print("no tests found in the serial log", file=sys.stderr)
        return 1
    write_junit(results, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
