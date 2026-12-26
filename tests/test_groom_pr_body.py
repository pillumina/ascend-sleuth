"""Groom PR 分批、四节正文与平台字数口径测试。"""

import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from groom_pr_body import (  # noqa: E402
    fit_pr_batches, main, plan_pr_batches, render_pr_body, text_length,
)

ROOT = Path(__file__).resolve().parents[1]


def record(index, action="new_pattern", risks=None):
    return {
        "draft": f"draft-{index:02d}", "action": action,
        "case_id": f"CASE-{index:03d}", "submission_id": f"{index:064x}",
        "assessment_id": "a" * 64, "assessed_commit": "b" * 40,
        "base_commit": "b" * 40, "target_path": f"knowledge/CASE-{index:03d}.yaml",
        "head_commit": "c" * 40, "submitted_content_sha256": "d" * 64,
        "risk_flags": list(risks or []),
        "validation": {"gate": "cosign" if risks else "pass",
                       "checks": {"structure": "pass", "gate": "pass"}},
    }


class PrBodyTest(unittest.TestCase):
    def test_sixteen_new_patterns_split_and_variant_stays_separate(self):
        rows = [record(i) for i in range(16)] + [record(99, "variant")]
        batches = plan_pr_batches(rows)
        self.assertEqual([len(batch) for batch in batches], [15, 1, 1])
        self.assertEqual([batch[0]["action"] for batch in batches],
                         ["new_pattern", "new_pattern", "variant"])

    def test_local_only_cannot_be_rendered_from_an_old_binding(self):
        with self.assertRaisesRegex(ValueError, "本地"):
            render_pr_body([record(1, "postmortem_only")], "origin/main")
        mixed = fit_pr_batches([record(1, "postmortem_only"), record(2)], "origin/main")
        self.assertEqual([batch["drafts"] for batch in mixed], [["draft-02"]])

    def test_body_has_four_required_sections_and_no_machine_markers(self):
        body = render_pr_body([record(1), record(2, "variant")], "origin/main",
                              ambiguous=3, deferred=4, duplicate_note="无新增提示")
        for heading in ("## 背景与动机", "## 初筛结论", "## 脱敏自查", "## 完整性"):
            self.assertIn(heading, body)
        self.assertIn("仍待回答 3 份，暂留 4 份", body)
        self.assertNotIn("歧义", body)
        self.assertNotIn("groom-assessment", body)
        self.assertNotIn("human_decision", body)
        self.assertNotIn("CASE-001", body)
        proc = subprocess.run(
            [sys.executable, "scripts/verify_pr_body.py"], cwd=str(ROOT), input=body,
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_pending_count_and_old_option_both_describe_the_queue(self):
        for option in ("--pending-questions", "--ambiguous"):
            out = io.StringIO()
            with self.subTest(option=option), redirect_stdout(out), patch(
                    "groom_pr_body.load_assessment", return_value={"submission": record(1)}), patch(
                    "groom_pr_body.review_diff", return_value=([{"path": record(1)["target_path"]}], {}, {})):
                code = main(["--repo", str(ROOT), "--draft-key", "draft-01", "--target-ref",
                             "HEAD", option, "7", "--deferred", "4", "--json"])
                self.assertEqual(code, 0)
                body = json.loads(out.getvalue())["batches"][0]["body"]
                self.assertIn("仍待回答 7 份，暂留 4 份", body)
                self.assertNotIn("ambiguous", body)

    def test_long_body_does_not_split_or_reject_by_default(self):
        target = "origin/" + "a" * 1100
        rows = [record(i) for i in range(15)]
        batches = fit_pr_batches(rows, target)
        self.assertEqual(len(batches), 1)
        self.assertGreater(batches[0]["char_count"], 2000)
        self.assertEqual(batches[0]["body"], render_pr_body(rows, target))
        self.assertEqual(len(fit_pr_batches(rows, target, max_chars=5000)), 1)

    def test_count_modes_cover_ascii_cjk_and_emoji_boundaries(self):
        self.assertEqual(text_length("a" * 2000, "codepoints"), 2000)
        self.assertEqual(text_length("汉" * 2000, "utf8"), 6000)
        self.assertEqual(text_length("😀" * 1000, "utf16"), 2000)
        self.assertEqual(text_length("😀" * 1000, "codepoints"), 1000)
        for note in ("ASCII", "中文", "😀"):
            with self.subTest(note=note):
                rows = [record(1, risks=("expected",))]
                body = render_pr_body(rows, "origin/main", duplicate_note=note)
                size = text_length(body, "utf16")
                fitted = fit_pr_batches(rows, "origin/main", max_chars=size,
                                        count_mode="utf16", duplicate_note=note)
                self.assertEqual(fitted[0]["char_count"], size)
                with self.assertRaisesRegex(ValueError, "不删风险与复核信息"):
                    fit_pr_batches(rows, "origin/main", max_chars=size - 1,
                                   count_mode="utf16", duplicate_note=note)

    def test_oversize_single_batch_fails_instead_of_dropping_risk(self):
        rows = [record(1, risks=("expected", "compat"))]
        body = render_pr_body(rows, "origin/main")
        self.assertIn("expected 变更", body)
        self.assertIn("compat 区间变更", body)
        with self.assertRaisesRegex(ValueError, "不删风险与复核信息"):
            fit_pr_batches(rows, "origin/main", max_chars=100)

    def test_legacy_covered_is_local_and_variant_stays_separate(self):
        rows = [record(1), record(2, "variant"), record(3, "covered")]
        batches = plan_pr_batches(rows)
        self.assertEqual([[row["action"] for row in batch] for batch in batches],
                         [["new_pattern"], ["variant"]])


if __name__ == "__main__":
    unittest.main()
