#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for shard selection in tools/testing/qemu-regtest.py
# COPYRIGHT:   Copyright 2026 IASoft (PVT) LTD
#
"""Run with: python3 -m unittest discover -s tools/tests (from the root)."""

import importlib.util
import json
import os
import tempfile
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


class ModuleOfTestFileTest(unittest.TestCase):
    def test_winetest_suffix(self):
        self.assertEqual(regtest.module_of_test_file("kernel32_winetest.exe"),
                         "kernel32")

    def test_module_name_keeps_its_own_underscore(self):
        self.assertEqual(regtest.module_of_test_file("ws2_32_winetest.exe"),
                         "ws2_32")
        self.assertEqual(
            regtest.module_of_test_file("delayimp_nohook_test.exe"),
            "delayimp_nohook")

    def test_no_underscore(self):
        self.assertEqual(regtest.module_of_test_file("kmtest.exe"), "kmtest")

    def test_path_is_ignored(self):
        self.assertEqual(
            regtest.module_of_test_file("C:\\Windows\\bin\\ntdll_winetest.exe"),
            "ntdll")


class ParseShardTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(regtest.parse_shard("0/4"), (0, 4))
        self.assertEqual(regtest.parse_shard("3/4"), (3, 4))
        self.assertEqual(regtest.parse_shard("0/1"), (0, 1))

    def test_invalid(self):
        for bad in ("4/4", "-1/4", "0/0", "1", "x/4", "1/2/3", ""):
            with self.assertRaises(ValueError):
                regtest.parse_shard(bad)


class SplitShardsTest(unittest.TestCase):
    def test_every_module_once(self):
        modules = ["a", "b", "c", "d", "e", "f", "g"]
        durations = {module: 1.0 for module in modules}
        shards = regtest.split_shards(modules, durations, 3)
        self.assertEqual(sorted(m for shard in shards for m in shard),
                         modules)
        self.assertTrue(all(shard for shard in shards))

    def test_deterministic(self):
        durations = {"kernel32": 400.0, "user32": 440.0, "ntdll": 180.0,
                     "gdi32": 170.0, "shell32": 300.0, "reg": 70.0}
        first = regtest.split_shards(durations, durations, 4)
        second = regtest.split_shards(durations, durations, 4)
        self.assertEqual(first, second)

    def test_balances_by_duration(self):
        durations = {"a": 100.0, "b": 80.0, "c": 60.0, "d": 40.0, "e": 20.0}
        shards = regtest.split_shards(durations, durations, 2)
        # Longest-first: a->0, b->1, c->1, d->0, e->0 (the tie at the end
        # goes to the lower index).
        self.assertEqual(shards, [["a", "d", "e"], ["b", "c"]])
        load = [sum(durations[m] for m in shard) for shard in shards]
        self.assertLessEqual(abs(load[0] - load[1]), 20.0)

    def test_round_robin_without_durations(self):
        modules = ["a", "b", "c", "d", "e"]
        shards = regtest.split_shards(modules, {}, 2)
        self.assertEqual(shards, [["a", "c", "e"], ["b", "d"]])

    def test_one_shard(self):
        self.assertEqual(regtest.split_shards(["a", "b"], {}, 1),
                         [["a", "b"]])


class SkipListTest(unittest.TestCase):
    def test_hides_other_modules(self):
        files = ["kernel32_winetest.exe", "ntdll_winetest.exe",
                 "kmtest.exe", "ws2_32_winetest.exe"]
        skip = regtest.build_skip_list(files, ["kernel32", "ws2_32"])
        self.assertEqual(skip, ["kmtest.exe", "ntdll_winetest.exe"])

    def test_nothing_to_skip(self):
        self.assertEqual(
            regtest.build_skip_list(["kernel32_winetest.exe"], ["kernel32"]),
            [])


class ModuleDurationsTest(unittest.TestCase):
    def _write(self, document):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(document, f)
        self.addCleanup(os.unlink, path)
        return path

    def test_plain_mapping(self):
        path = self._write({"kernel32": 400.0, "ntdll": 180.0})
        self.assertEqual(regtest.load_module_durations(path),
                         {"kernel32": 400.0, "ntdll": 180.0})

    def test_nested_mapping_and_files(self):
        path = self._write({"modules": {
            "kernel32": {"seconds": 400.0,
                         "files": ["kernel32_winetest.exe"]},
            "ntdll": {"seconds": 180.0},
        }})
        self.assertEqual(regtest.load_module_durations(path),
                         {"kernel32": 400.0, "ntdll": 180.0})
        self.assertEqual(regtest.load_module_files(path),
                         ["kernel32_winetest.exe"])


class ExchangeMbrTest(unittest.TestCase):
    def test_one_bootable_fat16_partition(self):
        mbr = regtest.exchange_mbr()
        self.assertEqual(len(mbr), 512)
        self.assertEqual(mbr[510:512], b"\x55\xaa")
        entry = mbr[446:462]
        self.assertEqual(entry[0], 0x80)
        self.assertEqual(entry[4], regtest.MBR_FAT16_TYPE)
        lba = int.from_bytes(entry[8:12], "little")
        sectors = int.from_bytes(entry[12:16], "little")
        self.assertEqual(lba, 2048)
        self.assertEqual(sectors * 512, regtest.EXCHANGE_PARTITION_SIZE)
        # The filesystem sits at the partition's LBA.
        self.assertEqual(lba * 512, 1024 * 1024)

    def test_exchange_image_has_room_for_the_partition(self):
        self.assertGreaterEqual(
            regtest.EXCHANGE_SIZE,
            regtest.EXCHANGE_PARTITION_LBA * 512 +
            regtest.EXCHANGE_PARTITION_SIZE)


class InstallUnattendTest(unittest.TestCase):
    UNATTEND = """[Unattend]
Signature = "$ReactOS$"

[GuiRunOnce]
%SystemRoot%\\system32\\cmd.exe /c "regtest.cmd"

[Display]
BitsPerPel = 16
"""

    def test_replaces_run_once(self):
        text = regtest.install_unattend_text(self.UNATTEND)
        self.assertIn("[GuiRunOnce]", text)
        self.assertNotIn("regtest.cmd", text)
        self.assertIn("nobleos-shard.cmd install", text)
        self.assertIn("copy /y", text)
        self.assertIn("nobleos-shard\\shard.cmd", text)
        self.assertIn("[Display]", text)
        self.assertIn("BitsPerPel = 16", text)

    def test_copy_runs_before_launcher(self):
        # Values are written in reverse order because Explorer runs the
        # highest index first.
        text = regtest.install_unattend_text(self.UNATTEND)
        body = text.split("[GuiRunOnce]\n", 1)[1].split("[Display]")[0]
        lines = [line for line in body.strip().splitlines() if line]
        self.assertIn("nobleos-shard.cmd install", lines[0])
        self.assertIn("copy /y", lines[1])


if __name__ == "__main__":
    unittest.main()
