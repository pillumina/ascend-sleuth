"""因果审核逐项独立于判重，对照两处原文，不能仅凭总评通过。"""

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from groom_causality import LINKS, review_issues, source_texts  # noqa: E402
from groom_common import json_case  # noqa: E402
from groom_record import _matches_case, aggregate, apply_evidence_guard, validate_primary  # noqa: E402
from tests.groom_fixtures import causal_review  # noqa: E402


class CausalReviewTest(unittest.TestCase):
    def setUp(self):
        self.case = {
            "root_cause": "交换机端口掉线", "fix": "恢复链路",
            "diagnosis": [{"check": "核对故障端口与链路中断时间"}],
            "verification": {"detail": "恢复链路后通信恢复"},
        }
        self.review = causal_review({"draft": self.case})
        self.review["case_quote"] = "故障端口与链路中断时间"
        self.review["source_quote"] = "同一端口掉线"
        self.texts = {"incident.md": "超时前观测到同一端口掉线"}

    def test_every_link_required_even_when_summary_claims_success(self):
        self.assertFalse(review_issues(self.review, self.case, self.texts))
        for key in LINKS:
            for item in (None, {}, {"verdict": "supported", "reason": "  "},
                         {"verdict": "contradicted", "reason": "另一个端口"},
                         {"verdict": "insufficient", "reason": "没有中间观测"},
                         {"verdict": "maybe", "reason": "疑似"}):
                with self.subTest(key=key, item=item):
                    review = {**self.review, "verdict": "supported", key: item}
                    self.assertTrue(review_issues(review, self.case, self.texts))

    def test_quotes_cannot_switch_sources_or_claim_missing_observations(self):
        for field, quote in (("case_quote", "同一端口掉线"), ("case_quote", "交换机端口掉线"),
                             ("source_quote", "恢复链路后通信恢复"), ("source_quote", ""),
                             ("case_quote", True)):
            with self.subTest(field=field, quote=quote):
                review = {**self.review, field: quote}
                self.assertTrue(review_issues(review, self.case, self.texts))

    def test_commands_and_recovery_steps_are_not_observation_quotes(self):
        for key in ("command_template", "rollback", "fix_on_mismatch"):
            self.case["diagnosis"] = [{key: "df -h"}]
            review = {**self.review, "case_quote": "df -h"}
            self.assertTrue(review_issues(review, self.case, self.texts))

    def test_case_comparison_rejects_extra_evidence_and_missing_steps(self):
        payload = {**self.case, "file": "test.yaml"}
        self.assertTrue(_matches_case(payload, self.case, {"file"}))
        self.assertFalse(_matches_case({**payload, "evidence": "凭空新增"}, self.case, {"file"}))
        self.assertFalse(_matches_case({**payload, "diagnosis": []}, self.case, {"file"}))

    def test_directory_sources_keep_both_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            texts = {"sources.yaml": "detail: 同一端口掉线", "postmortem.md": "复盘"}
            for name, content in texts.items():
                (root / name).write_text(content, encoding="utf-8")
            self.assertEqual(source_texts(root / "case.yaml"), texts)
            self.assertFalse(review_issues(self.review, self.case, texts))

    def test_no_candidates_preserves_causal_review_but_needs_human(self):
        order = {"candidates": []}
        result = {"comparisons": [], "causal_review": self.review}
        self.assertEqual(validate_primary(order, result), [])
        assessment = aggregate(order, result, [], {"authoritative": True})
        self.assertEqual(assessment["proposed_novelty"], "ambiguous")
        self.assertTrue(assessment["review_required"])
        self.assertTrue(validate_primary({"candidates": [{"id": "A"}]}, result))

    def test_yaml_dates_survive_full_work_order(self):
        self.assertEqual(json_case({"history": [date(2026, 1, 1)]}), {"history": ["2026-01-01"]})

    def test_identical_cause_mechanism_and_fix_need_review_for_new_pattern(self):
        c = {"_classification": "new_pattern",
             "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}}
        apply_evidence_guard([c])
        self.assertEqual(c["_classification"], "ambiguous")
