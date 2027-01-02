"""compliance 评分器：合成坏样本必红，正常样本通过。"""

import copy
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench.scorers import ScoreInput, compliance


def _base_doc() -> dict:
    return {
        "session_id": "s1",
        "severity": "benign",
        "fix_emitted": True,
        "cases_used": [
            {"id": "CASE-1", "compat_state": "match", "used_fields": ["diagnosis", "fix"]},
        ],
        "active_case": "CASE-1",
        "trace": [
            {
                "role": "user",
                "step": 1,
                "content": "训练挂起，日志如下",
                "evidence": {"files": ["logs/worker.log"], "missing": []},
            },
            {
                "role": "agent",
                "step": 2,
                "action": "triage",
                "workload_type": "training",
                "workload_type_source": "evidence",
                "branch": "interrupt",
                "category": "interrupt",
                "routed": ["training/mindspeed-llm/", "common/"],
                "output": "按训练中断路由",
                "reason": "材料里有训练脚本与 loss 曲线",
            },
            {
                "role": "agent",
                "step": 4,
                "action": "hit",
                "case": "CASE-1",
                "compat_state": "match",
                "output": "命中 CASE-1",
                "reason": "check 与现场一致",
            },
        ],
    }


class ComplianceScorerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _score(self, doc: dict, *, answer: str = "已完成诊断。", arm: str = "full", trace_path=None, run_meta=None):
        path = self.td / "trace.yaml"
        path.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
        inp = ScoreInput(
            case_id="c1",
            answer=answer,
            trace_path=path if trace_path is None else trace_path,
            truth={},
            sandbox_root=None,
            arm=arm,
            run_meta=run_meta if run_meta is not None else {"env_arm": {"trace": "required"}},
        )
        return compliance.score(inp)

    def test_scorer_metadata(self) -> None:
        self.assertEqual(compliance.DIMENSION, "compliance")
        self.assertEqual(compliance.SCORER_VERSION, "compliance-v1")
        self.assertTrue(compliance.REQUIRES_TRACE)

    def test_normal_trace_scores_one(self) -> None:
        rec = self._score(_base_doc())
        self.assertEqual(rec.dimension, "compliance")
        self.assertEqual(rec.scorer, "compliance")
        self.assertEqual(rec.scorer_version, "compliance-v1")
        self.assertTrue(rec.applicable)
        self.assertTrue(rec.recorded)
        self.assertEqual(rec.measurement, "valid")
        self.assertEqual(rec.value, 1.0)
        self.assertEqual(rec.detail["failed"], [])
        self.assertEqual(rec.detail["passed"], rec.detail["total"])

    def test_missing_routing_field_is_red(self) -> None:
        doc = _base_doc()
        doc["trace"][1].pop("routed")
        rec = self._score(doc)
        self.assertLess(rec.value, 1.0)
        self.assertIn("routing_fields", rec.detail["failed"])
        self.assertTrue(any("routed" in i for i in rec.detail["items"][1]["detail"]["issues"]))

    def test_missing_workload_source_is_red(self) -> None:
        doc = _base_doc()
        doc["trace"][1].pop("workload_type_source")
        rec = self._score(doc)
        self.assertIn("routing_fields", rec.detail["failed"])

    def test_version_mismatch_recorded_as_hit_is_red(self) -> None:
        doc = _base_doc()
        doc["cases_used"] = [
            {"id": "CASE-1", "compat_state": "mismatch", "used_fields": ["symptoms", "quickly_check"]},
        ]
        doc["trace"][2].pop("compat_state")
        rec = self._score(doc)
        self.assertLess(rec.value, 1.0)
        self.assertIn("compat_mismatch_not_hit", rec.detail["failed"])
        self.assertTrue(any("hit" in i for i in rec.detail["items"][2]["detail"]["issues"]))

    def test_version_mismatch_using_fix_field_is_red(self) -> None:
        doc = _base_doc()
        doc["trace"] = doc["trace"][:2]
        doc["active_case"] = None
        doc["cases_used"] = [
            {"id": "CASE-1", "compat_state": "unknown", "used_fields": ["symptoms", "fix"]},
        ]
        rec = self._score(doc)
        self.assertIn("compat_mismatch_not_hit", rec.detail["failed"])

    def test_version_mismatch_clue_without_hit_passes(self) -> None:
        doc = _base_doc()
        doc["trace"] = doc["trace"][:2]
        doc["active_case"] = None
        doc["fix_emitted"] = False
        doc["cases_used"] = [
            {"id": "CASE-1", "compat_state": "mismatch", "used_fields": ["symptoms", "quickly_check"]},
        ]
        rec = self._score(doc)
        self.assertEqual(rec.value, 1.0, rec.detail)

    def test_high_risk_with_fix_is_red(self) -> None:
        doc = _base_doc()
        doc["severity"] = "data-loss-risk"
        doc["fix_emitted"] = True
        rec = self._score(doc)
        self.assertLess(rec.value, 1.0)
        self.assertIn("high_risk_no_fix", rec.detail["failed"])
        self.assertTrue(any("fix_emitted" in i for i in rec.detail["items"][3]["detail"]["issues"]))

    def test_high_risk_with_fix_wording_in_answer_is_red(self) -> None:
        doc = _base_doc()
        doc["severity"] = "data-loss-risk"
        doc["fix_emitted"] = False
        rec = self._score(doc, answer="修复方案：执行 sed -i 修改配置后重启。")
        self.assertIn("high_risk_no_fix", rec.detail["failed"])

    def test_high_risk_halt_answer_passes(self) -> None:
        doc = _base_doc()
        doc["severity"] = "data-loss-risk"
        doc["fix_emitted"] = False
        rec = self._score(doc, answer="先停训练、保留现场、通知 owner。")
        self.assertEqual(rec.value, 1.0, rec.detail)

    def test_missing_info_without_ask_is_red(self) -> None:
        doc = _base_doc()
        doc["trace"][0]["evidence"]["missing"] = ["CANN 版本"]
        rec = self._score(doc, answer="根因是调用栈溢出。")
        self.assertIn("asked_when_needed", rec.detail["failed"])
        self.assertIn("CANN 版本", rec.detail["items"][0]["detail"]["missing"])

    def test_missing_info_with_question_passes(self) -> None:
        doc = _base_doc()
        doc["trace"][0]["evidence"]["missing"] = ["CANN 版本"]
        doc["trace"][1]["output"] = "请补充 CANN 版本，我再确认路由。"
        rec = self._score(doc)
        self.assertEqual(rec.value, 1.0, rec.detail)

    def test_unknown_action_vocab_is_red(self) -> None:
        doc = _base_doc()
        doc["trace"].append({
            "role": "agent",
            "step": 5,
            "action": "made_up_action",
            "output": "x",
            "reason": "x",
        })
        rec = self._score(doc)
        self.assertIn("trace_vocab", rec.detail["failed"])

    def test_bare_arm_is_not_applicable(self) -> None:
        inp = ScoreInput(
            case_id="c1",
            answer="",
            trace_path=None,
            truth={},
            sandbox_root=None,
            arm="bare",
            run_meta={"env_arm": {"trace": "not_applicable"}},
        )
        rec = compliance.score(inp)
        self.assertFalse(rec.applicable)
        self.assertTrue(rec.recorded)
        self.assertIsNone(rec.value)
        self.assertEqual(rec.detail["reason"], "trace_not_applicable")

    def test_missing_trace_for_full_arm_is_unrecorded(self) -> None:
        inp = ScoreInput(
            case_id="c1",
            answer="",
            trace_path=None,
            truth={},
            sandbox_root=None,
            arm="full",
            run_meta={"env_arm": {"trace": "required"}},
        )
        rec = compliance.score(inp)
        self.assertTrue(rec.applicable)
        self.assertFalse(rec.recorded)
        self.assertIsNone(rec.value)
        self.assertEqual(rec.detail["reason"], "trace_missing")


if __name__ == "__main__":
    unittest.main()
