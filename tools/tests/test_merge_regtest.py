#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/merge-regtest.py
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tools/tests (from the root)."""

import importlib.util
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

SCRIPT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "testing",
    "merge-regtest.py",
)


def load_merge():
    spec = importlib.util.spec_from_file_location("merge_regtest", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


merge_tool = load_merge()


def write_junit(path, module, cases, failures=0, errors=0, seconds=1.0):
    suites = ET.Element("testsuites", {
        "tests": str(len(cases)),
        "failures": str(failures),
        "errors": str(errors),
        "executed": str(len(cases) * 10),
        "skipped": "0",
        "todo": "0",
        "time": "%.3f" % seconds,
    })
    suite = ET.SubElement(suites, "testsuite", {
        "name": module,
        "tests": str(len(cases)),
        "failures": str(failures),
        "errors": str(errors),
        "executed": str(len(cases) * 10),
        "skipped": "0",
        "todo": "0",
        "time": "%.3f" % seconds,
    })
    for name in cases:
        ET.SubElement(suite, "testcase", {
            "name": name, "classname": module,
            "time": "%.3f" % (seconds / len(cases)),
            "executed": "10", "failures": "0", "skipped": "0", "todo": "0",
        })
    tree = ET.ElementTree(suites)
    tree.write(path, encoding="utf-8", xml_declaration=True)


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def make_input(self, name, modules, passed=True, reason="checkpoint",
                   setup_error=None):
        directory = os.path.join(self.tmp.name, name)
        os.makedirs(directory)
        total = 0
        for module, cases in modules.items():
            write_junit(os.path.join(directory, "junit.xml"), module, cases)
            total += len(cases)
        if setup_error is not None:
            root = ET.parse(os.path.join(directory, "junit.xml")).getroot() \
                if os.path.exists(os.path.join(directory, "junit.xml")) \
                else ET.Element("testsuites")
            suite = ET.SubElement(root, "testsuite", {"name": "setup"})
            case = ET.SubElement(suite, "testcase",
                                 {"name": "shard-0", "classname": "setup"})
            ET.SubElement(case, "error", {"message": setup_error})
            ET.indent(root)
            ET.ElementTree(root).write(
                os.path.join(directory, "junit.xml"), encoding="utf-8",
                xml_declaration=True)
        result = {
            "pass": passed,
            "reason": reason,
            "seconds": 10.0,
            "phases": {"tests": 9.0},
            "totals": {"tests": total},
        }
        with open(os.path.join(directory, "result.json"), "w",
                  encoding="utf-8") as f:
            json.dump(result, f)
        return directory

    def test_merges_suites_and_totals(self):
        first = self.make_input("a", {"kernel32": ["a", "b"]})
        second = self.make_input("b", {"ntdll": ["c"]})
        result, root = merge_tool.merge([first, second])
        self.assertTrue(result["pass"])
        self.assertEqual(result["reason"], "checkpoint")
        self.assertEqual(int(root.get("tests")), 3)
        self.assertEqual(len(root.findall("testsuite")), 2)
        self.assertEqual(result["seconds"], 20.0)
        self.assertEqual(result["phases"]["tests"], 18.0)

    def test_failing_input_fails_the_merge(self):
        first = self.make_input("a", {"kernel32": ["a"]})
        second = self.make_input("b", {"ntdll": ["b"]}, passed=False,
                                 reason="setup_timeout")
        result, _ = merge_tool.merge([first, second])
        self.assertFalse(result["pass"])
        self.assertEqual(result["reason"], "setup_timeout")

    def test_duplicate_cases_fail(self):
        first = self.make_input("a", {"kernel32": ["a"]})
        second = self.make_input("b", {"kernel32": ["a"]})
        result, _ = merge_tool.merge([first, second])
        self.assertFalse(result["pass"])
        self.assertEqual(result["reason"], "duplicate_test_cases")
        self.assertEqual(result["duplicate_test_cases"], ["kernel32:a"])

    def test_missing_expected_module_fails(self):
        first = self.make_input("a", {"kernel32": ["a"]})
        result, _ = merge_tool.merge([first], ["kernel32", "ntdll"])
        self.assertFalse(result["pass"])
        self.assertEqual(result["reason"], "missing_modules")
        self.assertEqual(result["missing_modules"], ["ntdll"])

    def test_expected_modules_all_present(self):
        first = self.make_input("a", {"kernel32": ["a"]})
        result, _ = merge_tool.merge([first], ["kernel32"])
        self.assertTrue(result["pass"])

    def test_only_installed_modules_are_required(self):
        # A module listed in the durations JSON but not installed (for
        # example one that newer commits removed) must not fail the merge.
        first = self.make_input("a", {"kernel32": ["a"]})
        result, _ = merge_tool.merge(
            [first], ["kernel32", "removed_module"], {"kernel32"})
        self.assertTrue(result["pass"])
        self.assertEqual(result["missing_modules"], [])

    def test_no_inputs_fails(self):
        result, root = merge_tool.merge([])
        self.assertFalse(result["pass"])
        self.assertEqual(result["reason"], "no_results")
        self.assertEqual(int(root.get("tests") or 0), 0)

    def test_missing_result_json_is_an_error(self):
        with self.assertRaises(ValueError):
            merge_tool.merge([os.path.join(self.tmp.name, "nope")])


class ExcludedModulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def make_input(self, name, modules):
        directory = os.path.join(self.tmp.name, name)
        os.makedirs(directory)
        for module, cases in modules.items():
            write_junit(os.path.join(directory, "junit.xml"), module, cases)
        with open(os.path.join(directory, "result.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"pass": True, "reason": "checkpoint"}, f)
        return directory

    def test_module_with_excluded_cases_is_not_required(self):
        first = self.make_input("a", {"kernel32": ["a"]})
        result, _ = merge_tool.merge(
            [first], ["kernel32", "ntdll"], None, ["ntdll:file"])
        self.assertTrue(result["pass"])
        self.assertEqual(result["missing_modules"], [])

    def test_module_without_excluded_cases_is_still_required(self):
        first = self.make_input("a", {"kernel32": ["a"]})
        result, _ = merge_tool.merge(
            [first], ["kernel32", "ntdll", "user32"], None, ["ntdll:file"])
        self.assertFalse(result["pass"])
        self.assertEqual(result["missing_modules"], ["user32"])

    def test_module_with_gating_cases_is_required_despite_listed_cases(self):
        # kernel32 has listed cases in the exclude list but still has cases
        # to run; if it produced nothing, the run must fail.
        first = self.make_input("a", {"ntdll": ["a"]})
        result, _ = merge_tool.merge(
            [first], {"kernel32": 5, "ntdll": 3, "npfs": 0}, None,
            ["kernel32:Version", "npfs:npfs"])
        self.assertFalse(result["pass"])
        self.assertEqual(result["missing_modules"], ["kernel32"])

    def test_module_without_gating_cases_is_not_required(self):
        first = self.make_input("a", {"ntdll": ["a"]})
        result, _ = merge_tool.merge(
            [first], {"ntdll": 3, "npfs": 0}, None, ["npfs:npfs"])
        self.assertTrue(result["pass"])
        self.assertEqual(result["missing_modules"], [])

    def test_normal_mode_still_requires_every_expected_module(self):
        first = self.make_input("a", {"kernel32": ["a"]})
        result, _ = merge_tool.merge([first], ["kernel32", "ntdll"])
        self.assertEqual(result["missing_modules"], ["ntdll"])


class ExpectedModulesTest(unittest.TestCase):
    def test_reads_module_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "module-durations.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"modules": {"kernel32": {"seconds": 400},
                                       "ntdll": 180}}, f)
            self.assertEqual(merge_tool.load_expected_modules(path),
                             {"kernel32": None, "ntdll": None})

    def test_reads_gating_case_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "module-durations.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"modules": {
                    "kernel32": {"seconds": 400, "gating_cases": 12},
                    "npfs": {"seconds": 3, "gating_cases": 0}}}, f)
            self.assertEqual(merge_tool.load_expected_modules(path),
                             {"kernel32": 12, "npfs": 0})


if __name__ == "__main__":
    unittest.main()
