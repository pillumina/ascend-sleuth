"""Unit tests for the eval/expert-qa-v1 dataset validator, seals, and generic runner."""

# ruff: noqa: INP001, PT009 - Uses stdlib unittest to match ascend-sleuth CI without pytest.

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PACK_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PACK_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import run_qa_eval  # noqa: E402
import validate_dataset  # noqa: E402


class ExpertQADatasetTest(unittest.TestCase):
    """Verify 48 Dev + 48 OOD schema integrity, weights, zero overlap, and SHA-256 seals."""

    def test_full_dataset_audit_passes_with_96_tasks_and_valid_seals(self) -> None:
        report = validate_dataset.audit_dataset(PACK_DIR)
        self.assertTrue(report["ok"], msg=f"audit failed: {report}")
        self.assertEqual(report["seal_errors"], [])
        self.assertEqual(report["overlaps"], [])
        self.assertEqual(report["splits"]["dev"]["task_count"], 48)
        self.assertEqual(report["splits"]["ood"]["task_count"], 48)
        self.assertEqual(report["splits"]["dev"]["anchors_total"], 394)
        self.assertEqual(report["splits"]["ood"]["anchors_total"], 279)

    def test_seal_detects_tampering_on_ood_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            copy_dir = Path(td) / "expert-qa-v1"
            shutil.copytree(PACK_DIR / "dev", copy_dir / "dev")
            shutil.copytree(PACK_DIR / "ood", copy_dir / "ood")
            shutil.copy2(PACK_DIR / "manifest.json", copy_dir / "manifest.json")

            ood_tasks = copy_dir / "ood" / "tasks.json"
            ood_tasks.write_text(ood_tasks.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            errs = validate_dataset.verify_manifest_seals(copy_dir)
            self.assertEqual(len(errs), 1)
            self.assertIn("ood/tasks.json", errs[0])

    def test_cross_split_overlap_detector_catches_shared_subtopic_and_near_dup(self) -> None:
        prompt = "如何配置 hccl_test 带宽压测？"
        dev = [{"id": "DEV-1", "subtopic": "same_topic", "source_bundle": None, "prompt": prompt}]
        ood = [{"id": "OOD-1", "subtopic": "same_topic", "source_bundle": None, "prompt": prompt}]
        overlaps = validate_dataset.check_cross_split_overlap(dev, ood)
        codes = {item["code"] for item in overlaps}
        self.assertIn("dev_ood_subtopic_overlap", codes)
        self.assertIn("dev_ood_prompt_near_duplicate", codes)

    def test_cli_validate_dataset_succeeds(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "validate_dataset.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("DATASET PASS: 96 tasks (48 Dev + 48 OOD), 673 source anchors", proc.stdout)


class ExpertQARunnerTest(unittest.TestCase):
    """Verify portable cmd backend, mini-dev split selection, and OOD stdout sealing."""

    def test_load_mini_dev_picks_two_per_domain(self) -> None:
        tasks, rubrics = run_qa_eval.load_split("mini-dev", PACK_DIR)
        self.assertEqual(len(tasks), 12)
        for task in tasks:
            self.assertIn(task["id"], rubrics)

    def test_cmd_backend_preflight_and_sealed_ood_run(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "run_qa_eval.py"),
                "--split",
                "mini-dev",
                "--backend",
                "cmd",
                "--preflight-only",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("PREFLIGHT_STATUS=PASS", proc.stdout)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "ood-run"
            mock_cmd = f"{shlex.quote(sys.executable)} -c 'import sys; sys.stdin.read(); print(\"MOCK_ANSWER\")'"
            run_proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "run_qa_eval.py"),
                    "--split",
                    "ood",
                    "--ids",
                    "OOD-D1-01",
                    "--backend",
                    "cmd",
                    "--cmd",
                    mock_cmd,
                    "--out-dir",
                    str(out_dir),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(run_proc.returncode, 0, msg=run_proc.stderr)
            # Sealed OOD console output must never print subtopic slugs or prompt text.
            self.assertIn("[done] OOD-D1-01 exit=0", run_proc.stdout)
            self.assertNotIn("subtopic=", run_proc.stdout)
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["overall"]["n"], 1)
            self.assertEqual(summary["overall"]["ok"], 1)


if __name__ == "__main__":
    unittest.main()
