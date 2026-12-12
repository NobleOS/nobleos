#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/rosautotest-junit.py
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tools/tests (from the root)."""

import importlib.util
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

SCRIPT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "testing",
    "rosautotest-junit.py",
)


def load_parser():
    spec = importlib.util.spec_from_file_location("rosautotest_junit", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


junit = load_parser()


def running(module, test):
    return "Running Wine Test, Module: %s, Test: %s" % (module, test)


def summary(test, executed, todo, failures, skipped):
    plural = "failure" if failures == 1 else "failures"
    return "\n%s: %d tests executed (%d marked as todo, %d %s), %d skipped." % (
        test, executed, todo, failures, plural, skipped,
    )


def completed(test, seconds):
    return "Test %s completed in %.2f seconds." % (test, seconds)


SUCCESS_LOG = "\n".join([
    "[ROSAUTOTEST] System uptime 12.34 seconds",
    running("kernel32", "actctx"),
    "actctx: 40 tests executed (0 marked as todo, 0 failures), 0 skipped.",
    completed("actctx", 0.12),
    "",
    "",
    running("ntdll", "RtlAllocateHeap"),
    "RtlAllocateHeap: 100 tests executed (2 marked as todo, 0 failures), 5 skipped.",
    completed("RtlAllocateHeap", 0.50),
    "",
    "SYSREG_CHECKPOINT:THIRDBOOT_COMPLETE",
]) + "\n"

FAILURE_LOG = "\n".join([
    running("kernel32", "CreateProcess"),
    "CreateProcess.c:42: Test failed: expected 0, got 5",
    "CreateProcess.c:88: Test failed: second failure",
    summary("CreateProcess", 200, 0, 2, 1),
    completed("CreateProcess", 1.25),
]) + "\n"

CRASH_LOG = "\n".join([
    running("ntos_ke", "KeWaitForSingleObject"),
    "KeWaitForSingleObject: 10 tests executed (0 marked as todo, 0 failures), 0 skipped.",
    completed("KeWaitForSingleObject", 0.30),
    running("ntos_mm", "MmMapViewOfSection"),
    "MmMapViewOfSection: some output before the crash",
    "",
    "*** Fatal System Error: 0x00000050",
    "                       (0xFFFFFFFF00000000,0x0000000000000001,0x0000000000000000,0x0000000000000000)",
    "",
    "",
    "Loading journal file...",
    running("ntos_ob", "ObCreateObject"),
    summary("ObCreateObject", 70, 1, 0, 0),
    completed("ObCreateObject", 0.40),
]) + "\n"

TIMEOUT_LOG = "\n".join([
    running("winetests", "wait_for_input"),
    "some output before the process stops responding",
    "Timeout while waiting for the test process",
    completed("wait_for_input", 170.00),
]) + "\n"

RESUME_LOG = "\n".join([
    running("kernel32", "actctx"),
    summary("actctx", 40, 0, 0, 0),
    completed("actctx", 0.10),
    running("kernel32", "heap"),
    "heap.c:100: some output",
    "*** Fatal System Error: 0x0000001e",
    "",
    "*** Fatal System Error: 0x0000001e",
    "(0x0,0x0,0x0,0x0)",
    "[ROSAUTOTEST] System uptime 95.00 seconds",
    "Loading journal file...",
    running("kernel32", "file"),
    summary("file", 300, 0, 0, 3),
    completed("file", 2.00),
]) + "\n"


class ParserTest(unittest.TestCase):
    def test_success(self):
        results = junit.parse_serial_log(SUCCESS_LOG)
        self.assertEqual([(r.module, r.test) for r in results], [
            ("kernel32", "actctx"),
            ("ntdll", "RtlAllocateHeap"),
        ])
        self.assertEqual([r.status for r in results], [junit.PASSED, junit.PASSED])
        self.assertEqual(results[0].executed, 40)
        self.assertEqual(results[1].todo, 2)
        self.assertEqual(results[1].skipped, 5)
        self.assertAlmostEqual(results[1].seconds, 0.50)

    def test_failures(self):
        results = junit.parse_serial_log(FAILURE_LOG)
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result.status, junit.FAILED)
        self.assertEqual(result.failures, 2)
        self.assertEqual(result.executed, 200)
        self.assertEqual(result.skipped, 1)
        self.assertIn("Test failed", result.detail)

    def test_crash_between_tests(self):
        results = junit.parse_serial_log(CRASH_LOG)
        self.assertEqual([r.test for r in results], [
            "KeWaitForSingleObject", "MmMapViewOfSection", "ObCreateObject",
        ])
        crashed = results[1]
        self.assertEqual(crashed.status, junit.ERROR)
        self.assertEqual(crashed.message, "crash")
        self.assertIn("Fatal System Error", crashed.detail)
        self.assertEqual(results[2].status, junit.PASSED)

    def test_timeout(self):
        results = junit.parse_serial_log(TIMEOUT_LOG)
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result.status, junit.ERROR)
        self.assertEqual(result.message, "timeout")
        self.assertAlmostEqual(result.seconds, 170.0)
        self.assertIn("Timeout while waiting", result.detail)

    def test_resume_after_restart(self):
        results = junit.parse_serial_log(RESUME_LOG)
        self.assertEqual([(r.module, r.test) for r in results], [
            ("kernel32", "actctx"),
            ("kernel32", "heap"),
            ("kernel32", "file"),
        ])
        self.assertEqual(results[0].status, junit.PASSED)
        self.assertEqual(results[1].status, junit.ERROR)
        self.assertEqual(results[1].message, "crash")
        self.assertEqual(results[2].status, junit.PASSED)
        self.assertEqual(results[2].skipped, 3)

    def test_child_summary_before_crash(self):
        # A child process prints a summary with the test's name, then the
        # guest crashes before the parent reports completion.
        log = "\n".join([
            running("user32", "msg"),
            summary("msg", 3, 0, 0, 0),
            "msg.c:100: more output from the parent",
            "*** Fatal System Error: 0x0000001e",
            "Loading journal file...",
            running("user32", "next"),
            summary("next", 5, 0, 0, 0),
            completed("next", 0.2),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual([r.status for r in results], [junit.ERROR, junit.PASSED])
        self.assertEqual(results[0].message, "crash after summary")
        self.assertEqual(results[0].executed, 3)
        self.assertIn("Fatal System Error", results[0].detail)

    def test_summary_without_completion_at_end_of_log(self):
        log = "\n".join([
            running("user32", "input"),
            summary("input", 50, 0, 2, 0),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, junit.ERROR)
        self.assertEqual(results[0].message, "no completion line (crashed or hung)")
        self.assertEqual(results[0].failures, 2)

    def test_child_summaries_without_completion(self):
        # The user32:dde shape: a child prints summaries, the parent crashes
        # and the guest reboots, so only the child summaries remain.
        log = "\n".join([
            running("user32", "dde"),
            "dde.c:1789: Test failed: Expected DMLERR_INVALIDPARAMETER, got 0",
            summary("dde", 22, 0, 0, 0),
            "dde.c:2547: Test failed: Wrong size 4 expected 10",
            summary("dde", 22, 0, 0, 0),
            "[ROSAUTOTEST] System uptime 95.00 seconds",
            "Loading journal file...",
            running("user32", "dialog"),
            summary("dialog", 7, 0, 0, 0),
            completed("dialog", 0.10),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual([r.status for r in results], [junit.ERROR, junit.PASSED])
        crashed = results[0]
        self.assertEqual(crashed.message, "no completion line (crashed or hung)")
        self.assertEqual(crashed.executed, 22)
        self.assertEqual(crashed.failures, 0)
        self.assertIn("dde.c:2547", crashed.detail)

    def test_complete_run_with_child_summaries(self):
        # A complete parent summary is the last one before the completion
        # line; the child summaries must not replace it.
        log = "\n".join([
            running("user32", "dde"),
            summary("dde", 82, 0, 1, 0),
            "dde.c:284: Test failed: client failed with 1 error(s)",
            summary("dde", 101, 0, 4, 0),
            summary("dde", 22, 0, 0, 0),
            summary("dde", 981, 0, 16, 0),
            completed("dde", 0.64),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result.status, junit.FAILED)
        self.assertEqual(result.message, "16 failures")
        self.assertEqual(result.executed, 981)
        self.assertEqual(result.failures, 16)
        self.assertAlmostEqual(result.seconds, 0.64)

    def test_child_summary_then_crash_with_completion(self):
        # The real user32:dde crash: the parent process dies, rosautotest
        # still prints its completion line because the test process exited,
        # and the last summary is a child's.
        log = "\n".join([
            running("user32", "dde"),
            summary("dde", 82, 0, 1, 0),
            summary("dde", 101, 0, 4, 0),
            summary("dde", 22, 0, 0, 0),
            summary("dde", 22, 0, 0, 0),
            "dde.c:1740: Test failed: wrong dde error 0",
            "dde.c:1740: Test failed: wrong dde error 0",
            "KdSendPacket: Got exception 0xc0000005 @ 0x000007FFAC03CA77",
            "Unhandled exception",
            "Address:",
            "<user32.dll:3ca77> (C:\\Windows\\system32\\user32.dll@ac000000)",
            completed("dde", 1.47),
            running("user32", "dialog"),
            summary("dialog", 7, 0, 0, 0),
            completed("dialog", 0.10),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual([r.status for r in results], [junit.ERROR, junit.PASSED])
        crashed = results[0]
        self.assertEqual(crashed.message, "crash after summary")
        self.assertEqual(crashed.executed, 22)
        self.assertEqual(crashed.failures, 0)
        self.assertAlmostEqual(crashed.seconds, 1.47)

    def test_checks_after_summary_with_completion(self):
        # Check output after the last summary means another process was
        # still running; the summary came from a child.
        log = "\n".join([
            running("shlwapi", "ordinal"),
            summary("ordinal", 11, 0, 0, 0),
            "ordinal.c:2663: Test failed: SHGetDesktopFolder failed",
            completed("ordinal", 0.11),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, junit.ERROR)
        self.assertEqual(results[0].message, "test continued after its summary")
        self.assertEqual(results[0].executed, 11)

    def test_teardown_output_after_summary_stays_passed(self):
        # A normally exiting test can print teardown diagnostics after its
        # summary; those are not checks and must not turn it into an error.
        log = "\n".join([
            running("comctl32", "button"),
            summary("button", 2000, 2, 0, 0),
            "(win32ss\\user\\ntuser\\nonclient.c:1198) err: Wnd is active "
            "and not set active!",
            completed("button", 0.06),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, junit.PASSED)
        self.assertEqual(results[0].executed, 2000)

    def test_cut_by_test_timeout(self):
        # qemu-regtest.py kills the VM when --test-timeout expires, so the
        # log ends after the last child summary with no completion line.
        log = "\n".join([
            running("user32", "dde"),
            summary("dde", 22, 0, 0, 0),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, junit.ERROR)
        self.assertEqual(results[0].message, "no completion line (crashed or hung)")
        self.assertEqual(results[0].executed, 22)

    def test_activity_timeout_after_child_summary(self):
        # rosautotest prints "Timeout while waiting for the test process" and
        # then its completion line. The test did not complete, so the child
        # summary must not make it a pass.
        log = "\n".join([
            running("rpcrt4", "server"),
            summary("server", 164, 1, 0, 0),
            summary("server", 12, 0, 0, 0),
            "server: child process wait failed",
            "Timeout while waiting for the test process",
            completed("server", 206.72),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result.status, junit.ERROR)
        self.assertEqual(result.message, "timeout")
        self.assertEqual(result.executed, 12)
        self.assertAlmostEqual(result.seconds, 206.72)
        self.assertIn("Timeout while waiting", result.detail)

    def test_repeated_attempts_collapse(self):
        log = "\n".join([
            running("kernel32", "heap"),
            "*** Fatal System Error: 0x0000001e",
            running("kernel32", "heap"),
            summary("heap", 10, 0, 0, 0),
            completed("heap", 1.0),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].attempts, 2)
        self.assertEqual(results[0].status, junit.ERROR)

    def test_no_tests(self):
        self.assertEqual(junit.parse_serial_log("nothing to see here\n"), [])


class JunitTest(unittest.TestCase):
    def test_one_suite_per_module(self):
        tree = junit.results_to_junit(junit.parse_serial_log(CRASH_LOG))
        self.assertEqual(tree.tag, "testsuites")
        suites = {suite.get("name"): suite for suite in tree.findall("testsuite")}
        self.assertEqual(set(suites), {"ntos_ke", "ntos_mm", "ntos_ob"})
        self.assertEqual(int(tree.get("tests")), 3)
        self.assertEqual(int(tree.get("errors")), 1)
        self.assertEqual(int(tree.get("executed")), 80)
        self.assertEqual(int(tree.get("todo")), 1)

    def test_error_carries_last_lines(self):
        tree = junit.results_to_junit(junit.parse_serial_log(CRASH_LOG))
        cases = tree.findall(".//testcase")
        crashed = [c for c in cases if c.get("name") == "MmMapViewOfSection"][0]
        self.assertEqual(crashed.get("classname"), "ntos_mm")
        error = crashed.find("error")
        self.assertIsNotNone(error)
        self.assertEqual(error.get("message"), "crash")
        self.assertIn("some output before the crash", error.text)
        self.assertIn("Fatal System Error", error.text)

    def test_failure_element(self):
        tree = junit.results_to_junit(junit.parse_serial_log(FAILURE_LOG))
        case = tree.find(".//testcase")
        self.assertEqual(case.get("failures"), "2")
        failure = case.find("failure")
        self.assertIsNotNone(failure)
        self.assertEqual(failure.get("message"), "2 failures")

    def test_write_file(self):
        results = junit.parse_serial_log(SUCCESS_LOG)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "junit.xml")
            junit.write_junit(results, path)
            tree = ET.parse(path)
            self.assertEqual(len(tree.findall(".//testcase")), 2)

    def test_control_characters_are_stripped(self):
        # Serial output can contain unprintable characters (for example BEL
        # in a failure message); XML 1.0 cannot represent them.
        log = "\n".join([
            running("psapi", "GetDeviceDriverBaseName"),
            "psapi.c:179: Test failed: File name: \x07",
            "psapi.c:180: Test failed: File name: \x1b[31mred",
            summary("GetDeviceDriverBaseName", 10, 0, 2, 0),
            completed("GetDeviceDriverBaseName", 0.01),
        ]) + "\n"
        results = junit.parse_serial_log(log)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "junit.xml")
            junit.write_junit(results, path)
            tree = ET.parse(path)
            failure = tree.find(".//failure")
            self.assertIn("File name:", failure.text)
            self.assertNotIn("\x07", failure.text)


if __name__ == "__main__":
    unittest.main()
