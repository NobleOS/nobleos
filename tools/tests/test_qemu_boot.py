#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/qemu-boot.py log classifier and QEMU command builder
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tests (from tools/) or -s tools/tests (from root)."""

import importlib.util
import os
import tempfile
import unittest

SCRIPT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "testing",
    "qemu-boot.py",
)


def load_qemu_boot():
    spec = importlib.util.spec_from_file_location("qemu_boot", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


qemu_boot = load_qemu_boot()


class QemuBootClassifierTest(unittest.TestCase):
    def test_pass_on_desktop_marker(self):
        log = "\n".join([
            "(ntoskrnl/kd64/kdinit.c:95) ReactOS 0.4.17-amd64-dev",
            "userinit: LiveCD locale page ready",
            "userinit: LiveCD start page ready",
            f"explorer.cpp:241: {qemu_boot.DEFAULT_DESKTOP_MARKER}",
        ]) + "\n"
        passed, reason = qemu_boot.classify_log(log)
        self.assertTrue(passed)
        self.assertEqual(reason, "desktop_reached")

    def test_fail_on_fatal_system_error(self):
        log = "\n".join([
            "(ntoskrnl/ke/bug.c:1050) Preparing bugcheck",
            "*** Fatal System Error: 0x0000001e",
            "(0xFFFFFFFFC0000420, 0xFFFFF80000501234, 0x0, 0x0)",
        ]) + "\n"
        passed, reason = qemu_boot.classify_log(log)
        self.assertIs(passed, False)
        self.assertEqual(reason, "fatal_system_error")

    def test_fail_on_assertion(self):
        log = "\n".join([
            "(sdk/lib/rtl/heap.c:119) Checking heap",
            "*** Assertion failed: Heap != NULL",
            "***   Source File: /src/sdk/lib/rtl/heap.c, line 119",
        ]) + "\n"
        passed, reason = qemu_boot.classify_log(log)
        self.assertIs(passed, False)
        self.assertEqual(reason, "assertion_failed")

    def test_fail_on_kd_connect_debugger(self):
        log = "You need to connect a debugger on port COM1\n"
        passed, reason = qemu_boot.classify_log(log)
        self.assertIs(passed, False)
        self.assertEqual(reason, "kd_connect_debugger")

    def test_fail_on_timeout_without_marker(self):
        log = "\n".join([
            "(ntoskrnl/kd64/kdinit.c:95) ReactOS 0.4.17-amd64-dev",
            "(drivers/bus/pci/pci.c:100) Enumerating PCI bus",
        ]) + "\n"
        self.assertEqual(qemu_boot.classify_log(log, timed_out=False), (None, "pending"))
        passed, reason = qemu_boot.classify_log(log, timed_out=True)
        self.assertIs(passed, False)
        self.assertEqual(reason, "timeout")

    def test_failure_takes_precedence_if_earlier_than_marker(self):
        log = "\n".join([
            "Assertion failed at foo.c(10): x != NULL",
            qemu_boot.DEFAULT_DESKTOP_MARKER,
        ]) + "\n"
        passed, reason = qemu_boot.classify_log(log)
        self.assertIs(passed, False)
        self.assertEqual(reason, "assertion_failed")

    def test_build_qemu_command_bios_and_uefi(self):
        with tempfile.TemporaryDirectory() as tmp:
            vars_src = os.path.join(tmp, "vars_src.fd")
            code_src = os.path.join(tmp, "code_src.fd")
            with open(vars_src, "wb") as f:
                f.write(b"VARS")
            with open(code_src, "wb") as f:
                f.write(b"CODE")

            bios_cmd = qemu_boot.build_qemu_command(
                iso_path="/tmp/bootcd.iso",
                firmware="bios",
                out_dir=tmp,
                serial_log_path="/tmp/serial.log",
                monitor_sock_path="/tmp/mon.sock",
                use_kvm=True,
            )
            self.assertIn("-enable-kvm", bios_cmd)
            self.assertIn("-cdrom", bios_cmd)
            self.assertNotIn("q35", bios_cmd)

            uefi_cmd = qemu_boot.build_qemu_command(
                iso_path="/tmp/bootcd.iso",
                firmware="uefi",
                out_dir=tmp,
                serial_log_path="/tmp/serial.log",
                monitor_sock_path="/tmp/mon.sock",
                ovmf_code=code_src,
                ovmf_vars=vars_src,
                use_kvm=False,
            )
            self.assertNotIn("-enable-kvm", uefi_cmd)
            self.assertIn("q35", uefi_cmd)
            vars_copy = os.path.join(tmp, "OVMF_VARS_4M.fd")
            self.assertTrue(os.path.isfile(vars_copy))
            self.assertIn(f"if=pflash,format=raw,file={vars_copy}", uefi_cmd)


if __name__ == "__main__":
    unittest.main()
