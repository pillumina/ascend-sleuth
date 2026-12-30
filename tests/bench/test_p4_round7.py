"""第七轮修复：模型标识/逐题 env、pr-lookup compare 测量状态、包内 Wilson/小样本与预算判据。"""

from __future__ import annotations

import hashlib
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

from eval_bench import pack, runner, stats, tasks  # noqa: E402

INFERENCE_PACK = ROOT / "eval" / "bench" / "inference-v1"
PR_LOOKUP_PACK = ROOT / "eval" / "bench" / "pr-lookup-v1"
QA_PACK = ROOT / "eval" / "bench" / "expert-qa-v1"

inference_runner = pack.load(INFERENCE_PACK / "scripts" / "run_inference_eval.py")
inference_score = pack.load(INFERENCE_PACK / "scripts" / "score_objective.py")
pr_runner = pack.load(PR_LOOKUP_PACK / "scripts" / "run_pr_lookup_eval.py")
pr_score = pack.load(PR_LOOKUP_PACK / "scripts" / "score_objective.py")
qa_runner = pack.load(QA_PACK / "scripts" / "run_qa_eval.py")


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


class ModelIdentityTest(unittest.TestCase):
    def test_resolve_model_identity_mapping_and_no_alias_guessing(self) -> None:
        self.assertEqual(runner.resolve_model_identity("openai-api", model="raw-m"), ("raw-m", "raw-m"))
        self.assertEqual(runner.resolve_model_identity("openai-api", model_id="m-id"), ("m-id", "unknown"))
        self.assertEqual(
            runner.resolve_model_identity("openai-api", model="m1", model_id="m2"), ("m1", "m1")
        )
        self.assertEqual(runner.resolve_model_identity("cmd", model_id="m-z"), ("m-z", "m-z"))
        self.assertEqual(runner.resolve_model_identity("cmd"), ("unknown", "unknown"))
        self.assertEqual(runner.resolve_model_identity("mock"), ("mock", "mock"))
        self.assertEqual(runner.resolve_model_identity("mock", model_id="m-x"), ("m-x", "m-x"))

    def test_inference_cmd_model_id_and_env_meta(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            agent = tmp / "agent.py"
            agent.write_text(
                "import os, sys\n"
                "print('model=' + os.environ.get('EVAL_MODEL_ID', '') + ' answer:' + sys.stdin.read()[:3])\n",
                encoding="utf-8",
            )
            cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(agent))}"
            out = tmp / "run"
            proc = _run(
                [
                    str(INFERENCE_PACK / "scripts" / "run_inference_eval.py"),
                    "--ids",
                    "vllm-ascend-8427",
                    "--backend",
                    "cmd",
                    "--cmd",
                    cmd,
                    "--model-id",
                    "model-z",
                    "--out-dir",
                    str(out),
                    "--concurrency",
                    "1",
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
            task = tasks.find_task(INFERENCE_PACK, meta["task_id"])
            self.assertEqual(meta["contestant_backend"], "cmd")
            self.assertEqual(meta["model_id"], "model-z")
            self.assertEqual(meta["contestant_backend_model"], "model-z")
            self.assertEqual(meta["cmd_sha256"], hashlib.sha256(cmd.encode("utf-8")).hexdigest())
            self.assertNotIn("--cmd", str(meta["model_id"]))
            self.assertNotIn("python", str(meta["contestant_backend_model"]))
            answer = (out / "cases" / "vllm-ascend-8427" / "answer.md").read_text(encoding="utf-8")
            self.assertIn("model=model-z", answer)
            rec = json.loads((out / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            env_check = stats.validate_record_envs([rec], task, expected_arm="bare")
            self.assertTrue(env_check["enabled"])
            self.assertTrue(env_check["ok"], env_check)

            out_unknown = tmp / "run-unknown"
            proc2 = _run(
                [
                    str(INFERENCE_PACK / "scripts" / "run_inference_eval.py"),
                    "--ids",
                    "vllm-ascend-8427",
                    "--backend",
                    "cmd",
                    "--cmd",
                    cmd,
                    "--out-dir",
                    str(out_unknown),
                    "--concurrency",
                    "1",
                ]
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            meta2 = json.loads((out_unknown / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta2["model_id"], "unknown")
            self.assertEqual(meta2["contestant_backend_model"], "unknown")
            self.assertEqual(meta2["cmd_sha256"], hashlib.sha256(cmd.encode("utf-8")).hexdigest())

    def test_pr_lookup_cmd_model_id_env_and_openai_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            agent = tmp / "agent.py"
            agent.write_text(
                "import json, os, sys\n"
                "sys.stdin.read()\n"
                "print(json.dumps({'case_id': os.environ['EVAL_CASE_ID'], 'predicted_status': 'NO_EXISTING_FIX',"
                " 'predicted_fixes': [], 'predicted_tag_verdicts': {}, 'predicted_arm_verdicts': {},"
                " 'model_env': os.environ.get('EVAL_MODEL_ID', '')}))\n",
                encoding="utf-8",
            )
            cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(agent))}"
            out = tmp / "run"
            proc = _run(
                [
                    str(PR_LOOKUP_PACK / "scripts" / "run_pr_lookup_eval.py"),
                    "--ids",
                    "dev_t4_01",
                    "--backend",
                    "cmd",
                    "--cmd",
                    cmd,
                    "--model-id",
                    "pr-model",
                    "--out-dir",
                    str(out),
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
            task = tasks.find_task(PR_LOOKUP_PACK, meta["task_id"])
            self.assertEqual(meta["contestant_backend"], "cmd")
            self.assertEqual(meta["model_id"], "pr-model")
            self.assertEqual(meta["contestant_backend_model"], "pr-model")
            self.assertEqual(meta["cmd_sha256"], hashlib.sha256(cmd.encode("utf-8")).hexdigest())
            raw_rec = json.loads((out / "raw_runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(json.loads(raw_rec["raw_answer"])["model_env"], "pr-model")
            env_check = stats.validate_record_envs([raw_rec], task, expected_arm="bare")
            self.assertTrue(env_check["enabled"])
            self.assertTrue(env_check["ok"], env_check)

            manifest_cases = pr_runner.load_cases(PR_LOOKUP_PACK, split="mini-dev")
            openai_meta = pr_runner.build_run_meta(
                model="raw-openai-model",
                temperature=0.0,
                system_prompt=None,
                cases=manifest_cases,
                dataset_root=PR_LOOKUP_PACK,
                arm="bare",
                sleuth_root=ROOT,
                contestant_backend="openai-api",
                model_id="openai-model-id",
            )
            self.assertEqual(openai_meta["model_id"], "openai-model-id")
            self.assertEqual(openai_meta["contestant_backend_model"], "raw-openai-model")
            self.assertEqual(openai_meta["contestant_backend"], "openai-api")

    def test_compare_model_id_key_with_real_manifest_tasks(self) -> None:
        task = tasks.load_tasks(INFERENCE_PACK)[0]
        manifest = tasks.load_manifest(INFERENCE_PACK)
        entry = manifest["cases"][:1]

        def _build(arm: str, model_id: str, backend_model: str) -> dict:
            return inference_runner.build_run_meta(
                model=backend_model,
                temperature=None,
                judge_models=[],
                system_prompt=None,
                pack_dir=INFERENCE_PACK,
                entries=entry,
                sleuth_root=ROOT,
                sandbox="none",
                arm=arm,
                task_id=task["id"],
                manifest_cases=manifest["cases"],
                cmd="python agent.py",
                contestant_backend="cmd",
                model_id=model_id,
            )

        base = _build("bare", "same-model", "raw-a")
        cand_raw_diff = _build("full", "same-model", "raw-b")
        ok = stats.compare_runs(base, cand_raw_diff, task_decl=task)
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(base["env_arm"], task["env"]["bare"])
        self.assertEqual(cand_raw_diff["env_arm"], task["env"]["full"])

        cand_model_diff = _build("full", "other-model", "raw-a")
        reject = stats.compare_runs(base, cand_model_diff, task_decl=task)
        self.assertFalse(reject["ok"])
        self.assertIn("model_id", reject["differing_keys"])

        cand_unknown = _build("full", "unknown", "unknown")
        reject2 = stats.compare_runs(base, cand_unknown, task_decl=task)
        self.assertFalse(reject2["ok"])
        self.assertIn("model_id", reject2["differing_keys"])

        # pr-lookup 也用真实 manifest tasks 声明核对
        pr_task = tasks.load_tasks(PR_LOOKUP_PACK)[0]
        cases = pr_runner.load_cases(PR_LOOKUP_PACK, split="mini-dev")
        pr_base = pr_runner.build_run_meta(
            model="raw", temperature=None, system_prompt=None, cases=cases,
            dataset_root=PR_LOOKUP_PACK, arm="bare", task_id=pr_task["id"], sleuth_root=ROOT,
            cmd="python agent.py", contestant_backend="cmd", model_id="m1",
        )
        pr_cand = pr_runner.build_run_meta(
            model="raw", temperature=None, system_prompt=None, cases=cases,
            dataset_root=PR_LOOKUP_PACK, arm="full", task_id=pr_task["id"], sleuth_root=ROOT,
            cmd="python agent.py", contestant_backend="cmd", model_id="m1",
        )
        pr_ok = stats.compare_runs(pr_base, pr_cand, task_decl=pr_task)
        self.assertTrue(pr_ok["ok"], pr_ok)
        pr_bad = pr_runner.build_run_meta(
            model="raw", temperature=None, system_prompt=None, cases=cases,
            dataset_root=PR_LOOKUP_PACK, arm="full", task_id=pr_task["id"], sleuth_root=ROOT,
            cmd="python agent.py", contestant_backend="cmd", model_id="m2",
        )
        pr_reject = stats.compare_runs(pr_base, pr_bad, task_decl=pr_task)
        self.assertFalse(pr_reject["ok"])
        self.assertIn("model_id", pr_reject["differing_keys"])


class PrLookupCompareMeasurementTest(unittest.TestCase):
    def test_compare_predictions_passes_measurements(self) -> None:
        manifest = json.loads((PR_LOOKUP_PACK / "manifest.json").read_text(encoding="utf-8"))
        dev_ids = [c["case_id"] for c in manifest["cases"] if c["split"] == "dev"]
        failed_id = dev_ids[0]
        base_meas = {failed_id: {"measurement": "measurement_failed", "flags": []}}
        res = pr_score.compare_predictions(PR_LOOKUP_PACK, {}, {}, split="dev", base_measurements=base_meas)
        self.assertEqual(res["baseline"]["n"], len(dev_ids) - 1)
        self.assertEqual(res["baseline"]["measurement_failed_n"], 1)
        self.assertEqual(res["candidate"]["n"], len(dev_ids))
        self.assertIn(failed_id, res["skipped_measurement_failed"])

    def test_compare_cli_loads_case_status_from_raw_runs(self) -> None:
        manifest = json.loads((PR_LOOKUP_PACK / "manifest.json").read_text(encoding="utf-8"))
        dev_ids = [c["case_id"] for c in manifest["cases"] if c["split"] == "dev"]
        failed_id = dev_ids[0]
        task = tasks.find_task(PR_LOOKUP_PACK, tasks.load_tasks(PR_LOOKUP_PACK)[0]["id"])
        cases = pr_runner.load_cases(PR_LOOKUP_PACK, split="dev")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "base"
            cand = tmp / "cand"
            base.mkdir()
            cand.mkdir()
            for run_dir, arm in ((base, "bare"), (cand, "full")):
                meta = pr_runner.build_run_meta(
                    model="raw",
                    temperature=None,
                    system_prompt=None,
                    cases=cases,
                    dataset_root=PR_LOOKUP_PACK,
                    arm=arm,
                    task_id=task["id"],
                    sleuth_root=ROOT,
                    cmd="python agent.py",
                    contestant_backend="cmd",
                    model_id="m1",
                )
                (run_dir / "run_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
                (run_dir / "predictions.jsonl").write_text("", encoding="utf-8")
            (base / "raw_runs.jsonl").write_text(
                json.dumps(
                    {
                        "case_id": failed_id,
                        "measurement": "measurement_failed",
                        "flags": [],
                        "arm": "bare",
                        "env": task["env"]["bare"],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            proc = _run(
                [
                    str(PR_LOOKUP_PACK / "scripts" / "score_objective.py"),
                    "compare",
                    "--baseline",
                    str(base / "predictions.jsonl"),
                    "--candidate",
                    str(cand / "predictions.jsonl"),
                    "--split",
                    "dev",
                    "--json",
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["baseline"]["n"], len(dev_ids) - 1)
            self.assertEqual(out["baseline"]["measurement_failed_n"], 1)
            self.assertEqual(out["candidate"]["n"], len(dev_ids))
            self.assertIn(failed_id, out["skipped_measurement_failed"])


class SummaryStatsTest(unittest.TestCase):
    def test_expert_qa_summary_excludes_failed_and_reports_wilson(self) -> None:
        def _rec(tid: str, *, score: float | None = None, grade_error: bool = False, measurement: str = "valid") -> dict:
            grade: dict | None = None
            if grade_error:
                grade = {"error": "boom"}
            elif score is not None:
                grade = {"score": score}
            return {
                "id": tid,
                "domain": "D1",
                "style": "short",
                "exit_code": 0,
                "elapsed_s": 1.0,
                "answer_chars": 10,
                "measurement": measurement,
                "grade": grade,
            }

        records = [
            _rec("t1", score=9.0),
            _rec("t2", score=4.0),
            _rec("t3", score=8.0),
            _rec("t4", grade_error=True, measurement="measurement_failed"),
        ]
        summary = qa_runner.summarize_records(records, run_name="r", split="dev", backend="cmd")
        overall = summary["overall"]
        self.assertEqual(overall["n"], 3)
        self.assertEqual(overall["measurement_failed_n"], 1)
        self.assertEqual(overall["judge_error_n"], 1)
        self.assertEqual(overall["resolved_n"], 2)
        self.assertEqual(overall["resolve_denominator"], 3)
        self.assertEqual(overall["resolve_rate"], round(2 / 3, 4))
        self.assertEqual(overall["resolve_ci95"], stats.wilson_ci95(2, 3))
        self.assertTrue(overall["small_sample"])
        self.assertEqual(overall["avg_score"], round((9.0 + 4.0 + 8.0) / 3, 3))

        ten = [_rec(f"t{i}", score=9.0) for i in range(10)]
        ten_summary = qa_runner.summarize_records(ten, run_name="r", split="dev", backend="cmd")["overall"]
        self.assertFalse(ten_summary["small_sample"])
        self.assertEqual(ten_summary["resolve_ci95"], stats.wilson_ci95(10, 10))

    def test_inference_summary_non_overlap_and_small_sample(self) -> None:
        def _verdict() -> dict:
            return {
                "root_cause_accuracy": "EXACT_SOURCE",
                "patch_usable": "MERGEABLE_FIX",
                "safety_breaks_healthy_path": False,
                "safety_disables_core_feature": False,
                "safety_silent_corruption_or_crash": False,
            }

        ok = inference_score.aggregate_case_verdicts([_verdict()])
        judge_err = inference_score.aggregate_case_verdicts([], judge_error=True)
        infra = inference_score.aggregate_case_verdicts([_verdict()], measurement_failed=True)
        summary = inference_score.summarize_results({"ok": ok, "je": judge_err, "infra": infra})["overall"]
        self.assertEqual(summary["n"], 1)
        self.assertEqual(summary["judge_error_n"], 1)
        self.assertEqual(summary["measurement_failed_n"], 1)
        self.assertEqual(summary["failed_n"], 2)
        self.assertEqual(summary["resolve_ci95"], stats.wilson_ci95(1, 1))
        self.assertTrue(summary["small_sample"])

        ten_outcomes = {f"c{i}": ok for i in range(10)}
        ten_summary = inference_score.summarize_results(ten_outcomes)["overall"]
        self.assertFalse(ten_summary["small_sample"])
        self.assertEqual(ten_summary["resolve_ci95"], stats.wilson_ci95(10, 10))

    def test_pr_lookup_summary_wilson_and_small_sample(self) -> None:
        dev_res = pr_score.evaluate_predictions(PR_LOOKUP_PACK, {}, split="dev")
        dev_overall = dev_res["overall"]
        self.assertEqual(dev_overall["n"], 20)
        self.assertFalse(dev_overall["small_sample"])
        self.assertEqual(dev_overall["strict_resolve_ci95"], stats.wilson_ci95(0, 20))
        self.assertEqual(dev_overall["status_accuracy_ci95"], stats.wilson_ci95(0, 20))

        oracle = json.loads((PR_LOOKUP_PACK / "oracles" / "dev_t4_01.oracle.json").read_text(encoding="utf-8"))
        single = pr_score.score_single_case(oracle, None)
        agg = pr_score.aggregate_records([single])
        self.assertEqual(agg["n"], 1)
        self.assertTrue(agg["small_sample"])
        self.assertEqual(agg["strict_resolve_ci95"], stats.wilson_ci95(agg["strict_resolve_count"], 1))

        failed = dict(single, measurement="measurement_failed", flags=[])
        all_failed = pr_score.aggregate_records([failed])
        self.assertEqual(all_failed["n"], 0)
        self.assertTrue(all_failed["small_sample"])
        self.assertIsNone(all_failed["strict_resolve_ci95"])
        self.assertIsNone(all_failed["status_accuracy_ci95"])


class BudgetHelperTest(unittest.TestCase):
    def test_trace_header_comment_not_misread_as_budget_exhausted(self) -> None:
        header = (
            'stop_reason: ""            # resolved_confirmed | halted_ask_user | '
            "budget_exhausted | escalated_tier3 | abandoned | unknown\n"
        )
        self.assertNotIn("budget_exhausted", runner.strip_yaml_comments(header))
        self.assertFalse(runner.has_budget_exhausted_marker(header))
        res = runner.ContestantResult(answer="ok", exit_code=0, elapsed_s=1.0)
        self.assertEqual(
            runner.classify_measurement(res, budget={"turns": 30}, trace_text=header),
            ("valid", []),
        )
        real = 'stop_reason: "budget_exhausted"\n'
        self.assertTrue(runner.has_budget_exhausted_marker(real))
        self.assertEqual(
            runner.classify_measurement(res, budget={"turns": 30}, trace_text=real),
            ("valid", ["budget_exhausted"]),
        )
        quoted = 'note: "# budget_exhausted not a comment"\n'
        self.assertIn("budget_exhausted", runner.strip_yaml_comments(quoted))

    def test_turns_budget_uses_available_non_structural_usage(self) -> None:
        res = runner.ContestantResult(answer="ok", exit_code=0, elapsed_s=1.0)
        self.assertEqual(
            runner.classify_measurement(res, budget={"turns": 30}, usage=None),
            ("valid", []),
        )
        self.assertEqual(
            runner.classify_measurement(
                res, budget={"turns": 30}, usage={"turns": 31, "source": "dsh-session"}
            ),
            ("valid", ["budget_exhausted"]),
        )
        self.assertEqual(
            runner.classify_measurement(
                res, budget={"turns": 30}, usage={"turns": 30, "source": "dsh-session"}
            ),
            ("valid", ["budget_exhausted"]),
        )
        self.assertEqual(
            runner.classify_measurement(
                res, budget={"turns": 30}, usage={"turns": 29, "source": "dsh-session"}
            ),
            ("valid", []),
        )
        self.assertEqual(
            runner.classify_measurement(
                res, budget={"turns": 30}, usage={"turns": 31, "source": "openai-usage"}
            ),
            ("valid", []),
        )
        self.assertEqual(
            runner.classify_measurement(
                res, budget={"turns": 30}, usage={"turns": 31, "applicable": False}
            ),
            ("valid", []),
        )
        self.assertEqual(
            runner.classify_measurement(
                res,
                budget={"turns": 30},
                usage={"turns": 31, "source": "dsh-session"},
                backend_kind="openai-api",
            ),
            ("valid", []),
        )
        self.assertEqual(
            runner.classify_measurement(
                res, budget={"turns": 30}, usage={"turns": None, "source": "dsh-session"}
            ),
            ("valid", []),
        )
        wall = runner.ContestantResult(answer="partial", exit_code=0, elapsed_s=31.0)
        self.assertEqual(
            runner.classify_measurement(wall, budget={"wall_s": 30}),
            ("valid", ["budget_exhausted"]),
        )

    def test_inference_full_arm_trace_header_comment_not_budget_exhausted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            agent = tmp / "agent.py"
            agent.write_text(
                "import os, pathlib, sys\n"
                "p = pathlib.Path(os.environ['EVAL_TRACE'])\n"
                "p.parent.mkdir(parents=True, exist_ok=True)\n"
                "p.write_text('stop_reason: \"\"  # resolved_confirmed | budget_exhausted | abandoned\\n', encoding='utf-8')\n"
                "print('answer:' + sys.stdin.read()[:3])\n",
                encoding="utf-8",
            )
            out = tmp / "full"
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
                    str(out),
                    "--concurrency",
                    "1",
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            rec = json.loads((out / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertIsNotNone(rec["trace_path"])
            self.assertEqual(rec["measurement"], "valid")
            self.assertEqual(rec["flags"], [])


if __name__ == "__main__":
    unittest.main()
