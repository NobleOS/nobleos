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
import socket
import subprocess
import sys
import tempfile
import time

try:
    from PIL import Image
except ImportError:
    Image = None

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
DEFAULT_SMP = 2
DEFAULT_MEMORY = 2048
SCREENSHOT_INTERVAL = 30.0
WIZARD_KEY_DELAY = 1.5
POST_DESKTOP_DELAY = 2.0
DEFAULT_OVMF_CODE = "/usr/share/OVMF/OVMF_CODE_4M.fd"
DEFAULT_OVMF_VARS = "/usr/share/OVMF/OVMF_VARS_4M.fd"
DEFAULT_DESKTOP_MARKER = "Explorer desktop ready"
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


def extract_last_lines(text, limit=50):
    """Return the last `limit` lines of `text` without trailing CRs."""
    lines = [line.rstrip("\r") for line in text.splitlines()]
    if len(lines) > limit:
        return lines[-limit:]
    return lines


def kvm_available(kvm_path="/dev/kvm"):
    """Return True if /dev/kvm exists and is readable/writable by this process."""
    return os.path.exists(kvm_path) and os.access(kvm_path, os.R_OK | os.W_OK)


def build_qemu_command(
    iso_path,
    firmware,
    out_dir,
    serial_log_path,
    monitor_sock_path,
    smp=DEFAULT_SMP,
    memory=DEFAULT_MEMORY,
    ovmf_code=DEFAULT_OVMF_CODE,
    ovmf_vars=DEFAULT_OVMF_VARS,
    use_kvm=None,
):
    """Build the qemu-system-x86_64 command line for BIOS or UEFI boot."""
    if use_kvm is None:
        use_kvm = kvm_available()

    cmd = ["qemu-system-x86_64"]

    if firmware == "uefi":
        vars_copy = os.path.join(out_dir, "OVMF_VARS_4M.fd")
        shutil.copyfile(ovmf_vars, vars_copy)
        os.chmod(vars_copy, 0o644)
        cmd.extend([
            "-machine", "q35",
            "-drive", f"if=pflash,format=raw,readonly=on,file={ovmf_code}",
            "-drive", f"if=pflash,format=raw,file={vars_copy}",
        ])
    elif firmware != "bios":
        raise ValueError(f"Unsupported firmware: {firmware}")

    if use_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    else:
        cmd.extend(["-cpu", "max"])

    cmd.extend([
        "-m", str(memory),
        "-smp", str(smp),
        "-cdrom", iso_path,
        "-boot", "d",
        "-display", "none",
        "-no-reboot",
        "-serial", f"file:{serial_log_path}",
        "-monitor", f"unix:{monitor_sock_path},server,nowait",
    ])
    return cmd


class QemuMonitor:
    """Minimal HMP monitor client over a Unix domain socket."""

    def __init__(self, sock_path):
        self.sock_path = sock_path
        self.sock = None
        self._buf = b""

    def connect(self, timeout=10.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if os.path.exists(self.sock_path):
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(2.0)
                try:
                    sock.connect(self.sock_path)
                    self.sock = sock
                    self._read_until_prompt(timeout=2.0)
                    return True
                except OSError:
                    sock.close()
            time.sleep(0.05)
        return False

    def _read_until_prompt(self, timeout=5.0):
        if self.sock is None:
            return b""
        deadline = time.monotonic() + timeout
        self.sock.settimeout(0.25)
        while time.monotonic() < deadline:
            if b"(qemu) " in self._buf:
                idx = self._buf.index(b"(qemu) ") + len(b"(qemu) ")
                out = self._buf[:idx]
                self._buf = self._buf[idx:]
                return out
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            self._buf += chunk
        out = self._buf
        self._buf = b""
        return out

    def command(self, cmd_line, timeout=5.0):
        if self.sock is None:
            if not self.connect(timeout=2.0):
                return False
        try:
            self.sock.sendall((cmd_line + "\n").encode("utf-8"))
            self._read_until_prompt(timeout=timeout)
            return True
        except OSError:
            self.close()
            return False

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

    def quit(self):
        if self.sock is not None:
            try:
                self.sock.sendall(b"quit\n")
            except OSError:
                pass
            self.close()

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
            self._buf = b""


def choose_monitor_sock_path(out_dir):
    """Return a Unix socket path under the 108-byte sun_path limit."""
    candidate = os.path.abspath(os.path.join(out_dir, "monitor.sock"))
    if len(candidate.encode("utf-8")) < 100:
        return candidate, False
    fd, tmp_path = tempfile.mkstemp(prefix="qemu-mon-", suffix=".sock", dir="/tmp")
    os.close(fd)
    os.unlink(tmp_path)
    return tmp_path, True


def read_log_text(path):
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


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


def stop_qemu(proc, monitor):
    if proc.poll() is None:
        monitor.quit()
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    monitor.close()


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
    stderr_file = open(qemu_stderr_path, "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr_file)
    monitor = QemuMonitor(monitor_sock_path)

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


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Boot a NobleOS ISO in QEMU and check serial output.")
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
    return run_boot_test(args)


if __name__ == "__main__":
    sys.exit(main())
