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
3. tests: keep booting the disk while rosautotest runs. A guest bugcheck or a
   hang restarts the VM; rosautotest resumes from its journal and skips the
   test that crashed.

The serial output is parsed by rosautotest-junit.py into junit.xml.
"""

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import time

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
DISK_SIZE = "8G"
MAX_SETUP_BOOTS = 4

CHECKPOINT = "SYSREG_CHECKPOINT:THIRDBOOT_COMPLETE"
# rosautotest prints CHECKPOINT after every invocation, so a subset run needs
# its own marker for "all selectors have finished".
SUBSET_CHECKPOINT = "SYSREG_CHECKPOINT:SUBSET_COMPLETE"
ROSAUTOTEST_STARTED = "[ROSAUTOTEST] System uptime "
ROSAUTOTEST_FAILURE = "SYSREG_ROSAUTOTEST_FAILURE"
CRASH_MARKERS = ("*** Fatal System Error",)

SELECTOR_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")


class SerialTail:
    """Incrementally read text appended to a serial log, keeping a small tail
    so markers split across reads are still found."""

    def __init__(self, path):
        self.path = path
        self.offset = os.path.getsize(path) if os.path.exists(path) else 0
        self.tail = ""

    def read_new(self):
        if not os.path.exists(self.path):
            return ""
        size = os.path.getsize(self.path)
        if size < self.offset:
            self.offset = 0
            self.tail = ""
        if size == self.offset:
            return ""
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            data = f.read(size - self.offset)
        self.offset = size
        text = self.tail + data.decode("utf-8", "replace")
        self.tail = text[-2048:]
        return text


def _terminal_reason(found, checkpoint):
    if found.get(checkpoint) is not None:
        return "checkpoint"
    if found.get(ROSAUTOTEST_FAILURE) is not None:
        return "rosautotest_failure"
    if any(found.get(marker) is not None for marker in CRASH_MARKERS):
        return "crash"
    return None


def watch_run(cmd, out_dir, run_index, serial_path, deadline,
              hang_timeout=None, markers=(), monitor_path=None,
              checkpoint=CHECKPOINT):
    """Run QEMU until a terminal condition and return what happened."""
    stderr_path = os.path.join(out_dir, "qemu-%02d.stderr.log" % run_index)
    if monitor_path is None:
        monitor_path, _ = choose_monitor_sock_path(out_dir)
    if os.path.exists(monitor_path):
        os.unlink(monitor_path)

    proc, stderr_file = start_qemu(cmd, stderr_path)
    monitor = QemuMonitor(monitor_path)
    monitor.connect(timeout=10.0)
    serial = SerialTail(serial_path)
    found = {marker: None for marker in markers}
    start = time.monotonic()
    last_data = start
    reason = None

    try:
        while True:
            now = time.monotonic()
            chunk = serial.read_new()
            if chunk:
                last_data = now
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
    }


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

    section = "[GuiRunOnce]\n" + "\n".join(reversed(commands)) + "\n"

    pattern = re.compile(r"(?ms)^\[GuiRunOnce\][^\n]*\n.*?(?=^\[|\Z)")
    if pattern.search(text):
        return pattern.sub(lambda _match: section, text, count=1)
    return text.rstrip("\n") + "\n\n" + section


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


def make_subset_iso(iso, out_dir, selectors):
    """Copy the ISO with [GuiRunOnce] replaced to run only the selectors."""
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
    patched = os.path.join(out_dir, "unattend-subset.inf")
    with open(patched, "w", encoding="utf-8") as f:
        f.write(subset_unattend_text(text, selectors))

    subset_iso = os.path.join(out_dir, "bootcdregtest-subset.iso")
    subprocess.run(
        ["xorriso", "-indev", iso, "-outdev", subset_iso,
         "-overwrite", "on", "-boot_image", "any", "keep",
         "-map", patched, iso_unattend_path,
         "-return_with", "SORRY", "0",
         "-commit", "-end"],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    return subset_iso


def module_totals(results):
    modules = {}
    order = []
    for result in results:
        if result.module not in modules:
            modules[result.module] = []
            order.append(result.module)
        modules[result.module].append(result)
    return {module: junit.summarize(modules[module]) for module in order}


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
    failure_reason = None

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

        monitor_path, _ = choose_monitor_sock_path(out_dir)
        cmd = make_command("c", False, True, ovmf_vars, monitor_path)
        qemu_commands.append({"phase": "tests" if in_tests else "first_boot",
                              "command": cmd})
        run = watch_run(
            cmd, out_dir, boots, serial_path,
            deadline=deadline, hang_timeout=hang_timeout,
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
            elif run["reason"] in ("crash", "hang"):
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
        elif run["reason"] in ("crash", "hang"):
            restart_reasons.append(run["reason"])
        else:
            failure_reason = "tests_" + run["reason"]
            break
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
    if not passed:
        result["last_lines"] = extract_last_lines(read_log_text(serial_path))

    result_path = os.path.join(out_dir, "result.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")

    print(json.dumps({key: result[key] for key in (
        "pass", "reason", "seconds", "phases", "restarts", "totals")}))
    return 0 if passed else 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Run the rosautotest regression suite in QEMU."
    )
    parser.add_argument("iso", help="Path to bootcdregtest.iso")
    parser.add_argument(
        "--out", required=True,
        help="Output directory for the disk, serial.log, result.json and junit.xml",
    )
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
        "--only", action="append", default=[], metavar="MODULE[:TEST]",
        help="Run only this module (all its tests) or one test; repeatable",
    )
    parser.add_argument(
        "--max-restarts", type=int, default=DEFAULT_MAX_RESTARTS,
        help="Restarts allowed after a guest crash or hang (default: %d)"
             % DEFAULT_MAX_RESTARTS,
    )
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT,
        help="Overall timeout in seconds (default: %d)" % DEFAULT_TIMEOUT,
    )
    parser.add_argument(
        "--install-timeout", type=float, default=DEFAULT_INSTALL_TIMEOUT,
        help="Timeout for the install phase in seconds (default: %d)"
             % DEFAULT_INSTALL_TIMEOUT,
    )
    parser.add_argument(
        "--boot-timeout", type=float, default=DEFAULT_BOOT_TIMEOUT,
        help="Timeout for a boot before rosautotest starts (default: %d)"
             % DEFAULT_BOOT_TIMEOUT,
    )
    parser.add_argument(
        "--hang-timeout", type=float, default=DEFAULT_HANG_TIMEOUT,
        help="Silence before a running test VM is considered hung (default: %d)"
             % DEFAULT_HANG_TIMEOUT,
    )
    parser.add_argument(
        "--ovmf-code", default=DEFAULT_OVMF_CODE,
        help="Path to OVMF_CODE_4M.fd (default: %s)" % DEFAULT_OVMF_CODE,
    )
    parser.add_argument(
        "--ovmf-vars", default=DEFAULT_OVMF_VARS,
        help="Path to OVMF_VARS_4M.fd (default: %s)" % DEFAULT_OVMF_VARS,
    )
    args = parser.parse_args(argv)
    if args.accel is None:
        args.accel = "kvm" if kvm_available() else "tcg"
    return args


def main(argv=None):
    args = parse_args(argv)
    return run_regtest(args)


if __name__ == "__main__":
    sys.exit(main())
