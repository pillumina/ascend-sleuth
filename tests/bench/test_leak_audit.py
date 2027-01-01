"""scripts/eval_bench/leak_audit.py：打分、asof 剥离沙箱扫描、输出格式、pr-lookup 字段兼容、field-scene 并集清单。"""

from __future__ import annotations

import csv
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import asof, leak_audit as la, pack  # noqa: E402

PROTOCOL = ROOT / "eval" / "bench" / "PROTOCOL.md"

CASE_TEXT = "\n".join([
    "[Bug]: Failed to complete vllm benchmark after enable VLLM_USE_V1=1 due to gather_v3 error",
    "RuntimeError: ACL stream synchronize failed, error code:507035",
    "EZ9999: Inner Error! File vllm_ascend/worker/model_runner_v1.py, in NPUModelRunner._process_reqs",
    "上游 vllm 的 splitfuse 注意力掩码越界 向量核心执行异常 Cannot unpickle CustomGraphPass because pickling is used",
    "（issue #1038, fixed by vllm-project/vllm-ascend#1397）",
])


def _case(**overrides) -> la.CaseSpec:
    kwargs = dict(
        case_id="vllm-ascend-1038", pack=la.INFERERENCE_PACK, stratum="hard_cross_repo", category="interrupt",
        domain=None, symptom_type=None, primary_repo="vllm-project/vllm-ascend",
        repos=["vllm-project/vllm-ascend", "vllm-project/vllm"], text=CASE_TEXT, stage=lambda dest, kb_mode: {},
    )
    kwargs.update(overrides)
    return la._make_case_spec(**kwargs)


def _entry(rel: str, case: dict) -> la.Entry:
    return la.parse_knowledge_cases(rel, {"cases": [case]})[0]


LEAKY = _entry("knowledge/inference/vllm-ascend/interrupt/X.yaml", {
    "id": "X", "category": "interrupt", "title": "ACLGraph 批填充后 GatherV3 越界导致 ACL stream synchronize failed 507035",
    "symptoms": ["服务崩溃，日志报 ACL stream synchronize failed"], "signature": {"primary": "(?i)507035"},
    "sample_log": ["RuntimeError: ACL stream synchronize failed, error code:507035 EZ9999: Inner Error!"],
    "cause": "splitfuse 注意力掩码维度越界", "root_cause": "positions 脏索引",
    "fix": "在 _process_reqs 清空 model_runner_v1.py 里未用槽位", "tags": ["aclgraph"],
    "upstream": [{"repo": "vllm-project/vllm"}],
})
SAME_DOMAIN = _entry("knowledge/inference/vllm-ascend/interrupt/Y.yaml", {
    "id": "Y", "category": "interrupt", "title": "HCCL 集合通信超时导致训练中断", "symptoms": ["进程卡死"],
    "root_cause": "网络抖动", "fix": "调大超时",
})
UNRELATED = _entry("knowledge/hardware/board/hw.yaml", {
    "id": "hw", "category": "board", "title": "iBMC 心跳异常", "symptoms": ["ALM-0x1A000019"],
})


class ScoreTest(unittest.TestCase):
    def test_same_defect_entry_scores_above_threshold_with_expected_features(self) -> None:
        p = la.score_pair(_case(), LEAKY)
        self.assertGreaterEqual(p.score, la.SUSPECT_THRESHOLD)
        feats = " ".join(p.features)
        for token in ("code_path=model_runner_v1.py", "error_code=507035", "function=gatherv3,processreqs", "phrase=synchronize(sample_log)", "same_category=interrupt"):
            self.assertIn(token, feats)
        self.assertEqual(p.s_repo, 3.0)  # upstream[].repo == required_repos 里的跨仓
        self.assertTrue(p.same_category)

    def test_same_domain_other_cause_and_unrelated_stay_below_threshold(self) -> None:
        same = la.score_pair(_case(), SAME_DOMAIN)
        self.assertLess(same.score, la.SUSPECT_THRESHOLD)
        self.assertEqual(same.features, ["same_category=interrupt"])
        self.assertTrue(same.same_category)
        none = la.score_pair(_case(), UNRELATED)
        self.assertEqual(none.score, 0.0)
        self.assertFalse(none.same_category)
        self.assertEqual(la.score_case(_case(), [SAME_DOMAIN, UNRELATED])[0].entry_id, "Y")

    def test_caps_and_total_ceiling(self) -> None:
        noisy = _entry("knowledge/inference/vllm-ascend/interrupt/N.yaml", {
            "id": "N", "category": "interrupt", "title": "ACL stream synchronize failed GatherV3",
            "symptoms": [" ".join(sorted(_case().tokens))],
            "sample_log": ["error code:507035 EZ9999 " + " ".join(sorted(_case().tokens))],
            "root_cause": "a_b_c_d_e f_g_h_i_j HCCL_EXEC_TIMEOUT VLLM_USE_V1 worker_v1.py model_runner_v1.py",
            "fix": "NPUModelRunner._process_reqs get_splitfuse_attn_mask kvcache-ai/Mooncake",
            "upstream": [{"repo": "vllm-project/vllm"}, {"repo": "Ascend/torchair"}],
        })
        case = _case(repos=["vllm-project/vllm-ascend", "vllm-project/vllm", "kvcache-ai/Mooncake", "Ascend/torchair"])
        p = la.score_pair(case, noisy)
        self.assertEqual(p.s_symbol, la.CAP_SYMBOL)
        self.assertEqual(p.s_phrase, la.CAP_PHRASE)
        self.assertEqual(p.s_repo, la.CAP_REPO)
        self.assertEqual(p.score, la.CAP_SYMBOL + la.CAP_PHRASE + la.CAP_REPO + la.W_SAME_CATEGORY)

    def test_cross_repo_feature_ignores_primary_repo_and_matches_aliases(self) -> None:
        case = _case(repos=["vllm-project/vllm-ascend"], stratum="standard")
        self.assertEqual(case.cross_repos, [])
        self.assertFalse(case.cross_repo_case)
        self.assertEqual(la.score_pair(case, LEAKY).s_repo, 0.0)
        mooncake = _entry("knowledge/inference/vllm-ascend/perf/M.yaml", {
            "id": "M", "category": "performance", "title": "Mooncake KV 传输", "root_cause": "kvcache-ai/Mooncake 侧 bug",
        })
        t4b = _case(case_id="dev_t4_03", pack=la.PR_LOOKUP_PACK, stratum="T4b_cross_repo_fixed", category="precision",
                    symptom_type="silent_accuracy", primary_repo=la.PR_LOOKUP_PRIMARY_REPO,
                    repos=[la.PR_LOOKUP_PRIMARY_REPO, "kvcache-ai/Mooncake"], text="prefix caching 静默输出损坏")
        self.assertTrue(t4b.cross_repo_case)
        p = la.score_pair(t4b, mooncake)
        self.assertEqual(p.s_repo, la.W_REPO_FULL)
        self.assertIn("repo_text=kvcache-ai/Mooncake", p.features)
        alias_only = _case(repos=["vllm-project/vllm-ascend", "vllm-project/vllm"], text="x")
        upstream_hit = _entry("knowledge/inference/vllm-ascend/interrupt/V.yaml", {
            "id": "V", "category": "interrupt", "title": "上游 vllm/vllm 的修复", "upstream": [{"repo": "vllm-project/vllm"}],
        })
        p2 = la.score_pair(alias_only, upstream_hit)
        self.assertEqual(p2.s_repo, la.W_REPO_UPSTREAM)  # 命中 upstream 字段后不再重复计全文
        self.assertEqual(la.score_pair(alias_only, SAME_DOMAIN).s_repo, 0.0)  # 短名 vllm 不作关键词

    def test_pr_lookup_category_comes_from_symptom_type_map_only(self) -> None:
        manifest = json.loads((ROOT / "eval" / "bench" / "pr-lookup-v1" / "manifest.json").read_text(encoding="utf-8"))
        seen = {c["symptom_type"] for c in manifest["cases"]}
        unmapped = {"hardware_error", "ops_action_fail", "module_review", "release_audit", "clean_control", "silent_protocol"}
        self.assertEqual(seen - unmapped, set(la.SYMPTOM_TO_CATEGORY))
        self.assertFalse({"category"} & {k for c in manifest["cases"] for k in c})
        cases = la.load_pr_lookup_cases(ROOT / "eval" / "bench" / "pr-lookup-v1", ROOT)
        self.assertEqual(len(cases), 60)
        by_symptom = {c.symptom_type: c for c in cases}
        self.assertEqual(by_symptom["runtime_crash"].category, "interrupt")
        self.assertEqual(by_symptom["silent_accuracy"].category, "precision")
        self.assertIsNone(by_symptom["module_review"].category)
        t4b = [c for c in cases if c.stratum == "T4b_cross_repo_fixed"]
        self.assertEqual(len(t4b), 6)
        self.assertTrue(all(c.cross_repo_case for c in t4b))
        self.assertFalse(any(c.cross_repo_case for c in cases if c.stratum != "T4b_cross_repo_fixed"))
        self.assertTrue(all(c.cross_repos for c in t4b))


class WeightsRegisteredTest(unittest.TestCase):
    def test_protocol_section_registers_every_constant(self) -> None:
        text = PROTOCOL.read_text(encoding="utf-8")
        sec = text.split("## 9 语义泄漏抽查", 1)[1]
        for value in (la.SUSPECT_THRESHOLD, la.GLOBAL_TOP_N, la.SAMPLE_SEED, la.SAMPLE_SIZE, la.W_CODE_PATH, la.CAP_CODE_PATH,
                      la.CAP_ERROR_CODE, la.W_FUNCTION, la.CAP_FUNCTION, la.W_ENV_VAR, la.CAP_ENV_VAR, la.W_ALNUM,
                      la.CAP_ALNUM, la.CAP_SYMBOL, la.W_PHRASE_EN, la.W_PHRASE_ZH, la.CAP_PHRASE, la.W_REPO_UPSTREAM,
                      la.W_REPO_FULL, la.W_REPO_SHORT, la.CAP_REPO, la.W_SAME_CATEGORY, la.W_SAME_NAMESPACE, *la.W_ERROR_CODE.values(),
                      *la.FIELD_FACTOR.values()):
            self.assertRegex(sec, rf"(?<![\d.]){re.escape(f'{value}'.rstrip('0').rstrip('.') if isinstance(value, float) else str(value))}(?![\d])")
        self.assertIn("20261231", sec)
        self.assertIn("三分类", sec)


class SandboxScanTest(unittest.TestCase):
    def test_scan_uses_asof_lexical_stripping(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            kb = src / "knowledge" / "inference" / "vllm-ascend" / "interrupt"
            refs = src / "references" / "errors"
            kb.mkdir(parents=True)
            refs.mkdir(parents=True)
            (src / "knowledge" / "_index").mkdir()
            (src / "knowledge" / "_index" / "x.list").write_text("- A\n- B\n- C\n- D\n", encoding="utf-8")
            (src / "knowledge" / "_index.yaml").write_text("cases:\n  - id: A\n    title: t\n", encoding="utf-8")
            (kb / "A.yaml").write_text("cases:\n- id: A\n  title: cites issue\n  symptoms: ['see https://github.com/vllm-project/vllm-ascend/issues/1038']\n", encoding="utf-8")
            (kb / "B.yaml").write_text("cases:\n- id: B\n  title: cites fix PR\n  symptoms: ['fixed in pull/1397']\n", encoding="utf-8")
            (kb / "C.yaml").write_text("cases:\n- id: C\n  title: overlap path\n  symptoms: ['x']\n", encoding="utf-8")
            (kb / "D.yaml").write_text("cases:\n- id: D\n  title: survivor\n  symptoms: ['RuntimeError: ACL stream synchronize failed, error code:507035 in model_runner_v1.py']\n", encoding="utf-8")
            (refs / "rt.yaml").write_text("id: rt\ntype: error-code\ntitle: 507035 table\ncontent:\n  errors:\n  - code: EE1001\n", encoding="utf-8")

            def stage(dest: Path, kb_mode: str) -> dict:
                return asof.stage_sleuth_asof(
                    src, dest, "2025-05-30T17:50:24Z", exclude_issue=1038, kb_mode=kb_mode, strip_issues=(7,),
                    strip_prs=(1397,), strip_paths=("knowledge/inference/vllm-ascend/interrupt/C.yaml",),
                )

            case = _case(stage=stage)
            pairs, info = la.stage_and_scan(case, src, "current-stripped", la.EntryCache(), Path(td) / "work")
            self.assertEqual(info["truncation_method"], "current-stripped")
            self.assertFalse((Path(td) / "work" / case.case_id).exists())  # sandbox cleaned up
            survivors = {p.entry_path for p in pairs}
            self.assertIn("knowledge/inference/vllm-ascend/interrupt/D.yaml#D", survivors)
            self.assertIn("references/errors/rt.yaml", survivors)
            self.assertFalse({p for p in survivors if "#A" in p or "#B" in p or "#C" in p or "_index" in p}, survivors)
            top = max(pairs, key=lambda p: p.score)
            self.assertEqual(top.entry_id, "D")
            self.assertIn("error_code=507035", " ".join(top.features))


    def test_stage_parity_strips_references_citing_own_fix_pr(self) -> None:
        """与运行器同参数：references/ 只按本题 issue 与本题修复 PR 号删；裸写 `PR N` 与 YAML 折行的引用也算（#914 起的规则）。"""
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            refs = src / "references" / "errors"
            kb = src / "knowledge" / "inference" / "vllm-ascend" / "interrupt"
            refs.mkdir(parents=True)
            kb.mkdir(parents=True)
            (refs / "own_bare.yaml").write_text("id: own-bare\ntype: fault-pattern\ntitle: t\ncontent:\n  note: fixed by PR 1397 in main\n", encoding="utf-8")
            (refs / "own_folded.yaml").write_text("id: own-folded\ntype: fault-pattern\ntitle: t\ncontent:\n  note: the fix PR\n    1397 was merged\n", encoding="utf-8")
            (refs / "other_pr.yaml").write_text("id: other-pr\ntype: fault-pattern\ntitle: t\ncontent:\n  note: PR 9999 is another case's fix\n", encoding="utf-8")
            (refs / "keep.yaml").write_text("id: keep\ntype: fault-pattern\ntitle: t\ncontent:\n  note: no PR numbers here\n", encoding="utf-8")
            (kb / "OWN.yaml").write_text("cases:\n- id: OWN\n  title: cites own fix\n  refs: ['https://github.com/vllm-project/vllm-ascend/pull/1397']\n", encoding="utf-8")
            (kb / "KEEP.yaml").write_text("cases:\n- id: KEEP\n  title: unrelated\n  symptoms: ['x']\n", encoding="utf-8")
            entry = {"id": "vllm-ascend-1038", "issue_number": 1038, "asof_cutoff_utc": "2025-05-30T17:50:24Z",
                     "fixing_pr_refs": ["vllm-project/vllm-ascend#1397"]}
            # 运行器把本题所在的全清单传给 overlap_strip_set，本题修复 PR 号由此进入 strip_prs（knowledge/ 层）
            stage = la.inference_stage(src, entry, [entry])
            dest = Path(td) / "sb"
            stats = stage(dest, "current-stripped")
            self.assertEqual(stats["removed_case_ids"], 1)
            names = {p.name for p in (dest / "references" / "errors").iterdir()}
            self.assertEqual(names, {"other_pr.yaml", "keep.yaml"})  # references/ 不按其他题的 PR 删
            self.assertFalse((dest / "knowledge/inference/vllm-ascend/interrupt/OWN.yaml").exists())
            self.assertTrue((dest / "knowledge/inference/vllm-ascend/interrupt/KEEP.yaml").exists())
            sk = {"issue_number": 1038, "asof_cutoff_utc": "2025-05-30T17:50:24Z", "fixing_pr_refs": ["vllm-project/vllm-ascend#1397"]}
            dest2 = Path(td) / "sb2"
            la.field_scene_stage(src, {"id": "vllm-ascend-1038-lognoise"}, sk, [{"id": "vllm-ascend-1038", "issue_number": 1038, "fixing_pr_refs": []}])(dest2, "current-stripped")
            self.assertFalse((dest2 / "references/errors/own_bare.yaml").exists())
            self.assertTrue((dest2 / "references/errors/other_pr.yaml").exists())


class OutputFormatTest(unittest.TestCase):
    def _pairs(self) -> tuple[list[la.CaseSpec], list[la.PairResult]]:
        c1 = _case()
        c2 = _case(case_id="vllm-ascend-2", stratum="standard", category="precision", repos=["vllm-project/vllm-ascend"])
        c3 = _case(case_id="dev_t1_01", pack=la.PR_LOOKUP_PACK, stratum="T1_post_merge", category="interrupt",
                   symptom_type="runtime_crash", domain="pd", primary_repo=la.PR_LOOKUP_PRIMARY_REPO,
                   repos=[la.PR_LOOKUP_PRIMARY_REPO], text="KV Pool lookup 只查 dcp0 HCCL 集合通信超时")
        pairs = la.score_case(c1, [LEAKY, SAME_DOMAIN, UNRELATED]) + la.score_case(c2, [SAME_DOMAIN, UNRELATED]) + la.score_case(c3, [SAME_DOMAIN])
        return [c1, c2, c3], pairs

    def test_csv_header_rows_and_summary_keys(self) -> None:
        cases, pairs = self._pairs()
        infos = {c.case_id: {"entries_in_sandbox": 3, "pairs_with_signal": 1, "truncation_method": "current-stripped"} for c in cases}
        summary = la.build_summary(cases=cases, pairs=pairs, infos=infos, identity={"sleuth_commit": "abc", "kb_digest": "d"},
                                   kb_mode="current-stripped", field_items=[], generated_at="2026-12-31T00:00:00+00:00", workers=1)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "report"
            la.write_outputs(out, pairs, summary)
            with (out / "audit.csv").open(encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(tuple(rows[0].keys()), la.CSV_COLUMNS)
            self.assertEqual(len(rows), len(pairs))
            self.assertTrue(all(float(r["score"]) > 0 for r in rows))
            loaded = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            for key in ("protocol", "scan", "stats", "high_review", "sampling", "field_scene_mapping", "triage"):
                self.assertIn(key, loaded)
            self.assertEqual(loaded["scan"]["cases"], 3)
            self.assertEqual(loaded["stats"]["cases_with_top1_ge_threshold"], 1)
            self.assertEqual(loaded["stats"]["by_pack"][la.INFERERENCE_PACK]["cases"], 2)
            self.assertEqual(loaded["high_review"]["per_case_top1"][0]["case_id"], "vllm-ascend-1038")
            reasons = {(q["case_id"], q["entry_path"]): q["reason"] for q in loaded["high_review"]["queue"]}
            self.assertEqual(reasons[("vllm-ascend-1038", "knowledge/inference/vllm-ascend/interrupt/X.yaml#X")], ["top1>=threshold", f"global_top{la.GLOBAL_TOP_N}"])
            self.assertIn("review.md", {p.name for p in out.iterdir()})
            review = (out / "review.md").read_text(encoding="utf-8")
            self.assertIn("确认泄漏", review)
            self.assertIn("knowledge/inference/vllm-ascend/interrupt/X.yaml#X", review)
            for prompt_fragment in ("KV Pool lookup", "HCCL 集合通信超时"):
                self.assertNotIn(prompt_fragment, json.dumps(loaded, ensure_ascii=False))

    def test_sampling_is_deterministic_seed_bound_and_stratified(self) -> None:
        cases, pairs = self._pairs()
        infos = {c.case_id: {"entries_in_sandbox": 3, "pairs_with_signal": 1} for c in cases}
        kw = dict(cases=cases, pairs=pairs, infos=infos, identity={}, kb_mode="current-stripped", field_items=[],
                  generated_at="x", workers=1)
        s1 = la.build_summary(**kw)
        s2 = la.build_summary(**kw)
        self.assertEqual(s1["sampling"], s2["sampling"])
        cross = s1["sampling"]["cross_repo_sample"]
        same = s1["sampling"]["mid_low_same_category_sample"]
        self.assertTrue(all(q["case_id"] == "vllm-ascend-1038" for q in cross))  # 唯一跨仓题
        self.assertEqual(len(same), 2)  # c2 precision 与 Y 不同类；c3 与 Y 同类且中低分段
        self.assertEqual(s1["sampling"]["cross_repo_pool"], 1)
        self.assertEqual(la.SAMPLE_SEED, 20261231)
        self.assertEqual(la.SAMPLE_SIZE, 20)

    def test_field_scene_strip_set_matches_runner_union(self) -> None:
        fs = pack.load(ROOT / "eval" / "bench" / "field-scene-v1" / "scripts" / "run_field_scene.py")
        fs_manifest = json.loads((ROOT / "eval" / "bench" / "field-scene-v1" / "manifest.json").read_text(encoding="utf-8"))
        inf_manifest = json.loads((ROOT / "eval" / "bench" / "inference-v1" / "manifest.json").read_text(encoding="utf-8"))
        mine = la.field_scene_strip_cases(fs_manifest["cases"], inf_manifest["cases"])
        theirs = fs._strip_manifest_cases(ROOT / "eval" / "bench" / "field-scene-v1", ROOT)
        self.assertEqual(mine, theirs)
        self.assertEqual(len(mine), 14 + 90)
        self.assertEqual({c["source_kernel"]["pack"] for c in fs_manifest["cases"]}, {"eval/bench/inference-v1"})
        fcases = la.load_field_scene_cases(ROOT / "eval" / "bench" / "field-scene-v1", ROOT, inf_manifest["cases"])
        self.assertEqual(len(fcases), 14)
        self.assertTrue(all(c.maps_to for c in fcases))


class CliSmokeTest(unittest.TestCase):
    def test_main_writes_report_for_one_case_per_pack(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "leak-audit" / "test"
            code = la.main(["--limit", "1", "--skip-field-scene", "--out-dir", str(out), "--workers", "2"])
            self.assertEqual(code, 0)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["scan"]["cases"], 2)
            self.assertEqual(summary["scan"]["by_pack"], {la.INFERERENCE_PACK: 1, la.PR_LOOKUP_PACK: 1})
            self.assertTrue((out / "audit.csv").is_file())
            self.assertEqual(la.main(["--limit", "1", "--skip-field-scene", "--out-dir", str(out), "--workers", "1"]), 2)  # refuses overwrite
            self.assertEqual(la.main(["--limit", "1", "--skip-field-scene", "--out-dir", str(out), "--workers", "1", "--overwrite"]), 0)


if __name__ == "__main__":
    unittest.main()
