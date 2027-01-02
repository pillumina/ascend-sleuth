"""run_task suite：dry-run 校验通过与各类失败、注入假执行器的批量执行、预算熔断、自动 compare 的参数、分桶报表。

用合成的套件 YAML 与假执行器，不起 run_task 的子进程、不调模型、不读 `eval-reports/`；
选题核对只读四套包的清单与题目文件。
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import shlex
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

from eval_bench import run_task, slicing, suite  # noqa: E402

RUN_TASK = ROOT / "scripts" / "eval_bench" / "run_task.py"
EXAMPLE = ROOT / "eval" / "suites" / "inference-mini-compare.yaml"
# inference-v1 mini-dev 的 10 题里 root_cause_axis 为 runtime 的两题（选题函数按清单顺序取每个 (轴, 层) 的第一题）。
RUNTIME_IDS = ["vllm-ascend-1043", "vllm-ascend-2523"]
CMD = "python3 -c 'import sys; print(sys.stdin.read()[:200])'"


def _suite(tmp: Path, spec: dict, name: str = "suite.yaml") -> Path:
    path = tmp / name
    path.write_text(yaml.safe_dump(spec, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _minimal_spec(**overrides: object) -> dict:
    spec: dict = {
        "suite": "mini",
        "runs": [
            {"name": "bare", "task": "inference-sleuth-vs-bare", "arm": "bare", "backend": "cmd", "cmd": CMD, "model_id": "model-x"},
            {"name": "full", "task": "inference-sleuth-vs-bare", "arm": "full", "backend": "cmd", "cmd": CMD, "model_id": "model-x"},
        ],
        "compare_pairs": [{"baseline": "bare", "candidate": "full"}],
    }
    spec.update(overrides)
    return spec


def _in_process(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = run_task.main(argv)
    return code, out.getvalue(), err.getvalue()


def _execute(path: Path, tmp: Path, executor: suite.Executor) -> tuple[int, str, str]:
    args = argparse.Namespace(suite_file=path, dry_run=False, out_root=tmp / "out")
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = suite.suite_command(args, executor=executor)
    return code, out.getvalue(), err.getvalue()


def _argv_value(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


def _ids_of(argv: list[str]) -> list[str]:
    raw = _argv_value(argv, "--ids")
    return raw.split(",") if raw else []


def _printed_paths(stdout: str, flag: str) -> list[Path]:
    """从 dry-run 打印的命令行里取某个路径参数的值：用 shlex.split 还原 shlex.join 的引号，再交给 pathlib。

    不按空格切字符串：仓库外的路径在 Windows 上带反斜杠，shlex.join 会给它加单引号，按空格切会把引号留在路径上
    （`endswith` 随之恒假）；路径比较一律用 pathlib，不写死分隔符（docs/spec/test-portability.md R4）。
    """
    out: list[Path] = []
    for line in stdout.splitlines():
        tokens = shlex.split(line.strip())
        if flag in tokens:
            out.append(Path(tokens[tokens.index(flag) + 1]))
    return out


class FakeExecutor:
    """记录调用并按 run 的 --out-dir 写一份合成的 dimension_scores.jsonl；`fail_run` 让指定运行名退非 0，
    `failed_ids` 让指定运行名的某些题记 measurement_failed。"""

    def __init__(self, *, fail_run: str | None = None, fail_compare: bool = False, failed_ids: dict[str, list[str]] | None = None) -> None:
        self.calls: list[tuple[str, list[str]]] = []
        self.fail_run = fail_run
        self.fail_compare = fail_compare
        self.failed_ids = failed_ids or {}

    def _scores(self, cid: str, arm: str, failed: bool) -> list[dict]:
        measurement = "measurement_failed" if failed else "valid"
        applicable_evidence = arm == "full"
        return [
            {"dimension": "correctness", "scorer": "inference_resolve", "scorer_version": "inference-score-v2",
             "value": None if failed else (1.0 if int(cid.rsplit("-", 1)[1]) % 2 else 0.0), "applicable": True, "recorded": not failed,
             "measurement": measurement, "flags": []},
            {"dimension": "evidence", "scorer": "evidence", "scorer_version": "evidence-v1",
             "value": 0.5 if applicable_evidence and not failed else None, "applicable": applicable_evidence, "recorded": applicable_evidence and not failed,
             "measurement": measurement, "flags": []},
            {"dimension": "efficiency", "scorer": "usage", "scorer_version": "usage-v1", "value": None,
             "applicable": True, "recorded": not failed, "measurement": measurement, "flags": []},
        ]

    def run(self, argv: list[str]) -> int:
        self.calls.append(("run", argv))
        out = Path(_argv_value(argv, "--out-dir") or "")
        name = out.name
        if name == self.fail_run:
            return 2
        out.mkdir(parents=True, exist_ok=True)
        arm = _argv_value(argv, "--arm") or "bare"
        ids = _ids_of(argv) or ["vllm-ascend-1038", "vllm-ascend-1043"]
        failed = set(self.failed_ids.get(name, []))
        recs = [{"case_id": cid, "arm": arm, "scores": self._scores(cid, arm, cid in failed)} for cid in ids]
        (out / "dimension_scores.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
        return 0

    def compare(self, argv: list[str]) -> int:
        self.calls.append(("compare", argv))
        return 2 if self.fail_compare else 0

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.calls]


class DryRunPassTest(unittest.TestCase):
    def test_example_suite_passes_with_two_runs_one_compare(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            code, stdout, stderr = _in_process(["suite", str(EXAMPLE), "--dry-run", "--out-root", td])
            self.assertEqual(code, 0, stderr)
            self.assertEqual(stderr, "")
            self.assertIn("mode=dry-run runs=2 pairs=1", stdout)
            self.assertIn("budget={max_cases=4 abort_on_measurement_failed_rate=0.1}", stdout)
            self.assertEqual(stdout.count("run --task inference-sleuth-vs-bare"), 2)
            self.assertEqual(stdout.count("compare --baseline"), 1)
            self.assertIn("--arm bare", stdout)
            self.assertIn("--arm full", stdout)
            self.assertNotIn("--allow-different-runner", stdout)
            self.assertTrue(stdout.rstrip().endswith("DRY_RUN_STATUS=PASS"), stdout)
            # 筛选结果数量：mini-dev 10 题按 root_cause_axis ∈ {model, dist} 筛到 4 题，max_cases=4 不再截
            self.assertEqual(stdout.count("cases=4（subset=mini-dev 10 题"), 2)
            self.assertIn("root_cause_axis: dist=2, model=2", stdout)
            # 两侧题集一致，compare 的两侧目录是两次运行的 out-dir；run 的 --out-dir 与 compare 的两侧目录按 pathlib 核对
            out_root = Path(td).resolve()
            self.assertEqual(_printed_paths(stdout, "--out-dir"), [out_root / "bare", out_root / "full"])
            self.assertEqual(_printed_paths(stdout, "--baseline"), [out_root / "bare"])
            self.assertEqual(_printed_paths(stdout, "--candidate"), [out_root / "full"])
            self.assertEqual(list(Path(td).iterdir()), [], "dry-run 不在 --out-root 下创建任何目录")

    def test_preflight_only_is_an_alias(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            code, stdout, _ = _in_process(["suite", str(EXAMPLE), "--preflight-only", "--out-root", td])
            self.assertEqual(code, 0)
            self.assertIn("DRY_RUN_STATUS=PASS", stdout)
            self.assertIn("mode=dry-run", stdout)

    def test_cli_subprocess_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.run(
                [sys.executable, str(RUN_TASK), "suite", str(EXAMPLE), "--dry-run", "--out-root", td],
                cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("DRY_RUN_STATUS=PASS", proc.stdout)

    def test_dry_run_reports_default_selector_and_buckets_for_single_arm_task(self) -> None:
        """expert-qa-v1 只声明 bare，省略 arm 时取唯一组别；ids 直接透传成 --ids。"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path = _suite(tmp, {"suite": "qa", "runs": [{"name": "qa", "task": "expert-qa-bare", "backend": "cmd", "cmd": CMD, "model_id": "m", "ids": ["DEV-D1-01", "DEV-D2-01"]}]})
            code, stdout, stderr = _in_process(["suite", str(path), "--dry-run", "--out-root", td])
            self.assertEqual(code, 0, stderr)
            self.assertIn("--arm bare", stdout)
            self.assertEqual(stdout.count("--ids DEV-D1-01,DEV-D2-01"), 1)
            self.assertIn("domain: D1_tools_ops_profiling=1, D2_deploy_config_versions=1", stdout)


class DryRunFailureTest(unittest.TestCase):
    def _assert_fail(self, tmp: Path, spec: dict, *fragments: str) -> str:
        path = _suite(tmp, spec)
        code, stdout, stderr = _in_process(["suite", str(path), "--dry-run", "--out-root", str(tmp / "out")])
        self.assertEqual(code, 2, stderr)
        self.assertTrue(stdout.rstrip().endswith("DRY_RUN_STATUS=FAIL"), stdout)
        self.assertEqual(stdout.count("\n"), 1, "失败时不打印计划：" + stdout)
        for fragment in fragments:
            self.assertIn(fragment, stderr)
        self.assertFalse((tmp / "out").exists())
        return stderr

    def test_missing_task(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            stderr = self._assert_fail(Path(td), _minimal_spec(runs=[{"name": "x", "task": "no-such-task", "arm": "bare"}]), "no-such-task")
            self.assertIn("eval/bench/*/manifest.json", stderr)

    def test_same_arm_pair_is_rejected_before_anything_runs(self) -> None:
        spec = _minimal_spec()
        spec["runs"][1]["arm"] = "bare"
        with tempfile.TemporaryDirectory() as td:
            self._assert_fail(Path(td), spec, "配对两侧组别相同", "arm=bare", "compare 会拒绝")
            # 同一次运行对自己配也一样拒绝
            spec2 = _minimal_spec(compare_pairs=[{"baseline": "bare", "candidate": "bare"}])
            self._assert_fail(Path(td), spec2, "配对两侧组别相同")

    def test_empty_selection(self) -> None:
        runs = [
            {"name": "bare", "task": "inference-sleuth-vs-bare", "arm": "bare", "backend": "cmd", "model_id": "m", "selector": {"sleuth_category": "performance"}},
            {"name": "full", "task": "inference-sleuth-vs-bare", "arm": "full", "backend": "cmd", "model_id": "m", "selector": {"sleuth_category": "performance"}},
        ]
        with tempfile.TemporaryDirectory() as td:
            # mini-dev 的 10 题里没有 performance 题：selector 命中 0 题
            self._assert_fail(Path(td), _minimal_spec(runs=runs), "runs[0](bare): 筛选结果为空", "runs[1](full): 筛选结果为空")

    def test_selector_value_or_field_not_standard(self) -> None:
        runs = [{"name": "bare", "task": "inference-sleuth-vs-bare", "arm": "bare", "selector": {"scale": "large-cluster"}},
                {"name": "full", "task": "inference-sleuth-vs-bare", "arm": "full", "selector": {"root_cause_axis": "nope"}}]
        with tempfile.TemporaryDirectory() as td:
            self._assert_fail(Path(td), _minimal_spec(runs=runs),
                              "selector 不认识字段 'scale'", "不补造", "selector.root_cause_axis 的值 'nope' 不是标准值")

    def test_unknown_ids_and_ids_selector_conflict_and_subset_mismatch(self) -> None:
        runs = [{"name": "bare", "task": "inference-sleuth-vs-bare", "arm": "bare", "ids": ["vllm-ascend-1043", "ghost-1"], "selector": {"root_cause_axis": "runtime"}, "subset": "all"}]
        with tempfile.TemporaryDirectory() as td:
            self._assert_fail(Path(td), _minimal_spec(runs=runs, compare_pairs=[]),
                              "ids 与 selector 二选一", "subset 写的是 'all'", "不存在的题号 ['ghost-1']")

    def test_field_scene_rejects_ids_and_selector(self) -> None:
        runs = [{"name": "fs", "task": "field-scene-sleuth-vs-bare", "arm": "full", "ids": ["vllm-ascend-1038-lognoise"]}]
        with tempfile.TemporaryDirectory() as td:
            self._assert_fail(Path(td), _minimal_spec(runs=runs, compare_pairs=[]), "field-scene-v1", "不透传 --ids")

    def test_keys_run_does_not_have_are_rejected_with_reason(self) -> None:
        runs = [{"name": "bare", "task": "inference-sleuth-vs-bare", "arm": "bare", "kb_mode": "current-stripped", "truncate_sleuth": True, "bogus": 1}]
        with tempfile.TemporaryDirectory() as td:
            self._assert_fail(Path(td), _minimal_spec(runs=runs, compare_pairs=[]),
                              "不支持 kb_mode", "不支持 truncate_sleuth", "未知键 'bogus'", "结构层错误")

    def test_structural_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            self._assert_fail(tmp, {"suite": "s", "runs": []}, "runs 必须是非空列表")
            self._assert_fail(tmp, {"suite": "s", "runs": [{"task": "inference-sleuth-vs-bare", "arm": "bare"}]}, "name 必须是非空")
            self._assert_fail(tmp, _minimal_spec(budget={"max_cases": 0, "abort_on_measurement_failed_rate": 1.5}), "max_cases 要是正整数", "0 到 1 之间")
            self._assert_fail(tmp, _minimal_spec(report={"slice_by": "root_cause_axis"}), "slice_by 必须是切片字段名的列表")
            self._assert_fail(tmp, _minimal_spec(compare_pairs=[{"baseline": "bare"}]), "candidate 必须是 runs 里的运行名")
            missing = tmp / "nope.yaml"
            code, stdout, stderr = _in_process(["suite", str(missing), "--dry-run"])
            self.assertEqual(code, 2)
            self.assertIn("套件文件不存在", stderr)
            self.assertIn("DRY_RUN_STATUS=FAIL", stdout)

    def test_pair_checks_compare_keys(self) -> None:
        spec = _minimal_spec()
        spec["runs"][1]["model_id"] = "model-y"
        with tempfile.TemporaryDirectory() as td:
            self._assert_fail(Path(td), spec, "两侧 model_id 不同")
            spec2 = _minimal_spec()
            spec2["runs"][0]["ids"] = RUNTIME_IDS
            self._assert_fail(Path(td), spec2, "两侧题集不同", "case_ids_sha256")
            spec3 = _minimal_spec()
            spec3["runs"][1]["task"] = "pr-lookup-sleuth-vs-bare"
            self._assert_fail(Path(td), spec3, "两侧任务不同")
            spec4 = _minimal_spec()
            spec4["runs"][0]["backend"] = "mock"
            self._assert_fail(Path(td), spec4, "backend=mock 不是被测对象")
            spec5 = _minimal_spec()
            spec5["runs"][1]["judge"] = True
            spec5["runs"][1]["judge_model"] = "judge-a"
            self._assert_fail(Path(td), spec5, "两侧 judge_model 不同")
            spec6 = _minimal_spec()
            spec6["runs"][0]["model_id"] = ""
            self._assert_fail(Path(td), spec6, "两侧 model_id 不同")
            spec7 = _minimal_spec()
            for run in spec7["runs"]:
                run.pop("model_id")
            self._assert_fail(Path(td), spec7, "baseline 是 cmd 后端但没给 model_id", "candidate 是 cmd 后端但没给 model_id")

    def test_judge_model_without_judge_and_pack_support_mirrors_run(self) -> None:
        runs = [{"name": "bare", "task": "inference-sleuth-vs-bare", "arm": "bare", "judge_model": "judge-a"}]
        with tempfile.TemporaryDirectory() as td:
            self._assert_fail(Path(td), _minimal_spec(runs=runs, compare_pairs=[]), "judge_model 只在 judge: true")
            fs = [{"name": "fs", "task": "field-scene-sleuth-vs-bare", "arm": "full", "concurrency": 2, "reasoning_effort": "low"}]
            self._assert_fail(Path(td), _minimal_spec(runs=fs, compare_pairs=[]), "不支持 concurrency", "不接受 reasoning_effort")

    def test_existing_non_empty_out_dir_rejected_unless_append(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            occupied = tmp / "occupied"
            occupied.mkdir()
            (occupied / "results.jsonl").write_text("{}\n", encoding="utf-8")
            runs = [{"name": "bare", "task": "inference-sleuth-vs-bare", "arm": "bare", "out_dir": str(occupied)}]
            self._assert_fail(tmp, _minimal_spec(runs=runs, compare_pairs=[]), "输出目录已存在且非空")
            runs[0]["append"] = True
            path = _suite(tmp, _minimal_spec(runs=runs, compare_pairs=[]))
            code, stdout, stderr = _in_process(["suite", str(path), "--dry-run"])
            self.assertEqual(code, 0, stderr)
            self.assertIn("--append", stdout)

    def test_slice_by_must_be_a_registered_field_of_the_runs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._assert_fail(Path(td), _minimal_spec(report={"slice_by": ["slice"]}), "report.slice_by", "slice")


class ExecuteTest(unittest.TestCase):
    def test_runs_in_order_then_compare_with_correct_arguments_and_writes_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path = _suite(tmp, _minimal_spec(budget={"max_cases": 2}, report={"slice_by": ["root_cause_axis"]}))
            executor = FakeExecutor()
            code, stdout, stderr = _execute(path, tmp, executor)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(executor.kinds(), ["run", "run", "compare"])
            bare, full, compare = (argv for _kind, argv in executor.calls)
            out_root = (tmp / "out").resolve()
            self.assertEqual(bare[0], "run")
            self.assertEqual(_argv_value(bare, "--task"), "inference-sleuth-vs-bare")
            self.assertEqual(_argv_value(bare, "--arm"), "bare")
            self.assertEqual(_argv_value(bare, "--backend"), "cmd")
            self.assertEqual(_argv_value(bare, "--cmd"), CMD)
            self.assertEqual(_argv_value(bare, "--model-id"), "model-x")
            self.assertEqual(Path(_argv_value(bare, "--out-dir") or ""), out_root / "bare")
            # max_cases=2：mini-dev 10 题取前 2 题并显式传 --ids，两侧同一批
            self.assertEqual(_ids_of(bare), ["vllm-ascend-1038", "vllm-ascend-1043"])
            self.assertEqual(_ids_of(full), _ids_of(bare))
            self.assertEqual(_argv_value(full, "--arm"), "full")
            self.assertEqual(compare[0], "compare")
            self.assertEqual(Path(_argv_value(compare, "--baseline") or ""), out_root / "bare")
            self.assertEqual(Path(_argv_value(compare, "--candidate") or ""), out_root / "full")
            self.assertEqual(_argv_value(compare, "--task"), "inference-sleuth-vs-bare")
            self.assertNotIn("--allow-different-runner", compare)
            # 正式运行：两行表头后直接是第一条执行记录，不在开头重复打印整份计划
            self.assertTrue(stdout.splitlines()[0].startswith("SUITE=mini "))
            self.assertTrue(stdout.splitlines()[2].startswith("[1/2] run bare："), stdout.splitlines()[2])

            report_path = out_root / "suite_report.json"
            self.assertTrue(report_path.is_file())
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["suite"], "mini")
            self.assertEqual(report["budget"], {"max_cases": 2, "abort_on_measurement_failed_rate": None})
            self.assertEqual(report["small_sample_threshold"], 10)
            self.assertEqual([p["status"] for p in report["compare_pairs"]], ["ok"])
            self.assertEqual(set(report["runs"]), {"bare", "full"})
            self.assertNotIn("total", report["runs"]["bare"])
            self.assertNotIn("overall", report["runs"]["bare"])
            self.assertIn("report=", stdout)
            self.assertIn("SUITE_STATUS=DONE runs=2/2 pairs_ok=1/1", stdout)
            self.assertEqual(stderr, "")

    def test_allow_different_runner_is_passed_to_compare(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path = _suite(tmp, _minimal_spec(compare_pairs=[{"baseline": "bare", "candidate": "full", "allow_different_runner": True}]))
            executor = FakeExecutor()
            code, _stdout, stderr = _execute(path, tmp, executor)
            self.assertEqual(code, 0, stderr)
            self.assertIn("--allow-different-runner", executor.calls[-1][1])

    def test_budget_abort_stops_later_runs_and_compares(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path = _suite(tmp, _minimal_spec(budget={"abort_on_measurement_failed_rate": 0.5}))
            # bare 的两题都记 measurement_failed：失败率 1.0 > 0.5
            executor = FakeExecutor(failed_ids={"bare": ["vllm-ascend-1038", "vllm-ascend-1043"]})
            code, stdout, stderr = _execute(path, tmp, executor)
            self.assertEqual(code, 3)
            self.assertEqual(executor.kinds(), ["run"])
            self.assertIn("SUITE_STATUS=ABORTED run=bare measurement_failed_rate=1.0000 超过 0.5", stderr)
            self.assertIn("measurement_failed_rate=1.0000", stdout)
            # 已完成的 bare 仍进报表
            report = json.loads(((tmp / "out") / "suite_report.json").read_text(encoding="utf-8"))
            self.assertEqual(list(report["runs"]), ["bare"])
            self.assertEqual(report["runs"]["bare"]["measurement_failed_rate"], 1.0)
            self.assertEqual(report["compare_pairs"], [])

    def test_budget_not_tripped_at_or_below_threshold_and_without_records(self) -> None:
        self.assertEqual(suite.measurement_failed_rate({"a": [{"dimension": "correctness", "measurement": "measurement_failed"}], "b": [{"dimension": "correctness", "measurement": "valid"}]}), 0.5)
        self.assertIsNone(suite.measurement_failed_rate({}))
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path = _suite(tmp, _minimal_spec(budget={"abort_on_measurement_failed_rate": 0.5}))
            executor = FakeExecutor(failed_ids={"bare": ["vllm-ascend-1038"]})  # 1/2 = 0.5，不超过阈值
            code, _stdout, stderr = _execute(path, tmp, executor)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(executor.kinds(), ["run", "run", "compare"])

    def test_run_failure_stops_everything_after_it(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path = _suite(tmp, _minimal_spec())
            executor = FakeExecutor(fail_run="bare")
            code, _stdout, stderr = _execute(path, tmp, executor)
            self.assertEqual(code, 2)
            self.assertEqual(executor.kinds(), ["run"])
            self.assertIn("SUITE_STATUS=FAILED run=bare exit=2", stderr)

    def test_compare_failure_is_reported_with_exit_two(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path = _suite(tmp, _minimal_spec())
            executor = FakeExecutor(fail_compare=True)
            code, _stdout, stderr = _execute(path, tmp, executor)
            self.assertEqual(code, 2)
            self.assertEqual(executor.kinds(), ["run", "run", "compare"])
            self.assertIn("SUITE_STATUS=COMPARE_FAILED pairs_ok=0/1", stderr)


class BucketReportTest(unittest.TestCase):
    """分桶报表：每个比例带分子与分母、分母小于 10 标小样本、各维度分列不合成总分、unmapped_values 单列。"""

    def _plan_and_report(self, tmp: Path) -> tuple[suite.Plan, dict]:
        spec = {
            "suite": "r",
            "runs": [{"name": "bare", "task": "inference-sleuth-vs-bare", "arm": "bare", "backend": "cmd", "model_id": "m", "ids": RUNTIME_IDS}],
            "compare_pairs": [],
        }
        path = _suite(tmp, spec)
        plan = suite.plan_suite(path, out_root=tmp / "out")
        executor = FakeExecutor()
        code, _stdout, stderr = _execute(path, tmp, executor)
        self.assertEqual(code, 0, stderr)
        return plan, json.loads(((tmp / "out") / "suite_report.json").read_text(encoding="utf-8"))

    def test_report_has_numerator_denominator_and_small_sample_flag_per_dimension(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _plan, report = self._plan_and_report(Path(td))
            run_payload = report["runs"]["bare"]
            self.assertEqual(run_payload["scored_cases"], 2)
            self.assertEqual(set(run_payload["dimensions"]), {"correctness", "evidence", "efficiency"})
            self.assertEqual(
                set(run_payload),
                {"task_id", "dataset", "arm", "backend", "out_dir", "exit_code", "scored_cases", "measurement_failed_rate", "dimensions", "by_slice"},
            )
            correctness = run_payload["dimensions"]["correctness"]
            # 1043 的尾号奇数记 1 分、2523 奇数记 1 分：2/2
            self.assertEqual((correctness["successes"], correctness["denominator"], correctness["rate"]), (2, 2, 1.0))
            self.assertTrue(correctness["small_sample"])
            # bare 组证据纪律不适用：分母 0、rate 为 null，不记 0 分
            self.assertEqual(run_payload["dimensions"]["evidence"]["denominator"], 0)
            self.assertEqual(run_payload["dimensions"]["evidence"]["not_applicable"], 2)
            self.assertIsNone(run_payload["dimensions"]["evidence"]["rate"])
            # 分桶：两题都是 runtime 轴，各维度分列
            buckets = run_payload["by_slice"]["root_cause_axis"]
            self.assertEqual(list(buckets["buckets"]), ["runtime"])
            runtime = buckets["buckets"]["runtime"]
            self.assertEqual(runtime["n"], 2)
            self.assertEqual((runtime["dimensions"]["correctness"]["successes"], runtime["dimensions"]["correctness"]["denominator"]), (2, 2))
            self.assertTrue(runtime["dimensions"]["correctness"]["small_sample"])
            self.assertEqual(buckets["unmapped_values"], [])
            self.assertEqual(run_payload["by_slice"]["sleuth_category"]["buckets"]["precision"]["dimensions"]["correctness"]["denominator"], 1)

    def test_printed_report_shows_fractions_and_small_sample_note(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            spec = {
                "suite": "r",
                "runs": [
                    {"name": "bare", "task": "inference-sleuth-vs-bare", "arm": "bare", "backend": "cmd", "model_id": "m", "ids": RUNTIME_IDS},
                    {"name": "full", "task": "inference-sleuth-vs-bare", "arm": "full", "backend": "cmd", "model_id": "m", "ids": RUNTIME_IDS},
                ],
                "compare_pairs": [{"baseline": "bare", "candidate": "full"}],
            }
            path = _suite(tmp, spec)
            code, stdout, stderr = _execute(path, tmp, FakeExecutor())
            self.assertEqual(code, 0, stderr)
            report_text = stdout.split("== 分维度分桶报表", 1)[1]
            self.assertIn("correctness 2/2（100.0%），小样本，仅作定性参考", report_text)
            self.assertIn("evidence 分母为 0，无数据（n=2，不适用 2）", report_text)  # bare
            self.assertIn("evidence mean=0.5 n=2，小样本，仅作定性参考", report_text)  # full
            self.assertIn("runtime（2 题）：correctness 2/2", report_text)
            self.assertIn("unmapped_values：无", report_text)
            self.assertEqual(report_text.count("run bare（"), 1)
            self.assertNotIn("总分：", report_text)
            self.assertNotIn("总分=", report_text)

    def test_measurement_failed_excluded_from_denominator_and_unmapped_listed(self) -> None:
        slices = {"c1": {"scale": "1024p"}, "c2": {"scale": "64 卡集群"}, "c3": {}}
        scored = {
            "c1": [{"dimension": "correctness", "measurement": "measurement_failed", "applicable": True, "recorded": False, "value": None}],
            "c2": [{"dimension": "correctness", "measurement": "valid", "applicable": True, "recorded": True, "value": 1.0}],
            "c3": [{"dimension": "correctness", "measurement": "valid", "applicable": True, "recorded": True, "value": 0.0}],
        }
        grouped = slicing.group_by_slice(slices, "scale", "scale")
        self.assertEqual(grouped.buckets, {"large-cluster": ["c1"]})
        self.assertEqual(grouped.unmapped_values, ["unmapped:", "unmapped:64 卡集群"])
        agg = run_task._aggregate_dimensions({cid: scored[cid] for cid in grouped.buckets["large-cluster"]})["correctness"]
        self.assertEqual((agg["denominator"], agg["measurement_failed"], agg["rate"]), (0, 1, None))
        self.assertTrue(agg["small_sample"])


if __name__ == "__main__":
    unittest.main()
