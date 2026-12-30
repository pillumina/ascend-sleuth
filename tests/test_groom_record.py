"""Groom 记录：校验、保守聚合、人机分家、幂等、损坏恢复、provenance。"""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tests.groom_fixtures import (  # noqa: E402
    commit_all, git, init_repo, make_index, run_py, snapshot_meta, write_case, write_draft, write_json,
)
from groom_common import assessment_path, sanitize_key, work_order_id  # noqa: E402
from groom_record import aggregate, pr_marker, validate_primary  # noqa: E402
from groom_brief import render_brief  # noqa: E402
from groom_decide import apply_decision  # noqa: E402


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
            new = self.comparison("LINK", "new_pattern", "链路故障与缓存无关", root_cause="different")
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
        self.work = write_json(self.base / "work.json", work)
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

    def prepare_repo(self):
        # 这组测试会修改并提交知识文件，连同 Git 历史一起复制。
        shutil.copytree(self.template, self.repo)
        return self.repo

    def test_local_recheck_binds_original_report_and_limits_quarterly_changes(self):
        report = self.draft.parent / "draft-a.md"
        report.write_text("复盘原稿", encoding="utf-8")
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
        p = self.run_record()
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        a = self.load_sidecar()["assessment"]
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
