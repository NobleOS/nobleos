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
import re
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
WIZARD_KEY_DELAY = 1.5
POST_DESKTOP_DELAY = 2.0
DEFAULT_DESKTOP_MARKER = "Explorer desktop ready"
CORE_SHELL_MARKER = "NobleOS_core_shell_ready"
CORE_MARKER_ENV = "NOBLEOS_TEST_MARKER"
CORE_LIVE_MARKER_FILE = "NOBLTEST"
CORE_MAX_SETUP_BOOTS = 4
CORE_POST_MARKER_DELAY = 1.0
# freeldr.ini for the core test boot: boot the Setup entry (the normal bootcd
# defaults to the live image, which has no logon and no RunOnce).
CORE_FREELOADER_INI = """[FREELOADER]
DefaultOS=Setup
TimeOut=0

[Display]
TitleText=NobleOS core profile test
MinimalUI=Yes

[Operating Systems]
Setup="Setup"

[Setup]
BootType=ReactOSSetup
"""
DEFAULT_DESKTOP_REFERENCE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "reference", "start_button.png"
)
DESKTOP_REF_MATCH_THRESHOLD = 0.95
DESKTOP_PIXEL_TOLERANCE = 16
# Temporary Phase 1 fallback for non-DBG builds (silent wizard/desktop serial);
# Phase 2 replaces this with an in-OS startup test printing to serial.
SILENT_WIZARD_INITIAL_DELAY = 20.0
SILENT_WIZARD_IDLE_DELAY = 4.0
SILENT_WIZARD_KEY_INTERVAL = 5.0
SILENT_WIZARD_PROBE_INTERVAL = 2.0

WIZARD_PROMPT_KEYS = (
    ("userinit: LiveCD locale page ready", "sendkey ret"),
    ("userinit: LiveCD start page ready", "sendkey ret"),
)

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

    The marker is written by the first-logon command that the test unattend
    places in the machine RunOnce key, so it only appears after the core
    system has logged on and started cmd.exe. Kernel failures are read from
    the separate COM1 log by the caller.
    """
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if marker and marker in line:
            return True, "core_shell_reached"
    if timed_out:
        return False, "timeout"
    return None, "pending"


def core_test_unattend_text(text):
    """Return the bootcd unattend with the core test marker installed.

    Unattended setup must be enabled for the [Env] section to be processed.
    The environment value gates the marker in cmd.exe's AutoRun script, so it
    appears only after the first logon starts the shell. It is injected into
    the ISO by the harness, so it is not part of a normal install.
    """
    lines = text.splitlines()
    enabled = False
    for index, line in enumerate(lines):
        if re.match(r"^\s*UnattendSetupEnabled\s*=", line, re.IGNORECASE):
            lines[index] = "UnattendSetupEnabled = yes"
            enabled = True
            break
    if not enabled:
        for index, line in enumerate(lines):
            if line.strip().lower() == "[unattend]":
                lines.insert(index + 1, "UnattendSetupEnabled = yes")
                break

    # Drop an existing [Env] section, then add the marker switch as the only
    # entry so a file from another test configuration cannot interfere.
    kept = []
    skipping = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            skipping = stripped.lower() == "[env]"
        if not skipping:
            kept.append(line)

    kept.extend(["", "[Env]", CORE_MARKER_ENV + "=1"])
    return "\n".join(kept) + "\n"


def _find_iso_unattend_path(iso):
    """Return the ISO path of the unattend.inf that setup reads."""
    found = subprocess.run(
        ["xorriso", "-indev", iso, "-find", "/", "-name", "unattend.inf",
         "-exec", "echo"],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True,
    ).stdout
    for line in found.splitlines():
        path = line.strip().strip("'")
        if path.endswith("/unattend.inf"):
            return path
    raise RuntimeError("no unattend.inf found on %s" % iso)


def make_core_test_iso(iso, out_dir):
    """Copy the bootcd with a core test unattend and a Setup-only freeldr.ini."""
    if shutil.which("xorriso") is None:
        raise RuntimeError("xorriso is required to build the core test ISO")

    unattend_path = _find_iso_unattend_path(iso)
    extracted = os.path.join(out_dir, "unattend.inf")
    if os.path.exists(extracted):
        os.unlink(extracted)
    subprocess.run(
        ["xorriso", "-osirrox", "on", "-indev", iso,
         "-extract", unattend_path, extracted],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    with open(extracted, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    patched = os.path.join(out_dir, "unattend-core.inf")
    with open(patched, "w", encoding="utf-8") as f:
        f.write(core_test_unattend_text(text))

    freeldr = os.path.join(out_dir, "freeldr.ini")
    with open(freeldr, "w", encoding="utf-8") as f:
        f.write(CORE_FREELOADER_INI)

    test_iso = os.path.join(out_dir, "bootcd-core-test.iso")
    subprocess.run(
        ["xorriso", "-indev", iso, "-outdev", test_iso,
         "-overwrite", "on", "-boot_image", "any", "keep",
         "-map", patched, unattend_path,
         "-map", freeldr, "/freeldr.ini",
         "-return_with", "SORRY", "0", "-commit", "-end"],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    return test_iso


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

    Used for UEFI, where setup cannot install a system, and as the common
    Debug/Release check of the shell session that the profile configures.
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
    tracker = SilentFallbackTracker(initial_delay=args.silent_delay)
    prompt_seen_at = {}
    prompt_sent = set()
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

            for prompt_marker, monitor_cmd in WIZARD_PROMPT_KEYS:
                if prompt_marker not in prompt_sent and prompt_marker in complete_text:
                    if prompt_marker not in prompt_seen_at:
                        prompt_seen_at[prompt_marker] = elapsed
                    if elapsed - prompt_seen_at[prompt_marker] >= WIZARD_KEY_DELAY:
                        if monitor.command(monitor_cmd):
                            prompt_sent.add(prompt_marker)

            tracker.note_serial(
                complete_text, elapsed,
                has_serial_markers=bool(prompt_seen_at))
            if not prompt_seen_at and tracker.due_keystroke(elapsed):
                if monitor.command("sendkey ret"):
                    tracker.record_keystroke(elapsed)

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
    """Schedule timer-driven wizard Enter keystrokes and desktop probes when
    DBG serial markers are absent (Phase 1 non-DBG workaround)."""

    def __init__(
        self,
        initial_delay=SILENT_WIZARD_INITIAL_DELAY,
        idle_delay=SILENT_WIZARD_IDLE_DELAY,
        key_interval=SILENT_WIZARD_KEY_INTERVAL,
        probe_interval=SILENT_WIZARD_PROBE_INTERVAL,
    ):
        self.initial_delay = initial_delay
        self.idle_delay = idle_delay
        self.key_interval = key_interval
        self.probe_interval = probe_interval
        self._last_serial_len = 0
        self._last_serial_change_at = 0.0
        self._last_key_at = None
        self._next_probe_at = None
        self._serial_markers_seen = False

    def note_serial(self, complete_text, elapsed, has_serial_markers=False):
        if has_serial_markers:
            self._serial_markers_seen = True
        cur_len = len(complete_text)
        if cur_len != self._last_serial_len:
            self._last_serial_len = cur_len
            self._last_serial_change_at = elapsed

    def is_silent(self, elapsed):
        return (
            not self._serial_markers_seen
            and elapsed >= self.initial_delay
            and (elapsed - self._last_serial_change_at) >= self.idle_delay
        )

    def due_probe(self, elapsed):
        if self._serial_markers_seen:
            return False
        if self._last_key_at is None and not self.is_silent(elapsed):
            return False
        return self._next_probe_at is None or elapsed >= self._next_probe_at

    def due_keystroke(self, elapsed):
        if self._serial_markers_seen:
            return False
        if self._last_key_at is None:
            return self.is_silent(elapsed)
        return (elapsed - self._last_key_at) >= self.key_interval

    def record_keystroke(self, elapsed):
        self._last_key_at = elapsed
        self._next_probe_at = elapsed + self.probe_interval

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
    prompt_seen_at = {}
    prompt_sent = set()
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

            for prompt_marker, monitor_cmd in WIZARD_PROMPT_KEYS:
                if prompt_marker not in prompt_sent and prompt_marker in complete_text:
                    if prompt_marker not in prompt_seen_at:
                        prompt_seen_at[prompt_marker] = elapsed
                    if elapsed - prompt_seen_at[prompt_marker] >= WIZARD_KEY_DELAY:
                        if monitor.command(monitor_cmd):
                            prompt_sent.add(prompt_marker)

            silent_tracker.note_serial(
                complete_text,
                elapsed,
                has_serial_markers=bool(prompt_seen_at or status is not None),
            )
            if desktop_seen_at is None and status is None and not prompt_seen_at:
                if silent_tracker.due_probe(elapsed) or silent_tracker.due_keystroke(elapsed):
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
                        if silent_tracker.due_keystroke(elapsed):
                            if monitor.command("sendkey ret"):
                                silent_tracker.record_keystroke(elapsed)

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


def _core_make_command(args, out_dir, serial_path, marker_path, monitor_path,
                       iso_path, disk_path, boot, serial_append, ovmf_vars):
    return build_qemu_command(
        iso_path=iso_path,
        firmware=args.firmware,
        out_dir=out_dir,
        serial_log_path=serial_path,
        monitor_sock_path=monitor_path,
        smp=args.smp,
        memory=args.memory,
        ovmf_code=args.ovmf_code,
        ovmf_vars=ovmf_vars,
        disk_path=disk_path,
        boot=boot,
        serial_append=serial_append,
        marker_log_path=marker_path,
    )


def run_core_boot_test(args):
    """Install the core bootcd unattended and wait for the shell marker.

    Two phases, like the regression harness: install from the (patched) bootcd
    to a fresh disk, then boot the disk until the first-logon command writes
    the core shell marker to COM2. The marker comes from the shell session
    after logon and proves that setup, autologon, winlogon, userinit and
    cmd.exe all work.
    """
    iso_path = os.path.abspath(args.iso)
    if not os.path.isfile(iso_path):
        print(f"ISO not found: {iso_path}", file=sys.stderr)
        return 1
    if shutil.which("xorriso") is None or shutil.which("qemu-img") is None:
        print("error: the core profile boot needs xorriso and qemu-img",
              file=sys.stderr)
        return 2
    if args.firmware == "uefi":
        for path in (args.ovmf_code, args.ovmf_vars):
            if not os.path.isfile(path):
                print(f"OVMF file not found: {path}", file=sys.stderr)
                return 1

    if args.out:
        out_dir = os.path.abspath(args.out)
        os.makedirs(out_dir, exist_ok=True)
    else:
        out_dir = tempfile.mkdtemp(prefix=f"qemu-boot-core-{args.firmware}-")

    try:
        test_iso = make_core_test_iso(iso_path, out_dir)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as e:
        print(f"error: cannot prepare the core test ISO: {e}", file=sys.stderr)
        return 2

    disk_path = os.path.join(out_dir, "disk.qcow2")
    if os.path.exists(disk_path):
        os.unlink(disk_path)
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", disk_path, "8G"],
        check=True, stdout=subprocess.DEVNULL,
    )

    serial_path = os.path.join(out_dir, "serial.log")
    marker_path = os.path.join(out_dir, "marker.log")
    for path in (serial_path, marker_path):
        if os.path.exists(path):
            os.unlink(path)

    start_time = time.monotonic()
    deadline = start_time + args.timeout
    phases = {}
    boots = 0
    ovmf_vars = args.ovmf_vars
    last_command = []
    failure_reason = None

    # Phase 1: unattended install from the CD. The guest reboots when the
    # first stage is done and -no-reboot makes QEMU exit.
    monitor_path, cleanup_sock = choose_monitor_sock_path(out_dir)
    if os.path.exists(monitor_path):
        os.unlink(monitor_path)
    command = _core_make_command(
        args, out_dir, serial_path, marker_path, monitor_path,
        test_iso, disk_path, "d", False, ovmf_vars)
    last_command = command
    stderr_path = os.path.join(out_dir, "qemu-install.stderr.log")
    proc, stderr_file = start_qemu(command, stderr_path)
    monitor = QemuMonitor(monitor_path)
    monitor.connect(timeout=10.0)
    phase_start = time.monotonic()
    try:
        while True:
            elapsed = time.monotonic() - start_time
            status, reason = classify_log(
                read_log_text(serial_path), desktop_marker=None,
                timed_out=False)
            if status is False:
                failure_reason = "install_" + reason
                break
            exit_code = proc.poll()
            if exit_code is not None:
                if exit_code != 0:
                    failure_reason = "install_qemu_exited_%d" % exit_code
                break
            if elapsed >= args.timeout:
                failure_reason = "install_timeout"
                break
            time.sleep(0.25)
    finally:
        stop_qemu(proc, monitor)
        stderr_file.close()
        if cleanup_sock and os.path.exists(monitor_path):
            os.unlink(monitor_path)
    phases["install"] = round(time.monotonic() - phase_start, 2)
    if args.firmware == "uefi":
        ovmf_vars = os.path.join(out_dir, "OVMF_VARS_4M.fd")

    # Phase 2: boot the installed system. The second-stage setup may reboot
    # once more; keep booting the disk until the marker or a failure. Only
    # output written after the install phase is examined, so a message from
    # setup cannot be mistaken for a failure of the installed system.
    serial_offset = os.path.getsize(serial_path) if os.path.exists(serial_path) else 0
    if failure_reason is None:
        setup_boots = 0
        phase_start = time.monotonic()
        while setup_boots < CORE_MAX_SETUP_BOOTS:
            if time.monotonic() >= deadline:
                failure_reason = "timeout"
                break
            setup_boots += 1
            boots += 1
            monitor_path, cleanup_sock = choose_monitor_sock_path(out_dir)
            if os.path.exists(monitor_path):
                os.unlink(monitor_path)
            command = _core_make_command(
                args, out_dir, serial_path, marker_path, monitor_path,
                None, disk_path, "c", True, ovmf_vars)
            last_command = command
            stderr_path = os.path.join(
                out_dir, "qemu-boot-%02d.stderr.log" % boots)
            proc, stderr_file = start_qemu(command, stderr_path)
            monitor = QemuMonitor(monitor_path)
            monitor.connect(timeout=10.0)
            boot_reason = None
            marker_seen_at = None
            try:
                while True:
                    now = time.monotonic()
                    kernel_text = ""
                    if os.path.exists(serial_path):
                        size = os.path.getsize(serial_path)
                        if size > serial_offset:
                            with open(serial_path, "rb") as serial_file:
                                serial_file.seek(serial_offset)
                                kernel_text = serial_file.read(
                                    size - serial_offset).decode(
                                        "utf-8", "replace")
                            serial_offset = size
                    if marker_seen_at is None:
                        # COM2 is the marker port when the guest has it; new
                        # COM1 output is the fallback (the same line).
                        status, _ = classify_core_log(
                            kernel_text + "\n" + read_log_text(marker_path),
                            timed_out=False)
                        if status is True:
                            marker_seen_at = now
                    kernel_status, kernel_reason = classify_log(
                        kernel_text, desktop_marker=None,
                        timed_out=False)
                    if kernel_status is False:
                        boot_reason = kernel_reason
                        break
                    if marker_seen_at is not None:
                        if now - marker_seen_at >= CORE_POST_MARKER_DELAY:
                            break
                    exit_code = proc.poll()
                    if exit_code is not None:
                        boot_reason = "exited" if exit_code == 0 else (
                            "qemu_exited_%d" % exit_code)
                        break
                    if now >= deadline:
                        boot_reason = "timeout"
                        break
                    time.sleep(0.25)
            finally:
                stop_qemu(proc, monitor)
                stderr_file.close()
                if cleanup_sock and os.path.exists(monitor_path):
                    os.unlink(monitor_path)

            if marker_seen_at is not None:
                break
            if boot_reason == "exited":
                # Second-stage setup asked for another boot.
                continue
            failure_reason = "boot_" + (boot_reason or "unknown")
            break
        phases["boot"] = round(time.monotonic() - phase_start, 2)

    passed = failure_reason is None
    total_seconds = time.monotonic() - start_time
    result = {
        "pass": passed,
        "reason": "core_shell_reached" if passed else failure_reason,
        "seconds": round(total_seconds, 2),
        "profile": "core",
        "firmware": args.firmware,
        "phases": phases,
        "boots": boots,
        "iso": iso_path,
        "test_iso": test_iso,
        "disk": disk_path,
        "marker": CORE_SHELL_MARKER,
        "command": last_command,
        "serial_log": serial_path,
        "marker_log": marker_path,
    }
    if not passed:
        result["last_lines"] = extract_last_lines(
            read_log_text(serial_path))
        result["last_marker_lines"] = extract_last_lines(
            read_log_text(marker_path), limit=10)
    result_path = os.path.join(out_dir, "result.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps(result))
    return 0 if passed else 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Boot a NobleOS ISO in QEMU and check serial output.")
    parser.add_argument(
        "--profile",
        choices=("core", "desktop"),
        default="desktop",
        help="Build profile of the ISO: core installs to a disk and waits for "
             "the core shell marker; desktop keeps the Explorer detection "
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
        default=SILENT_WIZARD_INITIAL_DELAY,
        help=f"Delay in seconds before timer-driven wizard keystrokes when serial markers are absent (default: {SILENT_WIZARD_INITIAL_DELAY})",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.profile == "core":
        if args.firmware == "uefi":
            # Setup has no UEFI/GPT installation path, so the UEFI check
            # boots the live image and looks for the same shell marker.
            return run_core_live_boot_test(args)
        return run_core_boot_test(args)
    return run_boot_test(args)


if __name__ == "__main__":
    sys.exit(main())
