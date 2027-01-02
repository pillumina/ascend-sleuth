"""逐段追查草稿与来源，单独记录缺口和修复效果。"""

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from groom_causality import claim_issues, evidence_questions, numbered_sources, resolve_evidence  # noqa: E402
from groom_causality import expand_review_refs, review_issues, source_hashes, source_questions, source_texts  # noqa: E402
from groom_common import json_case  # noqa: E402
from groom_record import _matches_case, aggregate, apply_evidence_guard, validate_primary  # noqa: E402
from tests.groom_fixtures import causal_review, git  # noqa: E402


class EvidenceQuestionsTest(unittest.TestCase):
    def test_adjacent_observation_and_unrecoverable_error(self):
        source = {"report.md": ["UCE-SRAR 与 UCE-UCNA 在日志里频繁上报，时间与重启一致",
                                "读取时上报硬件不可恢复错误 UCE-SRAR，导致系统复位"]}
        for sep in ("；", "，", "\n"):
            root = "频繁上报 UCE-SRAR 与 UCE-UCNA" + sep + "不可纠正内存错误导致系统复位"
            self.assertIn("UCE-UCNA", evidence_questions({"root_cause": root}, source)[0])
            result = root.replace("系统", "NPU")
            self.assertIn("UCE-UCNA", evidence_questions({"root_cause": result}, source)[0])
        for root in ("UCE-UCNA 仅同期出现；UCE-SRAR 导致复位",
                     "频繁上报 UCE-SRAR 与 UCE-UCNA；UCE-SRAR 导致复位",
                     "UCE-UCNA 和 UCE-SRAR 不能导致复位",
                     "无法证明 UCE-UCNA 和 UCE-SRAR 导致复位",
                     "频繁上报 UCE-SRAR 与 UCE-UCNA。其他问题导致复位"):
            self.assertFalse(evidence_questions({"root_cause": root}, source), root)

    def test_heading_applies_only_to_its_own_explanation(self):
        root = "芯片没有被拉起来，所以 hpm 包中会对芯片做一个 reset 的动作"
        source = {"report.md": ["原文问题根因：芯片没有被拉起来，hpm包中会对芯片做一个reset的动作"]}
        self.assertFalse(evidence_questions({"root_cause": root}, source))
        self.assertFalse(evidence_questions({"root_cause": "安装固件时，" + root}, source))
        extra = "安装固件时，芯片没有被拉起来，hpm包中会对芯片做一个reset的动作，所以报 None"
        question = evidence_questions({"root_cause": extra}, source)[0]
        self.assertNotIn("未找到直接因果表述", question)
        self.assertIn("因果方向", question)
        self.assertIn("追加的结果", question)
        other = {"report.md": [*source["report.md"], "版本号不兼容导致另一台机器启动失败"]}
        for word in ("所以", "因此", "导致", "引发"):
            case = {"root_cause": extra.replace("所以", word)}
            self.assertIn("追加的结果", str(evidence_questions(case, other)))
        reverse = {"root_cause": "hpm包中会对芯片做一个reset的动作，因此芯片没有被拉起来"}
        self.assertIn("方向", str(evidence_questions(reverse, other)))
        other["report.md"].append(extra)
        self.assertFalse(evidence_questions({"root_cause": extra}, other))
        for unrelated in ("供电不足，所以驱动退出", "hpm包中会对芯片做一个reset的动作，所以芯片没有被拉起来"):
            self.assertIn("时序", evidence_questions({"root_cause": unrelated}, source)[0])
        source["report.md"].extend(["原文原因分析：下电、更新固件至 100%、上电", "原文解决措施：升级管理固件"])
        self.assertIn("下电", evidence_questions({"root_cause": root, "fix": "下电，升级管理固件，上电"}, source)[0])
        self.assertFalse(evidence_questions({"root_cause": root, "fix": "升级管理固件"}, source))
        source = {"report.md": ["问题根因：UCNA 和 UCE 同时出现，系统复位"]}
        case = {"root_cause": "UCNA 和 UCE 同时出现，所以系统复位"}
        self.assertIn("时序", evidence_questions(case, source)[0])
        case["root_cause"] = "UCNA 和 UCE 同时出现，因此系统复位"
        self.assertIn("时序", evidence_questions(case, source)[0])

    def test_multiline_procedure_stops_at_next_heading(self):
        source = {"report.md": ["检查 SMART 计数：\n- Reported_Uncorrectable_Error\n- Offline_Uncorrectable\n"
                                "原因分析：\n重启无效\n解决方案：\n恢复链路\n备注：重启失败"]}
        questions = evidence_questions({"fix": "重启"}, source)
        self.assertIn("Offline_Uncorrectable", str(questions))
        self.assertIn("重启", str(questions))
        source["report.md"] = ["原因分析：\n重启无效\n解决方案：\n恢复链路\n重启"]
        self.assertFalse(evidence_questions({"fix": "重启"}, source))
        source["report.md"] = ["检查 SMART 计数：\n\n日志：\nlog_entry\nother_name"]
        self.assertFalse(evidence_questions({}, source))
        unrelated = {"one": ["原因分析：重启无效"], "two": ["解决措施：升级固件"]}
        self.assertFalse(evidence_questions({"fix": "重启"}, unrelated))

    def test_explicit_counter_list_is_checked_separately_from_branch(self):
        counters = ["Reallocated_Sectors_Count", "Reported_Uncorrectable_Error",
                    "Current_Pending_Sector", "Offline_Uncorrectable"]
        source = {"report.md": ["检查四项 SMART 计数：" + "、".join(counters) + "。有计数换盘，否则换背板"]}
        case = {"fix": "有计数换盘，否则换背板", "diagnosis": [{"check": "SMART 无异常"}]}
        self.assertIn("Offline_Uncorrectable", evidence_questions(case, source)[0])
        case["diagnosis"] = [{"check": name} for name in counters]
        self.assertFalse(evidence_questions(case, source))
        case["diagnosis"].pop()
        case["diagnosis"].append({"command_template": "grep Offline_Uncorrectable"})
        questions = evidence_questions(case, source)
        self.assertIn("Offline_Uncorrectable", questions[0])
        self.assertNotIn("Reported_Uncorrectable_Error", questions[0])
        case["quickly_check"] = {"primary": {"expected": "Offline_Uncorrectable"}}
        self.assertFalse(evidence_questions(case, source))
        self.assertFalse(evidence_questions({}, {"log": ["debug_fallback: try_api", "stack_trace: crash_point"]}))

    def test_negative_search_is_not_an_exclusion(self):
        source = {"report.md": ["日志未搜到 hardware error"]}
        for claim in ("不是硬件故障", "不存在硬件故障", "已排除硬件问题", "非硬件故障", "已排除硬件故障导致无法启动"):
            questions = evidence_questions({"root_cause": claim}, source)
            self.assertIn("独立排除依据", questions[0], claim)
        for claim in ("没有相关记录", "不可排除硬件故障", "不排除硬件故障", "未完全排除硬件故障",
                      "无法据此判断不是硬件故障", "仍需核实"):
            self.assertFalse(evidence_questions({"root_cause": claim}, source), claim)
        self.assertFalse(evidence_questions({"root_cause": "已排除硬件问题"}, {"log": ["独立测试已排除硬件问题"]}))

    def test_only_asserted_causes_are_compared_with_source_clauses(self):
        source = {"report.md": ["UCNA 同期出现，UCE-SRAR 导致读取失败及复位"]}
        case = {"root_cause": "UCE-SRAR 和 UCNA 导致读取失败及复位"}
        self.assertIn("UCNA", evidence_questions(case, source)[0])
        case["root_cause"] = "UCE-SRAR 和 UCNA 导致无法读取"
        self.assertIn("UCNA", evidence_questions(case, source)[0])
        self.assertFalse(evidence_questions(case, {"log": ["UCNA 与 UCE-SRAR 引发复位"]}))
        case["root_cause"] = "UCNA 仅同期出现，UCE-SRAR 导致复位"
        self.assertFalse(evidence_questions(case, source))
        case["root_cause"] = "芯片未拉起，所以 hpm 会 reset"
        self.assertIn("时序", evidence_questions(case, {"log": ["芯片未拉起", "hpm 会 reset"]})[0])
        self.assertFalse(evidence_questions(case, {"log": ["芯片未拉起引发 hpm reset"]}))

    def test_versions_stay_with_the_named_product(self):
        source = {"log": ["Qwen3.8-27B-FP8，Driver 24.1.0.3"]}
        case = {"title": "Qwen3.5 checkpoint", "root_cause": "使用 Qwen3.5"}
        questions = evidence_questions(case, source)
        self.assertEqual(len(questions), 1)
        self.assertIn("Qwen3.5", questions[0])
        self.assertIn("3.8", questions[0])
        for title in ("Qwen3.8", "qwen-3.8", "driver 24.1", "HDK 24.1.2"):
            self.assertFalse(evidence_questions({"title": title}, source), title)
        self.assertTrue(evidence_questions({"title": "driver 24.1.0.4"}, source))

    def test_branch_in_diagnosis_counts_but_command_does_not(self):
        source = {"log": ["若有计数则换盘，否则换背板"]}
        case = {"fix": "若有计数则换盘", "diagnosis": [{"command_template": "echo 否则"}]}
        self.assertIn("分支", evidence_questions(case, source)[0])
        case["diagnosis"][0]["check"] = "有计数换盘，否则换背板"
        self.assertFalse(evidence_questions(case, source))


class CausalReviewTest(unittest.TestCase):
    def setUp(self):
        self.case = {
            "symptoms": ["HCCL timeout"],
            "root_cause": "交换机端口掉线", "fix": "恢复链路",
            "diagnosis": [{"check": "核对故障端口与链路中断时间"}],
            "verification": {"detail": "恢复链路后通信恢复"},
        }
        self.review = causal_review({"draft": self.case}, "incident.md", "同一端口掉线")
        self.review["case_quote"] = "故障端口与链路中断时间"
        self.review["fix_effect"]["quote"] = "链路恢复后通信正常"
        self.texts = {"incident.md": "超时前观测到同一端口掉线，链路恢复后通信正常"}

    def test_evidence_numbers_never_join_excerpts_or_override_bad_input(self):
        sources = {"map:port": ["超时\n掉线", "复测"], "trace:1": ["恢复"]}
        self.assertEqual(numbered_sources(sources)["trace:1"], {4: "恢复"})
        for n in (0, -1, 5, True, "2", [1, 2]):
            item = resolve_evidence({"links": [{"source_ref": n}]}, sources)["links"][0]
            self.assertFalse(item["quote"])
        item = resolve_evidence({"fix_effect": {"source_ref": 1, "quote": "掉线"}}, sources)
        self.assertFalse(item["fix_effect"]["quote"])

    def test_common_checks_accept_domain_specific_claim_fields(self):
        claims = {"observed": "超时", "cause": "端口掉线", "actions": ["检查端口"]}
        fields = {"observed": "现象", "cause": "原因", "actions": "处置"}
        sources = {"incident.md": ["超时前端口掉线，先检查端口"]}
        review = {"coverage": self.review["coverage"], "links": [
            {"field": key, "claim_ref": [1], "source_ref": 1, "verdict": "supported",
             "reason": "依据同一端口的故障时序"} for key in fields]}
        for n in (1, 999):
            review["links"][1]["source_ref"] = n
            errors = []
            issues = claim_issues(resolve_evidence(review, sources), claims, sources, fields, errors,
                                  observations="observed", cause="cause")
            self.assertEqual(issues, [])
            self.assertEqual(bool(errors), n == 999)

    def test_every_link_required_even_when_summary_claims_success(self):
        self.assertFalse(review_issues(self.review, self.case, self.texts))
        for index, original in enumerate(self.review["links"]):
            for item in (None, {}, {"verdict": "supported", "reason": "  "},
                         {"verdict": "contradicted", "reason": "另一个端口"},
                         {"verdict": "insufficient", "reason": "没有中间观测"},
                         {"verdict": "maybe", "reason": "疑似"}):
                with self.subTest(index=index, item=item):
                    links = list(self.review["links"])
                    links[index] = {**original, **item} if item else item
                    review = {**self.review, "verdict": "supported", "links": links}
                    self.assertTrue(review_issues(review, self.case, self.texts))

    def test_quotes_cannot_switch_sources_or_claim_missing_observations(self):
        for quote in ("同一端口掉线", "交换机端口掉线", True):
            self.assertTrue(review_issues({**self.review, "case_quote": quote}, self.case, self.texts))
        for key, value in (("quote", "恢复链路后通信恢复"), ("quote", ""), ("source", "../incident.md"),
                           ("claim", "磁盘已满"), ("reason", "同一端口掉线")):
            link = {**self.review["links"][1], key: value}
            review = {**self.review, "links": self.review["links"] + [link]}
            self.assertTrue(review_issues(review, self.case, self.texts), key)

    def test_claim_refs_stay_within_one_field_in_order(self):
        self.case["symptoms"] = ["通信超时", "本地端口掉线", "重试失败"]
        for link in self.review["links"]:
            del link["claim"]
            link["claim_ref"] = [1]
        symptom = self.review["links"][0]
        for ref in ([1], [2, 3], [1, 2, 3]):
            symptom["claim_ref"] = ref
            self.assertFalse(review_issues(self.review, self.case, self.texts))
        for ref in ([], 1, [True], [0], [-1], [1.0], [4], [2, 1], [1, 1], [1, 3], ["1"]):
            symptom["claim_ref"] = ref
            mismatches = []
            self.assertFalse(review_issues(self.review, self.case, self.texts, quote_issues=mismatches))
            self.assertEqual(len(mismatches), 1, ref)
        symptom.update(claim_ref=[1], claim="另一说法")
        self.assertTrue(review_issues(self.review, self.case, self.texts))
        del symptom["claim"]
        self.case["symptoms"] = [{"text": "通信超时"}]
        self.assertTrue(review_issues(self.review, self.case, self.texts))

    def test_inline_integer_selects_one_item_and_still_checks_the_claim(self):
        self.case["symptoms"] = ["通信超时", "重试失败"]
        link = self.review["links"][0]
        del link["claim"]
        for ref in (1, 2, 0, -1, 3, True, False, 1.0, "1"):
            with self.subTest(ref=ref):
                link["claim_ref"] = ref
                review = expand_review_refs(self.review, self.case)
                errors = []
                self.assertFalse(review_issues(review, self.case, self.texts, quote_issues=errors))
                if type(ref) is int and ref in (1, 2):
                    self.assertEqual(errors, [])
                    self.assertEqual(review["links"][0]["claim_ref"], [ref])
                else:
                    self.assertEqual(len(errors), 1)
                self.assertEqual(link["claim_ref"], ref)

        link.update(claim_ref=1, claim="通信超时")
        self.assertTrue(review_issues(expand_review_refs(self.review, self.case), self.case, self.texts))
        del link["claim"]
        link["quote"] = "原文不存在"
        self.assertTrue(review_issues(expand_review_refs(self.review, self.case), self.case, self.texts))

    def test_inline_string_arrays_still_require_valid_contiguous_numbers(self):
        self.case["symptoms"] = ["通信超时", "本地端口掉线", "重试失败", "复报"]
        link = self.review["links"][0]
        del link["claim"]
        for ref in ("[1,2,3]", "[4]", " [1, 2] ", "[1,3]", "[4,5]", "[0]", "[true]", "[1.0]",
                    '["1"]', "[[1]]", "[1,]", "[1] [2]", "1", '"[1]"', "[1e900]", "["*650+"1"+"]"*650):
            link["claim_ref"] = ref
            review = expand_review_refs(self.review, self.case)
            errors = []
            self.assertFalse(review_issues(review, self.case, self.texts, quote_issues=errors))
            self.assertEqual(bool(errors), ref not in ("[1,2,3]", "[4]", " [1, 2] "), ref)
            self.assertEqual(link["claim_ref"], ref)
            if errors and ref not in ("[1,3]", "[4,5]", "[0]"):
                self.assertEqual(review["links"][0]["claim_ref"], ref)

    def test_whole_field_and_case_refs_cannot_repair_invalid_explicit_quotes(self):
        self.case["root_cause"] = "交换机端口掉线\n导致通信超时"
        self.case["diagnosis"].append({"evidence": "分侧检查", "command_template": "df -h"})
        del self.review["case_quote"]
        link = self.review["links"][1]
        del link["claim"]
        link["claim_ref"] = "all"
        for ref in ("diagnosis.2.evidence", "verification.detail"):
            review = expand_review_refs({**self.review, "case_ref": ref}, self.case)
            self.assertFalse(review_issues(review, self.case, self.texts))
            self.assertEqual(review["links"][1]["claim_ref"], [1])
        for ref in ("diagnosis.2.command_template", "diagnosis.0.check", "diagnosis.3.check",
                    "root_cause", "verification.source", None, True, []):
            review = expand_review_refs({**self.review, "case_ref": ref}, self.case)
            self.assertTrue(review_issues(review, self.case, self.texts), ref)
        self.review["case_ref"] = "diagnosis.1.check"
        both = expand_review_refs({**self.review, "case_quote": "分侧检查"}, self.case)
        self.assertTrue(review_issues(both, self.case, self.texts))
        link["claim_ref"] = [2, 3]
        review = expand_review_refs(self.review, self.case)
        errors = []
        self.assertFalse(review_issues(review, self.case, self.texts, quote_issues=errors))
        self.assertEqual(len(errors), 1)
        self.assertIn("根因", errors[0])

    def test_unexpanded_case_ref_cannot_override_case_quote(self):
        self.assertFalse(review_issues(self.review, self.case, self.texts))
        mixed = {**self.review, "case_ref": "verification.detail"}
        self.assertTrue(review_issues(mixed, self.case, self.texts))

    def test_all_uses_the_same_field_as_quote_validation(self):
        link = self.review["links"][0]
        del link["claim"]
        link.update(field="symptoms ", claim_ref="all")
        for last in ("重试仍失败", "", {"text": "嵌套内容"}):
            self.case["symptoms"] = ["超时", last]
            review = expand_review_refs(self.review, self.case)
            self.assertEqual(review["links"][0]["claim_ref"], [1, 2])
            errors = []
            self.assertFalse(review_issues(review, self.case, self.texts, quote_issues=errors))
            self.assertEqual(bool(errors), last != "重试仍失败")

    def test_legacy_claim_allows_whitespace_but_not_lost_negation_or_other_sources(self):
        self.case["symptoms"] = ["rank 3 发生\n  通信超时", "重试未恢复", "后续停机"]
        link = self.review["links"][0]
        for claim in ("发生 通信超时", "通信超时\n重试未恢复", "通信超时  重试未恢复 后续停机"):
            link["claim"] = claim
            self.assertFalse(review_issues(self.review, self.case, self.texts), claim)
        for claim in ("rank 2 发生", "通信超时 重试恢复", "通信超时 后续停机", "通信超时 交换机端口掉线"):
            link["claim"] = claim
            self.assertTrue(review_issues(self.review, self.case, self.texts), claim)
        link.update(claim="通信超时", quote="同一端口  掉线")
        mismatches = []
        self.assertFalse(review_issues(self.review, self.case, self.texts, quote_issues=mismatches))
        self.assertIn("来源引文", mismatches[0])

    def test_claim_refs_do_not_allow_repeating_a_multiline_claim_as_reason(self):
        self.case["root_cause"] = "端口\n掉线\n"
        link = self.review["links"][1]
        del link["claim"]
        link.update(claim_ref=[1], reason="端口 掉线")
        self.assertIn("只复述", " ".join(review_issues(self.review, self.case, self.texts)))

    def test_nested_entries_only_break_their_own_text_run(self):
        self.case["symptoms"] = ["a", "b", {"detail": "middle"}, "c", "d"]
        for claim in ("a b", "middle", "c d", "b c", "b middle", "middle c"):
            self.review["links"][0]["claim"] = claim
            issues = review_issues(self.review, self.case, self.texts)
            self.assertEqual(bool(issues), claim not in ("a b", "middle", "c d"), claim)

    def test_brief_new_pattern_requires_two_differences(self):
        order = {"candidates": [{"id": "A"}]}
        for root, mech in (("different", "different"), ("same", "same"), ("unknown", "unknown"),
                           ("same", "different"), ("different", "unknown"), ("different", None)):
            evidence = {"root_cause": root}
            if mech:
                evidence["mechanism"] = mech
            doc = {"comparisons": [{"candidate_case": "A", "classification": "new_pattern",
                                    "confidence": "high", "rationale": "比较两项", "evidence": evidence}]}
            self.assertFalse(validate_primary(order, doc))
            a = aggregate(order, doc, [], {"authoritative": True})
            separate = root == mech == "different"
            self.assertEqual(a["review_required"], not separate)
            self.assertEqual(a["proposed_novelty"], "new_pattern")
            self.assertEqual(a["ambiguous"], not separate)
            if not separate:
                self.assertTrue(a["uncertainties"])

    def test_repeating_timeout_as_cause_is_not_evidence(self):
        self.case.update(root_cause="磁盘已满", fix="清理磁盘",
                         verification={"detail": "HCCL timeout"})
        review = causal_review({"draft": self.case})
        self.assertIn("只引用了现象", " ".join(review_issues(review, self.case, {})))
        review["links"][1]["quote"] = "timeout"
        self.assertIn("只引用了现象", " ".join(review_issues(review, self.case, {})))
        old = {key: {"verdict": "supported", "reason": "HCCL timeout"}
               for key in ("symptom_evidence", "evidence_cause", "cause_symptom", "cause_fix", "source_fidelity")}
        old.update(source_quote="HCCL timeout", case_quote="HCCL timeout")
        self.assertTrue(review_issues(old, self.case, {}))

    def test_coverage_and_fix_effect_are_independent(self):
        coverage = self.review["coverage"]
        coverage.update(scope="focused", checked="超时前后、版本与恢复步骤")
        self.assertFalse(review_issues(self.review, self.case, self.texts))
        for changes in ({"scope": "incomplete"}, {"omissions": ["未提到同时重启"]},
                        {"omissions": None}, {"checked": ""}):
            review = {**self.review, "coverage": {**coverage, **changes}}
            self.assertTrue(review_issues(review, self.case, self.texts))
        for effect in (None, {"status": "verified"}, {"status": "verified", "reason": "恢复"},
                       {"status": "contradicted", "reason": "仍在超时"},
                       {"status": "not_applicable", "reason": "忽略"}):
            self.assertTrue(review_issues({**self.review, "fix_effect": effect}, self.case, self.texts))
        self.review["fix_effect"] = {"status": "unverified", "reason": "还没有复测"}
        self.assertTrue(review_issues(self.review, self.case, self.texts))
        self.case["fix"] += "（效果未验证）"
        self.assertFalse(review_issues(self.review, self.case, self.texts))
        verified = {"status": "verified", "reason": "已恢复", "source": "incident.md", "quote": "通信正常"}
        self.assertTrue(review_issues({**self.review, "fix_effect": verified}, self.case, self.texts))
        self.case.update(severity="data-loss-risk", fix="停机保留现场")
        self.review["links"][-1]["claim"] = "停机保留现场"
        self.review["fix_effect"] = {"status": "not_applicable", "reason": "仅停机保护"}
        self.assertFalse(review_issues(self.review, self.case, self.texts))

    def test_pointer_lines_do_not_authorize_substrings_or_cross_line_quotes(self):
        pointers = "issue #42\nstatus: resolved"
        for quote in (pointers, "42", "resolved", "42\nstatus: resolved"):
            record = causal_review({"draft": self.case}, "incident.md", quote)
            self.assertTrue(review_issues(record, self.case, {"incident.md": pointers}), quote)
        texts = {"incident.md": "https://example.org/issues/42\nclosed\n同一端口掉线\n复测恢复"}
        for quote in ("42", "example", "closed\n同一端口掉线"):
            record = causal_review({"draft": self.case}, "incident.md", quote)
            self.assertTrue(review_issues(record, self.case, texts), quote)
        record = causal_review({"draft": self.case}, "incident.md", "同一端口掉线\n复测恢复")
        self.assertFalse(review_issues(record, self.case, texts))

    def test_source_mapping_does_not_use_metadata_or_overwrite_counterevidence(self):
        from groom_causality import preflight
        for body, name, quote in [
            ("claim: disconnected\norigin: rank3.log:232", "a.sources.yaml", "disconnected"),
            ("evidence_map:\n  port: {origin: test, claim: bad, quote: still down}\n"
             "  port: {origin: test, claim: ok, quote: recovered}", "map:port", "recovered"),
            ("evidence_map:\n  port: {origin: test, claim: ok, quote: still down, quote: recovered}",
             "map:port", "recovered"),
        ]:
            texts = {"a.sources.yaml": body}
            self.assertTrue(preflight(self.case, texts))
            review = causal_review({"draft": self.case}, name, quote)
            self.assertTrue(review_issues(review, self.case, texts))

    def test_partial_comparison_cannot_rule_out_a_shared_cause(self):
        for extras in ({"trigger": "same"}, {"fix": "different", "trigger": "different", "symptoms": "same"}):
            doc = {"comparisons": [{"candidate_case": "A", "classification": "new_pattern",
                                    "confidence": "high", "rationale": "机制不同",
                                    "evidence": {"root_cause": "same", "mechanism": "different", **extras}}]}
            order = {"candidates": [{"id": "A"}]}
            self.assertEqual(validate_primary(order, doc), [])
            a = aggregate(order, doc, [], {"authoritative": True})
            self.assertTrue(a["review_required"])
            self.assertTrue(a["ambiguous"])

    def test_pointer_does_not_hide_detail_or_count_as_evidence(self):
        detail = causal_review({"draft": self.case})
        pointer = {"incident.md": "# 原文见：https://example.org/issues/42\n"}
        self.assertFalse(review_issues(detail, self.case, pointer))
        self.assertTrue(review_issues(detail, self.case, self.texts))
        for value in ("https://example.org/issues/42", "issue #42", "resolved", "report.md:200"):
            self.case["verification"]["detail"] = value
            self.assertTrue(review_issues(causal_review({"draft": self.case}), self.case, pointer), value)

    def test_source_limits_are_advisory_only_and_do_not_cancel_gaps(self):
        coverage = self.review["coverage"]
        coverage.update(source_limits=["仅有脱敏节选，未附原始日志", "没有版本号"])
        self.assertFalse(review_issues(self.review, self.case, self.texts))
        self.assertFalse(source_questions({"causal_review": self.review}))
        for changes in ({"omissions": ["原文明确说告警复发，草稿遗漏"]},
                        {"scope": "incomplete"}, {"source_limits": "未附原件"}):
            review = {**self.review, "coverage": {**coverage, **changes}}
            self.assertTrue(review_issues(review, self.case, self.texts))
        for verdict in ("contradicted", "insufficient"):
            self.review["links"][1]["verdict"] = verdict
            self.assertTrue(review_issues(self.review, self.case, self.texts))

    def test_uncertainty_requires_a_grounded_root_cause_and_reason(self):
        cause = self.review["links"][1]
        cause.update(verdict="source_uncertain", reason="端口掉线与超时的关系只属推测")
        self.assertFalse(review_issues(self.review, self.case, self.texts))
        self.assertIn("只属推测", source_questions({"causal_review": self.review})[0])
        for changes in ({"reason": ""}, {"quote": ""}, {"quote": "没有这段话"},
                        {"field": "fix", "claim": "恢复链路"}):
            links = self.review["links"] + [{**cause, **changes}]
            issues = review_issues({**self.review, "links": links}, self.case, self.texts)
            self.assertTrue(issues, changes)
            if "quote" in changes:
                self.assertIn("quote-mismatch", issues[0])

    def test_trace_pointers_neither_hide_detail_nor_prove_a_claim(self):
        texts = {"trace:1": {"inline": ["issue #42"], "quotes": [{"quote": "report.md:200"}]}}
        detail = causal_review({"draft": self.case})
        self.assertFalse(review_issues(detail, self.case, texts))
        for other in ([], ["同一端口掉线"]):
            texts["trace:1"]["inline"] = ["issue #42", *other]
            for quote in ("42", "200"):
                review = causal_review({"draft": self.case}, "trace:1", quote)
                self.assertTrue(review_issues(review, self.case, texts), quote)
        valid = causal_review({"draft": self.case}, "trace:1", "同一端口掉线")
        self.assertFalse(review_issues(valid, self.case, texts))
        hashes = source_hashes(texts)
        texts["trace:1"]["inline"][0] = "issue #43"
        self.assertNotEqual(hashes, source_hashes(texts))

    def test_map_restricts_quote_to_named_excerpt(self):
        texts = {"incident.sources.yaml": (
            "evidence_map:\n  port:\n    origin: log:42\n    claim: 端口异常\n"
            "    quote: 同一端口掉线，链路恢复后通信正常\n")}
        review = causal_review({"draft": self.case}, "map:port", "同一端口掉线")
        self.assertFalse(review_issues(review, self.case, texts))
        for quote in ("log:42", "端口异常", "掉线的是别的端口"):
            review["links"][1]["quote"] = quote
            self.assertTrue(review_issues(review, self.case, texts), quote)
        self.assertTrue(review_issues(review, self.case, {"incident.sources.yaml": "malformed: ["}))

    def test_excerpts_from_one_source_cannot_be_spliced_or_silently_dropped(self):
        def sources(excerpts):
            return {"incident.sources.yaml": "evidence_map:\n  port: {origin: log, claim: 原因, quote: "
                    + excerpts + "}"}

        texts = sources("[同一端口掉线, 链路恢复后通信正常]")
        review = causal_review({"draft": self.case}, "map:port", "同一端口掉线")
        review["fix_effect"]["quote"] = "链路恢复后通信正常"
        self.assertFalse(review_issues(review, self.case, texts))
        for bad in ("[]", "[同一端口掉线, 链路恢复后通信正常, 'issue #1']", "[同一端口掉线, {}]"):
            self.assertIn("缺少结论、出处或原文", " ".join(review_issues(review, self.case, sources(bad))))
        review["links"][1]["quote"] = "端口掉线\n链路恢复"
        self.assertTrue(review_issues(review, self.case, texts))

    def test_trace_accepts_only_user_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 临时目录也可在检出内部，不能把测试 trace 解析到外层真实仓库。
            git(root, "init", "-q", "-b", "main")
            (root / "traces").mkdir()
            path = root / "postmortems" / "inbox" / "sample.case.yaml"
            path.parent.mkdir(parents=True)
            trace = root / "traces" / "session.yaml"
            body = ("trace:\n- role: agent\n  reason: guess\n- role: user\n"
                    "  evidence:\n    inline: timeout\n"
                    "    quotes: [{file: rank3, line: 120, quote: link-down}, "
                    "{file: rank1, line: 6, quote: reset}]\n")
            trace.write_text(body, encoding="utf-8")
            case = {**self.case, "source_session": "session"}
            texts = source_texts(path, case)
            self.assertEqual(list(texts), ["trace:2"])
            review = causal_review({"draft": case}, "trace:2", "link-down")
            self.assertFalse(review_issues(review, case, texts))
            for quote in ("guess", "rank3", "link-down\nreset", "timeout\nlink-down"):
                review["links"][1]["quote"] = quote
                self.assertTrue(review_issues(review, case, texts), quote)
            for changed in (body.replace("rank3", "rank2"), body.replace("120", "121")):
                trace.write_text(changed, encoding="utf-8")
                self.assertNotEqual(source_hashes(texts), source_hashes(source_texts(path, case)))
            with self.assertRaises(ValueError):
                source_texts(path, {"source_session": "../external"})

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
            review = causal_review({"draft": self.case}, "sources.yaml", "同一端口掉线")
            self.assertFalse(review_issues(review, self.case, texts))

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
