#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/qemu-regtest.py helpers
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tools/tests (from the root)."""

import importlib.util
import os
import shutil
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

class TestDiskTest(unittest.TestCase):
    def test_mbr_has_one_bootable_fat32_partition(self):
        import struct

        partition_size = 4096 * 512
        mbr = regtest.test_disk_mbr(partition_size)
        self.assertEqual(len(mbr), 512)
        self.assertEqual(mbr[510:512], b"\x55\xaa")
        entry = mbr[446:462]
        self.assertEqual(entry[0], 0x80)
        self.assertEqual(entry[4], 0x0C)
        lba, sectors = struct.unpack("<II", entry[8:16])
        self.assertEqual(lba, regtest.TEST_DISK_PARTITION_LBA)
        self.assertEqual(sectors, 4096)

    def test_test_disk_is_at_least_two_gigabytes(self):
        self.assertGreaterEqual(regtest.DEFAULT_TEST_DISK_SIZE, 2 * 1024 ** 3)

    def test_sparse_copy_keeps_data_and_skips_holes(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_path = os.path.join(tmp, "src")
            dst_path = os.path.join(tmp, "dst")
            with open(src_path, "wb") as f:
                f.truncate(1024 * 1024)
                f.seek(2048)
                f.write(b"hello")
                f.seek(512 * 1024)
                f.write(b"world")
            try:
                fd = os.open(src_path, os.O_RDONLY)
                try:
                    os.lseek(fd, 0, os.SEEK_DATA)
                finally:
                    os.close(fd)
            except OSError:
                self.skipTest("SEEK_DATA is not supported here")

            with open(dst_path, "wb") as dst:
                dst.truncate(2 * 1024 * 1024)
                with open(src_path, "rb") as src:
                    regtest._copy_data_extents(src, dst, 4096, 1024 * 1024)

            with open(dst_path, "rb") as f:
                f.seek(4096 + 2048)
                self.assertEqual(f.read(5), b"hello")
                f.seek(4096 + 512 * 1024)
                self.assertEqual(f.read(5), b"world")
                f.seek(4096 + 100)
                self.assertEqual(f.read(1), b"\0")
            # The 1 MiB holes must stay holes rather than be written out.
            self.assertLess(os.stat(dst_path).st_blocks * 512, 1024 * 1024)


class SubsetSelectorTest(unittest.TestCase):
    def test_whole_modules_use_the_journal(self):
        self.assertTrue(regtest.selectors_use_journal(["kernel32", "ntdll"]))
        self.assertEqual(regtest.subset_checkpoint(["kernel32", "ntdll"]),
                         regtest.CHECKPOINT)

    def test_a_single_test_uses_its_own_invocation(self):
        self.assertFalse(regtest.selectors_use_journal(["ole32:usrmarshal"]))
        self.assertEqual(regtest.subset_checkpoint(["ole32:usrmarshal"]),
                         regtest.SUBSET_CHECKPOINT)

    def test_a_test_binary_name_is_not_a_module(self):
        # rosautotest treats a selector ending in "test" as a file name.
        self.assertFalse(regtest.selectors_use_journal(["kernel32_apitest"]))
        self.assertEqual(regtest.subset_checkpoint(["kernel32_apitest"]),
                         regtest.SUBSET_CHECKPOINT)

    def test_skip_list_hides_other_modules(self):
        files = ["advapi32_winetest.exe", "ntdll_winetest.exe",
                 "kernel32_apitest.exe"]
        skip = regtest.build_skip_list(files, ["ntdll"])
        self.assertEqual(skip, ["advapi32_winetest.exe",
                                "kernel32_apitest.exe"])

    def test_selector_keeps_its_module(self):
        files = ["kernel32_winetest.exe", "kernel32_apitest.exe",
                 "ntdll_winetest.exe"]
        self.assertEqual(regtest.selectors_skip_list(files, ["ntdll"]),
                         ["kernel32_apitest.exe", "kernel32_winetest.exe"])
        self.assertEqual(
            regtest.selectors_skip_list(files, ["kernel32_apitest"]),
            ["ntdll_winetest.exe"])
        self.assertEqual(
            regtest.selectors_skip_list(files, ["kernel32:actctx"]),
            ["ntdll_winetest.exe"])


class ListIsoTestFilesTest(unittest.TestCase):
    def test_lists_test_binaries_under_reactos_bin(self):
        listing = "\n".join([
            "'/reactos/bin'",
            "'/reactos/bin/ntdll_winetest.exe'",
            "'/reactos/bin/kernel32_apitest.exe'",
            "'/reactos/bin/rosautotest.exe'",
            "'/reactos/bin/testdata'",
            "'/reactos/bin/redirtest1.dll'",
            "",
        ])
        completed = mock.Mock(stdout=listing)
        with mock.patch.object(regtest.shutil, "which",
                               return_value="/usr/bin/xorriso"), \
                mock.patch.object(regtest.subprocess, "run",
                                  return_value=completed):
            names = regtest.list_iso_test_files("/tmp/testcd.iso")
        self.assertEqual(names, ["kernel32_apitest.exe",
                                 "ntdll_winetest.exe"])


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

    def test_start_marker_lifts_the_boot_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            serial = os.path.join(tmp, "serial.log")
            open(serial, "w").close()

            def writer():
                time.sleep(0.2)
                self._write(serial, regtest.ROSAUTOTEST_STARTED + "1\n")
                for _ in range(10):
                    time.sleep(0.1)
                    self._write(serial, "still testing\n")
                self._write(serial, regtest.CHECKPOINT + "\n")

            thread = threading.Thread(target=writer)
            thread.start()
            try:
                now = time.monotonic()
                run = self._watch(
                    serial, deadline=now + 0.6,
                    markers=(regtest.CHECKPOINT, regtest.ROSAUTOTEST_STARTED),
                    checkpoint=regtest.CHECKPOINT,
                    started_marker=regtest.ROSAUTOTEST_STARTED,
                    started_deadline=now + 5.0, started_hang_timeout=60.0)
            finally:
                thread.join()

        # The boot deadline (0.6 s) passed while the tests ran; the run must
        # continue to the checkpoint under the overall deadline.
        self.assertEqual(run["reason"], "checkpoint")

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
            ["testcd.iso", "--out", "o", "--shard", "0/1"],
            ["testcd.iso", "--out", "o"],
        ):
            args = regtest.parse_args(argv)
            self.assertEqual(args.test_timeout, 1200)

    def test_zero_is_accepted(self):
        args = regtest.parse_args(
            ["testcd.iso", "--out", "o", "--shard", "0/1",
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


class ExcludeOptionsTest(unittest.TestCase):
    def test_exclude_takes_a_file(self):
        args = regtest.parse_args(
            ["testcd.iso", "--out", "o", "--exclude", "exclude.txt"])
        self.assertEqual(args.exclude, "exclude.txt")
        self.assertFalse(args.exclude_known)

    def test_exclude_known_is_a_flag(self):
        args = regtest.parse_args(
            ["testcd.iso", "--out", "o", "--exclude-known"])
        self.assertTrue(args.exclude_known)
        self.assertIsNone(args.exclude)


class ExcludeListTest(unittest.TestCase):
    def _write(self, tmp, text):
        path = os.path.join(tmp, "exclude.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_comments_blank_lines_and_duplicates_are_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                tmp,
                "# the gating set\n\nkernel32:Version\nkernel32:Version\n"
                "ntdll:NtOpenKey\n")
            self.assertEqual(regtest.load_exclude_file(path),
                             ["kernel32:Version", "ntdll:NtOpenKey"])

    def test_malformed_entry_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, "kernel32\n")
            with self.assertRaises(regtest.gate.KnownFailuresError):
                regtest.load_exclude_file(path)

    def test_known_failures_file_is_read_with_every_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                tmp,
                "# reason: fails everywhere\n"
                "kernel32:Version\n"
                "# reason (core): desktop-only component\n"
                "winspool:OpenPrinter\n"
                "# absent-on-core: advpack\n")
            self.assertEqual(
                regtest.load_known_failures_exclusions(path),
                ["kernel32:Version", "winspool:OpenPrinter"])

    def test_firmware_scoped_entries_are_excluded_only_on_that_firmware(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                tmp,
                "# reason: both firmwares\nkernel32:Version\n"
                "# reason (uefi): UEFI only\nntdll:NtOpenKey\n")
            self.assertEqual(
                regtest.load_known_failures_exclusions(path, "uefi"),
                ["kernel32:Version", "ntdll:NtOpenKey"])
            self.assertEqual(
                regtest.load_known_failures_exclusions(path, "bios"),
                ["kernel32:Version"])

    def test_resolve_exclusions_passes_the_firmware(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                tmp,
                "# reason (bios): BIOS only\nkernel32:Version\n"
                "# reason (uefi): UEFI only\nntdll:NtOpenKey\n")
            with mock.patch.object(regtest, "DEFAULT_KNOWN_FAILURES", path):
                entries, source = regtest.resolve_exclusions(
                    None, True, "uefi")
        self.assertEqual(entries, ["ntdll:NtOpenKey"])
        self.assertEqual(source, path)

    def test_the_default_firmware_is_bios(self):
        args = regtest.parse_args(["testcd.iso", "--out", "o"])
        self.assertEqual(args.firmware, "bios")

    def test_no_options_means_no_exclusions(self):
        self.assertEqual(regtest.resolve_exclusions(None, False), ([], None))

    def test_both_options_are_rejected(self):
        with self.assertRaises(ValueError):
            regtest.resolve_exclusions("a.txt", True)

    def test_exclude_known_reads_the_default_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, "# reason: r\nkernel32:Version\n")
            with mock.patch.object(regtest, "DEFAULT_KNOWN_FAILURES", path):
                entries, source = regtest.resolve_exclusions(None, True)
        self.assertEqual(entries, ["kernel32:Version"])
        self.assertEqual(source, path)


class ExcludeOnTestDiskTest(unittest.TestCase):
    def test_exclude_file_lands_on_the_test_disk(self):
        for tool in ("mkfs.vfat", "mmd", "mcopy", "mtype"):
            if shutil.which(tool) is None:
                self.skipTest("%s is not installed" % tool)
        entries = ["kernel32:Version", "ntdll:NtOpenKey"]
        with tempfile.TemporaryDirectory() as tmp:
            disk = os.path.join(tmp, "testdisk.img")
            regtest.make_test_disk(disk, exclude_list=entries,
                                   size=64 * 1024 * 1024)
            text = regtest.read_test_disk_file(disk, "exclude.txt")
        self.assertEqual(text.split(), entries)
        self.assertEqual(text.count("\n"), len(entries))


if __name__ == "__main__":
    unittest.main()
