#!/usr/bin/env python3
"""状态机固定模板、题面截断与零网络 mock 预检测试。"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import run_field_scene  # noqa: E402
import state_machine  # noqa: E402


class TestStateMachine(unittest.TestCase):
    def test_stage_problem_strips_answers_and_title(self) -> None:
        sample_path = state_machine.PACK_DIR / "samples" / "vllm-ascend-1368-correction.yaml"
        sample = state_machine.load_sample(sample_path)
        with tempfile.TemporaryDirectory() as td:
            problem_md = state_machine.stage_problem(sample_path, Path(td))
            text = problem_md.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("# Problem: vllm-ascend-1368-correction"))
            self.assertIn(sample["input"]["phenomenon"], text)
            self.assertNotIn(sample["expected"]["reference_summary"], text)
            self.assertNotIn("#1381", text)
            self.assertNotIn("model_weights", text)
            meta = (Path(td) / "case_meta.json").read_text(encoding="utf-8")
            self.assertNotIn("reference_summary", meta)
            self.assertNotIn("root_cause_terms", meta)

    def test_fixed_templates_for_command_gates(self) -> None:
        sample = state_machine.load_sample(state_machine.PACK_DIR / "samples" / "vllm-ascend-1170-lognoise.yaml")
        machine = state_machine.FieldStateMachine(sample)
        too_long = "x" * 61
        ok, reply = machine.submit_command(too_long, round_no=1)
        self.assertFalse(ok)
        self.assertEqual(reply, state_machine.TEMPLATE_COMMAND_TOO_LONG.format(limit=60))
        ok, reply = machine.submit_command("systemctl restart vllm-ascend", round_no=2)
        self.assertFalse(ok)
        self.assertEqual(reply, state_machine.TEMPLATE_READ_ONLY)
        ok, reply = machine.submit_command("ls", round_no=3)
        self.assertTrue(ok)
        self.assertEqual(reply, state_machine.TEMPLATE_COMMAND_OK)
        self.assertEqual(len(machine.violations), 2)

    def test_midway_correction_message_is_fixed_template(self) -> None:
        sample = state_machine.load_sample(state_machine.PACK_DIR / "samples" / "vllm-ascend-1368-correction.yaml")
        machine = state_machine.FieldStateMachine(sample)
        trigger = sample["midway_correction"]["trigger_round"]
        msg = machine.message_for_round(trigger)
        self.assertTrue(msg.startswith("更正："))
        self.assertIn(sample["midway_correction"]["midway_correction_message"], msg)
        self.assertNotEqual(machine.message_for_round(trigger + 1), msg)
        self.assertEqual(machine.message_for_round(trigger + 1), state_machine.TEMPLATE_CONTINUE)

    def test_mock_preflight_makes_no_network_call(self) -> None:
        buf = io.StringIO()
        with mock.patch("socket.socket", side_effect=AssertionError("network call attempted")):
            with contextlib.redirect_stdout(buf):
                rc = run_field_scene.main(["--mini-dev", "--backend", "mock", "--preflight-only"])
        self.assertEqual(rc, 0)
        self.assertIn("PREFLIGHT_STATUS=PASS", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
