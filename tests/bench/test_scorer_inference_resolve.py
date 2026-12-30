"""inference_resolve 评分器：只搬运 native 判定。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench.scorers import ScoreInput, inference_resolve


def _inp(native: dict | None = None, answer: str = "answer") -> ScoreInput:
    return ScoreInput(
        case_id="c1",
        answer=answer,
        trace_path=None,
        truth={},
        sandbox_root=None,
        arm="bare",
        run_meta={},
        native=native or {},
        backend_kind="cmd",
    )


class InferenceResolveScorerTest(unittest.TestCase):
    def test_reads_native_resolved(self) -> None:
        good = inference_resolve.score(_inp({"resolved": True}))
        self.assertEqual(good.value, 1.0)
        self.assertEqual(good.scorer, "inference_resolve")
        self.assertEqual(good.scorer_version, inference_resolve.SCORER_VERSION)
        self.assertTrue(good.applicable)
        self.assertTrue(good.recorded)
        self.assertEqual(good.measurement, "valid")
        self.assertNotIn("placeholder", good.detail)
        bad = inference_resolve.score(_inp({"resolved": False}, answer=""))
        self.assertEqual(bad.value, 0.0)
        self.assertTrue(bad.recorded)

    def test_judge_error_is_measurement_failed_and_missing_native_unrecorded(self) -> None:
        failed = inference_resolve.score(_inp({"judge_error": True}))
        self.assertEqual(failed.measurement, "measurement_failed")
        self.assertIsNone(failed.value)
        missing = inference_resolve.score(_inp({}))
        self.assertFalse(missing.recorded)
        self.assertIsNone(missing.value)


if __name__ == "__main__":
    unittest.main()
