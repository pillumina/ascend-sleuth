"""qa_rubric 评分器：搬运 native 评分结果。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench.scorers import ScoreInput, qa_rubric


def _inp(native: dict | None = None) -> ScoreInput:
    return ScoreInput(
        case_id="c1",
        answer="answer",
        trace_path=None,
        truth={},
        sandbox_root=None,
        arm="bare",
        run_meta={},
        native=native or {},
        backend_kind="cmd",
    )


class QaRubricScorerTest(unittest.TestCase):
    def test_reads_native_score(self) -> None:
        rec = qa_rubric.score(_inp({"score": 8.5}))
        self.assertEqual(rec.value, 8.5)
        self.assertTrue(rec.recorded)
        failed = qa_rubric.score(_inp({"error": "judge down"}))
        self.assertEqual(failed.measurement, "measurement_failed")
        missing = qa_rubric.score(_inp({}))
        self.assertFalse(missing.recorded)
        self.assertIsNone(missing.value)


if __name__ == "__main__":
    unittest.main()
