"""usage 效率评分器：不合成单一效率分，用量缺失记 recorded=False，可得记 True。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench.scorers import ScoreInput, usage


def _inp(answer: str, native: dict | None = None) -> ScoreInput:
    return ScoreInput(
        case_id="c1",
        answer=answer,
        trace_path=None,
        truth={},
        sandbox_root=None,
        arm="bare",
        run_meta={},
        native=native or {},
    )


class UsageScorerTest(unittest.TestCase):
    def test_usage_scorer_never_synthesizes_a_score(self) -> None:
        for answer in ("", "a complete answer"):
            rec = usage.score(_inp(answer))
            self.assertEqual(rec.dimension, "efficiency")
            self.assertEqual(rec.scorer, "usage")
            self.assertEqual(rec.scorer_version, usage.SCORER_VERSION)
            self.assertIsNone(rec.value)
            self.assertTrue(rec.applicable)
            self.assertFalse(rec.recorded)
            self.assertEqual(rec.measurement, "valid")
            self.assertEqual(rec.flags, [])
            self.assertEqual(rec.detail["collected_in"], "usage.json")

    def test_recorded_follows_usage_availability(self) -> None:
        available = {
            "turns": 2,
            "tokens_in_uncached": 100,
            "cache_read": 10,
            "cache_write": 0,
            "tokens_out": 20,
            "tool_calls": 1,
            "bytes_read": 50,
            "elapsed_s": 3.0,
            "source": "dsh-session",
            "applicable": {f: True for f in (
                "turns", "tokens_in_uncached", "cache_read", "cache_write",
                "tokens_out", "tool_calls", "bytes_read", "elapsed_s",
            )},
            "reason": None,
        }
        rec = usage.score(_inp("answer", {"usage": available}))
        self.assertTrue(rec.recorded)
        self.assertIsNone(rec.value)
        self.assertEqual(rec.detail["usage_source"], "dsh-session")

        missing = {
            "turns": None,
            "tokens_in_uncached": None,
            "cache_read": None,
            "cache_write": None,
            "tokens_out": None,
            "tool_calls": None,
            "bytes_read": None,
            "elapsed_s": None,
            "source": "dsh-session",
            "applicable": {f: False for f in available["applicable"]},
            "reason": "harness_session not recorded",
        }
        rec_missing = usage.score(_inp("answer", {"usage": missing}))
        self.assertFalse(rec_missing.recorded)
        self.assertIsNone(rec_missing.value)
        self.assertIn("harness_session", rec_missing.detail["reason"])


if __name__ == "__main__":
    unittest.main()
