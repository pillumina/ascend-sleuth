"""工作台读侧视图：改动摘要的位置、可信摘要、指标说明与配对统计的拒判条件。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from rsi_observatory import (  # noqa: E402
    METRIC_GUIDE, RESULT_METRIC_LABELS, comparison_statistics, evaluation_of,
    proposal_change_summary, trust_summary,
)

DIFF = (
    "--- a/skills/diagnose/SKILL.md\n+++ b/skills/diagnose/SKILL.md\n"
    "@@ -10,3 +10,4 @@\n ## 路由提示\n context\n+先问负载类型\n+def helper\n-旧顺序\n"
    "--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@ def run\n-a\n+b\n"
)


def _item(phase, scores, scoring=None):
    return {"phase": phase, "perSample": {"candidate": scores},
            "scoring": scoring or {"id": "s", "version": "1", "scale": "binary_0_1",
                                   "direction": "higher_is_better"}}


def _snap(digests):
    return {"dataset": {"digests": digests}}


class WorkbenchViewsTest(unittest.TestCase):
    def test_change_summary_names_locations_and_separates_expected_from_evaluated(self):
        evaluation = {"decision": "accept", "paired": {"b": 4, "c": 0, "n": 12}}
        result = proposal_change_summary(
            {"summary": "补追问", "expected": "case_hit 提升", "evidence": ["trace t1 step 2"],
             "artifact": {"diff": DIFF}}, evaluation)
        assert result["headline"] == "改动 skills/diagnose/SKILL.md、x.py，2 处：新增 3 行，删除 2 行"
        first, second = result["locations"]
        assert first["section"] == "## 路由提示" and first["line"] == 10
        assert first["added"] == 2 and first["removed"] == 1
        assert second["section"] == "def run" and second["file"] == "x.py"
        assert result["expected"] == "case_hit 提升"
        assert result["evaluation"] is evaluation
        assert result["why"] == ["trace t1 step 2"]

    def test_change_summary_without_evaluation_does_not_claim_result(self):
        result = proposal_change_summary({"expected": "更快", "artifact": {"diff": DIFF}})
        assert result["evaluation"] is None

    def test_evaluation_only_from_recorded_decision(self):
        assert evaluation_of({"phase": "search"}) is None
        assert evaluation_of({}) is None
        recorded = evaluation_of({"conclusion": {"decision": "reject", "b": 1, "c": 3, "n": 9,
                                                 "reason": "c 大"}})
        assert recorded["decision"] == "reject" and recorded["reason"] == "c 大"

    def test_trust_summary_marks_missing_without_filling(self):
        trust = trust_summary({"phase": "search", "dataset": {
            "roles": {"train": ["s1", "s2"]}, "sample_digests": {"s1": "d1"}},
            "algorithm": {"id": "gepa", "version": "v2"}})
        states = {item["key"]: item["state"] for item in trust["items"]}
        assert states["samples"] == "partial"
        assert states["knowledge"] == "missing" and states["model"] == "missing"
        assert states["algorithm"] == "recorded"
        assert states["conclusion"] == "na"
        assert trust["level"] == "low"
        assert any("搜索记录" in warning for warning in trust["warnings"])

    def test_trust_summary_reads_recorded_validation_sample_digests(self):
        trust = trust_summary({
            "phase": "validation",
            "experiment": {
                "samples": ["s1", "s2"],
                "validation": {"sample_digests": {"s1": "d1", "s2": "d2"}},
                "eval_profile_id": "subagent_judge",
                "scoring": {"id": "s", "version": "1", "scale": "binary_0_1",
                            "direction": "higher_is_better"},
                "model": "m1",
            },
        })
        states = {item["key"]: item["state"] for item in trust["items"]}
        assert states["samples"] == "recorded"

    def test_every_compared_metric_has_a_guide_entry(self):
        for metric_id in RESULT_METRIC_LABELS:
            entry = METRIC_GUIDE[metric_id]
            assert all(entry[key] for key in ("what", "how", "why", "effect"))

    def test_statistics_refuse_search_records_and_mismatched_samples(self):
        digests = {"a": "1", "b": "2"}
        result = comparison_statistics(
            [_item("search", {"a": 0, "b": 1}), _item("validation", {"a": 1, "b": 1})],
            [_snap(digests), _snap(digests)], [])
        assert result["available"] is False
        assert any("搜索内评分" in reason for reason in result["reasons"])
        result = comparison_statistics(
            [_item("validation", {"a": 0, "b": 1}), _item("validation", {"a": 1})],
            [_snap(digests), _snap(digests)], [])
        assert any("样本集合不同" in reason for reason in result["reasons"])
        result = comparison_statistics(
            [_item("validation", {"a": 0, "b": 1}), _item("validation", {"a": 1, "b": 1})],
            [_snap(digests), _snap({"a": "1", "b": "changed"})], [])
        assert any("内容版本" in reason for reason in result["reasons"])

    def test_statistics_paired_binary_with_small_sample_warning(self):
        ids = [f"s{i}" for i in range(6)]
        digests = {key: "d" for key in ids}
        a = {key: 0 for key in ids}
        b = {key: (1 if index < 4 else 0) for index, key in enumerate(ids)}
        result = comparison_statistics([_item("validation", a), _item("validation", b)],
                                       [_snap(digests), _snap(digests)], [])
        assert result["available"] is True and result["n"] == 6
        assert result["binary"]["wins"] == 4 and result["binary"]["losses"] == 0
        assert 0 < result["binary"]["oneSidedP"] < 0.1
        assert result["warnings"]
        assert result["significance"]["state"] == "not_significant"
        assert result["significance"]["pValue"] == 0.125

    def test_significance_uses_two_sided_exact_test_not_one_sided_threshold(self):
        ids = [f"s{i}" for i in range(8)]
        digests = {key: "d" for key in ids}
        a, b = {key: 0 for key in ids}, {key: 1 for key in ids}
        result = comparison_statistics([_item("validation", a), _item("validation", b)], [_snap(digests), _snap(digests)], [])
        assert result["significance"]["state"] == "significant"
        assert result["significance"]["favored"] == "B"
        assert result["significance"]["pValue"] == 2 / 256
        result = comparison_statistics([_item("validation", b), _item("validation", a)], [_snap(digests), _snap(digests)], [])
        assert result["significance"]["favored"] == "A"
        identical = comparison_statistics([_item("validation", a), _item("validation", a)], [_snap(digests), _snap(digests)], [])
        assert identical["significance"]["pValue"] == 1
        assert identical["significance"]["state"] == "not_significant"

    def test_trust_summary_keeps_zero_seed(self):
        trust = trust_summary({"phase": "search", "random_seed": 0})
        seed = next(item for item in trust["items"] if item["key"] == "seed")
        assert seed["value"] == "0" and seed["state"] == "recorded"


if __name__ == "__main__":
    unittest.main()
