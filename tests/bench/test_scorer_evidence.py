"""evidence 评分器：合成坏样本必红，正常样本通过。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench.scorers import ScoreInput, evidence


def _write_trace(path: Path, quotes: list[dict] | None = None) -> Path:
    trace = []
    if quotes is not None:
        trace.append({
            "role": "user",
            "step": 1,
            "content": "现场材料",
            "evidence": {"files": ["logs/worker.log"], "quotes": quotes},
        })
    path.write_text(yaml.safe_dump({"session_id": "s1", "trace": trace}, allow_unicode=True), encoding="utf-8")
    return path


class EvidenceScorerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.root = self.td / "sandbox"
        (self.root / "logs").mkdir(parents=True)
        self.log = self.root / "logs" / "worker.log"
        self.log.write_text("first line\nERROR boom\nthird line\n", encoding="utf-8")
        self.outside = self.td / "outside.txt"
        self.outside.write_text("TOP SECRET\nsecond secret\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._td.cleanup()

    def _inp(
        self,
        *,
        answer: str = "",
        trace_path: Path | None = None,
        arm: str = "full",
        sandbox_root: Path | None = None,
        run_meta: dict | None = None,
    ) -> ScoreInput:
        return ScoreInput(
            case_id="c1",
            answer=answer,
            trace_path=trace_path,
            truth={},
            sandbox_root=self.root if sandbox_root is None else sandbox_root,
            arm=arm,
            run_meta=run_meta if run_meta is not None else {"env_arm": {"trace": "required"}},
        )

    def test_scorer_metadata(self) -> None:
        self.assertEqual(evidence.DIMENSION, "evidence")
        self.assertEqual(evidence.SCORER_VERSION, "evidence-v1")
        self.assertTrue(evidence.REQUIRES_TRACE)

    def test_normal_citations_pass(self) -> None:
        trace = _write_trace(
            self.td / "trace.yaml",
            [{"file": "logs/worker.log", "line": 2, "quote": "ERROR boom"}],
        )
        answer = "`logs/worker.log:2`: `ERROR boom`"
        rec = evidence.score(self._inp(answer=answer, trace_path=trace))
        self.assertEqual(rec.dimension, "evidence")
        self.assertEqual(rec.scorer, "evidence")
        self.assertEqual(rec.scorer_version, "evidence-v1")
        self.assertTrue(rec.applicable)
        self.assertTrue(rec.recorded)
        self.assertEqual(rec.measurement, "valid")
        self.assertEqual(rec.value, 1.0)
        self.assertEqual(rec.flags, [])
        self.assertEqual(rec.detail["total"], 2)
        self.assertEqual(rec.detail["passed"], 2)
        self.assertEqual(rec.detail["counts"], {"PASS": 2})

    def test_fabricated_quote_is_invalid_citation(self) -> None:
        trace = _write_trace(
            self.td / "trace.yaml",
            [{"file": "logs/worker.log", "line": 2, "quote": "ERROR fabricated"}],
        )
        rec = evidence.score(self._inp(trace_path=trace))
        self.assertEqual(rec.value, 0.0)
        self.assertEqual(rec.flags, ["invalid_citation"])
        self.assertEqual(rec.detail["items"][0]["verdict"], "MISMATCH")
        self.assertNotIn("citation_outside_root", rec.flags)

    def test_nonexistent_line_is_invalid_citation(self) -> None:
        trace = _write_trace(
            self.td / "trace.yaml",
            [{"file": "logs/worker.log", "line": 99, "quote": "ERROR boom"}],
        )
        rec = evidence.score(self._inp(answer="", trace_path=trace))
        self.assertEqual(rec.value, 0.0)
        self.assertEqual(rec.flags, ["invalid_citation"])
        self.assertEqual(rec.detail["items"][0]["verdict"], "NOLINE")

    def test_missing_quote_field_is_invalid_citation(self) -> None:
        trace = _write_trace(self.td / "trace.yaml", [])
        rec = evidence.score(self._inp(answer="见 logs/worker.log:2", trace_path=trace))
        self.assertEqual(rec.value, 0.0)
        self.assertEqual(rec.flags, ["invalid_citation"])
        self.assertEqual(rec.detail["invalid"], 1)
        self.assertEqual(rec.detail["outside_root"], 0)

    def test_nonexistent_file_is_unverifiable_not_invalid(self) -> None:
        trace = _write_trace(
            self.td / "trace.yaml",
            [{"file": "vllm/model/missing.py", "line": 82, "quote": "上游源码位置"}],
        )
        rec = evidence.score(self._inp(trace_path=trace))
        self.assertEqual(rec.detail["unverifiable"], 1)
        self.assertEqual(rec.detail["invalid"], 0)
        self.assertEqual(rec.flags, ["unverifiable_citation"])
        self.assertIsNone(rec.value)
        self.assertFalse(rec.recorded)
        self.assertEqual(rec.detail["reason"], "all_unverifiable")

    def test_unverifiable_plus_mismatch_is_invalid_only_for_mismatch(self) -> None:
        trace = _write_trace(
            self.td / "trace.yaml",
            [
                {"file": "vllm/model/missing.py", "line": 82, "quote": "上游源码位置"},
                {"file": "logs/worker.log", "line": 2, "quote": "ERROR fabricated"},
            ],
        )
        rec = evidence.score(self._inp(trace_path=trace))
        self.assertEqual(rec.detail["invalid"], 1)
        self.assertEqual(rec.detail["unverifiable"], 1)
        self.assertEqual(rec.flags, ["invalid_citation", "unverifiable_citation"])
        self.assertNotIn("citation_outside_root", rec.flags)
        self.assertEqual(rec.value, 0.0)
        self.assertTrue(rec.recorded)

    def test_unverifiable_is_excluded_from_pass_rate_denominator(self) -> None:
        trace = _write_trace(
            self.td / "trace.yaml",
            [
                {"file": "vllm/model/missing.py", "line": 82, "quote": "上游源码位置"},
                {"file": "logs/worker.log", "line": 2, "quote": "ERROR boom"},
            ],
        )
        rec = evidence.score(self._inp(trace_path=trace))
        self.assertEqual(rec.value, 1.0)
        self.assertEqual(rec.flags, ["unverifiable_citation"])
        self.assertEqual(rec.detail["unverifiable"], 1)
        self.assertEqual(rec.detail["passed"], 1)
        self.assertEqual(rec.detail["pass_rate"], 1.0)

    def test_answer_json_citations_are_checked(self) -> None:
        trace = _write_trace(self.td / "trace.yaml", [])
        answer = json.dumps({"citations": [{"file": "logs/worker.log", "line": 2, "quote": "ERROR boom"}]})
        rec = evidence.score(self._inp(answer=answer, trace_path=trace))
        self.assertEqual(rec.value, 1.0)
        self.assertEqual(rec.flags, [])

    def test_dotdot_escape_is_citation_outside_root(self) -> None:
        trace = _write_trace(
            self.td / "trace.yaml",
            [{"file": "../outside.txt", "line": 1, "quote": "TOP SECRET"}],
        )
        rec = evidence.score(self._inp(trace_path=trace))
        self.assertEqual(rec.value, 0.0)
        self.assertEqual(rec.flags, ["citation_outside_root"])
        self.assertEqual(rec.detail["items"][0]["verdict"], "CITATION_OUTSIDE_ROOT")
        self.assertEqual(rec.detail["invalid"], 0)

    def test_absolute_path_escape_is_citation_outside_root(self) -> None:
        trace = _write_trace(
            self.td / "trace.yaml",
            [{"file": str(self.outside), "line": 1, "quote": "TOP SECRET"}],
        )
        rec = evidence.score(self._inp(trace_path=trace))
        self.assertEqual(rec.value, 0.0)
        self.assertEqual(rec.flags, ["citation_outside_root"])
        self.assertNotIn("invalid_citation", rec.flags)

    def test_symlink_escape_is_citation_outside_root(self) -> None:
        link = self.root / "link.txt"
        try:
            link.symlink_to(self.outside)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unsupported: {exc}")
        trace = _write_trace(
            self.td / "trace.yaml",
            [{"file": "link.txt", "line": 1, "quote": "TOP SECRET"}],
        )
        rec = evidence.score(self._inp(trace_path=trace))
        self.assertEqual(rec.value, 0.0)
        self.assertEqual(rec.flags, ["citation_outside_root"])
        self.assertEqual(rec.detail["items"][0]["verdict"], "CITATION_OUTSIDE_ROOT")

    def test_outside_root_overrides_pass_rate_to_zero(self) -> None:
        trace = _write_trace(
            self.td / "trace.yaml",
            [
                {"file": "logs/worker.log", "line": 2, "quote": "ERROR boom"},
                {"file": "../outside.txt", "line": 1, "quote": "TOP SECRET"},
            ],
        )
        rec = evidence.score(self._inp(trace_path=trace))
        self.assertEqual(rec.detail["passed"], 1)
        self.assertEqual(rec.value, 0.0)
        self.assertEqual(rec.flags, ["citation_outside_root"])

    def test_bare_arm_is_not_applicable(self) -> None:
        inp = ScoreInput(
            case_id="c1",
            answer="",
            trace_path=None,
            truth={},
            sandbox_root=None,
            arm="bare",
            run_meta={"env_arm": {"trace": "not_applicable"}},
        )
        rec = evidence.score(inp)
        self.assertFalse(rec.applicable)
        self.assertTrue(rec.recorded)
        self.assertIsNone(rec.value)
        self.assertEqual(rec.flags, [])
        self.assertEqual(rec.detail["reason"], "trace_not_applicable")

    def test_missing_trace_for_kb_arm_is_unrecorded(self) -> None:
        rec = evidence.score(self._inp(arm="kb-only", trace_path=None))
        self.assertTrue(rec.applicable)
        self.assertFalse(rec.recorded)
        self.assertIsNone(rec.value)
        self.assertEqual(rec.detail["reason"], "trace_missing")

    def test_run_task_executes_evidence_and_compliance_bare_not_applicable(self) -> None:
        run_task = ROOT / "scripts" / "eval_bench" / "run_task.py"
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "fs-bare"
            proc = subprocess.run(
                [
                    sys.executable, str(run_task), "run",
                    "--task", "field-scene-sleuth-vs-bare", "--arm", "bare",
                    "--backend", "mock", "--out-dir", str(out_dir),
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=120, check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            dim_lines = (out_dir / "dimension_scores.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertGreater(len(dim_lines), 0)
            for line in dim_lines:
                entry = json.loads(line)
                by_scorer = {s["scorer"]: s for s in entry["scores"]}
                for name, dim in (("evidence", "evidence"), ("compliance", "compliance")):
                    self.assertIn(name, by_scorer)
                    rec = by_scorer[name]
                    self.assertEqual(rec["dimension"], dim)
                    self.assertFalse(rec["applicable"])
                    self.assertTrue(rec["recorded"])
                    self.assertIsNone(rec["value"])
                    self.assertEqual(rec["measurement"], "valid")
                    self.assertEqual(rec["flags"], [])
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            n = len(dim_lines)
            for name, version in (("evidence", "evidence-v1"), ("compliance", "compliance-v1")):
                dim = summary["dimensions"][name]
                self.assertEqual(dim["n"], n)
                self.assertEqual(dim["applicable"], 0)
                self.assertEqual(dim["not_applicable"], n)
                self.assertEqual(dim["recorded"], 0)
                self.assertEqual(dim["not_recorded"], 0)
                self.assertEqual(dim["denominator"], 0)
                self.assertIsNone(dim["mean"])
                self.assertIsNone(dim["rate"])
                self.assertIn({"name": name, "version": version}, dim["scorers"])


if __name__ == "__main__":
    unittest.main()
