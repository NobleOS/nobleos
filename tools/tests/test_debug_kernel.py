#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/debug-kernel.sh argument and PE/LLDB generation
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tools/tests -v."""

import os
import struct
import subprocess
import tempfile
import unittest

SCRIPT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "testing",
    "debug-kernel.sh",
)


def write_minimal_pe64(path, image_base):
    """Create a minimal PE32+ header containing ImageBase at the COFF optional offset."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    buf = bytearray(0x200)
    buf[0:2] = b"MZ"
    e_lfanew = 0x80
    struct.pack_into("<I", buf, 0x3C, e_lfanew)
    buf[e_lfanew : e_lfanew + 4] = b"PE\x00\x00"
    opt = e_lfanew + 24
    struct.pack_into("<H", buf, opt, 0x20B)  # PE32+
    struct.pack_into("<Q", buf, opt + 24, image_base)
    with open(path, "wb") as f:
        f.write(buf)


def create_fake_build(root):
    """Populate a minimal NobleOS build tree with fake PE binaries, PDBs, and ISO."""
    ntos_exe = os.path.join(root, "ntoskrnl", "Debug", "ntoskrnl.exe")
    hal_exe = os.path.join(root, "hal", "halx86", "Debug", "hal.dll")
    ntdll_exe = os.path.join(root, "dll", "ntdll", "Debug", "ntdll.dll")
    write_minimal_pe64(ntos_exe, 0x400000)
    write_minimal_pe64(hal_exe, 0x10000)
    write_minimal_pe64(ntdll_exe, 0x7FFB7000000)

    pdb_dir = os.path.join(root, "msvc_pdb", "Debug")
    os.makedirs(pdb_dir, exist_ok=True)
    for stem in ("ntoskrnl", "hal", "ntdll"):
        with open(os.path.join(pdb_dir, f"{stem}.pdb"), "wb") as f:
            f.write(b"Microsoft C/C++ MSF 7.00\r\n")

    iso_path = os.path.join(root, "bootcd.iso")
    with open(iso_path, "wb") as f:
        f.write(b"FAKEISO")
    return iso_path


class DebugKernelScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.build_dir = os.path.join(self.tmpdir.name, "build")
        self.iso_path = create_fake_build(self.build_dir)

    def tearDown(self):
        self.tmpdir.cleanup()

    def run_script(self, *args):
        return subprocess.run(
            ["bash", SCRIPT_PATH, *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_default_bios_ntoskrnl_slide_and_breakpoint(self):
        proc = self.run_script("--build-dir", self.build_dir, "--port", "2345", "--print-only")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn("Module ntoskrnl.exe: PE ImageBase=0x400000, runtime=0xfffff80000400000, slide=0xfffff80000000000", out)
        self.assertIn("-m 2048", out)
        self.assertIn("-smp 2", out)
        self.assertIn("-boot d", out)
        self.assertIn("-display none", out)
        self.assertIn("-no-reboot", out)
        self.assertIn("-gdb tcp::2345 -S", out)
        self.assertNotIn("-machine q35", out)
        self.assertIn('target modules load --file "ntoskrnl.exe" --slide 0xfffff80000000000', out)
        self.assertIn("breakpoint set -H -n KiSystemStartup", out)

    def test_uefi_and_second_module_by_stem_and_negative_slide(self):
        proc = self.run_script(
            self.iso_path,
            "--firmware", "uefi",
            "--module", "hal@0xFFFFF80000260000",
            "--module", "ntdll.dll@0x7FFB0000000",
            "--no-break",
            "--break", "NtCreateFile",
            "--break", "0xFFFFF80000721FA0",
            "--print-only",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn("-machine q35", out)
        self.assertIn("OVMF_CODE_4M.fd", out)
        self.assertIn("Module hal.dll: PE ImageBase=0x10000, runtime=0xfffff80000260000, slide=0xfffff80000250000", out)
        self.assertIn("Module ntdll.dll: PE ImageBase=0x7ffb7000000, runtime=0x7ffb0000000, slide=0xfffffffff9000000", out)
        self.assertIn('target modules load --file "hal.dll" --slide 0xfffff80000250000', out)
        self.assertIn('target modules load --file "ntdll.dll" --slide 0xfffffffff9000000', out)
        self.assertIn("breakpoint set -H -n NtCreateFile", out)
        self.assertIn("breakpoint set -H -a 0xFFFFF80000721FA0", out)
        self.assertNotIn("KiSystemStartup", out)

    def test_invalid_options_fail_cleanly(self):
        bad_fw = self.run_script("--build-dir", self.build_dir, "--firmware", "invalid", "--print-only")
        self.assertNotEqual(bad_fw.returncode, 0)
        bad_mod = self.run_script("--build-dir", self.build_dir, "--module", "nonexistent@0x1000", "--print-only")
        self.assertNotEqual(bad_mod.returncode, 0)


if __name__ == "__main__":
    unittest.main()
