#!/usr/bin/env python3
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Check that .rc files and their included source files are valid UTF-8
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Check that every .rc file and every file it #includes under the source tree is valid UTF-8."""

import argparse
import os
import re
import sys

INCLUDE_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.MULTILINE)
CODEPAGE_RE = re.compile(r'^\s*#\s*pragma\s+code_page\s*\(\s*([^)]+?)\s*\)', re.MULTILINE)
NARROW_STR_RE = re.compile(r'(?<!L)"((?:[^"\\]|\\.)*)"', re.DOTALL)
ESCAPE_RE = re.compile(r'\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|.)', re.DOTALL)
SKIP_DIRS = {".git", "out"}


def find_rc_files(root):
    rc_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name.lower().endswith(".rc"):
                rc_files.append(os.path.join(dirpath, name))
    return rc_files


def include_search_roots(root):
    roots = [
        root,
        os.path.join(root, "sdk", "include"),
        os.path.join(root, "sdk", "include", "crt"),
        os.path.join(root, "sdk", "include", "ddk"),
        os.path.join(root, "sdk", "include", "ndk"),
        os.path.join(root, "sdk", "include", "psdk"),
        os.path.join(root, "sdk", "include", "reactos"),
        os.path.join(root, "sdk", "include", "reactos", "libs"),
        os.path.join(root, "sdk", "include", "vcruntime"),
        os.path.join(root, "sdk", "include", "winrt"),
    ]
    return [r for r in roots if os.path.isdir(r)]


def resolve_include(inc_name, quoted, current_file, search_roots, root):
    candidates = []
    cur_dir = os.path.dirname(current_file)
    if quoted == '"':
        for rel_dir in (".", "include", "Include", "..", os.path.join("..", "include"), os.path.join("..", "Include")):
            candidates.append(os.path.normpath(os.path.join(cur_dir, rel_dir, inc_name)))
    for base in search_roots:
        candidates.append(os.path.normpath(os.path.join(base, inc_name)))
    for cand in candidates:
        if os.path.isfile(cand):
            rel = os.path.relpath(cand, root)
            if not rel.startswith(".."):
                return cand
    return None


def extract_codepages(raw_bytes):
    text = raw_bytes.decode("latin-1")
    return CODEPAGE_RE.findall(text)


def find_bad_string_escapes(text):
    """Find narrow string literals whose hex/octal escapes produce non-UTF-8 byte sequences."""
    hits = []
    for m in NARROW_STR_RE.finditer(text):
        lit = m.group(1)
        if "\\x" not in lit and not re.search(r"\\[23][0-7]{2}", lit):
            continue
        buf = bytearray()
        pos = 0
        for em in ESCAPE_RE.finditer(lit):
            buf.extend(lit[pos:em.start()].encode("utf-8"))
            esc = em.group(1)
            if esc.startswith("x"):
                buf.append(int(esc[1:], 16) & 0xFF)
            elif esc[0] in "01234567":
                buf.append(int(esc, 8) & 0xFF)
            else:
                buf.extend(em.group(0).encode("utf-8"))
            pos = em.end()
        buf.extend(lit[pos:].encode("utf-8"))
        try:
            buf.decode("utf-8")
        except UnicodeDecodeError:
            line = text.count("\n", 0, m.start()) + 1
            hits.append((line, lit))
    return hits


def scan(root):
    root = os.path.abspath(root)
    search_roots = include_search_roots(root)
    rc_files = find_rc_files(root)

    visited = {}
    queue = [(rc, None, []) for rc in rc_files]

    while queue:
        path, parent, parent_cps = queue.pop(0)
        if path in visited:
            if parent and parent not in visited[path]["parents"]:
                visited[path]["parents"].append(parent)
                visited[path]["parent_cps"].extend(parent_cps)
            continue

        with open(path, "rb") as f:
            raw = f.read()

        own_cps = extract_codepages(raw)
        try:
            text = raw.decode("utf-8")
            valid_utf8 = True
            err = None
            escape_hits = find_bad_string_escapes(text)
        except UnicodeDecodeError as e:
            text = raw.decode("utf-8", errors="latin-1")
            valid_utf8 = False
            err = f"byte 0x{raw[e.start]:02x} at offset {e.start}"
            escape_hits = []

        visited[path] = {
            "valid": valid_utf8,
            "error": err,
            "escape_hits": escape_hits,
            "own_cps": own_cps,
            "parents": [parent] if parent else [],
            "parent_cps": list(parent_cps),
            "is_rc": parent is None,
        }

        effective_cps = own_cps if own_cps else parent_cps
        for quoted, inc in INCLUDE_RE.findall(text):
            resolved = resolve_include(inc, quoted, path, search_roots, root)
            if resolved:
                queue.append((resolved, path, effective_cps))

    return root, rc_files, visited


def format_cp(info):
    if info["own_cps"]:
        return f"#pragma code_page({', '.join(info['own_cps'])})"
    if info["parent_cps"]:
        inherited = ", ".join(dict.fromkeys(info["parent_cps"]))
        return f"none (parent code_page: {inherited})"
    return "none"


def main():
    parser = argparse.ArgumentParser(description="Check .rc files and included files for valid UTF-8.")
    parser.add_argument("root", nargs="?", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        help="Source tree root (defaults to repository root)")
    args = parser.parse_args()

    root, rc_files, visited = scan(args.root)
    invalid = [(p, info) for p, info in sorted(visited.items()) if not info["valid"]]
    esc_invalid = [(p, info) for p, info in sorted(visited.items()) if info["escape_hits"]]

    print(f"Scanned {len(rc_files)} .rc files and {len(visited)} total files ({len(visited) - len(rc_files)} included).")
    print(f"Found {len(invalid)} non-UTF-8 file(s):")
    for path, info in invalid:
        rel = os.path.relpath(path, root)
        parents = ", ".join(os.path.relpath(p, root) for p in info["parents"])
        extra = f" [included by: {parents}]" if parents else ""
        print(f"  {rel}: {format_cp(info)} ({info['error']}){extra}")

    print(f"Found {len(esc_invalid)} file(s) with non-UTF-8 string escape sequences:")
    for path, info in esc_invalid:
        rel = os.path.relpath(path, root)
        lines = ", ".join(str(ln) for ln, _ in info["escape_hits"])
        parents = ", ".join(os.path.relpath(p, root) for p in info["parents"])
        extra = f" [included by: {parents}]" if parents else ""
        print(f"  {rel}: {format_cp(info)} (line(s) {lines}){extra}")

    return 1 if (invalid or esc_invalid) else 0


if __name__ == "__main__":
    sys.exit(main())
