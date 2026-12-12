#
# PROJECT:     NobleOS
# LICENSE:     GPL-2.0-or-later (https://spdx.org/licenses/GPL-2.0-or-later)
# PURPOSE:     Unit tests for tools/testing/plan-regtest.py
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
    "plan-regtest.py",
)


def load_plan():
    spec = importlib.util.spec_from_file_location("plan_regtest", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


plan_tool = load_plan()


class DocsPathTest(unittest.TestCase):
    def test_documentation_paths_are_allowed(self):
        for path in (
                "README.md",
                "docs/phase2/plan.md",
                "media/doc/WINESYNC.txt",
                "LICENSE",
                "LICENSE.md",
                "CREDITS",
                ".github/ISSUE_TEMPLATE/bug.md",
                "docs/worker-profiles.md"):
            self.assertTrue(plan_tool.is_docs_path(path), path)

    def test_workflows_other_than_the_image_builds_are_allowed(self):
        self.assertTrue(plan_tool.is_docs_path(
            ".github/workflows/codeql.yml"))
        self.assertFalse(plan_tool.is_docs_path(
            ".github/workflows/test.yml"))
        self.assertFalse(plan_tool.is_docs_path(
            ".github/workflows/build.yml"))
        # A nested workflow file is not a top-level workflow.
        self.assertFalse(plan_tool.is_docs_path(
            ".github/workflows/nested/codeql.yml"))

    def test_host_tests_and_non_harness_tools_are_allowed(self):
        self.assertTrue(plan_tool.is_docs_path("tests/host/CMakeLists.txt"))
        self.assertTrue(plan_tool.is_docs_path("tools/wiki/check.py"))
        self.assertFalse(plan_tool.is_docs_path("tools/testing/qemu-regtest.py"))
        self.assertFalse(plan_tool.is_docs_path("tools/container/Dockerfile"))
        self.assertFalse(plan_tool.is_docs_path("tools/toolchain/fetch-llvm.sh"))

    def test_code_paths_are_not_allowed(self):
        for path in (
                "ntoskrnl/mm/ARM3/page.c",
                "modules/rostests/rosautotest/CWineTest.cpp",
                "boot/bootdata/testcd.txt",
                "tools",
                "docs"):
            self.assertFalse(plan_tool.is_docs_path(path), path)


class SelectorTest(unittest.TestCase):
    def test_commas_and_whitespace_split(self):
        self.assertEqual(
            plan_tool.parse_selectors(
                "kernel32:Version, ntdll:NtOpenKey\nuser32:msg"),
            ["kernel32:Version", "ntdll:NtOpenKey", "user32:msg"])

    def test_duplicates_are_dropped(self):
        self.assertEqual(
            plan_tool.parse_selectors("kernel32:Version kernel32:Version"),
            ["kernel32:Version"])

    def test_empty_input(self):
        self.assertEqual(plan_tool.parse_selectors(""), [])
        self.assertEqual(plan_tool.parse_selectors(" , \n"), [])

    def test_malformed_selector_is_rejected(self):
        for bad in ("kernel32:", ":Version", "kernel32:Version!",
                    "bad/selector"):
            with self.assertRaises(plan_tool.PlanError):
                plan_tool.parse_selectors(bad)


class PullRequestPlanTest(unittest.TestCase):
    def test_docs_only_skips_the_run_but_keeps_the_gating_plan(self):
        plan = plan_tool.build_plan(
            "pull_request", changed_files=["README.md", "docs/a.md"])
        self.assertTrue(plan["skip"])
        self.assertEqual(plan["mode"], "gating")
        self.assertEqual(plan["shard_count"], 2)
        self.assertEqual(plan["shards"], [0, 1])
        self.assertEqual(plan["only"], [])
        self.assertEqual(plan["firmware"], ["bios"])

    def test_one_code_file_prevents_the_skip(self):
        plan = plan_tool.build_plan(
            "pull_request", changed_files=["README.md", "ntoskrnl/ke/amd64.c"])
        self.assertFalse(plan["skip"])

    def test_empty_change_list_does_not_skip(self):
        plan = plan_tool.build_plan("pull_request", changed_files=[])
        self.assertFalse(plan["skip"])

    def test_harness_paths_run_the_full_suite(self):
        for path in ("tools/testing/qemu-regtest.py",
                     "modules/rostests/rosautotest/CWineTest.cpp",
                     ".github/workflows/test.yml"):
            plan = plan_tool.build_plan(
                "pull_request", changed_files=[path])
            self.assertEqual(plan["mode"], "full", path)
            self.assertFalse(plan["skip"])
            self.assertEqual(plan["shard_count"], 4)
            self.assertEqual(plan["shards"], [0, 1, 2, 3])

    def test_full_label_runs_the_full_suite(self):
        plan = plan_tool.build_plan(
            "pull_request", changed_files=["kernel32/file.c"],
            labels=["regtest-full"])
        self.assertEqual(plan["mode"], "full")
        self.assertEqual(plan["shard_count"], 4)

    def test_full_label_on_a_docs_change_still_runs(self):
        plan = plan_tool.build_plan(
            "pull_request", changed_files=["README.md"],
            labels=["regtest-full"])
        self.assertFalse(plan["skip"])
        self.assertEqual(plan["mode"], "full")

    def test_other_labels_do_not_change_the_mode(self):
        plan = plan_tool.build_plan(
            "pull_request", changed_files=["kernel32/file.c"],
            labels=["ci", "ready-for-review"])
        self.assertEqual(plan["mode"], "gating")

    def test_bootdata_is_not_a_harness_path_in_this_plan(self):
        # The brief's harness list is narrower than the audit's; only the
        # named paths force a full run.
        plan = plan_tool.build_plan(
            "pull_request", changed_files=["boot/bootdata/testcd.txt"])
        self.assertEqual(plan["mode"], "gating")

    def test_dispatch_inputs_are_ignored_on_a_pull_request(self):
        plan = plan_tool.build_plan(
            "pull_request", changed_files=["kernel32/file.c"],
            mode="full", only="kernel32:Version", firmware="uefi")
        self.assertEqual(plan["mode"], "gating")
        self.assertEqual(plan["only"], [])
        self.assertEqual(plan["firmware"], ["bios"])


class OtherEventPlanTest(unittest.TestCase):
    def test_schedule_is_full_and_four_shards_on_both_firmwares(self):
        plan = plan_tool.build_plan("schedule", changed_files=["README.md"])
        self.assertFalse(plan["skip"])
        self.assertEqual(plan["mode"], "full")
        self.assertEqual(plan["shard_count"], 4)
        self.assertEqual(plan["shards"], [0, 1, 2, 3])
        self.assertEqual(plan["firmware"], ["bios", "uefi"])

    def test_dispatch_defaults_to_gating_on_bios(self):
        plan = plan_tool.build_plan("workflow_dispatch")
        self.assertFalse(plan["skip"])
        self.assertEqual(plan["mode"], "gating")
        self.assertEqual(plan["shard_count"], 2)
        self.assertEqual(plan["firmware"], ["bios"])

    def test_dispatch_full(self):
        plan = plan_tool.build_plan("workflow_dispatch", mode="full")
        self.assertEqual(plan["mode"], "full")
        self.assertEqual(plan["shard_count"], 4)

    def test_dispatch_uefi_runs_only_uefi(self):
        plan = plan_tool.build_plan(
            "workflow_dispatch", mode="full", firmware="uefi")
        self.assertEqual(plan["firmware"], ["uefi"])
        self.assertIn("UEFI", plan["reason"])

    def test_invalid_dispatch_firmware_is_rejected(self):
        with self.assertRaises(plan_tool.PlanError):
            plan_tool.build_plan("workflow_dispatch", firmware="coreboot")

    def test_invalid_firmware_is_rejected_for_every_event(self):
        for event in ("pull_request", "schedule"):
            with self.assertRaises(plan_tool.PlanError):
                plan_tool.build_plan(event, firmware="coreboot")

    def test_dispatch_only_runs_one_shard(self):
        plan = plan_tool.build_plan(
            "workflow_dispatch", mode="gating", only="kernel32:Version")
        self.assertEqual(plan["only"], ["kernel32:Version"])
        self.assertEqual(plan["shard_count"], 1)
        self.assertEqual(plan["shards"], [0])

    def test_invalid_dispatch_mode_is_rejected(self):
        with self.assertRaises(plan_tool.PlanError):
            plan_tool.build_plan("workflow_dispatch", mode="nightly")

    def test_unsupported_event_is_rejected(self):
        with self.assertRaises(plan_tool.PlanError):
            plan_tool.build_plan("push")


class CliTest(unittest.TestCase):
    def _run(self, argv):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "github-output")
            rc = plan_tool.main(argv + ["--github-output", output])
            values = {}
            if os.path.exists(output):
                with open(output, "r", encoding="utf-8") as f:
                    for line in f:
                        key, _, value = line.rstrip("\n").partition("=")
                        values[key] = value
            return rc, values

    def test_pull_request_from_a_changed_files_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "changed.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("README.md\ndocs/plan.md\n")
            rc, values = self._run(
                ["--event", "pull_request", "--changed-files", path])
        self.assertEqual(rc, 0)
        self.assertEqual(values["mode"], "gating")
        self.assertEqual(values["skip"], "true")
        self.assertEqual(values["shard_count"], "2")
        self.assertEqual(json.loads(values["shards"]), [0, 1])
        self.assertEqual(json.loads(values["firmware"]), ["bios"])
        self.assertEqual(json.loads(values["only"]), [])
        self.assertTrue(values["reason"])

    def test_dispatch_only_outputs_a_json_list(self):
        rc, values = self._run([
            "--event", "workflow_dispatch", "--mode", "gating",
            "--only", "kernel32:Version,ntdll:NtOpenKey",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(values["mode"], "gating")
        self.assertEqual(values["skip"], "false")
        self.assertEqual(values["shard_count"], "1")
        self.assertEqual(json.loads(values["shards"]), [0])
        self.assertEqual(json.loads(values["firmware"]), ["bios"])
        self.assertEqual(json.loads(values["only"]),
                         ["kernel32:Version", "ntdll:NtOpenKey"])

    def test_dispatch_firmware_reaches_the_outputs(self):
        rc, values = self._run([
            "--event", "workflow_dispatch", "--mode", "full",
            "--firmware", "uefi",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(values["firmware"]), ["uefi"])

    def test_pull_request_without_a_diff_source_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "github-output")
            rc = plan_tool.main(
                ["--event", "pull_request", "--github-output", output])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(output))


if __name__ == "__main__":
    unittest.main()
