#!/usr/bin/env python3
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Source-tree lint checks that need no compiler
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Check the source tree for rules the C compiler cannot enforce.

Each subcommand walks the tree, prints one ``path:line: message`` per
violation and exits non-zero when it found any.  The CTest entries in
tests/host/CMakeLists.txt run one subcommand each:

  x86         no _M_IX86, _X86_, __i386__ or ARCH STREQUAL "i386" on new files
  reactos     no new __REACTOS__ checks, measured against a baseline count
  headers     every C file added since the fork point has the NobleOS header
"""

import argparse
import fnmatch
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
LINT_DIR = os.path.dirname(os.path.abspath(__file__))
X86_ALLOWLIST = os.path.join(LINT_DIR, "x86_allowlist.txt")
REACTOS_BASELINE = os.path.join(LINT_DIR, "reactos_baseline.txt")

SKIP_DIRS = {".git", ".ccache", "out", "__pycache__"}
SOURCE_EXTS = (".c", ".cpp", ".h", ".hpp", ".cxx")

X86_RE = re.compile(r"\b(_M_IX86|_X86_|__i386__)\b")
X86_CMAKE_RE = re.compile(r'\bARCH\s+STREQUAL\s+"i386"')
REACTOS_RE = re.compile(r"\b__REACTOS__\b")
PATH_RE = re.compile(r"^([A-Za-z0-9_./+*?\[\]-]+)(?:\s*=>\s*\d+)?$")
HEADER_FIELDS = ("PROJECT:", "LICENSE:", "PURPOSE:", "COPYRIGHT:")

# Headers that are consumed outside the tree (SDK and DDK users need the
# architecture switches), and the freeldr boot code, which still has 16-bit
# and BIOS-specific paths.
ALWAYS_EXCLUDED_PREFIXES = (
    "sdk/include/psdk/",
    "sdk/include/ddk/",
    "sdk/include/ndk/",
    "sdk/include/xdk/",
    "boot/freeldr/",
    "sdk/lib/3rdparty/",
    "dll/3rdparty/",
    "modules/rostests/winetests/",
)


def relpath(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def read_text(path):
    with open(path, "r", encoding="utf-8", errors="replace") as source:
        return source.read()


def iter_source_files():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name.endswith(SOURCE_EXTS):
                yield os.path.join(dirpath, name)


def iter_cmake_files():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name == "CMakeLists.txt" or name.endswith(".cmake"):
                yield os.path.join(dirpath, name)


def _paths_from_file(path, key=None):
    """Read one path per line, ignoring comments and prose.

    WINESYNC.txt names a directory or a file in the first column and uses
    ``=>`` for aliases; the third-party record spells its paths as
    ``Path: <path>``.  Lines that do not look like a path are skipped.
    """
    paths = []
    for line in read_text(path).splitlines():
        line = line.split("#", 1)[0].strip()
        if key:
            if not line.startswith(key):
                continue
            line = line[len(key):].strip()
        match = PATH_RE.match(line)
        if match and "/" in match.group(1):
            paths.append(match.group(1).rstrip("/"))
    return paths


def _matches_prefix(path, prefix):
    if any(ch in prefix for ch in "*?["):
        return fnmatch.fnmatchcase(path, prefix) or fnmatch.fnmatchcase(path, prefix + "/*")
    return path == prefix or path.startswith(prefix + "/")


def excluded_paths():
    """Paths exempt from the source checks: Wine and third-party code."""
    paths = []
    paths += _paths_from_file(os.path.join(ROOT, "media", "doc", "WINESYNC.txt"))
    paths += _paths_from_file(os.path.join(ROOT, "media", "doc", "3rd Party Files.txt"), "Path:")
    return paths


EXCLUDED = None


def is_excluded(path):
    global EXCLUDED
    if EXCLUDED is None:
        EXCLUDED = excluded_paths()
    if any(path.startswith(prefix) for prefix in ALWAYS_EXCLUDED_PREFIXES):
        return True
    if "/wine/" in "/" + path + "/":
        return True
    return any(_matches_prefix(path, prefix) for prefix in EXCLUDED)


def _read_allowlist(path):
    entries = set()
    if not os.path.isfile(path):
        return entries
    for line in read_text(path).splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            entries.add(line)
    return entries


def _write_allowlist(path, entries):
    with open(path, "w", encoding="utf-8") as output:
        output.write(
            "# Files that still contain x86 architecture references on top of\n"
            "# the x86 removal.\n"
            "# Generated from origin/main with `check_lint.py x86 --update`.\n"
            "# Remove entries as the removal deletes them; do not add new ones.\n"
        )
        for entry in sorted(entries):
            output.write(entry + "\n")


def check_x86(update):
    allowlist = _read_allowlist(X86_ALLOWLIST)
    hits = {}
    candidates = [(path, X86_RE) for path in iter_source_files()]
    candidates += [(path, X86_CMAKE_RE) for path in iter_cmake_files()]
    for path, pattern in candidates:
        rel = relpath(path)
        if is_excluded(rel):
            continue
        matches = [number for number, line in enumerate(read_text(path).splitlines(), 1)
                   if pattern.search(line)]
        if matches:
            hits[rel] = matches

    if update:
        _write_allowlist(X86_ALLOWLIST, hits.keys())
        print(f"Wrote {len(hits)} file(s) to {X86_ALLOWLIST}")
        return 0

    failed = False
    for rel, lines in sorted(hits.items()):
        if rel in allowlist:
            continue
        failed = True
        for number in lines:
            print(f"{rel}:{number}: x86 architecture reference in code that "
                  f"must stay architecture-neutral")
    if failed:
        print("Add the reference to the x86 allowlist only if it comes from "
              "origin/main; new code must use the 64-bit path.")
    return 1 if failed else 0


def _read_baseline(path):
    counts = {}
    if not os.path.isfile(path):
        return counts
    for line in read_text(path).splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        count, rel = line.split(None, 1)
        counts[rel.strip()] = int(count)
    return counts


def _write_baseline(path, counts):
    with open(path, "w", encoding="utf-8") as output:
        output.write(
            "# Existing __REACTOS__ uses per file.  The lint test fails when a\n"
            "# file not listed here gains a use, or a listed file gains more.\n"
            "# Regenerate with `check_lint.py reactos --update` only to record\n"
            "# a deliberate, reviewed addition.\n"
        )
        for rel, count in sorted(counts.items()):
            output.write(f"{count} {rel}\n")


def check_reactos(update):
    baseline = _read_baseline(REACTOS_BASELINE)
    found = {}
    for path in iter_source_files():
        rel = relpath(path)
        if is_excluded(rel):
            continue
        numbers = [number for number, line in enumerate(read_text(path).splitlines(), 1)
                   if REACTOS_RE.search(line)]
        if numbers:
            found[rel] = numbers

    if update:
        _write_baseline(REACTOS_BASELINE, {rel: len(lines) for rel, lines in found.items()})
        print(f"Wrote {len(found)} file(s) to {REACTOS_BASELINE}")
        return 0

    failed = False
    for rel, lines in sorted(found.items()):
        allowed = baseline.get(rel)
        if allowed is None:
            reason = "no baseline entry for this file"
        elif len(lines) > allowed:
            reason = f"baseline is {allowed}, found {len(lines)}"
        else:
            continue
        failed = True
        for number in lines:
            print(f"{rel}:{number}: __REACTOS__ check added outside Wine code ({reason})")
    if failed:
        print("NobleOS code must not branch on __REACTOS__; use the NobleOS "
              "macros instead.")
    return 1 if failed else 0


def added_files():
    try:
        result = subprocess.run(
            ["git", "-C", ROOT, "diff", "--name-only", "--diff-filter=A",
             "upstream-fork-point..HEAD"],
            check=True, capture_output=True, text=True)
    except FileNotFoundError:
        sys.exit("lint: git is required to list the files added since the fork point")
    except subprocess.CalledProcessError as error:
        sys.exit("lint: cannot diff against upstream-fork-point; fetch the tag "
                 "with `git fetch --tags` (CI needs actions/checkout with "
                 f"fetch-depth: 0):\n{error.stderr.strip()}")
    return [line for line in result.stdout.splitlines()
            if line.endswith(SOURCE_EXTS) and line != ""
            and not _predates_fork(line)]


def _predates_fork(path):
    """Return True if `path` continues a file that existed before the fork.

    A moved upstream file that was also trimmed shows up as added, because
    rename detection needs most of the content to match. Follow its history
    through renames instead: if the oldest commit is at or before the fork
    point, it is upstream code and keeps its original header.
    """
    log = subprocess.run(
        ["git", "-C", ROOT, "log", "--follow", "--format=%H", "--", path],
        check=True, capture_output=True, text=True).stdout.split()
    if not log:
        return False
    return subprocess.run(
        ["git", "-C", ROOT, "merge-base", "--is-ancestor", log[-1],
         "upstream-fork-point"],
        capture_output=True).returncode == 0


def _header_problem(path):
    text = read_text(path)
    if text.startswith("﻿"):
        text = text[1:]
    start = text.find("/*")
    if start == -1:
        return "no block comment at the start of the file"
    prefix = text[:start].strip()
    if prefix:
        return f"the file does not start with the header comment (found {prefix.splitlines()[0]!r})"
    end = text.find("*/", start + 2)
    if end == -1:
        return "the header comment is not closed"
    comment = text[start:end]
    missing = [field for field in HEADER_FIELDS if field not in comment]
    if missing:
        return "the header comment is missing " + ", ".join(missing)
    return None


def check_headers(update):
    if update:
        sys.exit("lint: the file-header check has no baseline to update")
    failed = False
    for rel in added_files():
        path = os.path.join(ROOT, rel)
        if not os.path.isfile(path) or is_excluded(rel):
            continue
        problem = _header_problem(path)
        if problem:
            failed = True
            print(f"{rel}:1: {problem}")
    if failed:
        print("New files start with the NobleOS header; see CODING_STYLE.md.")
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("x86", "reactos", "headers"))
    parser.add_argument("--update", action="store_true",
                        help="rewrite the allowlist or baseline from the tree")
    args = parser.parse_args()
    if args.check == "x86":
        return check_x86(args.update)
    if args.check == "reactos":
        return check_reactos(args.update)
    return check_headers(args.update)


if __name__ == "__main__":
    sys.exit(main())
