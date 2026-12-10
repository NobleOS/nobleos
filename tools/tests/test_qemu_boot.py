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


class SilentFallbackTrackerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util
        import os

        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        mod_path = os.path.join(repo_root, "tools", "testing", "qemu-boot.py")
        spec = importlib.util.spec_from_file_location("qemu_boot_silent", mod_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls.qb = mod

    def test_empty_serial_waits_initial_delay_then_repeats(self):
        tracker = self.qb.SilentFallbackTracker(
            initial_delay=20.0, idle_delay=4.0, key_interval=5.0, probe_interval=2.0
        )
        tracker.note_serial("", 10.0)
        self.assertFalse(tracker.due_probe(19.5))
        self.assertFalse(tracker.due_keystroke(19.5))

        tracker.note_serial("", 20.0)
        self.assertTrue(tracker.due_probe(20.0))
        self.assertTrue(tracker.due_keystroke(20.0))

        tracker.record_keystroke(20.0)
        self.assertFalse(tracker.due_probe(21.5))
        self.assertTrue(tracker.due_probe(22.0))
        self.assertFalse(tracker.due_keystroke(24.9))
        self.assertTrue(tracker.due_keystroke(25.0))

    def test_non_dbg_serial_fires_once_wizard_idles(self):
        tracker = self.qb.SilentFallbackTracker(
            initial_delay=20.0, idle_delay=4.0, key_interval=5.0, probe_interval=2.0
        )
        tracker.note_serial("err:(comctl32) line1\n", 18.0)
        self.assertFalse(tracker.due_keystroke(21.5))
        self.assertTrue(tracker.due_keystroke(22.0))

        tracker.record_keystroke(22.0)
        # Even if late err: output prints on serial, probe and second key still fire on schedule.
        tracker.note_serial("err:(comctl32) line1\nerr:(explorer) line2\n", 23.0)
        self.assertTrue(tracker.due_probe(24.0))
        self.assertTrue(tracker.due_keystroke(27.0))

    def test_streaming_or_serial_markers_disable_fallback(self):
        tracker = self.qb.SilentFallbackTracker(
            initial_delay=20.0, idle_delay=4.0, key_interval=5.0, probe_interval=2.0
        )
        tracker.note_serial("line1\n", 19.0)
        tracker.note_serial("line1\nline2\n", 21.0)
        self.assertFalse(tracker.due_keystroke(22.0))

        tracker.note_serial(
            "line1\nline2\nuserinit: LiveCD locale page ready\n",
            22.0,
            has_serial_markers=True,
        )
        self.assertFalse(tracker.due_probe(30.0))
        self.assertFalse(tracker.due_keystroke(30.0))


class DesktopScreenshotDetectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util
        import os

        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        mod_path = os.path.join(repo_root, "tools", "testing", "qemu-boot.py")
        spec = importlib.util.spec_from_file_location("qemu_boot_shot", mod_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls.qb = mod
        cls.repo_root = repo_root

    def test_matches_desktop_with_start_button_png_and_ppm(self):
        import os
        import tempfile
        from PIL import Image

        ref_path = self.qb.DEFAULT_DESKTOP_REFERENCE
        self.assertTrue(os.path.isfile(ref_path))

        with tempfile.TemporaryDirectory() as tmp:
            with Image.open(ref_path) as ref:
                rw, rh = ref.size
                desktop = Image.new("RGB", (800, 600), (58, 110, 165))
                desktop.paste(ref.convert("RGB"), (0, 600 - rh))

                png_path = os.path.join(tmp, "desktop.png")
                ppm_path = os.path.join(tmp, "desktop.ppm")
                desktop.save(png_path, format="PNG")
                desktop.save(ppm_path, format="PPM")
                self.assertTrue(self.qb.is_desktop_screenshot(png_path))
                self.assertTrue(self.qb.is_desktop_screenshot(ppm_path))

                # Small color shift (e.g. 16-bit framebuffer rounding) still passes.
                shifted = desktop.point(lambda c: min(255, max(0, c + 6)))
                shifted_path = os.path.join(tmp, "shifted.png")
                shifted.save(shifted_path, format="PNG")
                self.assertTrue(self.qb.is_desktop_screenshot(shifted_path))

                # Negative screens must not false-positive.
                blue = Image.new("RGB", (800, 600), (58, 110, 165))
                blue_path = os.path.join(tmp, "blue.png")
                blue.save(blue_path, format="PNG")
                self.assertFalse(self.qb.is_desktop_screenshot(blue_path))

                grey = Image.new("RGB", (800, 600), (212, 208, 200))
                grey_path = os.path.join(tmp, "grey.png")
                grey.save(grey_path, format="PNG")
                self.assertFalse(self.qb.is_desktop_screenshot(grey_path))

                small = Image.new("RGB", (rw - 1, rh), (212, 208, 200))
                small_path = os.path.join(tmp, "small.png")
                small.save(small_path, format="PNG")
                self.assertFalse(self.qb.is_desktop_screenshot(small_path))

    def test_missing_files_and_silent_args(self):
        self.assertFalse(self.qb.is_desktop_screenshot("/nonexistent/shot.png"))
        args = self.qb.parse_args(["bootcd.iso", "--silent-delay", "15.5"])
        self.assertEqual(args.silent_delay, 15.5)
        self.assertEqual(args.reference, self.qb.DEFAULT_DESKTOP_REFERENCE)


if __name__ == "__main__":
    unittest.main()


class CoreBootMarkerTest(unittest.TestCase):
    def test_marker_passes(self):
        passed, reason = qemu_boot.classify_core_log(
            "some noise\r\n%s\r\n" % qemu_boot.CORE_SHELL_MARKER)
        self.assertTrue(passed)
        self.assertEqual(reason, "core_shell_reached")

    def test_pending_without_marker(self):
        self.assertEqual(
            qemu_boot.classify_core_log("cmd banner\n", timed_out=False),
            (None, "pending"))

    def test_timeout_without_marker(self):
        passed, reason = qemu_boot.classify_core_log("cmd banner\n",
                                                     timed_out=True)
        self.assertIs(passed, False)
        self.assertEqual(reason, "timeout")

    def test_unattend_gets_marker_and_unattended_setup(self):
        source = "\n".join([
            "[Unattend]",
            "Signature = \"$ReactOS$\"",
            "UnattendSetupEnabled = no",
            "",
            "[Env]",
            "OLD_VALUE=1",
            "",
        ]) + "\n"
        text = qemu_boot.core_test_unattend_text(source)
        self.assertIn("UnattendSetupEnabled = yes", text)
        self.assertNotIn("UnattendSetupEnabled = no", text)
        self.assertNotIn("OLD_VALUE", text)
        self.assertEqual(text.count("[Env]"), 1)
        self.assertIn(qemu_boot.CORE_MARKER_ENV + "=1", text)

    def test_unattend_without_enabled_key_is_still_enabled(self):
        text = qemu_boot.core_test_unattend_text("[Unattend]\nSignature = x\n")
        self.assertIn("UnattendSetupEnabled = yes", text)

    def test_freeldr_ini_boots_setup(self):
        self.assertIn("DefaultOS=Setup", qemu_boot.CORE_FREELOADER_INI)
        self.assertIn("BootType=ReactOSSetup", qemu_boot.CORE_FREELOADER_INI)

    def test_marker_serial_is_a_second_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = qemu_boot.build_qemu_command(
                iso_path="/tmp/bootcd.iso",
                firmware="bios",
                out_dir=tmp,
                serial_log_path="/tmp/serial.log",
                marker_log_path="/tmp/marker.log",
                monitor_sock_path="/tmp/mon.sock",
                use_kvm=False,
            )
            self.assertEqual(cmd.count("-serial"), 2)
            self.assertIn("id=nobleos-marker", " ".join(cmd))
