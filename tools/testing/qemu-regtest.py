#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Run the rosautotest suite from the live CD and emit JUnit XML
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Boot the live regression-test CD and run rosautotest from a test disk.

Each run attaches the testcd ISO, which is read-only and shared by every
shard, and one raw FAT test disk. The CD's Run value starts
``nobleos-shard.cmd`` from the test disk; the launcher copies the test
binaries off the live image, applies the shard's skip list and starts
rosautotest with its journal on the test disk.

A guest bugcheck, a hang or a test that runs longer than --test-timeout
restarts the VM from the same ISO and test disk. The live registry starts
fresh on every boot, so rosautotest resumes from the journal on the disk and
skips the test that was cut off.

An exclude list (--exclude, or --exclude-known for the checked-in
known-failures file) is written to ``\\nobleos-shard\\exclude.txt``; the
launcher passes it to every rosautotest invocation as ``/x``.

The serial output is parsed by rosautotest-junit.py into junit.xml.
"""

import argparse
import errno
import importlib.util
import json
import os
import re
import shutil
import struct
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


def _load_gate_module():
    path = os.path.join(_HERE, "check-known-failures.py")
    spec = importlib.util.spec_from_file_location("check_known_failures", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load_gate_module()

DEFAULT_TIMEOUT = 6 * 60 * 60
DEFAULT_MAX_RESTARTS = 50
DEFAULT_BOOT_TIMEOUT = 20 * 60
DEFAULT_HANG_TIMEOUT = 10 * 60
DEFAULT_TEST_TIMEOUT = 20 * 60
# Consecutive boots before rosautotest starts that crash or hang without
# making progress.
MAX_START_BOOTS = 4
# Consecutive test-phase boots that crash or hang before rosautotest resumes.
# Such a boot makes no progress (a corrupt journal, for example), so
# restarting it again is pointless.
MAX_FAILED_BOOTS = 3

# The test disk is a raw image with an MBR and one FAT32 partition. The
# filesystem must live in a partition: ReactOS does not assign a drive letter
# to a bare filesystem on a fixed disk. 2 GiB holds the copied binaries, the
# work folder and the journal; the live image has no paging file, so the
# guest memory (--memory) is what the tests get.
DEFAULT_TEST_DISK_SIZE = 2 * 1024 * 1024 * 1024
TEST_DISK_PARTITION_LBA = 2048
FAT32_LBA_TYPE = 0x0C

CHECKPOINT = "SYSREG_CHECKPOINT:THIRDBOOT_COMPLETE"
# The launcher prints this after running the module:test selectors of a
# subset, which do not use the journal.
SUBSET_CHECKPOINT = "SYSREG_CHECKPOINT:SUBSET_COMPLETE"
ROSAUTOTEST_STARTED = "[ROSAUTOTEST] System uptime "
ROSAUTOTEST_FAILURE = "SYSREG_ROSAUTOTEST_FAILURE"
CRASH_MARKERS = ("*** Fatal System Error",)

SHARD_DIR = "nobleos-shard"
SHARD_SCRIPT = os.path.join(_HERE, "guest", "nobleos-shard.cmd")
DEFAULT_MODULE_DURATIONS = os.path.join(_HERE, "module-durations.json")
DEFAULT_KNOWN_FAILURES = os.path.join(_HERE, "known-failures.txt")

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


def load_gating_durations(path):
    """Read the gating-set seconds from a module-durations.json-like file.

    A module entry may carry ``gating_seconds`` (the time of its test cases
    that are not listed as known failures); without it the full ``seconds``
    is used, so an older file keeps balancing unchanged.
    """
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    modules = data.get("modules", data) if isinstance(data, dict) else {}
    durations = {}
    for module, value in modules.items():
        if isinstance(value, dict):
            seconds = value.get("gating_seconds", value.get("seconds", 0.0))
        else:
            seconds = value
        durations[str(module)] = max(float(seconds or 0.0), 0.0)
    return durations


def load_exclude_file(path):
    """Read a ``module:test`` exclude list, one entry per line.

    The format is the one check-known-failures.py parses, so the gate and the
    launcher agree on what a valid entry is.
    """
    return gate.load_excluded(path)


def load_known_failures_exclusions(path, firmware=None):
    """Return every entry of a known-failures file as an exclude list.

    All entries are taken, whatever their reason and profile, because an
    excluded test cannot fail the gate in any profile.  With `firmware`
    given, entries that are known failures only on the other firmware are
    left out: they still have to run here, so a failure of theirs is caught.
    """
    with open(path, "r", encoding="utf-8") as f:
        known = gate.parse_known_failures(f.read(), firmware=firmware)
    return list(known)


def resolve_exclusions(exclude_path, exclude_known, firmware=None):
    """Return (entries, source) for --exclude/--exclude-known.

    `source` is None when neither option was given.  `--exclude-known` reads
    the checked-in known-failures file, scoped to `firmware` when given.
    """
    if exclude_path and exclude_known:
        raise ValueError("--exclude and --exclude-known cannot be combined")
    if exclude_path:
        return load_exclude_file(exclude_path), os.path.abspath(exclude_path)
    if exclude_known:
        return (load_known_failures_exclusions(DEFAULT_KNOWN_FAILURES,
                                               firmware),
                DEFAULT_KNOWN_FAILURES)
    return [], None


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


def test_disk_mbr(partition_size):
    """Return a one-partition MBR for the FAT32 test disk."""
    sectors = partition_size // 512
    entry = struct.pack(
        "<B3sB3sII",
        0x80,          # bootable
        b"\xfe\xff\xff",  # CHS start: LBA-only marker
        FAT32_LBA_TYPE,
        b"\xfe\xff\xff",  # CHS end: LBA-only marker
        TEST_DISK_PARTITION_LBA,
        sectors,
    )
    mbr = bytearray(512)
    mbr[446:446 + len(entry)] = entry
    mbr[510:512] = b"\x55\xaa"
    return bytes(mbr)


def _copy_data_extents(src, dst, offset, size):
    """Copy only the allocated ranges of `src` into `dst` at `offset`.

    The formatted FAT filesystem is mostly holes: its FAT tables and the
    files are a small fraction of the 2 GiB.  Writing the holes out would
    make every test disk cost 2 GiB of host I/O, so copy the data extents
    only and leave the destination zero-filled (sparse) elsewhere.  Fall
    back to a plain copy on filesystems without SEEK_DATA/SEEK_HOLE.
    """
    src_fd = src.fileno()
    pos = 0
    while pos < size:
        try:
            data = os.lseek(src_fd, pos, os.SEEK_DATA)
        except OSError as e:
            if e.errno in (errno.ENXIO,):
                return
            src.seek(0)
            dst.seek(offset)
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    return
                dst.write(chunk)
            return
        hole = os.lseek(src_fd, data, os.SEEK_HOLE)
        hole = min(hole, size)
        src.seek(data)
        dst.seek(offset + data)
        remaining = hole - data
        while remaining > 0:
            chunk = src.read(min(remaining, 1024 * 1024))
            if not chunk:
                return
            dst.write(chunk)
            remaining -= len(chunk)
        pos = hole


def make_test_disk(path, skip_list=None, selectors=None, exclude_list=None,
                   size=DEFAULT_TEST_DISK_SIZE):
    """Create the writable FAT test disk attached to the guest.

    It always carries the launcher in ``\\nobleos-shard``.  A shard run adds
    ``skip.txt`` with the test binaries that belong to the other shards; a
    subset run adds ``subset.txt`` with the selectors the launcher reads; an
    excluding run adds ``exclude.txt`` with the ``module:test`` lines that
    rosautotest must not run.  The ``\\work`` and ``\\rosautotest`` folders
    are created here so the launcher can use them without needing write
    access elsewhere.
    """
    for tool in ("mkfs.vfat", "mmd", "mcopy"):
        if shutil.which(tool) is None:
            raise RuntimeError("required host tool not found: %s" % tool)

    partition_size = size - TEST_DISK_PARTITION_LBA * 512
    fd, partition = tempfile.mkstemp(prefix="nobleos-testdisk-", suffix=".fat")
    os.close(fd)
    try:
        with open(partition, "wb") as f:
            f.truncate(partition_size)
        _run_tool(["mkfs.vfat", "-F", "32", "-n", "NOBLEOS", partition])
        for directory in (SHARD_DIR, "work", "rosautotest"):
            _run_tool(["mmd", "-i", partition, "::/" + directory])

        def copy_text(guest_name, text):
            fd, tmp = tempfile.mkstemp(prefix="nobleos-testdisk-", suffix=".txt")
            try:
                with os.fdopen(fd, "w", encoding="utf-8",
                               newline="\r\n") as f:
                    f.write(text)
                _run_tool(["mcopy", "-o", "-i", partition, tmp,
                           "::/%s/%s" % (SHARD_DIR, guest_name)])
            finally:
                os.unlink(tmp)

        with open(SHARD_SCRIPT, "r", encoding="utf-8") as f:
            copy_text("shard.cmd", f.read())
        if skip_list is not None:
            copy_text("skip.txt", "".join(name + "\n" for name in skip_list))
        if selectors is not None:
            copy_text("subset.txt", "".join(s + "\n" for s in selectors))
        if exclude_list is not None:
            copy_text("exclude.txt",
                      "".join(entry + "\n" for entry in exclude_list))

        with open(path, "wb") as f:
            f.truncate(size)
            f.seek(0)
            f.write(test_disk_mbr(partition_size))
            with open(partition, "rb") as src:
                _copy_data_extents(src, f, TEST_DISK_PARTITION_LBA * 512,
                                   partition_size)
    finally:
        os.unlink(partition)


def read_test_disk_file(path, guest_name):
    """Read a text file from the FAT partition of the test disk."""
    result = subprocess.run(
        ["mtype", "-i", "%s@@%d" % (path, TEST_DISK_PARTITION_LBA * 512),
         "::/%s/%s" % (SHARD_DIR, guest_name)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return result.stdout.decode("utf-8", "replace")


def list_iso_test_files(iso):
    """Return the test binary names under /reactos/bin on the live image.

    The test binaries come from the build (add_rostests_file puts them on the
    live image), so the harness needs no install run or guest-side list.
    """
    if shutil.which("xorriso") is None:
        raise RuntimeError("required host tool not found: xorriso")
    result = subprocess.run(
        ["xorriso", "-indev", iso, "-find", "/reactos/bin",
         "-maxdepth", "1", "-exec", "echo"],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True,
    ).stdout
    names = set()
    for line in result.splitlines():
        path = line.strip().strip("'")
        name = os.path.basename(path)
        if name.lower().endswith("test.exe") and is_test_binary(name):
            names.add(name)
    return sorted(names)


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
              monitor_path=None, checkpoint=CHECKPOINT, started_marker=None,
              started_deadline=None, started_hang_timeout=None):
    """Run QEMU until a terminal condition and return what happened.

    `test_timeout` bounds how long the current rosautotest test may run,
    counted from its "Running Wine Test" line; a test that keeps printing is
    cut off with reason "test_timeout" instead of running to the overall
    deadline.  Zero or None disables the limit.

    When `started_marker` appears in the serial output, the run switches to
    `started_deadline` and `started_hang_timeout`: the boot that starts the
    tests is bounded by the boot timeout only until the tests begin.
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

            if (started_marker is not None and started_deadline is not None
                    and found.get(started_marker) is not None):
                deadline = started_deadline
                hang_timeout = started_hang_timeout
                started_deadline = None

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


def selector_is_module(selector):
    """True when rosautotest treats the selector as a whole module.

    A selector ending in ``test`` is a test binary name (``kmtest`` or
    ``kernel32_apitest``) to rosautotest, not a module prefix, so it needs
    the argument passed to it.
    """
    return ":" not in selector and not selector.lower().endswith("test")


def selectors_use_journal(selectors):
    """True when every selector names a whole module.

    With only modules selected, the launcher hides the other modules' test
    binaries and runs one journaled rosautotest pass, just like a shard.  A
    module:test or test binary selector needs its own rosautotest
    invocation, which cannot use the journal.
    """
    return all(selector_is_module(selector) for selector in selectors)


def selector_matches_file(module, name):
    """Return True if a rosautotest module selector finds this test binary."""
    stem = os.path.basename(name)
    if stem.lower().endswith(".exe"):
        stem = stem[:-4]
    if module.lower().endswith("test"):
        return stem.lower() == module.lower()
    return module_of_test_file(name) == module


def selectors_skip_list(test_files, selectors):
    """Return the test binaries to hide for a subset run.

    rosautotest sees one directory, so every module that no selector names is
    hidden.  A selector that names one test binary keeps the module it lives
    in; rosautotest's argument then narrows the run to that binary or test.
    """
    keep = set()
    for selector in selectors:
        module = selector.split(":", 1)[0]
        matched = [name for name in test_files
                   if selector_matches_file(module, name)]
        if matched:
            keep.update(module_of_test_file(name) for name in matched)
        else:
            keep.add(module)
    return build_skip_list(test_files, keep)


def subset_checkpoint(selectors):
    return CHECKPOINT if selectors_use_journal(selectors) else SUBSET_CHECKPOINT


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


def run_regtest(args):
    iso = os.path.abspath(args.iso)
    if not os.path.isfile(iso):
        print("ISO not found: %s" % iso, file=sys.stderr)
        return 1
    use_kvm = _check_common(args)
    if use_kvm is None:
        return 2

    try:
        for selector in args.only:
            parse_selector(selector)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    if args.shard and args.only:
        print("--shard and --only cannot be combined", file=sys.stderr)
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
        exclusions, exclusion_source = resolve_exclusions(
            args.exclude, args.exclude_known, args.firmware)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    except (OSError, gate.KnownFailuresError) as e:
        print("cannot read the exclude list: %s" % e, file=sys.stderr)
        return 2
    excluding = exclusion_source is not None
    if excluding:
        print("excluding %d test case(s) from %s"
              % (len(exclusions), exclusion_source),
              file=sys.stderr, flush=True)
    try:
        if args.test_files:
            test_files = load_test_files(args.test_files)
        else:
            test_files = list_iso_test_files(iso)
    except (OSError, ValueError, TypeError, RuntimeError,
            subprocess.CalledProcessError) as e:
        print("cannot list the test binaries: %s" % e, file=sys.stderr)
        return 2
    if not test_files:
        print("no test binaries on %s (expected them under /reactos/bin)"
              % iso, file=sys.stderr)
        return 2
    with open(os.path.join(out_dir, "test-files.txt"), "w",
              encoding="utf-8") as f:
        f.write("".join(name + "\n" for name in test_files))

    modules = set(durations)
    modules.update(module_of_test_file(name) for name in test_files)

    shard_info = None
    skip_list = []
    selectors = None
    checkpoint = CHECKPOINT
    shard_weights = durations
    weights_source = "full"
    if args.shard and excluding:
        # Balance by the time the gating set spends in each module, since the
        # excluded cases never run.
        try:
            shard_weights = load_gating_durations(args.module_durations)
        except (OSError, ValueError, TypeError) as e:
            print("cannot read %s: %s" % (args.module_durations, e),
                  file=sys.stderr)
            return 2
        weights_source = "gating"

    if args.shard:
        try:
            index, count = parse_shard(args.shard)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
        shard_modules = split_shards(modules, shard_weights, count)[index]
        skip_list = build_skip_list(test_files, shard_modules)
        shard_info = {
            "index": index,
            "count": count,
            "modules": shard_modules,
            "test_files": len(test_files),
            "skipped_files": len(skip_list),
            "weights": weights_source,
        }
        print("shard %d/%d: %d modules, hiding %d test binaries (%s weights)"
              % (index, count, len(shard_modules), len(skip_list),
                 weights_source),
              file=sys.stderr, flush=True)
    elif args.only:
        selectors = list(args.only)
        skip_list = selectors_skip_list(test_files, selectors)
        checkpoint = subset_checkpoint(selectors)
        print("subset: %d selector(s), hiding %d test binaries"
              % (len(selectors), len(skip_list)),
              file=sys.stderr, flush=True)

    test_disk = os.path.join(out_dir, "testdisk.img")
    if os.path.exists(test_disk):
        os.unlink(test_disk)
    try:
        make_test_disk(
            test_disk,
            skip_list=skip_list if (args.shard or args.only) else None,
            selectors=selectors,
            exclude_list=exclusions if excluding else None)
    except RuntimeError as e:
        print("cannot create the test disk: %s" % e, file=sys.stderr)
        return 2

    serial_path = os.path.join(out_dir, "serial.log")
    if os.path.exists(serial_path):
        os.unlink(serial_path)

    start = time.monotonic()
    overall_deadline = start + args.timeout
    restart_reasons = []
    qemu_commands = []
    phases = {"first_boot": 0.0, "tests": 0.0}
    tests_started_at = None
    tests_finished_at = None
    start_boots = 0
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

    def make_command(serial_append, ovmf_vars, monitor_path):
        return build_qemu_command(
            iso_path=iso,
            firmware=args.firmware,
            out_dir=out_dir,
            serial_log_path=serial_path,
            monitor_sock_path=monitor_path,
            smp=args.smp,
            memory=args.memory,
            ovmf_code=args.ovmf_code,
            ovmf_vars=ovmf_vars,
            use_kvm=use_kvm,
            disk_path=test_disk,
            disk_format="raw",
            boot="d",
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
        cmd = make_command(True, ovmf_vars, monitor_path)
        qemu_commands.append({"phase": "tests" if in_tests else "first_boot",
                              "command": cmd})
        run = watch_run(
            cmd, out_dir, boots, serial_path,
            deadline=deadline, hang_timeout=hang_timeout,
            test_timeout=test_timeout,
            markers=(checkpoint, ROSAUTOTEST_FAILURE, ROSAUTOTEST_STARTED)
            + CRASH_MARKERS,
            monitor_path=monitor_path, checkpoint=checkpoint,
            started_marker=None if in_tests else ROSAUTOTEST_STARTED,
            started_deadline=None if in_tests else overall_deadline,
            started_hang_timeout=None if in_tests else args.hang_timeout,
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
                restart_reasons.append("start_" + run["reason"])
                start_boots += 1
                if (start_boots > MAX_START_BOOTS
                        or len(restart_reasons) > args.max_restarts):
                    failure_reason = "tests_did_not_start"
                    break
                continue
            elif run["reason"] != "exited":
                failure_reason = "start_" + run["reason"]
                break
            else:
                start_boots += 1
                if (start_boots > MAX_START_BOOTS
                        or len(restart_reasons) > args.max_restarts):
                    failure_reason = "tests_did_not_start"
                    break
                phases["first_boot"] = round(
                    phases["first_boot"] + run["seconds"], 2)
                continue

        # rosautotest has started at some point. A boot that started it
        # belongs partly to the "first boot" phase, up to the marker.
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
        # A failure before rosautotest starts is a start result, not a test
        # result: it must not look like a missing test in the merged report.
        results.append(junit.TestResult(
            module="start", test="run", status=junit.ERROR,
            seconds=round(total_seconds, 2), message=reason))

    result = {
        "pass": passed,
        "reason": reason,
        "seconds": round(total_seconds, 2),
        "firmware": args.firmware,
        "accel": args.accel,
        "memory": args.memory,
        "smp": args.smp,
        "iso": iso,
        "test_disk": test_disk,
        "boots": boots,
        "restarts": len(restart_reasons),
        "restart_reasons": restart_reasons,
        "phases": phases,
        "qemu_command": qemu_commands[-1]["command"] if qemu_commands else [],
        "qemu_commands": qemu_commands,
        "totals": junit.summarize(results),
        "modules": module_totals(results),
        "serial_log": serial_path,
        "test_files": test_files,
    }
    if shard_info is not None:
        result["shard"] = shard_info
    if selectors is not None:
        result["only"] = selectors
    if excluding:
        result["excluded"] = {
            "count": len(exclusions),
            "source": exclusion_source,
            "entries": exclusions,
        }
    if timed_out_test is not None:
        result["test"] = timed_out_test
    if not passed:
        result["last_lines"] = extract_last_lines(read_log_text(serial_path))
    _write_outputs(out_dir, result, results)

    print(json.dumps({key: result[key] for key in (
        "pass", "reason", "seconds", "phases", "restarts", "totals", "shard")
        if key in result}))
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
    parser = argparse.ArgumentParser(
        description="Boot the live regression-test CD with a writable test "
                    "disk and run rosautotest in QEMU.",
    )
    parser.add_argument("iso", help="Path to testcd.iso")
    parser.add_argument(
        "--out", required=True,
        help="Output directory for the test disk, serial.log, result.json "
             "and junit.xml",
    )
    parser.add_argument(
        "--shard", default=None, metavar="K/N",
        help="Run one shard of the suite (0-based index and shard count); "
             "the other shards' test binaries are hidden",
    )
    parser.add_argument(
        "--only", action="append", default=[], metavar="MODULE[:TEST]",
        help="Run only this module (all its tests) or one test; repeatable",
    )
    parser.add_argument(
        "--exclude", default=None, metavar="FILE",
        help="module:test lines that rosautotest must not run; the launcher "
             "passes the list to every rosautotest invocation",
    )
    parser.add_argument(
        "--exclude-known", action="store_true",
        help="exclude every entry of tools/testing/known-failures.txt "
             "(implies --exclude with that file)",
    )
    parser.add_argument(
        "--test-files", default=None,
        help="test-files.txt to split into shards (default: list the test "
             "binaries under /reactos/bin on the ISO)",
    )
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

    _add_common_args(parser)
    args = parser.parse_args(argv)
    if args.accel is None:
        args.accel = "kvm" if kvm_available() else "tcg"
    return args


def main(argv=None):
    args = parse_args(argv)
    return run_regtest(args)


if __name__ == "__main__":
    sys.exit(main())
