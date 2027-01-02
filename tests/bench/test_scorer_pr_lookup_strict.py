"""pr_lookup_strict 评分器：搬运 native strict_resolved 判定。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench.scorers import ScoreInput, pr_lookup_strict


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


class PrLookupStrictScorerTest(unittest.TestCase):
    def test_reads_native_strict_resolved(self) -> None:
        rec = pr_lookup_strict.score(_inp({"strict_resolved": True}))
        self.assertEqual(rec.value, 1.0)
        self.assertTrue(rec.recorded)
        self.assertEqual(pr_lookup_strict.score(_inp({"strict_resolved": False})).value, 0.0)
        missing = pr_lookup_strict.score(_inp({}))
        self.assertFalse(missing.recorded)
        self.assertIsNone(missing.value)


if __name__ == "__main__":
    unittest.main()
