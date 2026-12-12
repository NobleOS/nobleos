#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/compare-regtest.py
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tools/tests (from the root)."""

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

SCRIPT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "testing",
    "compare-regtest.py",
)


def load_compare():
    spec = importlib.util.spec_from_file_location("compare_regtest", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare_tool = load_compare()

KNOWN = """\
# reason: bugchecks the kernel
ntdll:exception
kernel32:JobObject

# reason (core): desktop-only
desktop:only

# reason: another reason
user32:dialog
"""


def write_junit(path, cases, suite="suite"):
    """Write a merged-style JUnit file.

    `cases` maps module:test to a dict with any of executed, failures,
    skipped, todo, error and error_message.
    """
    root = ET.Element("testsuites")
    test_suite = ET.SubElement(root, "testsuite", {"name": suite})
    for key, values in cases.items():
        module, test = key.split(":", 1)
        case = ET.SubElement(test_suite, "testcase", {
            "classname": module,
            "name": test,
            "executed": str(values.get("executed", 0)),
            "failures": str(values.get("failures", 0)),
            "skipped": str(values.get("skipped", 0)),
            "todo": str(values.get("todo", 0)),
        })
        if values.get("error"):
            ET.SubElement(case, "error", {
                "message": values.get("error_message", "crash"),
            })
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


class CompareTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.baseline = os.path.join(self.tmp.name, "baseline.xml")
        self.current = os.path.join(self.tmp.name, "current.xml")
        self.known = os.path.join(self.tmp.name, "known-failures.txt")
        with open(self.known, "w", encoding="utf-8") as f:
            f.write(KNOWN)

    def write_cases(self, baseline, current):
        write_junit(self.baseline, baseline)
        write_junit(self.current, current)

    def run_tool(self, *extra):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(stderr):
            status = compare_tool.main([
                self.baseline, self.current,
                "--known-failures", self.known,
            ] + list(extra))
        return status, stdout.getvalue(), stderr.getvalue()

    def run_compare(self, baseline, current, **kwargs):
        self.write_cases(baseline, current)
        return compare_tool.compare(
            compare_tool.parse_junit(self.baseline),
            compare_tool.parse_junit(self.current),
            compare_tool.check_known_failures.parse_known_failures(KNOWN),
            **kwargs)

    def test_no_change_reports_nothing(self):
        cases = {"ntdll:exception": {"executed": 300, "failures": 5}}
        self.assertEqual(self.run_compare(cases, cases), [])

    def test_failure_rise_above_minimum_threshold(self):
        findings = self.run_compare(
            {"ntdll:exception": {"failures": 0}},
            {"ntdll:exception": {"failures": 3}})
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rules"], [compare_tool.RULE_FAILURES])
        self.assertEqual(findings[0]["details"]["failures_delta"], 3)

    def test_failure_rise_at_minimum_threshold_is_ignored(self):
        findings = self.run_compare(
            {"ntdll:exception": {"failures": 0}},
            {"ntdll:exception": {"failures": 2}})
        self.assertEqual(findings, [])

    def test_failure_rise_uses_percentage_when_larger(self):
        findings = self.run_compare(
            {"ntdll:exception": {"failures": 100}},
            {"ntdll:exception": {"failures": 110}})
        self.assertEqual(findings, [])
        findings = self.run_compare(
            {"ntdll:exception": {"failures": 100}},
            {"ntdll:exception": {"failures": 111}})
        self.assertEqual(findings[0]["rules"], [compare_tool.RULE_FAILURES])
        self.assertEqual(findings[0]["details"]["failures_threshold"], 10.0)

    def test_failure_rise_custom_thresholds(self):
        findings = self.run_compare(
            {"ntdll:exception": {"failures": 10}},
            {"ntdll:exception": {"failures": 15}},
            failure_percent=50.0, failure_min=0)
        self.assertEqual(findings, [])
        findings = self.run_compare(
            {"ntdll:exception": {"failures": 10}},
            {"ntdll:exception": {"failures": 16}},
            failure_percent=50.0, failure_min=0)
        self.assertEqual(findings[0]["rules"], [compare_tool.RULE_FAILURES])

    def test_new_error_reported(self):
        findings = self.run_compare(
            {"ntdll:exception": {"executed": 10, "failures": 1}},
            {"ntdll:exception": {"executed": 10, "failures": 1,
                                 "error": True,
                                 "error_message": "crash"}})
        self.assertEqual(findings[0]["rules"], [compare_tool.RULE_NEW_ERROR])
        self.assertEqual(findings[0]["details"]["new_error_message"], "crash")

    def test_existing_error_is_not_new(self):
        cases = {"ntdll:exception": {"error": True}}
        self.assertEqual(self.run_compare(cases, cases), [])

    def test_executed_drop_above_threshold(self):
        findings = self.run_compare(
            {"ntdll:exception": {"executed": 100}},
            {"ntdll:exception": {"executed": 79}})
        self.assertEqual(findings[0]["rules"], [compare_tool.RULE_EXECUTED])
        self.assertEqual(findings[0]["details"]["executed_delta"], -21)

    def test_executed_drop_at_threshold_is_ignored(self):
        findings = self.run_compare(
            {"ntdll:exception": {"executed": 100}},
            {"ntdll:exception": {"executed": 80}})
        self.assertEqual(findings, [])

    def test_executed_increase_is_ignored(self):
        findings = self.run_compare(
            {"ntdll:exception": {"executed": 100}},
            {"ntdll:exception": {"executed": 200}})
        self.assertEqual(findings, [])

    def test_missing_listed_test_reported(self):
        findings = self.run_compare(
            {"ntdll:exception": {"executed": 10},
             "kernel32:JobObject": {"executed": 5}},
            {"ntdll:exception": {"executed": 10}})
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["test"], "kernel32:JobObject")
        self.assertEqual(findings[0]["rules"], [compare_tool.RULE_MISSING])
        self.assertIsNone(findings[0]["current"])

    def test_added_test_is_not_a_regression(self):
        findings = self.run_compare(
            {"ntdll:exception": {"executed": 10}},
            {"ntdll:exception": {"executed": 10},
             "kernel32:JobObject": {"executed": 5}})
        self.assertEqual(findings, [])

    def test_unlisted_test_ignored_by_default(self):
        findings = self.run_compare(
            {"other:test": {"failures": 0}},
            {"other:test": {"failures": 50}})
        self.assertEqual(findings, [])

    def test_all_reports_unlisted_test(self):
        findings = self.run_compare(
            {"other:test": {"failures": 0}},
            {"other:test": {"failures": 50}},
            include_all=True)
        self.assertEqual(len(findings), 1)
        self.assertFalse(findings[0]["listed"])
        self.assertEqual(findings[0]["rules"], [compare_tool.RULE_FAILURES])

    def test_multiple_rules_on_one_test(self):
        findings = self.run_compare(
            {"ntdll:exception": {"executed": 300, "failures": 1}},
            {"ntdll:exception": {"executed": 20, "failures": 50,
                                 "error": True}})
        self.assertEqual(findings[0]["rules"],
                         [compare_tool.RULE_FAILURES,
                          compare_tool.RULE_NEW_ERROR,
                          compare_tool.RULE_EXECUTED])

    def test_core_scoping_of_known_failures(self):
        self.write_cases(
            {"desktop:only": {"failures": 0}},
            {"desktop:only": {"failures": 50}})
        status, stdout, _ = self.run_tool("--profile", "desktop")
        self.assertEqual(status, 0)
        self.assertIn("No regressions found", stdout)
        status, stdout, _ = self.run_tool("--profile", "core")
        self.assertEqual(status, 1)
        self.assertIn("desktop:only", stdout)

    def test_exit_codes(self):
        cases = {"ntdll:exception": {"executed": 10, "failures": 1}}
        self.write_cases(cases, cases)
        self.assertEqual(self.run_tool()[0], 0)

        self.write_cases(
            {"ntdll:exception": {"executed": 10, "failures": 1}},
            {"ntdll:exception": {"executed": 10, "failures": 100}})
        self.assertEqual(self.run_tool()[0], 1)

        os.unlink(self.baseline)
        self.assertEqual(self.run_tool()[0], 2)

    def test_malformed_input_is_usage_error(self):
        with open(self.baseline, "w", encoding="utf-8") as f:
            f.write("<not xml")
        with open(self.current, "w", encoding="utf-8") as f:
            f.write("<testsuites/>")
        self.assertEqual(self.run_tool()[0], 2)

        self.write_cases({}, {})
        with open(self.known, "w", encoding="utf-8") as f:
            f.write("ntdll:exception\n")
        self.assertEqual(self.run_tool()[0], 2)

    def test_negative_threshold_is_usage_error(self):
        self.write_cases({}, {})
        self.assertEqual(self.run_tool("--failure-min", "-1")[0], 2)

    def test_duplicate_testcase_is_usage_error(self):
        root = ET.Element("testsuites")
        suite = ET.SubElement(root, "testsuite", {"name": "all"})
        for _ in range(2):
            ET.SubElement(suite, "testcase", {
                "classname": "ntdll", "name": "exception",
                "executed": "1", "failures": "0",
            })
        ET.ElementTree(root).write(self.baseline, encoding="utf-8")
        ET.ElementTree(root).write(self.current, encoding="utf-8")
        self.assertEqual(self.run_tool()[0], 2)

    def test_markdown_output_lists_findings(self):
        self.write_cases(
            {"ntdll:exception": {"executed": 300, "failures": 1}},
            {"ntdll:exception": {"executed": 20, "failures": 50}})
        status, stdout, stderr = self.run_tool()
        self.assertEqual(status, 1)
        self.assertIn("## Regression test comparison", stdout)
        self.assertIn("| `ntdll:exception` | More failures |", stdout)
        self.assertIn("| `ntdll:exception` | Fewer executed checks |", stdout)
        self.assertIn("regressed", stderr)

    def test_json_output(self):
        self.write_cases(
            {"ntdll:exception": {"executed": 300, "failures": 1}},
            {"ntdll:exception": {"executed": 20, "failures": 50}})
        status, stdout, _ = self.run_tool("--json")
        self.assertEqual(status, 1)
        report = json.loads(stdout)
        self.assertEqual(report["baseline"], self.baseline)
        self.assertEqual(report["current"], self.current)
        self.assertFalse(report["all"])
        self.assertEqual(report["compared"], 1)
        self.assertEqual(len(report["findings"]), 1)
        finding = report["findings"][0]
        self.assertEqual(finding["test"], "ntdll:exception")
        self.assertTrue(finding["listed"])
        self.assertEqual(finding["baseline"]["failures"], 1)
        self.assertEqual(finding["current"]["failures"], 50)
        self.assertIn(compare_tool.RULE_FAILURES, finding["rules"])
        self.assertIn(compare_tool.RULE_EXECUTED, finding["rules"])

    def test_summary_file(self):
        summary = os.path.join(self.tmp.name, "summary.md")
        self.write_cases(
            {"ntdll:exception": {"executed": 10, "failures": 1}},
            {"ntdll:exception": {"executed": 10, "failures": 50}})
        self.run_tool("--summary", summary)
        with open(summary, "r", encoding="utf-8") as f:
            self.assertIn("ntdll:exception", f.read())


if __name__ == "__main__":
    unittest.main()
