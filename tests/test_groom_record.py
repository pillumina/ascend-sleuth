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
    causal_review, init_repo, make_index, run_py, snapshot_meta, write_case, write_draft, write_json,
)
from groom_common import assessment_path, sanitize_key, work_order_id  # noqa: E402
from groom_candidates import INLINE_INPUT  # noqa: E402
from groom_record import check_usage, expand_inline_result, load_results, pr_marker  # noqa: E402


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

    def test_usage_requires_matching_results_and_real_counts_for_every_draft(self):
        orders = [{"work_order_id": k, "draft": {"draft_key": k}, "agent_input": INLINE_INPUT}
                  for k in ("a", "b")]
        prim = {k: {"work_order_id": k, "_sha256": k} for k in ("a", "b")}
        rows = [{"work_order_id": k, "result_sha256": k, "delivery": "inline",
                 "assistant_model_calls": n, "tool_calls": 0, "total_tokens": 100*n, "output_tokens": 20}
                for n, k in enumerate(prim, 1)]
        self.assertEqual(check_usage(rows, orders, prim), dict(drafts=2, calls=3, input_tokens=260,
                                                               output_tokens=40, total_tokens=300, mean_tokens=150))
        for extra in ({"work_order_id": "a"}, {"result_sha256": "stale"}, {"delivery": "path"},
                      {"assistant_model_calls": 0}, {"assistant_model_calls": 3}, {"tool_calls": 1},
                      {"tool_calls": False}, {"total_tokens": 1}, {"total_tokens": 20}, {"output_tokens": None}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                check_usage([rows[0], {**rows[1], **extra}], orders, prim)
        with self.assertRaises(ValueError):
            check_usage(rows[:1], orders, prim)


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
        return run_py(self.repo, "scripts/groom_record.py", "--snapshot", str(self.meta),
                      "--work-orders", str(self.work), "--results-dir", str(self.results), *extra)

    def sidecar(self):
        return assessment_path(self.repo / "postmortems" / "inbox", self.key)

    def load_sidecar(self):
        import yaml
        return yaml.safe_load(self.sidecar().read_text(encoding="utf-8"))

    def test_inline_message_and_raw_result_with_usage_before_writing(self):
        rel = Path("skills/knowledge-groom/references/subagent-prompts.md")
        (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path(__file__).resolve().parents[1] / rel, self.repo / rel)
        source = self.draft.with_name("draft-a.md")
        source.write_text("原始记录" * 900 + "链路恢复后复测通过", encoding="utf-8")
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--draft", str(self.draft), "--out", str(self.work), "--inline")
        self.assertEqual(p.returncode, 0, p.stderr)
        order = json.loads(self.work.read_text(encoding="utf-8"))["orders"][0]
        ident = order["work_order_id"]
        self.assertIn("message.txt", p.stdout)
        folder = self.work.parent / "agents" / ident
        msg = (folder / "message.txt").read_text(encoding="utf-8")
        self.assertTrue(msg.endswith("\nEND_INPUT\n"))
        self.assertIn("禁止调用任何工具", msg)
        self.assertNotIn(str(self.repo), msg)
        self.assertNotIn("独立复核 agent 提示词", msg)
        data = json.loads(msg.split("\nBEGIN_INPUT\n")[1].removesuffix("\nEND_INPUT\n"))
        self.assertEqual(data["case_refs"], ["verification.detail", "diagnosis.1.check", "diagnosis.1.expected"])
        self.assertNotEqual(work_order_id({**order, "inline_prompt_sha256": "other"}), ident)
        self.assertEqual(data["sources"][source.name], [source.read_text(encoding="utf-8")])
        self.assertEqual(data["work_order_id"], ident)
        self.assertEqual([c["id"] for c in data["candidates"].values()], [c["id"] for c in order["candidates"]])
        result = {"schema": INLINE_INPUT, "work_order_id": ident,
                  "causal_review": causal_review(order, source.name, "链路恢复后复测通过"),
                  "comparisons": [{"candidate_no": int(n), "classification": "new_pattern", "confidence": "high",
                                   "rationale": "根因与机制均不同",
                                   "evidence": {"root_cause": "different", "mechanism": "different"}}
                                  for n in data["candidates"]]}
        review = result["causal_review"]
        del review["case_quote"]
        review["case_ref"] = "diagnosis.1.check"
        for link in review["links"]:
            del link["claim"]
            link["claim_ref"] = "all"
        path = self.write_result(result)
        raw = path.read_bytes()
        row = dict(work_order_id=ident, result_sha256=hashlib.sha256(raw).hexdigest(), delivery="inline",
                   assistant_model_calls=4, tool_calls=3, total_tokens=116644, output_tokens=11075)
        usage = write_json(self.base / "usage.json", [row])
        self.assertEqual(self.run_record("--usage", str(usage)).returncode, 2)
        self.assertFalse(self.sidecar().exists())
        write_json(usage, [dict(row, assistant_model_calls=1, tool_calls=0)])
        # 更新技能后仍能核验此前派发的消息，校验时不依赖当前提示词。
        (self.repo / rel).write_text("updated", encoding="utf-8")
        p = self.run_record("--usage", str(usage))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("116644.00", p.stdout)
        self.assertTrue(self.load_sidecar()["promotion_gate"]["allowed"])
        saved = self.load_sidecar()["assessment"]["causal_review"]
        self.assertEqual(saved["case_quote"], order["draft"]["diagnosis"][0]["check"])
        self.assertEqual([link["claim_ref"] for link in saved["links"]], [[1, 2], [1], [1]])
        self.assertEqual(path.read_bytes(), raw)

        # 只有一条候选是 medium。摘要应指出该候选，避免为查原因重读所有原始结果。
        result["comparisons"][-1]["confidence"] = "medium"
        result["comparisons"][-1]["rationale"] = "仅保留在本地记录的理由"
        path = self.write_result(result)
        write_json(usage, [dict(row, assistant_model_calls=1, tool_calls=0,
                                result_sha256=hashlib.sha256(path.read_bytes()).hexdigest())])
        p = self.run_record("--usage", str(usage))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("new_pattern/medium pending-human-review", p.stdout)
        doc = self.load_sidecar()
        a = doc["assessment"]
        self.assertEqual((a["causal_issues"], a["quote_issues"]), ([], []))
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertIn(order["candidates"][-1]["id"], a["review_reasons"][0])
        self.assertNotIn(order["candidates"][0]["id"], a["review_reasons"][0])
        self.assertIn(a["review_reasons"][0], p.stdout)
        self.assertNotIn("仅保留在本地记录的理由", p.stdout)

        (folder / "message.txt").write_bytes(("changed" + msg).encode("utf-8"))
        self.assertEqual(self.run_record("--usage", str(usage)).returncode, 2)
        self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "binding-mismatch")

    def test_prepared_input_is_sufficient_for_record_and_cannot_override_source_changes(self):
        source = self.draft.with_name("draft-a.md")
        source.write_text("同一端口掉线导致超时。恢复链路后复测通过。", encoding="utf-8")
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--draft", str(self.draft), "--out", str(self.work), "--agent-inputs")
        self.assertEqual(p.returncode, 0, p.stderr)
        order = json.loads(self.work.read_text(encoding="utf-8"))["orders"][0]
        path = self.work.parent / "agents" / order["work_order_id"] / "input.json"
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
        self.write_result(result)
        self.assertEqual(self.run_record().returncode, 0)
        self.assertTrue(self.load_sidecar()["promotion_gate"]["allowed"])
        source.write_text("现场更新了结论", encoding="utf-8")
        self.assertEqual(self.run_record().returncode, 2)
        self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "binding-mismatch")

    def test_prepared_files_and_candidate_order_are_bound_to_result(self):
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--draft", str(self.draft), "--out", str(self.work), "--agent-inputs")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.order = json.loads(self.work.read_text(encoding="utf-8"))["orders"][0]
        ident = self.order["work_order_id"]
        old = self.order.copy()
        old.pop("agent_input")
        self.assertNotEqual(work_order_id(old), ident)
        self.assertNotEqual(work_order_id(dict(self.order, candidates=self.order["candidates"][::-1])), ident)
        self.write_result(self.result())
        folder = self.work.parent / "agents" / ident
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
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--all", "--out", str(self.work))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.order = json.loads(self.work.read_text(encoding="utf-8"))["orders"][0]
        result = self.result()
        result["causal_review"]["links"][1].update(
            verdict="insufficient", reason="超时记录没有磁盘写满的证据")
        self.write_result(result)
        self.assertEqual(self.run_record().returncode, 0)
        sidecar = self.load_sidecar()
        self.assertEqual(sidecar["assessment"]["proposed_novelty"], "new_pattern")
        self.assertEqual(sidecar["promotion_gate"]["blocked_reason"], "causal-review-required")
        p = run_py(self.repo, "scripts/verify_case_draft.py", "--gate", str(self.draft))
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
        self.assertEqual(doc["assessment"]["causal_issues"], [])
        self.assertEqual(len(doc["assessment"]["quote_issues"]), 1)
        self.assertIn("causal_review: unverified", pr_marker(doc))
        prompt = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta), "--decision-prompt")
        self.assertIn("修正审核引文", prompt.stdout)
        self.assertNotIn("同意建议：new_pattern", prompt.stdout)
        approve = ("scripts/groom_decide.py", "--draft-key", self.key, "--decision", "new_pattern")
        p = run_py(self.repo, *approve)
        self.assertEqual(p.returncode, 3)
        self.assertIn("修正审核引文", p.stderr)
        gate = ("scripts/verify_case_draft.py", "--gate", str(self.draft))
        self.assertEqual(run_py(self.repo, *gate).returncode, 1)
        for link in review["links"]:
            del link["claim"]
            link["claim_ref"] = [1, 2] if link["field"] == "symptoms" else [1]
        self.write_result(result)
        self.assertEqual(self.run_record().returncode, 0)
        fixed = self.load_sidecar()
        self.assertNotEqual(doc["assessment_id"], fixed["assessment_id"])
        self.assertEqual(fixed["assessment"]["quote_issues"], [])
        self.assertTrue(fixed["promotion_gate"]["allowed"])
        self.assertEqual(run_py(self.repo, *approve).returncode, 0)
        self.assertEqual(run_py(self.repo, *gate).returncode, 0)
        self.assertEqual(self.draft.read_bytes(), original)

    def test_bad_effect_quote_is_separate_from_real_omission(self):
        result = self.result()
        review = result["causal_review"]
        review["fix_effect"]["quote"] = "原文没有这条引文"
        review["coverage"]["omissions"] = ["未保留重试限制"]
        self.write_result(result)
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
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
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key, "--decision", "new_pattern")
        self.assertEqual(p.returncode, 0, p.stderr)
        p = run_py(self.repo, "scripts/groom_record.py", "--pr-marker", "--draft-key", self.key)
        self.assertIn("causal_review: supported", p.stdout)
        self.assertNotIn(limit, p.stdout)

    def test_source_uncertainty_needs_bound_human_decision(self):
        result = self.result()
        result["causal_review"]["links"][1].update(
            verdict="source_uncertain", reason="复盘只提出链路故障的可能性")
        self.write_result(result)
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertEqual(doc["assessment"]["causal_issues"], [])
        self.assertIn("可能性", doc["assessment"]["review_reasons"][0])
        self.assertIn("causal_review: unverified", pr_marker(doc))
        gate = ("scripts/verify_case_draft.py", "--gate", str(self.draft))
        self.assertEqual(run_py(self.repo, *gate).returncode, 1)
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key, "--decision", "new_pattern")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(run_py(self.repo, *gate).returncode, 0)
        self.assertIn("causal_review: supported", pr_marker(self.load_sidecar()))
        result["causal_review"]["links"][1]["reason"] = "复盘只有推测，未追溯端口"
        self.write_result(result)
        self.assertEqual(self.run_record().returncode, 0)
        self.assertEqual(run_py(self.repo, *gate).returncode, 1)
        self.assertIn("causal_review: unverified", pr_marker(self.load_sidecar()))

    def test_source_change_invalidates_work_order_approval_and_marker(self):
        source = self.draft.with_name("draft-a.md")
        source.write_text("端口掉线后出现 HCCL timeout", encoding="utf-8")
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--draft", str(self.draft), "--out", str(self.work))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.order = json.loads(self.work.read_text(encoding="utf-8"))["orders"][0]
        result = self.result()
        result["causal_review"] = causal_review(self.order, source.name, "端口掉线")
        self.write_result(result)
        self.assertEqual(self.run_record().returncode, 0)
        gate = ("scripts/verify_case_draft.py", "--gate", str(self.draft))
        approve = ("scripts/groom_decide.py", "--draft-key", self.key, "--decision", "new_pattern")
        marker = ("scripts/groom_record.py", "--pr-marker", "--draft-key", self.key)
        for cmd in (gate, approve, marker):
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
        for cmd in (gate, approve, marker):
            p = run_py(self.repo, *cmd)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("材料已变化", p.stdout + p.stderr)
        self.assertEqual(self.run_record().returncode, 2)
        self.assertEqual(self.load_sidecar()["promotion_gate"]["blocked_reason"], "binding-mismatch")

    def test_missing_review_stops_external_draft(self):
        result = self.result()
        del result["causal_review"]
        self.write_result(result)
        self.assertEqual(self.run_record().returncode, 0)
        self.assertFalse(self.load_sidecar()["promotion_gate"]["allowed"])
        p = run_py(self.repo, "scripts/verify_case_draft.py", "--gate", str(self.draft))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("缺少有效的单案例因果审核", p.stdout)

    def test_local_map_and_pointer_survive_gate_and_recheck_source_edits(self):
        pointer = self.draft.with_name("draft-a.md")
        pointer.write_text("# 原文见：https://example.org/issues/42", encoding="utf-8")
        src = self.draft.with_name("draft-a.sources.yaml")
        data = ("evidence_map:\n  port:\n    origin: 'issue #42 comment 6'\n"
                "    claim: link failure\n    quote: HCCL timeout after link down, restore link resolved it\n")
        src.write_text(data, encoding="utf-8")
        p = run_py(self.repo, "scripts/verify_case_draft.py", str(self.draft.parent))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   "--draft", str(self.draft), "--out", str(self.work))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.order = json.loads(self.work.read_text(encoding="utf-8"))["orders"][0]
        result = self.result()
        result["causal_review"] = causal_review(self.order, "map:port", "HCCL timeout after link down")
        result["causal_review"]["links"][2]["quote"] = "restore link resolved it"
        result["causal_review"]["fix_effect"]["quote"] = "restore link resolved it"
        self.write_result(result)
        self.assertEqual(self.run_record("--report").returncode, 0)
        self.assertEqual(self.load_sidecar()["assessment"]["causal_issues"], [])
        approve = ("scripts/groom_decide.py", "--draft-key", self.key, "--decision", "new_pattern")
        self.assertEqual(run_py(self.repo, *approve).returncode, 0)
        marker = ("scripts/groom_record.py", "--pr-marker", "--draft-key", self.key)
        p = run_py(self.repo, *marker)
        self.assertEqual(p.returncode, 0)
        self.assertNotIn("restore link resolved it", p.stdout)
        self.assertNotIn("comment 6", p.stdout)
        self.assertIn("causal_schema: groom-causal/v2", p.stdout)
        src.write_text(data.replace("comment 6", "comment 7"), encoding="utf-8")
        self.assertEqual(run_py(self.repo, *marker).returncode, 3)
        self.assertEqual(run_py(self.repo, *approve).returncode, 3)
        self.assertEqual(self.run_record().returncode, 2)

    def test_reviewer_can_raise_uncertainty_even_if_primary_supports_all_links(self):
        result = self.result()
        self.write_result(result)
        second = {k: result[k] for k in ("draft_key", "work_order_id", "snapshot_commit", "draft_sha256")}
        question = "链路中断是否影响了同一通信组仍属推测"
        second.update(verdict="confirm", issues=[], causal_issues=[], source_question=question)
        write_json(self.results / f"{self.key}.review.json", second)
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertIn(question, doc["assessment"]["review_reasons"][0])
        self.assertIn("causal_review: unverified", pr_marker(doc))
        gate = ("scripts/verify_case_draft.py", "--gate", str(self.draft))
        self.assertEqual(run_py(self.repo, *gate).returncode, 1)
        p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key, "--decision", "new_pattern")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(run_py(self.repo, *gate).returncode, 0)
        self.assertIn("causal_review: supported", pr_marker(self.load_sidecar()))

    def test_reviewer_must_distinguish_unreadable_evidence_from_candidate_doubt(self):
        result = self.result()
        self.write_result(result)
        second = {k: result[k] for k in ("draft_key", "work_order_id", "snapshot_commit", "draft_sha256")}
        reason = "支撑根因的必要段落无法核对"
        second.update(verdict="insufficient", issues=[], causal_issues=[], rationale=reason)
        approve = ("scripts/groom_decide.py", "--draft-key", self.key, "--decision", "new_pattern")
        for gaps, doubts, question in (([], [], ""), ([], [" "], " "), ([reason], [], "")):
            second.update(causal_issues=gaps, issues=doubts, source_question=question)
            write_json(self.results / f"{self.key}.review.json", second)
            self.assertEqual(self.run_record().returncode, 0)
            doc = self.load_sidecar()
            self.assertEqual(doc["promotion_gate"]["blocked_reason"], "causal-review-required")
            self.assertIn(reason, doc["assessment"]["causal_issues"][0])
            self.assertEqual(run_py(self.repo, *approve).returncode, 3)
        second.update(issues=["候选环境无法比较"], causal_issues=[], rationale="仅判重不确定")
        write_json(self.results / f"{self.key}.review.json", second)
        self.assertEqual(self.run_record().returncode, 0)
        doc = self.load_sidecar()
        self.assertEqual(doc["promotion_gate"]["blocked_reason"], "pending-human-review")
        self.assertEqual(doc["assessment"]["causal_issues"], [])
        self.assertEqual(run_py(self.repo, *approve).returncode, 0)

    def test_reviewer_gaps_and_missing_causal_response_block_promotion(self):
        result = self.result()
        self.write_result(result)
        second = {k: result[k] for k in ("draft_key", "work_order_id", "snapshot_commit", "draft_sha256")}
        second.update(verdict="insufficient", issues=["无法确认中间环节"])
        for gaps in (None, ["没有退出记录"]):
            if gaps is not None:
                second["causal_issues"] = gaps
            write_json(self.results / f"{self.key}.review.json", second)
            self.assertEqual(self.run_record().returncode, 0)
            doc = self.load_sidecar()
            self.assertEqual(doc["promotion_gate"]["blocked_reason"], "causal-review-required")
            self.assertTrue(doc["assessment"]["causal_issues"])
            p = run_py(self.repo, "scripts/groom_decide.py", "--draft-key", self.key,
                       "--decision", "new_pattern")
            self.assertEqual(p.returncode, 3)
            p = run_py(self.repo, "scripts/groom_status.py", "--snapshot", str(self.meta), "--decision-prompt")
            self.assertIn("效果待核对", p.stdout)
            self.assertNotIn("效果已验证", p.stdout)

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
            "causal_issues": [],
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
