#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Helpers shared by the regression-test harness and merge tool
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Test-binary naming and listing helpers shared by tools/testing scripts."""

import os
import re

# rosautotest itself matches *test.exe but CWineTest skips it; the shard split
# and the skip list must ignore it too.
NOT_A_TEST = "rosautotest.exe"


def is_test_binary(name):
    return os.path.basename(str(name)).lower() != NOT_A_TEST


def module_of_test_file(name):
    """Return the module rosautotest derives from a test binary name.

    rosautotest takes the file name up to its last underscore, or the whole
    stem when it has none (``kmtest.exe`` -> ``kmtest``).
    """
    stem = re.split(r"[\\/]", str(name))[-1]
    if stem.lower().endswith(".exe"):
        stem = stem[:-4]
    if "_" in stem:
        return stem.rsplit("_", 1)[0]
    return stem


def load_test_files(path):
    """Read a newline-separated list of test binary names (test-files.txt)."""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        names = {line.strip() for line in f if line.strip()}
    return sorted(name for name in names if is_test_binary(name))


def modules_of_test_files(test_files):
    return {module_of_test_file(name) for name in test_files}
