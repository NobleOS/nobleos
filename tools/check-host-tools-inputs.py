#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Check that sdk/cmake/host-tools-inputs.cmake covers every file
#              the host-tool build reads
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Verify the host-tools input list against a real host-tool build.

The prebuilt host-tool package is keyed by the input list in
sdk/cmake/host-tools-inputs.cmake.  A file the build reads but the list does
not cover would change the tools without changing the key, so a stale package
would be reused silently.  This script builds the host tools on their own,
reads the dependency information ninja recorded, and fails when a file under
the source tree is missing from the list.

Run it from the repository root:

    python3 tools/check-host-tools-inputs.py

The host tools are configured and built in out/host-tools-check, separate from
the main build.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY_SCRIPT = os.path.join("sdk", "cmake", "host-tools-key.cmake")


def run(command, cwd=None, capture=False):
    return subprocess.run(
        command,
        cwd=cwd,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def build_host_tools(source_dir, build_dir, jobs, cmake):
    configure = [
        cmake,
        "-S", source_dir,
        "-B", build_dir,
        "-G", "Ninja",
        "-DNOBLEOS_BUILDING_HOST_TOOLS=TRUE",
        "-DARCH=amd64",
        "-DCMAKE_BUILD_TYPE=Debug",
        # Host tools do not include the kernel debugger; this also keeps the
        # non-MSVC branch of config.cmake from rejecting a Debug configure.
        "-DKDBG=FALSE",
    ]
    if sys.platform == "win32":
        for variable in ("CMAKE_C_COMPILER", "CMAKE_CXX_COMPILER"):
            configure.append(f"-D{variable}=clang-cl")
    run(configure)
    run([cmake, "--build", build_dir, "--parallel", str(jobs)])


def ninja_program(build_dir):
    cache = os.path.join(build_dir, "CMakeCache.txt")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8", errors="replace") as cache_file:
            for line in cache_file:
                if line.startswith("CMAKE_MAKE_PROGRAM:"):
                    return line.split("=", 1)[1].strip()
    return shutil.which("ninja") or "ninja"


def recorded_paths(ninja, build_dir, tool, source_dir):
    """Return the files under source_dir that the ninja manifest or dep log names."""
    output = run([ninja, "-C", build_dir, "-t", tool], capture=True).stdout
    paths = set()
    for line in output.splitlines():
        if tool == "deps":
            # The dependency lines are indented by four spaces; outputs and
            # headers are not.
            if not line.startswith("    "):
                continue
            candidate = line.strip()
        else:
            candidate = line.strip()
        if not candidate or candidate == ".":
            continue
        if not os.path.isabs(candidate):
            candidate = os.path.join(build_dir, candidate)
        candidate = os.path.normpath(os.path.abspath(candidate))
        try:
            inside = os.path.commonpath([candidate, source_dir]) == source_dir
        except ValueError:
            inside = False
        if inside:
            paths.add(candidate)
    return paths


def covered_paths(cmake, source_dir):
    with tempfile.NamedTemporaryFile("r", suffix=".txt", delete=False) as list_file:
        list_path = list_file.name
    try:
        run([cmake,
             f"-DNOBLEOS_ROOT={source_dir}",
             f"-DNOBLEOS_HOST_TOOLS_LIST_FILE={list_path}",
             "-P", os.path.join(source_dir, KEY_SCRIPT)])
        with open(list_path, encoding="utf-8") as list_file:
            return {
                os.path.normpath(os.path.join(source_dir, line.strip()))
                for line in list_file
                if line.strip()
            }
    finally:
        os.unlink(list_path)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check the host-tools input list against a host-tool build.")
    parser.add_argument(
        "--source-dir", default=REPO_ROOT,
        help="NobleOS source tree (default: the tree this script is in)")
    parser.add_argument(
        "--build-dir", default=None,
        help="host-tools build directory (default: <source>/out/host-tools-check)")
    parser.add_argument(
        "--jobs", type=int,
        default=int(os.environ.get("NOBLEOS_JOBS") or os.cpu_count() or 1),
        help="parallel build jobs (default: NOBLEOS_JOBS or the CPU count)")
    parser.add_argument(
        "--cmake", default="cmake", help="CMake executable (default: cmake)")
    parser.add_argument(
        "--no-build", action="store_true",
        help="inspect an existing build instead of configuring and building")
    args = parser.parse_args(argv)

    source_dir = os.path.normpath(os.path.abspath(args.source_dir))
    build_dir = os.path.normpath(os.path.abspath(
        args.build_dir or os.path.join(source_dir, "out", "host-tools-check")))

    if not os.path.isfile(os.path.join(source_dir, "CMakeLists.txt")):
        sys.exit(f"error: {source_dir} is not a NobleOS source tree")

    if not args.no_build:
        build_host_tools(source_dir, build_dir, args.jobs, args.cmake)

    ninja = ninja_program(build_dir)
    used = recorded_paths(ninja, build_dir, "deps", source_dir)
    used |= recorded_paths(ninja, build_dir, "inputs", source_dir)

    # Generated files (version headers, bison/flex output) are build outputs,
    # not inputs; their generators are inputs and are listed separately.
    used = {
        path for path in used
        if os.path.commonpath([path, build_dir]) != build_dir
    }

    covered = covered_paths(args.cmake, source_dir)
    missing = sorted(used - covered)

    if missing:
        print("error: the host-tool build reads files that "
              "sdk/cmake/host-tools-inputs.cmake does not cover:", file=sys.stderr)
        for path in missing:
            print(f"  {os.path.relpath(path, source_dir)}", file=sys.stderr)
        print("Add the files or their directories to "
              "NOBLEOS_HOST_TOOLS_INPUT_GLOBS.", file=sys.stderr)
        return 1

    print(f"host-tools inputs: {len(used)} files used, all covered "
          f"({len(covered)} files listed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
