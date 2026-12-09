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

DEFAULT_TIMEOUT = 600
DEFAULT_SMP = 2
DEFAULT_MEMORY = 2048
SCREENSHOT_INTERVAL = 30.0
WIZARD_KEY_DELAY = 1.5
POST_DESKTOP_DELAY = 2.0
DEFAULT_OVMF_CODE = "/usr/share/OVMF/OVMF_CODE_4M.fd"
DEFAULT_OVMF_VARS = "/usr/share/OVMF/OVMF_VARS_4M.fd"
DEFAULT_DESKTOP_MARKER = "Explorer desktop ready"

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


def write_result(out_dir, passed, reason, elapsed, last_lines):
    result = {
        "pass": bool(passed),
        "reason": reason,
        "seconds": round(elapsed, 2),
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
                if desktop_seen_at is None:
                    desktop_seen_at = elapsed
                if elapsed - desktop_seen_at >= POST_DESKTOP_DELAY:
                    passed = True
                    reason = match_reason
                    monitor.screendump(os.path.join(out_dir, "screenshot_final.ppm"))
                    break

            for prompt_marker, monitor_cmd in WIZARD_PROMPT_KEYS:
                if prompt_marker not in prompt_sent and prompt_marker in complete_text:
                    if prompt_marker not in prompt_seen_at:
                        prompt_seen_at[prompt_marker] = elapsed
                    if elapsed - prompt_seen_at[prompt_marker] >= WIZARD_KEY_DELAY:
                        if monitor.command(monitor_cmd):
                            prompt_sent.add(prompt_marker)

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
                monitor.screendump(os.path.join(out_dir, "screenshot_final.ppm"))
                stop_qemu(proc, monitor)
                text = read_log_text(serial_log_path)
                status, match_reason = classify_log(
                    text,
                    desktop_marker=args.marker,
                    timed_out=True,
                )
                passed = bool(status)
                reason = match_reason
                break

            time.sleep(0.25)
    finally:
        stop_qemu(proc, monitor)
        stderr_file.close()
        if cleanup_sock and os.path.exists(monitor_sock_path):
            os.unlink(monitor_sock_path)

    total_seconds = time.monotonic() - start_time
    final_text = read_log_text(serial_log_path)
    last_lines = extract_last_lines(final_text, limit=50)
    _, result = write_result(out_dir, passed, reason, total_seconds, last_lines)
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
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    return run_boot_test(args)


if __name__ == "__main__":
    sys.exit(main())
