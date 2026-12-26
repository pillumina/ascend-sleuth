"""Groom 记录：校验、保守聚合、人机分家、幂等、损坏恢复、provenance。"""

import json
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tests.groom_fixtures import (  # noqa: E402
    init_repo, legacy_order, make_index, run_py, snapshot_meta, write_case, write_draft, write_json,
)
from groom_common import assessment_path, update_assessment, work_order_id  # noqa: E402
from groom_record import pr_marker  # noqa: E402


class RecordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groom-rec-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = init_repo(self.base / "repo")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-LINK.yaml",
                   cid="CASE-LINK", title="HCCL timeout caused by link down",
                   symptoms=("HCCL timeout", "link down"),
                   root_cause="network link failure", fix="restore link", tags=("hccl", "link"))
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-OOM.yaml",
                   cid="CASE-OOM", title="KV cache OOM", symptoms=("out of memory",),
                   root_cause="cache too large", fix="reduce cache", tags=("oom",))
        make_index(self.repo)
        self.meta_doc = snapshot_meta(self.repo)
        self.meta = write_json(self.base / "meta.json", self.meta_doc)
        self.draft = write_draft(self.repo, key="draft-a", cid="DRAFT-A",
                                 title="网络链路故障导致 HCCL 超时",
                                 symptoms=("HCCL timeout", "interconnect interruption"),
                                 root_cause="link failure", fix="restore link", tags=("hccl",))
        self.work = self.base / "work.json"
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--draft", str(self.draft), "--out", str(self.work), "--top", "2")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.order = json.loads(self.work.read_text(encoding="utf-8"))["orders"][0]
        self.results = self.base / "results"
        self.results.mkdir()
        self.key = self.order["draft"]["draft_key"]

    # ---------------------------------------------------------------- helpers
    def result(self, overrides=None, all_high=True, legacy=True):
        if legacy and self.order["schema"] != "groom-work-order/v1":
            self.order = legacy_order(self.work)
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
            "candidate_ids": [c["id"] for c in self.order["candidates"]],
            "agent": {"id": "agent-test", "role": "comparator"},
            "comparisons": comparisons,
        }

    def write_result(self, doc, name=None):
        path = self.results / (name or f"{self.key}.result.json")
        write_json(path, doc)
        return path

    def run_record(self, *extra):
        return run_py(self.repo, "scripts/groom_record.py", "--snapshot", str(self.meta),
                      "--work-orders", str(self.work), "--results-dir", str(self.results), *extra)

    def sidecar(self):
        return assessment_path(self.repo / "postmortems" / "inbox", self.key)

    def load_sidecar(self):
        import yaml
        return yaml.safe_load(self.sidecar().read_text(encoding="utf-8"))

    def write_sidecar(self, doc):
        import yaml
        self.sidecar().write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
                                  encoding="utf-8")

    def legacy_decide(self, decision, candidate=None, by="owner-a", note="历史决定"):
        """构造旧格式授权，仅用于验证兼容读取；新流程不再写这种授权。"""
        doc = self.load_sidecar()
        assessment = doc["assessment"]
        previous = doc.get("human_decision")
        history = list(doc.get("human_decision_history") or [])
        if previous:
            history.append(previous)
        doc["human_decision_history"] = history
        doc["human_decision"] = {
            "decision": decision, "candidate_case": candidate, "by": by,
            "decided_at": "2026-11-01T10:00:00+08:00", "note": note,
            "assessment_id": doc["assessment_id"],
            "content_sha256": doc["content_binding"]["sha256"],
            "agent_proposal": dict(assessment),
        }
        doc["human_decision_valid"] = True
        self.write_sidecar(doc)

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

    def test_duplicate_primary_result_fails_loudly(self):
        data = self.result()
        self.write_result(data)
        self.write_result(data, f"{self.key}-r2.result.json")
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("第二份 primary", p.stdout + p.stderr)
        self.assertIn(self.key, p.stdout + p.stderr)

    # ---------------------------------------------------------------- cases
    def test_high_confidence_covered_is_ready_without_human_decision(self):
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
        self.assertFalse(a["review_required"])
        self.assertEqual(a["disposition"], "ready")
        self.assertIsNone(doc["human_decision"])
        self.assertIsNone(doc["promotion_gate"]["blocked_reason"])
        self.assertEqual(doc["review_state"], "ready")
        self.assertEqual(doc["provenance"]["compared_against_commit"], self.meta_doc["commit"])

    def test_high_confidence_variant_and_duplicate_are_ready(self):
        for classification in ("variant", "duplicate"):
            with self.subTest(classification=classification):
                target = self.order["candidates"][0]["id"]
                evidence = ({"root_cause": "same", "mechanism": "same", "fix": "different"}
                            if classification == "variant" else
                            {"root_cause": "same", "mechanism": "same", "fix": "same"})
                self.write_result(self.result({target: {
                    "classification": classification, "confidence": "high",
                    "evidence": evidence, "rationale": "证据支持该动作",
                }}))
                p = self.run_record()
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                doc = self.load_sidecar()
                self.assertEqual(doc["assessment"]["proposed_novelty"], classification)
                self.assertFalse(doc["assessment"]["review_required"])
                self.assertIsNone(doc["promotion_gate"]["blocked_reason"])

    def test_reviewer_confirm_does_not_create_human_gate(self):
        target = self.order["candidates"][0]["id"]
        self.write_result(self.result({target: {
            "classification": "covered", "confidence": "high",
            "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"},
        }}))
        write_json(self.results / f"{self.key}.review.json", {
            "draft_key": self.key, "work_order_id": work_order_id(self.order),
            "snapshot_commit": self.order["snapshot"]["commit"],
            "draft_sha256": self.order["draft"]["case_sha256"],
            "verdict": "confirm", "issues": [],
        })
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = self.load_sidecar()
        self.assertEqual(doc["assessment"]["proposed_novelty"], "covered")
        self.assertFalse(doc["assessment"]["review_required"])
        self.assertIsNone(doc["promotion_gate"]["blocked_reason"])

    def test_reviewer_insufficient_is_deferred_not_question(self):
        self.write_result(self.result())
        write_json(self.results / f"{self.key}.review.json", {
            "draft_key": self.key, "work_order_id": work_order_id(self.order),
            "snapshot_commit": self.order["snapshot"]["commit"],
            "draft_sha256": self.order["draft"]["case_sha256"],
            "verdict": "insufficient", "issues": ["缺现场结果"],
        })
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = self.load_sidecar()
        self.assertEqual(doc["assessment"]["disposition"], "deferred")
        self.assertEqual(doc["review_state"], "deferred")
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "evidence-insufficient")

    def final_result(self, action="new_pattern", **kwargs):
        doc = self.result(legacy=False)
        if action == "new_pattern":
            kwargs.setdefault("independent_cause", "链路断开，恢复后同一任务通过")
            kwargs.setdefault("distinguish", "复测端口状态，排除缓存分配失败")
        doc["final_decision"] = {
            "action": action, "candidate_case": None,
            "needs_human": False, "reason": "根因与修复明确，综合候选后采用此动作",
            **kwargs,
        }
        return doc

    def test_clear_fix_with_uncertain_candidate_is_not_ambiguous(self):
        doc = self.final_result()
        doc["comparisons"][0].update(classification="ambiguous", confidence="low")
        self.write_result(doc)
        proc = self.run_record()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        assessment = self.load_sidecar()["assessment"]
        self.assertEqual(assessment["proposed_novelty"], "new_pattern")
        self.assertEqual(assessment["disposition"], "ready")
        self.assertFalse(assessment["review_required"])

    def test_confirmed_fix_pr26487_is_ready_without_candidate_votes(self):
        # 根据公开修复 PR 描述构造输入，不声称复现了原现场评估。
        doc = self.final_result()
        doc.pop("comparisons")
        doc["final_decision"]["reason"] = (
            "vllm-ascend #26487：二维存储使 NZ 转换丢失 wo_a 分组维度；"
            "保留连续三维分配，ND 路径保持地址。PR 记录了 A3 复现与 24 组算子验证。"
            "现有候选未覆盖此机制，新增。")
        self.write_result(doc)
        proc = self.run_record()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["disposition"], "ready")
        self.assertEqual(a["proposed_novelty"], "new_pattern")
        self.assertIn("#26487", a["rationale"])

    def test_agent_can_skip_despite_multiple_similar_candidates(self):
        doc = self.final_result("skip", candidate_case=self.order["candidates"][0]["id"],
                                same_cause="本次也记录到链路断开", reason="原检查与修复已覆盖")
        for cmp in doc["comparisons"]:
            cmp.update(classification="covered", confidence="high")
        self.write_result(doc)
        proc = self.run_record()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["proposed_novelty"], "skip")
        self.assertEqual(a["disposition"], "skipped")
        self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "no-increment")
        status = self.status()
        self.assertEqual(status["group"], "skipped")
        self.assertFalse(status["human_decision_valid"])

    def test_new_order_does_not_accept_legacy_votes_without_decision(self):
        vote = self.result(legacy=False)
        self.write_result(vote)
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "validation-failed")
        self.assertIn("final_decision", doc["assessment"]["rationale"])
        self.assertNotEqual(work_order_id(legacy_order(self.work)), vote["work_order_id"])

    def test_paired_postmortem_change_invalidates_answer(self):
        pm = self.draft.with_name(f"{self.key}.md")
        pm.write_text("# 复盘\nsource_session: correct", encoding="utf-8")
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--draft", str(self.draft), "--out", str(self.work))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.order = json.loads(self.work.read_text(encoding="utf-8"))["orders"][0]
        cmd = self.ask()
        pm.write_text("# 复盘\nsource_session: wrong", encoding="utf-8")
        p = run_py(self.repo, *cmd, "--accept", "--note", "认可建议")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("配套复盘", p.stderr)
        self.assertTrue(self.status()["stale"])
        self.assertEqual(self.run_record().returncode, 2)

    def test_challenge_requires_explanation_before_promotion(self):
        doc = self.final_result()
        self.write_result(doc)
        write_json(self.results / f"{self.key}.review.json", {
            **{k: doc[k] for k in ("draft_key", "work_order_id", "snapshot_commit", "draft_sha256")},
            "verdict": "challenge", "issues": ["怎样排除端口故障？"],
        })
        self.assertEqual(self.run_record().returncode, 0)
        self.assertIn("review_response", self.load_sidecar()["assessment"]["rationale"])
        doc["final_decision"]["review_response"] = "端口正常，只恢复断开的链路即可复现和消除故障。"
        self.write_result(doc)
        self.assertEqual(self.run_record().returncode, 0)
        self.assertTrue(self.load_sidecar()["promotion_gate"]["allowed"])

    def test_final_decision_does_not_require_per_candidate_votes(self):
        doc = self.final_result()
        doc.pop("comparisons")
        self.write_result(doc)
        proc = self.run_record()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.load_sidecar()["assessment"]["disposition"], "ready")

    def test_only_explicit_question_needs_operator(self):
        self.write_result(self.final_result("postmortem_only", needs_human=True,
                                           increment="已验证的排除步骤", question="哪一条链路有告警？",
                                           impact="确认告警位置后才能判断是否补充旧案例。"))
        proc = self.run_record()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["disposition"], "question")
        self.assertIn("哪一条", a["review_reasons"][0])

    def test_missing_evidence_is_deferred(self):
        self.write_result(self.final_result(None, missing_evidence="缺修复后的复测记录"))
        proc = self.run_record()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["disposition"], "deferred")
        self.assertFalse(a["review_required"])

    def test_invalid_final_target_is_not_submittable(self):
        self.write_result(self.final_result("skip", same_cause="复测同因", candidate_case="NOT-IN-WORK-ORDER"))
        proc = self.run_record()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(self.load_sidecar()["promotion_gate"]["allowed"])

    def test_question_without_actual_question_is_deferred(self):
        self.write_result(self.final_result(None, needs_human=True, missing_evidence="缺读数"))
        proc = self.run_record()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["disposition"], "deferred")
        self.assertFalse(self.load_sidecar()["promotion_gate"]["allowed"])

    def status(self):
        p = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta), "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return json.loads(p.stdout)["drafts"][0]

    def ask(self):
        self.write_result(self.final_result(
            "postmortem_only", increment="故障期间已验证备用链路正常",
            reason="只有第二天的端口日志，不能确认第一天也断链。",
            needs_human=True, question="第一天的端口也有断链告警吗？",
            impact="确认同一端口断链后，可把新的检查步骤补到原案例。"))
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        row = self.status()
        self.assertEqual(row["group"], "question")
        self.assertFalse(row["gate"]["allowed"])
        self.assertFalse(row["human_decision_valid"])
        return ["scripts/groom_answer.py", "--draft-key", self.key,
                "--assessment-id", row["assessment_id"]]

    def test_search_uses_current_answer_and_excludes_previous_advice(self):
        def search(term):
            p = run_py(self.repo, "scripts/search_postmortems.py", "--", term)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            return json.loads(p.stdout)["local_unreviewed"]

        cmd = self.ask()
        self.assertEqual(search("备用链路正常"), [])  # 仍待现场确认
        p = run_py(self.repo, *cmd, "--action", "postmortem_only",
                   "--increment", "先做排除实验\n核对 PFC_PAUSE_7，再判断是否断链",
                   "--note", "第一天没有告警，仅第二天有日志")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(search("备用链路正常"), [])  # 仅存于旧建议
        for term in ("PFC_PAUSE_7", "第一天没有告警"):
            hit, = search(term)
            self.assertEqual(Path(hit["path"]), self.sidecar().resolve())
            line = self.sidecar().read_text(encoding="utf-8").splitlines()[hit["line"] - 1]
            self.assertIn(term, line)
            self.assertNotIn(term, str(hit))
        original, = search("link failure")
        self.assertEqual(Path(original["path"]), self.draft.resolve())
        self.assertEqual(Path(original["assessment"]["path"]), self.sidecar().resolve())
        self.assertIn("answer_note", original["assessment"]["lines"])
        self.assertIn("basis.increment", original["assessment"]["lines"])
        self.assertEqual(len(search("链路")), 1)

        doc = self.load_sidecar()
        self.write_sidecar({**doc, "promotion_gate": {"blocked_reason": "validation-failed"}})
        self.assertEqual(search("PFC_PAUSE_7"), [])
        self.write_sidecar(doc)
        (self.draft.parent / f"{self.key}.md").write_text("补充了复测", encoding="utf-8")
        self.assertEqual(search("PFC_PAUSE_7"), [])
        self.assertNotIn("assessment", search("link failure")[0])

    def test_bad_assessment_preserves_draft_hit_without_printing_its_contents(self):
        self.write_result(self.final_result("postmortem_only", increment="private-note"))
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        for provenance in ([], {**doc["provenance"], "binding_ok": "false"}, None):
            with self.subTest(provenance=type(provenance).__name__):
                if provenance is None:
                    self.sidecar().write_text("assessment: [private-note", encoding="utf-8")
                else:
                    self.write_sidecar({**doc, "provenance": provenance})
                p = run_py(self.repo, "scripts/search_postmortems.py", "--", "link failure")
                self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
                result = json.loads(p.stdout)
                self.assertEqual(Path(result["unreadable"][0]["path"]), self.sidecar().resolve())
                hit, = result["local_unreviewed"]
                self.assertEqual(Path(hit["path"]), self.draft.resolve())
                self.assertNotIn("assessment", hit)
                self.assertNotIn("private-note", p.stdout + p.stderr)

    def test_factual_prompt_and_accept_are_bound_to_the_question(self):
        cmd = self.ask()
        p = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta),
                   "--decision-prompt")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for text in ("网络链路故障", "第一天的端口也有断链告警吗？", "只有第二天", "建议只写复盘",
                     "补到原案例", "暂时查不到"):
            self.assertIn(text, p.stdout)
        for text in ("postmortem_only", "ambiguous", "请给候选", "groom_answer", "assessment_id"):
            self.assertNotIn(text, p.stdout)
        self.assertEqual(run_py(self.repo, *cmd[:-1], "outdated", "--accept", "--note", "仅复盘").returncode, 2)
        p = run_py(self.repo, *cmd, "--accept", "--note", "没有第一天的日志，只保留排除步骤")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        row = self.status()
        self.assertEqual((row["group"], row["proposed_novelty"]), ("local_only", "postmortem_only"))
        self.assertEqual(row["gate"], {"allowed": False, "blocked_reason": "local-only"})
        self.assertIn("不提 PR", row["next_action"])
        self.assertEqual(row["question"], "")
        self.assertNotEqual(row["assessment_id"], cmd[-1])
        self.assertEqual(run_py(self.repo, *cmd, "--wait", "--note", "晚到").returncode, 2)

    def test_question_can_wait_without_reasking_or_becoming_skip(self):
        cmd = self.ask()
        before = self.sidecar().read_bytes()
        for args in (["--action", "variant", "--candidate", "NOT-BOUND"],
                     ["--action", "variant", "--candidate", "CASE-LINK"],
                     ["--action", "new_pattern"], ["--action", "covered", "--candidate", "CASE-LINK"]):
            self.assertEqual(run_py(self.repo, *cmd, *args, "--note", "我同意").returncode, 2)
        self.assertEqual(self.sidecar().read_bytes(), before)
        p = run_py(self.repo, *cmd, "--wait", "--note", "原日志暂时找不到")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.run_record().returncode, 0)
        row = self.status()
        self.assertEqual(row["group"], "deferred")
        self.assertFalse(row["gate"]["allowed"])
        self.assertIn("第一天", row["missing_evidence"])
        self.assertIsNone(row["proposed_novelty"])
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--all", "--out", str(self.work))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(self.work.read_text(encoding="utf-8"))["skipped"][0]["group"],
                         "deferred")

        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--draft", str(self.draft), "--refresh", "--out", str(self.work))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(len(json.loads(self.work.read_text(encoding="utf-8"))["orders"]), 1)

    def test_question_answer_with_evidence_can_update_bound_candidate(self):
        cmd = self.ask()
        p = run_py(self.repo, *cmd, "--action", "variant", "--candidate", "CASE-LINK",
                   "--note", "第一天也出现告警", "--same-cause", "第一天同一端口断链后重连恢复",
                   "--increment", "新增端口告警检查", "--distinguish", "按驱动版本选择命令")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        row = self.status()
        self.assertEqual((row["group"], row["candidate_case"]), ("ready", "CASE-LINK"))
        self.assertIn("重连恢复", row["basis"]["same_cause"])

    def test_all_new_pattern_high_needs_no_agent_review(self):
        self.write_result(self.result())
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["proposed_novelty"], "new_pattern")
        self.assertFalse(a["review_required"])
        self.assertIsNone(self.load_sidecar()["promotion_gate"]["blocked_reason"])

    def test_medium_covered_downgrades_to_ambiguous(self):
        target = self.order["candidates"][0]["id"]
        self.write_result(self.result({target: {"classification": "covered", "confidence": "medium"}}))
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["proposed_novelty"], "ambiguous")
        self.assertIsNone(a["candidate_case"])
        self.assertTrue(a["review_required"])

    def test_conflicting_high_merges_downgrade(self):
        ids = [c["id"] for c in self.order["candidates"]]
        self.assertGreaterEqual(len(ids), 2)
        overrides = {ids[0]: {"classification": "covered", "confidence": "high",
                              "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}},
                     ids[1]: {"classification": "covered", "confidence": "high",
                              "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}}}
        self.write_result(self.result(overrides))
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["proposed_novelty"], "ambiguous")
        self.assertIsNone(a["candidate_case"])

    def test_missing_candidate_invalidates_the_whole_assessment(self):
        doc = self.result()
        doc["comparisons"] = doc["comparisons"][:1]     # 漏掉其余候选
        self.write_result(doc)
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        a = self.load_sidecar()["assessment"]
        self.assertEqual(a["proposed_novelty"], "ambiguous")
        self.assertIn("未覆盖", a["rationale"])

    def test_unknown_candidate_id_is_rejected(self):
        doc = self.result()
        doc["comparisons"][0]["candidate_case"] = "NOT-IN-WORK-ORDER"
        self.write_result(doc)
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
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
            "issues": ["症状相同但根因不同：一个是链路，一个是端口"],
            "rationale": "证据不足",
        })
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = self.load_sidecar()
        self.assertEqual(doc["assessment"]["proposed_novelty"], "ambiguous")
        self.assertIn("false_merge_risk", " ".join(doc["assessment"]["review_reasons"]))

    def test_rerun_is_idempotent(self):
        self.write_result(self.result())
        self.assertEqual(self.run_record().returncode, 0)
        before = self.sidecar().read_bytes()
        p = self.run_record()
        self.assertEqual(p.returncode, 0)
        self.assertIn("未变 1", p.stdout)
        self.assertEqual(self.sidecar().read_bytes(), before)

    def test_human_decision_survives_agent_rerun(self):
        target = self.order["candidates"][0]["id"]
        self.write_result(self.result({target: {"classification": "covered", "confidence": "high",
                                               "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}}}))
        self.assertEqual(self.run_record().returncode, 0)
        self.legacy_decide("covered", target, note="同一根因")
        self.assertEqual(self.load_sidecar()["human_decision"]["decision"], "covered")

        # 重跑 agent（结论改成 new_pattern）不得覆盖人决定
        self.write_result(self.result())
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        self.assertEqual(doc["human_decision"]["decision"], "covered")
        self.assertEqual(doc["human_decision"]["by"], "owner-a")
        self.assertFalse(doc["human_decision_valid"])
        self.assertEqual(doc["review_state"], "ready")
        self.assertIsNone(doc["promotion_gate"]["blocked_reason"])

    def test_human_decision_history_survives_record_rerun(self):
        target = self.order["candidates"][0]["id"]
        self.write_result(self.result({target: {"classification": "covered", "confidence": "high",
                                               "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"}}}))
        self.assertEqual(self.run_record().returncode, 0)
        self.legacy_decide("covered", target, by="owner-a", note="history test")
        self.legacy_decide("new_pattern", by="owner-b", note="history test")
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

    def test_corrupt_sidecar_is_backed_up_not_lost(self):
        self.sidecar().parent.mkdir(parents=True, exist_ok=True)
        self.sidecar().write_text("not: [valid", encoding="utf-8")
        self.write_result(self.result())
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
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

    def test_submission_survives_same_assessment_rerun(self):
        self.write_result(self.result())
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        doc["submission"] = {"submission_id": "s" * 64, "head_commit": "h" * 40,
                             "submitted_content_sha256": doc["content_binding"]["sha256"]}
        self.write_sidecar(doc)
        before = self.sidecar().read_bytes()
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("未变 1", p.stdout)
        self.assertEqual(self.sidecar().read_bytes(), before)

    def test_submission_rotates_when_assessment_changes(self):
        self.write_result(self.result())
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        doc["submission"] = {"submission_id": "s" * 64, "head_commit": "h" * 40}
        doc["submission_history"] = [{"submission_id": "o" * 64}]
        self.write_sidecar(doc)
        self.write_result(self.result(all_high=False))
        p = self.run_record()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = self.load_sidecar()
        self.assertNotIn("submission", doc)
        self.assertEqual([x["submission_id"] for x in doc["submission_history"]],
                         ["o" * 64, "s" * 64])

    def test_concurrent_updates_do_not_lose_history(self):
        self.write_result(self.result())
        self.assertEqual(self.run_record().returncode, 0)
        inbox = self.repo / "postmortems" / "inbox"

        def append_probe(value):
            def update(doc):
                history = list(doc.get("history") or [])
                history.append({"event": "concurrency-probe", "value": value})
                time.sleep(0.02)
                doc["history"] = history
                return doc
            return update_assessment(inbox, self.key, update)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(append_probe, (1, 2)))
        values = [h.get("value") for h in self.load_sidecar()["history"]
                  if h.get("event") == "concurrency-probe"]
        self.assertEqual(sorted(values), [1, 2])

    def test_answer_creates_new_assessment_and_rotates_submission(self):
        ids = [c["id"] for c in self.order["candidates"]]
        self.write_result(self.result({cid: {
            "classification": "covered", "confidence": "high",
            "evidence": {"root_cause": "same", "mechanism": "same", "fix": "same"},
        } for cid in ids}))
        self.assertEqual(self.run_record().returncode, 0)
        before = self.load_sidecar()
        self.assertEqual(before["assessment"]["proposed_novelty"], "ambiguous")
        old_id = before["assessment_id"]
        before["submission"] = {"submission_id": "s" * 64, "head_commit": "h" * 40}
        self.write_sidecar(before)
        cmd = ["scripts/groom_answer.py", "--draft-key", self.key,
               "--action", "covered", "--candidate", ids[0],
               "--by", "owner-a", "--note", "证据指向同一案例"]
        first = run_py(self.repo, *cmd)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        after = self.load_sidecar()
        self.assertIsInstance(after, dict)
        self.assertNotEqual(after["assessment_id"], old_id)
        self.assertEqual(after["assessment"]["proposed_novelty"], "covered")
        self.assertEqual(after["assessment"]["confidence"], "high")
        self.assertFalse(after["assessment"]["review_required"])
        self.assertIsNone(after["promotion_gate"]["blocked_reason"])
        self.assertEqual(after["assessment"]["answered_by"], "owner-a")
        self.assertTrue(after["assessment"]["answer_id"])
        self.assertNotIn("submission", after)
        self.assertEqual(after["submission_history"][-1]["submission_id"], "s" * 64)
        unchanged = self.sidecar().read_bytes()
        second = run_py(self.repo, *cmd)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("未变", second.stdout)
        self.assertEqual(self.sidecar().read_bytes(), unchanged)

    def test_answer_requires_candidate(self):
        self.write_result(self.result(all_high=False))
        self.assertEqual(self.run_record().returncode, 0)
        p = run_py(self.repo, "scripts/groom_answer.py", "--draft-key", self.key,
                   "--action", "variant")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--candidate", p.stderr)

    def test_record_and_answer_reject_multi_case_draft(self):
        import yaml
        draft_doc = yaml.safe_load(self.draft.read_text(encoding="utf-8"))
        draft_doc["cases"].append(dict(draft_doc["cases"][0], id="DRAFT-B"))
        self.draft.write_text(yaml.safe_dump(draft_doc, allow_unicode=True, sort_keys=False),
                              encoding="utf-8")
        self.write_result(self.result())
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("恰好 1 条", self.load_sidecar()["assessment"]["rationale"])
        p = run_py(self.repo, "scripts/groom_answer.py", "--draft-key", self.key,
                   "--action", "new_pattern")
        self.assertEqual(p.returncode, 2)
        self.assertIn("恰好 1 条", p.stderr)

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
