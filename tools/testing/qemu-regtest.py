#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Run the rosautotest suite in QEMU and emit JUnit XML
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Unattended-install the regtest boot CD, run rosautotest and report results.

The harness performs three phases, restarting the VM from its disk as needed:

1. install: boot the ISO, let the unattended first-stage setup copy the files
   and reboot;
2. first boot: boot the disk until the GUI setup stage has finished and
   rosautotest starts;
3. tests: keep booting the disk while rosautotest runs. A guest bugcheck, a
   hang or a test that runs longer than --test-timeout restarts the VM;
   rosautotest resumes from its journal and skips the test that was cut off.

The serial output is parsed by rosautotest-junit.py into junit.xml.
"""

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from regtest_common import (  # noqa: E402
    is_test_binary,
    load_test_files,
    module_of_test_file,
)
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


def _load_junit_module():
    path = os.path.join(_HERE, "rosautotest-junit.py")
    spec = importlib.util.spec_from_file_location("rosautotest_junit", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


junit = _load_junit_module()

DEFAULT_TIMEOUT = 6 * 60 * 60
DEFAULT_MAX_RESTARTS = 50
DEFAULT_INSTALL_TIMEOUT = 30 * 60
DEFAULT_BOOT_TIMEOUT = 20 * 60
DEFAULT_HANG_TIMEOUT = 10 * 60
DEFAULT_TEST_TIMEOUT = 20 * 60
DEFAULT_POWERDOWN_TIMEOUT = 3 * 60
DISK_SIZE = "8G"
MAX_SETUP_BOOTS = 4
# Consecutive test-phase boots that crash or hang before rosautotest resumes.
# Such a boot makes no progress (a corrupt registry hive after a hard reset,
# for example, bugchecks every boot), so restarting it again is pointless.
MAX_FAILED_BOOTS = 3

CHECKPOINT = "SYSREG_CHECKPOINT:THIRDBOOT_COMPLETE"
# rosautotest prints CHECKPOINT after every invocation, so a subset run needs
# its own marker for "all selectors have finished".
SUBSET_CHECKPOINT = "SYSREG_CHECKPOINT:SUBSET_COMPLETE"
ROSAUTOTEST_STARTED = "[ROSAUTOTEST] System uptime "
ROSAUTOTEST_FAILURE = "SYSREG_ROSAUTOTEST_FAILURE"
CRASH_MARKERS = ("*** Fatal System Error",)

# Print by nobleos-shard.cmd once the install run has written test-files.txt
# and stopped before any test binary is started.
INSTALL_CHECKPOINT = "NOBLEOS_INSTALL_READY"
SHARD_SCRIPT = os.path.join(_HERE, "guest", "nobleos-shard.cmd")
DEFAULT_MODULE_DURATIONS = os.path.join(_HERE, "module-durations.json")
# Directory and layout of the small FAT image the harness attaches as a
# second disk.  It carries the guest launcher during install and the shard's
# skip list during a shard run.  It needs an MBR partition table: ReactOS
# does not assign a drive letter to a bare FAT filesystem on a fixed disk.
EXCHANGE_DIR = "nobleos-shard"
EXCHANGE_PARTITION_LBA = 2048
EXCHANGE_PARTITION_SIZE = 16 * 1024 * 1024
EXCHANGE_SIZE = EXCHANGE_PARTITION_LBA * 512 + EXCHANGE_PARTITION_SIZE
MBR_FAT16_TYPE = 0x06

SELECTOR_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
# rosautotest prints this when it starts a test; the module and test name are
# the same strings that end up in the JUnit classname and name.
TEST_START_RE = re.compile(
    r"Running Wine Test, Module: (?P<module>[^,\r\n]+), "
    r"Test: (?P<test>[^\r\n]+?)\s*$"
)


def load_module_durations(path):
    """Read module durations from a module-durations.json-like file.

    The file may hold a bare ``{module: seconds}`` mapping or a ``modules``
    mapping whose values are numbers or objects with a ``seconds`` key.
    """
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    modules = data.get("modules", data) if isinstance(data, dict) else {}
    durations = {}
    for module, value in modules.items():
        if isinstance(value, dict):
            value = value.get("seconds", 0.0)
        durations[str(module)] = max(float(value or 0.0), 0.0)
    return durations


def load_module_files(path):
    """Read the test binaries listed under each module in the JSON, if any."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    modules = data.get("modules", {}) if isinstance(data, dict) else {}
    files = []
    for value in modules.values():
        if isinstance(value, dict):
            files.extend(str(name) for name in value.get("files", []))
    return sorted(set(files))


def parse_shard(value):
    """Parse ``K/N`` into a 0-based index and a positive shard count."""
    match = re.fullmatch(r"(\d+)/(\d+)", str(value).strip())
    if not match:
        raise ValueError("invalid --shard %r; expected K/N" % value)
    index, count = int(match.group(1)), int(match.group(2))
    if count < 1 or index < 0 or index >= count:
        raise ValueError(
            "invalid --shard %r; K must be between 0 and N-1" % value)
    return index, count


def split_shards(modules, durations, count):
    """Split modules into `count` deterministic, duration-balanced shards.

    Modules are assigned longest-first to the currently lightest shard, so
    the heaviest modules decide the split and ties resolve by module name.
    Without duration data the split is plain round-robin over sorted names.
    """
    modules = sorted(set(modules))
    if count < 1:
        raise ValueError("shard count must be positive")
    if count == 1:
        return [modules]
    weights = {m: max(float(durations.get(m, 0.0)), 0.0) for m in modules}
    if not any(weights.values()):
        return [modules[i::count] for i in range(count)]
    shards = [[] for _ in range(count)]
    loads = [0.0] * count
    for module in sorted(modules, key=lambda m: (-weights[m], m)):
        target = min(range(count), key=lambda i: (loads[i], i))
        shards[target].append(module)
        loads[target] += weights[module]
    return [sorted(shard) for shard in shards]


def build_skip_list(test_files, shard_modules):
    """Return the test binaries a shard must hide from rosautotest."""
    keep = set(shard_modules)
    return sorted(name for name in test_files
                  if module_of_test_file(name) not in keep)


def _run_tool(args):
    try:
        subprocess.run(args, check=True, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise RuntimeError("required host tool not found: %s" % args[0])
    except subprocess.CalledProcessError as e:
        raise RuntimeError(
            "%s failed: %s" % (args[0], e.stderr.decode("utf-8", "replace")))


def exchange_mbr():
    """Return a one-partition MBR for the FAT16 exchange filesystem."""
    import struct

    sectors = EXCHANGE_PARTITION_SIZE // 512
    entry = struct.pack(
        "<B3sB3sII",
        0x80,          # bootable
        b"\xfe\xff\xff",  # CHS start: LBA-only marker
        MBR_FAT16_TYPE,
        b"\xfe\xff\xff",  # CHS end: LBA-only marker
        EXCHANGE_PARTITION_LBA,
        sectors,
    )
    mbr = bytearray(512)
    mbr[446:446 + len(entry)] = entry
    mbr[510:512] = b"\x55\xaa"
    return bytes(mbr)


def make_exchange_image(path, skip_list=None):
    """Create the FAT image attached as the guest's second disk.

    The filesystem lives in partition 1 so ReactOS assigns it a drive letter.
    It always carries the launcher; a shard run also carries skip.txt listing
    the test binaries that belong to the other shards.
    """
    for tool in ("mkfs.vfat", "mmd", "mcopy"):
        if shutil.which(tool) is None:
            raise RuntimeError("required host tool not found: %s" % tool)

    fd, partition = tempfile.mkstemp(prefix="nobleos-shard-", suffix=".fat")
    os.close(fd)
    try:
        with open(partition, "wb") as f:
            f.truncate(EXCHANGE_PARTITION_SIZE)
        _run_tool(["mkfs.vfat", "-n", "NOBLEOS", partition])
        _run_tool(["mmd", "-i", partition, "::/" + EXCHANGE_DIR])

        def copy_text(guest_name, text):
            fd, tmp = tempfile.mkstemp(prefix="nobleos-shard-", suffix=".txt")
            try:
                with os.fdopen(fd, "w", encoding="utf-8",
                               newline="\r\n") as f:
                    f.write(text)
                _run_tool(["mcopy", "-o", "-i", partition, tmp,
                           "::/%s/%s" % (EXCHANGE_DIR, guest_name)])
            finally:
                os.unlink(tmp)

        with open(SHARD_SCRIPT, "r", encoding="utf-8") as f:
            copy_text("shard.cmd", f.read())
        if skip_list is not None:
            copy_text("skip.txt", "".join(name + "\n" for name in skip_list))

        with open(path, "wb") as f:
            f.truncate(EXCHANGE_SIZE)
            f.seek(0)
            f.write(exchange_mbr())
            f.seek(EXCHANGE_PARTITION_LBA * 512)
            with open(partition, "rb") as src:
                shutil.copyfileobj(src, f, 1024 * 1024)
    finally:
        os.unlink(partition)


def read_exchange_file(path, guest_name):
    """Read a text file from the FAT partition of the exchange image."""
    result = subprocess.run(
        ["mtype", "-i", "%s@@%d" % (path, EXCHANGE_PARTITION_LBA * 512),
         "::/%s/%s" % (EXCHANGE_DIR, guest_name)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return result.stdout.decode("utf-8", "replace")


def install_unattend_text(text):
    """Replace [GuiRunOnce] so setup copies the launcher and runs it install.

    The copy scans the drives because the FAT exchange image has no fixed
    letter.  Both commands go through cmd.exe; like the stock regtest.cmd
    line, their %SystemRoot% references are expanded by cmd, not by setup.
    """
    find = "for %d in (D E F G H I J K L M N O P Q R S T U V W X Y Z)"
    commands = [
        '%SystemRoot%\\system32\\cmd.exe /c "' + find +
        ' do @if exist %d:\\nobleos-shard\\shard.cmd copy /y '
        '%d:\\nobleos-shard\\shard.cmd '
        '%SystemRoot%\\bin\\nobleos-shard.cmd >nul"',
        '%SystemRoot%\\system32\\cmd.exe /c '
        '"%SystemRoot%\\bin\\nobleos-shard.cmd install"',
    ]
    return _replace_gui_run_once(text, commands)


def _replace_gui_run_once(text, commands):
    """Replace [GuiRunOnce] with one entry per command.

    Explorer enumerates RunOnce values from the highest index down and
    deletes each value before running it, so the lines are written in reverse
    order: the first command runs first, and a reboot leaves the remaining
    commands for the next boot.
    """
    section = "[GuiRunOnce]\n" + "\n".join(reversed(commands)) + "\n"
    pattern = re.compile(r"(?ms)^\[GuiRunOnce\][^\n]*\n.*?(?=^\[|\Z)")
    if pattern.search(text):
        return pattern.sub(lambda _match: section, text, count=1)
    return text.rstrip("\n") + "\n\n" + section


class SerialTail:
    """Incrementally read text appended to a serial log, keeping a small tail
    so markers split across reads are still found."""

    def __init__(self, path):
        self.path = path
        self.offset = os.path.getsize(path) if os.path.exists(path) else 0
        self.tail = ""
        # Only the bytes appended since the previous read, without the
        # overlap that lets a marker span two chunks.
        self.new_text = ""

    def read_new(self):
        if not os.path.exists(self.path):
            self.new_text = ""
            return ""
        size = os.path.getsize(self.path)
        if size < self.offset:
            self.offset = 0
            self.tail = ""
        if size == self.offset:
            self.new_text = ""
            return ""
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            data = f.read(size - self.offset)
        self.offset = size
        self.new_text = data.decode("utf-8", "replace")
        text = self.tail + self.new_text
        self.tail = text[-2048:]
        return text


class TestStartTracker:
    """Track the test rosautotest started last, from its serial lines.

    `feed` is given only newly appended text.  The trailing partial line is
    kept so a start line split across two reads is matched once; several
    start lines in one read leave the last one current, and each one resets
    the start time.
    """

    def __init__(self):
        self._partial = ""
        self.module = None
        self.test = None
        self.started = None

    @property
    def key(self):
        if self.module is None:
            return None
        return "%s:%s" % (self.module, self.test)

    def feed(self, text, now):
        lines = (self._partial + text).split("\n")
        self._partial = lines.pop()
        for line in lines:
            match = TEST_START_RE.match(line.rstrip("\r"))
            if match:
                self.module = match.group("module")
                self.test = match.group("test")
                self.started = now

    def elapsed(self, now):
        if self.started is None:
            return None
        return max(now - self.started, 0.0)


def _terminal_reason(found, checkpoint):
    if found.get(checkpoint) is not None:
        return "checkpoint"
    if found.get(ROSAUTOTEST_FAILURE) is not None:
        return "rosautotest_failure"
    if any(found.get(marker) is not None for marker in CRASH_MARKERS):
        return "crash"
    return None


def watch_run(cmd, out_dir, run_index, serial_path, deadline,
              hang_timeout=None, test_timeout=None, markers=(),
              monitor_path=None, checkpoint=CHECKPOINT, powerdown_marker=None,
              powerdown_timeout=DEFAULT_POWERDOWN_TIMEOUT):
    """Run QEMU until a terminal condition and return what happened.

    `test_timeout` bounds how long the current rosautotest test may run,
    counted from its "Running Wine Test" line; a test that keeps printing is
    cut off with reason "test_timeout" instead of running to the overall
    deadline.  Zero or None disables the limit.

    When `powerdown_marker` appears in the serial output, ask the guest to
    shut down through ACPI and wait for QEMU to exit, so the disk is left in
    a clean state.
    """
    stderr_path = os.path.join(out_dir, "qemu-%02d.stderr.log" % run_index)
    if monitor_path is None:
        monitor_path, _ = choose_monitor_sock_path(out_dir)
    if os.path.exists(monitor_path):
        os.unlink(monitor_path)

    proc, stderr_file = start_qemu(cmd, stderr_path)
    monitor = QemuMonitor(monitor_path)
    monitor.connect(timeout=10.0)
    serial = SerialTail(serial_path)
    tracker = TestStartTracker()
    found = {marker: None for marker in markers}
    start = time.monotonic()
    last_data = start
    reason = None
    test_seconds = None

    try:
        while True:
            now = time.monotonic()
            chunk = serial.read_new()
            if chunk:
                last_data = now
                tracker.feed(serial.new_text, now)
                for marker in markers:
                    if found[marker] is None and marker in chunk:
                        found[marker] = now

            reason = _terminal_reason(found, checkpoint)
            if reason is not None:
                break

            exit_code = proc.poll()
            if exit_code is not None:
                # Pick up anything written just before QEMU exited.
                final_chunk = serial.read_new()
                if final_chunk:
                    tracker.feed(serial.new_text, now)
                for marker in markers:
                    if found[marker] is None and marker in final_chunk:
                        found[marker] = now
                reason = _terminal_reason(found, checkpoint)
                if reason is None:
                    reason = "exited" if exit_code == 0 else (
                        "qemu_exit_%d" % exit_code)
                break

            if now >= deadline:
                reason = "timeout"
                break
            if hang_timeout and (now - last_data) >= hang_timeout:
                reason = "hang"
                break
            elapsed = tracker.elapsed(now)
            if test_timeout and elapsed is not None and elapsed >= test_timeout:
                reason = "test_timeout"
                test_seconds = elapsed
                break

            time.sleep(0.25)
    finally:
        if powerdown_marker is not None and found.get(powerdown_marker) is not None:
            monitor.command("system_powerdown")
            end = time.monotonic() + powerdown_timeout
            while proc.poll() is None and time.monotonic() < end:
                time.sleep(0.5)
        stop_qemu(proc, monitor)
        stderr_file.close()
        if os.path.exists(monitor_path):
            os.unlink(monitor_path)

    return {
        "reason": reason,
        "seconds": time.monotonic() - start,
        "started_at": start,
        "found": found,
        "stderr": stderr_path,
        "test": tracker.key,
        "test_seconds": (round(test_seconds, 2)
                         if test_seconds is not None else None),
    }


def restart_reason_entry(run):
    """Return the restart_reasons entry for a run that restarts the VM.

    A test timeout names the test, so the report shows which one was cut off;
    the other reasons stay plain strings.
    """
    if run["reason"] == "test_timeout":
        return {"reason": run["reason"], "test": run.get("test")}
    return run["reason"]


def parse_selector(selector):
    if not SELECTOR_RE.match(selector):
        raise ValueError("invalid --only selector: %r" % selector)
    if ":" in selector:
        module, test = selector.split(":", 1)
        if not module or not test:
            raise ValueError("invalid --only selector: %r" % selector)
        return [module, test]
    return [selector]


def subset_unattend_text(text, selectors):
    """Replace [GuiRunOnce] with one entry per command to run the subset.

    rosautotest accepts only one module and one test per invocation, so each
    selector is a separate command. Explorer enumerates RunOnce values from
    the highest index down, and deletes each value before running it, so the
    lines are written in reverse order: the first selector runs first, and a
    crash leaves the remaining entries to run after the reboot. The final
    dbgprint provides the same checkpoint the full run prints.
    """
    commands = [
        '%SystemRoot%\\system32\\cmd.exe /c "move '
        '%SystemRoot%\\bin\\redirtest1.dll '
        '%SystemRoot%\\bin\\kernel32test_versioned.dll"',
        '%SystemRoot%\\system32\\cmd.exe /c "move '
        '%SystemRoot%\\bin\\testdata\\redirtest2.dll '
        '%SystemRoot%\\bin\\testdata\\kernel32test_versioned.dll"',
    ]
    for selector in selectors:
        args = parse_selector(selector)
        # Match the environment regtest.cmd gives the full run: without
        # WINETEST_PLATFORM=reactos, todo_wine checks count as failures, and
        # some tests depend on running from %SystemRoot%\bin.
        commands.append(
            '%SystemRoot%\\system32\\cmd.exe /c "set WINETEST_DEBUG=0&&'
            'set WINETEST_PLATFORM=reactos&&'
            'cd /d %SystemRoot%\\bin&&'
            '%SystemRoot%\\system32\\rosautotest.exe /n ' + " ".join(args)
            + '"')
    commands.append("%SystemRoot%\\system32\\dbgprint.exe " + SUBSET_CHECKPOINT)

    return _replace_gui_run_once(text, commands)


def find_iso_unattend_path(iso):
    """Return the ISO path of the unattend.inf consumed by setup."""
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


def make_patched_iso(iso, out_dir, transform, basename):
    """Copy the ISO with its unattend.inf passed through `transform`."""
    iso_unattend_path = find_iso_unattend_path(iso)
    extracted = os.path.join(out_dir, "unattend.inf")
    if os.path.exists(extracted):
        os.unlink(extracted)
    subprocess.run(
        ["xorriso", "-osirrox", "on", "-indev", iso,
         "-extract", iso_unattend_path, extracted],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    with open(extracted, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    patched = os.path.join(out_dir, "unattend-%s.inf" % basename)
    with open(patched, "w", encoding="utf-8") as f:
        f.write(transform(text))

    patched_iso = os.path.join(out_dir, "testcd-%s.iso" % basename)
    subprocess.run(
        ["xorriso", "-indev", iso, "-outdev", patched_iso,
         "-overwrite", "on", "-boot_image", "any", "keep",
         "-map", patched, iso_unattend_path,
         "-return_with", "SORRY", "0",
         "-commit", "-end"],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    return patched_iso


def make_subset_iso(iso, out_dir, selectors):
    """Copy the ISO with [GuiRunOnce] replaced to run only the selectors."""
    return make_patched_iso(
        iso, out_dir, lambda text: subset_unattend_text(text, selectors),
        "subset")


def module_totals(results):
    modules = {}
    order = []
    for result in results:
        if result.module not in modules:
            modules[result.module] = []
            order.append(result.module)
        modules[result.module].append(result)
    return {module: junit.summarize(modules[module]) for module in order}


def _write_outputs(out_dir, result, results):
    """Write result.json and, when there is anything to report, junit.xml."""
    junit_path = os.path.join(out_dir, "junit.xml")
    if results:
        junit.write_junit(results, junit_path)
        result["junit"] = junit_path
    result_path = os.path.join(out_dir, "result.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    return result_path


def _check_common(args):
    use_kvm = args.accel == "kvm"
    if use_kvm and not kvm_available():
        print("KVM requested but /dev/kvm is not usable", file=sys.stderr)
        return None
    if args.firmware == "uefi":
        for path in (args.ovmf_code, args.ovmf_vars):
            if not os.path.isfile(path):
                print("OVMF file not found: %s" % path, file=sys.stderr)
                return None
    return use_kvm


def _setup_result(passed, seconds, reason):
    return junit.TestResult(
        module="setup", test="install",
        status=junit.PASSED if passed else junit.ERROR,
        seconds=round(seconds, 2),
        message="" if passed else (reason or "install_did_not_finish"),
    )


def run_install(args):
    """Phases 1 and 2 only: install, then stop before any test runs.

    The patched unattended setup copies nobleos-shard.cmd from the exchange
    disk and runs it; the script registers the Run key, writes the list of
    test binaries back to the exchange disk and prints an install checkpoint.
    The VM is then shut down through ACPI and the disk kept as the base image.
    """
    iso = os.path.abspath(args.iso)
    if not os.path.isfile(iso):
        print("ISO not found: %s" % iso, file=sys.stderr)
        return 1
    use_kvm = _check_common(args)
    if use_kvm is None:
        return 2

    disk = os.path.abspath(args.disk)
    out_dir = os.path.abspath(args.out) if args.out else disk + ".install"
    os.makedirs(out_dir, exist_ok=True)
    if os.path.exists(disk):
        os.unlink(disk)
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", disk, DISK_SIZE],
        check=True, stdout=subprocess.DEVNULL,
    )

    exchange = os.path.join(out_dir, "exchange.img")
    try:
        make_exchange_image(exchange)
    except RuntimeError as e:
        print("cannot create the exchange image: %s" % e, file=sys.stderr)
        return 2

    serial_path = os.path.join(out_dir, "serial.log")
    if os.path.exists(serial_path):
        os.unlink(serial_path)

    try:
        patched_iso = make_patched_iso(
            iso, out_dir, install_unattend_text, "install")
    except (OSError, subprocess.CalledProcessError, RuntimeError) as e:
        print("cannot patch the ISO: %s" % e, file=sys.stderr)
        return 2

    start = time.monotonic()
    overall_deadline = start + args.timeout
    phases = {"install": 0.0, "first_boot": 0.0}
    qemu_commands = []
    boots = 0
    setup_boots = 0
    ready = False
    failure = None
    ovmf_vars = args.ovmf_vars

    def make_command(boot, with_iso, serial_append, ovmf_vars, monitor_path):
        return build_qemu_command(
            iso_path=patched_iso if with_iso else None,
            firmware=args.firmware,
            out_dir=out_dir,
            serial_log_path=serial_path,
            monitor_sock_path=monitor_path,
            smp=args.smp,
            memory=args.memory,
            ovmf_code=args.ovmf_code,
            ovmf_vars=ovmf_vars,
            use_kvm=use_kvm,
            disk_path=disk,
            extra_drives=[(exchange, "raw")],
            boot=boot,
            serial_append=serial_append,
        )

    # Phase 1: unattended install from the CD; setup reboots when done.
    boots += 1
    monitor_path, _ = choose_monitor_sock_path(out_dir)
    cmd = make_command("d", True, False, ovmf_vars, monitor_path)
    qemu_commands.append({"phase": "install", "command": cmd})
    run = watch_run(
        cmd, out_dir, boots, serial_path,
        deadline=min(start + args.install_timeout, overall_deadline),
        markers=(INSTALL_CHECKPOINT, ROSAUTOTEST_FAILURE) + CRASH_MARKERS,
        monitor_path=monitor_path, checkpoint=INSTALL_CHECKPOINT,
    )
    phases["install"] = round(run["seconds"], 2)
    print("install: %.0f s (%s)" % (phases["install"], run["reason"]),
          file=sys.stderr, flush=True)
    if run["reason"] != "exited":
        failure = "install_" + run["reason"]
    if args.firmware == "uefi":
        ovmf_vars = os.path.join(out_dir, "OVMF_VARS_4M.fd")

    # Phase 2: keep booting the disk until setup has run the launcher.  A
    # reboot before that is a normal setup stage, not a failure.
    while failure is None:
        if time.monotonic() >= overall_deadline:
            failure = "timeout"
            break
        boots += 1
        monitor_path, _ = choose_monitor_sock_path(out_dir)
        cmd = make_command("c", False, True, ovmf_vars, monitor_path)
        qemu_commands.append({"phase": "first_boot", "command": cmd})
        run = watch_run(
            cmd, out_dir, boots, serial_path,
            deadline=min(time.monotonic() + args.boot_timeout,
                         overall_deadline),
            markers=(INSTALL_CHECKPOINT, ROSAUTOTEST_FAILURE)
            + CRASH_MARKERS,
            monitor_path=monitor_path, checkpoint=INSTALL_CHECKPOINT,
            powerdown_marker=INSTALL_CHECKPOINT,
        )
        phases["first_boot"] = round(
            phases["first_boot"] + run["seconds"], 2)
        print("boot %d: %.0f s (%s)" % (boots, run["seconds"], run["reason"]),
              file=sys.stderr, flush=True)
        if run["found"].get(INSTALL_CHECKPOINT) is not None:
            ready = True
            break
        if run["reason"] in ("exited", "crash", "hang"):
            setup_boots += 1
            if setup_boots > MAX_SETUP_BOOTS:
                failure = "setup_" + run["reason"]
                break
            continue
        failure = "setup_" + run["reason"]
        break

    test_files = []
    if failure is None:
        try:
            text = read_exchange_file(exchange, "test-files.txt")
        except (OSError, subprocess.CalledProcessError) as e:
            print("cannot read the test binary list: %s" % e, file=sys.stderr)
            text = ""
        test_files = sorted({line.strip() for line in text.splitlines()
                             if line.strip() and is_test_binary(line)})
        if not test_files:
            failure = "test_files_missing"
        else:
            with open(os.path.join(out_dir, "test-files.txt"), "w",
                      encoding="utf-8") as f:
                f.write("".join(name + "\n" for name in test_files))

    total_seconds = time.monotonic() - start
    passed = failure is None and ready
    reason = "checkpoint" if passed else (failure or "setup_did_not_finish")
    results = [_setup_result(passed, total_seconds, reason)]
    result = {
        "pass": passed,
        "reason": reason,
        "seconds": round(total_seconds, 2),
        "firmware": args.firmware,
        "accel": args.accel,
        "memory": args.memory,
        "smp": args.smp,
        "iso": iso,
        "disk": disk,
        "test_files": test_files,
        "boots": boots,
        "phases": phases,
        "qemu_commands": qemu_commands,
        "serial_log": serial_path,
    }
    if not passed:
        result["last_lines"] = extract_last_lines(read_log_text(serial_path))
    _write_outputs(out_dir, result, results)

    print(json.dumps({key: result[key] for key in (
        "pass", "reason", "seconds", "phases", "test_files")}))
    return 0 if passed else 1


def run_shard(args):
    """Boot a copy-on-write overlay of the installed base disk for one shard."""
    disk = os.path.abspath(args.disk)
    if not os.path.isfile(disk):
        print("Base disk not found: %s" % disk, file=sys.stderr)
        return 1
    try:
        index, count = parse_shard(args.shard)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    use_kvm = _check_common(args)
    if use_kvm is None:
        return 2

    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    try:
        durations = load_module_durations(args.module_durations)
    except (OSError, ValueError, TypeError) as e:
        print("cannot read %s: %s" % (args.module_durations, e),
              file=sys.stderr)
        return 2
    try:
        if args.test_files:
            test_files = load_test_files(args.test_files)
        else:
            test_files = load_module_files(args.module_durations)
    except (OSError, ValueError, TypeError) as e:
        print("cannot read the test binary list: %s" % e, file=sys.stderr)
        return 2
    if not test_files:
        print("no test binaries: pass --test-files (or list files under "
              "each module in %s)" % args.module_durations, file=sys.stderr)
        return 2

    modules = set(durations)
    modules.update(module_of_test_file(name) for name in test_files)
    shard_modules = split_shards(modules, durations, count)[index]
    skip_list = build_skip_list(test_files, shard_modules)
    for name in skip_list:
        if module_of_test_file(name) in set(shard_modules):
            # build_skip_list cannot produce this; guard against a broken map.
            print("internal error: shard file %s" % name, file=sys.stderr)
            return 2

    exchange = os.path.join(out_dir, "exchange.img")
    try:
        make_exchange_image(exchange, skip_list=skip_list)
    except RuntimeError as e:
        print("cannot create the exchange image: %s" % e, file=sys.stderr)
        return 2

    overlay = os.path.join(out_dir, "disk.qcow2")
    if os.path.exists(overlay):
        os.unlink(overlay)
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", "-b", disk, "-F", "qcow2",
         overlay],
        check=True, stdout=subprocess.DEVNULL,
    )

    serial_path = os.path.join(out_dir, "serial.log")
    if os.path.exists(serial_path):
        os.unlink(serial_path)

    print("shard %d/%d: %d modules, hiding %d test binaries"
          % (index, count, len(shard_modules), len(skip_list)),
          file=sys.stderr, flush=True)

    start = time.monotonic()
    overall_deadline = start + args.timeout
    restart_reasons = []
    qemu_commands = []
    phases = {"install": 0.0, "first_boot": 0.0, "tests": 0.0}
    tests_started_at = None
    tests_finished_at = None
    setup_boots = 0
    boots = 0
    failed_boots = 0
    failure_reason = None
    timed_out_test = None
    if args.firmware == "uefi":
        # Keep the NVRAM contents across the shard's reboots.
        ovmf_vars = os.path.join(out_dir, "OVMF_VARS_4M.fd")
        shutil.copyfile(args.ovmf_vars, ovmf_vars)
        os.chmod(ovmf_vars, 0o644)
    else:
        ovmf_vars = args.ovmf_vars

    def make_command(boot, serial_append, ovmf_vars, monitor_path):
        return build_qemu_command(
            iso_path=None,
            firmware=args.firmware,
            out_dir=out_dir,
            serial_log_path=serial_path,
            monitor_sock_path=monitor_path,
            smp=args.smp,
            memory=args.memory,
            ovmf_code=args.ovmf_code,
            ovmf_vars=ovmf_vars,
            use_kvm=use_kvm,
            disk_path=overlay,
            extra_drives=[(exchange, "raw")],
            boot=boot,
            serial_append=serial_append,
        )

    while failure_reason is None:
        if time.monotonic() >= overall_deadline:
            failure_reason = "timeout"
            break

        boots += 1
        in_tests = tests_started_at is not None
        if in_tests:
            deadline = overall_deadline
            hang_timeout = args.hang_timeout
        else:
            deadline = min(time.monotonic() + args.boot_timeout,
                           overall_deadline)
            hang_timeout = None
        # The test limit is keyed on rosautotest's start line, so it is safe
        # (and necessary) on the boot that starts the tests as well: a test
        # that loops while printing must not run out the boot or run timeout.
        test_timeout = args.test_timeout

        monitor_path, _ = choose_monitor_sock_path(out_dir)
        cmd = make_command("c", True, ovmf_vars, monitor_path)
        qemu_commands.append({"phase": "tests" if in_tests else "first_boot",
                              "command": cmd})
        run = watch_run(
            cmd, out_dir, boots, serial_path,
            deadline=deadline, hang_timeout=hang_timeout,
            test_timeout=test_timeout,
            markers=(CHECKPOINT, ROSAUTOTEST_FAILURE, ROSAUTOTEST_STARTED)
            + CRASH_MARKERS,
            monitor_path=monitor_path, checkpoint=CHECKPOINT,
        )

        started_marker = run["found"].get(ROSAUTOTEST_STARTED)
        if in_tests or started_marker is not None:
            print("boot %d: %.0f s (%s)" % (boots, run["seconds"],
                                            run["reason"]),
                  file=sys.stderr, flush=True)
        if tests_started_at is None:
            if started_marker is not None:
                tests_started_at = started_marker
                print("rosautotest started", file=sys.stderr, flush=True)
            elif run["reason"] in ("crash", "hang", "test_timeout"):
                restart_reasons.append("setup_" + run["reason"])
                if len(restart_reasons) > args.max_restarts:
                    failure_reason = "too_many_restarts"
                    break
                continue
            elif run["reason"] != "exited":
                failure_reason = "setup_" + run["reason"]
                break
            else:
                setup_boots += 1
                if setup_boots > MAX_SETUP_BOOTS:
                    failure_reason = "tests_did_not_start"
                    break
                phases["first_boot"] = round(
                    phases["first_boot"] + run["seconds"], 2)
                continue

        if not in_tests:
            phases["first_boot"] = round(
                phases["first_boot"] + (tests_started_at - run["started_at"]),
                2)

        if run["reason"] == "checkpoint":
            tests_finished_at = run["started_at"] + run["seconds"]
            break
        if run["reason"] == "rosautotest_failure":
            failure_reason = "rosautotest_failure"
            break
        if run["reason"] == "exited":
            restart_reasons.append("reboot")
        elif run["reason"] in ("crash", "hang", "test_timeout"):
            if run["reason"] == "test_timeout":
                timed_out_test = run["test"]
                print("test timeout: %s after %.0f s"
                      % (timed_out_test, run["test_seconds"]),
                      file=sys.stderr, flush=True)
            restart_reasons.append(restart_reason_entry(run))
        else:
            failure_reason = "tests_" + run["reason"]
            break
        if (in_tests and started_marker is None
                and run["reason"] in ("crash", "hang")):
            failed_boots += 1
            if failed_boots >= MAX_FAILED_BOOTS:
                failure_reason = "boot_loop"
                break
        else:
            failed_boots = 0
        if len(restart_reasons) > args.max_restarts:
            failure_reason = "too_many_restarts"
            break

    if tests_started_at is not None:
        end = tests_finished_at or time.monotonic()
        phases["tests"] = round(end - tests_started_at, 2)

    total_seconds = time.monotonic() - start
    results = junit.parse_serial_file(serial_path)
    passed = failure_reason is None and tests_started_at is not None
    reason = "checkpoint" if passed else (
        failure_reason or "tests_did_not_start")
    if not passed and tests_started_at is None:
        # A failure before rosautotest starts is a setup result, not a test
        # result: it must not look like a missing test in the merged report.
        results.append(junit.TestResult(
            module="setup", test="shard-%d" % index, status=junit.ERROR,
            seconds=round(total_seconds, 2), message=reason))

    result = {
        "pass": passed,
        "reason": reason,
        "seconds": round(total_seconds, 2),
        "firmware": args.firmware,
        "accel": args.accel,
        "memory": args.memory,
        "smp": args.smp,
        "disk": disk,
        "overlay": overlay,
        "boots": boots,
        "restarts": len(restart_reasons),
        "restart_reasons": restart_reasons,
        "phases": phases,
        "qemu_command": qemu_commands[-1]["command"] if qemu_commands else [],
        "qemu_commands": qemu_commands,
        "totals": junit.summarize(results),
        "modules": module_totals(results),
        "shard": {
            "index": index,
            "count": count,
            "modules": shard_modules,
            "test_files": len(test_files),
            "skipped_files": len(skip_list),
        },
        "serial_log": serial_path,
    }
    if timed_out_test is not None:
        result["test"] = timed_out_test
    if not passed:
        result["last_lines"] = extract_last_lines(read_log_text(serial_path))
    _write_outputs(out_dir, result, results)

    print(json.dumps({key: result[key] for key in (
        "pass", "reason", "seconds", "phases", "restarts", "totals",
        "shard")}))
    return 0 if passed else 1


def run_regtest(args):
    iso = os.path.abspath(args.iso)
    if not os.path.isfile(iso):
        print("ISO not found: %s" % iso, file=sys.stderr)
        return 1
    if args.firmware == "uefi":
        for path in (args.ovmf_code, args.ovmf_vars):
            if not os.path.isfile(path):
                print("OVMF file not found: %s" % path, file=sys.stderr)
                return 1

    try:
        for selector in args.only:
            parse_selector(selector)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2

    use_kvm = args.accel == "kvm"
    if use_kvm and not kvm_available():
        print("KVM requested but /dev/kvm is not usable", file=sys.stderr)
        return 2

    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    disk_path = os.path.join(out_dir, "disk.qcow2")
    if os.path.exists(disk_path):
        os.unlink(disk_path)
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", disk_path, DISK_SIZE],
        check=True, stdout=subprocess.DEVNULL,
    )

    serial_path = os.path.join(out_dir, "serial.log")
    if os.path.exists(serial_path):
        os.unlink(serial_path)

    if args.only:
        iso = make_subset_iso(iso, out_dir, args.only)

    checkpoint = SUBSET_CHECKPOINT if args.only else CHECKPOINT
    start = time.monotonic()
    overall_deadline = start + args.timeout
    restart_reasons = []
    qemu_commands = []
    phases = {"install": 0.0, "first_boot": 0.0, "tests": 0.0}
    tests_started_at = None
    tests_finished_at = None
    setup_boots = 0
    boots = 0
    failed_boots = 0
    failure_reason = None
    timed_out_test = None

    def make_command(boot, with_iso, serial_append, ovmf_vars, monitor_path):
        return build_qemu_command(
            iso_path=iso if with_iso else None,
            firmware=args.firmware,
            out_dir=out_dir,
            serial_log_path=serial_path,
            monitor_sock_path=monitor_path,
            smp=args.smp,
            memory=args.memory,
            ovmf_code=args.ovmf_code,
            ovmf_vars=ovmf_vars,
            use_kvm=use_kvm,
            disk_path=disk_path,
            boot=boot,
            serial_append=serial_append,
        )

    ovmf_vars = args.ovmf_vars

    # Phase 1: unattended install from the CD.
    boots += 1
    monitor_path, _ = choose_monitor_sock_path(out_dir)
    cmd = make_command("d", True, False, ovmf_vars, monitor_path)
    qemu_commands.append({"phase": "install", "command": cmd})
    run = watch_run(
        cmd, out_dir, boots, serial_path,
        deadline=min(start + args.install_timeout, overall_deadline),
        markers=(checkpoint, ROSAUTOTEST_FAILURE) + CRASH_MARKERS,
        monitor_path=monitor_path,
        checkpoint=checkpoint,
    )
    phases["install"] = round(run["seconds"], 2)
    print("install: %.0f s (%s)" % (phases["install"], run["reason"]),
          file=sys.stderr, flush=True)
    if run["reason"] != "exited":
        failure_reason = "install_" + run["reason"]
    if args.firmware == "uefi":
        ovmf_vars = os.path.join(out_dir, "OVMF_VARS_4M.fd")

    # Phases 2 and 3: boot the disk until rosautotest starts, then until the
    # final checkpoint. Every boot from the disk appends to the same log.
    while failure_reason is None:
        if time.monotonic() >= overall_deadline:
            failure_reason = "timeout"
            break

        boots += 1
        in_tests = tests_started_at is not None
        if in_tests:
            deadline = overall_deadline
            hang_timeout = args.hang_timeout
        else:
            deadline = min(time.monotonic() + args.boot_timeout, overall_deadline)
            hang_timeout = None
        # See run_shard: the start-line clock also covers the first test boot.
        test_timeout = args.test_timeout

        monitor_path, _ = choose_monitor_sock_path(out_dir)
        cmd = make_command("c", False, True, ovmf_vars, monitor_path)
        qemu_commands.append({"phase": "tests" if in_tests else "first_boot",
                              "command": cmd})
        run = watch_run(
            cmd, out_dir, boots, serial_path,
            deadline=deadline, hang_timeout=hang_timeout,
            test_timeout=test_timeout,
            markers=(checkpoint, ROSAUTOTEST_FAILURE, ROSAUTOTEST_STARTED)
            + CRASH_MARKERS,
            monitor_path=monitor_path,
            checkpoint=checkpoint,
        )

        started_marker = run["found"].get(ROSAUTOTEST_STARTED)
        if in_tests or started_marker is not None:
            print("boot %d: %.0f s (%s)" % (boots, run["seconds"], run["reason"]),
                  file=sys.stderr, flush=True)
        if tests_started_at is None:
            if started_marker is not None:
                tests_started_at = started_marker
                print("rosautotest started", file=sys.stderr, flush=True)
            elif run["reason"] in ("crash", "hang", "test_timeout"):
                restart_reasons.append("setup_" + run["reason"])
                if len(restart_reasons) > args.max_restarts:
                    failure_reason = "too_many_restarts"
                    break
                continue
            elif run["reason"] != "exited":
                failure_reason = "setup_" + run["reason"]
                break
            else:
                setup_boots += 1
                if setup_boots > MAX_SETUP_BOOTS:
                    failure_reason = "tests_did_not_start"
                    break
                phases["first_boot"] = round(
                    phases["first_boot"] + run["seconds"], 2)
                continue

        # rosautotest has started at some point. A boot that started it
        # belongs partly to the "first boot" phase, up to the marker.
        if not in_tests:
            phases["first_boot"] = round(
                phases["first_boot"] + (tests_started_at - run["started_at"]), 2)

        if run["reason"] == "checkpoint":
            tests_finished_at = run["started_at"] + run["seconds"]
            break
        if run["reason"] == "rosautotest_failure":
            failure_reason = "rosautotest_failure"
            break
        if run["reason"] == "exited":
            restart_reasons.append("reboot")
        elif run["reason"] in ("crash", "hang", "test_timeout"):
            if run["reason"] == "test_timeout":
                timed_out_test = run["test"]
                print("test timeout: %s after %.0f s"
                      % (timed_out_test, run["test_seconds"]),
                      file=sys.stderr, flush=True)
            restart_reasons.append(restart_reason_entry(run))
        else:
            failure_reason = "tests_" + run["reason"]
            break
        if (in_tests and started_marker is None
                and run["reason"] in ("crash", "hang")):
            failed_boots += 1
            if failed_boots >= MAX_FAILED_BOOTS:
                failure_reason = "boot_loop"
                break
        else:
            failed_boots = 0
        if len(restart_reasons) > args.max_restarts:
            failure_reason = "too_many_restarts"
            break

    if tests_started_at is not None:
        end = tests_finished_at or time.monotonic()
        phases["tests"] = round(end - tests_started_at, 2)

    total_seconds = time.monotonic() - start
    results = junit.parse_serial_file(serial_path)
    junit_path = os.path.join(out_dir, "junit.xml")
    if results:
        junit.write_junit(results, junit_path)

    passed = failure_reason is None and tests_started_at is not None
    if passed:
        reason = "checkpoint"
    else:
        reason = failure_reason or "tests_did_not_start"

    result = {
        "pass": passed,
        "reason": reason,
        "seconds": round(total_seconds, 2),
        "firmware": args.firmware,
        "accel": args.accel,
        "memory": args.memory,
        "smp": args.smp,
        "iso": iso,
        "only": args.only,
        "disk": disk_path,
        "boots": boots,
        "restarts": len(restart_reasons),
        "restart_reasons": restart_reasons,
        "phases": phases,
        "qemu_command": qemu_commands[-1]["command"] if qemu_commands else [],
        "qemu_commands": qemu_commands,
        "totals": junit.summarize(results),
        "modules": module_totals(results),
        "serial_log": serial_path,
        "junit": junit_path if results else None,
    }
    if timed_out_test is not None:
        result["test"] = timed_out_test
    if not passed:
        result["last_lines"] = extract_last_lines(read_log_text(serial_path))

    result_path = os.path.join(out_dir, "result.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")

    print(json.dumps({key: result[key] for key in (
        "pass", "reason", "seconds", "phases", "restarts", "totals")}))
    return 0 if passed else 1


def _add_common_args(parser):
    parser.add_argument(
        "--firmware", choices=("bios", "uefi"), default="bios",
        help="Firmware mode (default: bios)",
    )
    parser.add_argument(
        "--accel", choices=("kvm", "tcg"), default=None,
        help="Acceleration (default: kvm when /dev/kvm is usable, else tcg)",
    )
    parser.add_argument(
        "--memory", type=int, default=DEFAULT_MEMORY,
        help="Guest memory in MiB (default: %d)" % DEFAULT_MEMORY,
    )
    parser.add_argument(
        "--smp", type=int, default=DEFAULT_SMP,
        help="Number of vCPUs (default: %d)" % DEFAULT_SMP,
    )
    parser.add_argument(
        "--ovmf-code", default=DEFAULT_OVMF_CODE,
        help="Path to OVMF_CODE_4M.fd (default: %s)" % DEFAULT_OVMF_CODE,
    )
    parser.add_argument(
        "--ovmf-vars", default=DEFAULT_OVMF_VARS,
        help="Path to OVMF_VARS_4M.fd (default: %s)" % DEFAULT_OVMF_VARS,
    )


def parse_args(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    mode = "full"
    if argv and argv[0] in ("install", "run"):
        mode = argv.pop(0)

    if mode == "install":
        parser = argparse.ArgumentParser(
            prog="qemu-regtest.py install",
            description="Install the regression-test CD and stop before the "
                        "tests run, leaving a reusable base disk.",
        )
        parser.add_argument("iso", help="Path to testcd.iso")
        parser.add_argument("--disk", required=True,
                            help="Base disk to create (qcow2)")
        parser.add_argument("--out", default=None,
                            help="Log directory (default: <disk>.install)")
        parser.add_argument(
            "--timeout", type=float, default=DEFAULT_TIMEOUT,
            help="Overall timeout in seconds (default: %d)" % DEFAULT_TIMEOUT)
        parser.add_argument(
            "--install-timeout", type=float, default=DEFAULT_INSTALL_TIMEOUT,
            help="Timeout for the install phase in seconds (default: %d)"
                 % DEFAULT_INSTALL_TIMEOUT)
        parser.add_argument(
            "--boot-timeout", type=float, default=DEFAULT_BOOT_TIMEOUT,
            help="Timeout for a setup boot in seconds (default: %d)"
                 % DEFAULT_BOOT_TIMEOUT)
    elif mode == "run":
        parser = argparse.ArgumentParser(
            prog="qemu-regtest.py run",
            description="Boot a copy-on-write overlay of an installed base "
                        "disk and run one shard of the regression suite.",
        )
        parser.add_argument("--disk", required=True,
                            help="Installed base disk (qcow2)")
        parser.add_argument("--shard", required=True, metavar="K/N",
                            help="Shard index (0-based) and shard count")
        parser.add_argument("--out", required=True,
                            help="Output directory for the overlay, serial.log, "
                                 "result.json and junit.xml")
        parser.add_argument(
            "--test-files", default=None,
            help="test-files.txt written by the install run; the binaries "
                 "are split into shards (falls back to the files listed in "
                 "--module-durations)")
        parser.add_argument(
            "--module-durations", default=DEFAULT_MODULE_DURATIONS,
            help="Per-module duration JSON (default: %s)"
                 % DEFAULT_MODULE_DURATIONS)
        parser.add_argument(
            "--max-restarts", type=int, default=DEFAULT_MAX_RESTARTS,
            help="Restarts allowed after a guest crash or hang (default: %d)"
                 % DEFAULT_MAX_RESTARTS)
        parser.add_argument(
            "--timeout", type=float, default=DEFAULT_TIMEOUT,
            help="Overall timeout in seconds (default: %d)" % DEFAULT_TIMEOUT)
        parser.add_argument(
            "--boot-timeout", type=float, default=DEFAULT_BOOT_TIMEOUT,
            help="Timeout for a boot before rosautotest starts (default: %d)"
                 % DEFAULT_BOOT_TIMEOUT)
        parser.add_argument(
            "--hang-timeout", type=float, default=DEFAULT_HANG_TIMEOUT,
            help="Silence before a running test VM is considered hung "
                 "(default: %d)" % DEFAULT_HANG_TIMEOUT)
        parser.add_argument(
            "--test-timeout", type=float, default=DEFAULT_TEST_TIMEOUT,
            help="Longest a single test may run, counted from its start line "
                 "(default: %d; 0 disables the limit)" % DEFAULT_TEST_TIMEOUT)
    else:
        parser = argparse.ArgumentParser(
            description="Run the rosautotest regression suite in QEMU.  The "
                        "legacy single-run form does install, first boot and "
                        "tests in one run; 'install' and 'run' split those "
                        "into a reusable base disk and shards.",
        )
        parser.add_argument("iso", help="Path to testcd.iso")
        parser.add_argument(
            "--out", required=True,
            help="Output directory for the disk, serial.log, result.json and "
                 "junit.xml",
        )
        parser.add_argument(
            "--only", action="append", default=[], metavar="MODULE[:TEST]",
            help="Run only this module (all its tests) or one test; repeatable",
        )
        parser.add_argument(
            "--max-restarts", type=int, default=DEFAULT_MAX_RESTARTS,
            help="Restarts allowed after a guest crash or hang (default: %d)"
                 % DEFAULT_MAX_RESTARTS)
        parser.add_argument(
            "--timeout", type=float, default=DEFAULT_TIMEOUT,
            help="Overall timeout in seconds (default: %d)" % DEFAULT_TIMEOUT)
        parser.add_argument(
            "--install-timeout", type=float, default=DEFAULT_INSTALL_TIMEOUT,
            help="Timeout for the install phase in seconds (default: %d)"
                 % DEFAULT_INSTALL_TIMEOUT)
        parser.add_argument(
            "--boot-timeout", type=float, default=DEFAULT_BOOT_TIMEOUT,
            help="Timeout for a boot before rosautotest starts (default: %d)"
                 % DEFAULT_BOOT_TIMEOUT)
        parser.add_argument(
            "--hang-timeout", type=float, default=DEFAULT_HANG_TIMEOUT,
            help="Silence before a running test VM is considered hung "
                 "(default: %d)" % DEFAULT_HANG_TIMEOUT)
        parser.add_argument(
            "--test-timeout", type=float, default=DEFAULT_TEST_TIMEOUT,
            help="Longest a single test may run, counted from its start line "
                 "(default: %d; 0 disables the limit)" % DEFAULT_TEST_TIMEOUT)

    _add_common_args(parser)
    args = parser.parse_args(argv)
    args.mode = mode
    if args.accel is None:
        args.accel = "kvm" if kvm_available() else "tcg"
    return args


def main(argv=None):
    args = parse_args(argv)
    if args.mode == "install":
        return run_install(args)
    if args.mode == "run":
        return run_shard(args)
    return run_regtest(args)


if __name__ == "__main__":
    sys.exit(main())
