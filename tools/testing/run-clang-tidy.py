#!/usr/bin/env python3
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Run clang-tidy on the C and C++ lines a change touches
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run clang-tidy on changed lines with the tree's .clang-tidy.

The compile commands in out/build/amd64-clang-cl use the /src path the
toolchain container mounts the tree at, and clang-tidy needs the generated
headers and precompiled headers of a configured and built tree.  Run this from
inside the pinned toolchain container, as CI does:

    docker run --rm -v "$PWD:/src" -w /src ghcr.io/nobleos/toolchain:latest \\
        tools/testing/run-clang-tidy.py

With no arguments it checks the uncommitted diff against HEAD.  --base REV
checks the commits since REV branched from HEAD's history, which is what the
CI job does for a pull request.
"""

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
DEFAULT_BUILD_DIR = os.path.join(ROOT, "out", "build", "amd64-clang-cl")
DEFAULT_DB_DIR = os.path.join(ROOT, "out", "clang-tidy")
PATH_FILTER = ["*.c", "*.cpp", "*.h"]
EXCLUDED_PREFIXES = (
    "sdk/lib/3rdparty",
    "dll/3rdparty",
    "modules/rostests/winetests",
    # Headers of imported projects that live outside their project folder.
    "sdk/include/c++/stlport",
    "sdk/include/reactos/libs/expat",
    "sdk/include/reactos/libs/fullfat",
    "sdk/include/reactos/libs/libjpeg",
    "sdk/include/reactos/libs/libmpg123",
    "sdk/include/reactos/libs/libpng",
    "sdk/include/reactos/libs/libtiff",
    "sdk/include/reactos/libs/libxslt",
    "sdk/include/reactos/libs/mbedtls",
    "sdk/include/reactos/libs/zlib",
)
PATH_RE = re.compile(r"^([A-Za-z0-9_./+-]+)(?:\s*=>\s*\d+)?$")


def winesync_paths():
    """Return the paths media/doc/WINESYNC.txt marks as Wine code."""
    path = os.path.join(ROOT, "media", "doc", "WINESYNC.txt")
    paths = []
    with open(path, encoding="utf-8", errors="replace") as source:
        for line in source:
            line = line.split("#", 1)[0].strip()
            match = PATH_RE.match(line)
            if match and "/" in match.group(1):
                paths.append(match.group(1).rstrip("/"))
    return paths


def winesync_excludes(path):
    """Exclude pathspecs for one WINESYNC.txt entry.

    Entries name a folder or a file, and some file entries omit the
    extension ("cursoricon" for cursoricon.c) or list two ("scanf.c/h").
    """
    pair = re.fullmatch(r"(.+)\.(\w+)/(\w+)", path)
    if pair:
        stem = pair.group(1)
        return [f":(exclude){stem}.{pair.group(2)}", f":(exclude){stem}.{pair.group(3)}"]
    if "." not in path.rpartition("/")[2]:
        return [":(exclude)" + path, ":(exclude,glob)" + path + ".*"]
    return [":(exclude)" + path]


def third_party_paths():
    """Return the paths of imported projects in media/doc/3rd Party Files.txt."""
    path = os.path.join(ROOT, "media", "doc", "3rd Party Files.txt")
    paths = []
    with open(path, encoding="utf-8", errors="replace") as source:
        for line in source:
            if line.lower().startswith("path:"):
                entry = line.split(":", 1)[1].strip().rstrip("/")
                if entry:
                    paths.append(entry)
    return paths


def pathspec():
    """The diff pathspec: C and C++ files outside Wine and third-party code."""
    specs = list(PATH_FILTER)
    specs += [f":(exclude){prefix}" for prefix in EXCLUDED_PREFIXES]
    for path in winesync_paths():
        specs += winesync_excludes(path)
    specs += [":(exclude,glob)" + path if "*" in path else ":(exclude)" + path
              for path in third_party_paths()]
    specs.append(":(exclude)**/wine/**")
    return specs


def filter_database(build_dir, out_dir):
    """Keep one Debug entry per file.

    CMake's Ninja Multi-Config database has a Release and a RelWithDebInfo
    entry per file; the tree only builds the Debug PCH.  The kernel is built
    twice (ntoskrnl and ntkrnlmp), so duplicate files are collapsed too.
    """
    source = os.path.join(build_dir, "compile_commands.json")
    if not os.path.isfile(source):
        sys.exit(f"{source} is missing: configure with "
                 "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON and build the target.")
    with open(source, encoding="utf-8") as stream:
        database = json.load(stream)
    seen = set()
    filtered = []
    for entry in database:
        if 'CMAKE_INTDIR=\\"Debug\\"' not in entry.get("command", ""):
            continue
        if entry["file"] in seen:
            continue
        seen.add(entry["file"])
        filtered.append(entry)
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, "compile_commands.json")
    with open(target, "w", encoding="utf-8") as stream:
        json.dump(filtered, stream)
    return out_dir, filtered


PCH_RE = re.compile(r"(?:^|\s)/Fp(\S+)")


def checkable_sources(database):
    """Return the repository-relative sources clang-tidy can compile.

    A file that is not in the database (a header, or a source of a target
    the configuration does not build) would be parsed with a guessed command
    and fail with compiler errors that have nothing to do with the change.
    A source whose target uses a precompiled header the build did not produce
    fails the same way, so it is skipped too.
    """
    sources = set()
    for entry in database:
        command = entry.get("command", "")
        if "/Yu" in command:
            match = PCH_RE.search(command)
            if match and not os.path.isfile(match.group(1)):
                continue
        path = os.path.normpath(os.path.join(entry.get("directory", ""), entry["file"]))
        rel = os.path.relpath(path, ROOT)
        if not rel.startswith(".."):
            sources.add(rel.replace(os.sep, "/"))
    return sources


def require_clang_tidy():
    if not shutil.which("clang-tidy"):
        sys.exit("clang-tidy is not in PATH; run inside the toolchain container")


DIFF_FILE_RE = re.compile(r'^\+\+\+ "?b/(.*?)"?(?:\t.*)?$')
DIFF_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def changed_lines(diff):
    """Map each changed file to the ranges of lines added or modified."""
    lines = {}
    current = None
    for line in diff.splitlines():
        match = DIFF_FILE_RE.match(line)
        if match:
            current = match.group(1)
            continue
        match = DIFF_HUNK_RE.match(line)
        if match and current is not None:
            start = int(match.group(1))
            count = int(match.group(2)) if match.group(2) is not None else 1
            if count:
                lines.setdefault(current, []).append([start, start + count - 1])
    return lines


def run_tidy(diff, database_dir, sources, jobs):
    """Run clang-tidy with -line-filter on the changed sources.

    Changed headers are not parsed on their own: their changed lines are in
    the line filter, so findings in them are reported when a changed source
    includes them.
    """
    lines = changed_lines(diff)
    tasks = sorted(name for name in lines if name in sources)
    skipped = sorted(name for name in lines if name not in sources)
    for name in skipped:
        print(f"skipped (not a source in the Debug build): {name}")
    if not tasks:
        print("No changed sources to check.")
        return 0
    line_filter = json.dumps([{"name": name, "lines": ranges}
                              for name, ranges in sorted(lines.items())],
                             separators=(",", ":"))
    failed = False
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(subprocess.run,
                               ["clang-tidy", "-p", database_dir,
                                "-line-filter=" + line_filter, name],
                               cwd=ROOT, capture_output=True, text=True)
                   for name in tasks]
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            sys.stdout.write(result.stdout)
            sys.stderr.write(result.stderr)
            if result.returncode != 0:
                failed = True
    return 1 if failed else 0


def git(*args, **kwargs):
    # Diffs can carry bytes that are not valid UTF-8 (translated sources are
    # not required to be); the parser only looks at paths and hunk headers,
    # so keep the bytes instead of failing to decode the diff.
    return subprocess.run(["git", "-C", ROOT, *args], check=True,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="surrogateescape", **kwargs)


def diff_range(base):
    if base is None:
        return ["HEAD"]
    try:
        merge_base = git("merge-base", base, "HEAD").stdout.strip()
    except subprocess.CalledProcessError:
        merge_base = ""
    if merge_base:
        return [merge_base, "HEAD"]
    return [base, "HEAD"]


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", metavar="REV",
                        help="check REV...HEAD instead of the uncommitted diff")
    parser.add_argument("--build-dir", default=DEFAULT_BUILD_DIR,
                        help="configured and built tree with compile_commands.json")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1,
                        help="parallel clang-tidy instances")
    args = parser.parse_args()

    require_clang_tidy()
    database_dir, database = filter_database(os.path.abspath(args.build_dir), DEFAULT_DB_DIR)
    diff = git("diff", "--no-color", "--no-ext-diff", "--unified=0", *diff_range(args.base),
               "--", *pathspec())
    if not diff.stdout.strip():
        print("No relevant changes found.")
        return 0

    print("Running clang-tidy on the changed C and C++ lines...")
    return run_tidy(diff.stdout, database_dir, checkable_sources(database), args.jobs)

if __name__ == "__main__":
    sys.exit(main())
