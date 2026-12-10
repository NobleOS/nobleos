#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/qemu-regtest.py helpers
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tools/tests (from the root)."""

import importlib.util
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

SCRIPT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "testing",
    "qemu-regtest.py",
)


def load_regtest():
    spec = importlib.util.spec_from_file_location("qemu_regtest", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


regtest = load_regtest()

UNATTEND = """[Unattend]
Signature = "$ReactOS$"
UnattendSetupEnabled = yes

[GuiRunOnce]
%SystemRoot%\\system32\\cmd.exe /c "regtest.cmd"

[Display]
BitsPerPel = 16
"""


class SubsetUnattendTest(unittest.TestCase):
    def test_replaces_gui_run_once(self):
        text = regtest.subset_unattend_text(UNATTEND, ["kernel32_apitest"])
        self.assertIn("[GuiRunOnce]", text)
        self.assertNotIn('"regtest.cmd"', text)
        self.assertIn("rosautotest.exe /n kernel32_apitest", text)
        self.assertIn(regtest.SUBSET_CHECKPOINT, text)
        self.assertIn("redirtest1.dll", text)
        # The rest of the file is preserved.
        self.assertIn("UnattendSetupEnabled = yes", text)
        self.assertIn("[Display]", text)
        self.assertIn("BitsPerPel = 16", text)

    def test_subset_matches_full_run_environment(self):
        text = regtest.subset_unattend_text(UNATTEND, ["ole32:usrmarshal"])
        line = next(l for l in text.splitlines() if "rosautotest.exe" in l)
        self.assertIn("set WINETEST_PLATFORM=reactos&&", line)
        self.assertIn("set WINETEST_DEBUG=0&&", line)
        self.assertIn("cd /d %SystemRoot%\\bin&&", line)
        self.assertTrue(line.rstrip().endswith('rosautotest.exe /n ole32 usrmarshal"'))

    def test_module_and_test_selector(self):
        text = regtest.subset_unattend_text(UNATTEND, ["kernel32:actctx"])
        self.assertIn("rosautotest.exe /n kernel32 actctx", text)

    def test_entries_are_written_in_reverse_order(self):
        # Explorer runs RunOnce values from the highest index down, so the
        # first line of the section is the command that must run last.
        text = regtest.subset_unattend_text(
            UNATTEND, ["kernel32_apitest", "ntdll_winetest"])
        body = text.split("[GuiRunOnce]\n", 1)[1].split("[Display]")[0]
        lines = body.strip().splitlines()
        self.assertIn(regtest.SUBSET_CHECKPOINT, lines[0])
        self.assertIn("rosautotest.exe /n ntdll_winetest", lines[1])
        self.assertIn("rosautotest.exe /n kernel32_apitest", lines[2])
        self.assertIn("redirtest2.dll", lines[3])
        self.assertIn("redirtest1.dll", lines[4])

    def test_no_gui_run_once_section_is_appended(self):
        text = regtest.subset_unattend_text("[Unattend]\nSignature = x\n", ["ntdll"])
        self.assertIn("[GuiRunOnce]", text)
        self.assertTrue(text.rstrip().endswith("kernel32test_versioned.dll\""))


class SelectorTest(unittest.TestCase):
    def test_plain_module(self):
        self.assertEqual(regtest.parse_selector("kernel32_apitest"),
                         ["kernel32_apitest"])

    def test_module_and_test(self):
        self.assertEqual(regtest.parse_selector("ntdll:RtlAllocateHeap"),
                         ["ntdll", "RtlAllocateHeap"])

    def test_rejects_shell_metacharacters(self):
        for bad in ("a&b", "a b", "a/b", "a|b", "a;b", "a$b"):
            with self.assertRaises(ValueError):
                regtest.parse_selector(bad)

    def test_rejects_empty_parts(self):
        for bad in (":test", "module:", ":"):
            with self.assertRaises(ValueError):
                regtest.parse_selector(bad)


class TestStartTrackerTest(unittest.TestCase):
    def test_start_line_split_across_chunks(self):
        tracker = regtest.TestStartTracker()
        tracker.feed("Running Wine Test, Module: ker", 10.0)
        self.assertIsNone(tracker.key)
        tracker.feed("nel32, Test: actctx\r\n", 11.0)
        self.assertEqual(tracker.key, "kernel32:actctx")
        self.assertEqual(tracker.elapsed(13.0), 2.0)

    def test_several_start_lines_in_one_chunk(self):
        tracker = regtest.TestStartTracker()
        tracker.feed("Running Wine Test, Module: a, Test: one\r\n"
                     "output\r\n"
                     "Running Wine Test, Module: b, Test: two\r\n", 5.0)
        self.assertEqual(tracker.key, "b:two")
        self.assertEqual(tracker.elapsed(6.0), 1.0)

    def test_output_does_not_restart_the_clock(self):
        tracker = regtest.TestStartTracker()
        tracker.feed("Running Wine Test, Module: urlmon, Test: protocol\n", 1.0)
        tracker.feed("still printing\nmore output\n", 4.0)
        self.assertEqual(tracker.key, "urlmon:protocol")
        self.assertEqual(tracker.elapsed(5.0), 4.0)

    def test_timeout_clock_resets_when_the_test_changes(self):
        tracker = regtest.TestStartTracker()
        tracker.feed("Running Wine Test, Module: a, Test: slow\n", 1.0)
        self.assertEqual(tracker.elapsed(10.0), 9.0)
        tracker.feed("Running Wine Test, Module: b, Test: next\n", 10.0)
        self.assertEqual(tracker.key, "b:next")
        self.assertEqual(tracker.elapsed(11.0), 1.0)


class _FakeProc:
    def poll(self):
        return None


class _FakeStderr:
    def close(self):
        pass


class _FakeMonitor:
    def __init__(self, path):
        self.commands = []

    def connect(self, timeout=None):
        pass

    def command(self, text):
        self.commands.append(text)


class WatchRunTest(unittest.TestCase):
    """Drive watch_run against a fake QEMU and a growing serial log."""

    def _watch(self, serial_path, **kwargs):
        patches = [
            mock.patch.object(regtest, "start_qemu",
                              lambda cmd, stderr: (_FakeProc(),
                                                   _FakeStderr())),
            mock.patch.object(regtest, "stop_qemu",
                              lambda proc, monitor: None),
            mock.patch.object(regtest, "QemuMonitor", _FakeMonitor),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return regtest.watch_run(
            ["qemu"], os.path.dirname(serial_path), 1, serial_path, **kwargs)

    def _write(self, path, text):
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
            f.flush()

    def test_times_out_a_test_that_keeps_printing(self):
        with tempfile.TemporaryDirectory() as tmp:
            serial = os.path.join(tmp, "serial.log")
            open(serial, "w").close()
            stop = threading.Event()

            def writer():
                # Let watch_run create SerialTail at offset 0 first.
                time.sleep(0.2)
                self._write(
                    serial,
                    "Running Wine Test, Module: urlmon, Test: protocol\n")
                while not stop.wait(0.1):
                    self._write(serial, "still printing\n")

            thread = threading.Thread(target=writer)
            thread.start()
            try:
                run = self._watch(
                    serial, deadline=time.monotonic() + 5.0,
                    hang_timeout=60.0, test_timeout=0.5)
            finally:
                stop.set()
                thread.join()

            # The cut-off test has a start line but no completion line, so
            # the JUnit the gate reads reports it as an error.
            results = regtest.junit.parse_serial_file(serial)

        self.assertEqual(run["reason"], "test_timeout")
        self.assertEqual(run["test"], "urlmon:protocol")
        self.assertGreaterEqual(run["test_seconds"], 0.5)
        self.assertLess(run["test_seconds"], 5.0)
        self.assertEqual(regtest.restart_reason_entry(run),
                         {"reason": "test_timeout",
                          "test": "urlmon:protocol"})
        self.assertEqual(
            [(r.key, r.status) for r in results],
            [(("urlmon", "protocol"), regtest.junit.ERROR)])

    def test_no_timeout_when_the_test_changes_in_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            serial = os.path.join(tmp, "serial.log")
            open(serial, "w").close()

            def writer():
                time.sleep(0.2)
                self._write(serial, "Running Wine Test, Module: a, Test: one\n")
                time.sleep(0.3)
                self._write(serial, "Running Wine Test, Module: b, Test: two\n")
                time.sleep(0.3)
                self._write(serial, regtest.CHECKPOINT + "\n")

            thread = threading.Thread(target=writer)
            thread.start()
            try:
                run = self._watch(
                    serial, deadline=time.monotonic() + 5.0,
                    test_timeout=0.5, markers=(regtest.CHECKPOINT,),
                    checkpoint=regtest.CHECKPOINT)
            finally:
                thread.join()

        self.assertEqual(run["reason"], "checkpoint")
        self.assertEqual(run["test"], "b:two")
        self.assertIsNone(run["test_seconds"])

    def test_zero_disables_the_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            serial = os.path.join(tmp, "serial.log")
            open(serial, "w").close()

            def writer():
                time.sleep(0.2)
                self._write(serial, "Running Wine Test, Module: a, Test: one\n")
                for _ in range(8):
                    time.sleep(0.1)
                    self._write(serial, "still printing\n")
                self._write(serial, regtest.CHECKPOINT + "\n")

            thread = threading.Thread(target=writer)
            thread.start()
            try:
                run = self._watch(
                    serial, deadline=time.monotonic() + 5.0,
                    test_timeout=0, markers=(regtest.CHECKPOINT,),
                    checkpoint=regtest.CHECKPOINT)
            finally:
                thread.join()

        self.assertEqual(run["reason"], "checkpoint")


class TestTimeoutArgumentTest(unittest.TestCase):
    def test_default_is_1200_seconds(self):
        for argv in (
            ["run", "--disk", "d", "--shard", "0/1", "--out", "o"],
            ["testcd.iso", "--out", "o"],
        ):
            args = regtest.parse_args(argv)
            self.assertEqual(args.test_timeout, 1200)

    def test_zero_is_accepted(self):
        args = regtest.parse_args(
            ["run", "--disk", "d", "--shard", "0/1", "--out", "o",
             "--test-timeout", "0"])
        self.assertEqual(args.test_timeout, 0)


class RestartReasonEntryTest(unittest.TestCase):
    def test_test_timeout_names_the_test(self):
        entry = regtest.restart_reason_entry(
            {"reason": "test_timeout", "test": "user32:sysparams"})
        self.assertEqual(entry, {"reason": "test_timeout",
                                 "test": "user32:sysparams"})

    def test_other_reasons_stay_plain_strings(self):
        for reason in ("hang", "crash", "reboot"):
            self.assertEqual(regtest.restart_reason_entry({"reason": reason}),
                             reason)


if __name__ == "__main__":
    unittest.main()
