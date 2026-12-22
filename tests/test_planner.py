import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_config import team, two_roles
from team_runtime.config import ConfigError
from team_runtime.planner import compile_plan


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "team.json"
        self.research = self.root / "tasks/research.md"
        self.research.parent.mkdir()
        self.research.write_text("Research evidence.\n", encoding="utf-8")
        (self.research.parent / "review.md").write_text("Review evidence.\n", encoding="utf-8")
        self.write_team(two_roles())

    def write_team(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def compile(self):
        return compile_plan(self.path)

    def test_compile_is_offline_and_orders_the_researcher_before_review(self):
        with patch.dict("os.environ", {"HERMES_HOME": str(self.root / "no-profile")}), \
                patch.dict(sys.modules, {"hermes_cli": None, "tools": None, "agent": None}), \
                patch("socket.socket", side_effect=AssertionError("planner attempted network")), \
                patch("subprocess.Popen", side_effect=AssertionError("planner started a process")):
            plan = self.compile()
        self.assertEqual(set(plan), {"schema_version", "driver", "roles", "routes", "limits", "data_policy",
                                     "adapter_contract", "role_order", "plan_digest"})
        self.assertEqual(plan["adapter_contract"], "guarded-hermes-v1")
        self.assertEqual(plan["role_order"], ["researcher", "reviewer"])
        self.assertEqual(plan["roles"]["researcher"]["task_text"], "Research evidence.\n")
        self.assertEqual(plan["roles"]["reviewer"]["input_refs"], ["brief", "researcher:evidence"])
        self.assertFalse((self.root / "no-profile").exists())
        self.assertNotIn(str(self.root), json.dumps(plan))

    def test_task_symlinks_are_rejected_at_every_component_even_inside_root(self):
        real = self.research.rename(self.research.with_name("actual.md"))
        self.research.symlink_to(real)
        with self.assertRaisesRegex(ConfigError, "task_ref.*symlink"):
            self.compile()
        self.research.unlink()
        real.rename(self.research)
        data = two_roles()
        (self.root / "linked").symlink_to(self.research.parent, target_is_directory=True)
        data["roles"]["researcher"]["task_ref"] = "linked/research.md"
        self.write_team(data)
        with self.assertRaisesRegex(ConfigError, "task_ref.*symlink"):
            self.compile()

    def test_task_reads_only_regular_files_and_never_blocks_on_a_fifo(self):
        self.research.unlink()
        self.research.mkdir()
        with self.assertRaisesRegex(ConfigError, "task_ref.*regular file"):
            self.compile()
        self.research.rmdir()
        os.mkfifo(self.research)
        with self.assertRaisesRegex(ConfigError, "task_ref.*regular file"):
            self.compile()

    def test_task_text_is_bounded_utf8_without_nontext_controls(self):
        for payload, message in ((b"a" * (256 * 1024 + 1), "256 KiB"),
                                 (b"\xff", "UTF-8"), (b"abc\x00", "control"),
                                 ("abc\u202e".encode(), "control"), (b"\n \t", "empty")):
            self.research.write_bytes(payload)
            with self.subTest(message=message), self.assertRaisesRegex(ConfigError, "task_ref.*" + message):
                self.compile()

    def test_digest_is_canonical_and_binds_task_content_and_input_refs(self):
        first = self.compile()
        digest = first.pop("plan_digest")
        encoded = json.dumps(first, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(digest, hashlib.sha256(encoded).hexdigest())
        data = two_roles()
        self.path.write_text(json.dumps(data, sort_keys=True, indent=4))
        self.assertEqual(self.compile()["plan_digest"], digest)
        data["routes"]["working"]["reasoning"] = {"mode": "inherit"}
        self.write_team(data)
        self.assertEqual(self.compile()["plan_digest"], digest)
        self.research.write_bytes(b"Research evidence.\r\n")
        self.assertNotEqual(self.compile()["plan_digest"], digest)
        self.research.write_text("Research evidence.\n")
        data["roles"]["reviewer"]["input_refs"].reverse()
        self.write_team(data)
        self.assertNotEqual(self.compile()["plan_digest"], digest)

    def test_task_text_is_not_preprocessed_and_skill_deps_are_not_activated(self):
        text = "---\ndeps: [fixture] \n---\n!`touch never-run`\n![image](local.png)\n"
        self.research.write_text(text)
        with patch("subprocess.Popen", side_effect=AssertionError("planner started a process")), \
                patch("socket.socket", side_effect=AssertionError("planner attempted network")):
            self.assertEqual(self.compile()["roles"]["researcher"]["task_text"], text)
            data = team()
            data["roles"]["researcher"]["skills"] = ["tasks/research.md"]
            self.write_team(data)
            with self.assertRaisesRegex(ConfigError, "skills.*unsupported"):
                self.compile()

    def test_bundled_presets_distinguish_usable_and_unfilled(self):
        presets = Path(__file__).absolute().parents[1] / "presets"
        inherited = compile_plan(presets / "inherit.json")
        self.assertEqual(inherited["role_order"], ["researcher", "reviewer"])
        for route in inherited["routes"].values():
            self.assertEqual(route["mode"], "inherit_profile")
            self.assertEqual(route["reasoning"], {"mode": "inherit"})
        with self.assertRaisesRegex(ConfigError, "provider_ref"):
            compile_plan(presets / "cloudru.example.json")
