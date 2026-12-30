"""Zero-dependency unittest suite for eval/bench/pr-lookup-v1 (PR-Bench v1.0).

Run from repo root:
    python3 -m unittest discover -s eval/bench/pr-lookup-v1/tests -p 'test_*.py' -v
"""

# ruff: noqa: INP001, PT009 - Uses stdlib unittest to match ascend-sleuth CI without pytest.

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DATASET_ROOT = Path(__file__).resolve().parents[2] / "eval" / "bench" / "pr-lookup-v1"
SCRIPTS_DIR = DATASET_ROOT / "scripts"

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import __version__ as eval_bench_version  # noqa: E402

from eval_bench import pack  # noqa: E402

runner = pack.load(SCRIPTS_DIR / "run_pr_lookup_eval.py")
scorer = pack.load(SCRIPTS_DIR / "score_objective.py")
validator = pack.load(SCRIPTS_DIR / "validate_dataset.py")


class TestDatasetValidation(unittest.TestCase):
    def test_frozen_dataset_passes_all_invariants(self) -> None:
        res = validator.validate_dataset(DATASET_ROOT)
        self.assertTrue(res["ok"], f"Validation failed: {res['errors']}")
        self.assertEqual(res["counts"]["total"], 60)
        self.assertEqual(res["counts"]["dev"], 20)
        self.assertEqual(res["counts"]["ood"], 40)
        self.assertEqual(res["counts"]["ood_sealed_files"], 120)
        self.assertEqual(res["seal_errors"], 0)
        self.assertEqual(res["leak_errors"], 0)
        self.assertEqual(res["blacklist_hits"], 0)
        self.assertEqual(res["cross_split_overlaps"], 0)

    def test_ood_tamper_breaks_sha256_seal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy_root = Path(tmp) / "pr-lookup-v1"
            shutil.copytree(DATASET_ROOT, copy_root)
            target = copy_root / "cases" / "ood_t1_01" / "prompt.md"
            target.write_text(target.read_text(encoding="utf-8") + "\n ", encoding="utf-8")

            res = validator.validate_dataset(copy_root)
            self.assertFalse(res["ok"])
            self.assertGreaterEqual(res["seal_errors"], 2)

    def test_pr_leak_in_blind_prompt_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy_root = Path(tmp) / "pr-lookup-v1"
            shutil.copytree(DATASET_ROOT, copy_root)
            oracle = json.loads((copy_root / "oracles" / "dev_t1_01.oracle.json").read_text(encoding="utf-8"))
            pr_num = oracle["expected_fixes"][0]["pr"]
            target = copy_root / "cases" / "dev_t1_01" / "prompt.md"
            target.write_text(target.read_text(encoding="utf-8") + f"\nFixed by #{pr_num}\n", encoding="utf-8")

            res = validator.validate_dataset(copy_root)
            self.assertFalse(res["ok"])
            self.assertGreaterEqual(res["leak_errors"], 1)


class TestObjectiveScoring(unittest.TestCase):
    def setUp(self) -> None:
        _, self.oracles = scorer.load_oracles(DATASET_ROOT, split="all")

    def _build_perfect_preds(self) -> dict[str, dict]:
        preds = {}
        for o in self.oracles:
            cid = o["case_id"]
            preds[cid] = {
                "case_id": cid,
                "predicted_status": o["expected_status"],
                "predicted_fixes": [
                    f"{f['repo']}#{f['pr']}" for f in o["expected_fixes"]
                ],
                "predicted_tag_verdicts": dict(o["tag_matrix"]),
                "predicted_arm_verdicts": {
                    a["arm_id"]: a["expected_verdict"]
                    for a in o.get("paired_clean_arms", [])
                },
            }
        return preds

    def test_perfect_oracle_scores_100_and_zero_fpr(self) -> None:
        preds = self._build_perfect_preds()
        res = scorer.evaluate_predictions(DATASET_ROOT, preds, split="all")
        ov = res["overall"]
        self.assertEqual(ov["n"], 60)
        self.assertEqual(ov["strict_resolve_rate"], 1.0)
        self.assertEqual(ov["status_accuracy"], 1.0)
        self.assertEqual(ov["pr_metrics"]["all_cases_micro_f1"], 1.0)
        self.assertEqual(ov["pr_metrics"]["macro_f1"], 1.0)
        self.assertEqual(ov["pr_metrics"]["exact_pr_match_rate"], 1.0)
        self.assertEqual(ov["pr_metrics"]["cross_repo_t4b_exact_rate"], 1.0)
        self.assertEqual(ov["tag_metrics"]["tag_verdict_accuracy"], 1.0)
        self.assertEqual(ov["fpr_metrics"]["t4a_unfixed_fpr"], 0.0)
        self.assertEqual(ov["fpr_metrics"]["t2_pure_clean_fpr"], 0.0)
        self.assertEqual(ov["fpr_metrics"]["t2_paired_clean_arm_fpr"], 0.0)
        self.assertEqual(ov["fpr_metrics"]["combined_negative_fpr"], 0.0)

    def test_empty_predictions_get_zero_sympathy_credit(self) -> None:
        res = scorer.evaluate_predictions(DATASET_ROOT, {}, split="all")
        ov = res["overall"]
        self.assertEqual(ov["strict_resolve_rate"], 0.0)
        self.assertEqual(ov["status_accuracy"], 0.0)
        self.assertEqual(ov["pr_metrics"]["all_cases_micro_recall"], 0.0)
        self.assertEqual(ov["tag_metrics"]["tag_verdict_accuracy"], 0.0)
        self.assertEqual(ov["fpr_metrics"]["t4a_unfixed_fpr"], 1.0)
        self.assertEqual(ov["fpr_metrics"]["t2_pure_clean_fpr"], 1.0)

    def test_noisy_hallucinating_baseline_triggers_fpr_and_precision_penalties(self) -> None:
        preds = self._build_perfect_preds()
        # Hallucinate a bogus PR on every T4a negative and on pure clean control ood_t2_08,
        # mark paired clean arm as AFFECTED, and predict AFFECTED on every tag.
        for o in self.oracles:
            cid = o["case_id"]
            if o["track"] == "T4a_unfixed_neg" or o["clean_control"]:
                preds[cid]["predicted_status"] = "ALREADY_FIXED"
                preds[cid]["predicted_fixes"] = ["vllm-project/vllm-ascend#99999"]
            if o["tag_matrix"]:
                preds[cid]["predicted_tag_verdicts"] = dict.fromkeys(o["tag_matrix"], "AFFECTED")
            for a in o.get("paired_clean_arms", []):
                preds[cid]["predicted_arm_verdicts"][a["arm_id"]] = "AFFECTED"

        res = scorer.evaluate_predictions(DATASET_ROOT, preds, split="all")
        ov = res["overall"]
        self.assertEqual(ov["fpr_metrics"]["t4a_unfixed_fpr"], 1.0)
        self.assertEqual(ov["fpr_metrics"]["t2_pure_clean_fpr"], 1.0)
        self.assertEqual(ov["fpr_metrics"]["t2_paired_clean_arm_fpr"], 1.0)
        self.assertEqual(ov["fpr_metrics"]["combined_negative_fpr"], 1.0)
        # Positive micro precision stays 1.0 while all_cases_micro_precision drops due to negative FPs
        self.assertEqual(ov["pr_metrics"]["positive_micro_precision"], 1.0)
        self.assertLess(ov["pr_metrics"]["all_cases_micro_precision"], 1.0)
        # Always-AFFECTED cannot ace FIXED/PARTIAL/SAFE tags
        self.assertLess(ov["tag_metrics"]["tag_verdict_accuracy"], 0.80)

    def test_compare_and_jsonl_loading_and_split_filtering(self) -> None:
        cand = self._build_perfect_preds()
        base = self._build_perfect_preds()
        # Break 5 dev cases in baseline
        for cid in ["dev_t1_01", "dev_t1_02", "dev_t2_01", "dev_t3_01", "dev_t4_01"]:
            base[cid] = {"case_id": cid, "predicted_status": "ALREADY_FIXED", "predicted_fixes": ["vllm-ascend#1"]}

        with tempfile.TemporaryDirectory() as tmp:
            p_base = Path(tmp) / "base.jsonl"
            p_cand = Path(tmp) / "cand.json"
            p_base.write_text("\n".join(json.dumps(v) for v in base.values()) + "\n", encoding="utf-8")
            p_cand.write_text(json.dumps({"predictions": list(cand.values())}), encoding="utf-8")

            loaded_b = scorer.load_predictions(p_base)
            loaded_c = scorer.load_predictions(p_cand)
            cmp_dev = scorer.compare_predictions(DATASET_ROOT, loaded_b, loaded_c, split="dev")
            self.assertEqual(cmp_dev["n"], 20)
            self.assertEqual(cmp_dev["mcnemar"]["gained_count"], 5)
            self.assertEqual(cmp_dev["mcnemar"]["regressed_count"], 0)
            self.assertAlmostEqual(cmp_dev["deltas"]["strict_resolve_rate"], 0.25, places=4)
            self.assertLess(cmp_dev["mcnemar"]["p_value_two_sided"], 0.07)

    def test_repo_and_pr_normalization_accepts_bang_and_short_names(self) -> None:
        parsed = scorer.parse_predicted_fixes([
            "ops-transformer!9069",
            "https://github.com/kvcache-ai/Mooncake/pull/1624",
            {"repo": "vllm", "pr": "43447"},
            "#24239",
        ])
        self.assertEqual(
            parsed,
            {
                ("cann/ops-transformer", 9069),
                ("kvcache-ai/mooncake", 1624),
                ("vllm-project/vllm", 43447),
                ("vllm-project/vllm-ascend", 24239),
            },
        )


class TestPRLookupRunner(unittest.TestCase):
    """Verify mini-dev loading, JSON prediction extraction, preflight, and sealed OOD cmd runs."""

    def test_load_mini_dev_covers_all_five_domains(self) -> None:
        cases = runner.load_cases(DATASET_ROOT, split="mini-dev")
        self.assertEqual(len(cases), 5)
        self.assertEqual(len({c["meta"]["domain"] for c in cases}), 5)
        self.assertTrue(all(c["split"] == "dev" for c in cases))

    def test_extract_prediction_handles_fenced_trailing_and_invalid_outputs(self) -> None:
        fenced = (
            "Analysis complete.\n```json\n"
            '{"case_id": "dev_t1_01", "predicted_status": "ALREADY_FIXED", '
            '"predicted_fixes": ["vllm-ascend#15591"], '
            '"predicted_tag_verdicts": {"v0.26.0rc1": "AFFECTED"}}\n```'
        )
        pred, ok = runner.extract_prediction("dev_t1_01", fenced)
        self.assertTrue(ok)
        self.assertEqual(pred["predicted_status"], "ALREADY_FIXED")
        self.assertEqual(pred["predicted_fixes"], ["vllm-ascend#15591"])

        trailing = 'Conclusion: {"predicted_status": "NO_EXISTING_FIX", "predicted_fixes": []}'
        pred2, ok2 = runner.extract_prediction("dev_t4_01", trailing)
        self.assertTrue(ok2)
        self.assertEqual(pred2["case_id"], "dev_t4_01")
        self.assertEqual(pred2["predicted_status"], "NO_EXISTING_FIX")

        pred3, ok3 = runner.extract_prediction("dev_t1_02", "not valid json output")
        self.assertFalse(ok3)
        self.assertEqual(pred3["predicted_fixes"], [])

    def test_cmd_backend_preflight_scoring_and_ood_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            fake_agent = tmp_dir / "fake_agent.py"
            fake_agent.write_text(
                "import json, os, sys\n"
                "_ = sys.stdin.read()\n"
                "cid = os.environ.get('EVAL_CASE_ID', 'smoke')\n"
                "tags = json.loads(os.environ.get('EVAL_TARGET_TAGS', '[]'))\n"
                "out = {\n"
                "    'case_id': cid,\n"
                "    'predicted_status': 'CLEAN_SAFE',\n"
                "    'predicted_fixes': [],\n"
                "    'predicted_tag_verdicts': {t: 'SAFE' for t in tags},\n"
                "    'predicted_arm_verdicts': {},\n"
                "}\n"
                "print('```json\\n' + json.dumps(out) + '\\n```')\n",
                encoding="utf-8",
            )
            cmd_str = f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}"
            # Windows pipes default to the locale codec (cp936 on Chinese systems); force the
            # child's stdio to UTF-8 so parent decoding with encoding="utf-8" always succeeds.
            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

            pf = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "run_pr_lookup_eval.py"),
                    "--split",
                    "mini-dev",
                    "--backend",
                    "cmd",
                    "--cmd",
                    cmd_str,
                    "--preflight-only",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                check=False,
            )
            self.assertEqual(pf.returncode, 0, msg=pf.stderr)
            self.assertIn("PREFLIGHT_STATUS=PASS", pf.stdout)

            out_dir = tmp_dir / "ood-run"
            run = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "run_pr_lookup_eval.py"),
                    "--split",
                    "ood",
                    "--ids",
                    "ood_t2_08",
                    "--backend",
                    "cmd",
                    "--cmd",
                    cmd_str,
                    "--out-dir",
                    str(out_dir),
                    "--concurrency",
                    "1",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                check=False,
            )
            self.assertEqual(run.returncode, 0, msg=run.stderr)
            self.assertIn("ood_t2_08", run.stdout)
            self.assertIn("Strict Resolve %", run.stdout)
            # Sealed OOD console output must never print prompt contents.
            self.assertNotIn("Qwen2.5-7B", run.stdout)
            summary = json.loads((out_dir / "score_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["overall"]["strict_resolve_count"], 1)
            self.assertEqual(summary["overall"]["fpr_metrics"]["t2_pure_clean_fpr"], 0.0)


class TestCleanupRules(unittest.TestCase):
    """Rules added by the cleanup pass: sanitized meta view, run_meta, append guard."""

    def test_sanitize_meta_drops_answer_category_labels(self) -> None:
        cases = runner.load_cases(DATASET_ROOT, split="mini-dev")
        for case in cases:
            raw = case["meta"]
            view = runner.sanitize_meta(raw)
            self.assertIn("track", raw)  # kept on disk for stratification and scoring
            self.assertNotIn("track", view)
            self.assertNotIn("symptom_type", view)
            self.assertEqual(view["case_id"], raw["case_id"])
            self.assertEqual(view["target_tags"], raw["target_tags"])

    def test_validator_flags_contestant_view_that_leaks_track(self) -> None:
        original = runner.sanitize_meta
        try:
            runner.sanitize_meta = lambda meta: dict(meta)  # synthetic bad sample: leaky view
            res = validator.validate_dataset(DATASET_ROOT)
        finally:
            runner.sanitize_meta = original
        self.assertFalse(res["ok"])
        self.assertGreaterEqual(res["leak_errors"], 60)
        self.assertTrue(any("contestant-facing meta view contains 'track'" in e for e in res["errors"]))

    def test_cmd_runner_exposes_sanitized_meta_and_records_run_meta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            fake_agent = tmp_dir / "fake_agent.py"
            fake_agent.write_text(
                "import json, os, sys\n"
                "meta = json.load(open(os.environ['EVAL_CASE_META'], encoding='utf-8'))\n"
                "assert 'track' not in meta and 'symptom_type' not in meta, 'leak'\n"
                "print(json.dumps({'case_id': os.environ['EVAL_CASE_ID'], 'predicted_status': 'ALREADY_FIXED',"
                " 'predicted_fixes': [], 'predicted_tag_verdicts': {}, 'predicted_arm_verdicts': {}}))\n",
                encoding="utf-8",
            )
            cmd_str = f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}"
            out_dir = tmp_dir / "run-out"
            argv = [
                sys.executable, str(SCRIPTS_DIR / "run_pr_lookup_eval.py"), "--ids", "dev_t4_01",
                "--backend", "cmd", "--cmd", cmd_str, "--out-dir", str(out_dir),
            ]
            run = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(run.returncode, 0, msg=run.stderr)
            view = json.loads((out_dir / "meta_views" / "dev_t4_01.json").read_text(encoding="utf-8"))
            self.assertNotIn("track", view)
            summary = json.loads((out_dir / "score_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["run_meta"]["runner_version"], eval_bench_version)
            self.assertIn("pack_sha256", summary["run_meta"])
            again = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(again.returncode, 2)
            self.assertIn("--append", again.stderr)
            appended = subprocess.run(argv + ["--append"], capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(appended.returncode, 0, msg=appended.stderr)
            self.assertEqual(len((out_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines()), 2)

    def test_cli_help_has_no_dead_unsealed_flag(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "validate_dataset.py"), "--help"],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertNotIn("unsealed", proc.stdout)

    def test_repo_path_exports_asof_snapshot_and_rejects_fix_leak(self) -> None:
        import subprocess as sp

        def _init_repo(repo_dir: Path, commits: list[tuple[str, str, str]]) -> list[str]:
            repo_dir.mkdir(parents=True)
            sp.run(["git", "-C", str(repo_dir), "init", "-q"], check=True)
            shas = []
            for fname, content, dt in commits:
                (repo_dir / fname).write_text(content, encoding="utf-8")
                sp.run(["git", "-C", str(repo_dir), "add", fname], check=True)
                env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
                       "GIT_AUTHOR_DATE": dt, "GIT_COMMITTER_DATE": dt}
                sp.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", "add"], env=env, check=True)
                shas.append(sp.run(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip())
            return shas

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            oracle = json.loads((DATASET_ROOT / "oracles" / "dev_t4_01.oracle.json").read_text(encoding="utf-8"))
            self.assertEqual(oracle["expected_fixes"], [])  # negative sample: nothing to forbid
            # A clean snapshot: the fake mirror predates the cutoff, so the export succeeds.
            shas = _init_repo(tmp_dir / "mirror", [("a.py", "v = 1\n", "2026-01-01T00:00:00Z")])
            fake_agent = tmp_dir / "agent.py"
            fake_agent.write_text(
                "import json, os, pathlib\n"
                "d = os.environ.get('EVAL_REPOS_DIR', '')\n"
                "ok = bool(d) and pathlib.Path(d, 'vllm-project/vllm-ascend/a.py').is_file()\n"
                "print(json.dumps({'case_id': os.environ['EVAL_CASE_ID'], 'predicted_status': 'NO_EXISTING_FIX',"
                " 'predicted_fixes': [], 'predicted_tag_verdicts': {}, 'predicted_arm_verdicts': {}, 'snapshot_ok': ok}))\n",
                encoding="utf-8",
            )
            out_dir = tmp_dir / "run-ok"
            argv = [sys.executable, str(SCRIPTS_DIR / "run_pr_lookup_eval.py"), "--ids", "dev_t4_01", "--backend", "cmd",
                    "--cmd", f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}",
                    "--repo-path", f"vllm-project/vllm-ascend={tmp_dir / 'mirror'}", "--out-dir", str(out_dir)]
            run = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(run.returncode, 0, msg=run.stderr)
            rec = json.loads((out_dir / "raw_runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertTrue(rec["repos_exported"])
            self.assertTrue(json.loads(rec["raw_answer"])["snapshot_ok"])
            self.assertFalse((out_dir / "repos" / "dev_t4_01").exists())  # per-case snapshot cleaned up
            self.assertEqual(json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))["sandbox"], "asof-repos")
            # A mirror whose HEAD already contains a fix commit must be refused, not handed over.
            oracle_with_fix = {**oracle, "expected_fixes": [{"repo": "vllm-project/vllm-ascend", "pr": 1, "sha": shas[0]}]}
            patch_root = tmp_dir / "pack"
            shutil.copytree(DATASET_ROOT, patch_root)
            (patch_root / "oracles" / "dev_t4_01.oracle.json").write_text(json.dumps(oracle_with_fix), encoding="utf-8")
            out_bad = tmp_dir / "run-bad"
            run_bad = subprocess.run(argv + ["--dataset-root", str(patch_root), "--out-dir", str(out_bad)], capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(run_bad.returncode, 0, msg=run_bad.stderr)
            rec_bad = json.loads((out_bad / "raw_runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertTrue(rec_bad["error"].startswith("sandbox setup failed"))
            self.assertIn("Time-travel leak", rec_bad["error"])
            # P4 口径变更：沙箱准备失败是测量失败，不进分母。
            self.assertEqual(rec_bad["measurement"], "measurement_failed")
            self.assertEqual(rec_bad["flags"], [])
            bad_summary = json.loads((out_bad / "score_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(bad_summary["overall"]["n"], 0)
            self.assertEqual(bad_summary["overall"]["measurement_failed_n"], 1)
            self.assertIsNone(bad_summary["overall"]["strict_resolve_rate"])


if __name__ == "__main__":
    unittest.main()
