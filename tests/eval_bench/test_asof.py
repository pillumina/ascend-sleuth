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


if __name__ == "__main__":
    unittest.main()
