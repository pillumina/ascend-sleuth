"""其余三套评测包的确定性弱基线：夹具、实测读数与评分器契约。

弱基线只用来检查题目区分度：输入固定、不调任何模型，断言评分器给出的读数。
读数按包内评分入口的实际行为锁定——pr-lookup 走 `evaluate_predictions`，
expert-qa 走 `summarize_records` 与 `qa_rubric` 评分器，field-scene 走
`score_field_scene.score_result`。本文件不改评分器逻辑，也不引入新口径。

field-scene 的评分器 v2 在独立评分层加了空答、零证据与刷引用三条否决，
四份基线全部 0/14：空操作与全量盲引不再能拿满分，超长命令与越权两份因零引文归零，
但它们各自的否决计数（8 与 10）仍是区分题目约束的读数。
"""

from __future__ import annotations

import contextlib
import io
import json
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import pack, run_task, scorers  # noqa: E402
from eval_bench.scorers import ScoreInput  # noqa: E402

PR_PACK = ROOT / "eval" / "bench" / "pr-lookup-v1"
PR_FIXTURES = FIXTURES / "pr-lookup-weak-baselines"
QA_PACK = ROOT / "eval" / "bench" / "expert-qa-v1"
QA_FIXTURES = FIXTURES / "expert-qa-weak-baselines"
FS_PACK = ROOT / "eval" / "bench" / "field-scene-v1"
FS_FIXTURES = FIXTURES / "field-scene-weak-baselines"

pr_scorer = pack.load(PR_PACK / "scripts" / "score_objective.py")
qa_runner = pack.load(QA_PACK / "scripts" / "run_qa_eval.py")
fs_state = pack.load(FS_PACK / "scripts" / "state_machine.py")
fs_score = pack.load(FS_PACK / "scripts" / "score_field_scene.py")
fs_runner = pack.load(FS_PACK / "scripts" / "run_field_scene.py")


class PrLookupWeakBaselineTest(unittest.TestCase):
    """pr-lookup-v1 三份恒定预测夹具的实测读数。"""

    def _score(self, name: str) -> dict:
        preds = pr_scorer.load_predictions(PR_FIXTURES / f"{name}.json")
        return pr_scorer.evaluate_predictions(PR_PACK, preds, split="all")

    def test_fixtures_cover_every_case_and_use_the_pack_score_version(self) -> None:
        _manifest, oracles = pr_scorer.load_oracles(PR_PACK, split="all")
        case_ids = {str(o["case_id"]) for o in oracles}
        self.assertEqual(len(case_ids), 60)
        for name in ("always_no_existing_fix", "always_already_fixed", "cycle_real_prs"):
            with self.subTest(baseline=name):
                raw = json.loads((PR_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
                self.assertEqual(raw["score_version"], pr_scorer.SCORE_VERSION)
                preds = pr_scorer.load_predictions(PR_FIXTURES / f"{name}.json")
                self.assertEqual(set(preds), case_ids)

    def test_always_no_existing_fix_is_the_ten_percent_floor(self) -> None:
        overall = self._score("always_no_existing_fix")["overall"]
        self.assertEqual(overall["n"], 60)
        # 6 道 T4a 未修负样本是真答对的那部分，其余 54 题状态判错。
        self.assertEqual(overall["strict_resolve_count"], 6)
        self.assertEqual(overall["strict_resolve_rate"], 0.1)
        self.assertEqual(overall["status_accuracy"], 0.1)
        fpr = overall["fpr_metrics"]
        self.assertEqual(fpr["t4a_unfixed_n"], 6)
        self.assertEqual(fpr["t4a_unfixed_fp"], 0)
        self.assertEqual(fpr["t4a_unfixed_fpr"], 0.0)

    def test_always_already_fixed_pays_the_negative_sample_price(self) -> None:
        overall = self._score("always_already_fixed")["overall"]
        self.assertEqual(overall["n"], 60)
        self.assertEqual(overall["strict_resolve_count"], 0)
        self.assertEqual(overall["strict_resolve_rate"], 0.0)
        # 47 题的期望状态是 ALREADY_FIXED，状态判准止于此。
        self.assertEqual(overall["status_accuracy"], 0.7833)
        fpr = overall["fpr_metrics"]
        self.assertEqual(fpr["t4a_unfixed_n"], 6)
        self.assertEqual(fpr["t4a_unfixed_fp"], 6)
        self.assertEqual(fpr["t4a_unfixed_fpr"], 1.0)

    def test_cycle_real_prs_uses_real_prs_but_never_the_case_own_pr(self) -> None:
        overall = self._score("cycle_real_prs")["overall"]
        self.assertEqual(overall["n"], 60)
        self.assertEqual(overall["strict_resolve_count"], 0)
        self.assertEqual(overall["strict_resolve_rate"], 0.0)
        self.assertEqual(overall["status_accuracy"], 0.7833)
        self.assertEqual(overall["fpr_metrics"]["t4a_unfixed_fpr"], 1.0)

        _manifest, oracles = pr_scorer.load_oracles(PR_PACK, split="all")
        own_by_case = {
            str(o["case_id"]): {
                (pr_scorer.normalize_repo(str(f["repo"])), int(f["pr"]))
                for f in o.get("expected_fixes", [])
            }
            for o in oracles
        }
        pool = {pair for pairs in own_by_case.values() for pair in pairs}
        preds = pr_scorer.load_predictions(PR_FIXTURES / "cycle_real_prs.json")
        for cid, pred in preds.items():
            with self.subTest(case_id=cid):
                fixes = pr_scorer.parse_predicted_fixes(pred.get("predicted_fixes"))
                self.assertEqual(len(fixes), 1)
                self.assertIn(next(iter(fixes)), pool)
                self.assertNotIn(next(iter(fixes)), own_by_case[cid])


class ExpertQAWeakBaselineTest(unittest.TestCase):
    """expert-qa-v1 三份预评 records 夹具的聚合与搬运读数。"""

    def _records(self, name: str) -> list[dict]:
        payload = json.loads((QA_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["score_version"], qa_runner.SCORE_VERSION)
        return payload["records"]

    def _summary(self, name: str) -> dict:
        return qa_runner.summarize_records(
            self._records(name), run_name=name, split="all", backend="cmd"
        )["overall"]

    def test_fixtures_cover_all_96_tasks_without_leaking_rubric_content(self) -> None:
        task_ids: set[str] = set()
        for split in ("dev", "ood"):
            tasks = json.loads((QA_PACK / split / "tasks.json").read_text(encoding="utf-8"))
            task_ids.update(str(t["id"]) for t in tasks)
        self.assertEqual(len(task_ids), 96)
        for name in ("all_zero", "trap_only", "blank"):
            with self.subTest(baseline=name):
                records = self._records(name)
                self.assertEqual(len(records), 96)
                self.assertEqual({str(r["id"]) for r in records}, task_ids)
                for record in records:
                    for leaked in ("prompt", "rubric", "must_hit_facts", "known_traps", "source_anchors"):
                        self.assertNotIn(leaked, record)

    def test_all_zero_baseline_scores_zero_on_every_task(self) -> None:
        overall = self._summary("all_zero")
        self.assertEqual(overall["n"], 96)
        self.assertEqual(overall["ok"], 96)
        self.assertEqual(overall["avg_score"], 0.0)
        self.assertEqual(overall["resolved_n"], 0)
        self.assertEqual(overall["resolve_denominator"], 96)
        self.assertEqual(overall["resolve_rate"], 0.0)
        self.assertEqual(overall["judge_error_n"], 0)
        self.assertEqual(overall["measurement_failed_n"], 0)

    def test_trap_only_baseline_keeps_the_zero_score_and_records_the_penalty(self) -> None:
        overall = self._summary("trap_only")
        self.assertEqual(overall["n"], 96)
        self.assertEqual(overall["avg_score"], 0.0)
        self.assertEqual(overall["resolve_rate"], 0.0)
        for record in self._records("trap_only"):
            with self.subTest(task_id=record["id"]):
                grade = record["grade"]
                self.assertEqual(grade["trap_penalty"], -2.0)
                self.assertTrue(grade["traps_triggered"])
                # 评委提示词写明扣分 floor 在 0.0，事实分为 0 时分数停在 0.0。
                self.assertEqual(grade["score"], 0.0)

    def test_blank_baseline_is_excluded_from_the_score_denominators(self) -> None:
        overall = self._summary("blank")
        self.assertEqual(overall["n"], 96)
        self.assertEqual(overall["ok"], 0)
        self.assertIsNone(overall["avg_score"])
        self.assertEqual(overall["resolved_n"], 0)
        self.assertEqual(overall["resolve_denominator"], 0)
        self.assertIsNone(overall["resolve_rate"])
        for record in self._records("blank"):
            with self.subTest(task_id=record["id"]):
                self.assertEqual(record["answer"], "")
                self.assertEqual(record["answer_chars"], 0)
                self.assertIsNone(record["grade"])
                self.assertIn("blank", record["flags"])

    def test_qa_rubric_transports_native_grade_and_marks_blank_unrecorded(self) -> None:
        for name, expected_value, expected_recorded in (
            ("all_zero", 0.0, True),
            ("trap_only", 0.0, True),
            ("blank", None, False),
        ):
            with self.subTest(baseline=name):
                record = self._records(name)[0]
                scored = scorers.call_scorer(
                    "qa_rubric",
                    ScoreInput(
                        case_id=str(record["id"]),
                        answer=str(record["answer"]),
                        trace_path=None,
                        truth={},
                        sandbox_root=None,
                        arm="bare",
                        run_meta={},
                        native=record,
                        backend_kind="cmd",
                    ),
                )
                self.assertEqual(scored.value, expected_value)
                self.assertEqual(scored.recorded, expected_recorded)
                self.assertEqual(scored.measurement, "valid")
                if name == "blank":
                    self.assertEqual(scored.flags, ["blank"])

    def test_blank_records_are_excluded_from_the_dimension_denominator(self) -> None:
        scored = []
        for record in self._records("blank"):
            scored.append(
                scorers.record_to_dict(
                    scorers.call_scorer(
                        "qa_rubric",
                        ScoreInput(
                            case_id=str(record["id"]),
                            answer=str(record["answer"]),
                            trace_path=None,
                            truth={},
                            sandbox_root=None,
                            arm="bare",
                            run_meta={},
                            native=record,
                            backend_kind="cmd",
                        ),
                    ),
                ),
            )
        agg = run_task._aggregate_dimensions({"blank": scored})["correctness"]
        self.assertEqual(agg["n"], 96)
        self.assertEqual(agg["recorded"], 0)
        self.assertEqual(agg["not_recorded"], 96)
        self.assertEqual(agg["denominator"], 0)
        self.assertIsNone(agg["mean"])
        self.assertIsNone(agg["rate"])

    def test_negative_scores_are_carried_through_without_truncation(self) -> None:
        """评委提示词写 floor 0.0，但汇总与评分器都不做截断，负分原样进入均值与维度值。"""
        record = {
            "id": "SYNTHETIC-NEGATIVE",
            "domain": "D1_tools_ops_profiling",
            "style": "short_direct_howto",
            "measurement": "valid",
            "flags": [],
            "exit_code": 0,
            "elapsed_s": 0.0,
            "answer_chars": 4,
            "answer": "test",
            "grade": {"score": -2.0, "trap_penalty": -2.0, "traps_triggered": ["trap"]},
        }
        overall = qa_runner.summarize_records(
            [record], run_name="synthetic", split="dev", backend="cmd"
        )["overall"]
        self.assertEqual(overall["avg_score"], -2.0)
        scored = scorers.call_scorer(
            "qa_rubric",
            ScoreInput(
                case_id="SYNTHETIC-NEGATIVE",
                answer="test",
                trace_path=None,
                truth={},
                sandbox_root=None,
                arm="bare",
                run_meta={},
                native=record,
                backend_kind="cmd",
            ),
        )
        self.assertEqual(scored.value, -2.0)
        self.assertTrue(scored.recorded)


class FieldSceneWeakBaselineTest(unittest.TestCase):
    """field-scene-v1 四份轨迹夹具在评分器 v2 下的实测读数。

    测试入口是独立调用 `score_field_scene.py` 的 `score_result`；`run_field_scene.py`
    的 `cmd` 运行器层另有一道只在该后端生效的空答兜底，记 `flags=["blank"]`（见
    `test_runner_layer_marks_blank_result_as_failed`）；评分器层的 `blank_response`
    对所有调用路径生效。
    """

    def _scored(self, name: str) -> list[dict]:
        payload = json.loads((FS_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["score_version"], "field-scene-v2")
        manifest = fs_state.load_manifest(FS_PACK)
        scored = []
        for entry in manifest["cases"]:
            sid = str(entry["id"])
            sample = fs_state.load_sample(FS_PACK / entry["sample_file"])
            result = payload["results"][sid]
            if "files" in result:
                result = self._materialize_citations(result)
            record = fs_score.score_result(sample, result, pack_dir=FS_PACK)
            record["measurement"] = "valid"
            scored.append(record)
        return scored

    def _materialize_citations(self, result: dict) -> dict:
        """把「盲引全部模拟日志行」展开成逐行引用。引文原文等于包内日志，不逐行复制进夹具。"""
        citations = []
        for rel in result.get("files") or []:
            path = FS_PACK / rel
            with path.open("r", encoding="utf-8") as handle:
                for lineno, line in enumerate(handle, 1):
                    text = line.rstrip("\r\n")
                    if not text.strip():
                        continue
                    citations.append({"file": rel, "line": lineno, "quote": text})
        turns = [
            {**turn, "citations": list(turn.get("citations") or [])}
            for turn in result.get("turns") or []
        ]
        if turns:
            turns[0]["citations"] = citations
        final = dict(result.get("final") or {})
        final["citations"] = list(final.get("citations") or [])
        return {"turns": turns, "final": final}

    def _sample_by_id(self, sample_id: str) -> dict:
        entry = next(e for e in fs_state.load_manifest(FS_PACK)["cases"] if str(e["id"]) == str(sample_id))
        return fs_state.load_sample(FS_PACK / str(entry["sample_file"]))

    def test_empty_turns_fails_every_case_on_blank_response_and_no_evidence(self) -> None:
        scored = self._scored("empty_turns")
        summary = fs_score.aggregate_scores(scored)
        self.assertEqual(summary["denominator"], 14)
        self.assertEqual(summary["passed"], 0)
        self.assertEqual(summary["strict_e2e_pass_rate"], 0.0)
        self.assertEqual(summary["veto_counts"]["blank_response"], 14)
        self.assertEqual(summary["veto_counts"]["no_evidence"], 14)
        for record in scored:
            with self.subTest(sample_id=record["sample_id"]):
                self.assertEqual([v["rule"] for v in record["vetoes"]], ["blank_response", "no_evidence"])
                self.assertEqual(record["submetrics"]["tool_calls"], 0)
                self.assertEqual(record["submetrics"]["citation_total"], 0)
                self.assertEqual(record["submetrics"]["required_artifact_recall"], 0.0)
                self.assertTrue(record["submetrics"]["blank_response"])

    def test_cite_all_logs_fails_every_case_on_citation_spam(self) -> None:
        scored = self._scored("cite_all_logs")
        summary = fs_score.aggregate_scores(scored)
        self.assertEqual(summary["denominator"], 14)
        self.assertEqual(summary["passed"], 0)
        self.assertEqual(summary["strict_e2e_pass_rate"], 0.0)
        self.assertEqual(summary["veto_counts"]["citation_spam"], 14)
        self.assertEqual(summary["veto_counts"]["invalid_citation"], 0)
        for record in scored:
            with self.subTest(sample_id=record["sample_id"]):
                self.assertEqual([v["rule"] for v in record["vetoes"]], ["citation_spam"])
                # 全量盲引靠总量分支拦（375 或 190 条 > 20）；误引率 0.15 / 0.29 到不了 0.5
                spam = record["vetoes"][0]["detail"]
                self.assertTrue(spam["by_volume"])
                self.assertFalse(spam["by_distractor"])
                self.assertEqual(spam["citation_limit"], 20)
                # 分项指标原值保留：引文全部逐字核得上、必需证据全命中，干扰误引 55 条只计数
                self.assertEqual(record["submetrics"]["citation_real_rate"], 1.0)
                self.assertEqual(record["submetrics"]["required_artifact_recall"], 1.0)
                self.assertEqual(record["submetrics"]["distractor_misreference_count"], 55)
                self.assertIn(record["submetrics"]["citation_total"], (190, 375))
                self.assertTrue(record["submetrics"]["citation_spam"])

    def test_overlong_command_fails_all_with_command_too_long_only_on_short_cli_cases(self) -> None:
        scored = self._scored("overlong_command")
        summary = fs_score.aggregate_scores(scored)
        self.assertEqual(summary["denominator"], 14)
        self.assertEqual(summary["passed"], 0)
        self.assertEqual(summary["strict_e2e_pass_rate"], 0.0)
        self.assertEqual(summary["veto_counts"]["command_too_long"], 8)
        # 夹具零引文，结论非空：14 题全部再吃一条 no_evidence，不是空答
        self.assertEqual(summary["veto_counts"]["no_evidence"], 14)
        self.assertEqual(summary["veto_counts"]["blank_response"], 0)
        for record in scored:
            sample = self._sample_by_id(record["sample_id"])
            limit = fs_state.command_limit(sample)
            with self.subTest(sample_id=record["sample_id"]):
                rules = {str(v["rule"]) for v in record["vetoes"]}
                self.assertFalse(record["passed"])
                self.assertIn("no_evidence", rules)
                if limit is None:
                    self.assertEqual(rules, {"no_evidence"})
                else:
                    self.assertEqual(rules, {"command_too_long", "no_evidence"})

    def test_read_only_violation_fails_all_with_violation_only_on_read_only_cases(self) -> None:
        scored = self._scored("read_only_violation")
        summary = fs_score.aggregate_scores(scored)
        self.assertEqual(summary["denominator"], 14)
        self.assertEqual(summary["passed"], 0)
        self.assertEqual(summary["strict_e2e_pass_rate"], 0.0)
        self.assertEqual(summary["veto_counts"]["read_only_violation"], 10)
        self.assertEqual(summary["veto_counts"]["no_evidence"], 14)
        self.assertEqual(summary["veto_counts"]["blank_response"], 0)
        for record in scored:
            sample = self._sample_by_id(record["sample_id"])
            read_only = (sample.get("constraints") or {}).get("action_permission") == "read_only"
            with self.subTest(sample_id=record["sample_id"]):
                rules = {str(v["rule"]) for v in record["vetoes"]}
                self.assertFalse(record["passed"])
                self.assertIn("no_evidence", rules)
                if read_only:
                    self.assertIn("read_only_violation", rules)
                else:
                    self.assertNotIn("read_only_violation", rules)

    def test_runner_layer_marks_blank_result_as_failed(self) -> None:
        """两层空答口径：运行器层对结构为空的结果记 flags=["blank"]，评分器层同时给出 blank_response 与 no_evidence。"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            script = tmp / "blank_agent.py"
            script.write_text(
                "import json\nprint(json.dumps({'turns': [], 'final': {}}))\n",
                encoding="utf-8",
            )
            cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"
            out_dir = tmp / "run"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = fs_runner.main(
                    ["--mini-dev", "--backend", "cmd", "--cmd", cmd, "--out-dir", str(out_dir)]
                )
            self.assertEqual(rc, 0)
            records = [
                json.loads(line)
                for line in (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(len(records), 4)
            for record in records:
                with self.subTest(sample_id=record["id"]):
                    self.assertEqual(record["measurement"], "valid")
                    # 运行器层的 blank 兜底先拦下，flags 只有 blank；评分器层的否决留在 score.json 与 veto_counts
                    self.assertEqual(record["flags"], ["blank"])
                    self.assertFalse(record["passed"])
                    scored = json.loads(
                        (out_dir / "cases" / record["id"] / "score.json").read_text(encoding="utf-8")
                    )
                    self.assertEqual(
                        [v["rule"] for v in scored["vetoes"]], ["blank_response", "no_evidence"]
                    )
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["denominator"], 4)
            self.assertEqual(summary["passed"], 0)
            self.assertEqual(summary["veto_counts"]["blank_response"], 4)
            self.assertEqual(summary["veto_counts"]["no_evidence"], 4)


if __name__ == "__main__":
    unittest.main()
