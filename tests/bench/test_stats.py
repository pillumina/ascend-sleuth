"""eval_bench.stats：三个函数的已知值，以及 None 跳过规则。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import stats


class StatsTest(unittest.TestCase):
    def test_mcnemar_known_values(self):
        self.assertEqual(stats.mcnemar_exact_two_sided(0, 0), 1.0)
        self.assertEqual(stats.mcnemar_exact_two_sided(2, 1), 1.0)  # 2*P(X<=1 | n=3)=1.0
        self.assertEqual(stats.mcnemar_exact_two_sided(0, 5), 0.0625)  # 2*(1/32)
        self.assertEqual(stats.mcnemar_exact_two_sided(8, 0), 0.007812)  # 2/256 rounded to 6 places

    def test_wilson_known_values(self):
        self.assertIsNone(stats.wilson_ci95(0, 0))
        lo, hi = stats.wilson_ci95(0, 1)
        self.assertEqual(lo, 0.0)
        self.assertEqual(hi, 0.7935)
        self.assertEqual(stats.wilson_ci95(10, 10), [0.7225, 1.0])

    def test_paired_compare_skips_none(self):
        res = stats.paired_compare({"a": True, "b": False, "c": None, "d": False}, {"a": True, "b": True, "c": True, "d": None})
        self.assertEqual(res.common_n, 2)
        self.assertEqual(res.gained, ["b"])
        self.assertEqual(res.regressed, [])
        self.assertEqual(res.both_pass, 1)
        self.assertEqual(res.both_fail, 0)
        self.assertEqual(res.skipped, ["c", "d"])
        self.assertEqual(res.mcnemar_p, 1.0)


if __name__ == "__main__":
    unittest.main()
