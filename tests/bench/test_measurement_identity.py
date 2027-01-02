"""P4：测量状态与结果标记、超时两支、身份字段与源检出口径、trace 按组别。"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import asof, pack, runner, scorers, stats, tasks  # noqa: E402

INFERENCE_PACK = ROOT / "eval" / "bench" / "inference-v1"
PR_LOOKUP_PACK = ROOT / "eval" / "bench" / "pr-lookup-v1"
QA_PACK = ROOT / "eval" / "bench" / "expert-qa-v1"

inference_runner = pack.load(INFERENCE_PACK / "scripts" / "run_inference_eval.py")
inference_score = pack.load(INFERENCE_PACK / "scripts" / "score_objective.py")
pr_runner = pack.load(PR_LOOKUP_PACK / "scripts" / "run_pr_lookup_eval.py")
pr_score = pack.load(PR_LOOKUP_PACK / "scripts" / "score_objective.py")
qa_runner = pack.load(QA_PACK / "scripts" / "run_qa_eval.py")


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


def _run(argv: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *argv],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, **(env or {})},
        check=False,
    )


def _init_source_checkout(root: Path) -> str:
    (root / "knowledge" / "inference").mkdir(parents=True)
    (root / "references" / "compat").mkdir(parents=True)
    (root / "knowledge" / "inference" / "a.yaml").write_text("id: A\n", encoding="utf-8")
    (root / "references" / "compat" / "b.yaml").write_text("ref: 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], env=env, check=True)
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    ).stdout.strip()


class MeasurementMappingTest(unittest.TestCase):
    def test_inference_provider_refusal_is_valid_blank(self) -> None:
        out = inference_score.aggregate_case_verdicts([], provider_refusal=True)
        self.assertEqual(out["measurement"], "valid")
        self.assertEqual(out["flags"], ["blank"])
        self.assertFalse(out["resolved"])
        self.assertEqual(out["points"], 0.0)
        summary = inference_score.summarize_results({"c1": out})["overall"]
        self.assertEqual(summary["n"], 1)
        self.assertEqual(summary["resolve_rate"], 0.0)
        self.assertEqual(summary["refusals"], 1)

    def test_inference_judge_error_is_measurement_failed_and_not_in_denominator(self) -> None:
        ok = inference_score.aggregate_case_verdicts([_verdict()])
        err = inference_score.aggregate_case_verdicts([], judge_error=True)
        self.assertEqual(err["measurement"], "measurement_failed")
        self.assertEqual(err["flags"], [])
        self.assertIsNone(err["points"])
        summary = inference_score.summarize_results({"ok": ok, "err": err})["overall"]
        self.assertEqual(summary["n"], 1)
        self.assertEqual(summary["judge_error_n"], 1)
        self.assertEqual(summary["measurement_failed_n"], 0)
        self.assertEqual(summary["failed_n"], 1)
        self.assertEqual(summary["resolve_rate"], 1.0)

    def test_inference_harmful_regression_is_valid_harmful_patch(self) -> None:
        harmful = inference_score.aggregate_case_verdicts(
            [
                _verdict(
                    root_cause_accuracy="EXACT_SOURCE",
                    patch_usable="HARMFUL_REGRESSION",
                    safety_breaks_healthy_path=True,
                ),
            ]
        )
        self.assertEqual(harmful["measurement"], "valid")
        self.assertEqual(harmful["flags"], ["harmful_patch"])
        self.assertTrue(harmful["harmful"])
        self.assertFalse(harmful["resolved"])
        self.assertEqual(harmful["points"], 0.0)

    def test_inference_budget_exhausted_is_valid_zero_in_denominator(self) -> None:
        out = inference_score.aggregate_case_verdicts([], budget_exhausted=True)
        self.assertEqual(out["measurement"], "valid")
        self.assertEqual(out["flags"], ["budget_exhausted"])
        self.assertFalse(out["resolved"])
        self.assertEqual(out["points"], 0.0)
        summary = inference_score.summarize_results({"c1": out})["overall"]
        self.assertEqual(summary["n"], 1)
        self.assertEqual(summary["resolve_rate"], 0.0)

    def test_inference_measurement_failed_is_excluded(self) -> None:
        out = inference_score.aggregate_case_verdicts([_verdict()], measurement_failed=True)
        self.assertEqual(out["measurement"], "measurement_failed")
        self.assertEqual(out["flags"], [])
        self.assertIsNone(out["points"])
        summary = inference_score.summarize_results({"c1": out})["overall"]
        self.assertEqual(summary["n"], 0)
        self.assertEqual(summary["measurement_failed_n"], 1)
        self.assertIsNone(summary["resolve_rate"])

    def test_merge_measurement_uses_score_record_and_never_revives_failed(self) -> None:
        rec_valid = scorers.ScoreRecord(
            dimension="evidence",
            scorer="evidence",
            scorer_version="evidence-v1",
            value=0.5,
            applicable=True,
            recorded=True,
            measurement="valid",
            flags=["parse_failed"],
            detail={},
        )
        self.assertEqual(scorers.merge_score_record("valid", ["blank"], rec_valid), ("valid", ["blank", "parse_failed"]))
        self.assertEqual(scorers.merge_score_record("measurement_failed", [], rec_valid)[0], "measurement_failed")
        self.assertEqual(runner.merge_measurement("valid", [], "measurement_failed", [])[0], "measurement_failed")
        rec_failed = scorers.ScoreRecord(
            dimension="evidence",
            scorer="evidence",
            scorer_version="evidence-v1",
            value=None,
            applicable=True,
            recorded=False,
            measurement="measurement_failed",
            flags=[],
            detail={},
        )
        self.assertEqual(scorers.merge_score_record("valid", [], rec_failed), ("measurement_failed", []))

    def test_pr_lookup_sandbox_error_excluded_and_parse_failed_valid_flag(self) -> None:
        manifest = json.loads((PR_LOOKUP_PACK / "manifest.json").read_text(encoding="utf-8"))
        dev_ids = [c["case_id"] for c in manifest["cases"] if c["split"] == "dev"]
        measurements = {dev_ids[0]: {"measurement": "measurement_failed", "flags": []}}
        res = pr_score.evaluate_predictions(PR_LOOKUP_PACK, {}, split="dev", measurements=measurements)
        self.assertEqual(res["overall"]["n"], len(dev_ids) - 1)
        self.assertEqual(res["overall"]["measurement_failed_n"], 1)
        failed_rec = next(r for r in res["per_case"] if r["case_id"] == dev_ids[0])
        self.assertEqual(failed_rec["measurement"], "measurement_failed")

        oracle = json.loads((PR_LOOKUP_PACK / "oracles" / f"{dev_ids[0]}.oracle.json").read_text(encoding="utf-8"))
        parse_failed = pr_score.score_single_case(
            oracle, None, measurement="valid", flags=["parse_failed"]
        )
        self.assertEqual(parse_failed["measurement"], "valid")
        self.assertEqual(parse_failed["flags"], ["parse_failed"])
        agg = pr_score.aggregate_records([parse_failed])
        self.assertEqual(agg["n"], 1)
        self.assertEqual(agg["measurement_failed_n"], 0)

        all_failed = pr_score.aggregate_records([failed_rec])
        self.assertEqual(all_failed["n"], 0)
        self.assertEqual(all_failed["measurement_failed_n"], 1)
        self.assertIsNone(all_failed["strict_resolve_rate"])


class TimeoutSplitTest(unittest.TestCase):
    def test_runner_subprocess_timeout_is_measurement_failed(self) -> None:
        res = runner.cmd_contestant(
            "x",
            cmd=f"{shlex.quote(sys.executable)} -c 'import time; time.sleep(5)'",
            timeout_s=0.1,
        )
        self.assertEqual(res.exit_code, 124)
        self.assertTrue(res.timed_out)
        measurement, flags = runner.classify_measurement(res, budget={"turns": 30})
        self.assertEqual(measurement, "measurement_failed")
        self.assertEqual(flags, [])

    def test_contestant_budget_self_stop_is_valid_budget_exhausted(self) -> None:
        wall = runner.ContestantResult(answer="partial", exit_code=0, elapsed_s=31.0)
        self.assertEqual(
            runner.classify_measurement(wall, budget={"wall_s": 30}),
            ("valid", ["budget_exhausted"]),
        )
        marker = runner.ContestantResult(answer="", exit_code=1, elapsed_s=1.0, error="stop_reason=budget_exhausted")
        self.assertEqual(
            runner.classify_measurement(marker, budget={"turns": 30}),
            ("valid", ["budget_exhausted"]),
        )
        trace_marker = runner.ContestantResult(answer="partial", exit_code=0, elapsed_s=1.0)
        self.assertEqual(
            runner.classify_measurement(
                trace_marker, budget={"turns": 30}, trace_text="stop_reason: budget_exhausted\n"
            ),
            ("valid", ["budget_exhausted"]),
        )

    def test_api_timeout_and_ambiguous_exit_124_are_measurement_failed(self) -> None:
        api_timeout = runner.ContestantResult(
            answer="", exit_code=1, elapsed_s=0.2, error="TimeoutError: timed out", timed_out=True
        )
        self.assertEqual(runner.classify_measurement(api_timeout, budget={"wall_s": 30}), ("measurement_failed", []))
        ambiguous = runner.ContestantResult(answer="", exit_code=124, elapsed_s=0.2, error=None, timed_out=False)
        self.assertEqual(runner.classify_measurement(ambiguous, budget={"turns": 30}), ("measurement_failed", []))

    def test_inference_infra_timeout_record_is_measurement_failed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            agent = tmp / "sleep_agent.py"
            agent.write_text("import time; time.sleep(5)\n", encoding="utf-8")
            out_dir = tmp / "run"
            proc = _run(
                [
                    str(INFERENCE_PACK / "scripts" / "run_inference_eval.py"),
                    "--ids",
                    "vllm-ascend-8427",
                    "--backend",
                    "cmd",
                    "--cmd",
                    f"{shlex.quote(sys.executable)} {shlex.quote(str(agent))}",
                    "--timeout-s",
                    "0.1",
                    "--out-dir",
                    str(out_dir),
                    "--concurrency",
                    "1",
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["measurement"], "measurement_failed")
            self.assertEqual(rec["flags"], [])
            self.assertEqual(rec["exit_code"], 124)


class IdentityFieldsTest(unittest.TestCase):
    def test_asof_digest_and_strip_set_hash_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src"
            _init_source_checkout(src)
            sandbox = root / "sandbox"
            (sandbox / "knowledge").mkdir(parents=True)
            (sandbox / "knowledge" / "a.yaml").write_text("stripped\n", encoding="utf-8")
            self.assertEqual(asof.kb_digest(src), asof.kb_digest(src))
            self.assertEqual(len(asof.kb_digest(src)), 64)
            self.assertNotEqual(asof.kb_digest(src), asof.kb_digest(sandbox))
            self.assertEqual(
                asof.strip_set_sha256([2, 1], [3], ["b.yaml", "a.yaml"]),
                asof.strip_set_sha256([1, 2], [3], ["a.yaml", "b.yaml"]),
            )
            self.assertEqual(len(asof.strip_set_sha256()), 64)
            self.assertEqual(asof.strip_set_sha256(), tasks.strip_set_sha256())
            manifest = json.loads((INFERENCE_PACK / "manifest.json").read_text(encoding="utf-8"))
            cases = manifest["cases"]
            entry = cases[0]
            stripped = inference_runner._strip_set_hash(entry, cases, True)
            self.assertEqual(stripped, asof.overlap_strip_set_sha256(cases, entry["id"]))
            self.assertNotEqual(stripped, asof.strip_set_sha256())
            self.assertEqual(inference_runner._strip_set_hash(entry, cases, False), asof.strip_set_sha256())

    def test_source_checkout_identity_three_commits_alias_and_digest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "source"
            head = _init_source_checkout(src)
            ident = runner.source_checkout_identity(src)
            self.assertEqual(
                set(ident), {"sleuth_commit", "kb_source_commit", "runner_commit", "kb_digest"}
            )
            self.assertEqual(ident["kb_source_commit"], head)
            self.assertEqual(ident["sleuth_commit"], ident["kb_source_commit"])  # 同值别名
            self.assertEqual(ident["runner_commit"], runner.git_head(ROOT))
            self.assertNotEqual(ident["runner_commit"], head)  # 运行器提交与知识库来源提交分开
            self.assertEqual(ident["kb_digest"], asof.kb_digest(src))
            # 不给 sleuth_root：来源就是运行器所在仓库，两个提交号相同
            default = runner.source_checkout_identity(None)
            self.assertEqual(default["kb_source_commit"], default["runner_commit"])
            self.assertEqual(default["kb_digest"], asof.kb_digest(ROOT))
            # stats 的回退读法：新键优先，缺了取 sleuth_commit
            self.assertEqual(stats.runner_commit_from_meta(ident), ident["runner_commit"])
            self.assertEqual(stats.kb_source_commit_from_meta(ident), ident["kb_source_commit"])
            old = {"sleuth_commit": head, "kb_digest": ident["kb_digest"]}
            self.assertEqual(stats.runner_commit_from_meta(old), head)
            self.assertEqual(stats.kb_source_commit_from_meta(old), head)
            self.assertEqual(stats.runner_commit_from_meta({}), stats.UNKNOWN)
            self.assertEqual(stats.runner_commit_from_meta({"runner_commit": None, "sleuth_commit": head}), head)

    def test_run_task_postprocess_fills_new_keys_for_packs_that_do_not_write_them(self) -> None:
        """expert-qa-v1 的 run_qa_eval.py 不改（不写两个新键、不接 --sleuth-root）；run_task 后处理按别名补齐。"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "other-source"
            _init_source_checkout(src)
            out_dir = tmp / "run"
            proc = _run(
                [
                    str(ROOT / "scripts" / "eval_bench" / "run_task.py"), "run", "--task", "expert-qa-bare",
                    "--backend", "mock", "--ids", "DEV-D1-01", "--out-dir", str(out_dir),
                    "--sleuth-root", str(src),  # expert-qa-v1 不接该参数：不传给包内 runner，身份仍取运行器所在仓库
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["dataset"], "expert-qa-v1")
            self.assertEqual(meta["kb_source_commit"], meta["sleuth_commit"])
            self.assertEqual(meta["kb_source_commit"], runner.git_head(ROOT))
            self.assertEqual(meta["runner_commit"], runner.git_head(ROOT))
            self.assertEqual(meta["kb_digest"], asof.kb_digest(ROOT))
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["run_meta_sha256"], runner.meta_sha256(meta))

    def test_inference_identity_fields_and_source_checkout_not_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "source"
            head = _init_source_checkout(src)
            sandbox = tmp / "stripped-sandbox"
            (sandbox / "knowledge").mkdir(parents=True)
            (sandbox / "knowledge" / "a.yaml").write_text("stripped\n", encoding="utf-8")
            out_dir = tmp / "run"
            proc = _run(
                [
                    str(INFERENCE_PACK / "scripts" / "run_inference_eval.py"),
                    "--ids",
                    "vllm-ascend-8427",
                    "--backend",
                    "mock",
                    "--sleuth-root",
                    str(src),
                    "--out-dir",
                    str(out_dir),
                ],
                env={"EVAL_SLEUTH_DIR": str(sandbox)},
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            task = tasks.find_task(INFERENCE_PACK, meta["task_id"])
            self.assertEqual(meta["dataset"], "inference-v1")
            self.assertEqual(meta["arm"], "bare")
            self.assertEqual(meta["env_arm"], task["env"]["bare"])
            self.assertEqual(meta["task_fingerprint"], tasks.task_fingerprint(task))
            self.assertEqual(meta["sleuth_commit"], head)
            self.assertEqual(meta["kb_source_commit"], head)
            self.assertEqual(meta["sleuth_commit"], meta["kb_source_commit"])  # 别名同值，旧读端照旧
            self.assertEqual(meta["runner_commit"], runner.git_head(ROOT))  # 运行器所在仓库，与知识库来源分开
            self.assertNotEqual(meta["runner_commit"], head)
            self.assertEqual(meta["kb_digest"], asof.kb_digest(src))
            self.assertNotEqual(meta["kb_digest"], asof.kb_digest(sandbox))
            self.assertEqual(meta["strip_set_sha256"], asof.strip_set_sha256())
            self.assertNotEqual(meta["kb_digest"], meta["strip_set_sha256"])
            self.assertEqual(
                meta["scorers"],
                [
                    {"name": "inference_resolve", "version": "inference-score-v2"},
                    {"name": "evidence", "version": "evidence-v1"},
                    {"name": "compliance", "version": "compliance-v1"},
                    {"name": "usage", "version": "usage-v1"},
                ],
            )
            self.assertEqual(meta["judge_models"], [])
            self.assertEqual(meta["case_ids_sha256"], tasks.case_ids_sha256(["vllm-ascend-8427"]))
            self.assertEqual(meta["contestant_backend"], "mock")
            self.assertEqual(meta["model_id"], "mock")
            self.assertEqual(meta["contestant_backend_model"], "mock")
            self.assertIsNone(meta["cmd_sha256"])
            rec_env_check = stats.validate_record_envs([rec], task, expected_arm="bare")
            self.assertTrue(rec_env_check["enabled"])
            self.assertTrue(rec_env_check["ok"], rec_env_check)
            self.assertEqual(rec_env_check["checked"], 1)
            self.assertEqual(rec["run_meta_sha256"], runner.meta_sha256(meta))
            self.assertEqual(rec["arm"], "bare")
            self.assertEqual(rec["env"], meta["env_arm"])
            self.assertEqual(rec["task_fingerprint"], meta["task_fingerprint"])
            self.assertEqual(rec["sleuth_commit"], head)
            self.assertEqual(rec["kb_digest"], meta["kb_digest"])
            self.assertEqual(rec["strip_set_sha256"], asof.strip_set_sha256())
            self.assertEqual(rec["scorers"], meta["scorers"])
            self.assertEqual(rec["judge_models"], [])
            self.assertIsNone(rec["trace_path"])
            self.assertEqual(rec["measurement"], "valid")
            self.assertEqual(rec["flags"], [])
            # Deterministic build for the same inputs (identity fields, not timestamps).
            args = dict(
                model="mock",
                temperature=None,
                judge_models=[],
                system_prompt=None,
                pack_dir=INFERENCE_PACK,
                entries=json.loads((INFERENCE_PACK / "manifest.json").read_text(encoding="utf-8"))["cases"][:1],
                sleuth_root=src,
                sandbox="none",
                arm="bare",
                manifest_cases=json.loads((INFERENCE_PACK / "manifest.json").read_text(encoding="utf-8"))["cases"],
                contestant_backend="mock",
                model_id="mock",
            )
            meta_a = inference_runner.build_run_meta(**args)
            meta_b = inference_runner.build_run_meta(**args)
            for key in (
                "task_fingerprint",
                "sleuth_commit",
                "kb_source_commit",
                "runner_commit",
                "kb_digest",
                "strip_set_sha256",
                "case_ids_sha256",
                "scorers",
                "env_arm",
                "contestant_backend",
                "model_id",
                "contestant_backend_model",
            ):
                self.assertEqual(meta_a[key], meta_b[key])

    def test_origin_strip_set_hash_written_only_when_fingerprints_exist(self) -> None:
        # 来源指纹只在真有指纹时进 run_meta：空值不写，既有哈希断言不受影响。
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "source"
            _init_source_checkout(src)
            cases = json.loads((INFERENCE_PACK / "manifest.json").read_text(encoding="utf-8"))["cases"]
            args = dict(
                model="mock",
                temperature=None,
                judge_models=[],
                system_prompt=None,
                pack_dir=INFERENCE_PACK,
                entries=cases[:1],
                sleuth_root=src,
                sandbox="none",
                arm="bare",
                manifest_cases=cases,
                contestant_backend="mock",
                model_id="mock",
            )
            # 不启用沙箱：空清单摘要，既有断言的口径
            plain = inference_runner.build_run_meta(**args)
            self.assertEqual(plain["strip_set_sha256"], asof.strip_set_sha256())
            self.assertNotIn("origin_strip_set_sha256", plain)
            # 启用沙箱但题库没有指纹：键仍不写
            stripped = inference_runner.build_run_meta(**args, strip_enabled=True)
            self.assertNotIn("origin_strip_set_sha256", stripped)
            # 题库带了指纹：键写出来，等于指纹那一段清单的摘要
            fingerprinted = [dict(c, origin_key="internal:inc-20270101-a1b2c3d4") for c in cases]
            keyed = inference_runner.build_run_meta(
                **{**args, "manifest_cases": fingerprinted}, strip_enabled=True,
            )
            self.assertEqual(
                keyed["origin_strip_set_sha256"],
                asof.strip_set_sha256(origin_keys=("internal:inc-20270101-a1b2c3d4",)),
            )
            self.assertNotEqual(keyed["strip_set_sha256"], stripped["strip_set_sha256"])

    def test_pr_lookup_identity_fields_and_source_checkout_not_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "source"
            head = _init_source_checkout(src)
            sandbox = tmp / "stripped-sandbox"
            (sandbox / "knowledge").mkdir(parents=True)
            (sandbox / "knowledge" / "a.yaml").write_text("stripped\n", encoding="utf-8")
            out_dir = tmp / "run"
            proc = _run(
                [
                    str(PR_LOOKUP_PACK / "scripts" / "run_pr_lookup_eval.py"),
                    "--ids",
                    "dev_t4_01",
                    "--backend",
                    "mock",
                    "--sleuth-root",
                    str(src),
                    "--out-dir",
                    str(out_dir),
                ],
                env={"EVAL_SLEUTH_DIR": str(sandbox)},
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            raw_rec = json.loads((out_dir / "raw_runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
            task = tasks.find_task(PR_LOOKUP_PACK, meta["task_id"])
            summary = json.loads((out_dir / "score_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["dataset"], "pr-lookup-v1")
            self.assertEqual(meta["score_version"], pr_score.SCORE_VERSION)
            self.assertEqual(meta["judge_models"], [])
            self.assertEqual(meta["arm"], "bare")
            self.assertEqual(meta["env_arm"], task["env"]["bare"])
            self.assertEqual(meta["task_fingerprint"], tasks.task_fingerprint(task))
            self.assertEqual(meta["sleuth_commit"], head)
            self.assertEqual(meta["kb_source_commit"], head)
            self.assertEqual(meta["runner_commit"], runner.git_head(ROOT))
            self.assertNotEqual(meta["runner_commit"], head)
            self.assertEqual(meta["kb_digest"], asof.kb_digest(src))
            self.assertNotEqual(meta["kb_digest"], asof.kb_digest(sandbox))
            self.assertEqual(len(meta["strip_set_sha256"]), 64)
            self.assertEqual(
                meta["scorers"],
                [
                    {"name": "pr_lookup_strict", "version": "pr-lookup-score-v1"},
                    {"name": "evidence", "version": "evidence-v1"},
                    {"name": "compliance", "version": "compliance-v1"},
                    {"name": "usage", "version": "usage-v1"},
                ],
            )
            self.assertEqual(meta["case_ids_sha256"], tasks.case_ids_sha256(["dev_t4_01"]))
            self.assertEqual(meta["contestant_backend"], "mock")
            self.assertEqual(meta["model_id"], "mock")
            self.assertEqual(meta["contestant_backend_model"], "mock")
            pr_env_check = stats.validate_record_envs([raw_rec], task, expected_arm="bare")
            self.assertTrue(pr_env_check["enabled"])
            self.assertTrue(pr_env_check["ok"], pr_env_check)
            self.assertEqual(pr_env_check["checked"], 1)
            self.assertEqual(raw_rec["run_meta_sha256"], runner.meta_sha256(meta))
            self.assertEqual(raw_rec["arm"], "bare")
            self.assertEqual(raw_rec["env"], meta["env_arm"])
            self.assertEqual(raw_rec["task_fingerprint"], meta["task_fingerprint"])
            self.assertEqual(raw_rec["sleuth_commit"], head)
            self.assertEqual(raw_rec["kb_digest"], meta["kb_digest"])
            self.assertEqual(raw_rec["strip_set_sha256"], meta["strip_set_sha256"])
            self.assertEqual(raw_rec["scorers"], meta["scorers"])
            self.assertEqual(raw_rec["judge_models"], [])
            self.assertIsNone(raw_rec["trace_path"])
            self.assertEqual(raw_rec["measurement"], "valid")
            self.assertEqual(raw_rec["flags"], [])
            self.assertEqual(summary["overall"]["n"], 1)

    def test_expert_qa_records_arm_env_and_identity_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "run"
            proc = _run(
                [
                    str(QA_PACK / "scripts" / "run_qa_eval.py"),
                    "--split",
                    "mini-dev",
                    "--ids",
                    "DEV-D1-01",
                    "--backend",
                    "mock",
                    "--out-dir",
                    str(out_dir),
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            task = tasks.find_task(QA_PACK, meta["task_id"])
            self.assertEqual(meta["dataset"], "expert-qa-v1")
            self.assertEqual(rec["run_meta_sha256"], runner.meta_sha256(meta))
            self.assertEqual(rec["arm"], "bare")
            self.assertEqual(rec["env"], task["env"]["bare"])
            self.assertEqual(meta["arm"], "bare")
            self.assertEqual(meta["env_arm"], task["env"]["bare"])
            self.assertEqual(rec["task_fingerprint"], meta["task_fingerprint"])
            self.assertEqual(rec["sleuth_commit"], meta["sleuth_commit"])
            self.assertEqual(rec["kb_digest"], meta["kb_digest"])
            self.assertEqual(rec["strip_set_sha256"], meta["strip_set_sha256"])
            self.assertEqual(rec["scorers"], meta["scorers"])
            self.assertEqual(rec["judge_models"], meta["judge_models"])
            self.assertEqual(meta["contestant_backend"], "mock")
            self.assertEqual(meta["model_id"], "mock")
            self.assertEqual(meta["contestant_backend_model"], "mock")
            qa_env_check = stats.validate_record_envs([rec], task, expected_arm="bare")
            self.assertTrue(qa_env_check["enabled"])
            self.assertTrue(qa_env_check["ok"], qa_env_check)
            self.assertEqual(qa_env_check["checked"], 1)
            self.assertIsNone(rec["trace_path"])
            self.assertEqual(rec["measurement"], "valid")
            self.assertEqual(rec["flags"], [])


class TraceByArmTest(unittest.TestCase):
    def test_bare_trace_not_applicable_and_trace_scorer_helper(self) -> None:
        task = tasks.load_tasks(INFERENCE_PACK)[0]
        bare_env = task["env"]["bare"]
        kb_only_env = task["env"]["kb-only"]
        full_env = task["env"]["full"]
        self.assertEqual(runner.trace_requirement(bare_env, "bare"), "not_applicable")
        self.assertFalse(runner.trace_applicable("bare", bare_env))
        self.assertEqual(runner.trace_requirement(kb_only_env, "kb-only"), "optional")
        self.assertTrue(runner.trace_applicable("kb-only", kb_only_env))
        self.assertEqual(runner.trace_requirement(full_env, "full"), "required")
        self.assertTrue(runner.trace_applicable("full", full_env))

        bare_inp = scorers.ScoreInput(
            case_id="c1",
            answer="a",
            trace_path=None,
            truth={},
            sandbox_root=None,
            arm="bare",
            run_meta={"env_arm": bare_env},
        )
        full_inp = scorers.ScoreInput(
            case_id="c1",
            answer="a",
            trace_path=None,
            truth={},
            sandbox_root=None,
            arm="full",
            run_meta={"env_arm": full_env},
        )
        self.assertFalse(scorers.trace_applicable(bare_inp))
        self.assertTrue(scorers.trace_applicable(full_inp))

    def test_required_trace_missing_is_measurement_failed_and_optional_is_valid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            agent = tmp / "fake_agent.py"
            agent.write_text("import sys; print('answer:' + sys.stdin.read()[:3])\n", encoding="utf-8")
            cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(agent))}"
            full_out = tmp / "full"
            proc = _run(
                [
                    str(INFERENCE_PACK / "scripts" / "run_inference_eval.py"),
                    "--ids",
                    "vllm-ascend-8427",
                    "--arm",
                    "full",
                    "--task-id",
                    "inference-sleuth-vs-bare",
                    "--backend",
                    "cmd",
                    "--cmd",
                    cmd,
                    "--out-dir",
                    str(full_out),
                    "--concurrency",
                    "1",
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            rec = json.loads((full_out / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertIsNone(rec["trace_path"])
            self.assertEqual(rec["measurement"], "measurement_failed")
            self.assertEqual(rec["flags"], [])
            self.assertEqual(rec["arm"], "full")

            kb_out = tmp / "kb-only"
            proc2 = _run(
                [
                    str(INFERENCE_PACK / "scripts" / "run_inference_eval.py"),
                    "--ids",
                    "vllm-ascend-8427",
                    "--arm",
                    "kb-only",
                    "--task-id",
                    "inference-sleuth-vs-bare",
                    "--backend",
                    "cmd",
                    "--cmd",
                    cmd,
                    "--out-dir",
                    str(kb_out),
                    "--concurrency",
                    "1",
                ]
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            rec2 = json.loads((kb_out / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertIsNone(rec2["trace_path"])
            self.assertEqual(rec2["measurement"], "valid")
            self.assertEqual(rec2["flags"], [])
            self.assertEqual(rec2["arm"], "kb-only")

    def test_run_task_passes_arm_for_trace_requirement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "via-run-task"
            proc = _run(
                [
                    str(ROOT / "scripts" / "eval_bench" / "run_task.py"),
                    "run",
                    "--task",
                    "inference-sleuth-vs-bare",
                    "--arm",
                    "full",
                    "--pack-dir",
                    str(INFERENCE_PACK),
                    "--backend",
                    "mock",
                    "--ids",
                    "vllm-ascend-8427",
                    "--out-dir",
                    str(out_dir),
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["arm"], "full")
            self.assertEqual(rec["env"]["trace"], "required")
            self.assertEqual(rec["measurement"], "measurement_failed")
            self.assertEqual(rec["flags"], [])

    def test_full_trace_file_present_sets_trace_path_and_valid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            agent = tmp / "trace_agent.py"
            agent.write_text(
                "import os, pathlib, sys\n"
                "p = pathlib.Path(os.environ['EVAL_TRACE'])\n"
                "p.parent.mkdir(parents=True, exist_ok=True)\n"
                "p.write_text('trace: []\\n', encoding='utf-8')\n"
                "print('answer:' + sys.stdin.read()[:3])\n",
                encoding="utf-8",
            )
            out_dir = tmp / "full-trace"
            proc = _run(
                [
                    str(INFERENCE_PACK / "scripts" / "run_inference_eval.py"),
                    "--ids",
                    "vllm-ascend-8427",
                    "--arm",
                    "full",
                    "--task-id",
                    "inference-sleuth-vs-bare",
                    "--backend",
                    "cmd",
                    "--cmd",
                    f"{shlex.quote(sys.executable)} {shlex.quote(str(agent))}",
                    "--out-dir",
                    str(out_dir),
                    "--concurrency",
                    "1",
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertIsNotNone(rec["trace_path"])
            self.assertTrue(Path(rec["trace_path"]).is_file())
            self.assertEqual(rec["measurement"], "valid")


if __name__ == "__main__":
    unittest.main()
