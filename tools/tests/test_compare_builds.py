#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/compare-builds.py using synthetic PE and ISO images
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tools/tests -v"""

import contextlib
import importlib.util
import io
import json
import os
import struct
import tempfile
import unittest

SCRIPT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "testing",
    "compare-builds.py",
)


def load_compare_builds():
    spec = importlib.util.spec_from_file_location("compare_builds", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare_builds = load_compare_builds()


def build_synthetic_pe(
    *,
    pe64=True,
    coff_timestamp=0x65000000,
    checksum=0x11223344,
    debug_timestamp=0x65000000,
    rsds_guid=b"\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10",
    rsds_age=1,
    pdb_path=b"ntoskrnl.pdb",
    text_code=b"\x48\x83\xec\x28\x33\xc0\x48\x83\xc4\x28\xc3",
    rdata_extra=b"NobleOS\x00",
    include_debug=True,
):
    """Construct a minimal valid PE32 or PE32+ binary in memory."""
    e_lfanew = 0x40
    dos_header = bytearray(e_lfanew)
    dos_header[0:2] = b"MZ"
    struct.pack_into("<I", dos_header, 0x3C, e_lfanew)

    # .text at RVA 0x1000, raw offset 0x200
    # .rdata at RVA 0x2000, raw offset 0x400
    text_va = 0x1000
    text_raw_off = 0x200
    rdata_va = 0x2000
    rdata_raw_off = 0x400

    rdata_buf = bytearray()
    dbg_rva = 0
    dbg_size = 0
    if include_debug:
        dbg_rva = rdata_va
        dbg_size = 28
        cv_rva = rdata_va + 28
        cv_raw_off = rdata_raw_off + 28
        rsds_blob = b"RSDS" + rsds_guid + struct.pack("<I", rsds_age) + pdb_path + b"\x00"
        dbg_entry = struct.pack(
            "<IIHHIIII",
            0,
            debug_timestamp,
            0,
            0,
            2,  # IMAGE_DEBUG_TYPE_CODEVIEW
            len(rsds_blob),
            cv_rva,
            cv_raw_off,
        )
        rdata_buf.extend(dbg_entry)
        rdata_buf.extend(rsds_blob)
    rdata_buf.extend(rdata_extra)

    text_padded = text_code.ljust(0x200, b"\x00")
    rdata_pad_len = ((len(rdata_buf) + 0x1FF) // 0x200) * 0x200
    if rdata_pad_len == 0:
        rdata_pad_len = 0x200
    rdata_padded = bytes(rdata_buf).ljust(rdata_pad_len, b"\x00")

    size_opt = 0xF0 if pe64 else 0xE0
    machine = 0x8664 if pe64 else 0x014C
    coff_hdr = struct.pack(
        "<HHIIIHH",
        machine,
        2,  # NumberOfSections
        coff_timestamp,
        0,
        0,
        size_opt,
        0x0022,
    )

    opt_hdr = bytearray(size_opt)
    if pe64:
        struct.pack_into("<H", opt_hdr, 0, 0x020B)
        struct.pack_into("<I", opt_hdr, 16, text_va)
        struct.pack_into("<Q", opt_hdr, 24, 0x140000000)
        struct.pack_into("<II", opt_hdr, 32, 0x1000, 0x200)
        struct.pack_into("<II", opt_hdr, 56, 0x4000, 0x200)
        struct.pack_into("<I", opt_hdr, 64, checksum)
        struct.pack_into("<H", opt_hdr, 68, 1)
        struct.pack_into("<I", opt_hdr, 108, 16)
        dd_off = 112
    else:
        struct.pack_into("<H", opt_hdr, 0, 0x010B)
        struct.pack_into("<I", opt_hdr, 16, text_va)
        struct.pack_into("<I", opt_hdr, 28, 0x00400000)
        struct.pack_into("<II", opt_hdr, 32, 0x1000, 0x200)
        struct.pack_into("<II", opt_hdr, 56, 0x4000, 0x200)
        struct.pack_into("<I", opt_hdr, 64, checksum)
        struct.pack_into("<H", opt_hdr, 68, 1)
        struct.pack_into("<I", opt_hdr, 92, 16)
        dd_off = 96

    struct.pack_into("<II", opt_hdr, dd_off + 6 * 8, dbg_rva, dbg_size)

    sec_text = struct.pack(
        "<8sIIIIIIHHI",
        b".text\x00\x00\x00",
        len(text_code),
        text_va,
        len(text_padded),
        text_raw_off,
        0,
        0,
        0,
        0,
        0x60000020,
    )
    sec_rdata = struct.pack(
        "<8sIIIIIIHHI",
        b".rdata\x00\x00",
        len(rdata_buf),
        rdata_va,
        len(rdata_padded),
        rdata_raw_off,
        0,
        0,
        0,
        0,
        0x40000040,
    )

    headers = bytes(dos_header) + b"PE\x00\x00" + coff_hdr + bytes(opt_hdr) + sec_text + sec_rdata
    headers = headers.ljust(text_raw_off, b"\x00")
    return headers + text_padded + rdata_padded


def _iso_record(ident, lba, size, is_dir=False):
    rec_len = 33 + len(ident)
    if rec_len % 2 == 1:
        rec_len += 1
    rec = bytearray(rec_len)
    rec[0] = rec_len
    struct.pack_into("<II", rec, 2, lba, lba)
    struct.pack_into("<II", rec, 10, size, size)
    rec[25] = 0x02 if is_dir else 0x00
    struct.pack_into("<HH", rec, 28, 1, 1)
    rec[32] = len(ident)
    rec[33 : 33 + len(ident)] = ident
    return bytes(rec)


def build_synthetic_iso(path, file_map):
    """Build a minimal valid ISO 9660 image from {rel_path: bytes}."""
    sec_size = 2048
    tree = {"": {"dirs": set(), "files": {}}}
    for rel, content in sorted(file_map.items()):
        parts = [p for p in rel.split("/") if p]
        parent = ""
        for dpart in parts[:-1]:
            cur = f"{parent}/{dpart}" if parent else dpart
            tree[parent]["dirs"].add(dpart)
            tree.setdefault(cur, {"dirs": set(), "files": {}})
            parent = cur
        tree[parent]["files"][parts[-1]] = content

    dir_order = sorted(tree.keys(), key=lambda p: (p.count("/"), p))
    # Sector layout: 0..15 empty, 16 PVD, 17 terminator, 18.. dirs, then files.
    next_lba = 18
    dir_lbas = {}
    dir_blobs = {}
    # Reserve 1 sector per directory (sufficient for unit test trees).
    for d in dir_order:
        dir_lbas[d] = next_lba
        next_lba += 1

    file_lbas = {}
    file_blobs = {}
    for rel in sorted(file_map):
        data = file_map[rel]
        file_lbas[rel] = next_lba
        n_secs = max(1, (len(data) + sec_size - 1) // sec_size)
        file_blobs[rel] = data.ljust(n_secs * sec_size, b"\x00")
        next_lba += n_secs

    for d in dir_order:
        entries = bytearray()
        entries.extend(_iso_record(b"\x00", dir_lbas[d], sec_size, is_dir=True))
        parent = d.rsplit("/", 1)[0] if "/" in d else ""
        entries.extend(_iso_record(b"\x01", dir_lbas[parent], sec_size, is_dir=True))
        for sub in sorted(tree[d]["dirs"]):
            sub_path = f"{d}/{sub}" if d else sub
            entries.extend(_iso_record(sub.encode("utf-8"), dir_lbas[sub_path], sec_size, is_dir=True))
        for fname in sorted(tree[d]["files"]):
            rel = f"{d}/{fname}" if d else fname
            ident = (fname + ";1").encode("utf-8")
            entries.extend(_iso_record(ident, file_lbas[rel], len(file_map[rel]), is_dir=False))
        assert len(entries) <= sec_size
        dir_blobs[d] = bytes(entries).ljust(sec_size, b"\x00")

    pvd = bytearray(sec_size)
    pvd[0] = 1
    pvd[1:6] = b"CD001"
    pvd[6] = 1
    struct.pack_into("<II", pvd, 80, next_lba, next_lba)
    struct.pack_into("<HH", pvd, 128, sec_size, sec_size)
    root_rec = _iso_record(b"\x00", dir_lbas[""], sec_size, is_dir=True)
    pvd[156 : 156 + len(root_rec)] = root_rec

    term = bytearray(sec_size)
    term[0] = 255
    term[1:6] = b"CD001"
    term[6] = 1

    with open(path, "wb") as fh:
        fh.write(b"\x00" * (16 * sec_size))
        fh.write(pvd)
        fh.write(term)
        for d in dir_order:
            fh.write(dir_blobs[d])
        for rel in sorted(file_map):
            fh.write(file_blobs[rel])


class CompareBuildsTest(unittest.TestCase):
    def test_classify_pe_classes_64_and_32(self):
        for pe64 in (True, False):
            base = build_synthetic_pe(pe64=pe64)

            cls, kind, _, _ = compare_builds.classify_pair(base, base)
            self.assertEqual((cls, kind), ("identical", "non-pe"))

            ts_diff = build_synthetic_pe(
                pe64=pe64,
                coff_timestamp=0x66000001,
                checksum=0xAABBCCDD,
                debug_timestamp=0x66000002,
            )
            cls, kind, changed, _ = compare_builds.classify_pair(base, ts_diff)
            self.assertEqual(cls, "timestamp-only")
            self.assertEqual(kind, "pe")
            self.assertIn("coff_timestamp", changed)
            self.assertIn("debug_timestamp", changed)

            pdb_diff = build_synthetic_pe(
                pe64=pe64,
                coff_timestamp=0x66000001,
                checksum=0xAABBCCDD,
                rsds_guid=b"\xff" * 16,
                rsds_age=2,
            )
            cls, kind, changed, _ = compare_builds.classify_pair(base, pdb_diff)
            self.assertEqual(cls, "pdb-guid-only")
            self.assertEqual(kind, "pe")
            self.assertIn("rsds_guid", changed)
            self.assertIn("rsds_age", changed)

            path_pdb_a = build_synthetic_pe(pe64=pe64, pdb_path=b"/tmp/build-a/ntoskrnl.pdb")
            path_pdb_b = build_synthetic_pe(pe64=pe64, pdb_path=b"/tmp/build-b-longer/ntoskrnl.pdb")
            cls, kind, _, details = compare_builds.classify_pair(path_pdb_a, path_pdb_b)
            self.assertEqual(cls, "embedded-path")
            self.assertEqual(kind, "pe")
            self.assertIn("rsds_pdb_paths_left", details)

            path_rdata_a = build_synthetic_pe(pe64=pe64, rdata_extra=b"/home/dev0/a/main.c\x00")
            path_rdata_b = build_synthetic_pe(pe64=pe64, rdata_extra=b"/home/dev0/longer_b/main.c\x00")
            cls, kind, _, details = compare_builds.classify_pair(path_rdata_a, path_rdata_b)
            self.assertEqual(cls, "embedded-path")
            self.assertIn("paths_left", details)

            u16_a = build_synthetic_pe(
                pe64=pe64, rdata_extra="C:\\build\\dir_a\\res.rc\x00".encode("utf-16-le")
            )
            u16_b = build_synthetic_pe(
                pe64=pe64, rdata_extra="C:\\build\\dir_b\\res.rc\x00".encode("utf-16-le")
            )
            cls, kind, _, details = compare_builds.classify_pair(u16_a, u16_b)
            self.assertEqual(cls, "embedded-path")
            self.assertIn("paths_left", details)

            code_diff = build_synthetic_pe(pe64=pe64, text_code=b"\x90\x90\xc3")
            cls, kind, _, _ = compare_builds.classify_pair(base, code_diff)
            self.assertEqual(cls, "other")
            self.assertEqual(kind, "pe")

    def test_compare_build_dirs_passing_exit_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            dir_a = os.path.join(tmp, "repro-a")
            dir_b = os.path.join(tmp, "repro-b")
            os.makedirs(dir_a)
            os.makedirs(dir_b)

            pe_a1 = build_synthetic_pe(pe64=True, coff_timestamp=1, checksum=11)
            pe_b1 = build_synthetic_pe(pe64=True, coff_timestamp=2, checksum=22)
            pe_a2 = build_synthetic_pe(pe64=False, rsds_guid=b"\x11" * 16)
            pe_b2 = build_synthetic_pe(pe64=False, rsds_guid=b"\x22" * 16)

            build_synthetic_iso(
                os.path.join(dir_a, "bootcd.iso"),
                {
                    "reactos/system32/ntoskrnl.exe": pe_a1,
                    "reactos/system32/ntdll.dll": pe_a2,
                    "readme.txt": b"NobleOS\n",
                },
            )
            build_synthetic_iso(
                os.path.join(dir_b, "bootcd.iso"),
                {
                    "reactos/system32/ntoskrnl.exe": pe_b1,
                    "reactos/system32/ntdll.dll": pe_b2,
                    "readme.txt": b"NobleOS\n",
                },
            )

            json_out = os.path.join(tmp, "summary.json")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = compare_builds.main([dir_a, dir_b, "--json-out", json_out])
            self.assertEqual(rc, 0)
            with open(json_out, "r", encoding="utf-8") as fh:
                report = json.load(fh)
            self.assertTrue(report["pass"])
            self.assertEqual(
                report["counts"],
                {
                    "identical": 1,
                    "timestamp-only": 1,
                    "pdb-guid-only": 1,
                    "embedded-path": 0,
                    "other": 0,
                },
            )

    def test_compare_isos_fail_on_embedded_path_and_other_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            iso_a = os.path.join(tmp, "a.iso")
            iso_b = os.path.join(tmp, "b.iso")

            build_synthetic_iso(
                iso_a,
                {
                    "loader/freeldr.sys": b"boot-a",
                    "reactos/system32/hal.dll": build_synthetic_pe(
                        pdb_path=b"/tmp/dir-a/hal.pdb"
                    ),
                    "only-a.txt": b"extra",
                },
            )
            build_synthetic_iso(
                iso_b,
                {
                    "loader/freeldr.sys": b"boot-b",
                    "reactos/system32/hal.dll": build_synthetic_pe(
                        pdb_path=b"/tmp/dir-b/hal.pdb"
                    ),
                },
            )

            report = compare_builds.compare_inputs(iso_a, iso_b)
            self.assertFalse(report["pass"])
            self.assertEqual(report["counts"]["embedded-path"], 1)
            self.assertEqual(report["counts"]["other"], 2)
            self.assertEqual(report["only_left"], ["only-a.txt"])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = compare_builds.main([iso_a, iso_b, "--format", "json"])
            self.assertEqual(rc, 1)
            parsed = json.loads(buf.getvalue())
            self.assertFalse(parsed["pass"])


if __name__ == "__main__":
    unittest.main()
