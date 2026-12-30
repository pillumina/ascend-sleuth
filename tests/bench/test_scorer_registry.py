"""评分器注册表：发现、声明核对、调用与预检。"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import scorers


class ScorerRegistryTest(unittest.TestCase):
    def test_discover_finds_all_declared_scorers(self) -> None:
        found = scorers.discover_scorers()
        for name in ("inference_resolve", "pr_lookup_strict", "qa_rubric", "field_scene"):
            self.assertIn(name, found)
            mod = found[name]
            self.assertIsInstance(mod.DIMENSION, str)
            self.assertTrue(mod.DIMENSION)
            self.assertIsInstance(mod.SCORER_VERSION, str)
            self.assertIsInstance(mod.REQUIRES_TRACE, bool)
            self.assertTrue(callable(mod.score))

    def test_every_scorer_has_a_test_file(self) -> None:
        for name in scorers.discover_scorers():
            self.assertTrue(
                (ROOT / "tests" / "bench" / f"test_scorer_{name}.py").is_file(),
                f"missing tests/bench/test_scorer_{name}.py",
            )

    def test_declaration_version_mismatch_raises(self) -> None:
        with self.assertRaises(scorers.ScorerError) as ctx:
            scorers.check_declaration(
                {"dimension": "correctness", "name": "inference_resolve", "version": "wrong-version"}
            )
        self.assertIn("version mismatch", str(ctx.exception))
        self.assertIn("wrong-version", str(ctx.exception))

    def test_declaration_dimension_mismatch_raises(self) -> None:
        with self.assertRaises(scorers.ScorerError) as ctx:
            scorers.check_declaration(
                {"dimension": "evidence", "name": "inference_resolve", "version": "inference-score-v2"}
            )
        self.assertIn("dimension mismatch", str(ctx.exception))

    def test_unknown_scorer_raises(self) -> None:
        with self.assertRaises(scorers.ScorerError):
            scorers.load_scorer("no_such_scorer_xyz")
        errors = scorers.preflight_scorers(
            [{"dimension": "correctness", "name": "no_such_scorer_xyz", "version": "v1"}]
        )
        self.assertTrue(any("not found" in e for e in errors), errors)

    def test_preflight_reports_missing_test_file(self) -> None:
        decl = [{"dimension": "correctness", "name": "qa_rubric", "version": "qa-rubric-v1"}]
        self.assertEqual(scorers.preflight_scorers(decl), [])
        with tempfile.TemporaryDirectory() as td:
            errors = scorers.preflight_scorers(decl, tests_root=Path(td))
            self.assertEqual(len(errors), 1)
            self.assertIn("missing test file", errors[0])

    def test_call_scorer_returns_score_record(self) -> None:
        inp = scorers.ScoreInput(
            case_id="c1",
            answer="answer",
            trace_path=None,
            truth={},
            sandbox_root=None,
            arm="bare",
            run_meta={},
            native={"score": 7.0},
            backend_kind="cmd",
        )
        rec = scorers.call_scorer("qa_rubric", inp)
        self.assertIsInstance(rec, scorers.ScoreRecord)
        self.assertEqual(rec.scorer, "qa_rubric")
        self.assertEqual(rec.value, 7.0)


if __name__ == "__main__":
    unittest.main()
