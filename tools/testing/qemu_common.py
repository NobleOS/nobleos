#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Shared QEMU helpers for the boot and regression-test harnesses
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""QEMU command, monitor and serial helpers shared by tools/testing scripts."""

import os
import shutil
import socket
import subprocess
import tempfile
import time

DEFAULT_SMP = 2
DEFAULT_MEMORY = 2048
DEFAULT_OVMF_CODE = "/usr/share/OVMF/OVMF_CODE_4M.fd"
DEFAULT_OVMF_VARS = "/usr/share/OVMF/OVMF_VARS_4M.fd"


def kvm_available(kvm_path="/dev/kvm"):
    """Return True if /dev/kvm exists and is readable/writable by this process."""
    return os.path.exists(kvm_path) and os.access(kvm_path, os.R_OK | os.W_OK)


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


def extract_last_lines(text, limit=50):
    """Return the last `limit` lines of `text` without trailing CRs."""
    lines = [line.rstrip("\r") for line in text.splitlines()]
    if len(lines) > limit:
        return lines[-limit:]
    return lines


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
    disk_path=None,
    disk_format="qcow2",
    extra_drives=None,
    boot=None,
    serial_append=False,
    marker_log_path=None,
    extra_iso_path=None,
):
    """Build a qemu-system-x86_64 command line for BIOS or UEFI boot.

    `iso_path` may be None when booting a disk only. `boot` selects the BIOS
    boot order (for example "c" or "d"); the default preserves the original
    CD-first behaviour. `serial_append` keeps the existing serial log instead
    of truncating it, which lets a harness restart the VM while collecting
    one continuous log. `extra_drives` is a list of ``(path, format)`` pairs
    attached after the primary disk; `disk_format` is the primary disk's
    format (qcow2 for an installed system, raw for a test disk).
    """
    if use_kvm is None:
        use_kvm = kvm_available()

    cmd = ["qemu-system-x86_64"]

    if firmware == "uefi":
        vars_copy = os.path.join(out_dir, "OVMF_VARS_4M.fd")
        # Callers that boot the same installation several times pass the copy
        # back in to keep the NVRAM contents across runs.
        if os.path.abspath(ovmf_vars) != os.path.abspath(vars_copy):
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

    cmd.extend(["-m", str(memory), "-smp", str(smp)])

    if disk_path is not None:
        cmd.extend([
            "-drive", f"file={disk_path},format={disk_format},if=ide,index=0"])
    for index, (path, fmt) in enumerate(extra_drives or (), start=1):
        cmd.extend(["-drive", f"file={path},format={fmt},if=ide,index={index}"])
    if iso_path is not None:
        cmd.extend(["-cdrom", iso_path])
    if extra_iso_path is not None:
        # A second CD-ROM, used by the core live check for test-only data.
        cmd.extend(["-drive",
                    f"file={extra_iso_path},format=raw,media=cdrom,if=ide,index=3"])

    # The default NIC follows the machine type: pc emulates an e1000 and q35
    # an e1000e, which ReactOS does not drive.  Pin the model so a BIOS/UEFI
    # comparison does not also compare network adapters.
    cmd.extend(["-nic", "user,model=e1000"])

    if boot is None:
        boot = "d" if iso_path is not None and disk_path is None else "c"
    cmd.extend(["-boot", boot])

    cmd.extend(["-display", "none", "-no-reboot"])

    if serial_append:
        cmd.extend([
            "-chardev",
            f"file,id=nobleos-serial,path={serial_log_path},append=on",
            "-serial", "chardev:nobleos-serial",
        ])
    else:
        cmd.extend(["-serial", f"file:{serial_log_path}"])

    if marker_log_path is not None:
        # The second serial port (COM2) carries only the core boot marker,
        # away from the kernel debug output on COM1.
        cmd.extend([
            "-chardev",
            f"file,id=nobleos-marker,path={marker_log_path},append=on",
            "-serial", "chardev:nobleos-marker",
        ])

    cmd.extend(["-monitor", f"unix:{monitor_sock_path},server,nowait"])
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


def start_qemu(cmd, stderr_path):
    """Start QEMU with its stderr redirected to `stderr_path`."""
    stderr_file = open(stderr_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=stderr_file,
    )
    return proc, stderr_file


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
