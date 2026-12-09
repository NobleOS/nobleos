#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/qemu-regtest.py helpers
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tools/tests (from the root)."""

import importlib.util
import os
import unittest

SCRIPT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "testing",
    "qemu-regtest.py",
)


def load_regtest():
    spec = importlib.util.spec_from_file_location("qemu_regtest", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


regtest = load_regtest()

UNATTEND = """[Unattend]
Signature = "$ReactOS$"
UnattendSetupEnabled = yes

[GuiRunOnce]
%SystemRoot%\\system32\\cmd.exe /c "regtest.cmd"

[Display]
BitsPerPel = 16
"""


class SubsetUnattendTest(unittest.TestCase):
    def test_replaces_gui_run_once(self):
        text = regtest.subset_unattend_text(UNATTEND, ["kernel32_apitest"])
        self.assertIn("[GuiRunOnce]", text)
        self.assertNotIn('"regtest.cmd"', text)
        self.assertIn("rosautotest.exe /n kernel32_apitest", text)
        self.assertIn(regtest.SUBSET_CHECKPOINT, text)
        self.assertIn("redirtest1.dll", text)
        # The rest of the file is preserved.
        self.assertIn("UnattendSetupEnabled = yes", text)
        self.assertIn("[Display]", text)
        self.assertIn("BitsPerPel = 16", text)

    def test_subset_matches_full_run_environment(self):
        text = regtest.subset_unattend_text(UNATTEND, ["ole32:usrmarshal"])
        line = next(l for l in text.splitlines() if "rosautotest.exe" in l)
        self.assertIn("set WINETEST_PLATFORM=reactos&&", line)
        self.assertIn("set WINETEST_DEBUG=0&&", line)
        self.assertIn("cd /d %SystemRoot%\\bin&&", line)
        self.assertTrue(line.rstrip().endswith('rosautotest.exe /n ole32 usrmarshal"'))

    def test_module_and_test_selector(self):
        text = regtest.subset_unattend_text(UNATTEND, ["kernel32:actctx"])
        self.assertIn("rosautotest.exe /n kernel32 actctx", text)

    def test_entries_are_written_in_reverse_order(self):
        # Explorer runs RunOnce values from the highest index down, so the
        # first line of the section is the command that must run last.
        text = regtest.subset_unattend_text(
            UNATTEND, ["kernel32_apitest", "ntdll_winetest"])
        body = text.split("[GuiRunOnce]\n", 1)[1].split("[Display]")[0]
        lines = body.strip().splitlines()
        self.assertIn(regtest.SUBSET_CHECKPOINT, lines[0])
        self.assertIn("rosautotest.exe /n ntdll_winetest", lines[1])
        self.assertIn("rosautotest.exe /n kernel32_apitest", lines[2])
        self.assertIn("redirtest2.dll", lines[3])
        self.assertIn("redirtest1.dll", lines[4])

    def test_no_gui_run_once_section_is_appended(self):
        text = regtest.subset_unattend_text("[Unattend]\nSignature = x\n", ["ntdll"])
        self.assertIn("[GuiRunOnce]", text)
        self.assertTrue(text.rstrip().endswith("kernel32test_versioned.dll\""))


class SelectorTest(unittest.TestCase):
    def test_plain_module(self):
        self.assertEqual(regtest.parse_selector("kernel32_apitest"),
                         ["kernel32_apitest"])

    def test_module_and_test(self):
        self.assertEqual(regtest.parse_selector("ntdll:RtlAllocateHeap"),
                         ["ntdll", "RtlAllocateHeap"])

    def test_rejects_shell_metacharacters(self):
        for bad in ("a&b", "a b", "a/b", "a|b", "a;b", "a$b"):
            with self.assertRaises(ValueError):
                regtest.parse_selector(bad)

    def test_rejects_empty_parts(self):
        for bad in (":test", "module:", ":"):
            with self.assertRaises(ValueError):
                regtest.parse_selector(bad)


if __name__ == "__main__":
    unittest.main()
