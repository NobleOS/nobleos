#!/usr/bin/env python3
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Keep only the newest host-tool packages on the release
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Prune the host-tools release to the newest keys of one platform.

The host-tools workflow uploads nobleos-host-tools-<platform>-<key> and its
.sha256 file.  Run this after an upload to delete packages of all but the
newest --keep keys of a platform.  Assets are grouped by key; a key's age is
the newest upload time among its assets.

    python3 tools/prune-host-tools-assets.py --platform linux-amd64

Needs the GitHub CLI in PATH and GH_TOKEN (or an authenticated gh).
"""

import argparse
import collections
import json
import re
import subprocess
import sys

RELEASE_TAG = "host-tools"


def gh(*arguments, capture=False):
    result = subprocess.run(
        ["gh", *arguments],
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout if capture else None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Delete old host-tool packages from the release.")
    parser.add_argument("--release", default=RELEASE_TAG,
                        help="release tag (default: host-tools)")
    parser.add_argument("--platform", required=True,
                        help="platform to prune, for example linux-amd64")
    parser.add_argument("--keep", type=int, default=20,
                        help="keys to keep per platform (default: 20)")
    args = parser.parse_args(argv)

    listing = json.loads(gh("release", "view", args.release,
                            "--json", "assets", capture=True))
    pattern = re.compile(
        r"^nobleos-host-tools-"
        + re.escape(args.platform)
        + r"-(?P<key>[0-9a-f]{64})\.")
    keys = collections.defaultdict(list)
    newest = collections.defaultdict(str)
    for asset in listing.get("assets", []):
        name = asset.get("name", "")
        match = pattern.match(name)
        if not match:
            continue
        key = match.group("key")
        keys[key].append(name)
        newest[key] = max(newest[key], asset.get("createdAt", ""))

    ordered = sorted(keys, key=lambda key: newest[key], reverse=True)
    stale = ordered[args.keep:]
    if not stale:
        print(f"{args.platform}: {len(ordered)} keys, nothing to prune")
        return 0

    for key in stale:
        for name in keys[key]:
            print(f"deleting {name}")
            gh("release", "delete-asset", args.release, name, "--yes")
    print(f"{args.platform}: kept {len(ordered) - len(stale)} keys, "
          f"deleted {len(stale)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(f"error: {error}")
