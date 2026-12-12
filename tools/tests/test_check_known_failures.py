#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/check-known-failures.py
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
    "check-known-failures.py",
)


def load_gate():
    spec = importlib.util.spec_from_file_location("check_known_failures", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = load_gate()

KNOWN = """\
# a comment with no reason
# reason: bugchecks the kernel
kernel32:JobObject
ntdll:file

# reason: fails for another reason
user32:dialog
"""


def write_junit(path, cases):
    """Write a minimal JUnit file; cases is a list of (module, test, status).

    status is "passed", "failed", "error" or "failure-attribute".
    """
    suites = ET.Element("testsuites")
    suite = ET.SubElement(suites, "testsuite", {"name": "all"})
    for module, test, status in cases:
        case = ET.SubElement(suite, "testcase", {
            "classname": module, "name": test,
            "failures": "0",
        })
        if status == "failed":
            ET.SubElement(case, "failure", {"message": "1 failure"})
            case.set("failures", "1")
        elif status == "failure-attribute":
            case.set("failures", "3")
        elif status == "error":
            ET.SubElement(case, "error", {"message": "crash"})
    ET.ElementTree(suites).write(path, encoding="utf-8", xml_declaration=True)


def write_result(path, passed=True, reason="checkpoint"):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"pass": passed, "reason": reason}, f)


class ParseKnownFailuresTest(unittest.TestCase):
    def test_reasons_apply_to_following_entries(self):
        known = gate.parse_known_failures(KNOWN)
        self.assertEqual(known, {
            "kernel32:JobObject": "bugchecks the kernel",
            "ntdll:file": "bugchecks the kernel",
            "user32:dialog": "fails for another reason",
        })

    def test_entry_without_reason_is_rejected(self):
        with self.assertRaises(gate.KnownFailuresError):
            gate.parse_known_failures("kernel32:JobObject\n")

    def test_duplicate_is_rejected(self):
        text = "# reason: r\nkernel32:file\nkernel32:file\n"
        with self.assertRaises(gate.KnownFailuresError):
            gate.parse_known_failures(text)

    def test_malformed_entry_is_rejected(self):
        with self.assertRaises(gate.KnownFailuresError):
            gate.parse_known_failures("# reason: r\nkernel32\n")

    def test_empty_reason_is_rejected(self):
        with self.assertRaises(gate.KnownFailuresError):
            gate.parse_known_failures("# reason:\nkernel32:file\n")


class EvaluateTest(unittest.TestCase):
    def setUp(self):
        self.known = gate.parse_known_failures(KNOWN)

    def evaluate(self, cases, passed=True, reason="checkpoint"):
        return gate.evaluate(cases, self.known,
                             {"pass": passed, "reason": reason})

    def test_listed_failures_pass_the_gate(self):
        report = self.evaluate({
            "kernel32:JobObject": True,
            "ntdll:file": True,
            "user32:dialog": True,
            "kernel32:actctx": False,
        })
        self.assertTrue(report["passed"])
        self.assertEqual(report["new_failures"], [])
        self.assertEqual(report["newly_passing"], [])

    def test_unlisted_failure_fails_the_gate(self):
        report = self.evaluate({
            "kernel32:JobObject": True,
            "ntdll:file": True,
            "user32:dialog": True,
            "kernel32:actctx": True,
        })
        self.assertFalse(report["passed"])
        self.assertEqual(report["new_failures"], ["kernel32:actctx"])

    def test_listed_test_that_passes_is_reported(self):
        report = self.evaluate({
            "kernel32:JobObject": True,
            "ntdll:file": False,
            "user32:dialog": True,
        })
        self.assertTrue(report["passed"])
        self.assertEqual(report["newly_passing"], ["ntdll:file"])

    def test_run_without_checkpoint_fails_the_gate(self):
        report = self.evaluate(
            {"kernel32:JobObject": True, "ntdll:file": True,
             "user32:dialog": True},
            passed=False, reason="too_many_restarts")
        self.assertFalse(report["passed"])
        self.assertFalse(report["reached_checkpoint"])
        self.assertEqual(report["run_reason"], "too_many_restarts")

    def test_module_without_results_fails_the_gate(self):
        report = self.evaluate({
            "kernel32:JobObject": True,
            "user32:dialog": True,
        })
        self.assertFalse(report["passed"])
        self.assertEqual(report["missing_modules"], ["ntdll"])

    def test_error_counts_as_failure(self):
        report = self.evaluate({
            "kernel32:JobObject": True,
            "ntdll:file": True,
            "user32:dialog": True,
            "ntdll:crash": True,
        })
        self.assertFalse(report["passed"])
        self.assertEqual(report["new_failures"], ["ntdll:crash"])


class ExcludeListTest(unittest.TestCase):
    def test_blank_lines_comments_and_duplicates(self):
        text = ("# the exclude list\n"
                "kernel32:JobObject\n"
                "\n"
                "  kernel32:JobObject  \n"
                "ntdll:file\n")
        self.assertEqual(gate.parse_excluded(text),
                         ["kernel32:JobObject", "ntdll:file"])

    def test_malformed_entry_is_rejected(self):
        with self.assertRaises(gate.KnownFailuresError):
            gate.parse_excluded("# exclude\nkernel32\n")

    def test_load_excluded_reads_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "exclude.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("kernel32:JobObject\n")
            self.assertEqual(gate.load_excluded(path), ["kernel32:JobObject"])


class GatingModeTest(unittest.TestCase):
    """--excluded disables the checks that assume every listed test ran."""

    def setUp(self):
        self.known = gate.parse_known_failures(KNOWN)
        self.all_listed = list(self.known)

    def evaluate(self, cases, excluded, passed=True):
        return gate.evaluate(cases, self.known,
                             {"pass": passed, "reason": "checkpoint"},
                             excluded=excluded)

    def test_excluded_entries_are_not_listed_missing(self):
        report = self.evaluate({"kernel32:actctx": False}, self.all_listed)
        self.assertTrue(report["passed"])
        self.assertEqual(report["listed_missing"], [])

    def test_fully_excluded_module_is_not_missing(self):
        # kernel32 has a result, so only ntdll and user32 rely on the
        # allowance: every listed case of both was excluded.
        report = self.evaluate({"kernel32:JobObject": True}, self.all_listed)
        self.assertTrue(report["passed"])
        self.assertEqual(report["missing_modules"], [])

    def test_partially_excluded_module_is_still_missing(self):
        # ntdll:file was not excluded, so ntdll must still produce results.
        excluded = [key for key in self.all_listed if key != "ntdll:file"]
        report = self.evaluate({"kernel32:JobObject": True}, excluded)
        self.assertFalse(report["passed"])
        self.assertEqual(report["missing_modules"], ["ntdll"])

    def test_excluded_listed_test_that_did_not_run_is_not_reported(self):
        # The run left ntdll:file out (as rosautotest will), so it has no
        # result; the gate must not call that a listed test with no results.
        report = self.evaluate({
            "kernel32:actctx": False,
            "user32:other": False,
        }, self.all_listed)
        self.assertTrue(report["passed"])
        self.assertEqual(report["listed_missing"], [])

    def test_newly_passing_is_left_out(self):
        report = self.evaluate({"kernel32:JobObject": False},
                               self.all_listed)
        self.assertEqual(report["newly_passing"], [])
        self.assertTrue(report["gating"])
        summary = gate.render_summary(report)
        self.assertNotIn("Newly passing", summary)

    def test_normal_mode_keeps_the_newly_passing_list(self):
        report = gate.evaluate(
            {"kernel32:JobObject": False}, self.known,
            {"pass": True, "reason": "checkpoint"})
        self.assertEqual(report["newly_passing"], ["kernel32:JobObject"])
        self.assertFalse(report["gating"])
        self.assertIn("Newly passing", gate.render_summary(report))


class ParseJunitTest(unittest.TestCase):
    def test_failure_and_error_children_are_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "junit.xml")
            write_junit(path, [
                ("kernel32", "ok", "passed"),
                ("kernel32", "bad", "failed"),
                ("kernel32", "crash", "error"),
                ("kernel32", "attr", "failure-attribute"),
            ])
            cases = gate.parse_junit(path)
        self.assertEqual(cases, {
            "kernel32:ok": False,
            "kernel32:bad": True,
            "kernel32:crash": True,
            "kernel32:attr": True,
        })

    def test_repeated_test_case_is_a_failure_if_any_attempt_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "junit.xml")
            suites = ET.Element("testsuites")
            suite = ET.SubElement(suites, "testsuite", {"name": "ntdll"})
            for tag in ("error", None):
                case = ET.SubElement(
                    suite, "testcase",
                    {"classname": "ntdll", "name": "unwind", "failures": "0"})
                if tag:
                    ET.SubElement(case, tag, {"message": tag})
            ET.ElementTree(suites).write(path, encoding="utf-8")
            cases = gate.parse_junit(path)
        self.assertEqual(cases, {"ntdll:unwind": True})


class SummaryAndMainTest(unittest.TestCase):
    def make_files(self, tmp, cases, passed=True, reason="checkpoint",
                   known=KNOWN):
        junit_path = os.path.join(tmp, "junit.xml")
        result_path = os.path.join(tmp, "result.json")
        known_path = os.path.join(tmp, "known-failures.txt")
        summary_path = os.path.join(tmp, "summary.md")
        write_junit(junit_path, cases)
        write_result(result_path, passed, reason)
        with open(known_path, "w", encoding="utf-8") as f:
            f.write(known)
        return junit_path, result_path, known_path, summary_path

    def run_gate(self, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(stderr):
            code = gate.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_passing_run_exits_zero_and_writes_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self.make_files(tmp, [
                ("kernel32", "JobObject", "failed"),
                ("ntdll", "file", "error"),
                ("user32", "dialog", "passed"),
            ])
            code, _, stderr = self.run_gate(
                paths[0], "--known-failures", paths[2],
                "--result", paths[1], "--summary", paths[3])
            with open(paths[3], encoding="utf-8") as f:
                summary = f.read()
        self.assertEqual(code, 0)
        self.assertIn("now passes: user32:dialog", stderr)
        self.assertIn("**pass**", summary)
        self.assertIn("Test cases: 3", summary)
        self.assertIn("user32:dialog", summary)

    def test_new_failure_exits_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self.make_files(tmp, [
                ("kernel32", "JobObject", "failed"),
                ("ntdll", "file", "failed"),
                ("user32", "dialog", "failed"),
                ("kernel32", "actctx", "failed"),
            ])
            code, _, stderr = self.run_gate(
                paths[0], "--known-failures", paths[2],
                "--result", paths[1], "--summary", paths[3])
        self.assertEqual(code, 1)
        self.assertIn("unlisted failing test: kernel32:actctx", stderr)

    def test_missing_checkpoint_exits_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self.make_files(tmp, [
                ("kernel32", "JobObject", "failed"),
                ("ntdll", "file", "failed"),
                ("user32", "dialog", "failed"),
            ], passed=False, reason="timeout")
            code, _, stderr = self.run_gate(
                paths[0], "--known-failures", paths[2],
                "--result", paths[1], "--summary", paths[3])
        self.assertEqual(code, 1)
        self.assertIn("did not reach its checkpoint", stderr)

    def test_malformed_known_failures_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self.make_files(
                tmp, [("kernel32", "JobObject", "passed")],
                known="kernel32:JobObject\n")
            code, _, stderr = self.run_gate(
                paths[0], "--known-failures", paths[2],
                "--result", paths[1], "--summary", paths[3])
        self.assertEqual(code, 2)
        self.assertIn("has no reason", stderr)

    def test_setup_failure_without_junit_is_a_checkpoint_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self.make_files(
                tmp, [], passed=False, reason="setup_timeout")
            os.remove(paths[0])
            code, _, stderr = self.run_gate(
                paths[0], "--known-failures", paths[2],
                "--result", paths[1], "--summary", paths[3])
            with open(paths[3], encoding="utf-8") as f:
                summary = f.read()
        self.assertEqual(code, 1)
        self.assertIn("did not reach its checkpoint", stderr)
        self.assertIn("setup_timeout", summary)
        self.assertNotIn("Modules with no results", summary)

    def test_checkpoint_without_junit_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self.make_files(tmp, [], passed=True)
            os.remove(paths[0])
            code, _, stderr = self.run_gate(
                paths[0], "--known-failures", paths[2],
                "--result", paths[1], "--summary", paths[3])
        self.assertEqual(code, 2)
        self.assertIn("cannot read JUnit XML", stderr)

    def test_gating_mode_with_excluded_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self.make_files(tmp, [
                ("kernel32", "actctx", "passed"),
                ("ntdll", "file", "failed"),
                ("user32", "other", "passed"),
            ])
            excluded_path = os.path.join(tmp, "exclude.txt")
            with open(excluded_path, "w", encoding="utf-8") as f:
                f.write("kernel32:JobObject\nntdll:file\nuser32:dialog\n")
            code, _, stderr = self.run_gate(
                paths[0], "--known-failures", paths[2],
                "--result", paths[1], "--summary", paths[3],
                "--excluded", excluded_path)
            with open(paths[3], encoding="utf-8") as f:
                summary = f.read()
        self.assertEqual(code, 0)
        self.assertNotIn("now passes", stderr)
        self.assertNotIn("Newly passing", summary)
        self.assertIn("Excluded test cases: 3", summary)
        self.assertIn("**pass**", summary)

    def test_missing_module_exits_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self.make_files(tmp, [
                ("kernel32", "JobObject", "failed"),
                ("user32", "dialog", "failed"),
            ])
            code, _, stderr = self.run_gate(
                paths[0], "--known-failures", paths[2],
                "--result", paths[1], "--summary", paths[3])
        self.assertEqual(code, 1)
        self.assertIn("no results for module: ntdll", stderr)


if __name__ == "__main__":
    unittest.main()


class AbsentSuiteProfileTest(unittest.TestCase):
    KNOWN_WITH_ABSENT = KNOWN + "\n# absent-on-core: advpack\n"

    def test_absent_directive_is_parsed(self):
        self.assertEqual(
            gate.parse_absent_modules(self.KNOWN_WITH_ABSENT), {"advpack"})

    def test_absent_module_is_not_reported_missing(self):
        known = gate.parse_known_failures(self.KNOWN_WITH_ABSENT)
        known["advpack:DelNode"] = "fails on the inherited ReactOS code"
        report = gate.evaluate(
            {"kernel32:JobObject": True, "ntdll:file": True,
             "user32:dialog": True},
            known, {"pass": True, "reason": "checkpoint"},
            absent_modules=gate.parse_absent_modules(self.KNOWN_WITH_ABSENT))
        self.assertTrue(report["passed"])
        self.assertEqual(report["missing_modules"], [])
        self.assertEqual(report["listed_missing"], [])

    def test_unlisted_absent_module_still_fails(self):
        report = gate.evaluate(
            {"kernel32:JobObject": True, "user32:dialog": True},
            gate.parse_known_failures(KNOWN),
            {"pass": True, "reason": "checkpoint"})
        self.assertFalse(report["passed"])
        self.assertEqual(report["missing_modules"], ["ntdll"])

    def test_desktop_profile_keeps_the_absent_module_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            junit_path = os.path.join(tmp, "junit.xml")
            result_path = os.path.join(tmp, "result.json")
            known_path = os.path.join(tmp, "known-failures.txt")
            write_junit(junit_path, [("kernel32", "JobObject", "passed")])
            write_result(result_path)
            with open(known_path, "w", encoding="utf-8") as f:
                f.write(self.KNOWN_WITH_ABSENT + "advpack:DelNode\n")
            stderr = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(stderr):
                code = gate.main([
                    junit_path, "--known-failures", known_path,
                    "--result", result_path, "--profile", "desktop"])
        self.assertEqual(code, 1)
        self.assertIn("no results for module: advpack", stderr.getvalue())


class CoreOnlyReasonTest(unittest.TestCase):
    TEXT = ("# reason: fails everywhere\nkernel32:file\n"
            "# reason (core): needs the print spooler\nwinspool:OpenPrinter\n"
            "# reason: fails again everywhere\nuser32:dialog\n")

    def test_core_only_entries_are_known_in_core_runs(self):
        known = gate.parse_known_failures(self.TEXT, "core")
        self.assertEqual(known["winspool:OpenPrinter"],
                         "needs the print spooler")
        self.assertIn("user32:dialog", known)

    def test_core_only_entries_are_unknown_in_desktop_runs(self):
        known = gate.parse_known_failures(self.TEXT, "desktop")
        self.assertNotIn("winspool:OpenPrinter", known)
        self.assertEqual(set(known), {"kernel32:file", "user32:dialog"})

    def test_without_a_profile_every_entry_is_kept(self):
        self.assertIn("winspool:OpenPrinter",
                      gate.parse_known_failures(self.TEXT))

    def test_duplicate_across_scopes_is_rejected(self):
        text = self.TEXT + "winspool:OpenPrinter\n"
        for profile in (None, "core", "desktop"):
            with self.assertRaises(gate.KnownFailuresError):
                gate.parse_known_failures(text, profile)


class FirmwareOnlyReasonTest(unittest.TestCase):
    TEXT = ("# reason: fails on both firmwares\nkernel32:file\n"
            "# reason (uefi): UEFI-only failure\nntdll:uefi_only\n"
            "# reason (bios): BIOS-only failure\nntdll:bios_only\n"
            "# reason (core, uefi): core and UEFI\nuser32:both\n"
            "# reason (desktop, bios): desktop and BIOS\nuser32:other\n")

    def test_uefi_entries_are_known_in_uefi_runs(self):
        known = gate.parse_known_failures(self.TEXT, "core", "uefi")
        self.assertEqual(known["ntdll:uefi_only"], "UEFI-only failure")
        self.assertNotIn("ntdll:bios_only", known)

    def test_bios_entries_are_known_in_bios_runs(self):
        known = gate.parse_known_failures(self.TEXT, "core", "bios")
        self.assertEqual(known["ntdll:bios_only"], "BIOS-only failure")
        self.assertNotIn("ntdll:uefi_only", known)

    def test_the_default_firmware_is_bios(self):
        args = gate.parse_args(
            ["junit.xml", "--known-failures", "k.txt", "--result", "r.json"])
        self.assertEqual(args.firmware, "bios")

    def test_scopes_combine(self):
        known = gate.parse_known_failures(self.TEXT, "core", "uefi")
        self.assertIn("user32:both", known)
        self.assertNotIn("user32:other", known)
        known = gate.parse_known_failures(self.TEXT, "desktop", "bios")
        self.assertIn("user32:other", known)
        self.assertNotIn("user32:both", known)

    def test_a_firmware_scope_alone_matches_any_profile(self):
        known = gate.parse_known_failures(self.TEXT, "desktop", "uefi")
        self.assertIn("ntdll:uefi_only", known)
        # A combined scope needs both dimensions to match.
        self.assertNotIn("user32:both", known)

    def test_without_a_firmware_every_entry_is_kept(self):
        known = gate.parse_known_failures(self.TEXT)
        self.assertEqual(len(known), 5)

    def test_unknown_scope_is_rejected(self):
        with self.assertRaises(gate.KnownFailuresError):
            gate.parse_known_failures(
                "# reason (gpu): typo\nkernel32:file\n")

    def test_empty_scope_is_rejected(self):
        for text in ("# reason (): none\nkernel32:file\n",
                     "# reason (core,): trailing\nkernel32:file\n"):
            with self.assertRaises(gate.KnownFailuresError):
                gate.parse_known_failures(text)

    def _run(self, cases, firmware):
        with tempfile.TemporaryDirectory() as tmp:
            junit_path = os.path.join(tmp, "junit.xml")
            result_path = os.path.join(tmp, "result.json")
            known_path = os.path.join(tmp, "known-failures.txt")
            write_junit(junit_path, cases)
            write_result(result_path)
            with open(known_path, "w", encoding="utf-8") as f:
                f.write(self.TEXT)
            stderr = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(stderr):
                code = gate.main([
                    junit_path, "--known-failures", known_path,
                    "--result", result_path, "--firmware", firmware])
        return code, stderr.getvalue()

    def test_main_accepts_the_firmware_option(self):
        # kernel32:file and user32:both are this firmware's other listed
        # entries, so their modules must produce results.
        code, stderr = self._run([
            ("kernel32", "file", "failed"),
            ("ntdll", "uefi_only", "failed"),
            ("user32", "both", "failed"),
        ], "uefi")
        self.assertEqual(code, 0, stderr)

        # The same UEFI-only failure is unlisted on BIOS.
        code, stderr = self._run([
            ("kernel32", "file", "failed"),
            ("ntdll", "uefi_only", "failed"),
            ("user32", "other", "failed"),
        ], "bios")
        self.assertEqual(code, 1)
        self.assertIn("unlisted failing test: ntdll:uefi_only", stderr)
