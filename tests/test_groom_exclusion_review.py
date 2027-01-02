"""隔离合成材料与固定审核回答：测程序疑点和真实升格门禁，不评模型质量。"""

import json
import sys
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from groom_causality import evidence_questions  # noqa: E402
from tests import test_groom_record as records  # noqa: E402
from tests.groom_fixtures import inline_result, run_py  # noqa: E402


# name, root_cause, original excerpts, needs human evidence review.
# 每份草稿均由现有完整夹具生成，保留 quickly_check、diagnosis 与 verification。
EXCLUSION_CASES = [
    ("confirmed", "已排除硬件故障", ["独立测试已排除硬件故障。"], False),
    ("not_detected", "已排除硬件故障", ["未检出硬件故障。"], True),
    ("no_logged_error", "已排除硬件故障", ["日志未检出相关错误。"], True),
    ("not_observed", "已排除硬件故障", ["未观测到硬件报错。"], True),
    ("withdrawn_without_absence", "已排除硬件故障", ["独立测试已排除硬件故障。", "复核后撤回上述结论。"], True),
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

# 同一份独立测试结论，后续节选可能否定或撤回它。
EXCLUSION_CASES.extend(
    (name, "已排除硬件故障", ["未检索到硬件报错。", "独立测试已排除硬件故障。", later], expected)
    for name, later, expected in [
        ("cross_excerpt_negative", "复测未能排除硬件故障。", True),
        ("cross_excerpt_withdrawn", "复核后撤回上述结论。", True),
        ("cross_excerpt_other_object", "复测未能排除网络故障。", False),
    ]
)

CAUSAL_CASES = [
    ("arrow_explanation", "GIL 持锁导致调度等待", ["GIL 持锁 → 调度等待。"], False),
    ("reference_identifier", "参照 CASE-OTHER 排查，DRV 引发复位", ["问题原因：DRV → 复位。参考 CASE-OTHER。"], False),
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


class ExclusionGateTest(records._RecordBase):
    def test_fixed_answers_through_candidates_record_and_gate(self):
        # 每个场景用独立的草稿和原文。整批派发和记录，避免逐稿重复启动三个脚本。
        data = yaml.safe_load(self.draft.read_bytes())
        case = data["cases"][0]
        quote = case["verification"]["detail"]
        drafts = {}
        blocked = set()
        for name, claim, excerpts, expected in REVIEW_CASES:
            case["root_cause"] = claim
            drafts[name] = self.draft.with_name(name + ".case.yaml")
            drafts[name].write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
            source = self.draft.with_name(name + ".sources.yaml")
            text = {"evidence_map": {"incident": {"origin": "synthetic.log:1", "claim": "合成现场材料",
                                                   "quote": [*excerpts, quote]}}}
            source.write_text(yaml.safe_dump(text, allow_unicode=True), encoding="utf-8")
            if expected:
                blocked.add(name)

        orders = self.prepare_orders(drafts.values(), "--inline")
        self.assertCountEqual([o["draft"]["draft_key"] for o in orders], [name for name, *_ in REVIEW_CASES])
        for order in orders:
            # 模型统一判断有据，脚本仍须独立核对原文。
            result = inline_result(order, "map:incident", quote)
            result["causal_review"]["coverage"]["source_limits"] = []
            self.write_result(result, order["draft"]["draft_key"] + ".result.json")
        p = self.run_record("--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        rows = json.loads(p.stdout)["drafts"]
        self.assertCountEqual([r["draft"] for r in rows], drafts)
        questions = {}
        for row in rows:
            key = row["draft"]
            with self.subTest(name=key):
                self.assertFalse(row["assessment"]["causal_issues"])
                self.assertFalse(row["assessment"]["quote_issues"])
                reason = "pending-human-review" if key in blocked else None
                self.assertEqual(row["gate"]["blocked_reason"], reason)
                if key in blocked:
                    questions[key] = row["assessment"]["evidence_questions"][0]

        # 分开调用以验证两种退出码，并逐一核对被拦下的文件。
        for keys, code in ((drafts.keys() - blocked, 0), (blocked, 1)):
            paths = [str(drafts[k]) for k in sorted(keys)]
            gate = run_py(self.repo, "scripts/verify_case_draft.py", "--gate", *paths)
            self.assertEqual(gate.returncode, code, gate.stdout + gate.stderr)
            self.assertIn(f"（{len(keys)} 个文件", gate.stdout)
            if code:
                for key in keys:
                    self.assertIn(f"{drafts[key].name}：不能升格。{questions[key]}", gate.stdout)


if __name__ == "__main__":
    unittest.main()
