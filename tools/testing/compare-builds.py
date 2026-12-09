#!/usr/bin/env python3
#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Compare two NobleOS builds or bootcd ISOs for reproducibility
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Compare two NobleOS build directories or ISO 9660 images for reproducibility.

Reads the ISO 9660 directory tree directly from bootcd.iso (or a given .iso)
instead of boot/bootcd.Debug.lst so the tool works uniformly on standalone ISOs
and captures generated ISO artifacts (cab archives, FAT boot images, hives, and
shortcuts) as well as PE binaries.
"""

import argparse
import collections
import dataclasses
import hashlib
import json
import os
import re
import struct
import sys

ISO_SECTOR_SIZE = 2048
ISO_PVD_SECTOR = 16

PE_MAGIC_DOS = b"MZ"
PE_MAGIC_NT = b"PE\x00\x00"
PE32_MAGIC = 0x010B
PE32PLUS_MAGIC = 0x020B
IMAGE_DIRECTORY_ENTRY_DEBUG = 6
IMAGE_DEBUG_TYPE_CODEVIEW = 2
RSDS_SIGNATURE = b"RSDS"

CLASSES = (
    "identical",
    "timestamp-only",
    "pdb-guid-only",
    "embedded-path",
    "other",
)

UNIX_PATH_RE = re.compile(
    rb"(?:(?:/(?:home|tmp|var|opt|Users|root|mnt|srv|workspace|build|src)"
    rb"/[A-Za-z0-9._+/\\:@-]+)|(?:\.\.[/\\]){2,}[A-Za-z0-9._+/\\:@-]+)"
)
WIN_PATH_RE = re.compile(rb"[A-Za-z]:\\(?:[A-Za-z0-9._ \\~()@+-]+\\?)+")

UNIX_PATH_U16_RE = re.compile(
    r"(?:(?:/(?:home|tmp|var|opt|Users|root|mnt|srv|workspace|build|src)"
    r"/[A-Za-z0-9._+/\\:@-]+)|(?:\.\.[/\\]){2,}[A-Za-z0-9._+/\\:@-]+)"
)
WIN_PATH_U16_RE = re.compile(r"[A-Za-z]:\\(?:[A-Za-z0-9._ \\~()@+-]+\\?)+")


@dataclasses.dataclass
class IsoEntry:
    path: str
    size: int
    extents: list


@dataclasses.dataclass
class PeMetadata:
    coff_timestamp_off: int
    checksum_off: int | None
    debug_timestamp_offs: list
    rsds_guid_age_spans: list
    rsds_pdb_paths: list


def _decode_iso_name(raw_id, is_joliet):
    if is_joliet:
        name = raw_id.decode("utf-16-be", errors="replace")
    else:
        name = raw_id.decode("utf-8", errors="replace")
    return re.sub(r";\d+$", "", name)


def _select_iso_root(fh):
    """Select the best ISO 9660 volume descriptor root record.

    Prefers Joliet SVD (UTF-16BE), then ISO-9660:1999 EVD, then PVD.
    """
    pvd = None
    evd = None
    joliet = None

    sector = ISO_PVD_SECTOR
    while True:
        fh.seek(sector * ISO_SECTOR_SIZE)
        vd = fh.read(ISO_SECTOR_SIZE)
        if len(vd) < ISO_SECTOR_SIZE:
            break
        vtype = vd[0]
        if vd[1:6] != b"CD001":
            break
        if vtype == 255:
            break
        root_rec = vd[156:190]
        root_lba = struct.unpack_from("<I", root_rec, 2)[0]
        root_len = struct.unpack_from("<I", root_rec, 10)[0]
        if vtype == 1 and pvd is None:
            pvd = (root_lba, root_len, False)
        elif vtype == 2:
            esc = vd[88:91]
            if esc in (b"%/@", b"%/C", b"%/E"):
                joliet = (root_lba, root_len, True)
            elif vd[6] == 2 and esc == b"\x00\x00\x00":
                evd = (root_lba, root_len, False)
        sector += 1

    chosen = joliet or evd or pvd
    if chosen is None:
        raise ValueError("No valid ISO 9660 volume descriptor found")
    return chosen


def read_iso_tree(iso_path):
    """Read file entries and directory set from an ISO 9660 image."""
    files = {}
    dirs = set()
    multi_extents = collections.defaultdict(list)
    multi_sizes = collections.Counter()

    with open(iso_path, "rb") as fh:
        root_lba, root_len, is_joliet = _select_iso_root(fh)

        def walk(lba, length, prefix):
            if length == 0:
                return
            fh.seek(lba * ISO_SECTOR_SIZE)
            data = fh.read(length)
            pos = 0
            while pos < len(data):
                rec_len = data[pos]
                if rec_len == 0:
                    next_sec = ((pos // ISO_SECTOR_SIZE) + 1) * ISO_SECTOR_SIZE
                    if next_sec >= len(data):
                        break
                    pos = next_sec
                    continue
                if pos + rec_len > len(data) or rec_len < 34:
                    break
                ext_lba = struct.unpack_from("<I", data, pos + 2)[0]
                ext_len = struct.unpack_from("<I", data, pos + 10)[0]
                flags = data[pos + 25]
                id_len = data[pos + 32]
                file_id = data[pos + 33 : pos + 33 + id_len]
                pos += rec_len

                if file_id in (b"\x00", b"\x01"):
                    continue
                name = _decode_iso_name(file_id, is_joliet)
                full = f"{prefix}/{name}" if prefix else name
                if flags & 0x02:
                    dirs.add(full)
                    walk(ext_lba, ext_len, full)
                else:
                    multi_extents[full].append((ext_lba, ext_len))
                    multi_sizes[full] += ext_len
                    if not (flags & 0x80):
                        files[full] = IsoEntry(
                            path=full,
                            size=multi_sizes[full],
                            extents=list(multi_extents[full]),
                        )

        walk(root_lba, root_len, "")

    for path, extents in multi_extents.items():
        if path not in files:
            files[path] = IsoEntry(path=path, size=multi_sizes[path], extents=extents)

    return files, dirs


def read_iso_file(fh, entry):
    """Read a file's raw bytes from an open ISO file handle."""
    if entry.size == 0:
        return b""
    chunks = []
    for lba, length in entry.extents:
        fh.seek(lba * ISO_SECTOR_SIZE)
        chunks.append(fh.read(length))
    return b"".join(chunks)


def is_pe_bytes(data):
    """Return True if data begins with a valid MZ + PE\\0\\0 header."""
    if len(data) < 64 or data[:2] != PE_MAGIC_DOS:
        return False
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if e_lfanew < 0x40 or e_lfanew + 24 > len(data):
        return False
    return data[e_lfanew : e_lfanew + 4] == PE_MAGIC_NT


def parse_pe_metadata(data):
    """Parse normalizable PE/COFF offsets (timestamps, checksum, CodeView RSDS)."""
    if not is_pe_bytes(data):
        return None
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    coff_off = e_lfanew + 4
    num_sections = struct.unpack_from("<H", data, coff_off + 2)[0]
    coff_timestamp_off = coff_off + 4
    size_opt = struct.unpack_from("<H", data, coff_off + 16)[0]
    opt_off = coff_off + 20
    if opt_off + size_opt > len(data):
        return None

    checksum_off = None
    dd_off = None
    num_rvas = 0
    size_of_headers = 0
    if size_opt >= 2:
        magic = struct.unpack_from("<H", data, opt_off)[0]
        if size_opt >= 68:
            size_of_headers = struct.unpack_from("<I", data, opt_off + 60)[0]
            checksum_off = opt_off + 64
        if magic == PE32_MAGIC and size_opt >= 96:
            num_rvas = struct.unpack_from("<I", data, opt_off + 92)[0]
            dd_off = opt_off + 96
        elif magic == PE32PLUS_MAGIC and size_opt >= 112:
            num_rvas = struct.unpack_from("<I", data, opt_off + 108)[0]
            dd_off = opt_off + 112

    sec_off = opt_off + size_opt
    sections = []
    for idx in range(num_sections):
        off = sec_off + idx * 40
        if off + 40 > len(data):
            break
        vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, off + 8)
        sections.append((va, vsize, rptr, rsize))

    def rva_to_offset(rva):
        if rva < size_of_headers and rva < len(data):
            return rva
        for va, vsize, rptr, rsize in sections:
            span = max(vsize, rsize)
            if va <= rva < va + span:
                rel = rva - va
                if rel < rsize and rptr + rel < len(data):
                    return rptr + rel
        return None

    debug_timestamp_offs = []
    rsds_guid_age_spans = []
    rsds_pdb_paths = []

    if dd_off is not None and num_rvas > IMAGE_DIRECTORY_ENTRY_DEBUG:
        entry_dd_off = dd_off + IMAGE_DIRECTORY_ENTRY_DEBUG * 8
        if entry_dd_off + 8 <= opt_off + size_opt:
            dbg_rva, dbg_size = struct.unpack_from("<II", data, entry_dd_off)
            if dbg_rva and dbg_size >= 28:
                dbg_off = rva_to_offset(dbg_rva)
                if dbg_off is not None:
                    count = dbg_size // 28
                    for i in range(count):
                        ent_off = dbg_off + i * 28
                        if ent_off + 28 > len(data):
                            break
                        debug_timestamp_offs.append(ent_off + 4)
                        dbg_type, raw_size, raw_rva, raw_ptr = struct.unpack_from(
                            "<IIII", data, ent_off + 12
                        )
                        if dbg_type == IMAGE_DEBUG_TYPE_CODEVIEW and raw_size >= 24:
                            cv_off = raw_ptr if raw_ptr else rva_to_offset(raw_rva)
                            if (
                                cv_off is not None
                                and cv_off + raw_size <= len(data)
                                and data[cv_off : cv_off + 4] == RSDS_SIGNATURE
                            ):
                                rsds_guid_age_spans.append((cv_off + 4, 20))
                                raw_name = data[cv_off + 24 : cv_off + raw_size]
                                nul = raw_name.find(b"\x00")
                                if nul != -1:
                                    raw_name = raw_name[:nul]
                                rsds_pdb_paths.append(
                                    raw_name.decode("utf-8", errors="replace")
                                )

    return PeMetadata(
        coff_timestamp_off=coff_timestamp_off,
        checksum_off=checksum_off,
        debug_timestamp_offs=debug_timestamp_offs,
        rsds_guid_age_spans=rsds_guid_age_spans,
        rsds_pdb_paths=rsds_pdb_paths,
    )


def normalize_pe_bytes(data, meta, include_rsds=False):
    """Return a copy of PE bytes with volatile timestamp/checksum (and RSDS) zeroed."""
    buf = bytearray(data)
    if meta.coff_timestamp_off + 4 <= len(buf):
        buf[meta.coff_timestamp_off : meta.coff_timestamp_off + 4] = b"\x00\x00\x00\x00"
    if meta.checksum_off is not None and meta.checksum_off + 4 <= len(buf):
        buf[meta.checksum_off : meta.checksum_off + 4] = b"\x00\x00\x00\x00"
    for ts_off in meta.debug_timestamp_offs:
        if ts_off + 4 <= len(buf):
            buf[ts_off : ts_off + 4] = b"\x00\x00\x00\x00"
    if include_rsds:
        for span_off, span_len in meta.rsds_guid_age_spans:
            if span_off + span_len <= len(buf):
                buf[span_off : span_off + span_len] = b"\x00" * span_len
    return bytes(buf)


def _changed_pe_fields(data_a, meta_a, data_b, meta_b):
    fields = []
    if (
        data_a[meta_a.coff_timestamp_off : meta_a.coff_timestamp_off + 4]
        != data_b[meta_b.coff_timestamp_off : meta_b.coff_timestamp_off + 4]
    ):
        fields.append("coff_timestamp")
    if (
        meta_a.checksum_off is not None
        and meta_b.checksum_off is not None
        and data_a[meta_a.checksum_off : meta_a.checksum_off + 4]
        != data_b[meta_b.checksum_off : meta_b.checksum_off + 4]
    ):
        fields.append("checksum")
    if len(meta_a.debug_timestamp_offs) == len(meta_b.debug_timestamp_offs):
        for off_a, off_b in zip(meta_a.debug_timestamp_offs, meta_b.debug_timestamp_offs):
            if data_a[off_a : off_a + 4] != data_b[off_b : off_b + 4]:
                fields.append("debug_timestamp")
                break
    if len(meta_a.rsds_guid_age_spans) == len(meta_b.rsds_guid_age_spans):
        for (sa, la), (sb, lb) in zip(
            meta_a.rsds_guid_age_spans, meta_b.rsds_guid_age_spans
        ):
            if data_a[sa : sa + 16] != data_b[sb : sb + 16]:
                fields.append("rsds_guid")
            if data_a[sa + 16 : sa + 20] != data_b[sb + 16 : sb + 20]:
                fields.append("rsds_age")
    if meta_a.rsds_pdb_paths != meta_b.rsds_pdb_paths:
        fields.append("rsds_pdb_path")
    return sorted(set(fields))


def _extract_path_strings(data, extra_roots):
    """Return a Counter of host/build path-like strings in ASCII and UTF-16LE."""
    counts = collections.Counter()
    for match in UNIX_PATH_RE.finditer(data):
        counts[match.group(0).decode("utf-8", errors="replace")] += 1
    for match in WIN_PATH_RE.finditer(data):
        counts[match.group(0).decode("utf-8", errors="replace")] += 1
    for root in extra_roots:
        if not root:
            continue
        for variant in {root, root.replace("/", "\\")}:
            root_b = variant.encode("utf-8")
            pattern = re.compile(re.escape(root_b) + rb"[A-Za-z0-9._+/\\:@-]*")
            for match in pattern.finditer(data):
                counts[match.group(0).decode("utf-8", errors="replace")] += 1

    # Scan UTF-16LE printable sequences regardless of even/odd byte alignment.
    for u16_match in re.finditer(rb"(?:[\x20-\x7e]\x00){6,}", data):
        u16_text = u16_match.group(0).decode("utf-16-le", errors="ignore")
        for regex in (UNIX_PATH_U16_RE, WIN_PATH_U16_RE):
            for match in regex.finditer(u16_text):
                counts["u16:" + match.group(0)] += 1
        for root in extra_roots:
            if not root:
                continue
            for variant in {root, root.replace("/", "\\")}:
                pattern_u16 = re.compile(re.escape(variant) + r"[A-Za-z0-9._+/\\:@-]*")
                for match in pattern_u16.finditer(u16_text):
                    counts["u16:" + match.group(0)] += 1
    return counts


def _detect_embedded_paths(data_a, data_b, meta_a, meta_b, roots_a, roots_b):
    """Check whether differing path strings or RSDS PDB paths exist between A and B."""
    evidence = {}
    if meta_a is not None and meta_b is not None:
        if meta_a.rsds_pdb_paths != meta_b.rsds_pdb_paths:
            if any(
                ("/" in p or "\\" in p)
                for p in meta_a.rsds_pdb_paths + meta_b.rsds_pdb_paths
            ):
                evidence["rsds_pdb_paths_left"] = meta_a.rsds_pdb_paths
                evidence["rsds_pdb_paths_right"] = meta_b.rsds_pdb_paths

    paths_a = _extract_path_strings(data_a, roots_a)
    paths_b = _extract_path_strings(data_b, roots_b)
    if paths_a != paths_b:
        only_a = sorted((paths_a - paths_b).elements())
        only_b = sorted((paths_b - paths_a).elements())
        if only_a or only_b:
            evidence["paths_left"] = only_a[:10]
            evidence["paths_right"] = only_b[:10]
    return evidence


def classify_pair(data_a, data_b, roots_a=(), roots_b=()):
    """Classify two file byte payloads into one of the five reproducibility classes."""
    if data_a == data_b:
        return "identical", "non-pe", [], {}

    meta_a = parse_pe_metadata(data_a)
    meta_b = parse_pe_metadata(data_b)
    if meta_a is not None and meta_b is not None:
        kind = "pe"
        changed = _changed_pe_fields(data_a, meta_a, data_b, meta_b)
        if normalize_pe_bytes(data_a, meta_a, include_rsds=False) == normalize_pe_bytes(
            data_b, meta_b, include_rsds=False
        ):
            return "timestamp-only", kind, changed, {}
        if normalize_pe_bytes(data_a, meta_a, include_rsds=True) == normalize_pe_bytes(
            data_b, meta_b, include_rsds=True
        ):
            return "pdb-guid-only", kind, changed, {}
        path_evidence = _detect_embedded_paths(
            data_a, data_b, meta_a, meta_b, roots_a, roots_b
        )
        if path_evidence:
            return "embedded-path", kind, changed, path_evidence
        return (
            "other",
            kind,
            changed,
            {
                "sha256_left": hashlib.sha256(data_a).hexdigest()[:16],
                "sha256_right": hashlib.sha256(data_b).hexdigest()[:16],
            },
        )

    kind = "pe-vs-nonpe" if (meta_a is not None) != (meta_b is not None) else "non-pe"
    path_evidence = _detect_embedded_paths(data_a, data_b, None, None, roots_a, roots_b)
    if path_evidence:
        return "embedded-path", kind, [], path_evidence
    return (
        "other",
        kind,
        [],
        {
            "sha256_left": hashlib.sha256(data_a).hexdigest()[:16],
            "sha256_right": hashlib.sha256(data_b).hexdigest()[:16],
        },
    )


def _roots_from_build_dir(path):
    """Collect absolute build and source directory paths for embedded-path checks."""
    roots = set()
    abs_path = os.path.abspath(path)
    roots.add(abs_path)
    cache_path = os.path.join(abs_path, "CMakeCache.txt")
    if os.path.isfile(cache_path):
        with open(cache_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                for key in (
                    "CMAKE_HOME_DIRECTORY:INTERNAL=",
                    "REACTOS_SOURCE_DIR:INTERNAL=",
                    "REACTOS_BINARY_DIR:INTERNAL=",
                ):
                    if line.startswith(key):
                        val = line.split("=", 1)[1].strip()
                        if val:
                            roots.add(val)
    return sorted(roots)


def resolve_input(path, iso_name="bootcd.iso"):
    """Resolve an input build dir or .iso path to (iso_path, extra_roots)."""
    if os.path.isfile(path):
        return os.path.abspath(path), [os.path.dirname(os.path.abspath(path))]
    if os.path.isdir(path):
        iso_path = os.path.join(path, iso_name)
        if not os.path.isfile(iso_path):
            raise FileNotFoundError(f"ISO '{iso_name}' not found in build directory: {path}")
        return os.path.abspath(iso_path), _roots_from_build_dir(path)
    raise FileNotFoundError(f"Path does not exist: {path}")


def compare_inputs(left, right, iso_name="bootcd.iso", include_identical=False):
    """Compare two build directories or ISOs and return a structured report dict."""
    iso_left, roots_left = resolve_input(left, iso_name=iso_name)
    iso_right, roots_right = resolve_input(right, iso_name=iso_name)

    files_left, dirs_left = read_iso_tree(iso_left)
    files_right, dirs_right = read_iso_tree(iso_right)

    set_left = set(files_left)
    set_right = set(files_right)
    only_left = sorted(set_left - set_right)
    only_right = sorted(set_right - set_left)
    dirs_only_left = sorted(dirs_left - dirs_right)
    dirs_only_right = sorted(dirs_right - dirs_left)
    common = sorted(set_left & set_right)

    counts = {cls: 0 for cls in CLASSES}
    pe_counts = {cls: 0 for cls in CLASSES}
    non_pe_counts = {cls: 0 for cls in CLASSES}
    differences = []

    for path in only_left:
        counts["other"] += 1
        differences.append(
            {
                "path": path,
                "kind": "missing",
                "classification": "other",
                "size_left": files_left[path].size,
                "size_right": None,
                "changed_fields": [],
                "details": {"reason": "only_in_left"},
            }
        )
    for path in only_right:
        counts["other"] += 1
        differences.append(
            {
                "path": path,
                "kind": "missing",
                "classification": "other",
                "size_left": None,
                "size_right": files_right[path].size,
                "changed_fields": [],
                "details": {"reason": "only_in_right"},
            }
        )

    with open(iso_left, "rb") as fh_left, open(iso_right, "rb") as fh_right:
        for path in common:
            ent_a = files_left[path]
            ent_b = files_right[path]
            data_a = read_iso_file(fh_left, ent_a)
            data_b = read_iso_file(fh_right, ent_b)
            is_pe = is_pe_bytes(data_a) and is_pe_bytes(data_b)
            cls, kind, changed, details = classify_pair(
                data_a, data_b, roots_left, roots_right
            )
            if cls == "identical":
                kind = "pe" if is_pe else "non-pe"
            counts[cls] += 1
            if kind == "pe":
                pe_counts[cls] += 1
            else:
                non_pe_counts[cls] += 1
            if cls != "identical" or include_identical:
                differences.append(
                    {
                        "path": path,
                        "kind": kind,
                        "classification": cls,
                        "size_left": ent_a.size,
                        "size_right": ent_b.size,
                        "changed_fields": changed,
                        "details": details,
                    }
                )

    passed = (
        counts["other"] == 0
        and counts["embedded-path"] == 0
        and not dirs_only_left
        and not dirs_only_right
    )

    return {
        "left": os.path.abspath(left),
        "right": os.path.abspath(right),
        "left_iso": iso_left,
        "right_iso": iso_right,
        "pass": passed,
        "total_files": len(set_left | set_right),
        "common_files": len(common),
        "only_left": only_left,
        "only_right": only_right,
        "dirs_only_left": dirs_only_left,
        "dirs_only_right": dirs_only_right,
        "counts": counts,
        "pe_counts": pe_counts,
        "non_pe_counts": non_pe_counts,
        "differences": differences,
    }


def format_table(report, max_rows=50):
    """Format a human-readable summary table and differing-files listing."""
    lines = [
        f"Left : {report['left_iso']}",
        f"Right: {report['right_iso']}",
        f"Files: {report['total_files']} total ({report['common_files']} common, "
        f"{len(report['only_left'])} only-left, {len(report['only_right'])} only-right)",
        "",
        "| Class | PE | Non-PE | Missing | Total |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    missing_other = len(report["only_left"]) + len(report["only_right"])
    for cls in CLASSES:
        pe_n = report["pe_counts"][cls]
        non_pe_n = report["non_pe_counts"][cls]
        miss_n = missing_other if cls == "other" else 0
        tot_n = report["counts"][cls]
        lines.append(f"| {cls} | {pe_n} | {non_pe_n} | {miss_n} | {tot_n} |")

    if report["dirs_only_left"] or report["dirs_only_right"]:
        lines.append("")
        lines.append(
            f"Directory mismatch: {len(report['dirs_only_left'])} only-left, "
            f"{len(report['dirs_only_right'])} only-right"
        )

    non_ident = [d for d in report["differences"] if d["classification"] != "identical"]
    if non_ident:
        lines.extend(
            [
                "",
                "| Classification | Kind | Path | Sizes (L/R) | Detail |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        shown = non_ident if max_rows <= 0 else non_ident[:max_rows]
        for entry in shown:
            sz = f"{entry['size_left']}/{entry['size_right']}"
            detail_parts = []
            if entry["changed_fields"]:
                detail_parts.append(",".join(entry["changed_fields"]))
            if "reason" in entry["details"]:
                detail_parts.append(entry["details"]["reason"])
            if "paths_left" in entry["details"] and entry["details"]["paths_left"]:
                detail_parts.append(f"ex:{entry['details']['paths_left'][0]}")
            elif (
                "rsds_pdb_paths_left" in entry["details"]
                and entry["details"]["rsds_pdb_paths_left"]
            ):
                detail_parts.append(f"pdb:{entry['details']['rsds_pdb_paths_left'][0]}")
            detail = "; ".join(detail_parts)
            lines.append(
                f"| {entry['classification']} | {entry['kind']} | {entry['path']} | {sz} | {detail} |"
            )
        if max_rows > 0 and len(non_ident) > max_rows:
            lines.append(
                f"... ({len(non_ident) - max_rows} more differing entries omitted; "
                "use --limit 0 or --json-out)"
            )

    lines.append("")
    lines.append(f"Result: {'PASS' if report['pass'] else 'FAIL'}")
    return "\n".join(lines)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Compare two NobleOS build directories or bootcd.iso images."
    )
    parser.add_argument("left", help="First build directory or ISO image")
    parser.add_argument("right", help="Second build directory or ISO image")
    parser.add_argument(
        "--iso-name",
        default="bootcd.iso",
        help="ISO filename inside build directories (default: bootcd.iso)",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="Optional output path to write the JSON summary",
    )
    parser.add_argument(
        "--format",
        choices=("both", "table", "json"),
        default="both",
        help="Stdout format when --json-out is not used (default: both)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Max differing files in the table (0 for unlimited, default: 50)",
    )
    parser.add_argument(
        "--include-identical",
        action="store_true",
        help="Include identical files in the JSON differences list",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        report = compare_inputs(
            args.left,
            args.right,
            iso_name=args.iso_name,
            include_identical=args.include_identical,
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
            fh.write("\n")

    if args.format == "json":
        print(json.dumps(report, indent=2))
    elif args.format == "table" or args.json_out:
        print(format_table(report, max_rows=args.limit))
    else:
        print(format_table(report, max_rows=args.limit))
        print("\n--- JSON ---")
        print(json.dumps(report, indent=2))

    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
