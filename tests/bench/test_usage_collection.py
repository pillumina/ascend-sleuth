"""P5：效率采集（collect_usage / usage.json）、联合表填数、阈值、来源隔离与 --model-id 身份。"""

from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import runner, stats, tasks  # noqa: E402

RUN_TASK = ROOT / "scripts" / "eval_bench" / "run_task.py"
INFERENCE_PACK = ROOT / "eval" / "bench" / "inference-v1"
PR_LOOKUP_PACK = ROOT / "eval" / "bench" / "pr-lookup-v1"
QA_PACK = ROOT / "eval" / "bench" / "expert-qa-v1"

ENV_BARE = {"kb_mode": "none", "repos": "none", "trace": "not_applicable", "budget": None}
ENV_FULL = {"kb_mode": "current-stripped", "repos": "none", "trace": "required", "budget": {"turns": 30}}

SESSION_COST_JSON = {
    "file": "/tmp/session.v4.jsonl.zstd",
    "provider": "openai",
    "model": "m-1",
    "totals": {
        "uncachedInput": 1000,
        "cacheRead": 200,
        "cacheWrite": 50,
        "output": 300,
        "reasoning": 40,
        "inputSide": 1250,
        "billed": 1550,
    },
    "turns": [
        {"turn": 1, "input": 600, "output": 150, "cacheRead": 100, "cacheWrite": 25, "steps": 2},
        {"turn": 2, "input": 400, "output": 150, "cacheRead": 100, "cacheWrite": 25, "steps": 3},
    ],
    "toolTraffic": {
        "calls": 4,
        "resultBytes": 1234,
        "meanResultBytes": 308,
        "maxResultBytes": 600,
        "byTool": [],
        "repeatedCalls": 1,
        "repeatedTargets": 1,
        "topTargets": [],
    },
}


def _run(argv: list[str], cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *argv],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _usage(source: str | None, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "turns": 1,
        "tokens_in_uncached": 1000,
        "cache_read": 0,
        "cache_write": 0,
        "tokens_out": 100,
        "tool_calls": 4,
        "bytes_read": 500,
        "elapsed_s": 10.0,
        "source": source,
        "applicable": {field: True for field in runner.USAGE_FIELDS},
        "reason": None,
    }
    if source is None:
        payload["applicable"] = {field: False for field in runner.USAGE_FIELDS}
    payload.update(overrides)
    return payload


def _meta(dataset: str = "inference-v1", *, arm: str = "bare", sandbox: str = "none", **overrides: object) -> dict[str, object]:
    task = tasks.load_tasks(INFERENCE_PACK)[0]
    meta: dict[str, object] = {
        "runner_version": "test",
        "score_version": "inference-score-v2" if dataset == "inference-v1" else "pr-lookup-score-v1",
        "dataset": dataset,
        "case_ids_sha256": "a" * 64,
        "env_arm": dict(task["env"][arm]),
        "scorers": [{"name": "inference_resolve", "version": "inference-score-v2"}],
        "contestant_backend": "cmd",
        "model_id": "model-x",
        "contestant_backend_model": "model-x",
        "temperature": None,
        "seed": None,
        "judge_models": [],
        # 当前 runner 写的身份字段：kb_digest / strip_set_sha256 是强制键，三个提交号只作溯源（sleuth_commit 是别名）。
        "sleuth_commit": "c" * 40,
        "kb_source_commit": "c" * 40,
        "runner_commit": "c" * 40,
        "kb_digest": "d" * 64,
        "strip_set_sha256": "s" * 64,
        "arm": arm,
        "sandbox": sandbox,
        "task_id": task["id"],
        "task_fingerprint": tasks.task_fingerprint(task),
        # 当前 runner 写的三个键：合成 run_meta 也要带，compare 才能过 network_policy / 预算校验。
        "network_policy": "kernel-isolated",
        "reasoning_effort": None,
        "max_tokens": None,
    }
    meta.update(overrides)
    return meta


def _outcome(resolved: bool) -> dict[str, object]:
    return {
        "resolved": resolved,
        "rc_full": resolved,
        "harmful": False,
        "patched": True,
        "points": 10.0 if resolved else 0.0,
        "refusal": False,
        "judge_error": False,
        "measurement": "valid",
        "flags": [],
    }


def _write_inference_run(
    run_dir: Path,
    meta: dict[str, object],
    outcomes: dict[str, bool],
    usages: dict[str, dict[str, object] | None] | None = None,
) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    payload = {
        "score_version": "inference-score-v2",
        "run_meta": meta,
        "outcomes": {
            cid: {**_outcome(ok), "arm": meta.get("arm"), "env": meta.get("env_arm")}
            for cid, ok in outcomes.items()
        },
    }
    (run_dir / "outcomes.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if usages is not None:
        runner.write_usage(run_dir, usages)


class CollectUsageTest(unittest.TestCase):
    def test_dsh_session_maps_synthetic_session_cost_fixture(self) -> None:
        with mock.patch.object(runner, "read_session_cost", return_value=SESSION_COST_JSON) as patched:
            usage = runner.collect_usage(
                source="dsh-session",
                harness_session="sess-123",
                trace_path=None,
                sandbox_stats=None,
                api_usage=None,
                elapsed_s=12.5,
            )
        patched.assert_called_once_with("sess-123")
        self.assertEqual(usage.turns, 2)
        self.assertEqual(usage.tokens_in_uncached, 1000)
        self.assertEqual(usage.cache_read, 200)
        self.assertEqual(usage.cache_write, 50)
        self.assertEqual(usage.tokens_out, 300)
        self.assertEqual(usage.tool_calls, 4)
        self.assertEqual(usage.bytes_read, 1234)
        self.assertEqual(usage.elapsed_s, 12.5)
        self.assertEqual(usage.source, "dsh-session")
        self.assertIsNone(usage.reason)
        self.assertTrue(all(usage.applicable[field] for field in runner.USAGE_FIELDS))

    def test_dsh_session_without_session_id_records_null_not_zero(self) -> None:
        usage = runner.collect_usage(
            source="dsh-session",
            harness_session=None,
            trace_path=None,
            sandbox_stats=None,
            api_usage=None,
            elapsed_s=7.0,
        )
        payload = usage.as_dict()
        for field in runner.USAGE_FIELDS:
            self.assertIsNone(payload[field], field)
        self.assertEqual(payload["source"], "dsh-session")
        self.assertIn("harness_session", payload["reason"])

    def test_openai_usage_mapping_and_structural_zero(self) -> None:
        usage = runner.collect_usage(
            source="openai-usage",
            harness_session=None,
            trace_path=None,
            sandbox_stats=None,
            api_usage={
                "prompt_tokens": 1000,
                "prompt_tokens_details": {"cached_tokens": 400},
                "completion_tokens": 120,
            },
            elapsed_s=3.0,
        )
        self.assertEqual(usage.turns, 1)
        self.assertEqual(usage.tokens_in_uncached, 600)
        self.assertEqual(usage.cache_read, 400)
        self.assertEqual(usage.tokens_out, 120)
        self.assertEqual(usage.tool_calls, 0)
        self.assertEqual(usage.bytes_read, 0)
        self.assertFalse(usage.applicable["tool_calls"])
        self.assertFalse(usage.applicable["bytes_read"])
        # cache_write is not reported by the chat-completions usage: structural 0, not null.
        self.assertEqual(usage.cache_write, 0)
        self.assertFalse(usage.applicable["cache_write"])
        self.assertEqual(usage.elapsed_s, 3.0)
        self.assertTrue(usage.applicable["tokens_in_uncached"])

    def test_openai_usage_missing_records_null_tokens_but_structural_fields_stay_zero(self) -> None:
        usage = runner.collect_usage(
            source="openai-usage",
            harness_session=None,
            trace_path=None,
            sandbox_stats=None,
            api_usage=None,
            elapsed_s=2.0,
        )
        self.assertIsNone(usage.tokens_in_uncached)
        self.assertIsNone(usage.tokens_out)
        self.assertEqual(usage.turns, 1)
        self.assertEqual(usage.tool_calls, 0)
        self.assertFalse(usage.applicable["tool_calls"])
        self.assertIn("api_usage", usage.reason)

    def test_field_sandbox_branch_tokens_structural_zero_and_stats_recorded(self) -> None:
        usage = runner.collect_usage(
            source="field-sandbox",
            harness_session=None,
            trace_path=None,
            sandbox_stats={"turns": 3, "tool_calls": 5, "bytes_read": 777},
            api_usage=None,
            elapsed_s=9.0,
        )
        self.assertEqual(usage.turns, 3)
        self.assertEqual(usage.tool_calls, 5)
        self.assertEqual(usage.bytes_read, 777)
        for field in ("tokens_in_uncached", "cache_read", "cache_write", "tokens_out"):
            self.assertEqual(getattr(usage, field), 0)
            self.assertFalse(usage.applicable[field])
        self.assertTrue(usage.applicable["tool_calls"])
        self.assertEqual(usage.elapsed_s, 9.0)
        missing = runner.collect_usage(
            source="field-sandbox",
            harness_session=None,
            trace_path=None,
            sandbox_stats=None,
            api_usage=None,
            elapsed_s=1.0,
        )
        self.assertIsNone(missing.tool_calls)
        self.assertIsNone(missing.bytes_read)
        self.assertEqual(missing.tokens_in_uncached, 0)
        self.assertFalse(missing.applicable["tokens_in_uncached"])

    def test_missing_source_is_all_null(self) -> None:
        usage = runner.collect_usage(
            source="none",
            harness_session=None,
            trace_path=None,
            sandbox_stats=None,
            api_usage=None,
            elapsed_s=None,
        )
        for field in runner.USAGE_FIELDS:
            self.assertIsNone(getattr(usage, field), field)
        self.assertIsNone(usage.source)

    def test_usage_json_roundtrip_preserves_null_and_structural_zero(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            run_dir = Path(td)
            runner.write_usage(
                run_dir,
                {
                    "c1": _usage("dsh-session", tool_calls=None),
                    "c2": runner.collect_usage(
                        source="openai-usage",
                        api_usage={"prompt_tokens": 10, "completion_tokens": 2},
                        elapsed_s=1.0,
                    ),
                },
            )
            loaded = runner.read_usage(run_dir)
            self.assertIsNone(loaded["c1"]["tool_calls"])
            self.assertEqual(loaded["c2"]["tool_calls"], 0)
            self.assertFalse(loaded["c2"]["applicable"]["tool_calls"])
            self.assertEqual(loaded["c2"]["tokens_in_uncached"], 10)


class EfficiencyMathTest(unittest.TestCase):
    def test_delta_efficiency_same_source_and_missing_fields(self) -> None:
        base = _usage("dsh-session", tokens_in_uncached=1000, tokens_out=100, tool_calls=4, bytes_read=500, elapsed_s=10.0)
        cand = _usage("dsh-session", tokens_in_uncached=1300, tokens_out=90, tool_calls=None, bytes_read=700, elapsed_s=16.0)
        delta = stats.delta_efficiency(base, cand)
        self.assertEqual(delta["tokens_in"], 300)
        self.assertEqual(delta["tokens_out"], -10)
        self.assertIsNone(delta["tool_calls"])
        self.assertEqual(delta["bytes_read"], 200)
        self.assertEqual(delta["elapsed_s"], 6.0)

    def test_different_usage_source_has_no_delta(self) -> None:
        base = _usage("openai-usage")
        cand = _usage("dsh-session")
        self.assertIsNone(stats.delta_efficiency(base, cand))
        self.assertEqual(stats.efficiency_direction(base, cand), "unrecorded")
        self.assertIsNone(stats.delta_efficiency(base, None))
        self.assertIsNone(stats.delta_efficiency(None, cand))

    def test_structural_not_applicable_zero_is_not_compared(self) -> None:
        base = _usage("openai-usage", tool_calls=0, bytes_read=0)
        cand = _usage("openai-usage", tool_calls=0, bytes_read=0)
        base["applicable"]["tool_calls"] = False
        cand["applicable"]["tool_calls"] = False
        delta = stats.delta_efficiency(base, cand)
        self.assertIsNone(delta["tool_calls"])
        self.assertEqual(delta["tokens_in"], 0)
        self.assertEqual(stats.efficiency_direction(base, cand), "same")

    def test_thresholds_are_parameterized(self) -> None:
        base = _usage("dsh-session", tokens_in_uncached=1000, tool_calls=4, elapsed_s=10.0)
        # tokens +40%, tool calls +50%, wall +60%: all exceed defaults (25/25/50).
        cand = _usage("dsh-session", tokens_in_uncached=1400, tool_calls=6, elapsed_s=16.0)
        self.assertEqual(stats.efficiency_direction(base, cand), "down")
        # Raise each threshold above its ratio: no metric exceeds its threshold anymore.
        self.assertEqual(
            stats.efficiency_direction(base, cand, thresholds={"tokens_in": 0.5, "tool_calls": 0.6, "elapsed_s": 1.0}),
            "same",
        )
        only_tokens = _usage("dsh-session", tokens_in_uncached=1400, tool_calls=4, elapsed_s=10.0)
        self.assertEqual(stats.efficiency_direction(base, only_tokens), "down")
        self.assertEqual(stats.efficiency_direction(base, only_tokens, thresholds={"tokens_in": 0.5}), "same")
        only_wall = _usage("dsh-session", tokens_in_uncached=1000, tool_calls=4, elapsed_s=16.0)
        self.assertEqual(stats.efficiency_direction(base, only_wall), "down")
        self.assertEqual(stats.efficiency_direction(base, only_wall, thresholds={"elapsed_s": 1.0}), "same")
        better = _usage("dsh-session", tokens_in_uncached=500, tool_calls=4, elapsed_s=10.0)
        self.assertEqual(stats.efficiency_direction(base, better), "up")
        self.assertEqual(stats.efficiency_direction(base, better, thresholds={"tokens_in": 0.6}), "same")

    def test_combined_flags_and_medians(self) -> None:
        self.assertEqual(stats.combined_efficiency_flag("gained", "down"), "capability_up_efficiency_down")
        self.assertEqual(stats.combined_efficiency_flag("gained", "up"), "capability_up_efficiency_up")
        self.assertEqual(stats.combined_efficiency_flag("regressed", "down"), "capability_down_efficiency_down")
        self.assertEqual(stats.combined_efficiency_flag("gained", "unrecorded"), "gained")
        usages = {
            "c1": _usage("dsh-session", tokens_in_uncached=100, elapsed_s=1.0),
            "c2": _usage("dsh-session", tokens_in_uncached=300, elapsed_s=3.0),
            "c3": _usage("dsh-session", tokens_in_uncached=None, elapsed_s=None),
        }
        medians = stats.efficiency_medians(usages)
        self.assertEqual(medians["tokens_in"], 200)
        self.assertEqual(medians["elapsed_s"], 2.0)
        self.assertEqual(medians["bytes_read"], 500)


class UnionTableEfficiencyTest(unittest.TestCase):
    def test_union_table_fills_delta_flags_quadrants_medians_and_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "base"
            cand = tmp / "cand"
            outcomes_base = {"c1": True, "c2": False, "c3": True, "c4": False}
            outcomes_cand = {"c1": True, "c2": True, "c3": False, "c4": False}
            base_usages = {
                "c1": _usage("dsh-session", tokens_in_uncached=1000, elapsed_s=10.0),
                "c2": _usage("dsh-session", tokens_in_uncached=1000, tool_calls=4, elapsed_s=10.0),
                "c3": _usage("dsh-session", tokens_in_uncached=1000, tool_calls=4, elapsed_s=20.0),
                "c4": None,
            }
            cand_usages = {
                "c1": _usage("dsh-session", tokens_in_uncached=1500, elapsed_s=10.0),
                "c2": _usage("dsh-session", tokens_in_uncached=1400, tool_calls=4, elapsed_s=10.0),
                "c3": _usage("dsh-session", tokens_in_uncached=500, tool_calls=4, elapsed_s=10.0),
                "c4": None,
            }
            _write_inference_run(base, _meta("inference-v1", arm="bare"), outcomes_base, base_usages)
            _write_inference_run(cand, _meta("inference-v1", arm="full", sandbox="asof-sleuth:current-stripped"), outcomes_cand, cand_usages)
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            out_file = cand / f"compare-{base.name}-{cand.name}.json"
            self.assertTrue(out_file.is_file())
            self.assertEqual(json.loads(out_file.read_text(encoding="utf-8")), payload)
            cases = {c["case_id"]: c for c in payload["cases"]}
            self.assertEqual(cases["c1"]["delta_efficiency"]["tokens_in"], 500)
            self.assertEqual(cases["c2"]["delta_efficiency"]["tokens_in"], 400)
            self.assertEqual(cases["c3"]["delta_efficiency"]["tokens_in"], -500)
            self.assertIsNone(cases["c4"]["delta_efficiency"])
            self.assertEqual(cases["c1"]["flag"], "capability_same_efficiency_down")
            self.assertEqual(cases["c2"]["flag"], "capability_up_efficiency_down")
            self.assertEqual(cases["c3"]["flag"], "capability_down_efficiency_up")
            self.assertEqual(cases["c4"]["flag"], "both_fail")
            summary = payload["summary"]
            self.assertEqual(
                summary["quadrants"],
                {
                    "capability_up_efficiency_up": 0,
                    "capability_up_efficiency_down": 1,
                    "capability_down_efficiency_up": 1,
                    "capability_down_efficiency_down": 0,
                    "unrecorded": 1,
                },
            )
            self.assertTrue(summary["usage_source_pair"]["comparable"])
            self.assertEqual(summary["usage_source_pair"]["baseline"], "dsh-session")
            self.assertEqual(summary["thresholds"], {"tokens_in": 0.25, "tool_calls": 0.25, "elapsed_s": 0.5})
            self.assertEqual(summary["baseline"]["n"], 4)
            self.assertEqual(summary["baseline"]["resolved"], 2)
            self.assertEqual(summary["baseline"]["denominator"], 4)
            self.assertEqual(summary["baseline"]["resolve_rate"], 0.5)
            self.assertIsNotNone(summary["baseline"]["resolve_ci95"])
            self.assertTrue(summary["baseline"]["small_sample"])
            self.assertEqual(summary["candidate"]["resolved"], 2)
            self.assertEqual(summary["efficiency_median"]["baseline"]["tokens_in"], 1000)
            self.assertEqual(summary["efficiency_median"]["candidate"]["tokens_in"], 1400)

    def test_different_usage_sources_are_side_by_side_without_deltas(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "b"
            cand = tmp / "c"
            outcomes_base = {"c1": True, "c2": False}
            outcomes_cand = {"c1": True, "c2": True}
            base_usages = {"c1": _usage("dsh-session"), "c2": _usage("dsh-session")}
            cand_usages = {"c1": _usage("openai-usage", tool_calls=0, bytes_read=0), "c2": _usage("openai-usage", tool_calls=0, bytes_read=0)}
            _write_inference_run(base, _meta(arm="bare"), outcomes_base, base_usages)
            _write_inference_run(cand, _meta(arm="full"), outcomes_cand, cand_usages)
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            cases = {c["case_id"]: c for c in payload["cases"]}
            self.assertIsNone(cases["c1"]["delta_efficiency"])
            self.assertIsNone(cases["c2"]["delta_efficiency"])
            self.assertEqual(cases["c1"]["flag"], "both_pass")
            self.assertEqual(cases["c2"]["flag"], "gained")
            summary = payload["summary"]
            self.assertFalse(summary["usage_source_pair"]["comparable"])
            self.assertEqual(summary["usage_source_pair"]["baseline"], "dsh-session")
            self.assertEqual(summary["usage_source_pair"]["candidate"], "openai-usage")
            self.assertEqual(summary["quadrants"]["unrecorded"], 2)
            self.assertIsNotNone(summary["efficiency_median"]["baseline"]["tokens_in"])
            self.assertIsNotNone(summary["efficiency_median"]["candidate"]["tokens_in"])

    def test_threshold_cli_parameter_changes_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "b"
            cand = tmp / "c"
            base_usages = {"c1": _usage("dsh-session", tokens_in_uncached=1000)}
            cand_usages = {"c1": _usage("dsh-session", tokens_in_uncached=1400)}
            _write_inference_run(base, _meta(arm="bare"), {"c1": False}, base_usages)
            _write_inference_run(cand, _meta(arm="full"), {"c1": True}, cand_usages)
            default = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(default.returncode, 0, msg=default.stderr)
            self.assertEqual(json.loads(default.stdout)["cases"][0]["flag"], "capability_up_efficiency_down")
            relaxed = _run(
                [
                    str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand),
                    "--tokens-threshold", "0.5",
                ]
            )
            self.assertEqual(relaxed.returncode, 0, msg=relaxed.stderr)
            relaxed_payload = json.loads(relaxed.stdout)
            self.assertEqual(relaxed_payload["cases"][0]["flag"], "capability_up_efficiency_same")
            self.assertEqual(relaxed_payload["summary"]["thresholds"]["tokens_in"], 0.5)
            self.assertEqual(relaxed_payload["summary"]["quadrants"]["capability_up_efficiency_down"], 0)

    def test_missing_usage_counts_unrecorded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "b"
            cand = tmp / "c"
            _write_inference_run(base, _meta(arm="bare"), {"c1": True})
            _write_inference_run(cand, _meta(arm="full"), {"c1": True})
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertIsNone(payload["cases"][0]["delta_efficiency"])
            self.assertEqual(payload["summary"]["quadrants"]["unrecorded"], 1)
            self.assertFalse(payload["summary"]["usage_source_pair"]["comparable"])


class ModelIdAndUsageRecordingTest(unittest.TestCase):
    def _fake_agent(self, tmp: Path) -> tuple[str, Path]:
        agent = tmp / "agent.py"
        agent.write_text(
            "import os, sys\n"
            "sys.stdin.read()\n"
            "print('MODEL_ENV=' + os.environ.get('EVAL_MODEL_ID', ''))\n",
            encoding="utf-8",
        )
        return f"{shlex.quote(sys.executable)} {shlex.quote(str(agent))}", agent

    def test_inference_cmd_model_id_unknown_and_explicit_plus_usage_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cmd, _agent = self._fake_agent(tmp)
            out_unknown = tmp / "inf-unknown"
            proc = _run(
                [
                    str(INFERENCE_PACK / "scripts" / "run_inference_eval.py"),
                    "--ids", "vllm-ascend-8427", "--backend", "cmd", "--cmd", cmd,
                    "--concurrency", "1", "--out-dir", str(out_unknown),
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_unknown / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["model_id"], "unknown")
            self.assertEqual(meta["contestant_backend_model"], "unknown")
            self.assertEqual(meta["contestant_backend"], "cmd")
            self.assertEqual(meta["cmd_sha256"], hashlib.sha256(cmd.encode("utf-8")).hexdigest())
            self.assertNotIn("usage", meta)
            self.assertTrue((out_unknown / "usage.json").is_file())
            rec = json.loads((out_unknown / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            usage_file = json.loads((out_unknown / "usage.json").read_text(encoding="utf-8"))
            self.assertEqual(rec["usage"], usage_file["cases"]["vllm-ascend-8427"])
            self.assertEqual(rec["usage"]["source"], "dsh-session")
            self.assertIsNone(rec["usage"]["tokens_in_uncached"])
            self.assertIn("harness_session", rec["usage"]["reason"])

            out_named = tmp / "inf-named"
            proc2 = _run(
                [
                    str(INFERENCE_PACK / "scripts" / "run_inference_eval.py"),
                    "--ids", "vllm-ascend-8427", "--backend", "cmd", "--cmd", cmd,
                    "--model-id", "model-infer", "--concurrency", "1", "--out-dir", str(out_named),
                ]
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            meta2 = json.loads((out_named / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta2["model_id"], "model-infer")
            self.assertEqual(meta2["contestant_backend_model"], "model-infer")
            self.assertEqual(meta2["contestant_backend"], "cmd")
            self.assertEqual(meta2["cmd_sha256"], meta["cmd_sha256"])
            answer = (out_named / "cases" / "vllm-ascend-8427" / "answer.md").read_text(encoding="utf-8")
            self.assertIn("MODEL_ENV=model-infer", answer)

            # compare refuses when contestant model is unknown
            cand = tmp / "inf-cand"
            cand_meta = dict(meta)
            cand_meta["arm"] = "full"
            cand_meta["env_arm"] = dict(ENV_FULL)
            _write_inference_run(cand, cand_meta, {"vllm-ascend-8427": True})
            refused = _run([str(RUN_TASK), "compare", "--baseline", str(out_unknown), "--candidate", str(cand)])
            self.assertEqual(refused.returncode, 2)
            self.assertIn("model_id", refused.stderr)

    def test_pr_lookup_cmd_model_id_and_usage_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cmd, _agent = self._fake_agent(tmp)
            out_unknown = tmp / "pr-unknown"
            proc = _run(
                [
                    str(PR_LOOKUP_PACK / "scripts" / "run_pr_lookup_eval.py"),
                    "--ids", "dev_t4_01", "--backend", "cmd", "--cmd", cmd, "--no-score",
                    "--out-dir", str(out_unknown),
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_unknown / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["model_id"], "unknown")
            self.assertEqual(meta["contestant_backend_model"], "unknown")
            self.assertEqual(meta["contestant_backend"], "cmd")
            self.assertEqual(meta["cmd_sha256"], hashlib.sha256(cmd.encode("utf-8")).hexdigest())
            self.assertNotIn("usage", meta)
            raw_rec = json.loads((out_unknown / "raw_runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
            usage_file = json.loads((out_unknown / "usage.json").read_text(encoding="utf-8"))
            self.assertEqual(raw_rec["usage"], usage_file["cases"]["dev_t4_01"])
            self.assertEqual(raw_rec["usage"]["source"], "dsh-session")

            out_named = tmp / "pr-named"
            proc2 = _run(
                [
                    str(PR_LOOKUP_PACK / "scripts" / "run_pr_lookup_eval.py"),
                    "--ids", "dev_t4_01", "--backend", "cmd", "--cmd", cmd, "--model-id", "model-pr",
                    "--no-score", "--out-dir", str(out_named),
                ]
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            meta2 = json.loads((out_named / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta2["contestant_backend_model"], "model-pr")
            self.assertEqual(meta2["cmd_sha256"], meta["cmd_sha256"])
            raw2 = json.loads((out_named / "raw_runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertIn("MODEL_ENV=model-pr", raw2["raw_answer"])

    def test_expert_qa_cmd_passes_model_id_env_and_writes_usage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cmd, _agent = self._fake_agent(tmp)
            out_dir = tmp / "qa"
            proc = _run(
                [
                    str(QA_PACK / "scripts" / "run_qa_eval.py"),
                    "--split", "mini-dev", "--ids", "DEV-D1-01", "--backend", "cmd", "--cmd", cmd,
                    "--model-id", "model-qa", "--out-dir", str(out_dir),
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["contestant_backend_model"], "model-qa")
            self.assertEqual(meta["cmd_sha256"], hashlib.sha256(cmd.encode("utf-8")).hexdigest())
            self.assertNotIn("usage", meta)
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertIn("MODEL_ENV=model-qa", rec["answer"])
            usage_file = json.loads((out_dir / "usage.json").read_text(encoding="utf-8"))
            self.assertEqual(rec["usage"], usage_file["cases"]["DEV-D1-01"])
            self.assertEqual(rec["usage"]["source"], "dsh-session")

    def test_usage_scorer_is_executed_and_dimension_written(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "qa-run"
            proc = _run(
                [
                    str(RUN_TASK), "run", "--task", "expert-qa-bare", "--arm", "bare",
                    "--backend", "mock", "--ids", "DEV-D1-01", "--out-dir", str(out_dir),
                ]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            dim_lines = (out_dir / "dimension_scores.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(dim_lines), 1)
            entry = json.loads(dim_lines[0])
            by_scorer = {s["scorer"]: s for s in entry["scores"]}
            self.assertIn("usage", by_scorer)
            usage_score = by_scorer["usage"]
            self.assertEqual(usage_score["dimension"], "efficiency")
            self.assertIsNone(usage_score["value"])
            self.assertTrue(usage_score["applicable"])
            self.assertFalse(usage_score["recorded"])
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            eff_dim = summary["dimensions"]["efficiency"]
            self.assertEqual(eff_dim["n"], 1)
            self.assertEqual(eff_dim["applicable"], 1)
            self.assertEqual(eff_dim["recorded"], 0)
            self.assertEqual(eff_dim["not_recorded"], 1)
            self.assertEqual(eff_dim["denominator"], 0)
            self.assertTrue(eff_dim["small_sample"])


class CompareTaskDeclEnvTest(unittest.TestCase):
    def test_union_with_real_task_decl_and_per_record_env_check(self) -> None:
        task = tasks.load_tasks(INFERENCE_PACK)[0]
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "b"
            cand = tmp / "c"
            base_usages = {"c1": _usage("dsh-session", tokens_in_uncached=1000)}
            cand_usages = {"c1": _usage("dsh-session", tokens_in_uncached=1400)}
            base_meta = _meta(arm="bare", env_arm=task["env"]["bare"], task_id=task["id"],
                              task_fingerprint=tasks.task_fingerprint(task))
            cand_meta = _meta(arm="full", env_arm=task["env"]["full"], task_id=task["id"],
                              task_fingerprint=tasks.task_fingerprint(task))
            _write_inference_run(base, base_meta, {"c1": False}, base_usages)
            _write_inference_run(cand, cand_meta, {"c1": True}, cand_usages)
            for run_dir, arm, env in ((base, "bare", task["env"]["bare"]), (cand, "full", task["env"]["full"])):
                (run_dir / "dimension_scores.jsonl").write_text(
                    json.dumps({"case_id": "c1", "arm": arm, "env": env, "scores": []}) + "\n",
                    encoding="utf-8",
                )
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["cases"][0]["delta_efficiency"]["tokens_in"], 400)
            self.assertEqual(payload["cases"][0]["flag"], "capability_up_efficiency_down")
            self.assertTrue(payload["record_env"]["enabled"])
            self.assertTrue(payload["record_env"]["baseline"]["ok"])
            self.assertTrue(payload["record_env"]["candidate"]["ok"])

            bad_env = dict(task["env"]["full"])
            bad_env["kb_mode"] = "none"
            (cand / "dimension_scores.jsonl").write_text(
                json.dumps({"case_id": "c1", "arm": "full", "env": bad_env, "scores": []}) + "\n",
                encoding="utf-8",
            )
            refused = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(refused.returncode, 2)
            self.assertIn("per-record arm/env mismatch", refused.stderr)


if __name__ == "__main__":
    unittest.main()
