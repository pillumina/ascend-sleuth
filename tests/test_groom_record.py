"""Groom 记录：校验、保守聚合、人机分家、幂等、损坏恢复、provenance。"""

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tests.groom_fixtures import (  # noqa: E402
    causal_review, commit_all, copy_inline_prompt, git, init_repo, inline_result, make_index,
    run_py, snapshot_meta, write_case, write_draft, write_json,
)
from groom_common import VALID_AXES, assessment_path, sanitize_key, work_order_id  # noqa: E402
from groom_candidates import DETAIL_REFS, INLINE_INPUT, LINE_REFS, candidate_inputs, result_header  # noqa: E402
from groom_record import (  # noqa: E402
    expand_inline_result, load_results, aggregate, pr_marker, validate_primary, prepare_followup, parse_agent_json,
)
from groom_brief import render_brief  # noqa: E402
from groom_decide import apply_decision  # noqa: E402


class InlineTest(unittest.TestCase):
    def test_parse_and_hash_same_bytes_and_isolate_related_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_json(root / "draft-a.result.json", {"draft_key": "draft-a", "version": 1})
            original = path.read_bytes()
            write_json(root / "draft-aa.result.json", {"schema": INLINE_INPUT, "work_order_id": "bad"})
            read_bytes = Path.read_bytes

            def read_then_replace(file):
                raw = read_bytes(file)
                if file == path:
                    write_json(file, {"draft_key": "draft-a", "version": 2})
                return raw

            with patch.object(Path, "read_bytes", read_then_replace):
                prim, _, errors = load_results(root)
            self.assertEqual(set(errors), {"draft-aa"})
            self.assertEqual(prim["draft-a"]["version"], 1)
            self.assertEqual(prim["draft-a"]["_sha256"], hashlib.sha256(original).hexdigest())
            self.assertNotEqual(original, path.read_bytes())

    def test_only_exact_candidate_numbers_and_order_are_accepted(self):
        order = {"draft": {"draft_key": "a", "case_sha256": "abc"}, "snapshot": {"commit": "1"},
                 "agent_input": INLINE_INPUT, "candidates": [{"id": "C1"}, {"id": "C2"}]}
        order["work_order_id"] = work_order_id(order)
        doc = {"schema": INLINE_INPUT, "work_order_id": order["work_order_id"],
               "comparisons": [{"candidate_no": 2}, {"candidate_no": 1}]}
        result = expand_inline_result(doc, order)
        self.assertEqual([c["candidate_case"] for c in result["comparisons"]], ["C2", "C1"])
        for seq in ([1], [1, 1], [True, 2], [0, 1], [1, 3], [1, "2"]):
            with self.subTest(seq=seq), self.assertRaises(ValueError):
                expand_inline_result(dict(doc, comparisons=[{"candidate_no": n} for n in seq]), order)
        for extra in ({"work_order_id": "wrong"}, {"header": {}}, {"need_details": [1]},
                      {"comparisons": [{"candidate_no": 1, "candidate_case": "C2"}, {"candidate_no": 2}]}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                expand_inline_result({**doc, **extra}, order)


class DetailTest(unittest.TestCase):
    def setUp(self):
        self.order = {
            "agent_input": INLINE_INPUT, "detail_format": DETAIL_REFS, "evidence_format": LINE_REFS,
            "draft": {"draft_key": "example", "case_sha256": "sha"}, "snapshot": {"commit": "base"},
            "candidates": [{"id": cid, "fix": "reset"} for cid in ("one", "two")],
        }
        self.order["work_order_id"] = work_order_id(self.order)
        _, self.files = candidate_inputs(self.order)
        self.refs = [json.loads(body)["detail_ref"] for body in self.files.values()]
        self.first = {"candidate_case": "one", "classification": "variant", "confidence": "medium",
                      "rationale": "触发条件不同", "evidence": dict.fromkeys(VALID_AXES, "same")}
        self.first["evidence"]["trigger"] = "different"
        self.other = {"candidate_case": "two", "classification": "new_pattern", "confidence": "high",
                      "rationale": "根因和机制均不同",
                      "evidence": {"root_cause": "different", "mechanism": "different"}}
        self.doc = {"comparisons": [self.other, self.first]}

    def test_only_two_explicit_differences_can_skip_details(self):
        self.first["evidence"] = dict.fromkeys(VALID_AXES, "unknown")
        for kind in ("covered", "duplicate", "variant", "ambiguous", "new_pattern"):
            self.first["classification"] = kind
            for root, mechanism in (("different", "unknown"), ("unknown", "different"), ("same", "same"),
                                    ("different", "different")):
                self.first["evidence"].update(root_cause=root, mechanism=mechanism)
                retry = {}
                errors = validate_primary(self.order, self.doc, retry=retry)
                fast = kind == "new_pattern" and root == mechanism == "different"
                self.assertEqual(retry, {} if fast else {"need_details": [1]})
                self.assertEqual(bool(errors), not fast)
        self.first["evidence"]["fix"] = "same"
        self.assertTrue(validate_primary(self.order, self.doc))
        self.first["classification"] = "variant"
        self.other["classification"] = "duplicate"
        retry = {}
        self.assertTrue(validate_primary(self.order, self.doc, retry=retry))
        self.assertEqual(retry, {"need_details": [1, 2]})  # 工作单序号，不依赖返回的顺序

    def test_wrong_candidate_order_or_detail_reference_cannot_authorize_merge(self):
        other_order = {**self.order, "snapshot": {"commit": "other"}}
        other_order["work_order_id"] = work_order_id(other_order)
        foreign = json.loads(candidate_inputs(other_order)[1]["1.json"])["detail_ref"]
        for ref in (None, "", 1, True, self.refs[1], foreign):
            self.first["detail_ref"] = ref
            self.assertIn("detail_ref", " ".join(validate_primary(self.order, self.doc)))
        self.first["detail_ref"] = self.refs[0]
        self.assertEqual(validate_primary(self.order, self.doc), [])
        self.other["classification"] = "ambiguous"
        retry = {}
        self.assertTrue(validate_primary(self.order, self.doc, retry=retry))
        self.assertEqual(retry, {})  # 已用过补读机会

    def test_detail_can_exclude_on_two_differences_but_not_merge(self):
        self.other["detail_ref"] = self.refs[1]
        self.first["detail_ref"] = self.refs[0]
        self.assertEqual(validate_primary(self.order, self.doc), [])
        checked = self.doc["_by_candidate"]["two"]["evidence"]
        self.assertEqual(checked["fix"], "unknown")
        self.assertEqual(set(checked), set(VALID_AXES))
        for kind in ("covered", "duplicate", "variant", "ambiguous", "new_pattern"):
            self.other.update(classification=kind, evidence={"root_cause": "different", "mechanism": "unknown"})
            self.assertTrue(validate_primary(self.order, self.doc), kind)
        self.other.update(evidence={"root_cause": "different", "mechanism": "different"}, detail_ref=self.refs[0])
        self.assertIn("detail_ref", str(validate_primary(self.order, self.doc)))

    def test_followup_cannot_use_invented_axes_for_summary_candidates(self):
        self.first["detail_ref"] = self.refs[0]
        self.other["evidence"] = dict.fromkeys(VALID_AXES, "different")
        self.other["evidence"]["fix"] = "same"
        self.other["rationale"] = "修复相同"
        self.assertEqual(validate_primary(self.order, self.doc), [])
        self.assertEqual(self.doc["_by_candidate"]["two"]["evidence"]["fix"], "unknown")
        self.assertEqual(self.other["evidence"]["fix"], "same")
        a = aggregate(self.order, self.doc, [], {"authoritative": True})
        self.assertEqual((a["proposed_novelty"], a["candidate_case"]), ("variant", "one"))
        self.assertNotIn("修复相同", str(a["alternatives"]))
        self.assertIn("未补读", str(a["review_reasons"]))
        self.first.update(classification="new_pattern", confidence="high", evidence=dict.fromkeys(VALID_AXES, "different"))
        self.doc.update(overall="new_pattern", rationale="修复相同")
        self.assertEqual(validate_primary(self.order, self.doc), [])
        a = aggregate(self.order, self.doc, [], {"authoritative": True})
        self.assertTrue(a["review_required"])
        self.assertNotIn("修复相同", str(a))
        self.other["evidence"]["mechanism"] = "same"
        self.assertTrue(validate_primary(self.order, self.doc))
        self.other.update(classification="covered", evidence=dict.fromkeys(VALID_AXES, "same"))
        self.assertTrue(validate_primary(self.order, self.doc))

    def test_unknown_fix_or_incomplete_details_cannot_support_a_target(self):
        self.first["detail_ref"] = self.refs[0]
        for cls in ("covered", "duplicate", "variant"):
            self.first["classification"] = cls
            for axis in ("root_cause", "mechanism", "fix"):
                self.first["evidence"][axis] = "unknown"
                self.assertIn("ambiguous", " ".join(validate_primary(self.order, self.doc)))
                self.first["evidence"][axis] = "same"
        self.first["classification"] = "ambiguous"
        self.first["evidence"]["fix"] = "unknown"
        self.assertEqual(validate_primary(self.order, self.doc), [])
        del self.first["evidence"]["verification"]
        self.assertIn("七项", " ".join(validate_primary(self.order, self.doc)))

    def test_oversize_candidate_can_only_be_deferred_for_review(self):
        limit = len(self.files["1.json"]) - 1
        with patch("groom_record.MAX_INPUT_CHARS", limit):
            retry = {}
            self.assertTrue(validate_primary(self.order, self.doc, retry=retry))
            self.assertEqual(retry, {"unavailable_details": [1]})
            self.first["detail_ref"] = self.refs[0]
            self.assertTrue(validate_primary(self.order, self.doc))
            del self.first["detail_ref"]
            self.first.update(classification="ambiguous", evidence={}, confidence="low")
            self.assertEqual(validate_primary(self.order, self.doc), [])
            a = aggregate(self.order, self.doc, [], {"authoritative": True})
            self.assertTrue(a["review_required"])
            self.assertIn("超出", str(a["uncertainties"]))

    def test_one_request_never_exceeds_the_combined_detail_limit(self):
        self.other.update(classification="variant", evidence=self.first["evidence"].copy())
        with patch("groom_record.MAX_INPUT_CHARS", len(self.files["1.json"])):
            retry = {}
            self.assertTrue(validate_primary(self.order, self.doc, retry=retry))
            self.assertEqual(retry, {"need_details": [1], "unavailable_details": [2]})
            self.first["detail_ref"], self.other["detail_ref"] = self.refs
            self.assertTrue(validate_primary(self.order, self.doc))
            del self.other["detail_ref"]
            self.other.update(classification="ambiguous", evidence={})
            self.assertEqual(validate_primary(self.order, self.doc), [])
            assessed = aggregate(self.order, self.doc, [], {"authoritative": True})
            self.assertIn("two", str(assessed["uncertainties"]))

    def test_old_inline_order_keeps_its_original_contract(self):
        old = dict(self.order)
        del old["detail_format"]
        old["work_order_id"] = work_order_id(old)
        self.assertNotEqual(old["work_order_id"], self.order["work_order_id"])
        self.assertNotIn("detail_ref", json.loads(candidate_inputs(old)[1]["1.json"]))
        self.assertEqual(validate_primary(old, self.doc), [])

    def test_v1_details_replay_without_new_reminder_but_still_need_references(self):
        old = dict(self.order, detail_format="detail-ref/v1")
        old["work_order_id"] = work_order_id(old)
        detail = json.loads(candidate_inputs(old)[1]["1.json"])
        self.assertEqual(set(detail), {"work_order_id", "candidate", "detail_ref"})
        self.assertTrue(validate_primary(old, self.doc))
        self.first["detail_ref"] = detail["detail_ref"]
        self.assertFalse(validate_primary(old, self.doc))

    def test_six_candidates_after_followup_need_schema_and_all_rows(self):
        order = dict(self.order, candidates=[{"id": str(n)} for n in range(1, 7)])
        order["work_order_id"] = work_order_id(order)
        for body in candidate_inputs(order)[1].values():
            reply = json.loads(body)["reply"]
            self.assertIn('[1,2,3,4,5,6]', reply)
            self.assertIn('"schema":"groom-inline/v1"', reply)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            doc = {"work_order_id": order["work_order_id"], "comparisons": [{"candidate_no": 1}]}
            for n, problem in ((1, "schema"), (1, "未覆盖"), (4, "未覆盖"), (6, None)):
                doc["comparisons"] = [{"candidate_no": i} for i in range(1, n + 1)]
                write_json(root / "example.result.json", doc)
                prim, _, errors = load_results(root, [order])
                if problem:
                    self.assertFalse(prim)
                    self.assertIn(problem, errors["example"][0])
                else:
                    self.assertFalse(errors)
                    self.assertIn("example", prim)
                doc["schema"] = INLINE_INPUT

    def test_v2_replay_keeps_original_detail_message(self):
        order = dict(self.order, detail_format="detail-ref/v2")
        order["work_order_id"] = work_order_id(order)
        reply = json.loads(candidate_inputs(order)[1]["1.json"])["reply"]
        self.assertEqual(reply, '顶层 "schema":"groom-inline/v1"、work_order_id、causal_review，comparisons 全部候选 [1,2] 各一次')

    def test_multiturn_rejects_duplicate_fields_including_nested_review(self):
        for raw in (b'{"need_details":[1,2],"need_details":[1]}',
                    b'{"causal_review":{"omissions":["gap"],"omissions":[]}}'):
            for prefix, suffix in ((b"", b""), (b"```json\n", b"\n```"), (b"result: ", b"")):
                with self.assertRaisesRegex(ValueError, "重复"):
                    parse_agent_json(prefix + raw + suffix, unique=True)

    def test_only_requested_candidates_remain_after_saving_first_turn(self):
        order = dict(self.order, candidates=[{"id": str(n)} for n in range(1, 7)])
        ident = order["work_order_id"] = work_order_id(order)
        done = [{**self.other, "candidate_no": n} for n in range(2, 7)]
        for item in done:
            del item["candidate_case"]
        request = {"work_order_id": ident, "need_details": [1], "comparisons": done}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            work = write_json(root / "work.json", {"orders": [order]})
            inputs = root / "agents" / ident
            inputs.mkdir(parents=True)
            body = candidate_inputs(order)[1]["1.json"]
            detail = inputs / "1.json"
            detail.write_bytes(body.encode())

            def prepare(**changes):
                return prepare_followup(work, root, "example", json.dumps({**request, **changes}).encode())

            for changes in ({"work_order_id": "other"}, {"need_details": [True]}, {"need_details": [1, 1]},
                            {"comparisons": done[:-1]}, {"need_details": [1, 2]}, {"causal_review": {}},
                            {"comparisons": [{**done[0], "classification": "covered"}, *done[1:]]},
                            {"comparisons": [{**done[0], "evidence": {"root_cause": "different"}}, *done[1:]]}):
                with self.assertRaises(ValueError, msg=changes):
                    prepare(**changes)
            detail.write_bytes(b"{}")
            with self.assertRaises(ValueError):
                prepare()
            detail.write_bytes(body.encode())
            message = prepare()
            self.assertTrue(message.startswith(body + "\n"))
            self.assertIn("本轮清单 [1]", message)
            with self.assertRaises(FileExistsError):
                prepare()
            target = {**done[0], "candidate_no": 1, "detail_ref": json.loads(body)["detail_ref"]}
            final = {"schema": INLINE_INPUT, "work_order_id": ident, "causal_review": {"schema": "groom-causal/v2"}}
            for rows in ([], [target, target], [target, done[0]], [{**target, "detail_ref": "wrong"}],
                         [{k: v for k, v in target.items() if k != "detail_ref"}]):
                write_json(root / "example.result.json", dict(final, comparisons=rows))
                self.assertIn("example", load_results(root, [order])[2])
            write_json(root / "example.result.json", dict(final, comparisons=[target]))
            prim, _, errors = load_results(root, [order])
            self.assertFalse(errors)
            self.assertEqual(validate_primary(order, prim["example"]), [])
            self.assertEqual(len(prim["example"]["comparisons"]), 6)
            (root / "example.result.json").unlink()
            rows = [dict(self.other, candidate_case=c["id"]) for c in order["candidates"]]
            write_json(root / "other.result.json", dict(result_header(order), comparisons=rows))
            prim, _, errors = load_results(root, [order])
            self.assertNotIn("example", prim)
            self.assertIn("文件名不一致", str(errors["example"]))

    def test_split_followup_marks_unavailable_details_for_review(self):
        ident = self.order["work_order_id"]
        request = {"work_order_id": ident, "need_details": [2, 1], "comparisons": []}
        with tempfile.TemporaryDirectory() as tmp, patch("groom_record.MAX_INPUT_CHARS", len(self.files["1.json"])):
            root = Path(tmp)
            work = write_json(root / "work.json", {"orders": [self.order]})
            inputs = root / "agents" / ident
            inputs.mkdir(parents=True)
            (inputs / "1.json").write_bytes(self.files["1.json"].encode())
            message = prepare_followup(work, root, "example", json.dumps(request).encode())
            self.assertIn("超限 [2]", message)
            self.assertNotIn(self.refs[1], message)
            row = {k: v for k, v in self.other.items() if k != "candidate_case"}
            rows = [dict(row, candidate_no=1, detail_ref=self.refs[0]), dict(row, candidate_no=2)]
            for kind in ("new_pattern", "ambiguous"):
                rows[1].update(classification=kind, rationale="详情超限", evidence={})
                write_json(root / "example.result.json", {"schema": INLINE_INPUT, "work_order_id": ident,
                           "causal_review": {}, "comparisons": rows})
                prim, _, errors = load_results(root, [self.order])
                if kind == "new_pattern":
                    self.assertIn("超限", str(errors))
                else:
                    self.assertFalse(errors)
                    self.assertFalse(validate_primary(self.order, prim["example"]))
                    result = aggregate(self.order, prim["example"], [], {"authoritative": True})
                    self.assertTrue(result["review_required"])


class RecommendationTest(unittest.TestCase):
    def test_knowledge_pr_templates_only_request_the_review_brief(self):
        templates = Path(__file__).resolve().parents[1] / ".github" / "PULL_REQUEST_TEMPLATE"
        for name in ("knowledge_intake.md", "knowledge_modification.md"):
            with self.subTest(name=name):
                text = (templates / name).read_text(encoding="utf-8")
                for section in ("## 审核简报", "### 逐项推荐", "### 待评审的疑点"):
                    self.assertIn(section, text)
                for obsolete in ("## Groom 评估", "groom-assessment", "--pr-marker"):
                    self.assertNotIn(obsolete, text)

    def assess(self, items, reviews=None, **extra):
        order = {"candidates": [{"id": c["candidate_case"]} for c in items]}
        result = {"comparisons": items, **extra}
        self.assertEqual(validate_primary(order, result), [])
        return aggregate(order, result, reviews or [], {"authoritative": True})

    def comparison(self, cid, kind, reason, confidence="high", **axes):
        return {"candidate_case": cid, "classification": kind, "confidence": confidence,
                "rationale": reason, "evidence": axes}

    def test_brief_new_pattern_requires_two_differences(self):
        for root, mech in (("different", "different"), ("same", "same"), ("unknown", "unknown"),
                           ("same", "different"), ("different", "unknown"), ("different", None)):
            axes = {"mechanism": mech} if mech else {}
            item = self.comparison("A", "new_pattern", "比较两项", root_cause=root, **axes)
            result = self.assess([item])
            separate = root == mech == "different"
            self.assertEqual(result["proposed_novelty"], "new_pattern")
            self.assertEqual(result["review_required"], not separate)
            self.assertEqual(result["ambiguous"], not separate)
            if not separate:
                self.assertTrue(result["uncertainties"])

    def test_partial_comparison_cannot_rule_out_a_shared_cause(self):
        for extras in ({"trigger": "same"}, {"fix": "different", "trigger": "different", "symptoms": "same"}):
            item = self.comparison("A", "new_pattern", "机制不同", root_cause="same", mechanism="different", **extras)
            result = self.assess([item])
            self.assertTrue(result["review_required"])
            self.assertTrue(result["ambiguous"])

    def test_unrelated_weak_candidate_does_not_change_recommendation(self):
        weak = self.comparison("OOM", "ambiguous", "缺缓存配置，根因不同", "low",
                               root_cause="different", mechanism="unknown")
        for kind in ("duplicate", "covered", "variant", "new_pattern"):
            axes = "different" if kind == "new_pattern" else "same"
            primary = self.comparison("LINK", kind, "链路日志第 7 行", root_cause=axes,
                                      mechanism=axes, fix="same")
            a = self.assess([weak, primary])
            self.assertEqual(a["proposed_novelty"], kind)
            self.assertEqual(a["candidate_case"], None if kind == "new_pattern" else "LINK")
            self.assertIn("第 7 行", a["rationale"])
            self.assertEqual(a["confidence"], "high")
            self.assertFalse(a["ambiguous"])
            self.assertEqual(a["review_reasons"], [])

    def test_weak_variant_needs_evidence_of_a_link(self):
        for root, mech in (("different", "unknown"), ("unknown", "different")):
            weak = self.comparison("OOM", "variant", "只有超时症状相同", "low",
                                   root_cause=root, mechanism=mech)
            new = self.comparison("LINK", "new_pattern", "链路故障与缓存无关",
                                  root_cause="different", mechanism="different")
            a = self.assess([weak, new])
            self.assertEqual(a["proposed_novelty"], "new_pattern")
            self.assertFalse(a["ambiguous"])
            weak["evidence"]["trigger"] = "same"
            self.assertEqual(self.assess([weak, new])["candidate_case"], "OOM")

    def test_confirmed_recommendation_keeps_scope_issue(self):
        primary = self.comparison("LINK", "covered", "V3 端口掉线", root_cause="same",
                                  mechanism="same", fix="same")
        review = {"verdict": "confirm", "issues": ["只验证了 V3，V2 的恢复步骤可能不同"]}
        a = self.assess([primary], reviews=[review])
        self.assertEqual(a["proposed_novelty"], "covered")
        self.assertTrue(a["ambiguous"])
        self.assertIn("V2", a["uncertainties"][0]["reason"])

    def test_low_confidence_alone_does_not_create_a_question(self):
        a = self.assess([self.comparison("LINK", "covered", "同为链路故障", "low",
                                        root_cause="same", mechanism="same", fix="same")])
        self.assertEqual(a["proposed_novelty"], "covered")
        self.assertTrue(a["review_required"])
        self.assertFalse(a["ambiguous"])

    def test_weak_evidence_retains_a_provisional_choice(self):
        for kind in ("ambiguous", "variant", "covered"):
            a = self.assess([self.comparison("LINK", kind, "未记录端口号", "low",
                                            root_cause="unknown", mechanism="unknown")])
            self.assertEqual(a["proposed_novelty"], "new_pattern")
            self.assertIsNone(a["candidate_case"])
            self.assertTrue(a["ambiguous"])
            self.assertTrue(a["review_required"])
            self.assertIn("暂按独立案例", a["rationale"])
            self.assertIn("未记录端口号", a["rationale"])
            self.assertIn("未记录端口号", a["uncertainties"][0]["reason"])
            self.assertIn("LINK", a["uncertainties"][0]["question"])

    def test_different_fix_is_a_variant_even_if_summary_says_duplicate(self):
        a = self.assess([self.comparison("LINK", "duplicate", "只恢复端口即可", root_cause="same",
                                        mechanism="same", fix="different")],
                        overall="duplicate", rationale="完全相同")
        self.assertEqual((a["proposed_novelty"], a["candidate_case"]), ("variant", "LINK"))
        self.assertIn("修复措施不同", a["rationale"])
        self.assertIn("只恢复端口", a["rationale"])

    def test_unknown_fix_could_change_coverage_to_variant(self):
        a = self.assess([self.comparison("LINK", "covered", "链路中断", root_cause="same",
                                        mechanism="same", fix="unknown")])
        self.assertTrue(a["ambiguous"])
        self.assertIn("变体", a["uncertainties"][0]["impact"])

    def test_bad_uncertainty_is_invalid(self):
        item = self.comparison("LINK", "new_pattern", "链路故障与缓存无关")
        errors = validate_primary({"candidates": [{"id": "LINK"}]},
                                  {"comparisons": [item], "uncertainties": [{"reason": "不确定"}]})
        self.assertTrue(errors)

    def test_brief_only_lists_submitted_cases_with_their_own_reasons(self):
        cases, docs = [], {}
        for cid, reason in (("NET", "丢包率升高"), ("MEM", "显存不足"), ("OTHER", "无关内容")):
            a = self.assess([self.comparison("OLD", "variant", reason, root_cause="same",
                                             mechanism="different")])
            doc = {"assessment": a, "assessment_id": cid, "content_binding": {"sha256": cid},
                   "provenance": {"snapshot_authoritative": True}}
            is_new = cid == "NET"
            docs[cid], _ = apply_decision(doc, "new_pattern" if is_new else "variant",
                                          None if is_new else cid, "owner", "")
            if cid != "OTHER":
                cases.append({"id": cid, "content_sha256": cid, "is_new": is_new})
        docs["OTHER"]["assessment"]["uncertainties"] = [{"reason": "未提交的疑点"}]
        body = render_brief(cases, docs)
        self.assertRegex(body, "NET .*OLD.*丢包率升高.*最终选择新增")
        self.assertRegex(body, "MEM .*OLD.*显存不足.*最终选择作为变体并入 MEM")
        self.assertIn("比对建议", body)
        self.assertNotIn("采纳推荐", body)
        self.assertNotIn("OTHER", body)
        self.assertNotIn("无关内容", body)
        self.assertTrue(body.endswith("### 待评审的疑点\n\n无"))
        docs["NET"]["assessment"]["causal_questions"] = ["本地疑点和未脱敏的原句"]
        body = render_brief(cases, docs)
        self.assertIn("NET · 已经人工确认", body)
        self.assertNotIn("本地疑点", body)
        with self.assertRaises(ValueError):
            render_brief(cases, {"MEM": docs["MEM"]})
        docs["NET"]["human_decision_valid"] = False
        with self.assertRaises(ValueError):
            render_brief(cases, docs)

    def test_brief_uses_shown_recommendation_even_when_classification_matches_decision(self):
        doc = {"assessment": {"proposed_novelty": "new_pattern", "rationale": "仅技术比对"},
               "assessment_id": "id", "content_binding": {"sha256": "digest"},
               "provenance": {"snapshot_authoritative": True}}
        shown = {"decision": "defer", "candidate_case": None, "reason": "缺少故障日志"}
        args = ("new_pattern", None, "owner", "本地备注")
        doc, _ = apply_decision(doc, *args, recommendation=shown, override_reason="用户确认复现")
        self.assertTrue(doc["human_decision"]["overrides_agent"])
        self.assertFalse(apply_decision(doc, *args)[1])
        case = {"id": "NET", "is_new": True, "content_sha256": "digest"}
        body = render_brief([case], {"NET": doc})
        self.assertIn("原推荐暂缓。缺少故障日志。用户改判，最终选择新增独立案例", body)
        self.assertIn("用户确认复现", body)
        for private in ("本地备注", "仅技术比对", "采纳推荐"):
            self.assertNotIn(private, body)



def prepare_record_inputs(base):
    repo = init_repo(base / "repo")
    write_case(repo, "knowledge/inference/vllm-ascend/interrupt/CASE-LINK.yaml",
               cid="CASE-LINK", title="HCCL timeout caused by link down",
               symptoms=("HCCL timeout", "link down"),
               root_cause="network link failure", fix="restore link", tags=("hccl", "link"))
    write_case(repo, "knowledge/inference/vllm-ascend/interrupt/CASE-OOM.yaml",
               cid="CASE-OOM", title="KV cache OOM", symptoms=("out of memory",),
               root_cause="cache too large", fix="reduce cache", tags=("oom",))
    make_index(repo)
    meta_doc = snapshot_meta(repo)
    meta = write_json(base / "meta.json", meta_doc)
    draft = write_draft(repo, key="draft-a", cid="DRAFT-A",
                        title="网络链路故障导致 HCCL 超时",
                        symptoms=("HCCL timeout", "interconnect interruption"),
                        root_cause="link failure", fix="restore link", tags=("hccl",))
    work = base / "work.json"
    p = run_py(repo, "scripts/groom_candidates.py", "--snapshot", str(meta),
               "--draft", str(draft), "--out", str(work), "--top", "2")
    if p.returncode:
        raise AssertionError(p.stdout + p.stderr)
    return repo, meta_doc, draft, work


class _RecordBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="groom-rec-base-")
        cls.addClassCleanup(tmp.cleanup)
        cls.template, cls.snapshot, cls.source_draft, cls.source_work = prepare_record_inputs(Path(tmp.name))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="groom-rec-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.repo = self.base / "repo"
        inbox = self.repo / "postmortems" / "inbox"
        self.draft = inbox / self.source_draft.name
        worktree = self.prepare_repo()

        # 工作单和快照含绝对路径。写入只指向本例目录，候选从指定快照读取。
        self.meta_doc = dict(self.snapshot, repo=str(self.repo), inbox=str(inbox),
                             worktree=str(worktree))
        self.meta = write_json(self.base / "meta.json", self.meta_doc)
        work = json.loads(self.source_work.read_text(encoding="utf-8"))
        work["snapshot"]["worktree"] = str(worktree)
        self.order = work["orders"][0]
        self.order["draft"]["case_file"] = str(self.draft)
        self.order["work_order_id"] = work_order_id(self.order)
        self.work = write_json(self.base / "work.json", work)
        self.results = self.base / "results"
        self.results.mkdir()
        self.key = self.order["draft"]["draft_key"]
        self.gate = ("scripts/verify_case_draft.py", "--gate", str(self.draft))
        self.approve = ("scripts/groom_decide.py", "--draft-key", self.key, "--decision", "new_pattern")
        self.marker = ("scripts/groom_record.py", "--pr-marker", "--draft-key", self.key)

    def prepare_repo(self):
        # 需要修改知识文件或独立派发时，连同 Git 历史一起复制。
        shutil.copytree(self.template, self.repo)
        return self.repo

    def prepare_orders(self, drafts, *flags):
        if "--inline" in flags:
            self.prompt = copy_inline_prompt(self.repo)
        paths = [arg for draft in drafts for arg in ("--draft", str(draft))]
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--out", str(self.work), *paths, *flags)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        if "--inline" in flags:
            self.assertIn("message.txt", p.stdout)
        return json.loads(self.work.read_bytes())["orders"]

    # ---------------------------------------------------------------- helpers
    def result(self, overrides=None, all_high=True):
        overrides = overrides or {}
        comparisons = []
        for cand in self.order["candidates"]:
            cid = cand["id"]
            item = {
                "candidate_case": cid,
                "classification": "new_pattern",
                "confidence": "high" if all_high else "medium",
                "evidence": {"root_cause": "different", "mechanism": "different", "fix": "different"},
                "rationale": "根因与失效机制不同，不能合并",
                "review_required": False,
            }
            item.update(overrides.get(cid, {}))
            comparisons.append(item)
        return {
            "schema": "groom-result/v2",
            "draft_key": self.key,
            "work_order_id": work_order_id(self.order),
            "snapshot_commit": self.order["snapshot"]["commit"],
            "draft_sha256": self.order["draft"]["case_sha256"],
            "causal_review": causal_review(self.order),
            "candidate_ids": [c["id"] for c in self.order["candidates"]],
            "agent": {"id": "agent-test", "role": "comparator"},
            "comparisons": comparisons,
        }

    def write_result(self, doc, name=None):
        path = self.results / (name or f"{self.key}.result.json")
        write_json(path, doc)
        return path

    def run_record(self, *extra):
        return run_py(Path(self.meta_doc["worktree"]), "scripts/groom_record.py",
                      "--snapshot", str(self.meta), "--work-orders", str(self.work),
                      "--results-dir", str(self.results), *extra)

    def sidecar(self):
        return assessment_path(self.repo / "postmortems" / "inbox", self.key)

    def load_sidecar(self):
        import yaml
        return yaml.safe_load(self.sidecar().read_text(encoding="utf-8"))


class AgentJsonTest(_RecordBase):
    """JSON 用例共用真实候选快照，每条用例各自写草稿、评估和结果。"""

    def prepare_repo(self):
        self.draft.parent.mkdir(parents=True)
        # 临时目录也可能位于其他 Git 仓库内，防止评估写入外层仓库的 inbox。
        git(self.repo, "init", "-q", "-b", "main")
        self.draft.write_bytes(self.source_draft.read_bytes())
        return self.template

    def test_fenced_agent_json_is_accepted(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            "下面是结果：\n```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\n以上。\n",
            encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.load_sidecar()["assessment"]["proposed_novelty"], "new_pattern")

    def test_prose_mentions_are_not_treated_as_json_values(self):
        data = self.result()
        for prose in ("Compared 6 candidates.",
                      'Result for "draft-a":',
                      "The classification is untrue."):
            with self.subTest(prose=prose):
                (self.results / f"{self.key}.result.json").write_text(
                    prose + "\n```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\n",
                    encoding="utf-8")
                p = self.run_record()
                self.assertEqual(p.returncode, 0, prose + "\n" + p.stdout + p.stderr)

    def test_two_independent_json_objects_are_rejected(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            json.dumps(data, ensure_ascii=False) + "\n" +
            json.dumps({"draft_key": self.key, "overall": "ambiguous"}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("多个 JSON", p.stdout + p.stderr)

    def test_fenced_result_plus_standalone_null_is_rejected(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            "```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\nnull\n",
            encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("多个 JSON", p.stdout + p.stderr)

    def test_multiline_correction_is_rejected(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            json.dumps(data, ensure_ascii=False) + "\nCorrection:\n" +
            json.dumps({"draft_key": self.key, "overall": "ambiguous"}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("多个 JSON", p.stdout + p.stderr)

    def test_second_malformed_fence_is_rejected(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            "```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\n"
            "```json\n{\"draft_key\": \n```\n",
            encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("多个 JSON 围栏", p.stdout + p.stderr)

    def test_second_result_with_surrounding_prose_is_rejected(self):
        data = self.result()
        second = json.dumps({"draft_key": self.key, "overall": "ambiguous"},
                            ensure_ascii=False)
        for outside in ("Some explanation.\nnull\n",
                        "null\nSome explanation.\n",
                        second + "\nEnd of response.\n"):
            with self.subTest(outside=outside):
                (self.results / f"{self.key}.result.json").write_text(
                    "```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\n" + outside,
                    encoding="utf-8")
                p = self.run_record()
                self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
                self.assertIn("多个 JSON", p.stdout + p.stderr)

    def test_multiline_second_object_with_surrounding_prose_is_rejected(self):
        data = self.result()
        second = json.dumps({"draft_key": self.key, "overall": "ambiguous"},
                            ensure_ascii=False, indent=2)
        (self.results / f"{self.key}.result.json").write_text(
            json.dumps(data, ensure_ascii=False) + "\nSome explanation.\n" +
            second + "\nEnd of response.\n", encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("多个 JSON", p.stdout + p.stderr)

    def test_standalone_json_string_after_fence_is_rejected(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            "```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\n\"ambiguous\"\n",
            encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("多个 JSON", p.stdout + p.stderr)

    def test_unclosed_second_fence_is_rejected(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            "```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\n"
            "```json\n{\"draft_key\": \"x\", \"overall\":\n",
            encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("围栏未闭合", p.stdout + p.stderr)

    def test_multiple_json_values_are_rejected(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            "```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\n"
            'Correction: {"draft_key": "' + self.key + '", "overall": "ambiguous"}\n',
            encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("多个 JSON", p.stdout + p.stderr)

    def test_object_plus_null_is_rejected(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            json.dumps(data, ensure_ascii=False) + "\nCorrection: null\n",
            encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("多个 JSON", p.stdout + p.stderr)

    def test_two_fenced_values_are_rejected(self):
        data = self.result()
        (self.results / f"{self.key}.result.json").write_text(
            "```json\n" + json.dumps(data, ensure_ascii=False) + "\n```\n"
            "```json\nnull\n```\n", encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("多个 JSON", p.stdout + p.stderr)

    def test_no_json_reports_clear_error(self):
        (self.results / f"{self.key}.result.json").write_text(
            "this is not json at all\n", encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("没有找到 JSON", p.stdout + p.stderr)

    def test_top_level_list_is_reported_not_crash(self):
        (self.results / f"{self.key}.result.json").write_text("[]", encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("顶层必须是 JSON 对象", p.stdout + p.stderr)


class RecordTest(_RecordBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        git(cls.template, "repack", "-adq")

    def prepare(self, *flags):
        self.order, = self.prepare_orders([self.draft], *flags)
        self.inputs = self.work.parent / "agents" / self.order["work_order_id"]
        return self.order

    def record(self, result):
        self.write_result(result)
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stderr)
        return self.load_sidecar()

    def review(self, verdict="insufficient", **fields):
        result = self.result()
        header = {k: result[k] for k in ("draft_key", "work_order_id", "snapshot_commit", "draft_sha256")}
        write_json(self.results / f"{self.key}.review.json", dict(header, verdict=verdict, **fields))
        return self.record(result)

    def test_numbered_evidence_is_rebuilt_from_bound_originals(self):
        source = self.draft.with_name("draft-a.md")
        source.write_text("HCCL timeout\n端口掉线\n恢复端口后复测通过", encoding="utf-8")
        order = self.prepare("--inline")
        packet = json.loads((self.inputs / "input.json").read_bytes())
        self.assertEqual(packet["sources"][source.name]["2"], "端口掉线")
        for i, summary in enumerate(packet["candidates"], 1):
            self.assertNotIn("fix", summary)
            detail = json.loads((self.inputs / f"{i}.json").read_bytes())
            self.assertEqual({**summary, **detail["candidate"]}, order["candidates"][i - 1])
        doc = self.result()
        for item in doc["comparisons"]:
            del item["evidence"]["fix"]  # 摘要里没有候选修复
        review = doc["causal_review"]
        for i, item in enumerate([*review["links"], review["fix_effect"]]):
            del item["quote"], item["source"]
            item["source_ref"] = min(i + 1, 3)
        saved = self.record(doc)
        self.assertTrue(saved["promotion_gate"]["allowed"])
        links = saved["assessment"]["causal_review"]["links"]
        self.assertEqual((links[1]["source"], links[1]["quote"]), (source.name, "端口掉线"))
        self.assertEqual(run_py(self.repo, *self.approve).returncode, 0)
        review["links"][1]["source_ref"] = 999
        saved = self.record(doc)
        self.assertTrue(saved["assessment"]["quote_issues"])
        self.assertNotEqual(run_py(self.repo, *self.approve).returncode, 0)
        source.write_text("后来核实为误报", encoding="utf-8")
        self.assertEqual(self.run_record().returncode, 2)

    def test_split_followup_binds_both_raw_turns_and_keeps_causal_block(self):
        order = self.prepare("--inline")
        ident = order["work_order_id"]
        result = inline_result(order)
        item = result["comparisons"].pop()
        first = write_json(self.base / "first.json", {"work_order_id": ident, "need_details": [1],
                                                       "comparisons": [item]})
        reply = run_py(self.repo, "scripts/groom_record.py", "--prepare-followup", str(first),
                       "--draft-key", self.key, "--work-orders", str(self.work), "--results-dir", str(self.results))
        self.assertEqual(reply.returncode, 0, reply.stderr)
        self.assertIn("本轮清单 [1]", reply.stdout)
        detail = json.loads((self.inputs / "1.json").read_bytes())
        self.assertIn(detail["detail_ref"], reply.stdout.splitlines()[-1])
        saved = self.results / "requests" / ident / "first.json"
        self.assertEqual(saved.read_bytes(), first.read_bytes())
        result["causal_review"]["coverage"]["omissions"] = ["缺少分支条件"]
        result["comparisons"][0]["detail_ref"] = detail["detail_ref"]
        path = self.write_result(result)
        doc = self.record(result)
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "causal-review-required")
        self.assertEqual(doc["provenance"]["result_sha256"],
                         [hashlib.sha256(p.read_bytes()).hexdigest() for p in (first, path)])
        self.assertEqual(self.record(result)["assessment_id"], doc["assessment_id"])
        saved.write_bytes(saved.read_bytes() + b" ")
        self.assertNotEqual(self.record(result)["assessment_id"], doc["assessment_id"])
        saved.unlink()
        self.assertEqual(self.run_record().returncode, 2)

    def test_followup_keeps_exclusions_separate_from_unverified_claims(self):
        order = self.prepare("--inline")
        result = inline_result(order)
        items = result["comparisons"]
        items[1]["detail_ref"] = json.loads((self.inputs / "2.json").read_bytes())["detail_ref"]
        self.assertTrue(self.record(result)["promotion_gate"]["allowed"])
        items[0].update(evidence=dict.fromkeys(VALID_AXES, "different"), rationale="修复也不同")
        path = self.write_result(result)
        original = path.read_bytes()
        for _ in range(2):
            p = self.run_record("--json")
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            doc = self.load_sidecar()
            self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
            self.assertIn("未补读", str(doc["assessment"]["review_reasons"]))
            self.assertNotIn("修复也不同", str(doc["assessment"]))
            self.assertEqual(path.read_bytes(), original)

    def test_early_inline_decision_reports_the_missing_detail_then_accepts_one_reply(self):
        order = self.prepare("--inline")
        messages = (self.inputs / "message.txt").read_text(encoding="utf-8")
        packet = json.loads((self.inputs / "input.json").read_bytes())
        idx = next(i for i, c in enumerate(order["candidates"], 1) if c["id"] == "CASE-LINK")
        file = self.inputs / f"{idx}.json"
        raw = file.read_text(encoding="utf-8")
        detail = json.loads(raw)
        self.assertEqual(packet["detail_chars"][idx - 1], len(raw))
        self.assertIn("[1,2]", detail["reply"])
        self.assertNotIn(detail["detail_ref"], messages)
        self.assertNotIn(detail["detail_ref"], str(packet))
        self.assertNotIn("fix", packet["candidates"][idx - 1])
        self.assertEqual(detail["candidate"]["fix"], "restore link")
        result = inline_result(order)
        items = result["comparisons"]
        target = items[idx - 1]
        target.update(classification="variant", confidence="medium", rationale="相同机制，触发条件不同",
                      evidence=dict.fromkeys(VALID_AXES, "unknown"))
        target["evidence"].update(root_cause="same", mechanism="same", trigger="different")
        self.write_result(result)
        p = self.run_record("--json")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        row = json.loads(p.stdout)["drafts"][0]
        self.assertEqual(row["need_details"], [idx])
        self.assertEqual(row["gate"]["blocked_reason"], "invalid-result")
        self.assertFalse(self.load_sidecar()["assessment_id"])
        self.assertIn('{"need_details":[' + str(idx) + ']}', self.run_record().stdout)
        target.update(detail_ref=detail["detail_ref"])
        target["evidence"]["fix"] = "same"
        doc = self.record(result)
        self.assertEqual(doc["assessment"]["candidate_case"], "CASE-LINK")
        self.assertEqual(doc["assessment"]["proposed_novelty"], "variant")
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        file.write_text(raw + " ", encoding="utf-8")
        self.assertEqual(self.run_record().returncode, 2)
        self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "binding-mismatch")

    def test_inline_message_and_raw_result_preserve_evidence_and_review_summary(self):
        source = self.draft.with_name("draft-a.md")
        source.write_text("原始记录" * 900 + "链路恢复后复测通过", encoding="utf-8")
        order = self.prepare("--inline")
        ident = order["work_order_id"]
        folder = self.inputs
        msg = (folder / "message.txt").read_text(encoding="utf-8")
        self.assertTrue(msg.endswith("\nEND_INPUT\n"))
        view = (folder / "read.txt").read_text(encoding="utf-8")
        self.assertTrue(all(len(line.encode("utf-16-le")) <= 3600 for line in view.splitlines()))
        self.assertEqual(view.replace("\n", ""), msg.replace("\n", ""))
        self.assertIn("独立判断", msg)
        self.assertIn("GROOM_LOOKUP", msg)
        self.assertIn("否则禁止调用任何工具", msg)
        self.assertIn("不能把新路径当作来源键", msg)
        self.assertNotIn(str(self.repo), msg)
        self.assertNotIn("独立复核 agent 提示词", msg)
        data = json.loads(msg.split("\nBEGIN_INPUT\n")[1].removesuffix("\nEND_INPUT\n"))
        self.assertEqual(data["case_refs"], ["verification.detail", "diagnosis.1.check", "diagnosis.1.expected"])
        self.assertNotEqual(work_order_id({**order, "inline_prompt_sha256": "other"}), ident)
        self.assertEqual(data["sources"][source.name], {"1": source.read_text(encoding="utf-8")})
        self.assertEqual(data["work_order_id"], ident)
        self.assertEqual([(n, c["id"]) for n, c in data["candidates"].items()],
                         [(str(n), c["id"]) for n, c in enumerate(order["candidates"], 1)])
        result = inline_result(order, source.name, "链路恢复后复测通过")
        review = result["causal_review"]
        del review["case_quote"]
        review["case_ref"] = "diagnosis.1.check"
        for link in review["links"]:
            del link["claim"]
            link["claim_ref"] = "all"
        review["links"][0]["claim_ref"] = "[1,2]"
        review["links"][1]["claim_ref"] = 1
        path = self.write_result(result)
        raw = path.read_bytes()
        # 更新技能后仍能核验此前派发的消息，校验时不依赖当前提示词。
        self.prompt.write_text("updated", encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("因果 0 引文 0", p.stdout)
        self.assertTrue(self.load_sidecar()["promotion_gate"]["allowed"])
        saved = self.load_sidecar()["assessment"]["causal_review"]
        self.assertEqual(saved["case_quote"], order["draft"]["diagnosis"][0]["check"])
        self.assertEqual([link["claim_ref"] for link in saved["links"]], [[1, 2], [1], [1]])
        self.assertEqual(path.read_bytes(), raw)

        # 沿用主干的推荐：不相关的弱候选不会让整稿重复复核。
        result["comparisons"][-1]["confidence"] = "medium"
        result["comparisons"][-1]["rationale"] = "仅保留在本地记录的理由"
        self.write_result(result)
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("new_pattern/high allow", p.stdout)
        self.assertNotIn("仅保留在本地记录的理由", p.stdout)
        result["comparisons"][0]["confidence"] = "medium"
        self.write_result(result)
        p = self.run_record()
        self.assertIn("new_pattern/medium pending-human-review", p.stdout)
        doc = self.load_sidecar()
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertIn(order["candidates"][-1]["id"], doc["assessment"]["review_reasons"][0])
        self.assertIn(doc["assessment"]["review_reasons"][0], p.stdout)
        self.assertNotIn("仅保留在本地记录的理由", p.stdout)

        (folder / "message.txt").write_bytes(("changed" + msg).encode("utf-8"))
        self.assertEqual(self.run_record().returncode, 2)
        self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "binding-mismatch")

    def test_prepared_input_is_sufficient_for_record_and_cannot_override_source_changes(self):
        source = self.draft.with_name("draft-a.md")
        source.write_text("同一端口掉线导致超时。恢复链路后复测通过。", encoding="utf-8")
        self.prepare("--agent-inputs")
        path = self.inputs / "input.json"
        packet = json.loads(path.read_text(encoding="utf-8"))
        review = causal_review(packet, source.name, packet["sources"][source.name][0])
        for link in review["links"]:
            del link["claim"]
            link["claim_ref"] = [1]
        result = {**packet["header"], "causal_review": review, "rationale": "机制均不同",
                  "comparisons": [{"candidate_case": item["id"], "classification": "new_pattern",
                                   "confidence": "high", "rationale": "根因和机制都不同",
                                   "evidence": {"root_cause": "different", "mechanism": "different"}}
                                  for item in packet["candidates"]]}
        self.assertTrue(self.record(result)["promotion_gate"]["allowed"])
        source.write_text("现场更新了结论", encoding="utf-8")
        self.assertEqual(self.run_record().returncode, 2)
        self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "binding-mismatch")

    def test_prepared_files_and_candidate_order_are_bound_to_result(self):
        self.prepare("--agent-inputs")
        ident = self.order["work_order_id"]
        old = self.order.copy()
        old.pop("agent_input")
        self.assertNotEqual(work_order_id(old), ident)
        self.assertNotEqual(work_order_id(dict(self.order, candidates=self.order["candidates"][::-1])), ident)
        self.write_result(self.result())
        folder = self.inputs
        for name in ("input.json", "1.json"):
            with self.subTest(name=name):
                path = folder / name
                original = path.read_bytes()
                packet = json.loads(original)
                if name == "input.json":
                    packet["candidates"][0]["root_cause"] = "unrelated cause"
                else:
                    packet["candidate"]["diagnosis"] = ["unrelated check"]
                write_json(path, packet)
                self.assertEqual(self.run_record().returncode, 2)
                self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "binding-mismatch")
                path.write_bytes(original)
        self.assertEqual(self.run_record().returncode, 0)

    def test_closed_timeout_does_not_authorize_unsupported_disk_failure(self):
        import yaml
        data = yaml.safe_load(self.draft.read_text(encoding="utf-8"))
        case = data["cases"][0]
        case.update(title="HCCL timeout", symptoms=["HCCL timeout"], root_cause="磁盘已满",
                    fix="清理磁盘", source_session="timeout",
                    verification={"source": "investigation", "detail": "只观测到 HCCL timeout"})
        self.draft.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        (self.repo / "traces").mkdir(exist_ok=True)
        (self.repo / "traces" / "timeout.yaml").write_text(
            "status: resolved\nactive_case: null\n", encoding="utf-8")
        self.prepare()
        result = self.result()
        result["causal_review"]["links"][1].update(
            verdict="insufficient", reason="超时记录没有磁盘写满的证据")
        sidecar = self.record(result)
        self.assertEqual(sidecar["assessment"]["proposed_novelty"], "new_pattern")
        self.assertEqual(sidecar["promotion_gate"]["blocked_reason"], "causal-review-required")
        p = run_py(self.repo, *self.gate)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("没有磁盘写满的证据", p.stdout)
        p = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta),
                   "--decision-prompt")
        self.assertIn("没有磁盘写满的证据", p.stdout)
        self.assertNotIn("改判 variant", p.stdout)
        self.assertNotIn("同意建议：new_pattern", p.stdout)
        for decision in ("variant", "new_pattern", "defer", "reject", "covered"):
            p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                       "--decision", decision, "--candidate", "CASE-LINK", "--allow-unassessed")
            self.assertEqual(p.returncode, 3 if decision in ("variant", "new_pattern") else 0,
                             p.stdout + p.stderr)

    def test_quote_failure_has_its_own_gate_and_can_be_corrected_without_changing_the_draft(self):
        result = self.result()
        review = result["causal_review"]
        review["links"][0]["claim"] = "改写后的现象"
        original = self.draft.read_bytes()
        self.write_result(result)
        p = self.run_record("--report")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("quote-mismatch", p.stdout)
        self.assertNotIn("补全证据后重跑", p.stdout)
        doc = self.load_sidecar()
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "quote-mismatch")
        self.assertIsNone(doc["assessment"]["causal_level"])
        self.assertEqual(doc["assessment"]["causal_issues"], [])
        self.assertEqual(len(doc["assessment"]["quote_issues"]), 1)
        self.assertIn("causal_review: unverified", pr_marker(doc))
        prompt = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta), "--decision-prompt")
        self.assertIn("修正审核引文", prompt.stdout)
        self.assertNotIn("同意建议：new_pattern", prompt.stdout)
        p = run_py(self.repo, *self.approve)
        self.assertEqual(p.returncode, 3)
        self.assertIn("修正审核引文", p.stderr)
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 1)
        for link in review["links"]:
            del link["claim"]
            link["claim_ref"] = [1, 2] if link["field"] == "symptoms" else [1]
        fixed = self.record(result)
        self.assertNotEqual(doc["assessment_id"], fixed["assessment_id"])
        self.assertEqual(fixed["assessment"]["quote_issues"], [])
        self.assertTrue(fixed["promotion_gate"]["allowed"])
        self.assertEqual(run_py(self.repo, *self.approve).returncode, 0)
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 0)
        self.assertEqual(self.draft.read_bytes(), original)

    def test_bad_effect_quote_is_separate_from_real_omission(self):
        result = self.result()
        review = result["causal_review"]
        review["fix_effect"]["quote"] = "原文没有这条引文"
        review["coverage"]["omissions"] = ["未保留重试限制"]
        doc = self.record(result)
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "causal-review-required")
        self.assertEqual(doc["assessment"]["causal_issues"], ["草稿遗漏：未保留重试限制"])
        self.assertIn("修复效果", doc["assessment"]["quote_issues"][0])

    def test_excerpt_limit_visible_without_blocking_or_leaking_into_marker(self):
        result = self.result()
        limit = "只有脱敏复盘，未附原始 docx"
        result["causal_review"]["coverage"]["source_limits"] = [limit]
        self.write_result(result)
        p = self.run_record("--report")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(limit, p.stdout)
        doc = self.load_sidecar()
        self.assertTrue(doc["promotion_gate"]["allowed"])
        self.assertFalse(doc["assessment"]["review_required"])
        p = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta), "--decision-prompt")
        self.assertIn(limit, p.stdout)
        self.assertNotIn("补证后重跑", p.stdout)
        p = run_py(self.repo, *self.approve)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = run_py(self.repo, *self.marker)
        self.assertIn("causal_review: supported", p.stdout)
        self.assertNotIn(limit, p.stdout)

    def test_three_levels_keep_lower_priority_feedback_and_enforce_approval(self):
        order = self.prepare("--inline")
        result = inline_result(order)
        review = result["causal_review"]
        note = "保留了报错和发生时间，可补充日志检索词"
        review["links"][0].update(verdict="advisory", reason=note)
        doc = self.record(result)
        self.assertEqual(doc["assessment"]["causal_level"], "advisory")
        self.assertEqual(doc["assessment"]["causal_suggestions"], ["现象：" + note])
        self.assertEqual(doc["assessment"]["review_reasons"], [])
        self.assertFalse(doc["assessment"]["review_required"])
        self.assertTrue(doc["promotion_gate"]["allowed"])

        question = "故障时段一致，请确认两条告警是否属于同一端口"
        review["links"][1].update(verdict="needs_review", reason=question)
        doc = self.record(result)
        self.assertEqual(doc["assessment"]["causal_level"], "review")
        self.assertEqual(doc["assessment"]["causal_questions"], ["根因：" + question])
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 1)
        prompt = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta), "--decision-prompt")
        self.assertIn("[人工确认] 根因：" + question, prompt.stdout)
        self.assertIn("[仅提示] 现象：" + note, prompt.stdout)
        self.assertEqual(prompt.stdout.count(question), 1)
        self.assertIn("同意建议：new_pattern", prompt.stdout)
        self.assertEqual(run_py(self.repo, *self.approve).returncode, 0)
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 0)
        self.assertTrue(self.record(result)["promotion_gate"]["allowed"])

        review["links"][2].update(verdict="contradicted", reason="恢复步骤顺序与原文相反")
        doc = self.record(result)
        self.assertEqual(doc["assessment"]["causal_level"], "block")
        self.assertFalse(doc["human_decision_valid"])
        self.assertFalse(doc["promotion_gate"]["allowed"])
        self.assertEqual(run_py(self.repo, *self.approve).returncode, 3)
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 1)
        report = self.run_record("--report")
        for text in ("[强制拦截]", "[人工确认] 根因：" + question, "[仅提示] 现象：" + note):
            self.assertIn(text, report.stdout)

    def test_metric_summary_is_advisory_but_missing_action_branch_is_not(self):
        source = self.draft.with_name("draft-a.md")
        source.write_text("检查 SMART 计数：Reallocated_Sectors_Count、Offline_Uncorrectable。"
                          "有计数换盘，否则换背板", encoding="utf-8")
        for fix, level in (("有计数换盘，否则换背板", "advisory"), ("换背板", "review")):
            self.draft = write_draft(self.repo, key=self.key, cid="DRAFT-A", title="磁盘错误",
                                     root_cause="背板故障", fix=fix, symptoms=("SMART 无异常",))
            order = self.prepare("--inline")
            result = inline_result(order, source.name, "有计数换盘，否则换背板")
            doc = self.record(result)
            self.assertIn("Offline_Uncorrectable", str(order["evidence_questions"]))
            self.assertEqual(doc["assessment"]["causal_level"], level)
            self.assertIn("Offline_Uncorrectable", str(doc["assessment"]["causal_suggestions"]))
            self.assertEqual(doc["promotion_gate"]["allowed"], level == "advisory")
        self.assertIn("分支", str(doc["assessment"]["causal_questions"]))
        result["causal_review"]["coverage"]["omissions"] = ["遗漏有计数时换盘，会误换背板"]
        doc = self.record(result)
        self.assertEqual(doc["assessment"]["causal_level"], "block")
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "causal-review-required")
        self.assertEqual(run_py(self.repo, *self.approve).returncode, 3)

    def test_source_check_moves_supported_result_to_human_and_never_clears_a_gap(self):
        self.draft = write_draft(self.repo, key=self.key, cid="DRAFT-A", title="HCCL timeout",
                                 root_cause="不是硬件故障", fix="恢复链路", symptoms=("通信超时",))
        source = self.draft.with_name(self.key + ".md")
        source.write_text("未搜到 hardware error\n恢复链路后通信正常", encoding="utf-8")
        order = self.prepare("--inline")
        message = (self.inputs / "message.txt").read_text(encoding="utf-8")
        data = json.loads(message.split("\nBEGIN_INPUT\n")[1].removesuffix("\nEND_INPUT\n"))
        self.assertIn("独立排除依据", data["evidence_questions"][0])
        self.assertNotEqual(order["work_order_id"], work_order_id(dict(order, evidence_questions=[])))
        result = inline_result(order, source.name, "恢复链路后通信正常")
        review = result["causal_review"]
        review["evidence_questions"] = []  # 模型不能取消脚本从本地原文找出的疑点。
        review["links"][1]["verdict"] = "advisory"
        doc = self.record(result)
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertEqual(doc["assessment"]["causal_issues"], [])
        self.assertEqual(doc["assessment"]["review_reasons"][0], data["evidence_questions"][0])
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 1)
        # 旧版记录没有核对项。先重录同一份回答，不能直接补一个批准。
        del doc["assessment"]["evidence_questions"]
        write_json(self.sidecar(), doc)
        refused = run_py(self.repo, *self.approve)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("重新记录", refused.stderr)
        self.assertNotIn("补证", refused.stderr)
        self.record(result)
        self.assertEqual(run_py(self.repo, *self.approve).returncode, 0)
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 0)
        review["links"][1]["verdict"] = "insufficient"
        doc = self.record(result)
        self.assertFalse(doc["promotion_gate"]["allowed"])
        self.assertTrue(doc["assessment"]["causal_issues"])
        self.assertNotEqual(run_py(self.repo, *self.approve).returncode, 0)

    def test_source_uncertainty_needs_bound_human_decision(self):
        result = self.result()
        result["causal_review"]["links"][1].update(
            verdict="source_uncertain", reason="复盘只提出链路故障的可能性")
        doc = self.record(result)
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertEqual(doc["assessment"]["causal_issues"], [])
        self.assertIn("可能性", doc["assessment"]["review_reasons"][0])
        self.assertIn("causal_review: unverified", pr_marker(doc))
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 1)
        p = run_py(self.repo, *self.approve)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 0)
        self.assertIn("causal_review: supported", pr_marker(self.load_sidecar()))
        result["causal_review"]["links"][1]["reason"] = "复盘只有推测，未追溯端口"
        self.record(result)
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 1)
        self.assertIn("causal_review: unverified", pr_marker(self.load_sidecar()))

    def test_source_change_invalidates_work_order_approval_and_marker(self):
        source = self.draft.with_name("draft-a.md")
        source.write_text("端口掉线后出现 HCCL timeout", encoding="utf-8")
        self.prepare()
        result = self.result()
        result["causal_review"] = causal_review(self.order, source.name, "端口掉线")
        self.record(result)
        for cmd in (self.gate, self.approve, self.marker):
            p = run_py(self.repo, *cmd)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("causal_review: supported", p.stdout)
        self.assertNotIn("端口掉线", p.stdout)
        source.write_text("端口掉线是误报", encoding="utf-8")
        status = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta), "--json")
        row = json.loads(status.stdout)["drafts"][0]
        self.assertTrue(row["stale"])
        self.assertFalse(row["human_decision_valid"])
        self.assertFalse(row["gate"]["allowed"])
        self.assertEqual(row["fix_effect"], "效果待核对")
        for cmd in (self.gate, self.approve, self.marker):
            p = run_py(self.repo, *cmd)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("材料已变化", p.stdout + p.stderr)
        self.assertEqual(self.run_record().returncode, 2)
        self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "binding-mismatch")

    def test_missing_review_stops_external_draft(self):
        result = self.result()
        del result["causal_review"]
        self.assertFalse(self.record(result)["promotion_gate"]["allowed"])
        p = run_py(self.repo, *self.gate)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("缺少有效的单案例因果审核", p.stdout)

    def test_unregistered_original_cannot_authorize_a_claim(self):
        # 即使另一个文件确有这句话，未经登记的原件也不能直接授权入库。
        original = self.base / "incident.md"
        original.write_text("HCCL timeout after link down", encoding="utf-8")
        result = self.result()
        result["causal_review"] = causal_review(self.order, str(original), original.read_text(encoding="utf-8"))
        self.assertEqual(self.record(result)["promotion_gate"]["blocked_reason"], "quote-mismatch")

    def test_local_map_and_pointer_survive_gate_and_recheck_source_edits(self):
        pointer = self.draft.with_name("draft-a.md")
        pointer.write_text("# 原文见：https://example.org/issues/42", encoding="utf-8")
        src = self.draft.with_name("draft-a.sources.yaml")
        data = ("evidence_map:\n  port:\n    origin: 'issue #42 comment 6'\n"
                "    claim: link failure\n    quote: HCCL timeout after link down, restore link resolved it\n")
        src.write_text(data, encoding="utf-8")
        p = run_py(self.repo, "scripts/verify_case_draft.py", str(self.draft.parent))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.prepare()
        result = self.result()
        result["causal_review"] = causal_review(self.order, "map:port", "HCCL timeout after link down")
        result["causal_review"]["links"][2]["quote"] = "restore link resolved it"
        result["causal_review"]["fix_effect"]["quote"] = "restore link resolved it"
        self.write_result(result)
        self.assertEqual(self.run_record("--report").returncode, 0)
        self.assertEqual(self.load_sidecar()["assessment"]["causal_issues"], [])
        self.assertEqual(run_py(self.repo, *self.approve).returncode, 0)
        p = run_py(self.repo, *self.marker)
        self.assertEqual(p.returncode, 0)
        self.assertNotIn("restore link resolved it", p.stdout)
        self.assertNotIn("comment 6", p.stdout)
        self.assertIn("causal_schema: groom-causal/v2", p.stdout)
        src.write_text(data.replace("comment 6", "comment 7"), encoding="utf-8")
        self.assertEqual(run_py(self.repo, *self.marker).returncode, 3)
        self.assertEqual(run_py(self.repo, *self.approve).returncode, 3)
        self.assertEqual(self.run_record().returncode, 2)

    def test_reviewer_suggestion_alone_does_not_require_human_review(self):
        doc = self.review(verdict="confirm", issues=[], causal_issues=[], suggestions=["补充时间单位"])
        self.assertEqual(doc["assessment"]["causal_level"], "advisory")
        self.assertFalse(doc["assessment"]["review_required"])
        self.assertTrue(doc["promotion_gate"]["allowed"])

    def test_reviewer_can_raise_uncertainty_even_if_primary_supports_all_links(self):
        question = "链路中断是否影响了同一通信组仍属推测"
        doc = self.review(verdict="confirm", issues=[], causal_issues=[], source_question=question,
                          suggestions=["可以合并重复的日志说明"])
        self.assertEqual(doc["assessment"]["causal_level"], "review")
        self.assertEqual(doc["assessment"]["causal_suggestions"], ["复核：可以合并重复的日志说明"])
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertIn(question, doc["assessment"]["review_reasons"][0])
        self.assertIn("causal_review: unverified", pr_marker(doc))
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 1)
        p = run_py(self.repo, *self.approve)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(run_py(self.repo, *self.gate).returncode, 0)
        self.assertIn("causal_review: supported", pr_marker(self.load_sidecar()))

    def test_reviewer_must_distinguish_unreadable_evidence_from_candidate_doubt(self):
        reason = "支撑根因的必要段落无法核对"
        for gaps, doubts, question in (([], [], ""), ([], [], " "), ([reason], [], "")):
            doc = self.review(causal_issues=gaps, issues=doubts, source_question=question, rationale=reason)
            self.assertEqual(doc["promotion_gate"]["blocked_reason"], "causal-review-required")
            self.assertIn(reason, doc["assessment"]["causal_issues"][0])
            self.assertEqual(run_py(self.repo, *self.approve).returncode, 3)
        doc = self.review(issues=["候选环境无法比较"], causal_issues=[], rationale="仅判重不确定")
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertEqual(doc["assessment"]["causal_issues"], [])
        self.assertEqual(run_py(self.repo, *self.approve).returncode, 0)

    def test_reviewer_gaps_and_missing_causal_response_block_promotion(self):
        for fields in ({}, {"causal_issues": ["没有退出记录"]}):
            doc = self.review(issues=["无法确认中间环节"], **fields)
            self.assertEqual(doc["promotion_gate"]["blocked_reason"], "causal-review-required")
            self.assertTrue(doc["assessment"]["causal_issues"])
            p = run_py(self.repo, *self.approve)
            self.assertEqual(p.returncode, 3)
            p = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta), "--decision-prompt")
            self.assertIn("效果待核对", p.stdout)
            self.assertNotIn("效果已验证", p.stdout)

    def test_local_recheck_binds_original_report_and_limits_quarterly_changes(self):
        report = self.draft.parent / "draft-a.md"
        report.write_text("复盘原稿", encoding="utf-8")
        self.prepare()
        self.write_result(self.result())
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", "covered", "--candidate", "CASE-LINK")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        dest = self.repo / "postmortems/2026-Q4/draft-a.md"
        dest.parent.mkdir()
        dest.write_text("脱敏后的复盘", encoding="utf-8")
        commit_all(self.repo)
        cmd = ["scripts/groom_recheck.py", "--draft-key", self.key,
               "--base", self.meta_doc["commit"], "--head", "HEAD"]
        p = run_py(self.repo, *cmd)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        report.write_text("结论已改变", encoding="utf-8")
        p = run_py(self.repo, *cmd, "--pr-url", "https://github.com/owner/repo/pull/7")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("请重评", p.stderr)
        self.assertFalse((self.draft.parent / ".groom/pr-state.json").exists())
        report.write_text("复盘原稿", encoding="utf-8")
        (dest.parent / "other.md").write_text("无关复盘", encoding="utf-8")
        commit_all(self.repo)
        p = run_py(self.repo, *cmd)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("other.md", p.stderr)

    def test_variant_and_covered_can_share_a_target(self):
        import yaml
        self.write_result(self.result())
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", "variant", "--candidate", "CASE-LINK")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        inbox = self.draft.parent
        (inbox / "draft-b.case.yaml").write_bytes(self.draft.read_bytes())
        other = self.load_sidecar()
        other["draft"] = "draft-b"
        other["human_decision"]["decision"] = "covered"
        assessment_path(inbox, "draft-b").write_text(yaml.safe_dump(other), encoding="utf-8")
        dest = self.repo / "postmortems/2026-Q4/draft-b.md"
        dest.parent.mkdir()
        dest.write_text("另一份复盘", encoding="utf-8")
        case = self.repo / "knowledge/inference/vllm-ascend/interrupt/CASE-LINK.yaml"
        case.write_text(self.draft.read_text(encoding="utf-8").replace("DRAFT-A", "CASE-LINK"),
                        encoding="utf-8")
        commit_all(self.repo)
        cmd = ["scripts/groom_recheck.py", "--base", self.meta_doc["commit"], "--head", "HEAD",
               "--draft-key", "draft-b=CASE-LINK"]
        p = run_py(self.repo, *cmd, "--draft-key", "draft-a=CASE-LINK")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p = run_py(self.repo, *cmd)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("不授权", p.stdout + p.stderr)

    def test_duplicate_primary_result_fails_loudly(self):
        data = self.result()
        self.write_result(data)
        self.write_result(data, f"{self.key}-r2.result.json")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("第二份 primary", p.stdout + p.stderr)
        self.assertIn(self.key, p.stdout + p.stderr)

    # ---------------------------------------------------------------- cases
    def test_high_confidence_covered_is_review_required_not_decided(self):
        target = self.order["candidates"][0]["id"]
        self.write_result(self.result({target: {
            "classification": "covered", "confidence": "high",
            "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"},
            "rationale": "同一根因、同一修复机制",
        }}))
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = self.load_sidecar()
        a = doc["assessment"]
        self.assertEqual(a["proposed_novelty"], "covered")
        self.assertEqual(a["candidate_case"], target)
        self.assertTrue(a["review_required"])
        self.assertIn(target, a["review_reasons"][0])
        self.assertIn("覆盖", a["review_reasons"][0])
        self.assertEqual((a["causal_issues"], a["quote_issues"]), ([], []))
        self.assertIsNone(doc["human_decision"])
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertEqual(doc["provenance"]["compared_against_commit"], self.meta_doc["commit"])

    def test_all_new_pattern_high_needs_no_agent_review(self):
        self.write_result(self.result())
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["proposed_novelty"], "new_pattern")
        self.assertFalse(a["review_required"])
        self.assertEqual(a["review_reasons"], [])
        self.assertIsNone(self.load_sidecar()["promotion_gate"]["blocked_reason"])

    def test_contradiction_does_not_force_a_merge(self):
        target = self.order["candidates"][0]["id"]
        self.write_result(self.result({target: {"classification": "covered", "confidence": "medium"}}))
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["proposed_novelty"], "new_pattern")
        self.assertIsNone(a["candidate_case"])
        self.assertTrue(a["review_required"])

    def test_conflicting_high_merges_keep_a_confirmable_target(self):
        ids = [c["id"] for c in self.order["candidates"]]
        self.assertGreaterEqual(len(ids), 2)
        overrides = {cid: {"classification": "covered", "confidence": "high",
                           "rationale": f"{cid} 记录了链路中断与超时",
                           "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}}
                     for cid in ids}
        self.write_result(dict(self.result(overrides), candidate_case=ids[1]))
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p = run_py(self.repo, "scripts/groom_status.py", "--json")
        row = json.loads(p.stdout)["drafts"][0]
        self.assertEqual(row["proposed_novelty"], "covered")
        self.assertEqual(row["candidate_case"], ids[1])
        self.assertIn(ids[1], row["rationale"])
        self.assertTrue(row["ambiguous"])
        self.assertIn(ids[0], row["uncertainties"][0]["reason"])
        self.assertIn(ids[1], row["uncertainties"][0]["impact"])
        self.assertFalse(row["gate"]["allowed"])
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", "covered", "--candidate", ids[1])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = self.load_sidecar()
        self.assertTrue(doc["promotion_gate"]["allowed"])
        self.assertFalse(doc["human_decision"]["overrides_agent"])
        self.assertTrue(doc["assessment"]["ambiguous"])

    def test_missing_candidate_invalidates_the_whole_assessment(self):
        doc = self.result()
        doc["comparisons"] = doc["comparisons"][:1]     # 漏掉其余候选
        self.write_result(doc)
        p = self.run_record("--report")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertIsNone(a["causal_level"])
        self.assertEqual(a["causal_issues"], [])
        self.assertNotIn("强制拦截", p.stdout)
        self.assertIn("请核对工作单和审核结果", p.stdout)
        self.assertEqual(a["proposed_novelty"], "ambiguous")
        self.assertIn("未覆盖", a["rationale"])
        self.assertIsNone(self.load_sidecar()["assessment_id"])
        self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "invalid-result")
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", "new_pattern")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("human_decision: pending", pr_marker(self.load_sidecar()))

    def test_unknown_candidate_id_is_rejected(self):
        doc = self.result()
        doc["comparisons"][0]["candidate_case"] = "NOT-IN-WORK-ORDER"
        self.write_result(doc)
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["proposed_novelty"], "ambiguous")

    def test_reviewer_challenge_forces_ambiguous(self):
        self.write_result(self.result({self.order["candidates"][0]["id"]: {
            "classification": "covered", "confidence": "high",
            "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}}}))
        write_json(self.results / f"{self.key}.review.json", {
            "schema": "groom-review/v2", "draft_key": self.key,
            "work_order_id": work_order_id(self.order),
            "snapshot_commit": self.order["snapshot"]["commit"],
            "draft_sha256": self.order["draft"]["case_sha256"],
            "agent": {"id": "reviewer-1"},
            "verdict": "challenge", "false_merge_risk": True,
            "causal_issues": [],
            "issues": ["症状相同但根因不同：一个是链路，一个是端口"],
            "rationale": "证据不足",
        })
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = self.load_sidecar()
        self.assertEqual(doc["assessment"]["proposed_novelty"], "new_pattern")
        self.assertTrue(doc["assessment"]["ambiguous"])
        self.assertIn("链路", doc["assessment"]["uncertainties"][0]["reason"])
        self.assertIn("端口", doc["assessment"]["rationale"])

    def test_rerun_is_idempotent(self):
        self.write_result(self.result())
        self.assertEqual(self.run_record().returncode, 0)
        before = self.sidecar().read_bytes()
        p = self.run_record()
        self.assertEqual(p.returncode, 0)
        self.assertIn("未变 1", p.stdout)
        self.assertEqual(self.sidecar().read_bytes(), before)

    def test_replaying_legacy_medium_result_preserves_file_and_history(self):
        self.write_result(self.result(all_high=False))
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        reason = doc["assessment"]["review_reasons"][0]
        doc["assessment"]["review_reasons"] = []
        write_json(self.sidecar(), doc)
        before = self.sidecar().read_bytes()
        p = self.run_record("--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        summary = json.loads(p.stdout)
        self.assertEqual(summary["unchanged"], [self.key])
        self.assertEqual(summary["drafts"][0]["assessment"]["review_reasons"], [reason])
        self.assertEqual(self.sidecar().read_bytes(), before)

        # 非自动生成的差异仍须识别。
        doc["assessment"]["review_reasons"] = ["原有问题", reason]
        write_json(self.sidecar(), doc)
        p = self.run_record("--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["written"], [self.key])

    def test_human_decision_survives_agent_rerun(self):
        target = self.order["candidates"][0]["id"]
        self.write_result(self.result({target: {"classification": "covered", "confidence": "high",
                                               "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}}}))
        self.assertEqual(self.run_record().returncode, 0)
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", "covered", "--candidate", target, "--by", "owner-a",
                   "--note", "同一根因")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.load_sidecar()["human_decision"]["decision"], "covered")

        # 重跑 agent（结论改成 new_pattern）不得覆盖人决定
        self.write_result(self.result())
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        self.assertEqual(doc["human_decision"]["decision"], "covered")
        self.assertEqual(doc["human_decision"]["by"], "owner-a")
        self.assertEqual(doc["review_state"], "revalidation-needed")
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "approval-stale")

    def test_human_decision_history_survives_record_rerun(self):
        target = self.order["candidates"][0]["id"]
        self.write_result(self.result({target: {"classification": "covered", "confidence": "high",
                                               "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}}}))
        self.assertEqual(self.run_record().returncode, 0)
        for decision, candidate, by in (("covered", target, "owner-a"),
                                        ("new_pattern", None, "owner-b")):
            cmd = [sys.executable, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", decision, "--by", by, "--note", "history test"]
            if candidate:
                cmd += ["--candidate", candidate]
            p = run_py(self.repo, *cmd[1:])
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        before = self.load_sidecar().get("human_decision_history") or []
        self.assertEqual(len(before), 1)
        self.assertEqual(before[0]["decision"], "covered")

        self.write_result(self.result())  # 重跑 agent，结论改成 new_pattern
        self.assertEqual(self.run_record().returncode, 0)
        after = self.load_sidecar().get("human_decision_history") or []
        self.assertEqual(after, before)

    def test_offline_snapshot_blocks_promotion(self):
        meta = write_json(self.base / "offline-meta.json",
                          snapshot_meta(self.repo, authoritative=False, fresh=False))
        self.write_result(self.result())
        p = run_py(self.repo, "scripts/groom_record.py", "--snapshot", str(meta),
                   "--work-orders", str(self.work), "--results-dir", str(self.results))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = self.load_sidecar()
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "stale-snapshot")
        self.assertTrue(doc["provenance"]["snapshot_fresh"] is False)

        self.assertIsNone(doc["assessment_id"])
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", "new_pattern")
        self.assertNotEqual(p.returncode, 0)

    def test_missing_result_or_failed_review_cannot_be_approved(self):
        for failed_review in (False, True):
            if failed_review:
                self.write_result(self.result())
                self.write_result(dict(self.result(), verdict="error"), f"{self.key}.review.json")
            self.assertEqual(self.run_record().returncode, 2)
            doc = self.load_sidecar()
            self.assertIsNone(doc["assessment_id"])
            self.assertFalse(doc["promotion_gate"]["allowed"])
            self.assertFalse(doc["assessment"].get("ambiguous", False))

    def test_misbound_review_blocks_the_named_draft(self):
        self.write_result(self.result())
        review = dict(self.result(), draft_key="typo", verdict="challenge", issues=["根因不同"])
        self.write_result(review, f"{self.key}.review.json")
        self.assertEqual(self.run_record().returncode, 2)
        doc = self.load_sidecar()
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "binding-mismatch")
        self.assertIsNone(doc["assessment_id"])
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", "new_pattern")
        self.assertNotEqual(p.returncode, 0)

    def test_ambiguous_advice_can_be_overridden_and_submitted(self):
        target = self.order["candidates"][0]["id"]
        data = self.result({target: {
            "classification": "variant", "rationale": "同为链路中断，但恢复方式不同",
            "evidence": {"root_cause": "same", "mechanism": "same", "fix": "different"},
        }})
        data["uncertainties"] = [{"reason": "日志未记录端口号", "impact": "不同端口需分开记录",
                                  "question": "两个端口是否相同？"}]
        self.write_result(data)
        self.assertEqual(self.run_record().returncode, 0)
        invalid = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                         "--decision", "new_pattern", "--recommended", "variant",
                         "--recommendation-reason", "缺少目标")
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("--recommended-candidate", invalid.stderr)
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", "new_pattern", "--recommended", "variant",
                   "--recommended-candidate", target, "--recommendation-reason", "恢复方式不同",
                   "--override-reason", "现场已确认另一故障", "--note", "本地记录不公开")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = self.load_sidecar()
        self.assertTrue(doc["human_decision"]["overrides_agent"])
        path = self.repo / "knowledge/inference/vllm-ascend/interrupt/FINAL.yaml"
        path.write_text(self.draft.read_text(encoding="utf-8").replace("DRAFT-A", "FINAL"),
                        encoding="utf-8")
        commit_all(self.repo, "promote")
        base = self.meta_doc["commit"]
        p = run_py(self.repo, "scripts/groom_brief.py", "--base", base, "--draft-key", f"{self.key}=FINAL")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for phrase in ("FINAL", target, "恢复方式不同", "最终选择新增独立案例", "现场已确认另一故障",
                       "日志未记录端口号", "不同端口需分开记录", "两个端口是否相同？"):
            self.assertIn(phrase, p.stdout)
        for private in ("groom-assessment", "human_decision", "本地记录不公开", doc["assessment_id"],
                        doc["content_binding"]["sha256"]):
            self.assertNotIn(private, p.stdout)
        # 只传本地草稿键。复核和开单后登记都不读取审核简报或 PR 正文。
        check = ["scripts/groom_recheck.py", "--base", base, "--head", "HEAD",
                 "--draft-key", f"{self.key}=FINAL"]
        p = run_py(self.repo, *check)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        url = "https://github.com/owner/repo/pull/7"
        p = run_py(self.repo, *check, "--pr-url", url)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        from pr_status import load_ledger
        entry = load_ledger(self.repo)["prs"][self.key]
        self.assertEqual(entry["groom"]["case_id"], "FINAL")
        self.assertEqual(entry["url"], url)
        self.assertNotIn("body", entry)
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                   "--decision", "covered", "--candidate", target)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("前进", p.stderr)

    def test_corrupt_sidecar_is_backed_up_not_lost(self):
        self.sidecar().parent.mkdir(parents=True, exist_ok=True)
        self.sidecar().write_text("not: [valid", encoding="utf-8")
        self.write_result(self.result())
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        backups = list(self.sidecar().parent.glob("*.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertTrue(self.sidecar().exists())
        self.assertIn("proposed_novelty", self.load_sidecar()["assessment"])

    def test_interrupted_tmp_file_is_ignored(self):
        self.write_result(self.result())
        self.assertEqual(self.run_record().returncode, 0)
        tmp = self.sidecar().with_suffix(self.sidecar().suffix + ".dead.tmp")
        tmp.write_text("half written", encoding="utf-8")
        p = self.run_record()
        self.assertEqual(p.returncode, 0)
        # 半份 tmp 不参与读取、也不影响正式状态；正式文件仍是完整 YAML
        self.assertEqual(tmp.read_text(encoding="utf-8"), "half written")
        self.assertIn("proposed_novelty", self.load_sidecar()["assessment"])

    def test_pr_marker_has_provenance(self):
        target = self.order["candidates"][0]["id"]
        self.write_result(self.result({target: {"classification": "covered", "confidence": "high",
                                               "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}}}))
        self.assertEqual(self.run_record().returncode, 0)
        p = run_py(self.repo, "scripts/groom_record.py", "--snapshot", str(self.meta),
                   "--pr-marker", "--draft-key", self.key)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("assessed_commit:", p.stdout)
        self.assertIn(self.meta_doc["commit"], p.stdout)
        self.assertIn("proposed_novelty: covered", p.stdout)
        self.assertIn("human_decision: pending", p.stdout)

    def test_pr_marker_includes_target_ref_from_sidecar(self):
        doc = {
            "draft": "draft-a",
            "assessment": {"proposed_novelty": "covered", "review_required": False},
            "human_decision": {},
            "content_binding": {"sha256": "c" * 64},
            "assessment_id": "a" * 64,
            "provenance": {"compared_against_commit": "b" * 40,
                           "target_ref": "refs/remotes/mirror/main"},
        }
        out = pr_marker(doc)
        self.assertIn("target_ref: refs/remotes/mirror/main\n", out)
        doc["provenance"].pop("target_ref")
        self.assertNotIn("target_ref:", pr_marker(doc))


if __name__ == "__main__":
    unittest.main()
