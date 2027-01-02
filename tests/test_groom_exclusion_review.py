"""隔离合成材料与固定审核回答：测程序疑点和真实升格门禁，不评模型质量。"""

import copy
import shutil
import sys
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from groom_causality import evidence_questions  # noqa: E402
from tests import test_groom_record as records  # noqa: E402
from tests.groom_fixtures import causal_review, run_py  # noqa: E402


# name, root_cause, original excerpts, needs human evidence review.
# 每份草稿均由现有完整夹具生成，保留 quickly_check、diagnosis 与 verification。
EXCLUSION_CASES = [
    ("confirmed", "已排除硬件故障", ["独立测试已排除硬件故障。"], False),
    ("unrelated_search", "已排除硬件故障", ["未检索到网络日志。独立测试已排除硬件故障。"], False),
    ("reverse_order", "已排除硬件故障", ["独立测试已排除硬件故障。未检索到网络日志。"], False),
    ("separate_excerpts", "已排除硬件故障", ["未检索到网络日志。", "独立测试已排除硬件故障。"], False),
    ("semicolon", "已排除硬件故障", ["未检索到网络日志；独立测试已排除硬件故障。"], False),
    ("comma", "已排除硬件故障", ["未检索到网络日志，独立测试已排除硬件故障。"], False),
    ("same_object_alternative", "不是硬件故障", ["未检索到日志。交叉验证已排除硬件故障。"], False),
    ("different_object", "已排除硬件故障", ["未检索到日志。独立测试已排除网络故障。"], True),
    ("narrower_object", "已排除硬件故障", ["未检索到日志。独立测试已排除板卡A硬件故障。"], True),
    ("search_only", "已排除硬件故障", ["未检索到硬件日志。"], True),
    ("no_error", "已排除硬件故障", ["独立测试没有报错。"], True),
    ("no_report", "已排除硬件故障", ["未上报硬件错误。"], True),
    ("no_error_then_claim", "已排除硬件故障", ["独立测试没有报错，因此已排除硬件故障。"], True),
    ("bare_claim", "已排除硬件故障", ["未检索到日志。已排除硬件故障。"], True),
    ("negative_test", "已排除硬件故障", ["未检索到日志。独立测试未能排除硬件故障。"], True),
    ("uncertain_test", "已排除硬件故障", ["未检索到日志。独立测试可能已排除硬件故障。"], True),
    ("uncertain_suffix", "已排除硬件故障", ["未检索到日志。独立测试已排除硬件故障，尚待确认。"], True),
    ("question", "已排除硬件故障", ["未检索到日志。独立测试已排除硬件故障？"], True),
    ("conditional_test", "已排除硬件故障", ["未检索到日志。若独立测试已排除硬件故障则检查网络。"], True),
    ("limited_test", "已排除硬件故障", ["未检索到日志。仅在空载时独立测试已排除硬件故障。"], True),
    ("search_as_test", "已排除硬件故障", ["独立测试未检索到日志，说明已排除硬件故障。"], True),
    ("separate_method", "已排除硬件故障", ["未检索到日志。独立测试。", "已排除硬件故障。"], True),
    ("one_of_two", "已排除硬件故障；已排除网络故障", ["未检索到日志。独立测试已排除硬件故障。"], True),
    ("both_confirmed", "已排除硬件故障；已排除网络故障", ["未检索到日志。独立测试已排除硬件故障。交叉验证已排除网络故障。"], False),
    ("draft_uncertain", "不可排除硬件故障", ["未检索到日志。"], False),
    ("draft_limited", "未完全排除硬件故障", ["没有报错。"], False),
    ("draft_no_claim", "仍需核实硬件状态", ["没有报错。"], False),
    ("draft_postfix", "已排除硬件故障尚待确认", ["未检索到日志。"], False),
    ("test_did_not_exclude", "已排除硬件故障", ["未检索到日志。独立测试没有排除硬件故障。"], True),
    ("unconfirmed_without_search", "已排除硬件故障", ["独立测试未能排除硬件故障。"], True),
    ("conditional_without_search", "已排除硬件故障", ["若独立测试已排除硬件故障则检查网络。"], True),
    ("denied_confirmation", "已排除硬件故障", ["未检索到日志。独立测试并未证实已排除硬件故障。"], True),
    ("withdrawn_confirmation", "已排除硬件故障", ["未检索到日志。独立测试已排除硬件故障，但该结论已撤回。"], True),
    ("hearsay_confirmation", "已排除硬件故障", ["未检索到日志。据说独立测试已排除硬件故障。"], True),
    ("uncertain_other_object", "已排除硬件故障", ["独立测试未能排除网络故障。交叉验证已排除硬件故障。"], False),
    ("mixed_draft", "已排除硬件故障；不可排除网络故障", ["未检索到日志。"], True),
    ("mixed_source", "已排除硬件故障", ["独立测试没有排除硬件故障，交叉验证已排除网络故障。"], True),
    ("mixed_draft_comma", "已排除硬件故障，但不能排除网络故障", ["未检索到硬件报错。"], True),
    ("uncertain_other_clause", "网络拥塞仍有可能，已排除硬件故障", ["未检索到硬件报错。"], True),
    ("absence_as_antecedent", "未检索到日志故排除硬件故障", ["未检索到硬件报错。"], True),
    ("environment_scope", "已排除硬件故障", ["未检索到日志。测试环境已排除硬件故障，生产环境没有验证。"], True),
    ("later_withdrawal", "已排除硬件故障", ["未检索到日志。独立测试已排除硬件故障。后续确认上述结论已撤回。"], True),
]

CAUSAL_CASES = [
    ("single_coincidence", "UCNA 导致复位", ["UCNA 同期出现，UCE-SRAR 导致复位。"], True),
    ("mixed_coincidence", "UCNA 和 UCE-SRAR 导致复位", ["UCNA 同期出现，UCE-SRAR 导致复位。"], True),
    ("direct_cause", "UCE-SRAR 导致复位", ["UCNA 同期出现，UCE-SRAR 导致复位。"], False),
    ("uncertain_source_cause", "UCNA 导致复位", ["UCNA 可能导致复位。"], True),
    ("negative_source_cause", "UCNA 导致复位", ["UCNA 不能导致复位。"], True),
    ("uncertain_draft_cause", "UCNA 可能导致复位", ["UCNA 同期出现，UCE-SRAR 导致复位。"], False),
]

REVIEW_CASES = EXCLUSION_CASES + CAUSAL_CASES


class ExclusionQuestionsTest(unittest.TestCase):
    def test_matrix(self):
        for name, claim, excerpts, expected in REVIEW_CASES:
            with self.subTest(name=name):
                questions = evidence_questions({"root_cause": claim}, {"incident.md": excerpts})
                self.assertEqual(bool(questions), expected, questions)

    def test_cross_excerpt_conflicts(self):
        for name, later, expected in [
            ("cross_excerpt_negative", "复测未能排除硬件故障。", True),
            ("cross_excerpt_withdrawn", "复核后撤回上述结论。", True),
            ("cross_excerpt_other_object", "复测未能排除网络故障。", False),
        ]:
            with self.subTest(name=name):
                source = {"incident.md": ["未检索到硬件报错。", "独立测试已排除硬件故障。", later]}
                self.assertEqual(bool(evidence_questions({"root_cause": "已排除硬件故障"}, source)), expected)
        with self.subTest(name="withdrawn_without_absence"):
            source = {"incident.md": ["独立测试已排除硬件故障。", "复核后撤回上述结论。"]}
            self.assertTrue(evidence_questions({"root_cause": "已排除硬件故障"}, source))

    def test_no_causal_word_is_not_itself_a_gap(self):
        for name, claim, original in [
            ("arrow_explanation", "GIL 持锁导致调度等待", "GIL 持锁 → 调度等待。"),
            ("reference_identifier", "参照 CASE-OTHER 排查，DRV 引发复位", "问题原因：DRV → 复位。参考 CASE-OTHER。"),
        ]:
            with self.subTest(name=name):
                self.assertFalse(evidence_questions({"root_cause": claim}, {"incident.md": [original]}))

    def test_absence_verbs(self):
        for original in ("未检出硬件故障。", "日志未检出相关错误。", "未观测到硬件报错。"):
            with self.subTest(original=original):
                self.assertTrue(evidence_questions({"root_cause": "已排除硬件故障"}, {"incident.md": [original]}))


class ExclusionGateTest(records._RecordBase):
    prepare_repo = records.RecordTest.prepare_repo
    prepare = records.RecordTest.prepare
    record = records.RecordTest.record

    def test_fixed_answers_through_candidates_record_and_gate(self):
        rel = Path("skills/knowledge-groom/references/subagent-prompts.md")
        (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path(__file__).resolve().parents[1] / rel, self.repo / rel)
        original = yaml.safe_load(self.draft.read_text(encoding="utf-8"))
        source = self.draft.with_name(self.draft.name.removesuffix(".case.yaml") + ".sources.yaml")
        for name, claim, excerpts, expected in REVIEW_CASES:
            with self.subTest(name=name):
                data = copy.deepcopy(original)
                case = data["cases"][0]
                case["root_cause"] = claim
                self.draft.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
                quote = case["verification"]["detail"]
                text = {"evidence_map": {"incident": {"origin": "synthetic.log:1", "claim": "合成现场材料",
                                                       "quote": [*excerpts, quote]}}}
                source.write_text(yaml.safe_dump(text, allow_unicode=True), encoding="utf-8")
                order = self.prepare("--inline")
                # 固定回答故意把所有主张判 supported：程序仍须独立发现证据疑点。
                result = self.result()
                for item in result["comparisons"]:
                    item["evidence"].pop("fix")
                result["causal_review"] = causal_review(order, "map:incident", quote)
                result["causal_review"]["coverage"]["source_limits"] = []
                saved = self.record(result)
                self.assertFalse(saved["assessment"]["causal_issues"])
                self.assertFalse(saved["assessment"]["quote_issues"])
                actual = saved["promotion_gate"]["blocked_reason"]
                self.assertEqual(actual, "pending-human-review" if expected else None)
                gate = run_py(self.repo, *self.gate)
                self.assertEqual(gate.returncode, 1 if expected else 0, gate.stdout + gate.stderr)


if __name__ == "__main__":
    unittest.main()
