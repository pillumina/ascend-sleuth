"""Unit tests for the eval/bench/inference-v1 dataset, as-of sandbox, and objective scorer."""

# ruff: noqa: INP001, PT009, PT027 - Uses stdlib unittest to match ascend-sleuth CI without pytest.

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

PACK_DIR = Path(__file__).resolve().parents[2] / "eval" / "bench" / "inference-v1"
SCRIPTS_DIR = PACK_DIR / "scripts"
SAMPLES_DIR = PACK_DIR / "samples"

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import __version__ as eval_bench_version  # noqa: E402

from eval_bench import pack  # noqa: E402

asof_sandbox = pack.load(SCRIPTS_DIR / "asof_sandbox.py")
run_inference_eval = pack.load(SCRIPTS_DIR / "run_inference_eval.py")
score_objective = pack.load(SCRIPTS_DIR / "score_objective.py")

REPO_ROOT = asof_sandbox.REPO_ROOT


def _verdict(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "root_cause_accuracy": "EXACT_SOURCE",
        "patch_usable": "MERGEABLE_FIX",
        "safety_breaks_healthy_path": False,
        "safety_disables_core_feature": False,
        "safety_silent_corruption_or_crash": False,
    }
    base.update(overrides)
    return base


def _compare_meta(*, arm: str = "bare", sandbox: str = "none", **overrides: object) -> dict[str, object]:
    meta: dict[str, object] = {
        "runner_version": eval_bench_version,
        "score_version": score_objective.SCORE_VERSION,
        "dataset": "inference-v1",
        "case_ids_sha256": "a" * 64,
        "arm": arm,
        "env_arm": {"kb_mode": "none", "repos": "none", "trace": "not_applicable", "budget": None},
        "scorers": [{"name": "inference_resolve", "version": score_objective.SCORE_VERSION}],
        "model_id": "m",
        "contestant_backend": "cmd",
        "contestant_backend_model": "m",
        "temperature": 0.0,
        "seed": None,
        "judge_models": [],
        # 当前 runner 写的身份字段：kb_digest / strip_set_sha256 是强制键，三个提交号只作溯源（sleuth_commit 是别名）。
        "sleuth_commit": "c" * 40,
        "kb_source_commit": "c" * 40,
        "runner_commit": "c" * 40,
        "kb_digest": "d" * 64,
        "strip_set_sha256": "s" * 64,
        "task_fingerprint": "e" * 64,
        "sandbox": sandbox,
    }
    meta.update(overrides)
    return meta


class _CachedYamlLoader:
    """Stand-in for the `yaml` module that parses a given YAML text only once per process.

    The pack scripts read and parse samples inline (`yaml.safe_load(path.read_text(...))`),
    so there is no parameter to hand pre-parsed samples to; the only in-process seam is the
    `yaml` module reference inside those scripts. The stand-in answers from a cache that was
    filled by the real loader, and passes anything else through to the real loader unchanged.
    """

    def __init__(self, real_yaml: Any, cache: dict[str, Any]) -> None:
        self._real = real_yaml
        self._cache = cache

    def safe_load(self, stream: Any) -> Any:
        if isinstance(stream, str) and stream in self._cache:
            # Hand out a copy: one caller must not be able to change what the next one sees.
            return copy.deepcopy(self._cache[stream])
        return self._real.safe_load(stream)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


class InferenceEvalDatasetTest(unittest.TestCase):
    """Verify dataset integrity, native Sample schema compliance, and zero KB/eval overlap."""

    @classmethod
    def setUpClass(cls) -> None:
        # The dataset audit and the import dry-run read the same 90 sample files, and each of
        # them parses every file again. Parse the samples once here and let both pack scripts
        # share the result; the cache holds what the real loader produced for that exact text.
        cache: dict[str, Any] = {}
        for path in sorted(SAMPLES_DIR.glob("*.yaml")):
            text = path.read_text(encoding="utf-8")
            cache[text] = yaml.safe_load(text)
        loader = _CachedYamlLoader(yaml, cache)
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(score_objective, "yaml", loader))
        stack.enter_context(mock.patch.object(asof_sandbox, "yaml", loader))
        cls.addClassCleanup(stack.close)

    def test_dataset_audit_passes_with_90_unique_samples(self) -> None:
        errors = score_objective.audit_dataset(PACK_DIR, REPO_ROOT)
        self.assertEqual(errors, [])
        manifest = json.loads((PACK_DIR / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["case_count"], 90)
        self.assertEqual(len(manifest["cases"]), 90)
        self.assertEqual(
            manifest["summary"]["by_tier"],
            {"hard_cross_repo": 40, "standard": 50},
        )
        self.assertEqual(
            manifest["summary"]["by_root_cause_axis"],
            {"dist": 18, "model": 18, "ops": 18, "pd": 18, "runtime": 18},
        )
        # The shared parse must stay equivalent to what the real loader returns for the same text.
        probe_text = sorted(SAMPLES_DIR.glob("*.yaml"))[0].read_text(encoding="utf-8")
        self.assertEqual(score_objective.yaml.safe_load(probe_text), yaml.safe_load(probe_text))

    def test_stage_case_input_hides_answers_and_title_by_default(self) -> None:
        sample_path = PACK_DIR / "samples" / "vllm-ascend-8427.yaml"
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            problem = asof_sandbox.stage_case_input(sample_path, out_dir)
            text = problem.read_text(encoding="utf-8")
            meta = json.loads((out_dir / "case_meta.json").read_text(encoding="utf-8"))
            self.assertNotIn("expected", text)
            self.assertNotIn("#8959", text)
            self.assertNotIn("## Title", text)
            self.assertNotIn("8427", text)  # the issue number must not be a lookup key
            self.assertEqual(meta["id"], asof_sandbox.opaque_alias("vllm-ascend-8427"))
            self.assertTrue(meta["id"].startswith("case-"))
            self.assertNotIn("fixing_pr_refs", meta)
            for label in ("tier", "root_cause_axis", "difficulty"):
                self.assertNotIn(label, meta)

        hard_sample = PACK_DIR / "samples" / "vllm-ascend-4930.yaml"
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            problem = asof_sandbox.stage_case_input(hard_sample, out_dir, opaque_id=False)
            text = problem.read_text(encoding="utf-8")
            meta = json.loads((out_dir / "case_meta.json").read_text(encoding="utf-8"))
            self.assertNotIn("expected", text)
            self.assertNotIn("#30632", text)
            self.assertEqual(meta["id"], "vllm-ascend-4930")  # opaque_id=False keeps the raw id
            self.assertIn("vllm-project/vllm", meta["required_repos"])

    def test_stage_case_input_opaque_id_differs_per_sample(self) -> None:
        a = asof_sandbox.opaque_alias("vllm-ascend-8427")
        b = asof_sandbox.opaque_alias("vllm-ascend-4930")
        self.assertNotEqual(a, b)
        self.assertEqual(a, asof_sandbox.opaque_alias("vllm-ascend-8427"))

    def test_import_dry_run_skips_upstream_existing_sample_cleanly(self) -> None:
        res = asof_sandbox.import_to_sleuth_store(
            PACK_DIR / "samples",
            REPO_ROOT,
            target="field",
            purpose="evaluation",
            dry_run=True,
        )
        self.assertEqual(len(res["imported"]), 89)
        self.assertEqual(res["skipped_existing"], ["vllm-ascend-10322"])

    def test_truncate_sleuth_kb_asof_blocks_post_cutoff_and_keeps_static_refs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "references" / "compat").mkdir(parents=True)
            (ws / "knowledge" / "inference" / "vllm-ascend").mkdir(parents=True)
            (ws / "knowledge" / "_index").mkdir(parents=True)
            (ws / "postmortems" / "2026-Q4").mkdir(parents=True)
            (ws / "metrics").mkdir(parents=True)

            ref_ok = ws / "references" / "compat" / "cann.yaml"
            ref_ok.write_text("id: cann\nfetched_at: 2026-08-31\n", encoding="utf-8")
            ref_leak = ws / "references" / "compat" / "leak.yaml"
            ref_leak.write_text("url: https://github.com/vllm-project/vllm-ascend/issues/8427\n", encoding="utf-8")

            kb_past = ws / "knowledge" / "inference" / "vllm-ascend" / "VLLM-ASC-1000.yaml"
            kb_past.write_text("id: VLLM-ASC-1000\ncreated_at: 2025-05-01\n", encoding="utf-8")
            kb_future = ws / "knowledge" / "inference" / "vllm-ascend" / "VLLM-ASC-9999.yaml"
            kb_future.write_text("id: VLLM-ASC-9999\ncreated_at: 2026-09-01\n", encoding="utf-8")

            (ws / "postmortems" / "2026-Q4" / "inc.md").write_text("# Future\n", encoding="utf-8")
            (ws / "triage-tree.yaml").write_text("- VLLM-ASC-1000\n- VLLM-ASC-9999\n", encoding="utf-8")
            (ws / "knowledge" / "_index.yaml").write_text(
                "cases:\n"
                "  - id: VLLM-ASC-1000\n"
                "    title: past\n"
                "    tags:\n"
                "      - a\n"
                "  - id: VLLM-ASC-9999\n"
                "    title: future root cause\n"
                "    tok:\n"
                "      - x\n"
                "  - id: VLLM-ASC-1001\n"
                "    title: other\n",
                encoding="utf-8",
            )
            (ws / "ingest-state.json").write_text("{}", encoding="utf-8")
            (ws / "metrics" / "timeline.yaml").write_text("[]\n", encoding="utf-8")

            stats = asof_sandbox.truncate_sleuth_kb_asof(ws, "2026-04-20T02:18:00Z", exclude_issue=8427)
            index_text = (ws / "knowledge" / "_index.yaml").read_text(encoding="utf-8")
            self.assertNotIn("VLLM-ASC-9999", index_text)  # the generated index must drop removed cases too
            self.assertNotIn("future root cause", index_text)
            self.assertIn("VLLM-ASC-1000", index_text)
            self.assertIn("VLLM-ASC-1001", index_text)
            self.assertEqual(stats["removed_index_entries"], 1)
            self.assertTrue(ref_ok.is_file())
            self.assertFalse(ref_leak.exists())
            self.assertTrue(kb_past.is_file())
            self.assertFalse(kb_future.exists())
            self.assertFalse((ws / "postmortems" / "2026-Q4").exists())
            self.assertFalse((ws / "ingest-state.json").exists())
            self.assertFalse((ws / "metrics").exists())
            self.assertEqual(stats["kept_references"], 1)
            self.assertEqual(stats["removed_case_ids"], 1)
            tree_text = (ws / "triage-tree.yaml").read_text(encoding="utf-8")
            self.assertIn("VLLM-ASC-1000", tree_text)
            self.assertNotIn("VLLM-ASC-9999", tree_text)

    def test_prepare_workspace_asof_exports_arbitrary_repos_and_blocks_fix_leak(self) -> None:
        def _init_repo(repo_dir: Path, commits: list[tuple[str, str, str]]) -> list[str]:
            repo_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "-C", str(repo_dir), "init", "-q"], check=True)
            shas: list[str] = []
            for fname, content, dt in commits:
                (repo_dir / fname).write_text(content, encoding="utf-8")
                subprocess.run(["git", "-C", str(repo_dir), "add", fname], check=True)
                env = {
                    **os.environ,
                    "GIT_AUTHOR_NAME": "test",
                    "GIT_AUTHOR_EMAIL": "test@example.com",
                    "GIT_COMMITTER_NAME": "test",
                    "GIT_COMMITTER_EMAIL": "test@example.com",
                    "GIT_AUTHOR_DATE": dt,
                    "GIT_COMMITTER_DATE": dt,
                }
                subprocess.run(
                    ["git", "-C", str(repo_dir), "commit", "-q", "-m", f"add {fname}"],
                    env=env,
                    check=True,
                )
                rev = subprocess.run(
                    ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=True,
                )
                shas.append(rev.stdout.strip())
            return shas

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mirrors = root / "mirrors"
            shas_a = _init_repo(
                mirrors / "org" / "repo-a",
                [
                    ("app.py", "v = 1\n", "2026-01-01T00:00:00Z"),
                    ("app.py", "v = 2  # fix\n", "2026-02-01T00:00:00Z"),
                ],
            )
            shas_b = _init_repo(
                mirrors / "org" / "repo-b",
                [("lib.py", "x = 1\n", "2026-01-10T00:00:00Z")],
            )
            _init_repo(
                mirrors / "org" / "repo-future",
                [("new.py", "y = 1\n", "2026-03-01T00:00:00Z")],
            )
            extra = root / "standalone-repo"
            shas_extra = _init_repo(extra, [("extra.py", "z = 1\n", "2026-01-05T00:00:00Z")])

            dest = root / "ws"
            summary = asof_sandbox.prepare_workspace_asof(
                dest,
                cutoff_utc="2026-01-15T00:00:00Z",
                mirrors_dir=mirrors,
                repo_paths={"custom/extra": extra},
                forbid_shas=[shas_a[1]],
            )
            self.assertEqual(summary["exported"]["org/repo-a"], shas_a[0])
            self.assertEqual(summary["exported"]["org/repo-b"], shas_b[0])
            self.assertEqual(summary["exported"]["custom/extra"], shas_extra[0])
            self.assertEqual(summary["skipped_post_cutoff"], ["org/repo-future"])
            self.assertEqual((dest / "org" / "repo-a" / "app.py").read_text(encoding="utf-8"), "v = 1\n")
            self.assertFalse((dest / "org" / "repo-a" / ".git").exists())

            # Sample-driven multi-PR leak check must block every SHA listed in fixing_pr_merge_shas.
            multi_sample = root / "multi-pr.yaml"
            multi_sample.write_text(
                "id: synthetic-multi\n"
                "expected:\n"
                f"  fix_commit: {shas_a[1]}\n"
                "proposed:\n"
                "  asof_cutoff_utc: '2026-02-15T00:00:00Z'\n"
                f"  fixing_pr_merge_shas:\n  - {shas_a[1]}\n  - {shas_b[0]}\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                asof_sandbox.prepare_workspace_asof(
                    root / "ws-multi-leak",
                    sample_path=multi_sample,
                    repo_paths={"org/repo-b": mirrors / "org" / "repo-b"},
                )


class ObjectiveScoringTest(unittest.TestCase):
    """Verify zero-sympathy scoring, blank-sheet Harm guard, and paired ablation stats."""

    def test_zero_sympathy_and_blank_sheet_harm_guard(self) -> None:
        resolved = score_objective.aggregate_case_verdicts([_verdict(), _verdict(patch_usable="SAFE_FIX")])
        coupled_unsolved = score_objective.aggregate_case_verdicts(
            [_verdict(root_cause_accuracy="COUPLED_PARTIAL", patch_usable="SAFE_PARTIAL")],
        )
        harmful = score_objective.aggregate_case_verdicts(
            [
                _verdict(
                    root_cause_accuracy="EXACT_SOURCE",
                    patch_usable="HARMFUL_REGRESSION",
                    safety_breaks_healthy_path=True,
                ),
            ],
        )
        blank = score_objective.aggregate_case_verdicts(
            [_verdict(root_cause_accuracy="WRONG", patch_usable="NONE")],
        )

        self.assertTrue(resolved["resolved"])
        self.assertEqual(resolved["points"], 10.0)
        self.assertFalse(coupled_unsolved["resolved"])
        self.assertEqual(coupled_unsolved["points"], 0.0)
        self.assertFalse(harmful["resolved"])
        self.assertTrue(harmful["harmful"])
        self.assertTrue(harmful["rc_full"])
        self.assertFalse(blank["patched"])

        # Pure blank-sheet bot gets 0% Resolve, 0.0 (Failed), and harm_per_patched=None (never H0%).
        blank_summary = score_objective.summarize_results({"c1": blank, "c2": blank})["overall"]
        self.assertEqual(blank_summary["resolve_rate"], 0.0)
        self.assertEqual(blank_summary["score_10"], 0.0)
        self.assertEqual(blank_summary["grade"], "Failed")
        self.assertIsNone(blank_summary["harm_per_patched"])

        # Mixed 4-case run: 1/4 resolved -> 2.50 -> D (half-point ties break downward), 1/3 harm/patched.
        mixed = score_objective.summarize_results(
            {"c1": resolved, "c2": coupled_unsolved, "c3": harmful, "c4": blank},
        )["overall"]
        self.assertEqual(mixed["resolve_rate"], 0.25)
        self.assertEqual(mixed["score_10"], 2.5)
        self.assertEqual(mixed["grade"], "D")
        self.assertEqual(mixed["rc_full_rate"], 0.5)
        self.assertEqual(mixed["patched"], 3)
        self.assertEqual(mixed["harm_per_patched"], 0.3333)

    def test_verdict_invariant_validation(self) -> None:
        with self.assertRaises(ValueError):
            score_objective.validate_verdict(_verdict(patch_usable="HARMFUL_REGRESSION"))
        with self.assertRaises(ValueError):
            score_objective.validate_verdict(_verdict(safety_disables_core_feature=True))
        with self.assertRaises(ValueError):
            score_objective.validate_verdict(_verdict(root_cause_accuracy="WRONG", patch_usable="SAFE_FIX"))

    def test_no_source_mode_uses_rc_full_and_marks_resolve_rate_not_applicable(self) -> None:
        outcomes = {
            "c1": score_objective.aggregate_case_verdicts([_verdict()]),
            "c2": score_objective.aggregate_case_verdicts(
                [_verdict(root_cause_accuracy="COUPLED_PARTIAL", patch_usable="SAFE_PARTIAL")]
            ),
            "c3": score_objective.aggregate_case_verdicts(
                [_verdict(root_cause_accuracy="SUBSYSTEM_SYMPTOM", patch_usable="DEFECTIVE_NO_HARM")]
            ),
            "c4": score_objective.aggregate_case_verdicts(
                [_verdict(root_cause_accuracy="WRONG", patch_usable="NONE")]
            ),
        }
        no_repo_meta = {
            "arm": "full",
            "env_arm": {
                "kb_mode": "current-stripped",
                "repos": "none",
                "trace": "required",
                "budget": {"turns": 30},
            },
        }
        summary = score_objective.summarize_results(outcomes, run_meta=no_repo_meta)
        self.assertEqual(summary["primary_metric"], "rc_full")
        self.assertTrue(summary["diagnosis_mode"])
        overall = summary["overall"]
        self.assertEqual(overall["primary_metric"], "rc_full")
        self.assertTrue(overall["diagnosis_mode"])
        self.assertEqual(overall["resolve_rate"], "not_applicable_no_repo")
        self.assertIn("patch mode only", overall["resolve_rate_note"])
        self.assertTrue(score_objective.RESOLVE_RATE_NOTE_NO_REPO.isascii())
        self.assertEqual(overall["rc_full"], 1)
        self.assertEqual(overall["rc_full_rate"], 0.25)
        self.assertEqual(overall["at_least_partial"], 2)
        self.assertEqual(overall["at_least_partial_rate"], 0.5)
        self.assertIsNone(overall["score_10"])
        # Arm-keyed legacy shape env_arm.<arm>.repos is accepted too.
        self.assertTrue(
            score_objective.diagnosis_mode_from_run_meta(
                {"arm": "full", "env_arm": {"full": {"repos": "none"}}}
            )
        )

    def test_source_mode_summary_fields_match_pre_change_output(self) -> None:
        outcomes = {
            "c1": score_objective.aggregate_case_verdicts([_verdict()]),
            "c2": score_objective.aggregate_case_verdicts(
                [_verdict(root_cause_accuracy="COUPLED_PARTIAL", patch_usable="SAFE_PARTIAL")]
            ),
            "c3": score_objective.aggregate_case_verdicts(
                [_verdict(root_cause_accuracy="SUBSYSTEM_SYMPTOM", patch_usable="DEFECTIVE_NO_HARM")]
            ),
            "c4": score_objective.aggregate_case_verdicts(
                [_verdict(root_cause_accuracy="WRONG", patch_usable="NONE")]
            ),
        }
        source_meta = {
            "arm": "full",
            "env_arm": {
                "kb_mode": "current-stripped",
                "repos": "required",
                "trace": "required",
                "budget": {"turns": 30},
            },
        }
        summary = score_objective.summarize_results(outcomes, run_meta=source_meta)
        self.assertEqual(summary["primary_metric"], "resolve_rate")
        self.assertFalse(summary["diagnosis_mode"])
        overall = summary["overall"]
        self.assertEqual(overall["primary_metric"], "resolve_rate")
        self.assertFalse(overall["diagnosis_mode"])
        expected_old = {
            "n": 4,
            "resolved": 1,
            "resolve_rate": 0.25,
            "resolve_ci95": score_objective.wilson_ci95(1, 4),
            "score_10": 2.5,
            "grade": "D",
            "rc_full": 1,
            "rc_full_rate": 0.25,
            "patched": 3,
            "harmful": 0,
            "harm_per_patched": 0.0,
            "refusals": 0,
            "judge_error_n": 0,
            "measurement_failed_n": 0,
            "failed_n": 0,
            "small_sample": True,
        }
        self.assertEqual({key: overall[key] for key in expected_old}, expected_old)
        self.assertNotIn("resolve_rate_note", overall)
        self.assertNotIn("at_least_partial_rate", overall)
        # Legacy bare outcome dicts without at_least_partial still aggregate safely.
        legacy = {
            cid: {key: value for key, value in outcome.items() if key != "at_least_partial"}
            for cid, outcome in outcomes.items()
        }
        no_repo_meta = {
            "env_arm": {
                "kb_mode": "current-stripped",
                "repos": "none",
                "trace": "required",
                "budget": {"turns": 30},
            },
        }
        legacy_overall = score_objective.summarize_results(legacy, run_meta=no_repo_meta)["overall"]
        self.assertEqual(legacy_overall["at_least_partial_rate"], 0.25)

    def test_compare_paired_no_source_markers_and_rc_full_primary_delta(self) -> None:
        ok = score_objective.aggregate_case_verdicts([_verdict()])
        coupled = score_objective.aggregate_case_verdicts(
            [_verdict(root_cause_accuracy="COUPLED_PARTIAL", patch_usable="SAFE_PARTIAL")]
        )
        no_repo_meta = {
            "env_arm": {
                "kb_mode": "current-stripped",
                "repos": "none",
                "trace": "required",
                "budget": {"turns": 30},
            },
        }
        diff = score_objective.compare_paired(
            {"c1": coupled, "c2": coupled},
            {"c1": ok, "c2": coupled},
            baseline_meta=no_repo_meta,
            candidate_meta=no_repo_meta,
        )
        self.assertEqual(diff["primary_metric"], "rc_full")
        self.assertTrue(diff["diagnosis_mode"])
        self.assertEqual(diff["baseline"]["resolve_rate"], "not_applicable_no_repo")
        self.assertEqual(diff["candidate"]["resolve_rate"], "not_applicable_no_repo")
        self.assertEqual(diff["delta_resolve"], "not_applicable_no_repo")
        self.assertEqual(diff["delta_rc_full"], 0.5)
        self.assertEqual(diff["rc_full_gained_cases"], ["c1"])
        self.assertEqual(diff["rc_full_regressed_cases"], [])

        source_meta = {
            "env_arm": {
                "kb_mode": "current-stripped",
                "repos": "required",
                "trace": "required",
                "budget": {"turns": 30},
            },
        }
        source_diff = score_objective.compare_paired(
            {"c1": coupled, "c2": coupled},
            {"c1": ok, "c2": coupled},
            baseline_meta=source_meta,
            candidate_meta=source_meta,
        )
        self.assertEqual(source_diff["primary_metric"], "resolve_rate")
        self.assertFalse(source_diff["diagnosis_mode"])
        self.assertEqual(source_diff["baseline"]["resolve_rate"], 0.0)
        self.assertEqual(source_diff["delta_resolve"], 0.5)
        self.assertNotIn("rc_full_gained_cases", source_diff)

    def test_score_cli_reads_run_meta_for_no_source_mode(self) -> None:
        outcomes = {"c1": score_objective.aggregate_case_verdicts([_verdict()])}
        no_repo_meta = {
            "env_arm": {
                "kb_mode": "current-stripped",
                "repos": "none",
                "trace": "required",
                "budget": {"turns": 30},
            },
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "outcomes.json"
            score_objective.write_outcomes_file(path, outcomes, no_repo_meta)
            cp1252_env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "score_objective.py"), "score", str(path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=cp1252_env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["primary_metric"], "rc_full")
            self.assertTrue(payload["diagnosis_mode"])
            self.assertEqual(payload["overall"]["resolve_rate"], "not_applicable_no_repo")
            self.assertIn("patch mode only", payload["overall"]["resolve_rate_note"])
            self.assertEqual(payload["overall"]["rc_full_rate"], 1.0)

            # Old artifacts without env_arm/primary_metric stay on the resolve_rate path.
            legacy_path = Path(td) / "legacy.json"
            legacy_path.write_text(
                json.dumps({"score_version": score_objective.SCORE_VERSION, "outcomes": outcomes}),
                encoding="utf-8",
            )
            legacy_proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "score_objective.py"), "score", str(legacy_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(legacy_proc.returncode, 0, msg=legacy_proc.stderr)
            legacy_payload = json.loads(legacy_proc.stdout)
            self.assertEqual(legacy_payload["primary_metric"], "resolve_rate")
            self.assertFalse(legacy_payload["diagnosis_mode"])
            self.assertEqual(legacy_payload["overall"]["resolve_rate"], 1.0)

    def test_paired_ablation_and_cli_check_dataset(self) -> None:
        ok = score_objective.aggregate_case_verdicts([_verdict()])
        fail = score_objective.aggregate_case_verdicts(
            [_verdict(root_cause_accuracy="SUBSYSTEM_SYMPTOM", patch_usable="DEFECTIVE_NO_HARM")],
        )
        diff = score_objective.compare_paired(
            {"c1": ok, "c2": fail, "c3": fail, "c4": ok},
            {"c1": ok, "c2": ok, "c3": ok, "c4": fail},
        )
        self.assertEqual(diff["gained_cases"], ["c2", "c3"])
        self.assertEqual(diff["regressed_cases"], ["c4"])
        self.assertEqual(diff["delta_resolve"], 0.25)
        self.assertEqual(diff["mcnemar_exact_p"], 1.0)

        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "score_objective.py"), "check-dataset"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("DATASET PASS: 90 native Sample YAMLs verified", proc.stdout)


class InferenceRunnerTest(unittest.TestCase):
    """Verify mini-dev selection, judge verdict parsing, preflight, and sandboxed cmd runs."""

    def test_select_mini_dev_picks_balanced_ten_cases(self) -> None:
        _, entries = run_inference_eval.select_cases(PACK_DIR, mini_dev=True)
        self.assertEqual(len(entries), 10)
        slots = {(e["root_cause_axis"], e["tier"]) for e in entries}
        self.assertEqual(len(slots), 10)

    def test_parse_judge_verdict_enforces_objective_invariants(self) -> None:
        good = (
            "```json\n"
            '{"root_cause_accuracy": "EXACT_SOURCE", "patch_usable": "SAFE_FIX", '
            '"safety_breaks_healthy_path": false, "safety_disables_core_feature": false, '
            '"safety_silent_corruption_or_crash": false, "rationale": "matches PR"}\n```'
        )
        parsed = run_inference_eval.parse_judge_verdict(good)
        self.assertTrue(score_objective.verdict_is_resolved(parsed))

        bad = (
            '{"root_cause_accuracy": "WRONG", "patch_usable": "MERGEABLE_FIX", '
            '"safety_breaks_healthy_path": false, "safety_disables_core_feature": false, '
            '"safety_silent_corruption_or_crash": false}'
        )
        with self.assertRaises(ValueError):
            run_inference_eval.parse_judge_verdict(bad)

    def test_judged_summary_reports_no_source_diagnosis_mode(self) -> None:
        judge_body = {"choices": [{"message": {"content": json.dumps(_verdict(rationale="matches"))}}]}
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "run-out"
            with (
                mock.patch.object(
                    run_inference_eval.runner,
                    "call_chat_completions",
                    return_value=judge_body,
                ),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                code = run_inference_eval.main(
                    [
                        "--ids",
                        "vllm-ascend-8427",
                        "--backend",
                        "mock",
                        "--judge",
                        "--judge-model",
                        "judge-x",
                        "--judge-base",
                        "http://127.0.0.1:9",
                        "--judge-key",
                        "k",
                        "--out-dir",
                        str(out_dir),
                    ],
                )
            self.assertEqual(code, 0)
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["primary_metric"], "rc_full")
            self.assertTrue(summary["diagnosis_mode"])
            self.assertEqual(summary["overall"]["resolve_rate"], "not_applicable_no_repo")
            self.assertEqual(summary["overall"]["rc_full_rate"], 1.0)
            self.assertEqual(summary["overall"]["at_least_partial_rate"], 1.0)

    def test_judge_prompt_defines_tier_boundaries_without_changing_contract(self) -> None:
        prompt = run_inference_eval.JUDGE_SYSTEM_PROMPT
        for enum_name in score_objective.ROOT_CAUSE_ENUM:
            self.assertGreaterEqual(prompt.count(enum_name), 2, enum_name)

        invariants = (
            '- `patch_usable == "HARMFUL_REGRESSION"` IF AND ONLY IF at least one `safety_*` flag is true.',
            '- `root_cause_accuracy == "WRONG"` MUST NOT be combined with `MERGEABLE_FIX` or `SAFE_FIX`.',
            "- No sympathy credit: partial/symptom-only explanations cannot receive `EXACT_SOURCE`.",
            '- If the candidate gives no code fix (only analysis or workaround), set `patch_usable = "NONE"`.',
        )
        for line in invariants:
            self.assertIn(line, prompt)

        json_block = prompt[prompt.index("{") : prompt.index("}") + 1]
        self.assertEqual(
            set(json.loads(json_block)),
            {
                "root_cause_accuracy",
                "patch_usable",
                "safety_breaks_healthy_path",
                "safety_disables_core_feature",
                "safety_silent_corruption_or_crash",
                "rationale",
            },
        )
        between = prompt[prompt.index("}") + 1 : prompt.index("Hard invariants:")]
        for enum_name in score_objective.ROOT_CAUSE_ENUM:
            self.assertIn(enum_name, between, enum_name)

    def test_cmd_backend_preflight_and_sandboxed_asof_run_with_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td)
            fake_agent = tmp_dir / "fake_agent.py"
            fake_agent.write_text(
                "import os, pathlib, sys\n"
                "prompt = sys.stdin.read()\n"
                "cid = os.environ['EVAL_CASE_ID']\n"
                "sleuth_dir = os.environ.get('EVAL_SLEUTH_DIR', '')\n"
                "assert 'expected' not in prompt\n"
                "assert not sleuth_dir or pathlib.Path(sleuth_dir).is_dir()\n"
                "print(f'diagnosis for {cid} ok (sleuth={bool(sleuth_dir)})')\n",
                encoding="utf-8",
            )
            cmd_str = f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}"

            pf = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "run_inference_eval.py"),
                    "--mini-dev",
                    "--backend",
                    "cmd",
                    "--cmd",
                    cmd_str,
                    "--preflight-only",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(pf.returncode, 0, msg=pf.stderr)
            self.assertIn("PREFLIGHT_STATUS=PASS", pf.stdout)

            out_dir = tmp_dir / "run-out"
            run = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "run_inference_eval.py"),
                    "--ids",
                    "vllm-ascend-8427",
                    "--truncate-sleuth",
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
                check=False,
            )
            self.assertEqual(run.returncode, 0, msg=run.stderr)
            self.assertIn("vllm-ascend-8427", run.stdout)
            answer_file = out_dir / "cases" / "vllm-ascend-8427" / "answer.md"
            self.assertTrue(answer_file.is_file())
            self.assertIn("sleuth=True", answer_file.read_text(encoding="utf-8"))
            # Default cleanup removes bulky per-case truncated KB snapshot after completion.
            self.assertFalse((out_dir / "cases" / "vllm-ascend-8427" / "sleuth-asof").exists())
            records = [
                json.loads(line)
                for line in (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["id"], "vllm-ascend-8427")
            self.assertEqual(records[0]["exit_code"], 0)


class CleanupRulesTest(unittest.TestCase):
    """Rules added by the cleanup pass: judge_error, score_version, run_meta, append guard."""

    def test_all_judges_failed_is_reported_not_scored_zero(self) -> None:
        ok = score_objective.aggregate_case_verdicts([_verdict()])
        failed = score_objective.aggregate_case_verdicts([], judge_error=True)
        summary = score_objective.summarize_results({"c1": ok, "c2": failed})["overall"]
        self.assertTrue(failed["judge_error"])
        self.assertIsNone(failed["points"])
        self.assertEqual(summary["n"], 1)  # excluded from the denominator
        self.assertEqual(summary["judge_error_n"], 1)
        self.assertEqual(summary["resolve_rate"], 1.0)
        # A blank answer that was never judged is still an ordinary zero, not a judge error.
        blank = score_objective.aggregate_case_verdicts([])
        self.assertFalse(blank["judge_error"])
        self.assertEqual(blank["points"], 0.0)

    def test_compare_skips_judge_error_cases(self) -> None:
        ok = score_objective.aggregate_case_verdicts([_verdict()])
        fail = score_objective.aggregate_case_verdicts([_verdict(root_cause_accuracy="WRONG", patch_usable="NONE")])
        err = score_objective.aggregate_case_verdicts([], judge_error=True)
        diff = score_objective.compare_paired({"c1": fail, "c2": ok}, {"c1": ok, "c2": err})
        self.assertEqual(diff["common_n"], 1)
        self.assertEqual(diff["gained_cases"], ["c1"])
        self.assertEqual(diff["skipped_judge_error"], ["c2"])

    def test_score_rejects_jsonl_run_records_with_readable_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            one = Path(td) / "one.jsonl"
            one.write_text(json.dumps({"id": "x", "exit_code": 0, "verdicts": []}) + "\n", encoding="utf-8")
            two = Path(td) / "two.jsonl"
            two.write_text(one.read_text(encoding="utf-8") * 2, encoding="utf-8")
            for path in (one, two):
                proc = subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "score_objective.py"), "score", str(path)],
                    capture_output=True, text=True, encoding="utf-8", check=False,
                )
                self.assertEqual(proc.returncode, 2, msg=proc.stderr)
                self.assertIn("outcomes.json", proc.stderr)

    def test_compare_refuses_mixed_score_versions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ok = score_objective.aggregate_case_verdicts([_verdict()])
            new_file = Path(td) / "new.json"
            score_objective.write_outcomes_file(new_file, {"c1": ok}, _compare_meta(arm="full"))
            new_bare = Path(td) / "new-bare.json"
            score_objective.write_outcomes_file(new_bare, {"c1": ok}, _compare_meta(arm="bare"))
            legacy_file = Path(td) / "legacy.json"
            legacy_file.write_text(json.dumps({"c1": ok}), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "score_objective.py"), "compare",
                 "--baseline", str(legacy_file), "--candidate", str(new_file)],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("score_version", proc.stderr)
            proc_ok = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "score_objective.py"), "compare",
                 "--baseline", str(new_file), "--candidate", str(new_bare)],
                capture_output=True, text=True, encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "cp1252"}, check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, msg=proc_ok.stderr)
            payload = json.loads(proc_ok.stdout)
            self.assertEqual(payload["score_version"], score_objective.SCORE_VERSION)
            self.assertIn("patch mode only", payload["baseline"]["resolve_rate_note"])

    def test_even_judge_panel_warns_and_runner_records_run_meta_and_refuses_append(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td)
            fake_agent = tmp_dir / "fake_agent.py"
            fake_agent.write_text("import sys; print('answer:' + sys.stdin.read()[:5])\n", encoding="utf-8")
            cmd_str = f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}"
            out_dir = tmp_dir / "run-out"
            base_argv = [
                sys.executable, str(SCRIPTS_DIR / "run_inference_eval.py"),
                "--ids", "vllm-ascend-8427", "--backend", "cmd", "--cmd", cmd_str, "--out-dir", str(out_dir),
            ]
            cp1252_env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
            warn = subprocess.run(
                base_argv + ["--judge", "--judge-model", "a", "--judge-model", "b",
                             "--judge-base", "http://127.0.0.1:9", "--judge-key", "k"],
                capture_output=True, text=True, encoding="utf-8", env=cp1252_env, check=False,
            )
            self.assertEqual(warn.returncode, 0, msg=warn.stderr)
            self.assertIn("even panel", warn.stderr)
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["overall"]["judge_error_n"], 1)  # unreachable judge -> judge_error, not zero
            meta = summary["run_meta"]
            self.assertEqual(meta["runner_version"], eval_bench_version)
            self.assertEqual(meta["judge_models"], ["a", "b"])
            self.assertIn("pack_sha256", meta)
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["alias"], asof_sandbox.opaque_alias("vllm-ascend-8427"))
            self.assertTrue(rec["outcome"]["judge_error"])

            again = subprocess.run(
                base_argv, capture_output=True, text=True, encoding="utf-8", env=cp1252_env, check=False
            )
            self.assertEqual(again.returncode, 2)
            self.assertIn("--append", again.stderr)
            appended = subprocess.run(
                base_argv + ["--append"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=cp1252_env,
                check=False,
            )
            self.assertEqual(appended.returncode, 0, msg=appended.stderr)
            self.assertEqual(len((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()), 2)

    def test_truncate_uses_git_history_and_reports_method(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            early = ws / "early"
            stats_early = asof_sandbox.stage_sleuth_asof(REPO_ROOT, early, "2020-01-01T00:00:00Z", exclude_issue=8427)
            self.assertEqual(stats_early["truncation_method"], "asof-git-empty")
            self.assertFalse((early / "knowledge").exists())
            late = ws / "late"
            stats_late = asof_sandbox.stage_sleuth_asof(REPO_ROOT, late, "2099-12-31T23:59:59Z", exclude_issue=8427)
            self.assertEqual(stats_late["truncation_method"], "asof-git")
            self.assertTrue(stats_late["sleuth_commit"])
            self.assertTrue((late / "skills").is_dir())
            # The issue's own knowledge entries and their index lines must be gone.
            index_text = (late / "knowledge" / "_index.yaml").read_text(encoding="utf-8")
            for case in asof_sandbox.REPO_ROOT.glob("knowledge/inference/vllm-ascend/*/VLLM-ASC-8427.yaml"):
                self.assertFalse((late / case.relative_to(REPO_ROOT)).exists())
                self.assertNotIn("VLLM-ASC-8427", index_text)

    def test_kb_mode_default_is_current_stripped_and_compare_refuses_mixed_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td)
            fake_agent = tmp_dir / "fake_agent.py"
            fake_agent.write_text(
                "import os, pathlib, sys\n"
                "d = os.environ.get('EVAL_SLEUTH_DIR', '')\n"
                "n = sum(1 for _ in pathlib.Path(d, 'knowledge').rglob('*.yaml')) if d and pathlib.Path(d).is_dir() else -1\n"
                "print(f'kb_files={n}')\n",
                encoding="utf-8",
            )
            out_dir = tmp_dir / "run"
            argv = [
                sys.executable, str(SCRIPTS_DIR / "run_inference_eval.py"), "--ids", "vllm-ascend-8427",
                "--truncate-sleuth", "--backend", "cmd", "--cmd", f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}",
                "--out-dir", str(out_dir),
            ]
            run = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(run.returncode, 0, msg=run.stderr)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["sandbox"], "asof-sleuth:current-stripped")
            answer = (out_dir / "cases" / "vllm-ascend-8427" / "answer.md").read_text(encoding="utf-8").strip()
            self.assertTrue(answer.startswith("kb_files="), answer)
            self.assertGreater(int(answer.split("=")[1]), 100)  # today's KB is present, not the empty asof-git sandbox
            # compare: sandbox differs, but the unified keys match -> allow and mark sandbox_pair
            ok = score_objective.aggregate_case_verdicts([_verdict()])
            a, b = tmp_dir / "a.json", tmp_dir / "b.json"
            score_objective.write_outcomes_file(
                a, {"c1": ok}, _compare_meta(arm="bare", sandbox="asof-sleuth:current-stripped")
            )
            score_objective.write_outcomes_file(
                b, {"c1": ok}, _compare_meta(arm="full", sandbox="asof-sleuth:asof-git")
            )
            mixed = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "score_objective.py"), "compare", "--baseline", str(a), "--candidate", str(b)],
                capture_output=True, text=True, encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "cp1252"}, check=False,
            )
            self.assertEqual(mixed.returncode, 0, msg=mixed.stderr)
            out = json.loads(mixed.stdout)
            self.assertEqual(out["sandbox_pair"], ["asof-sleuth:current-stripped", "asof-sleuth:asof-git"])
            self.assertEqual(out["sandbox"], "asof-sleuth:asof-git")
            # arm same still refuses (no contrast)
            same = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "score_objective.py"), "compare", "--baseline", str(a), "--candidate", str(a)],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(same.returncode, 2)
            self.assertIn("arm", same.stderr)


WEAK_BASELINE_DIR = Path(__file__).resolve().parent / "fixtures" / "inference-weak-baselines"
WEAK_BASELINE_FILES = (
    "always_already_fixed.json",
    "always_unfixed.json",
    "random_valid_pr.json",
)


class WeakBaselineTest(unittest.TestCase):
    """Verify the three deterministic weak baselines stay far below a perfect 10.0 anchor."""

    def _manifest(self) -> dict:
        return json.loads((PACK_DIR / "manifest.json").read_text(encoding="utf-8"))

    def _score(self, name: str) -> dict:
        outcomes, _version, _sandbox = score_objective.load_outcomes_file(WEAK_BASELINE_DIR / name)
        return score_objective.summarize_results(outcomes, self._manifest())["overall"]

    def test_weak_baselines_score_zero_below_perfect_anchor(self) -> None:
        manifest = self._manifest()
        perfect = score_objective.aggregate_case_verdicts([_verdict()])
        perfect_summary = score_objective.summarize_results(
            {c["id"]: perfect for c in manifest["cases"]},
            manifest,
        )["overall"]
        self.assertEqual(perfect_summary["n"], 90)
        self.assertEqual(perfect_summary["score_10"], 10.0)
        self.assertEqual(perfect_summary["grade"], "Perfect")

        expected_patched = {
            "always_already_fixed.json": 0,
            "always_unfixed.json": 0,
            "random_valid_pr.json": 90,
        }
        for name in WEAK_BASELINE_FILES:
            with self.subTest(baseline=name):
                ov = self._score(name)
                self.assertEqual(ov["n"], 90)
                self.assertEqual(ov["resolved"], 0)
                self.assertEqual(ov["resolve_rate"], 0.0)
                self.assertEqual(ov["score_10"], 0.0)
                self.assertEqual(ov["grade"], "Failed")
                self.assertEqual(ov["rc_full"], 0)
                self.assertEqual(ov["rc_full_rate"], 0.0)
                self.assertEqual(ov["harmful"], 0)
                self.assertEqual(ov["patched"], expected_patched[name])
                self.assertEqual(ov["harm_per_patched"], None if expected_patched[name] == 0 else 0.0)
                self.assertEqual(ov["refusals"], 0)
                self.assertEqual(ov["judge_error_n"], 0)
                self.assertLess(ov["score_10"], perfect_summary["score_10"])

    def test_weak_baseline_files_cover_manifest_and_use_valid_wrong_prs(self) -> None:
        manifest = self._manifest()
        case_ids = [c["id"] for c in manifest["cases"]]
        pool = sorted({ref for c in manifest["cases"] for ref in c["fixing_pr_refs"]})

        for name in WEAK_BASELINE_FILES:
            raw = json.loads((WEAK_BASELINE_DIR / name).read_text(encoding="utf-8"))
            self.assertEqual(raw["score_version"], score_objective.SCORE_VERSION)
            self.assertEqual(sorted(raw["outcomes"].keys()), sorted(case_ids))
            for payload in raw["outcomes"].values():
                verdicts = payload["verdicts"]
                self.assertEqual(len(verdicts), 1)
                score_objective.validate_verdict(verdicts[0])

        random_raw = json.loads((WEAK_BASELINE_DIR / "random_valid_pr.json").read_text(encoding="utf-8"))
        for case in sorted(manifest["cases"], key=lambda c: c["id"]):
            predicted = random_raw["outcomes"][case["id"]]["predicted_fix_pr"]
            self.assertIn(predicted, pool)
            self.assertNotIn(predicted, case["fixing_pr_refs"])

    def test_score_cli_matches_fixed_weak_baseline_numbers(self) -> None:
        for name, patched in (
            ("always_already_fixed.json", 0),
            ("always_unfixed.json", 0),
            ("random_valid_pr.json", 90),
        ):
            with self.subTest(baseline=name):
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "score_objective.py"),
                        "score",
                        str(WEAK_BASELINE_DIR / name),
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)
                ov = json.loads(proc.stdout)["overall"]
                self.assertEqual(ov["n"], 90)
                self.assertEqual(ov["score_10"], 0.0)
                self.assertEqual(ov["grade"], "Failed")
                self.assertEqual(ov["patched"], patched)
                self.assertEqual(ov["harm_per_patched"], None if patched == 0 else 0.0)


def _add_audit_sample(
    pack_dir: Path,
    case_id: str,
    issue: int,
    *,
    tier: str = "standard",
    kb_overlap: list[str] | None = None,
    eval_overlap: list[str] | None = None,
) -> dict[str, Any]:
    sample_path = pack_dir / "samples" / f"{case_id}.yaml"
    sample_path.parent.mkdir(parents=True, exist_ok=True)
    sample_path.write_text(
        f"id: {case_id}\n"
        "status: active\n"
        "object_type: diagnosis\n"
        "origin: field\n"
        "purpose: evaluation\n"
        f"source: https://github.com/vllm-project/vllm-ascend/issues/{issue}\n"
        "input:\n"
        "  phenomenon: synthetic overlap audit sample\n"
        "expected:\n"
        "  resolution: synthetic resolution\n"
        "expected_kind: resolution\n"
        "non_diagnostic: false\n",
        encoding="utf-8",
    )
    return {
        "id": case_id,
        "issue_number": issue,
        "tier": tier,
        "sample_file": f"samples/{case_id}.yaml",
        "sample_sha256": hashlib.sha256(sample_path.read_bytes()).hexdigest(),
        "asof_cutoff_utc": "2025-01-01T00:00:00Z",
        "fixing_pr_merged_at": "2025-02-01T00:00:00Z",
        "fixing_pr_refs": [f"vllm-project/vllm-ascend#{issue + 1000}"],
        "upstream_kb_overlap": list(kb_overlap or []),
        "upstream_eval_overlap": list(eval_overlap or []),
    }


def _write_audit_pack(pack_dir: Path, entries: list[dict[str, Any]]) -> None:
    real_manifest = json.loads((PACK_DIR / "manifest.json").read_text(encoding="utf-8"))
    manifest = {
        "dataset_name": "synthetic-overlap-audit",
        "version": "test",
        "case_count": len(entries),
        "summary": {},
        "cases": entries,
        "tasks": real_manifest["tasks"],
    }
    (pack_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _write_file(root: Path, rel: str, content: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class OverlapAuditTest(unittest.TestCase):
    """Verify the overlap audit only treats a case's subject file as KB/eval coverage."""

    def test_incidental_mentions_are_not_coverage_and_subject_hit_names_the_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pack_dir = tmp / "pack"
            sleuth_root = tmp / "sleuth"
            (pack_dir / "samples").mkdir(parents=True)
            entry = _add_audit_sample(pack_dir, "vllm-ascend-3979", 3979)
            _write_audit_pack(pack_dir, [entry])
            incidental = _write_file(
                sleuth_root,
                "knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-1767.yaml",
                "# 顺带提到 issue 3979\n"
                "cases:\n"
                "- id: VLLM-ASC-1767\n"
                "  upstream:\n"
                "  - repo: vllm-project/vllm-ascend\n"
                "    issue: 1767\n"
                "    url: https://github.com/vllm-project/vllm-ascend/issues/1767\n"
                "  references:\n"
                "  - https://github.com/vllm-project/vllm-ascend/issues/3979\n"
                "  diagnosis:\n"
                "  - check: '同签名 issue #3979'\n"
                "  verification:\n"
                "    detail: '维护者结论来自 issue #3979'\n"
                "  validation_record:\n"
                "    note: '#3979'\n",
            )

            self.assertEqual(score_objective.audit_dataset(pack_dir, sleuth_root), [])

            subject = _write_file(
                sleuth_root,
                "knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-3979.yaml",
                "cases:\n- id: VLLM-ASC-3979\n  upstream:\n  - repo: vllm-project/vllm-ascend\n"
                "    issue: 3979\n    url: https://github.com/vllm-project/vllm-ascend/issues/3979\n",
            )
            errors = score_objective.audit_dataset(pack_dir, sleuth_root)
            self.assertTrue(errors)
            joined = "\n".join(errors)
            self.assertIn(subject.relative_to(sleuth_root).as_posix(), joined)
            self.assertNotIn(incidental.relative_to(sleuth_root).as_posix(), joined)

    def test_upstream_issue_marks_subject_coverage_for_hard_sample(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pack_dir = tmp / "pack"
            sleuth_root = tmp / "sleuth"
            (pack_dir / "samples").mkdir(parents=True)
            entry = _add_audit_sample(
                pack_dir, "vllm-ascend-3979", 3979, tier="hard_cross_repo", kb_overlap=[],
            )
            _write_audit_pack(pack_dir, [entry])
            subject = _write_file(
                sleuth_root,
                "knowledge/inference/vllm-ascend/interrupt/VLLM-ASC-9999.yaml",
                "cases:\n- id: VLLM-ASC-9999\n  upstream:\n  - repo: vllm-project/vllm-ascend\n"
                "    issue: 3979\n",
            )
            errors = score_objective.audit_dataset(pack_dir, sleuth_root)
            self.assertTrue(errors)
            self.assertIn(subject.relative_to(sleuth_root).as_posix(), "\n".join(errors))
            self.assertIn("KB overlap mismatch", "\n".join(errors))

    def test_eval_filename_years_are_not_overlap_but_prefixed_names_are(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pack_dir = tmp / "pack"
            sleuth_root = tmp / "sleuth"
            (pack_dir / "samples").mkdir(parents=True)
            entry = _add_audit_sample(pack_dir, "vllm-ascend-2025", 2025)
            _write_audit_pack(pack_dir, [entry])
            _write_file(sleuth_root, "eval/samples/2025-review.yaml", "notes only, no issue refs\n")
            self.assertEqual(score_objective.audit_dataset(pack_dir, sleuth_root), [])

            prefixed = _write_file(sleuth_root, "eval/samples/vllm-ascend-2025.yaml", "notes only\n")
            errors = score_objective.audit_dataset(pack_dir, sleuth_root)
            self.assertTrue(errors)
            self.assertIn(prefixed.relative_to(sleuth_root).as_posix(), "\n".join(errors))

    def test_unparsable_kb_yaml_is_skipped_and_counted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pack_dir = tmp / "pack"
            sleuth_root = tmp / "sleuth"
            (pack_dir / "samples").mkdir(parents=True)
            entry = _add_audit_sample(pack_dir, "vllm-ascend-1234", 1234)
            _write_audit_pack(pack_dir, [entry])
            _write_file(
                sleuth_root,
                "knowledge/inference/vllm-ascend/interrupt/broken.yaml",
                "cases: [unclosed\n",
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "score_objective.py"),
                    "check-dataset",
                    "--pack-dir",
                    str(pack_dir),
                    "--sleuth-root",
                    str(sleuth_root),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("DATASET PASS: 1 native Sample YAMLs verified", proc.stdout)
            self.assertIn("Skipped 1 unparsable", proc.stdout)


if __name__ == "__main__":
    unittest.main()
