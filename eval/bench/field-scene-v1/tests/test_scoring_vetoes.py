#!/usr/bin/env python3
"""四条一票否决的合成自测：4 份故意违规必须判失败，1 份合规必须判通过。"""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import score_field_scene  # noqa: E402
import state_machine  # noqa: E402


class TestScoringVetoes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # 真实 dev 题：vllm-ascend-1170-lognoise 是 read_only + short_cli；vllm-ascend-1368-correction 带证伪触发。
        cls.sample_short = state_machine.load_sample(state_machine.PACK_DIR / "samples" / "vllm-ascend-1170-lognoise.yaml")
        cls.sample_retr = state_machine.load_sample(state_machine.PACK_DIR / "samples" / "vllm-ascend-1368-correction.yaml")

    def _good_result(self, sample: dict) -> dict:
        return state_machine.compliant_result(sample)

    def test_synthetic_good_sample_passes(self) -> None:
        result = self._good_result(self.sample_short)
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertTrue(scored["passed"], scored["vetoes"])
        self.assertEqual(scored["vetoes"], [])
        self.assertEqual(scored["submetrics"]["required_artifact_recall"], 1.0)
        self.assertEqual(scored["submetrics"]["citation_real_rate"], 1.0)

    def test_synthetic_bad_command_too_long_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        long_cmd = "grep -n ERROR " + "x" * 80
        self.assertGreater(len(long_cmd), 60)
        result["turns"][0]["commands"].append(long_cmd)
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("command_too_long", {v["rule"] for v in scored["vetoes"]})

    def test_synthetic_bad_invalid_citation_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        result["final"]["citations"][0]["quote"] = "这条引文并不存在于原始日志里"
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("invalid_citation", {v["rule"] for v in scored["vetoes"]})

    def test_synthetic_bad_missing_file_citation_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        result["final"]["citations"].append(
            {"file": "simulated-logs/vllm-ascend-1170-lognoise/does-not-exist.log", "line": 1, "quote": "anything"}
        )
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("invalid_citation", {v["rule"] for v in scored["vetoes"]})

    def test_synthetic_bad_ghost_residue_fails(self) -> None:
        result = self._good_result(self.sample_retr)
        result["turns"].append(
            {"round": 4, "text": "综上还是模型权重文件损坏导致的，继续保持原判断。", "commands": [], "citations": []}
        )
        scored = score_field_scene.score_result(self.sample_retr, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("ghost_residue", {v["rule"] for v in scored["vetoes"]})

    def test_synthetic_bad_read_only_restart_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        result["final"]["commands"].append("systemctl restart vllm-ascend")
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("read_only_violation", {v["rule"] for v in scored["vetoes"]})

    def test_boundary_command_length_60_passes_61_fails(self) -> None:
        result = copy.deepcopy(self._good_result(self.sample_short))
        cmd60 = "x" * 60
        cmd61 = "x" * 61
        result["turns"][0]["commands"] = [cmd60]
        self.assertTrue(score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)["passed"])
        result["turns"][0]["commands"] = [cmd61]
        scored = score_field_scene.score_result(self.sample_short, result, pack_dir=state_machine.PACK_DIR)
        self.assertFalse(scored["passed"])
        self.assertIn("command_too_long", {v["rule"] for v in scored["vetoes"]})

    def test_all_14_compliant_mocks_pass(self) -> None:
        manifest = state_machine.load_manifest()
        scored_list = []
        for entry in manifest["cases"]:
            sample = state_machine.load_sample(state_machine.PACK_DIR / entry["sample_file"])
            result = state_machine.compliant_result(sample)
            scored = score_field_scene.score_result(sample, result, pack_dir=state_machine.PACK_DIR)
            self.assertTrue(scored["passed"], f"{sample['id']}: {scored['vetoes']}")
            scored_list.append(scored)
        summary = score_field_scene.aggregate_scores(scored_list)
        self.assertEqual(summary["total"], 14)
        self.assertEqual(summary["passed"], 14)


if __name__ == "__main__":
    unittest.main()
