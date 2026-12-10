#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/update-module-durations.py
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
    "update-module-durations.py",
)


def load_tool():
    spec = importlib.util.spec_from_file_location("update_module_durations", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = load_tool()

JUNIT = """<?xml version='1.0' encoding='utf-8'?>
<testsuites>
  <testsuite name="setup" time="200.0">
    <testcase name="install" classname="setup" time="200.0" />
  </testsuite>
  <testsuite name="ntdll" time="100.5">
    <testcase name="file" classname="ntdll" time="0.0"><error message="crash" /></testcase>
    <testcase name="large_int" classname="ntdll" time="0.0"><error message="no result (crashed or hung)" /></testcase>
    <testcase name="RtlBitmap" classname="ntdll" time="100.5" />
  </testsuite>
  <testsuite name="user32" time="20.0">
    <testcase name="dialog" classname="user32" time="20.0" />
  </testsuite>
</testsuites>
"""

CURRENT = {
    "_comment": "old",
    "generated_from": "old run",
    "files_from": "test-files.txt of some run",
    "modules": {
        "ntdll": {"seconds": 5.0, "files": ["ntdll_apitest.exe", "ntdll_winetest.exe"]},
        "mshtml": {"seconds": 99.0, "files": ["mshtml_winetest.exe"]},
    },
}


class UpdateModuleDurationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.junit = os.path.join(self.tmp.name, "junit.xml")
        with open(self.junit, "w", encoding="utf-8") as f:
            f.write(JUNIT)

    def tearDown(self):
        self.tmp.cleanup()

    def test_seconds_add_the_crash_cost(self):
        seconds, crashes = tool.module_seconds(self.junit, crash_seconds=40.0)
        self.assertEqual(seconds, {"ntdll": 140.5, "user32": 20.0})
        self.assertEqual(crashes, {"ntdll": 1, "user32": 0})

    def test_build_keeps_only_reported_modules_and_their_files(self):
        data, missing = tool.build(self.junit, CURRENT, "run 1", crash_seconds=40.0)
        self.assertEqual(sorted(data["modules"]), ["ntdll", "user32"])
        self.assertEqual(data["modules"]["ntdll"]["files"],
                         ["ntdll_apitest.exe", "ntdll_winetest.exe"])
        self.assertEqual(data["modules"]["user32"]["files"], [])
        self.assertEqual(missing, ["user32"])
        self.assertEqual(data["generated_from"], "run 1")
        self.assertEqual(data["files_from"], CURRENT["files_from"])

    def test_main_rewrites_the_file(self):
        path = os.path.join(self.tmp.name, "durations.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(CURRENT, f)
        rc = tool.main([self.junit, "--source", "run 2", "--durations", path])
        self.assertEqual(rc, 0)
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["modules"]["ntdll"]["seconds"], 140.5)
        self.assertNotIn("mshtml", data["modules"])


if __name__ == "__main__":
    unittest.main()
