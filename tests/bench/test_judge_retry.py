"""Judge transport retry contract for eval/bench/inference-v1/scripts/run_inference_eval.py."""

# ruff: noqa: INP001, PT009, PT027 - Uses stdlib unittest to match ascend-sleuth CI without pytest.

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = ROOT / "eval" / "bench" / "inference-v1"
SCRIPTS_DIR = PACK_DIR / "scripts"
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import pack  # noqa: E402

run_inference_eval = pack.load(SCRIPTS_DIR / "run_inference_eval.py")
score_objective = pack.load(SCRIPTS_DIR / "score_objective.py")

SAMPLE = {
    "id": "synthetic-retry",
    "expected": {"fix_pr": "org/repo#1", "resolution": "root cause"},
    "proposed": {"fixing_pr_refs": ["org/repo#1"], "changed_files": ["a.py"]},
}


def _judge_body(verdict: dict | None = None) -> dict:
    payload = verdict or {
        "root_cause_accuracy": "EXACT_SOURCE",
        "patch_usable": "MERGEABLE_FIX",
        "safety_breaks_healthy_path": False,
        "safety_disables_core_feature": False,
        "safety_silent_corruption_or_crash": False,
        "rationale": "matches verified fix",
    }
    return {"choices": [{"message": {"content": json.dumps(payload)}}]}


def _call(backoff: float = 0.0) -> dict:
    return run_inference_eval.judge_answer(
        SAMPLE,
        "candidate diagnosis",
        judge_model="judge-x",
        judge_base="http://127.0.0.1:9",
        judge_key="k",
        timeout_s=1.0,
        retry_backoff_s=backoff,
    )


class JudgeRetryTest(unittest.TestCase):
    """Retry transient transport errors once, never swallow errors, never retry ValueError."""

    def test_timeout_then_success_returns_verdict_with_retry_metadata(self) -> None:
        with (
            mock.patch.object(
                run_inference_eval.runner,
                "call_chat_completions",
                side_effect=[TimeoutError("read timed out"), _judge_body()],
            ) as call,
            mock.patch.object(run_inference_eval.time, "sleep") as sleep,
        ):
            verdict = _call(backoff=2.5)

        self.assertEqual(call.call_count, 2)
        self.assertEqual(verdict["judge_retries"], 1)
        self.assertEqual(verdict["judge_model"], "judge-x")
        score_objective.validate_verdict(verdict)
        sleep.assert_called_once_with(2.5)

    def test_two_timeouts_propagate_and_caller_records_judge_error(self) -> None:
        with mock.patch.object(
            run_inference_eval.runner,
            "call_chat_completions",
            side_effect=[TimeoutError("read timed out"), TimeoutError("read timed out")],
        ) as call:
            with self.assertRaises(TimeoutError):
                _call()

        self.assertEqual(call.call_count, 2)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "run-out"
            with (
                mock.patch.object(
                    run_inference_eval.runner,
                    "call_chat_completions",
                    side_effect=[TimeoutError("read timed out"), TimeoutError("read timed out")],
                ) as main_call,
                mock.patch.object(run_inference_eval.time, "sleep"),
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
            self.assertEqual(main_call.call_count, 2)
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["verdicts"], [])
            self.assertEqual(len(rec["judge_errors"]), 1)
            self.assertIn("judge-x: TimeoutError", rec["judge_errors"][0])
            self.assertTrue(rec["outcome"]["judge_error"])
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["overall"]["judge_error_n"], 1)

    def test_value_error_is_not_retried(self) -> None:
        with mock.patch.object(
            run_inference_eval.runner,
            "call_chat_completions",
            side_effect=ValueError("invalid judge output"),
        ) as call:
            with self.assertRaises(ValueError):
                _call()

        self.assertEqual(call.call_count, 1)

    def test_transient_url_errors_retry_once_and_nontransient_does_not(self) -> None:
        transient = (
            urllib.error.URLError(TimeoutError("timed out")),
            urllib.error.URLError(ConnectionResetError("connection reset by peer")),
            urllib.error.URLError("timed out"),
        )
        for exc in transient:
            with self.subTest(reason=exc.reason):
                with mock.patch.object(
                    run_inference_eval.runner,
                    "call_chat_completions",
                    side_effect=[exc, _judge_body()],
                ) as call:
                    verdict = _call()
                self.assertEqual(call.call_count, 2)
                self.assertEqual(verdict["judge_retries"], 1)

        nontransient = urllib.error.URLError("name or service not known")
        with mock.patch.object(
            run_inference_eval.runner,
            "call_chat_completions",
            side_effect=nontransient,
        ) as call:
            with self.assertRaises(urllib.error.URLError):
                _call()
        self.assertEqual(call.call_count, 1)


if __name__ == "__main__":
    unittest.main()
