#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-3.0-or-later (https://spdx.org/licenses/GPL-3.0-or-later)
# PURPOSE:     Decide the mode, the skip and the shard matrix of a regression run
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Decide what a regression-test workflow run should do.

The workflow calls this from its ``plan`` job for every event:

* a pull request runs the gating set on two shards, unless it changes the
  regression harness or carries the ``regtest-full`` label, in which case it
  runs the full suite on four shards;
* a pull request whose changed files are all documentation is skipped (the
  gate job still reports success, so the required check is not blocked);
* the nightly schedule runs the full suite on four shards on both BIOS and
  UEFI;
* a manual dispatch runs the requested mode on the requested firmware.

The firmware list is part of the plan, so the shard and gate jobs take their
firmware from a matrix: pull requests always run BIOS, the nightly runs BIOS
and UEFI, and a dispatch runs the one firmware it was given.

A manual dispatch may pass ``--only`` selectors for a bisect.  Those selectors
run as one subset on one shard, because qemu-regtest.py does not accept
``--shard`` and ``--only`` together.

The allow list for the documentation-only skip is the one in section 5.1.3 of
``docs/research/regtest-suite-audit.md``, extended with the documentation paths
that only exist in this tree (``docs/**``, ``LICENSE*``, ``CREDITS`` and
``.github/ISSUE_TEMPLATE/**``).

Usage:
    plan-regtest.py --event pull_request --base BASE --head HEAD \\
        --labels regtest-full --github-output "${GITHUB_OUTPUT}"

Outputs (written to ``--github-output`` when given, otherwise printed as
JSON): ``mode``, ``skip``, ``firmware`` (a JSON list), ``shard_count``,
``shards`` (a JSON list) and ``only`` (a JSON list).
"""

import argparse
import json
import os
import re
import subprocess
import sys

# Keep this in step with qemu-regtest.py's SELECTOR_RE, so a bad selector is
# rejected before a build starts instead of inside a shard job.
SELECTOR_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")

FIRMWARES = ("bios", "uefi")

# A change here needs the whole suite to prove it: the harness, the test
# runner or the workflow itself.
HARNESS_PATHS = (
    "tools/testing/",
    "modules/rostests/rosautotest/",
)
HARNESS_FILES = (".github/workflows/test.yml",)

# Paths that cannot change the regression-test image, so the run is skipped.
# Section 5.1.3 of the suite audit is the source for the generated and tool
# paths; the rest are the documentation paths named by the workflow brief.
DOC_PREFIXES = (
    "media/doc/",
    "docs/",
    ".github/ISSUE_TEMPLATE/",
)
DOC_FILES = ("CREDITS",)
HOST_TEST_PREFIX = "tests/host/"
TOOLS_PREFIX = "tools/"
TOOLS_HARNESS_PREFIXES = (
    "tools/testing/",
    "tools/container/",
    "tools/toolchain/",
)
WORKFLOW_PREFIX = ".github/workflows/"
WORKFLOW_DOC_FILES = (".github/workflows/test.yml",
                      ".github/workflows/build.yml")


class PlanError(Exception):
    """The plan inputs are inconsistent."""


def touches_harness(path):
    """True when a changed path needs a full-suite run."""
    return (path in HARNESS_FILES
            or any(path.startswith(prefix) for prefix in HARNESS_PATHS))


def _is_doc_workflow(path):
    """True for a workflow file other than the two that build the image."""
    if not path.startswith(WORKFLOW_PREFIX):
        return False
    name = path[len(WORKFLOW_PREFIX):]
    if "/" in name or not name.endswith(".yml"):
        return False
    return path not in WORKFLOW_DOC_FILES


def is_docs_path(path):
    """True when a changed path is on the documentation-only allow list."""
    if path.endswith(".md"):
        return True
    if path in DOC_FILES:
        return True
    if "/" not in path and path.startswith("LICENSE"):
        return True
    if any(path.startswith(prefix) for prefix in DOC_PREFIXES):
        return True
    if _is_doc_workflow(path):
        return True
    if path.startswith(HOST_TEST_PREFIX):
        return True
    if path.startswith(TOOLS_PREFIX):
        return not any(path.startswith(prefix)
                       for prefix in TOOLS_HARNESS_PREFIXES)
    return False


def parse_labels(text):
    """Split a comma-separated label list; blank entries are dropped."""
    return [label.strip() for label in text.split(",") if label.strip()]


def parse_selectors(text):
    """Split ``--only`` selectors on commas and whitespace, keeping order."""
    selectors = []
    for selector in re.split(r"[\s,]+", text or ""):
        selector = selector.strip()
        if not selector:
            continue
        if not SELECTOR_RE.match(selector):
            raise PlanError("invalid --only selector: %r" % selector)
        if ":" in selector:
            module, test = selector.split(":", 1)
            if not module or not test:
                raise PlanError("invalid --only selector: %r" % selector)
        if selector not in selectors:
            selectors.append(selector)
    return selectors


def build_plan(event, changed_files=(), labels=(), mode=None, only="",
               firmware=None):
    """Return the plan for one workflow event.

    ``changed_files`` only matters for a pull request; ``mode``, ``only``
    and ``firmware`` only matter for a manual dispatch.  A pull request
    always runs BIOS; the nightly runs BIOS and UEFI.
    """
    changed = [path for path in changed_files if path]
    label_set = set(labels)
    selectors = parse_selectors(only) if event == "workflow_dispatch" else []
    firmware = (firmware or "bios").strip()
    if firmware not in FIRMWARES:
        raise PlanError("invalid firmware: %r" % firmware)

    if event == "pull_request":
        firmwares = ["bios"]
        harness = [path for path in changed if touches_harness(path)]
        full_label = "regtest-full" in label_set
        if harness:
            mode = "full"
            reason = "pull request changes the regression harness (%s)" % harness[0]
        elif full_label:
            mode = "full"
            reason = "pull request carries the regtest-full label"
        else:
            mode = "gating"
            reason = "pull request runs the gating set"
        if full_label:
            # The label asks for a run even when the diff is documentation.
            skip = False
        else:
            skip = bool(changed) and all(is_docs_path(path) for path in changed)
        if skip:
            reason = "documentation-only change; the regression run is skipped"
        elif not changed and not full_label:
            reason = "no changed files were listed; running the regression"
    elif event == "schedule":
        firmwares = ["bios", "uefi"]
        mode = "full"
        skip = False
        reason = "nightly full run on BIOS and UEFI"
    elif event == "workflow_dispatch":
        firmwares = [firmware]
        mode = (mode or "gating").strip()
        if mode not in ("gating", "full"):
            raise PlanError("invalid dispatch mode: %r" % mode)
        skip = False
        reason = "manual %s run on %s" % (mode, firmware.upper())
    else:
        raise PlanError("unsupported event: %r" % event)

    if selectors:
        # qemu-regtest.py rejects --shard together with --only.
        shard_count = 1
        shards = [0]
        reason += "; --only runs the selected subset on one shard"
    else:
        shard_count = 2 if mode == "gating" else 4
        shards = list(range(shard_count))

    return {
        "mode": mode,
        "skip": skip,
        "firmware": firmwares,
        "shard_count": shard_count,
        "shards": shards,
        "only": selectors,
        "reason": reason,
    }


def read_changed_files(path):
    """Read one changed path per line, as ``git diff --name-only`` writes."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]
    except OSError as e:
        raise PlanError("cannot read %s: %s" % (path, e))


def git_changed_files(base, head):
    """Return ``git diff --name-only base...head``."""
    command = ["git", "diff", "--name-only", "%s...%s" % (base, head), "--"]
    try:
        result = subprocess.run(
            command, check=True, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8")
    except (OSError, subprocess.CalledProcessError) as e:
        detail = getattr(e, "stderr", "") or str(e)
        raise PlanError("git diff failed: %s" % detail.strip())
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def write_outputs(path, plan):
    """Append the plan to a GitHub Actions output file."""
    values = {
        "mode": plan["mode"],
        "skip": "true" if plan["skip"] else "false",
        "firmware": json.dumps(plan["firmware"], separators=(",", ":")),
        "shard_count": str(plan["shard_count"]),
        "shards": json.dumps(plan["shards"], separators=(",", ":")),
        "only": json.dumps(plan["only"]),
        "reason": plan["reason"].replace("\n", " "),
    }
    with open(path, "a", encoding="utf-8") as f:
        for key, value in values.items():
            f.write("%s=%s\n" % (key, value))


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Plan a regression-test workflow run.")
    parser.add_argument("--event", required=True,
                        choices=("pull_request", "schedule",
                                 "workflow_dispatch"))
    parser.add_argument("--base", default=None,
                        help="pull request base commit")
    parser.add_argument("--head", default=None,
                        help="pull request head commit")
    parser.add_argument("--changed-files", default=None, metavar="FILE",
                        help="read the changed paths from FILE instead of git")
    parser.add_argument("--labels", default="",
                        help="comma-separated pull request labels")
    parser.add_argument("--mode", default=None,
                        help="dispatch mode: gating or full")
    parser.add_argument("--firmware", default=None,
                        help="dispatch firmware: bios or uefi (default: bios)")
    parser.add_argument("--only", default="",
                        help="dispatch --only selectors")
    parser.add_argument("--github-output", default=None, metavar="FILE",
                        help="GitHub Actions output file")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    try:
        changed = []
        if args.event == "pull_request":
            if args.changed_files:
                changed = read_changed_files(args.changed_files)
            elif args.base and args.head:
                changed = git_changed_files(args.base, args.head)
            else:
                raise PlanError("a pull request needs --base and --head "
                                "or --changed-files")
        plan = build_plan(
            args.event,
            changed_files=changed,
            labels=parse_labels(args.labels),
            mode=args.mode,
            only=args.only,
            firmware=args.firmware,
        )
    except PlanError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2

    if args.github_output:
        try:
            write_outputs(args.github_output, plan)
        except OSError as e:
            print("error: cannot write %s: %s" % (args.github_output, e),
                  file=sys.stderr)
            return 2
    else:
        json.dump(plan, sys.stdout, indent=2)
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
