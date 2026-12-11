#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Boot a NobleOS ISO in QEMU (BIOS or UEFI) and classify serial output
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Boot a NobleOS ISO in QEMU/KVM (or TCG fallback) and check serial output."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

try:
    from PIL import Image
except ImportError:
    Image = None

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from qemu_common import (  # noqa: E402
    DEFAULT_MEMORY,
    DEFAULT_OVMF_CODE,
    DEFAULT_OVMF_VARS,
    DEFAULT_SMP,
    QemuMonitor,
    build_qemu_command,
    choose_monitor_sock_path,
    extract_last_lines,
    kvm_available,
    read_log_text,
    start_qemu,
    stop_qemu,
)

_PILLOW_WARNED = False


def _warn_no_pillow():
    """Say once that screenshot detection is off: non-DBG builds can't pass."""
    global _PILLOW_WARNED
    if not _PILLOW_WARNED:
        _PILLOW_WARNED = True
        print("warning: Pillow (python3-pil) is not installed; screenshot "
              "desktop detection is disabled, so builds without DBG serial "
              "markers cannot pass", file=sys.stderr)


DEFAULT_TIMEOUT = 600
SCREENSHOT_INTERVAL = 30.0
POST_DESKTOP_DELAY = 2.0
DEFAULT_DESKTOP_MARKER = "Explorer desktop ready"
CORE_SHELL_MARKER = "NobleOS_core_shell_ready"
CORE_LIVE_MARKER_FILE = "NOBLTEST"
DEFAULT_DESKTOP_REFERENCE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "reference", "start_button.png"
)
DESKTOP_REF_MATCH_THRESHOLD = 0.95
DESKTOP_PIXEL_TOLERANCE = 16
# Temporary Phase 1 fallback for non-DBG builds (silent desktop serial);
# Phase 2 replaces this with an in-OS startup test printing to serial.
SILENT_PROBE_INITIAL_DELAY = 20.0
SILENT_PROBE_IDLE_DELAY = 4.0
SILENT_PROBE_INTERVAL = 2.0

FAILURE_MARKERS = (
    ("*** Fatal System Error", "fatal_system_error"),
    ("Assertion failed", "assertion_failed"),
    ("connect a debugger", "kd_connect_debugger"),
)


def classify_log(text, desktop_marker=DEFAULT_DESKTOP_MARKER, timed_out=False):
    """Classify a serial log into (passed, reason).

    Returns:
        (True, "desktop_reached") on desktop marker match,
        (False, <failure_reason>) on fatal/assertion/KD/timeout,
        (None, "pending") if none of the terminal markers are present yet.
    """
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        lower_line = line.lower()
        for pattern, reason in FAILURE_MARKERS:
            if pattern.lower() in lower_line:
                return False, reason
        if desktop_marker and desktop_marker in line:
            return True, "desktop_reached"

    if timed_out:
        return False, "timeout"
    return None, "pending"


def classify_core_log(text, marker=CORE_SHELL_MARKER, timed_out=False):
    """Classify the core COM2 marker log into (passed, reason).

    The marker is written by the shell's AutoRun script when the test-only
    NOBLTEST file is present, so it only appears after the live system has
    logged on and started cmd.exe. Kernel failures are read from the separate
    COM1 log by the caller.
    """
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if marker and marker in line:
            return True, "core_shell_reached"
    if timed_out:
        return False, "timeout"
    return None, "pending"


def make_core_marker_iso(out_dir):
    """Build a tiny CD holding the live-shell marker file.

    It is attached as a second CD-ROM. This is test-only data: a normal
    install never sees it, and the bootcd itself is used unmodified.
    """
    if shutil.which("xorriso") is None:
        raise RuntimeError("xorriso is required to build the core test CD")
    source_dir = os.path.join(out_dir, "marker-cd")
    os.makedirs(source_dir, exist_ok=True)
    with open(os.path.join(source_dir, CORE_LIVE_MARKER_FILE), "w",
              encoding="utf-8") as f:
        f.write("1\n")
    marker_iso = os.path.join(out_dir, "nobleos-marker.iso")
    subprocess.run(
        ["xorriso", "-as", "mkisofs", "-quiet", "-o", marker_iso, source_dir],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    return marker_iso


def run_core_live_boot_test(args):
    """Boot the core live image and wait for the shell marker.

    Both firmwares use this path: the live system is never installed, and the
    marker proves that boot, logon, userinit and the shell session that the
    core profile configures all work.
    """
    iso_path = os.path.abspath(args.iso)
    if not os.path.isfile(iso_path):
        print(f"ISO not found: {iso_path}", file=sys.stderr)
        return 1
    if args.firmware == "uefi":
        for path in (args.ovmf_code, args.ovmf_vars):
            if not os.path.isfile(path):
                print(f"OVMF file not found: {path}", file=sys.stderr)
                return 1

    if args.out:
        out_dir = os.path.abspath(args.out)
        os.makedirs(out_dir, exist_ok=True)
    else:
        out_dir = tempfile.mkdtemp(prefix=f"qemu-boot-core-live-{args.firmware}-")

    try:
        marker_iso = make_core_marker_iso(out_dir)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as e:
        print(f"error: cannot prepare the core test CD: {e}", file=sys.stderr)
        return 2

    serial_path = os.path.join(out_dir, "serial.log")
    marker_path = os.path.join(out_dir, "marker.log")
    for path in (serial_path, marker_path):
        if os.path.exists(path):
            os.unlink(path)

    monitor_path, cleanup_sock = choose_monitor_sock_path(out_dir)
    if os.path.exists(monitor_path):
        os.unlink(monitor_path)
    command = build_qemu_command(
        iso_path=iso_path,
        firmware=args.firmware,
        out_dir=out_dir,
        serial_log_path=serial_path,
        monitor_sock_path=monitor_path,
        smp=args.smp,
        memory=args.memory,
        ovmf_code=args.ovmf_code,
        ovmf_vars=args.ovmf_vars,
        boot="d",
        marker_log_path=marker_path,
        extra_iso_path=marker_iso,
    )

    stderr_path = os.path.join(out_dir, "qemu.stderr.log")
    proc, stderr_file = start_qemu(command, stderr_path)
    monitor = QemuMonitor(monitor_path)
    monitor.connect(timeout=10.0)
    start_time = time.monotonic()
    passed = False
    reason = "timeout"
    last_text = ""

    try:
        while True:
            elapsed = time.monotonic() - start_time
            text = read_log_text(serial_path)
            complete_end = text.rfind("\n")
            complete_text = text[:complete_end + 1] if complete_end != -1 else ""
            last_text = complete_text

            status, match_reason = classify_log(
                complete_text, desktop_marker=None, timed_out=False)
            if status is False:
                reason = match_reason
                break
            status, _ = classify_core_log(
                complete_text + "\n" + read_log_text(marker_path),
                timed_out=False)
            if status is True:
                passed = True
                reason = "core_shell_reached"
                break

            exit_code = proc.poll()
            if exit_code is not None:
                reason = f"qemu_exited_{exit_code}"
                break
            if elapsed >= args.timeout:
                reason = "timeout"
                break
            time.sleep(0.25)
    finally:
        stop_qemu(proc, monitor)
        stderr_file.close()
        if cleanup_sock and os.path.exists(monitor_path):
            os.unlink(monitor_path)

    total_seconds = time.monotonic() - start_time
    result = {
        "pass": passed,
        "reason": reason,
        "seconds": round(total_seconds, 2),
        "profile": "core",
        "firmware": args.firmware,
        "mode": "live",
        "iso": iso_path,
        "marker_iso": marker_iso,
        "marker": CORE_SHELL_MARKER,
        "command": command,
        "serial_log": serial_path,
        "marker_log": marker_path,
    }
    if not passed:
        result["last_lines"] = extract_last_lines(last_text)
    result_path = os.path.join(out_dir, "result.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps(result))
    return 0 if passed else 1


def is_desktop_screenshot(
    image_path,
    reference_path=DEFAULT_DESKTOP_REFERENCE,
    threshold=DESKTOP_REF_MATCH_THRESHOLD,
    pixel_tolerance=DESKTOP_PIXEL_TOLERANCE,
):
    """Return True if a boot screenshot displays the Explorer Start button.

    Phase 1 non-DBG builds compile out the 'Explorer desktop ready' serial
    marker; matching the bottom-left Start button crop detects desktop arrival
    independently of serial markers or PaintDesktopVersion watermarks.
    """
    if Image is None:
        _warn_no_pillow()
        return False
    if not image_path or not reference_path:
        return False
    if not os.path.isfile(image_path) or not os.path.isfile(reference_path):
        return False
    try:
        with Image.open(image_path) as img, Image.open(reference_path) as ref:
            ref_rgb = ref.convert("RGB")
            ref_w, ref_h = ref_rgb.size
            img_w, img_h = img.size
            if img_w < ref_w or img_h < ref_h or ref_w == 0 or ref_h == 0:
                return False
            crop_rgb = img.convert("RGB").crop((0, img_h - ref_h, ref_w, img_h))
            crop_bytes = crop_rgb.tobytes()
            ref_bytes = ref_rgb.tobytes()
    except OSError:
        return False

    total_pixels = ref_w * ref_h
    matched = 0
    for idx in range(0, len(ref_bytes), 3):
        if (
            abs(crop_bytes[idx] - ref_bytes[idx]) <= pixel_tolerance
            and abs(crop_bytes[idx + 1] - ref_bytes[idx + 1]) <= pixel_tolerance
            and abs(crop_bytes[idx + 2] - ref_bytes[idx + 2]) <= pixel_tolerance
        ):
            matched += 1
    return (matched / total_pixels) >= threshold


class SilentFallbackTracker:
    """Schedule desktop screenshot probes when DBG serial markers are absent.

    Non-DBG builds compile out the desktop serial marker, so the only sign
    that Explorer has started is the screen itself. Once the boot has stopped
    writing to serial for long enough, probe the screen at a fixed interval.
    """

    def __init__(
        self,
        initial_delay=SILENT_PROBE_INITIAL_DELAY,
        idle_delay=SILENT_PROBE_IDLE_DELAY,
        probe_interval=SILENT_PROBE_INTERVAL,
    ):
        self.initial_delay = initial_delay
        self.idle_delay = idle_delay
        self.probe_interval = probe_interval
        self._last_serial_len = 0
        self._last_serial_change_at = 0.0
        self._next_probe_at = None

    def note_serial(self, complete_text, elapsed):
        cur_len = len(complete_text)
        if cur_len != self._last_serial_len:
            self._last_serial_len = cur_len
            self._last_serial_change_at = elapsed

    def is_silent(self, elapsed):
        return (
            elapsed >= self.initial_delay
            and (elapsed - self._last_serial_change_at) >= self.idle_delay
        )

    def due_probe(self, elapsed):
        if not self.is_silent(elapsed):
            return False
        return self._next_probe_at is None or elapsed >= self._next_probe_at

    def record_probe(self, elapsed):
        self._next_probe_at = elapsed + self.probe_interval


class ScreenshotQemuMonitor(QemuMonitor):
    """QEMU monitor that can also grab a screenshot."""

    def screendump(self, ppm_path):
        """Capture a screenshot via QEMU HMP `screendump`, converting to PNG if Pillow exists."""
        if not self.command(f"screendump {ppm_path}", timeout=10.0):
            return None
        if not os.path.exists(ppm_path) or os.path.getsize(ppm_path) == 0:
            return None
        if Image is not None:
            png_path = os.path.splitext(ppm_path)[0] + ".png"
            try:
                with Image.open(ppm_path) as img:
                    img.save(png_path, format="PNG")
                os.remove(ppm_path)
                return png_path
            except OSError:
                return ppm_path
        return ppm_path


def write_result(out_dir, passed, reason, elapsed, last_lines, command=None):
    result = {
        "pass": bool(passed),
        "reason": reason,
        "seconds": round(elapsed, 2),
        "command": command,
        "last_lines": last_lines,
    }
    result_path = os.path.join(out_dir, "result.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    return result_path, result


def run_boot_test(args):
    iso_path = os.path.abspath(args.iso)
    if not os.path.isfile(iso_path):
        print(f"ISO not found: {iso_path}", file=sys.stderr)
        return 1

    if args.firmware == "uefi":
        for path in (args.ovmf_code, args.ovmf_vars):
            if not os.path.isfile(path):
                print(f"OVMF file not found: {path}", file=sys.stderr)
                return 1

    if args.out:
        out_dir = os.path.abspath(args.out)
        os.makedirs(out_dir, exist_ok=True)
    else:
        out_dir = tempfile.mkdtemp(prefix=f"qemu-boot-{args.firmware}-")

    serial_log_path = os.path.join(out_dir, "serial.log")
    if os.path.exists(serial_log_path):
        os.unlink(serial_log_path)

    monitor_sock_path, cleanup_sock = choose_monitor_sock_path(out_dir)
    if os.path.exists(monitor_sock_path):
        os.unlink(monitor_sock_path)

    cmd = build_qemu_command(
        iso_path=iso_path,
        firmware=args.firmware,
        out_dir=out_dir,
        serial_log_path=serial_log_path,
        monitor_sock_path=monitor_sock_path,
        smp=args.smp,
        memory=args.memory,
        ovmf_code=args.ovmf_code,
        ovmf_vars=args.ovmf_vars,
    )

    qemu_stderr_path = os.path.join(out_dir, "qemu.stderr.log")
    proc, stderr_file = start_qemu(cmd, qemu_stderr_path)
    monitor = ScreenshotQemuMonitor(monitor_sock_path)

    start_time = time.monotonic()
    next_shot_at = args.screenshot_interval
    shot_index = 0
    passed = False
    reason = "timeout"
    desktop_seen_at = None
    desktop_reason = "desktop_reached"
    silent_tracker = SilentFallbackTracker(initial_delay=args.silent_delay)
    probe_shot_path = None

    try:
        monitor.connect(timeout=10.0)
        while True:
            elapsed = time.monotonic() - start_time
            text = read_log_text(serial_log_path)
            complete_end = text.rfind("\n")
            complete_text = text[:complete_end + 1] if complete_end != -1 else ""

            status, match_reason = classify_log(
                complete_text,
                desktop_marker=args.marker,
                timed_out=False,
            )
            if status is False:
                passed = False
                reason = match_reason
                monitor.screendump(os.path.join(out_dir, "screenshot_final.ppm"))
                break
            if status is True:
                desktop_reason = match_reason
                if desktop_seen_at is None:
                    desktop_seen_at = elapsed
            if desktop_seen_at is not None:
                if elapsed - desktop_seen_at >= POST_DESKTOP_DELAY:
                    passed = True
                    reason = desktop_reason
                    monitor.screendump(os.path.join(out_dir, "screenshot_final.ppm"))
                    break

            silent_tracker.note_serial(complete_text, elapsed)
            if desktop_seen_at is None and status is None:
                if silent_tracker.due_probe(elapsed):
                    probe_shot_path = monitor.screendump(
                        os.path.join(out_dir, "screenshot_probe.ppm")
                    )
                    if probe_shot_path and is_desktop_screenshot(
                        probe_shot_path, reference_path=args.reference
                    ):
                        desktop_seen_at = elapsed
                        desktop_reason = "desktop_reached_screenshot"
                    else:
                        silent_tracker.record_probe(elapsed)

            if elapsed >= next_shot_at and proc.poll() is None:
                shot_index += 1
                shot_name = f"screenshot_{shot_index:03d}_{int(elapsed):04d}s.ppm"
                monitor.screendump(os.path.join(out_dir, shot_name))
                next_shot_at += args.screenshot_interval

            exit_code = proc.poll()
            if exit_code is not None:
                text = read_log_text(serial_log_path)
                status, match_reason = classify_log(
                    text,
                    desktop_marker=args.marker,
                    timed_out=False,
                )
                if status is not None:
                    passed = status
                    reason = match_reason
                else:
                    passed = False
                    reason = f"qemu_exited_{exit_code}"
                break

            if elapsed >= args.timeout:
                final_shot = monitor.screendump(os.path.join(out_dir, "screenshot_final.ppm"))
                stop_qemu(proc, monitor)
                text = read_log_text(serial_log_path)
                status, match_reason = classify_log(
                    text,
                    desktop_marker=args.marker,
                    timed_out=True,
                )
                if match_reason == "timeout" and final_shot and is_desktop_screenshot(
                    final_shot, reference_path=args.reference
                ):
                    passed = True
                    reason = "desktop_reached_screenshot"
                else:
                    passed = bool(status)
                    reason = match_reason
                break

            time.sleep(0.25)
    finally:
        stop_qemu(proc, monitor)
        stderr_file.close()
        if cleanup_sock and os.path.exists(monitor_sock_path):
            os.unlink(monitor_sock_path)
        if probe_shot_path and os.path.exists(probe_shot_path):
            os.unlink(probe_shot_path)

    total_seconds = time.monotonic() - start_time
    final_text = read_log_text(serial_log_path)
    last_lines = extract_last_lines(final_text, limit=50)
    _, result = write_result(out_dir, passed, reason, total_seconds, last_lines,
                             command=cmd)
    print(json.dumps(result))
    return 0 if passed else 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Boot a NobleOS ISO in QEMU and check serial output.")
    parser.add_argument(
        "--profile",
        choices=("core", "desktop"),
        default="desktop",
        help="Build profile of the ISO: core boots the live image and waits "
             "for the core shell marker; desktop keeps the Explorer detection "
             "(default: desktop)",
    )
    parser.add_argument("iso", help="Path to the ISO image (e.g. bootcd.iso)")
    parser.add_argument(
        "--firmware",
        choices=("bios", "uefi"),
        default="bios",
        help="Firmware mode: bios (SeaBIOS) or uefi (OVMF)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"Timeout in seconds (default: {DEFAULT_TIMEOUT})",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Output directory for serial.log, screenshots, and result.json",
    )
    parser.add_argument(
        "--smp",
        type=int,
        default=DEFAULT_SMP,
        help=f"Number of vCPUs (default: {DEFAULT_SMP})",
    )
    parser.add_argument(
        "--memory",
        type=int,
        default=DEFAULT_MEMORY,
        help=f"Guest memory in MiB (default: {DEFAULT_MEMORY})",
    )
    parser.add_argument(
        "--marker",
        default=DEFAULT_DESKTOP_MARKER,
        help="Serial log marker indicating explorer desktop startup",
    )
    parser.add_argument(
        "--screenshot-interval",
        type=float,
        default=SCREENSHOT_INTERVAL,
        help=f"Screenshot interval in seconds (default: {SCREENSHOT_INTERVAL})",
    )
    parser.add_argument(
        "--ovmf-code",
        default=DEFAULT_OVMF_CODE,
        help=f"Path to OVMF_CODE_4M.fd (default: {DEFAULT_OVMF_CODE})",
    )
    parser.add_argument(
        "--ovmf-vars",
        default=DEFAULT_OVMF_VARS,
        help=f"Path to OVMF_VARS_4M.fd (default: {DEFAULT_OVMF_VARS})",
    )
    parser.add_argument(
        "--reference",
        default=DEFAULT_DESKTOP_REFERENCE,
        help="Path to desktop Start-button reference image for silent-serial fallback",
    )
    parser.add_argument(
        "--silent-delay",
        type=float,
        default=SILENT_PROBE_INITIAL_DELAY,
        help=f"Delay in seconds before screenshot probes when serial markers are absent (default: {SILENT_PROBE_INITIAL_DELAY})",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.profile == "core":
        # Both firmwares boot the live image and look for the same shell
        # marker; nothing installs any more.
        return run_core_live_boot_test(args)
    return run_boot_test(args)


if __name__ == "__main__":
    sys.exit(main())
