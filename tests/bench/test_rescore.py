"""run_task rescore：四套包布局全路径、沙箱缺失告警、源目录防覆盖、与 compare 的衔接、只有三个维度变化。

合成源运行目录按四套包运行器真实落盘的布局构造（与 `run_task._postprocess_run` 读回的文件一一对应），
不读 `eval/` 下的封存题，也不调任何模型。
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import re
import shutil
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

from eval_bench import rescore, run_task, runner, tasks  # noqa: E402

RUN_TASK = ROOT / "scripts" / "eval_bench" / "run_task.py"
PACK_DIRS = {
    "inference-v1": ROOT / "eval" / "bench" / "inference-v1",
    "pr-lookup-v1": ROOT / "eval" / "bench" / "pr-lookup-v1",
    "expert-qa-v1": ROOT / "eval" / "bench" / "expert-qa-v1",
    "field-scene-v1": ROOT / "eval" / "bench" / "field-scene-v1",
}
CORRECTNESS_SCORER = {
    "inference-v1": "inference_resolve",
    "pr-lookup-v1": "pr_lookup_strict",
    "expert-qa-v1": "qa_rubric",
    "field-scene-v1": "field_scene",
}
SUMMARY_NAME = {"pr-lookup-v1": "score_summary.json"}
DEFAULT_ARM = {"expert-qa-v1": "bare"}
RECOMPUTED_DIMS = {"evidence", "compliance", "efficiency"}
RECOMPUTED_SCORERS = {"evidence", "compliance", "usage"}
CASE_IDS = ("c1", "c2", "c3")
OLD_COMMIT = "c" * 40
USAGE = {
    "turns": 3,
    "tokens_in_uncached": 100,
    "cache_read": 0,
    "cache_write": 0,
    "tokens_out": 50,
    "tool_calls": 2,
    "bytes_read": 1000,
    "elapsed_s": 12.5,
    "source": "dsh-session",
    "applicable": {name: True for name in runner.USAGE_FIELDS},
    "reason": None,
}


def _task(dataset: str) -> dict:
    return tasks.load_tasks(PACK_DIRS[dataset])[0]


def _meta(dataset: str, *, arm: str | None = None, **overrides: object) -> dict:
    task = _task(dataset)
    arm = arm or DEFAULT_ARM.get(dataset, "full")
    meta: dict = {
        "runner_version": "eval-bench-runner-B",
        "created_at": "2027-01-01T00:00:00+00:00",
        "score_version": task["scorers"][0]["version"],
        "dataset": dataset,
        "task_id": task["id"],
        "arm": arm,
        "env_arm": copy.deepcopy(task["env"][arm]),
        "scorers": tasks.scorer_summaries(task),
        "task_fingerprint": tasks.task_fingerprint(task),
        "case_ids_sha256": tasks.case_ids_sha256(CASE_IDS),
        "model_id": "model-x",
        "contestant_backend": "cmd",
        "contestant_backend_model": "model-x",
        "temperature": None,
        "seed": None,
        "judge_models": [],
        "sleuth_commit": OLD_COMMIT,
        "kb_source_commit": OLD_COMMIT,
        "runner_commit": OLD_COMMIT,
        "kb_digest": "d" * 64,
        "strip_set_sha256": "s" * 64,
        "sandbox": "asof-sleuth:current-stripped" if arm != "bare" else "none",
        "cmd_sha256": "e" * 64,
        "network_policy": "kernel-isolated",
        "reasoning_effort": None,
        "max_tokens": None,
    }
    meta.update(overrides)
    return meta


def _trace_doc() -> dict:
    """一份能同时让证据纪律与流程合规评分器打满分的过程记录：一条引文 + 一组合规事件。"""
    return {
        "session_id": "s1",
        "severity": "benign",
        "fix_emitted": True,
        "cases_used": [{"id": "CASE-1", "compat_state": "match", "used_fields": ["diagnosis", "fix"]}],
        "active_case": "CASE-1",
        "trace": [
            {
                "role": "user",
                "step": 1,
                "content": "训练挂起，日志如下",
                "evidence": {
                    "files": ["logs/worker.log"],
                    "missing": [],
                    "quotes": [{"file": "logs/worker.log", "line": 2, "quote": "ERROR boom"}],
                },
            },
            {
                "role": "agent",
                "step": 2,
                "action": "triage",
                "workload_type": "training",
                "workload_type_source": "evidence",
                "branch": "interrupt",
                "category": "interrupt",
                "routed": ["training/mindspeed-llm/", "common/"],
                "output": "按训练中断路由",
                "reason": "材料里有训练脚本与 loss 曲线",
            },
            {
                "role": "agent",
                "step": 4,
                "action": "hit",
                "case": "CASE-1",
                "compat_state": "match",
                "output": "命中 CASE-1",
                "reason": "check 与现场一致",
            },
        ],
    }


ANSWER = "根因是训练挂起，见 `logs/worker.log:2`：`ERROR boom`。"


def _write_sandbox(sandbox_root: Path, *, with_trace: bool) -> None:
    (sandbox_root / "logs").mkdir(parents=True, exist_ok=True)
    (sandbox_root / "logs" / "worker.log").write_text("first line\nERROR boom\nthird line\n", encoding="utf-8")
    if with_trace:
        (sandbox_root / "trace.yaml").write_text(yaml.safe_dump(_trace_doc(), allow_unicode=True), encoding="utf-8")


def _stale_score(dim: str, scorer: str, version: str, **fields: object) -> dict:
    """源目录里上一轮评分器留下的记录：值与标记都是现评分器不会再产出的形态。"""
    record = {
        "dimension": dim,
        "scorer": scorer,
        "scorer_version": version,
        "value": None,
        "applicable": True,
        "recorded": True,
        "measurement": "valid",
        "flags": [],
        "detail": {"stale": True},
    }
    record.update(fields)
    return record


def _stale_scores(dataset: str, cid: str, native: dict, *, arm: str, env_arm: dict) -> list[dict]:
    """按任务声明顺序合成源目录的逐题 scores：正确性记录由真实评分器产（承接时要逐字节不变），其余是陈旧值。"""
    task = _task(dataset)
    out: list[dict] = []
    for decl in task["scorers"]:
        name = decl["name"]
        if name == CORRECTNESS_SCORER[dataset]:
            scores = run_task._call_case_scorers(
                [decl],
                case_id=cid,
                answer="",
                trace_path=None,
                truth={},
                sandbox_root=None,
                arm=arm,
                run_meta={"env_arm": env_arm},
                native=native,
                backend_kind="cmd",
            )
            out.append(scores[0])
        elif name == "evidence":
            out.append(_stale_score("evidence", "evidence", "evidence-v1", value=0.1234, flags=["stale_evidence_flag"]))
        elif name == "compliance":
            out.append(_stale_score("compliance", "compliance", "compliance-v1", value=0.5678))
        else:
            out.append(_stale_score("efficiency", "usage", "usage-v1", recorded=False))
    return out


def _write_usage(run_dir: Path) -> None:
    runner.write_usage(run_dir, {cid: USAGE for cid in CASE_IDS})


def _write_source(dataset: str, run_dir: Path, *, arm: str | None = None, **meta_overrides: object) -> dict:
    """按包运行器的真实布局写一份「已跑完并评分」的源运行目录；返回 run_meta。"""
    meta = _meta(dataset, arm=arm, **meta_overrides)
    arm = meta["arm"]
    env_arm = meta["env_arm"]
    run_dir.mkdir(parents=True)
    (run_dir / "run_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    meta_sha = runner.meta_sha256(meta)
    scored: dict[str, list[dict]] = {}
    usage = dict(USAGE)

    if dataset == "inference-v1":
        outcomes: dict[str, dict] = {}
        for idx, cid in enumerate(CASE_IDS):
            resolved = idx != 1
            outcome = {
                "resolved": resolved,
                "rc_full": resolved,
                "harmful": False,
                "patched": True,
                "points": 10.0 if resolved else 0.0,
                "refusal": False,
                "judge_error": False,
                "measurement": "valid",
                "flags": [],
                "arm": arm,
                "env": copy.deepcopy(env_arm),
            }
            outcomes[cid] = outcome
            scored[cid] = _stale_scores(dataset, cid, dict(outcome, usage=usage), arm=arm, env_arm=env_arm)
            _write_sandbox(run_dir / "cases" / cid, with_trace=True)
            (run_dir / "cases" / cid / "answer.md").write_text(ANSWER, encoding="utf-8")
        (run_dir / "outcomes.json").write_text(
            json.dumps({"score_version": "inference-score-v2", "run_meta": meta, "outcomes": outcomes}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        native_flags = {"c1": [], "c2": ["network_attempted"], "c3": []}
        recs = []
        for cid in CASE_IDS:
            stale_flags = [f for s in scored[cid] for f in s["flags"]]
            recs.append({
                "id": cid,
                "outcome": outcomes[cid],
                "usage": usage,
                "measurement": "valid",
                "error": None,
                "exit_code": 0,
                "elapsed_s": 1.0,
                "trace_path": str(run_dir / "cases" / cid / "trace.yaml"),
                "arm": arm,
                "env": copy.deepcopy(env_arm),
                "scores": scored[cid],
                "flags": native_flags[cid] + stale_flags,
                "run_meta_sha256": meta_sha,
            })
        run_task._write_jsonl(run_dir / "results.jsonl", recs)
        (run_dir / "summary.json").write_text(json.dumps({"overall": {"n": len(CASE_IDS)}}), encoding="utf-8")
    elif dataset == "pr-lookup-v1":
        per_case = []
        raw_recs = []
        for idx, cid in enumerate(CASE_IDS):
            strict = idx != 1
            native = {"case_id": cid, "strict_resolved": strict, "measurement": "valid", "flags": []}
            scored[cid] = _stale_scores(dataset, cid, dict(native, usage=usage), arm=arm, env_arm=env_arm)
            _write_sandbox(run_dir / "repos" / cid, with_trace=False)
            (run_dir / "traces").mkdir(exist_ok=True)
            (run_dir / "traces" / f"{cid}.yaml").write_text(yaml.safe_dump(_trace_doc(), allow_unicode=True), encoding="utf-8")
            per_case.append({**native, "arm": arm, "env": copy.deepcopy(env_arm), "scores": scored[cid]})
            stale_flags = [f for s in scored[cid] for f in s["flags"]]
            raw_recs.append({
                "case_id": cid,
                "raw_answer": ANSWER,
                "usage": usage,
                "measurement": "valid",
                "arm": arm,
                "env": copy.deepcopy(env_arm),
                "scores": scored[cid],
                "flags": list(stale_flags),
                "run_meta_sha256": meta_sha,
            })
        run_task._write_jsonl(run_dir / "raw_runs.jsonl", raw_recs)
        preds = [
            {
                "case_id": cid,
                "predicted_status": "NO_EXISTING_FIX",
                "predicted_fixes": [],
                "predicted_tag_verdicts": {},
                "predicted_arm_verdicts": {},
                "arm": arm,
                "env": copy.deepcopy(env_arm),
                "scores": scored[cid],
            }
            for cid in CASE_IDS
        ]
        run_task._write_jsonl(run_dir / "predictions.jsonl", preds)
        (run_dir / "score_summary.json").write_text(
            json.dumps({"overall": {"n": len(CASE_IDS)}, "per_case": per_case}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    elif dataset == "expert-qa-v1":
        recs = []
        for idx, cid in enumerate(CASE_IDS):
            grade = {"score": 9.0 if idx != 1 else 4.0}
            scored[cid] = _stale_scores(dataset, cid, dict(grade, usage=usage), arm=arm, env_arm=env_arm)
            (run_dir / "traces").mkdir(exist_ok=True)
            (run_dir / "traces" / f"{cid}.yaml").write_text(yaml.safe_dump(_trace_doc(), allow_unicode=True), encoding="utf-8")
            recs.append({
                "id": cid,
                "answer": ANSWER,
                "grade": grade,
                "usage": usage,
                "measurement": "valid",
                "arm": arm,
                "env": copy.deepcopy(env_arm),
                "scores": scored[cid],
                "flags": [f for s in scored[cid] for f in s["flags"]],
                "run_meta_sha256": meta_sha,
            })
        run_task._write_jsonl(run_dir / "results.jsonl", recs)
        (run_dir / "summary.json").write_text(json.dumps({"overall": {"n": len(CASE_IDS)}}), encoding="utf-8")
    else:
        for idx, cid in enumerate(CASE_IDS):
            passed = idx != 1
            scored_case = {"passed": passed, "vetoes": [] if passed else [{"rule": "invalid_citation"}], "submetrics": {"k": 1}}
            scored[cid] = _stale_scores(dataset, cid, dict(scored_case, usage=usage), arm=arm, env_arm=env_arm)
            case_dir = run_dir / "cases" / cid
            _write_sandbox(case_dir, with_trace=True)
            (case_dir / "result.json").write_text(json.dumps({"answer": ANSWER}), encoding="utf-8")
            scored_case.update({
                "usage": usage,
                "measurement": "valid",
                "arm": arm,
                "env": copy.deepcopy(env_arm),
                "scores": scored[cid],
                "flags": [f for s in scored[cid] for f in s["flags"]],
                "run_meta_sha256": meta_sha,
            })
            (case_dir / "score.json").write_text(json.dumps(scored_case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (run_dir / "summary.json").write_text(json.dumps({"n": len(CASE_IDS)}), encoding="utf-8")
        (run_dir / "results.json").write_text("{}", encoding="utf-8")

    run_task._write_dimension_scores(run_dir, scored, arm=arm, env_arm=env_arm, backend_kind="cmd")
    dimensions = run_task._aggregate_dimensions(scored)
    summary_path = run_dir / SUMMARY_NAME.get(dataset, "summary.json")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["dimensions"] = dimensions
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_usage(run_dir)
    # 源目录里旧的 compare 输出：重评不该把它带进新目录。
    (run_dir / "compare-old-old.json").write_text("{}\n", encoding="utf-8")
    return meta


def _snapshot(run_dir: Path) -> dict[str, str]:
    return {
        str(p.relative_to(run_dir)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(run_dir.rglob("*"))
        if p.is_file()
    }


def _run_cli(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RUN_TASK), *argv],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _run_in_process(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = run_task.main(argv)
    return code, out.getvalue(), err.getvalue()


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _dim_scores(run_dir: Path) -> dict[str, dict]:
    return {rec["case_id"]: rec for rec in _read_jsonl(run_dir / "dimension_scores.jsonl")}


def _summary(run_dir: Path, dataset: str) -> dict:
    return json.loads((run_dir / SUMMARY_NAME.get(dataset, "summary.json")).read_text(encoding="utf-8"))


def _by_scorer(scores: list[dict]) -> dict[str, dict]:
    return {s["scorer"]: s for s in scores}


def _rescore_argv(source: Path, out: Path) -> list[str]:
    return ["rescore", str(source), "--out-dir", str(out)]


class FourPackLayoutTest(unittest.TestCase):
    """四套包布局各走一遍全路径：退出码、新目录文件、溯源字段、承接与重算的边界。"""

    def test_rescore_four_pack_layouts_full_path(self) -> None:
        for dataset in PACK_DIRS:
            with self.subTest(dataset=dataset), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                source, out = tmp / "source", tmp / "rescored"
                source_meta = _write_source(dataset, source)
                before = _snapshot(source)
                proc = _run_cli(_rescore_argv(source, out))
                self.assertEqual(proc.returncode, 0, msg=f"{dataset}: {proc.stdout}\n{proc.stderr}")
                self.assertIn("RESCORE_STATUS=DONE", proc.stdout)
                self.assertEqual(_snapshot(source), before, f"{dataset}: 源目录被改动")

                # 新目录：源目录的文件都在（旧 compare 输出除外），评分产物已重写
                self.assertFalse((out / "compare-old-old.json").exists(), dataset)
                for rel in before:
                    if rel == "compare-old-old.json":
                        continue
                    self.assertTrue((out / rel).is_file(), f"{dataset}: 新目录缺 {rel}")
                self.assertTrue((out / "dimension_scores.jsonl").is_file(), dataset)

                meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
                task = _task(dataset)
                self.assertEqual(meta["rescored_from"], str(source.resolve()))
                self.assertEqual(meta["original_run_meta_sha256"], runner.meta_sha256(source_meta))
                self.assertRegex(meta["rescored_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
                self.assertEqual(meta["scorers"], tasks.scorer_summaries(task))
                self.assertEqual(meta["task_fingerprint"], tasks.task_fingerprint(task))
                self.assertEqual(meta["runner_commit"], runner.git_head(ROOT))
                for key in ("kb_digest", "strip_set_sha256", "case_ids_sha256", "model_id", "judge_models", "arm", "env_arm", "sleuth_commit"):
                    self.assertEqual(meta[key], source_meta[key], f"{dataset}: {key}")
                expected_recomputed = ["efficiency"] if dataset == "expert-qa-v1" else ["compliance", "efficiency", "evidence"]
                self.assertEqual(meta["recomputed_dimensions"], expected_recomputed)
                self.assertEqual(meta["preserved_dimensions"], ["correctness"])
                sandbox = meta["sandbox_present"]
                self.assertTrue(sandbox["all_present"], dataset)
                self.assertEqual(sandbox["summary"]["missing"], 0)
                self.assertEqual(sandbox["summary"]["not_applicable"], 3 if dataset == "expert-qa-v1" else 0)
                self.assertEqual(sandbox["summary"]["present"], 0 if dataset == "expert-qa-v1" else 3)
                self.assertEqual(set(sandbox["per_case"]), set(CASE_IDS))
                for cid in CASE_IDS:
                    self.assertEqual(sandbox["per_case"][cid], None if dataset == "expert-qa-v1" else True, cid)

                # 逐题：正确性记录逐字节承接，三个重算维度换成当前评分器的产出
                old_dims, new_dims = _dim_scores(source), _dim_scores(out)
                self.assertEqual(set(new_dims), set(CASE_IDS))
                for cid in CASE_IDS:
                    old_by, new_by = _by_scorer(old_dims[cid]["scores"]), _by_scorer(new_dims[cid]["scores"])
                    correctness = CORRECTNESS_SCORER[dataset]
                    self.assertEqual(json.dumps(new_by[correctness]), json.dumps(old_by[correctness]), f"{dataset}/{cid}")
                    self.assertEqual(new_dims[cid]["arm"], old_dims[cid]["arm"])
                    self.assertEqual(new_dims[cid]["env"], old_dims[cid]["env"])
                    self.assertEqual(new_dims[cid]["backend_kind"], "cmd")
                    self.assertNotIn("stale_evidence_flag", json.dumps(new_dims[cid]))
                    recomputed = [n for n in ("evidence", "compliance", "usage") if n in new_by]
                    self.assertEqual(sorted(new_by), sorted(old_by))
                    for name in recomputed:
                        self.assertNotIn("stale", json.dumps(new_by[name]["detail"]), f"{dataset}/{cid}/{name}")
                    if "evidence" in new_by:
                        self.assertEqual(new_by["evidence"]["value"], 1.0 if dataset != "field-scene-v1" else None, cid)
                    if dataset == "field-scene-v1":
                        # 与 run_task._postprocess_run 一致：该包不给过程记录，证据纪律与流程合规记未记录
                        self.assertEqual(new_by["evidence"]["detail"]["reason"], "trace_missing")
                        self.assertFalse(new_by["evidence"]["recorded"])
                    self.assertTrue(new_by["usage"]["recorded"], cid)


class SandboxPresenceTest(unittest.TestCase):
    """沙箱原件存在与缺失：缺失时继续重评、逐题记假，并在 stderr 与汇总文件告警。"""

    def test_pr_lookup_missing_repo_dir_warns_and_continues(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            source, out = tmp / "source", tmp / "out"
            _write_source("pr-lookup-v1", source)
            shutil.rmtree(source / "repos" / "c2")
            code, stdout, stderr = _run_in_process(_rescore_argv(source, out))
            self.assertEqual(code, 0, stderr)
            self.assertIn("RESCORE_STATUS=DONE", stdout)
            self.assertIn("sandbox_missing=1", stdout)
            self.assertIn("题目 c2 的沙箱原件目录", stderr)
            self.assertIn("无法核验的引用", stderr)
            self.assertIn("不代表证据纪律变化", stderr)
            self.assertIn("共 1 题沙箱原件缺失（c2）", stderr)
            self.assertNotIn("题目 c1", stderr)
            meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["sandbox_present"]["per_case"], {"c1": True, "c2": False, "c3": True})
            self.assertFalse(meta["sandbox_present"]["all_present"])
            self.assertEqual(meta["sandbox_present"]["summary"], {"present": 2, "missing": 1, "not_applicable": 0})
            summary = _summary(out, "pr-lookup-v1")
            self.assertEqual(summary["rescore"]["sandbox_missing_cases"], ["c2"])
            self.assertEqual(len(summary["rescore"]["warnings"]), 1)
            self.assertIn("c2", summary["rescore"]["warnings"][0])
            self.assertEqual(summary["rescore"]["rescored_from"], str(source.resolve()))
            # 缺原件的题照常重评：过程记录仍在，证据纪律走到「沙箱根缺失」记未记录，不影响其他题
            dims = _dim_scores(out)
            self.assertEqual(dims["c2"]["scores"][_idx(dims["c2"], "evidence")]["detail"]["reason"], "sandbox_root_missing")
            self.assertFalse(dims["c2"]["scores"][_idx(dims["c2"], "evidence")]["recorded"])
            self.assertEqual(dims["c1"]["scores"][_idx(dims["c1"], "evidence")]["value"], 1.0)

    def test_inference_missing_case_dir_warns(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            source, out = tmp / "source", tmp / "out"
            _write_source("inference-v1", source)
            shutil.rmtree(source / "cases" / "c3")
            code, _stdout, stderr = _run_in_process(_rescore_argv(source, out))
            self.assertEqual(code, 0, stderr)
            self.assertIn("题目 c3 的沙箱原件目录", stderr)
            meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["sandbox_present"]["per_case"], {"c1": True, "c2": True, "c3": False})
            summary = _summary(out, "inference-v1")
            self.assertEqual(summary["rescore"]["sandbox_missing_cases"], ["c3"])
            evidence = _dim_scores(out)["c3"]["scores"][_idx(_dim_scores(out)["c3"], "evidence")]
            self.assertFalse(evidence["recorded"])

    def test_expert_qa_has_no_sandbox_and_no_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            source, out = tmp / "source", tmp / "out"
            _write_source("expert-qa-v1", source)
            code, _stdout, stderr = _run_in_process(_rescore_argv(source, out))
            self.assertEqual(code, 0, stderr)
            self.assertNotIn("沙箱原件", stderr)
            meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
            self.assertTrue(meta["sandbox_present"]["all_present"])
            self.assertEqual(meta["sandbox_present"]["summary"], {"present": 0, "missing": 0, "not_applicable": 3})
            self.assertEqual(_summary(out, "expert-qa-v1")["rescore"]["warnings"], [])


def _idx(dim_entry: dict, scorer: str) -> int:
    return [s["scorer"] for s in dim_entry["scores"]].index(scorer)


class RefuseOverwriteTest(unittest.TestCase):
    """源目录防覆盖：相同目录、非空目录、源目录内部都以退出码 2 拒绝；缺关键文件也拒绝。"""

    def test_same_directory_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "source"
            _write_source("inference-v1", source)
            before = _snapshot(source)
            proc = _run_cli(["rescore", str(source), "--out-dir", str(source)])
            self.assertEqual(proc.returncode, 2)
            self.assertIn("--out-dir 与源运行目录相同", proc.stderr)
            self.assertEqual(_snapshot(source), before)

    def test_non_empty_existing_directory_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            source, out = tmp / "source", tmp / "out"
            _write_source("inference-v1", source)
            out.mkdir()
            (out / "keep.txt").write_text("keep", encoding="utf-8")
            before = _snapshot(source)
            proc = _run_cli(_rescore_argv(source, out))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("已存在且不是空目录", proc.stderr)
            self.assertEqual([p.name for p in out.iterdir()], ["keep.txt"])
            self.assertEqual((out / "keep.txt").read_text(encoding="utf-8"), "keep")
            self.assertEqual(_snapshot(source), before)
            # 空目录可以写
            empty = tmp / "empty"
            empty.mkdir()
            ok = _run_cli(_rescore_argv(source, empty))
            self.assertEqual(ok.returncode, 0, msg=ok.stderr)

    def test_out_dir_inside_source_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "source"
            _write_source("inference-v1", source)
            before = _snapshot(source)
            proc = _run_cli(_rescore_argv(source, source / "rescored"))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("位于源运行目录内部", proc.stderr)
            self.assertEqual(_snapshot(source), before)
            self.assertFalse((source / "rescored").exists())

    def test_source_missing_native_fields_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            empty = tmp / "empty"
            empty.mkdir()
            proc = _run_cli(_rescore_argv(empty, tmp / "out"))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("缺 run_meta.json", proc.stderr)
            self.assertFalse((tmp / "out").exists())

            source = tmp / "source"
            _write_source("field-scene-v1", source)
            (source / "dimension_scores.jsonl").unlink()
            proc = _run_cli(_rescore_argv(source, tmp / "out"))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("dimension_scores.jsonl", proc.stderr)
            self.assertFalse((tmp / "out").exists())

            stale = tmp / "stale"
            _write_source("inference-v1", stale, task_id="no-such-task", task_fingerprint="0" * 64)
            proc = _run_cli(_rescore_argv(stale, tmp / "out"))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("找不到任务声明", proc.stderr)
            fixed = _run_cli(["rescore", str(stale), "--out-dir", str(tmp / "out"), "--task", _task("inference-v1")["id"]])
            self.assertEqual(fixed.returncode, 0, msg=fixed.stderr)

            pack_only = _run_cli(["rescore", str(source), "--out-dir", str(tmp / "out2"), "--pack-dir", str(PACK_DIRS["inference-v1"])])
            self.assertEqual(pack_only.returncode, 2)
            self.assertIn("--pack-dir 就要同时给 --task", pack_only.stderr)

    def test_case_missing_from_dimension_scores_refused_and_partial_output_discarded(self) -> None:
        """源目录某题在 dimension_scores.jsonl 里没有记录：不补造，退出码 2，已复制到 --out-dir 的内容清掉。"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            source, out = tmp / "source", tmp / "out"
            _write_source("inference-v1", source)
            kept = [line for line in (source / "dimension_scores.jsonl").read_text(encoding="utf-8").splitlines() if '"case_id": "c2"' not in line]
            self.assertEqual(len(kept), 2)
            (source / "dimension_scores.jsonl").write_text("\n".join(kept) + "\n", encoding="utf-8")
            before = _snapshot(source)
            proc = _run_cli(_rescore_argv(source, out))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("题目 c2", proc.stderr)
            self.assertIn("inference_resolve", proc.stderr)
            self.assertIn("无法承接", proc.stderr)
            self.assertFalse(out.exists())
            self.assertEqual(_snapshot(source), before)
            # 目录在重评前已存在（空）时只清内容，目录本身留着
            existing = tmp / "existing"
            existing.mkdir()
            proc = _run_cli(_rescore_argv(source, existing))
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(existing.is_dir())
            self.assertEqual(list(existing.iterdir()), [])


class CompareHookupTest(unittest.TestCase):
    """重评目录直接交给 compare：跨组别配 --allow-different-runner 可跑通；两侧都重评后不需要放行开关。"""

    def test_rescored_dir_feeds_compare(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bare_src, full_src = tmp / "bare-src", tmp / "full-src"
            _write_source("inference-v1", bare_src, arm="bare")
            _write_source("inference-v1", full_src, arm="full")
            bare_out, full_out = tmp / "bare-rescored", tmp / "full-rescored"
            for src, out in ((bare_src, bare_out), (full_src, full_out)):
                proc = _run_cli(_rescore_argv(src, out))
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            snapshots = {d: _snapshot(d) for d in (bare_src, full_src)}

            # 只重评 full 一侧：与 bare 源目录对照，运行器提交不同要放行，结果标 cross_runner
            argv = ["compare", "--baseline", str(bare_src), "--candidate", str(full_out)]
            allowed = _run_cli([*argv, "--allow-different-runner"])
            self.assertEqual(allowed.returncode, 0, msg=allowed.stderr)
            lines = allowed.stdout.splitlines()
            self.assertIn("cross_runner=true", lines[0])
            payload = json.loads("\n".join(lines[3:]))
            self.assertTrue(payload["cross_runner"])
            self.assertEqual(payload["runner_commit_pair"], [OLD_COMMIT, runner.git_head(ROOT)])
            self.assertEqual(payload["arm_pair"], ["bare", "full"])
            self.assertEqual(payload["dimensions"]["candidate"]["evidence"]["recorded"], 3)
            self.assertEqual(payload["dimensions"]["candidate"]["evidence"]["flags"], {})
            self.assertEqual(payload["dimensions"]["baseline"]["evidence"]["flags"], {"stale_evidence_flag": 3})  # bare 源目录仍是陈旧评分
            self.assertTrue((full_out / "compare-bare-src-full-rescored.json").is_file())
            self.assertFalse(list(bare_src.glob("compare-bare-src-*.json")))

            # 两侧都重评：runner_commit 相同，不需要放行开关
            both = _run_cli(["compare", "--baseline", str(bare_out), "--candidate", str(full_out)])
            self.assertEqual(both.returncode, 0, msg=both.stderr)
            payload = json.loads(both.stdout)
            self.assertFalse(payload["cross_runner"])
            self.assertEqual(payload["dimensions"]["baseline"]["correctness"], payload["dimensions"]["candidate"]["correctness"])
            self.assertNotIn("stale", json.dumps(payload["dimensions"]))

            # 同一组别（源目录对重评目录）按 compare 既有规则拒绝：这是对照键的本意，不是重评的缺陷
            same = _run_cli(["compare", "--baseline", str(full_src), "--candidate", str(full_out), "--allow-different-runner"])
            self.assertEqual(same.returncode, 2)
            self.assertIn("differing comparison keys: arm", same.stderr)
            self.assertFalse((full_out / "compare-full-src-full-rescored.json").exists())

            for d, snap in snapshots.items():
                self.assertEqual(_snapshot(d), snap, f"{d} 被 compare 或 rescore 改动")


class PreservationTest(unittest.TestCase):
    """原生正确性判定与三个保留哈希逐字节不变；重评前后只有三个确定性维度可能变化。"""

    def test_native_judgment_and_hashes_preserved_only_three_dims_change(self) -> None:
        for dataset in PACK_DIRS:
            with self.subTest(dataset=dataset), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                source, out = tmp / "source", tmp / "out"
                source_meta = _write_source(dataset, source)
                code, _stdout, stderr = _run_in_process(_rescore_argv(source, out))
                self.assertEqual(code, 0, stderr)
                meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))

                # 三个保留哈希逐字节不变
                for key in ("kb_digest", "strip_set_sha256", "case_ids_sha256"):
                    self.assertEqual(meta[key], source_meta[key], key)
                self.assertEqual(meta["case_ids_sha256"], tasks.case_ids_sha256(CASE_IDS))

                # 原生正确性判定：源文件里判定所在的字段逐字节不变
                if dataset == "inference-v1":
                    self.assertEqual((out / "outcomes.json").read_bytes(), (source / "outcomes.json").read_bytes())
                    old_recs = {r["id"]: r for r in _read_jsonl(source / "results.jsonl")}
                    new_recs = {r["id"]: r for r in _read_jsonl(out / "results.jsonl")}
                    for cid in CASE_IDS:
                        self.assertEqual(new_recs[cid]["outcome"], old_recs[cid]["outcome"])
                        self.assertEqual({k: v for k, v in new_recs[cid].items() if k not in ("scores", "flags", "run_meta_sha256")},
                                         {k: v for k, v in old_recs[cid].items() if k not in ("scores", "flags", "run_meta_sha256")})
                        self.assertEqual(new_recs[cid]["run_meta_sha256"], runner.meta_sha256(meta))
                        # 原生标记保留，上一轮重算维度贡献的陈旧标记被去掉
                        self.assertEqual(new_recs[cid]["flags"], {"c1": [], "c2": ["network_attempted"], "c3": []}[cid])
                elif dataset == "pr-lookup-v1":
                    old_pc = {r["case_id"]: r for r in _summary(source, dataset)["per_case"]}
                    new_pc = {r["case_id"]: r for r in _summary(out, dataset)["per_case"]}
                    for cid in CASE_IDS:
                        self.assertEqual(new_pc[cid]["strict_resolved"], old_pc[cid]["strict_resolved"])
                        self.assertEqual({k: v for k, v in new_pc[cid].items() if k != "scores"},
                                         {k: v for k, v in old_pc[cid].items() if k != "scores"})
                    old_raw = {r["case_id"]: r for r in _read_jsonl(source / "raw_runs.jsonl")}
                    new_raw = {r["case_id"]: r for r in _read_jsonl(out / "raw_runs.jsonl")}
                    for cid in CASE_IDS:
                        self.assertEqual(new_raw[cid]["flags"], [])  # 陈旧的 stale_evidence_flag 被去掉
                        self.assertEqual({k: v for k, v in new_raw[cid].items() if k not in ("scores", "flags", "run_meta_sha256")},
                                         {k: v for k, v in old_raw[cid].items() if k not in ("scores", "flags", "run_meta_sha256")})
                    old_preds = _read_jsonl(source / "predictions.jsonl")
                    new_preds = _read_jsonl(out / "predictions.jsonl")
                    for old, new in zip(old_preds, new_preds):
                        self.assertEqual({k: v for k, v in new.items() if k != "scores"}, {k: v for k, v in old.items() if k != "scores"})
                elif dataset == "expert-qa-v1":
                    old_recs = {r["id"]: r for r in _read_jsonl(source / "results.jsonl")}
                    new_recs = {r["id"]: r for r in _read_jsonl(out / "results.jsonl")}
                    for cid in CASE_IDS:
                        self.assertEqual(new_recs[cid]["grade"], old_recs[cid]["grade"])
                        self.assertEqual({k: v for k, v in new_recs[cid].items() if k not in ("scores", "flags", "run_meta_sha256")},
                                         {k: v for k, v in old_recs[cid].items() if k not in ("scores", "flags", "run_meta_sha256")})
                else:
                    for cid in CASE_IDS:
                        old_sc = json.loads((source / "cases" / cid / "score.json").read_text(encoding="utf-8"))
                        new_sc = json.loads((out / "cases" / cid / "score.json").read_text(encoding="utf-8"))
                        for key in ("passed", "vetoes", "submetrics", "usage", "measurement"):
                            self.assertEqual(new_sc[key], old_sc[key], f"{cid}/{key}")
                        self.assertEqual({k: v for k, v in new_sc.items() if k not in ("scores", "flags", "run_meta_sha256")},
                                         {k: v for k, v in old_sc.items() if k not in ("scores", "flags", "run_meta_sha256")})
                for rel in ("usage.json",):
                    self.assertEqual((out / rel).read_bytes(), (source / rel).read_bytes(), rel)

                # 逐题 scores：只有三个重算维度变化，且确实变了
                old_dims, new_dims = _dim_scores(source), _dim_scores(out)
                for cid in CASE_IDS:
                    old_by, new_by = _by_scorer(old_dims[cid]["scores"]), _by_scorer(new_dims[cid]["scores"])
                    self.assertEqual(set(new_by), set(old_by))
                    changed = {name for name in new_by if json.dumps(new_by[name]) != json.dumps(old_by[name])}
                    self.assertTrue(changed <= RECOMPUTED_SCORERS, f"{dataset}/{cid}: 非重算维度变了 {changed - RECOMPUTED_SCORERS}")
                    self.assertEqual(changed, RECOMPUTED_SCORERS & set(new_by), f"{dataset}/{cid}")

                # 汇总维度：correctness 聚合不变，其余只有三个重算维度且已变化；顶层其他键不变
                old_summary, new_summary = _summary(source, dataset), _summary(out, dataset)
                self.assertEqual(new_summary["dimensions"]["correctness"], old_summary["dimensions"]["correctness"])
                self.assertEqual(set(new_summary["dimensions"]), set(old_summary["dimensions"]))
                for dim, agg in new_summary["dimensions"].items():
                    if dim in RECOMPUTED_DIMS:
                        self.assertNotEqual(agg, old_summary["dimensions"][dim], f"{dataset}/{dim}")
                    else:
                        self.assertEqual(agg, old_summary["dimensions"][dim], f"{dataset}/{dim}")
                        self.assertEqual(dim, "correctness")
                # 顶层其他键不变（pr-lookup 的 per_case 带逐题 scores，已在上面逐题核对过）
                volatile = ("dimensions", "rescore", "per_case")
                self.assertEqual({k: v for k, v in new_summary.items() if k not in volatile},
                                 {k: v for k, v in old_summary.items() if k not in volatile})
                self.assertIn("rescore", new_summary)


if __name__ == "__main__":
    unittest.main()
