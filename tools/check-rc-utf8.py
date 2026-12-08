#!/usr/bin/env python3
#
# PROJECT:     NobleOS Build System
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Check that .rc files and their included source files are valid UTF-8
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Check that every .rc file and every file it #includes under the source tree is valid UTF-8."""

import argparse
import fnmatch
import os
import re
import sys

INCLUDE_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.MULTILINE)
CODEPAGE_RE = re.compile(r'^\s*#\s*pragma\s+code_page\s*\(\s*([^)]+?)\s*\)', re.MULTILINE)
NARROW_STR_RE = re.compile(r'(?<!L)"((?:[^"\\]|\\.)*)"', re.DOTALL)
ESCAPE_RE = re.compile(r'\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|.)', re.DOTALL)
PP_DIRECTIVE_RE = re.compile(r'^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$')
CMAKE_INCLUDE_RE = re.compile(r'\binclude\s*\(\s*"?([^\s)"]+)"?', re.IGNORECASE)
CMAKE_SET_RE = re.compile(r'\bset\s*\(\s*([A-Za-z0-9_]+)\s+"?([^"\s)]+)"?\s*\)', re.IGNORECASE)
CMAKE_RC_RE = re.compile(r'([A-Za-z0-9_./${}-]+\.rc)\b')
SKIP_DIRS = {".git", "out"}


def find_rc_files(root):
    rc_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name.lower().endswith(".rc"):
                rc_files.append(os.path.join(dirpath, name))
    return rc_files


def _strip_comments_for_pp(line, in_block_comment):
    """Strip C/C++ comments from a single line while tracking /* */ state."""
    out = []
    i = 0
    n = len(line)
    in_str = False
    while i < n:
        if in_block_comment:
            end = line.find("*/", i)
            if end == -1:
                return "".join(out), True
            i = end + 2
            in_block_comment = False
            out.append(" ")
            continue
        ch = line[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(line[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
        elif ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif line.startswith("//", i):
            break
        elif line.startswith("/*", i):
            in_block_comment = True
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out), in_block_comment


def _is_zero_expr(expr):
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")"):
        inner = expr[1:-1].strip()
        # Only unwrap outer matching parens if balanced
        depth = 0
        balanced = True
        for idx, ch in enumerate(inner):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    balanced = False
                    break
        if balanced and depth == 0:
            expr = inner
        else:
            break
    return expr == "0"


def strip_if0_blocks(text):
    """Blank lines inside #if 0 ... #endif blocks while preserving line numbers."""
    lines = text.splitlines(keepends=True)
    out = []
    # Each frame is [is_static_if0, branch_active]
    stack = []
    in_block_comment = False
    continued = False

    for line in lines:
        cleaned, in_block_comment = _strip_comments_for_pp(line, in_block_comment)
        if continued:
            continued = cleaned.rstrip("\r\n").endswith("\\")
            out.append(line if all(frame[1] for frame in stack) else ("\n" if line.endswith("\n") else ""))
            continue

        m = PP_DIRECTIVE_RE.match(cleaned)
        if m:
            directive, rest = m.group(1), m.group(2)
            continued = cleaned.rstrip("\r\n").endswith("\\")
            if directive == "if":
                is_zero = _is_zero_expr(rest.rstrip("\\ \t\r\n"))
                stack.append([is_zero, not is_zero])
            elif directive in ("ifdef", "ifndef"):
                stack.append([False, True])
            elif directive == "elif":
                if stack:
                    is_zero = _is_zero_expr(rest.rstrip("\\ \t\r\n"))
                    stack[-1][1] = not is_zero
            elif directive == "else":
                if stack:
                    if stack[-1][0]:
                        stack[-1][1] = not stack[-1][1]
                    else:
                        stack[-1][1] = True
            elif directive == "endif":
                if stack:
                    stack.pop()
            out.append(line if all(frame[1] for frame in stack) else ("\n" if line.endswith("\n") else ""))
            continue

        if all(frame[1] for frame in stack):
            out.append(line)
        else:
            out.append("\n" if line.endswith("\n") else "")

    return "".join(out)


def _expand_cmake_vars(value, base_dir, root, local_vars):
    value = value.replace("${CMAKE_CURRENT_SOURCE_DIR}", base_dir)
    value = value.replace("${CMAKE_CURRENT_LIST_DIR}", base_dir)
    value = value.replace("${REACTOS_SOURCE_DIR}", root)
    for k, v in local_vars.items():
        value = value.replace(f"${{{k}}}", v)
    return value


def find_cmake_rc_files(root):
    """Discover .rc entrypoints referenced by CMakeLists.txt and *.cmake files."""
    cmake_files = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name == "CMakeLists.txt" or name.endswith(".cmake"):
                p = os.path.abspath(os.path.join(dirpath, name))
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    cmake_files[p] = f.read()

    included_from = {p: {os.path.dirname(p)} for p in cmake_files}
    for p, txt in cmake_files.items():
        base_dir = os.path.dirname(p)
        clean = re.sub(r"#.*", "", txt)
        for m in CMAKE_INCLUDE_RE.finditer(clean):
            inc = _expand_cmake_vars(m.group(1), base_dir, root, {})
            if "${" in inc:
                continue
            cand = os.path.abspath(os.path.normpath(inc if os.path.isabs(inc) else os.path.join(base_dir, inc)))
            if cand in included_from:
                included_from[cand].add(base_dir)

    compiled = set()
    for p, txt in cmake_files.items():
        clean = re.sub(r"#.*", "", txt)
        for base_dir in included_from[p]:
            local_vars = {}
            for sm in CMAKE_SET_RE.finditer(clean):
                val = _expand_cmake_vars(sm.group(2), base_dir, root, local_vars)
                if "${" not in val:
                    local_vars[sm.group(1)] = val

            for m in CMAKE_RC_RE.finditer(clean):
                val = _expand_cmake_vars(m.group(1), base_dir, root, local_vars)
                if "${" in val:
                    if "${CMAKE_CURRENT_BINARY_DIR}" in val:
                        continue
                    pat = re.sub(r"\$\{[^}]+\}", "*", val)
                    # Only expand glob patterns that specify at least a directory/file structure
                    if "/" in pat and base_dir != root:
                        for sdp, sdn, sfn in os.walk(base_dir):
                            sdn[:] = [d for d in sdn if d not in SKIP_DIRS]
                            for sf in sfn:
                                if sf.lower().endswith(".rc"):
                                    full = os.path.abspath(os.path.join(sdp, sf))
                                    rel = os.path.relpath(full, base_dir).replace(os.sep, "/")
                                    if fnmatch.fnmatchcase(rel, pat):
                                        compiled.add(full)
                    continue
                cand = os.path.abspath(os.path.normpath(val if os.path.isabs(val) else os.path.join(base_dir, val)))
                if os.path.isfile(cand):
                    compiled.add(cand)
    return compiled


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


def extract_codepages(active_text):
    return CODEPAGE_RE.findall(active_text)


def find_bad_string_escapes(active_text):
    """Find narrow string literals whose hex/octal escapes produce non-UTF-8 byte sequences."""
    hits = []
    for m in NARROW_STR_RE.finditer(active_text):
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
            line = active_text.count("\n", 0, m.start()) + 1
            hits.append((line, lit))
    return hits


def scan(root):
    root = os.path.abspath(root)
    search_roots = include_search_roots(root)
    rc_files = [os.path.abspath(p) for p in find_rc_files(root)]
    cmake_rcs = sorted(find_cmake_rc_files(root))

    visited = {}

    def _walk(seeds, compiled):
        queue = [(rc, None, []) for rc in seeds]
        while queue:
            path, parent, parent_cps = queue.pop(0)
            if path in visited:
                if parent and parent not in visited[path]["parents"]:
                    visited[path]["parents"].append(parent)
                    visited[path]["parent_cps"].extend(parent_cps)
                continue

            with open(path, "rb") as f:
                raw = f.read()

            try:
                text = raw.decode("utf-8")
                valid_utf8 = True
                err = None
            except UnicodeDecodeError as e:
                text = raw.decode("utf-8", errors="latin-1")
                valid_utf8 = False
                err = f"byte 0x{raw[e.start]:02x} at offset {e.start}"

            active_text = strip_if0_blocks(text)
            own_cps = extract_codepages(active_text)
            escape_hits = find_bad_string_escapes(active_text) if valid_utf8 else []

            visited[path] = {
                "valid": valid_utf8,
                "error": err,
                "escape_hits": escape_hits,
                "own_cps": own_cps,
                "parents": [parent] if parent else [],
                "parent_cps": list(parent_cps),
                "is_rc": parent is None,
                "compiled": compiled,
            }

            effective_cps = own_cps if own_cps else parent_cps
            for quoted, inc in INCLUDE_RE.findall(active_text):
                resolved = resolve_include(inc, quoted, path, search_roots, root)
                if resolved:
                    queue.append((os.path.abspath(resolved), path, effective_cps))

    if cmake_rcs:
        _walk(cmake_rcs, True)
        _walk([rc for rc in rc_files if rc not in visited], False)
    else:
        _walk(rc_files, True)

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
    invalid = [(p, info) for p, info in sorted(visited.items()) if info["compiled"] and not info["valid"]]
    esc_invalid = [(p, info) for p, info in sorted(visited.items()) if info["compiled"] and info["escape_hits"]]
    uncompiled_issues = [
        (p, info) for p, info in sorted(visited.items())
        if not info["compiled"] and (not info["valid"] or info["escape_hits"])
    ]

    print(f"Scanned {len(rc_files)} .rc files and {len(visited)} total files ({len(visited) - len(rc_files)} included).")
    print(f"Found {len(invalid)} non-UTF-8 compiled file(s):")
    for path, info in invalid:
        rel = os.path.relpath(path, root)
        parents = ", ".join(os.path.relpath(p, root) for p in info["parents"])
        extra = f" [included by: {parents}]" if parents else ""
        print(f"  {rel}: {format_cp(info)} ({info['error']}){extra}")

    print(f"Found {len(esc_invalid)} compiled file(s) with non-UTF-8 string escape sequences:")
    for path, info in esc_invalid:
        rel = os.path.relpath(path, root)
        lines = ", ".join(str(ln) for ln, _ in info["escape_hits"])
        parents = ", ".join(os.path.relpath(p, root) for p in info["parents"])
        extra = f" [included by: {parents}]" if parents else ""
        print(f"  {rel}: {format_cp(info)} (line(s) {lines}){extra}")

    if uncompiled_issues:
        print(f"Ignored {len(uncompiled_issues)} uncompiled file(s) (not compiled):")
        for path, info in uncompiled_issues:
            rel = os.path.relpath(path, root)
            detail = info["error"] if not info["valid"] else f"line(s) {', '.join(str(ln) for ln, _ in info['escape_hits'])}"
            parents = ", ".join(os.path.relpath(p, root) for p in info["parents"])
            extra = f" [included by: {parents}]" if parents else ""
            print(f"  {rel}: {format_cp(info)} ({detail}) [not compiled]{extra}")

    return 1 if (invalid or esc_invalid) else 0


if __name__ == "__main__":
    sys.exit(main())
