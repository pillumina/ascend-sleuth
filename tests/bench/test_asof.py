"""eval_bench.asof：盲化题面、别名、知识库截断（含索引清理）、按 git 历史导出。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import asof

SAMPLE = ROOT / "eval" / "bench" / "inference-v1" / "samples" / "vllm-ascend-8427.yaml"


class AsofTest(unittest.TestCase):
    def test_stage_case_input_blinds_id_labels_and_answers(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            problem = asof.stage_case_input(SAMPLE, out)
            text = problem.read_text(encoding="utf-8")
            meta = json.loads((out / "case_meta.json").read_text(encoding="utf-8"))
            self.assertNotIn("8427", text)
            self.assertNotIn("expected", text)
            self.assertEqual(meta["id"], asof.opaque_alias("vllm-ascend-8427"))
            for label in ("tier", "root_cause_axis", "difficulty"):
                self.assertNotIn(label, meta)
            raw = asof.stage_case_input(SAMPLE, out, opaque_id=False).read_text(encoding="utf-8")
            self.assertTrue(raw.startswith("# Problem: vllm-ascend-8427"))

    def test_truncate_prunes_index_and_lists(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "knowledge" / "inference" / "x").mkdir(parents=True)
            (ws / "knowledge" / "_index").mkdir()
            (ws / "knowledge" / "_index" / "x.list").write_text("VLLM-ASC-1\nVLLM-ASC-2\n", encoding="utf-8")
            (ws / "knowledge" / "_index.yaml").write_text(
                "cases:\n  - id: VLLM-ASC-1\n    title: old\n  - id: VLLM-ASC-2\n    title: future fix\n",
                encoding="utf-8",
            )
            (ws / "knowledge" / "inference" / "x" / "VLLM-ASC-1.yaml").write_text("id: VLLM-ASC-1\ncreated_at: 2020-01-01\n", encoding="utf-8")
            (ws / "knowledge" / "inference" / "x" / "VLLM-ASC-2.yaml").write_text("id: VLLM-ASC-2\ncreated_at: 2099-01-01\n", encoding="utf-8")
            (ws / "triage-tree.yaml").write_text("- VLLM-ASC-1\n- VLLM-ASC-2\n", encoding="utf-8")
            stats = asof.truncate_sleuth_kb_asof(ws, "2026-01-01T00:00:00Z", exclude_issue=8427)
            self.assertEqual(stats["removed_case_ids"], 1)
            self.assertEqual(stats["removed_index_entries"], 1)
            self.assertNotIn("VLLM-ASC-2", (ws / "knowledge" / "_index.yaml").read_text(encoding="utf-8"))
            self.assertNotIn("VLLM-ASC-2", (ws / "knowledge" / "_index" / "x.list").read_text(encoding="utf-8"))
            self.assertNotIn("VLLM-ASC-2", (ws / "triage-tree.yaml").read_text(encoding="utf-8"))
            self.assertIn("VLLM-ASC-1", (ws / "knowledge" / "_index.yaml").read_text(encoding="utf-8"))

    def test_stage_sleuth_asof_uses_git_history(self):
        with tempfile.TemporaryDirectory() as td:
            early = Path(td) / "early"
            stats = asof.stage_sleuth_asof(ROOT, early, "2020-01-01T00:00:00Z", exclude_issue=8427)
            self.assertEqual(stats["truncation_method"], "asof-git-empty")
            late = Path(td) / "late"
            stats = asof.stage_sleuth_asof(ROOT, late, "2099-12-31T23:59:59Z", exclude_issue=8427)
            self.assertEqual(stats["truncation_method"], "asof-git")
            self.assertTrue((late / "skills").is_dir())
            self.assertFalse((late / ".git").exists())
            with self.assertRaises(ValueError):
                asof.stage_sleuth_asof(ROOT, Path(td) / "bad", "not-a-date")

    def test_current_stripped_removes_case_and_other_eval_cases(self):
        manifest = json.loads((ROOT / "eval" / "bench" / "inference-v1" / "manifest.json").read_text(encoding="utf-8"))["cases"]
        entry = next(c for c in manifest if c["id"] == "vllm-ascend-8427")
        issues, prs, paths = asof.overlap_strip_set(manifest, "vllm-ascend-8427")
        self.assertIn(8959, prs)  # the case's own fix PR: VLLM-ASC-7871 cites it without citing the issue
        self.assertIn(3979, issues)  # another overlap-declaring evaluation case
        self.assertIn("knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-1767.yaml", paths)
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "kb"
            stats = asof.stage_sleuth_asof(
                ROOT, dest, entry["asof_cutoff_utc"], exclude_issue=8427, kb_mode="current-stripped",
                strip_issues=issues, strip_prs=prs, strip_paths=paths,
            )
            self.assertEqual(stats["truncation_method"], "current-stripped")
            self.assertTrue(stats["sleuth_commit"])
            self.assertGreater(stats["removed_case_ids"], 10)  # by date alone 0 would go; stripping removes the overlaps
            index_text = (dest / "knowledge" / "_index.yaml").read_text(encoding="utf-8")
            for case in manifest:
                if case.get("upstream_kb_overlap"):
                    self.assertNotIn(f"id: VLLM-ASC-{case['issue_number']}", index_text)
                    for rel in case["upstream_kb_overlap"]:
                        self.assertFalse((dest / rel).exists(), rel)
            rx = asof._PR_CITE_RE  # single source of truth: the test must not carry its own copy of the pattern
            for f in dest.rglob("*.yaml"):
                if f.is_file() and "knowledge" in f.parts:
                    self.assertFalse({int(m) for m in rx.findall(f.read_text(encoding="utf-8", errors="ignore"))} & set(prs), f)
            # synthetic bad sample: put a stripped id back into the generated index, truncate again -> gone
            index = dest / "knowledge" / "_index.yaml"
            index.write_text(index.read_text(encoding="utf-8") + "  - id: VLLM-ASC-8808\n    title: smuggled\n", encoding="utf-8")
            (dest / "knowledge" / "inference" / "vllm-ascend" / "interrupt").mkdir(parents=True, exist_ok=True)
            (dest / "knowledge" / "inference" / "vllm-ascend" / "interrupt" / "VLLM-ASC-8808.yaml").write_text("id: VLLM-ASC-8808\n", encoding="utf-8")
            asof.truncate_sleuth_kb_asof(dest, entry["asof_cutoff_utc"], exclude_issue=8427, strip_issues=issues, strip_prs=prs, by_date=False)
            self.assertNotIn("VLLM-ASC-8808", index.read_text(encoding="utf-8"))
            self.assertFalse((dest / "knowledge" / "inference" / "vllm-ascend" / "interrupt" / "VLLM-ASC-8808.yaml").exists())
        with tempfile.TemporaryDirectory() as td2, self.assertRaises(ValueError):
            asof.stage_sleuth_asof(ROOT, Path(td2) / "bad", entry["asof_cutoff_utc"], kb_mode="bogus")

    def test_pr_cite_regex_matches_bare_folded_and_cjk_adjacent_forms(self):
        rx = asof._PR_CITE_RE
        self.assertEqual(rx.groups, 1)  # findall must yield digit strings; callers do int(m) on each
        for text, expected in (
            ("pull/11459", ["11459"]),
            ("PR #14233", ["14233"]),
            ("PR#14233", ["14233"]),
            ("#11459", ["11459"]),
            ("PR: 11459", ["11459"]),
            ("fix PR 11459 的版本", ["11459"]),  # 裸写，没有 #
            ("含PR 11459的修复", ["11459"]),  # 汉字紧邻两侧
            ("fix PR\n      11459 的版本", ["11459"]),  # YAML 折行
            ("#11459的修复", ["11459"]),  # 旧正则的 Unicode \b 在这里漏匹配
        ):
            with self.subTest(text=text):
                self.assertEqual(rx.findall(text), expected)
        for text in (
            "MXFP4 950PR 1784/1561",  # 昇腾芯片型号后接算力数字，不是 PR 引用
            "950PR 919/804",
            "EXPR 1234",
            "PR 11459ms",
            "PR 1234567",  # 7 位不在 3–6 位范围
            "Apr 2026",  # 大小写敏感
            "pr 11459",
        ):
            with self.subTest(text=text):
                self.assertEqual(rx.findall(text), [])

    def test_references_stripped_by_own_issue_or_own_fix_pr_only(self):
        def make_ws(td: str) -> Path:
            ws = Path(td)
            refs = ws / "references" / "_archive"
            refs.mkdir(parents=True)
            (refs / "bare.yaml").write_text("fix: PR 11459 的版本\n", encoding="utf-8")  # 本题修复 PR，裸写
            (refs / "folded.yaml").write_text("fix PR\n      7573\n", encoding="utf-8")  # 本题修复 PR，折行
            (refs / "other.yaml").write_text("含PR 19213的修复\n", encoding="utf-8")  # 他题修复 PR：在 strip_prs，不在 exclude_prs
            (refs / "other_issue.yaml").write_text("见 vllm-ascend#4242\n", encoding="utf-8")  # 他题 issue：在 strip_issues
            (refs / "silicon.yaml").write_text("MXFP4 950PR 1784/1561\n", encoding="utf-8")  # 算力表，撞不上也要钉住
            (refs / "plain.yaml").write_text("与本题无关的参考文档\n", encoding="utf-8")
            (ws / "references" / "explicit.yaml").write_text("清单里登记的重叠文件\n", encoding="utf-8")
            return ws

        # (1) exclude_issue=None：references/ 仅凭 exclude_prs 剥离；strip_prs / strip_issues 不消费
        with tempfile.TemporaryDirectory() as td:
            ws = make_ws(td)
            stats = asof.truncate_sleuth_kb_asof(
                ws, "2026-01-01T00:00:00Z", exclude_issue=None, exclude_prs=(11459, 7573),
                strip_issues=(4242,), strip_prs=(11459, 7573, 19213),
                strip_paths=("references/explicit.yaml",), by_date=False,
            )
            self.assertEqual(stats["kept_references"], 4)  # other / other_issue / silicon / plain
            self.assertEqual(stats["removed_post_cutoff_files"], 3)  # bare / folded / explicit
            for name in ("bare.yaml", "folded.yaml"):
                self.assertFalse((ws / "references" / "_archive" / name).exists(), name)
            self.assertFalse((ws / "references" / "explicit.yaml").exists())
            for name in ("other.yaml", "other_issue.yaml", "silicon.yaml", "plain.yaml"):
                self.assertTrue((ws / "references" / "_archive" / name).exists(), name)

        # (2) exclude_issue 非空但文档不含 issue 号：只凭修复 PR 号也要删；含 issue 号的仍按原规则删
        with tempfile.TemporaryDirectory() as td:
            ws = make_ws(td)
            (ws / "references" / "_archive" / "by_issue.yaml").write_text("vllm-ascend#7988 的另一个问题\n", encoding="utf-8")
            stats = asof.truncate_sleuth_kb_asof(
                ws, "2026-01-01T00:00:00Z", exclude_issue=7988, exclude_prs=(7573,),
                strip_prs=(11459, 7573, 19213), by_date=False,
            )
            self.assertFalse((ws / "references" / "_archive" / "folded.yaml").exists())  # 只含 PR 7573，不含 7988
            self.assertFalse((ws / "references" / "_archive" / "by_issue.yaml").exists())  # 只含 issue 7988
            self.assertTrue((ws / "references" / "_archive" / "bare.yaml").exists())  # 11459 不在本题 exclude_prs
            self.assertTrue((ws / "references" / "_archive" / "silicon.yaml").exists())

    def test_strip_prs_checked_when_no_issue_numbers(self):
        # 以前 bool(issues) 为假时直接跳过 strip_prs：没有 issue 号的题，引用其修复 PR 的条目静默留存
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "knowledge" / "inference" / "x").mkdir(parents=True)
            (ws / "knowledge" / "inference" / "x" / "VLLM-ASC-9001.yaml").write_text("id: VLLM-ASC-9001\nfix: PR 11459\n", encoding="utf-8")
            (ws / "knowledge" / "inference" / "x" / "VLLM-ASC-9002.yaml").write_text("id: VLLM-ASC-9002\nfix: PR 19213\n", encoding="utf-8")
            (ws / "postmortems").mkdir()
            (ws / "postmortems" / "2026-Q1-a.md").write_text("# 复盘\n修复见 PR 11459\n", encoding="utf-8")
            (ws / "postmortems" / "2026-Q1-b.md").write_text("# 复盘\n修复见 PR 19213\n", encoding="utf-8")
            stats = asof.truncate_sleuth_kb_asof(ws, "2026-01-01T00:00:00Z", strip_prs=(11459,), by_date=False)
            self.assertEqual(stats["removed_case_ids"], 1)
            self.assertFalse((ws / "knowledge" / "inference" / "x" / "VLLM-ASC-9001.yaml").exists())
            self.assertTrue((ws / "knowledge" / "inference" / "x" / "VLLM-ASC-9002.yaml").exists())
            self.assertFalse((ws / "postmortems" / "2026-Q1-a.md").exists())
            self.assertTrue((ws / "postmortems" / "2026-Q1-b.md").exists())

    def test_stage_sleuth_asof_forwards_exclude_prs_in_both_modes(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"  # no git history: asof-git falls back to asof-copy
            (src / "references").mkdir(parents=True)
            (src / "references" / "leak.yaml").write_text("fix PR\n      11459\n", encoding="utf-8")
            (src / "references" / "keep.yaml").write_text("与本题无关\n", encoding="utf-8")
            (src / "references" / "by_issue.yaml").write_text("vllm-ascend#7988\n", encoding="utf-8")
            for mode, method in (("current-stripped", "current-stripped"), ("asof-git", "asof-copy")):
                # 只传 exclude_prs：引用修复 PR 的文档删掉，引用 issue 号但本题没给 issue 号的文档保留
                with self.subTest(kb_mode=mode):
                    dest = Path(td) / f"dest-{mode}"
                    stats = asof.stage_sleuth_asof(src, dest, "2026-01-01T00:00:00Z", exclude_prs=(11459,), kb_mode=mode)
                    self.assertEqual(stats["truncation_method"], method)
                    self.assertEqual(stats["kept_references"], 2)
                    self.assertFalse((dest / "references" / "leak.yaml").exists())
                    self.assertTrue((dest / "references" / "by_issue.yaml").exists())
                    self.assertTrue((dest / "references" / "keep.yaml").exists())
            dest = Path(td) / "dest-issue"
            # 同时传 exclude_issue：两条规则各自生效
            stats = asof.stage_sleuth_asof(src, dest, "2026-01-01T00:00:00Z", exclude_issue=7988, exclude_prs=(11459,), kb_mode="current-stripped")
            self.assertEqual(stats["kept_references"], 1)
            self.assertFalse((dest / "references" / "by_issue.yaml").exists())
            self.assertFalse((dest / "references" / "leak.yaml").exists())
            self.assertTrue((dest / "references" / "keep.yaml").exists())

    def test_strip_set_hash_of_empty_set_is_fixed(self):
        # 空清单的摘要是 sha256("[]")，逐字节固定：既有断言依赖它
        self.assertEqual(
            asof.strip_set_sha256(),
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945",
        )
        self.assertEqual(asof.strip_set_entries(), [])
        # 指纹只在非空时进清单
        self.assertEqual(asof.strip_set_entries(), [])
        self.assertEqual(
            asof.strip_set_entries((), (), (), origin_keys=("internal:inc-20270101-a1b2c3d4",)),
            ["origin:internal:inc-20270101-a1b2c3d4"],
        )

    def test_origin_key_strips_entries_citing_it(self):
        key = "internal:inc-20270101-deadbeef"
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "knowledge" / "inference" / "x").mkdir(parents=True)
            (ws / "knowledge" / "inference" / "x" / "internal-fix.yaml").write_text(
                f"id: internal-fix\nfix: 见 {key} 的处置\n", encoding="utf-8")
            (ws / "postmortems").mkdir()
            (ws / "postmortems" / "2026-Q1-a.md").write_text(f"# 复盘\n来源 {key}\n", encoding="utf-8")
            # 不给指纹参数：这两条留着
            asof.truncate_sleuth_kb_asof(ws, "2026-01-01T00:00:00Z", by_date=False)
            self.assertTrue((ws / "knowledge" / "inference" / "x" / "internal-fix.yaml").exists())
            self.assertTrue((ws / "postmortems" / "2026-Q1-a.md").exists())
            # 给了指纹参数：字面引用它的条目剥掉
            stats = asof.truncate_sleuth_kb_asof(
                ws, "2026-01-01T00:00:00Z", strip_origin_keys=(key,), by_date=False)
            self.assertFalse((ws / "knowledge" / "inference" / "x" / "internal-fix.yaml").exists())
            self.assertFalse((ws / "postmortems" / "2026-Q1-a.md").exists())
            self.assertEqual(stats["removed_case_ids"], 1)

    def test_overlap_helpers_skip_missing_issue_number(self):
        cases = [
            {"id": "a", "issue_number": 1038, "fixing_pr_refs": ["o/r#1"], "upstream_kb_overlap": ["k.yaml"]},
            {"id": "b", "fixing_pr_refs": ["o/r#2"], "origin_key": "internal:inc-20270101-a1b2c3d4"},
            {"id": "c", "issue_number": "not-a-number", "fixing_pr_refs": ["o/r#3"],
             "origin_key": "github:o/r#5"},
        ]
        issues, prs, paths = asof.overlap_strip_set(cases, "a")
        self.assertEqual(issues, ())  # 缺号与非整数的题都跳过，不抛
        self.assertEqual(prs, (1, 2, 3))
        self.assertEqual(paths, ())
        self.assertEqual(
            asof.overlap_origin_keys(cases, "a"),
            ("github:o/r#5", "internal:inc-20270101-a1b2c3d4"),
        )
        # 没有 origin_key 时摘要与改动前一致
        plain = [c for c in cases if "origin_key" not in c]
        plain_issues, plain_prs, plain_paths = asof.overlap_strip_set(plain, "a")
        self.assertEqual(
            asof.overlap_strip_set_sha256(plain, "a"),
            asof.strip_set_sha256(plain_issues, plain_prs, plain_paths),
        )
        # 有 origin_key 时指纹进清单
        self.assertEqual(
            asof.overlap_strip_set_sha256(cases, "a"),
            asof.strip_set_sha256(
                issues, prs, paths,
                origin_keys=asof.overlap_origin_keys(cases, "a"),
            ),
        )

    def test_stage_sleuth_asof_strips_entries_citing_other_case_origin_key(self):
        # 两道 manifest case：一道有 GitHub 号，一道只有来源指纹；
        # 知识库里放一条 fix 字面引用该指纹的条目，走 current-stripped 路径。
        key = "internal:inc-20270101-deadbeef"
        cases = [
            {"id": "current", "issue_number": 1038, "fixing_pr_refs": []},
            {"id": "internal-only", "origin_key": key, "fixing_pr_refs": []},
        ]
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            (src / "knowledge" / "inference" / "x").mkdir(parents=True)
            leaky = src / "knowledge" / "inference" / "x" / "leaky.yaml"
            leaky.write_text(f"id: leaky\nfix: 见 {key} 的处置\n", encoding="utf-8")
            keep = src / "knowledge" / "inference" / "x" / "keep.yaml"
            keep.write_text("id: keep\nfix: 与本题无关的处置\n", encoding="utf-8")
            # 他题没有 issue_number：剥离开清单不抛，指纹走另一条通道
            issues, prs, paths = asof.overlap_strip_set(cases, "current")
            self.assertEqual(issues, ())
            self.assertEqual(asof.overlap_origin_keys(cases, "current"), (key,))
            # 不传指纹：那条条目留着
            plain = Path(td) / "dest-plain"
            asof.stage_sleuth_asof(src, plain, "2026-01-01T00:00:00Z", kb_mode="current-stripped")
            self.assertTrue((plain / "knowledge" / "inference" / "x" / "leaky.yaml").exists())
            self.assertTrue((plain / "knowledge" / "inference" / "x" / "keep.yaml").exists())
            # 传指纹：字面引用它的条目被剥掉，别的不动
            stripped = Path(td) / "dest-stripped"
            stats = asof.stage_sleuth_asof(
                src, stripped, "2026-01-01T00:00:00Z", kb_mode="current-stripped",
                strip_origin_keys=asof.overlap_origin_keys(cases, "current"),
            )
            self.assertEqual(stats["truncation_method"], "current-stripped")
            self.assertFalse((stripped / "knowledge" / "inference" / "x" / "leaky.yaml").exists())
            self.assertTrue((stripped / "knowledge" / "inference" / "x" / "keep.yaml").exists())
            self.assertEqual(stats["removed_case_ids"], 1)

    def test_origin_key_validation(self):
        for good in (
            "github:vllm-project/vllm-ascend#11459",
            "gitcode:owner/repo#7",
            "internal:inc-20270101-a1b2c3d4",
        ):
            self.assertTrue(asof.is_valid_origin_key(good), good)
        for bad in (
            "VLLM-ASC-1234",
            "internal:inc-20270101",
            "github:owner/repo",
            "issues/1234",
        ):
            self.assertFalse(asof.is_valid_origin_key(bad), bad)

    def test_prefixed_reference_recognised(self):
        self.assertTrue(asof._references_any_prefix("见 MSLLM-1234 的处置"))
        self.assertTrue(asof._references_any_prefix("hw-board-l1-linkdown"))
        self.assertFalse(asof._references_any_prefix("与前缀无关的正文"))
        self.assertTrue(asof._references_prefixed("MSLLM-1234", 1234))
        self.assertFalse(asof._references_prefixed("MSLLM-1234", 4321))
        self.assertTrue(asof._references_origin("来源 internal:inc-20270101-a1b2c3d4", "internal:inc-20270101-a1b2c3d4"))
        self.assertFalse(asof._references_origin("来源 internal:inc-20270101-a1b2c3d4", "internal:inc-20270101-a1b2c3d5"))

    def test_cjk_adjacent_issue_and_prefix_references_are_stripped(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            refs = ws / "references" / "errors"
            refs.mkdir(parents=True)
            (refs / "issue_suffix.yaml").write_text("note: 见 issues/11459的修复\n", encoding="utf-8")
            (refs / "vllm_prefix_suffix.yaml").write_text("note: 见 VLLM-ASC-11459的修复\n", encoding="utf-8")
            (refs / "keep.yaml").write_text("note: 见 issues/11460的修复\n", encoding="utf-8")
            kb = ws / "knowledge" / "training" / "mindspeed-llm" / "interrupt"
            kb.mkdir(parents=True)
            (kb / "MSLLM-1.yaml").write_text("cases:\n- id: MSLLM-1\n  fix: 见 MSLLM-11459的修复\n", encoding="utf-8")
            (kb / "MSLLM-2.yaml").write_text("cases:\n- id: MSLLM-2\n  fix: 见 MSLLM-11460的修复\n", encoding="utf-8")

            asof.truncate_sleuth_kb_asof(
                ws, "2026-01-01T00:00:00Z", exclude_issue=11459, by_date=False,
            )
            self.assertFalse((refs / "issue_suffix.yaml").exists())
            self.assertFalse((refs / "vllm_prefix_suffix.yaml").exists())
            self.assertTrue((refs / "keep.yaml").exists())
            self.assertFalse((kb / "MSLLM-1.yaml").exists())
            self.assertTrue((kb / "MSLLM-2.yaml").exists())

    def test_pr_references_respect_repo_prefix_and_file_repo(self):
        target = "vllm-project/vllm-ascend#1234"
        for label, pr_target in (("full", target), ("short", "vllm-ascend#1234")):
            with self.subTest(target=label), tempfile.TemporaryDirectory() as td:
                ws = Path(td)
                refs = ws / "references"
                refs.mkdir()
                (refs / "unknown_repo.yaml").write_text("fix: #1234 的版本\n", encoding="utf-8")
                (refs / "other_repo.yaml").write_text("fix: other-repo#1234\n", encoding="utf-8")
                kb_same = ws / "knowledge" / "inference" / "vllm-ascend" / "interrupt"
                kb_other = ws / "knowledge" / "training" / "verl" / "interrupt"
                kb_up = ws / "knowledge" / "common" / "interrupt"
                for d in (kb_same, kb_other, kb_up):
                    d.mkdir(parents=True)
                (kb_same / "bare.yaml").write_text("cases:\n- id: VLLM-ASC-1\n  fix: PR #1234\n", encoding="utf-8")
                (kb_same / "explicit_short.yaml").write_text(
                    "cases:\n- id: VLLM-ASC-2\n  fix: vllm-ascend#1234\n", encoding="utf-8",
                )
                (kb_same / "explicit_full.yaml").write_text(
                    "cases:\n- id: VLLM-ASC-3\n  fix: vllm-project/vllm-ascend#1234\n", encoding="utf-8",
                )
                (kb_same / "explicit_other.yaml").write_text(
                    "cases:\n- id: VLLM-ASC-4\n  fix: other-owner/other-repo#1234\n", encoding="utf-8",
                )
                (kb_same / "explicit_other_pull.yaml").write_text(
                    "cases:\n- id: VLLM-ASC-5\n  fix: other-repo/pull/1234\n", encoding="utf-8",
                )
                (kb_other / "bare.yaml").write_text(
                    "cases:\n- id: VERL-1\n  fix: pull/1234\n", encoding="utf-8",
                )
                (kb_other / "explicit_same.yaml").write_text(
                    "cases:\n- id: VERL-2\n  fix: vllm-project/vllm-ascend#1234\n", encoding="utf-8",
                )
                (kb_up / "upstream_same.yaml").write_text(
                    "cases:\n- id: COMMON-1\n  upstream:\n  - repo: vllm-project/vllm-ascend\n  fix: #1234\n",
                    encoding="utf-8",
                )
                (kb_up / "upstream_other.yaml").write_text(
                    "cases:\n- id: COMMON-2\n  upstream:\n  - repo: verl-project/verl\n  fix: #1234\n",
                    encoding="utf-8",
                )

                asof.truncate_sleuth_kb_asof(
                    ws, "2026-01-01T00:00:00Z",
                    exclude_prs=(pr_target,), strip_prs=(pr_target,), by_date=False,
                )
                # 无法归属的 references/ 裸引用保守命中；显式异仓不剥
                self.assertFalse((refs / "unknown_repo.yaml").exists())
                self.assertTrue((refs / "other_repo.yaml").exists())
                # 同仓裸引用与显式同仓引用剥；显式异仓不剥
                self.assertFalse((kb_same / "bare.yaml").exists())
                self.assertFalse((kb_same / "explicit_short.yaml").exists())
                self.assertFalse((kb_same / "explicit_full.yaml").exists())
                self.assertTrue((kb_same / "explicit_other.yaml").exists())
                self.assertTrue((kb_same / "explicit_other_pull.yaml").exists())
                # 异仓目录裸引用不剥，但显式同仓仍剥
                self.assertTrue((kb_other / "bare.yaml").exists())
                self.assertFalse((kb_other / "explicit_same.yaml").exists())
                # 文件归属按 upstream[].repo 判断
                self.assertFalse((kb_up / "upstream_same.yaml").exists())
                self.assertTrue((kb_up / "upstream_other.yaml").exists())


if __name__ == "__main__":
    unittest.main()
