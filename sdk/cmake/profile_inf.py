#!/usr/bin/env python3
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Remove static INF lines that name desktop-only binaries
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Drop INF lines that name a binary built only by desktop directories.

Usage: profile_inf.py <input> <output> <names> <extra-names>

<names> holds one lower-case target name per line. A line is dropped when it
names one of them as a file with an extension, or when it contains a bare name
from <extra-names>. Lines are kept byte-for-byte otherwise, including the
backslash continuation of multi-line registry values.
"""

import re
import sys

EXTENSIONS = (
    "exe|dll|sys|drv|cpl|ocx|acm|ime|tlb|ax|mui|fon|ttf|lnk|msi"
)
FILE_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])([A-Za-z0-9_+-]+)\.(?:" + EXTENSIONS + r")",
    re.IGNORECASE)


def read_names(path):
    with open(path, "r", encoding="utf-8") as names_file:
        return {
            line.strip().lower()
            for line in names_file
            if line.strip() and not line.startswith("#")
        }


def line_is_desktop(line, names, extra_res):
    for match in FILE_RE.finditer(line):
        if match.group(1).lower() in names:
            return True
    for pattern in extra_res:
        if pattern.search(line):
            return True
    return False


def main(argv):
    if len(argv) != 5:
        print("usage: profile_inf.py INPUT OUTPUT NAMES EXTRA_NAMES",
              file=sys.stderr)
        return 2
    input_path, output_path, names_path, extra_path = argv[1:]

    names = read_names(names_path)
    extra_res = [
        re.compile(r"(?<![A-Za-z0-9_.-])" + re.escape(name) +
                   r"(?![A-Za-z0-9_.-])", re.IGNORECASE)
        for name in read_names(extra_path)
    ]

    with open(input_path, "rb") as input_file:
        data = input_file.read()
    bom = data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8-sig", "replace")

    kept = []
    for line in text.splitlines(keepends=True):
        if not line_is_desktop(line.rstrip("\r\n"), names, extra_res):
            kept.append(line)
    if kept and not kept[-1].endswith("\n"):
        kept[-1] += "\n"

    with open(output_path, "wb") as output_file:
        if bom:
            output_file.write(b"\xef\xbb\xbf")
        output_file.write("".join(kept).encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
