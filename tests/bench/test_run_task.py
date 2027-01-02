"""run_task 统一入口：预检失败不启动被测对象、四套 compare 一致、联合表骨架与 run_meta 字段。"""

from __future__ import annotations

import copy
import hashlib
import importlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import asof, pack, runner, run_task, scorers, stats, tasks  # noqa: E402

RUN_TASK = ROOT / "scripts" / "eval_bench" / "run_task.py"
SCORER_BY_DATASET = {
    "inference-v1": ("inference-score-v2", "inference_resolve"),
    "pr-lookup-v1": ("pr-lookup-score-v1", "pr_lookup_strict"),
    "expert-qa-v1": ("qa-rubric-v1", "qa_rubric"),
    "field-scene-v1": ("field-scene-v2", "field_scene"),
}
PACKS = [
    ("inference-v1", "inference-sleuth-vs-bare", ROOT / "eval" / "bench" / "inference-v1"),
    ("pr-lookup-v1", "pr-lookup-sleuth-vs-bare", ROOT / "eval" / "bench" / "pr-lookup-v1"),
    ("expert-qa-v1", "expert-qa-bare", ROOT / "eval" / "bench" / "expert-qa-v1"),
    ("field-scene-v1", "field-scene-sleuth-vs-bare", ROOT / "eval" / "bench" / "field-scene-v1"),
]
PACK_BY_DATASET = {kind: pack_dir for kind, _task_id, pack_dir in PACKS}
RESULT_FILES = {
    "inference-v1": ("outcomes.json",),
    "pr-lookup-v1": ("predictions.jsonl", "raw_runs.jsonl"),
    "expert-qa-v1": ("summary.json", "results.jsonl"),
    "field-scene-v1": ("summary.json", "results.json", "cases"),
}


def _run(argv: list[str], cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *argv],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _task_for(dataset: str) -> dict:
    return tasks.load_tasks(PACK_BY_DATASET[dataset])[0]


def _meta(
    dataset: str,
    *,
    arm: str = "bare",
    sandbox: str = "none",
    task: dict | None = None,
    **overrides: object,
) -> dict[str, object]:
    sch = task or _task_for(dataset)
    version, _scorer_name = SCORER_BY_DATASET[dataset]
    env_arm = copy.deepcopy((sch.get("env") or {}).get(arm))
    if env_arm is None:
        env_arm = {
            "kb_mode": "current-stripped" if arm != "bare" else "none",
            "repos": "none",
            "trace": "required" if arm == "full" else ("optional" if arm == "kb-only" else "not_applicable"),
            "budget": None if arm == "bare" else {"turns": 30},
        }
    meta: dict[str, object] = {
        "runner_version": "test",
        "score_version": version,
        "dataset": dataset,
        "case_ids_sha256": "a" * 64,
        "env_arm": env_arm,
        "scorers": tasks.scorer_summaries(sch),
        "model_id": "model-x",
        "contestant_backend": "cmd",
        "contestant_backend_model": "model-x",
        "temperature": 0.0,
        "seed": None,
        "judge_models": [],
        # 当前 runner 写的身份字段：kb_digest / strip_set_sha256 是强制键，三个提交号只作溯源（sleuth_commit 是别名）。
        "sleuth_commit": "c" * 40,
        "kb_source_commit": "c" * 40,
        "runner_commit": "c" * 40,
        "kb_digest": "d" * 64,
        "strip_set_sha256": "s" * 64,
        "arm": arm,
        "sandbox": sandbox,
        "task_fingerprint": tasks.task_fingerprint(sch),
        # 当前 runner 写的三个键：合成 run_meta 也要带，compare 才能过 network_policy / 预算校验。
        "network_policy": "kernel-isolated",
        "reasoning_effort": None,
        "max_tokens": None,
    }
    meta.update(overrides)
    return meta


def _write_run(base: Path, kind: str, meta: dict[str, object], *, variant: str = "base") -> None:
    base.mkdir(parents=True, exist_ok=True)
    (base / "run_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if kind == "inference-v1":
        def _outcome(resolved: bool) -> dict[str, object]:
            return {
                "resolved": resolved,
                "rc_full": resolved,
                "harmful": False,
                "patched": True,
                "points": 10.0 if resolved else 0.0,
                "refusal": False,
                "judge_error": False,
            }

        if variant == "base":
            outcomes = {"c1": _outcome(True), "c2": _outcome(False), "c3": _outcome(True)}
        elif variant == "candidate":
            outcomes = {"c1": _outcome(True), "c2": _outcome(True), "c3": _outcome(False)}
        else:  # ten
            outcomes = {f"c{i}": _outcome(True) for i in range(10)}
        payload = {"score_version": "inference-score-v2", "run_meta": meta, "outcomes": outcomes}
        (base / "outcomes.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    elif kind == "pr-lookup-v1":
        preds = {"case_id": "dev_t1_01", "predicted_status": "NO_EXISTING_FIX", "predicted_fixes": [], "predicted_tag_verdicts": {}, "predicted_arm_verdicts": {}}
        if variant == "candidate":
            preds = {"case_id": "dev_t1_01", "predicted_status": "CLEAN_SAFE", "predicted_fixes": [], "predicted_tag_verdicts": {}, "predicted_arm_verdicts": {}}
        (base / "predictions.jsonl").write_text(json.dumps(preds) + "\n", encoding="utf-8")
    elif kind == "expert-qa-v1":
        if variant == "candidate":
            rows = [{"id": "T1", "grade": {"score": 9.0}}, {"id": "T2", "grade": {"score": 8.5}}]
        else:
            rows = [{"id": "T1", "grade": {"score": 9.0}}, {"id": "T2", "grade": {"score": 4.0}}]
        (base / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        (base / "summary.json").write_text(json.dumps({"overall": {"n": len(rows)}}), encoding="utf-8")
    elif kind == "field-scene-v1":
        cases = base / "cases"
        if variant == "candidate":
            scores = {"c1": (True, []), "c2": (True, [])}
        else:
            scores = {"c1": (True, []), "c2": (False, [{"rule": "invalid_citation"}])}
        for cid, (passed, vetoes) in scores.items():
            (cases / cid).mkdir(parents=True, exist_ok=True)
            (cases / cid / "score.json").write_text(
                json.dumps({"passed": passed, "vetoes": vetoes}, ensure_ascii=False), encoding="utf-8"
            )
        (base / "summary.json").write_text(json.dumps({"n": 2}), encoding="utf-8")
        (base / "results.json").write_text("{}", encoding="utf-8")


class PreflightFailureTest(unittest.TestCase):
    """三项预检失败：评分器不存在、版本不一致、测试文件缺失，都不启动被测对象、不产生结果文件。"""

    def _assert_preflight_blocked(
        self,
        tmp: Path,
        kind: str,
        task_id: str,
        pack_dir: Path,
        *,
        tests_root: Path | None = None,
    ) -> None:
        fake_agent = tmp / "fake_agent.py"
        marker = tmp / "contestant_started.txt"
        fake_agent.write_text(
            f"from pathlib import Path\nPath({str(marker)!r}).write_text('started', encoding='utf-8')\n",
            encoding="utf-8",
        )
        cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}"
        out_dir = tmp / "run-out"
        argv = [
            str(RUN_TASK), "run", "--task", task_id, "--arm", "bare", "--pack-dir", str(pack_dir),
            "--backend", "cmd", "--cmd", cmd, "--out-dir", str(out_dir),
        ]
        if tests_root is not None:
            argv += ["--tests-root", str(tests_root)]
        proc = _run(argv)
        self.assertEqual(proc.returncode, 2, msg=f"{kind}/{task_id}: {proc.stdout}\n{proc.stderr}")
        self.assertFalse(marker.exists(), f"{kind}/{task_id}: contestant was started despite failed preflight")
        for name in RESULT_FILES[kind]:
            self.assertFalse((out_dir / name).exists(), f"{kind}/{task_id}: result file {name} was created")
        if out_dir.exists():
            self.assertEqual([p for p in out_dir.rglob("*") if p.is_file()], [])

    def test_three_preflight_failures_block_all_four_packages(self) -> None:
        for kind, task_id, pack_dir in PACKS:
            for route in ("missing_scorer", "version_mismatch"):
                with tempfile.TemporaryDirectory() as td:
                    tmp = Path(td)
                    manifest = copy_manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
                    task = next(t for t in copy_manifest["tasks"] if t["id"] == task_id)
                    if route == "missing_scorer":
                        task["scorers"][0]["name"] = "ghost_scorer"
                    else:
                        task["scorers"][0]["version"] = "wrong-version"
                    copy_dir = tmp / "pack"
                    copy_dir.mkdir()
                    (copy_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
                    self._assert_preflight_blocked(tmp, kind, task_id, copy_dir)
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                empty_tests = tmp / "empty-tests"
                empty_tests.mkdir()
                self._assert_preflight_blocked(tmp, kind, task_id, pack_dir, tests_root=empty_tests)

    def test_preflight_only_passes_for_all_tasks(self) -> None:
        for _kind, task_id, pack_dir in PACKS:
            proc = _run(
                [str(RUN_TASK), "run", "--task", task_id, "--arm", "bare", "--pack-dir", str(pack_dir),
                 "--backend", "cmd", "--preflight-only"]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("PREFLIGHT_STATUS=PASS", proc.stdout)


class RunMetaFieldsTest(unittest.TestCase):
    def test_field_scene_mock_run_writes_run_meta_with_all_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "fs-run"
            proc = _run(
                [str(RUN_TASK), "run", "--task", "field-scene-sleuth-vs-bare", "--arm", "bare",
                 "--backend", "mock", "--out-dir", str(out_dir)]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            task = tasks.load_tasks(ROOT / "eval" / "bench" / "field-scene-v1")[0]
            self.assertEqual(meta["arm"], "bare")
            self.assertEqual(meta["env_arm"], task["env"]["bare"])
            self.assertEqual(meta["task_fingerprint"], tasks.task_fingerprint(task))
            self.assertEqual(
                meta["scorers"],
                [
                    {"name": "field_scene", "version": "field-scene-v2"},
                    {"name": "evidence", "version": "evidence-v1"},
                    {"name": "compliance", "version": "compliance-v1"},
                    {"name": "usage", "version": "usage-v1"},
                ],
            )
            self.assertEqual(len(meta["case_ids_sha256"]), 64)
            self.assertEqual(len(meta["kb_digest"]), 64)
            self.assertEqual(len(meta["strip_set_sha256"]), 64)
            self.assertIsNone(meta["cmd_sha256"])
            self.assertEqual(meta["score_version"], "field-scene-v2")
            self.assertEqual(meta["contestant_backend"], "mock")
            self.assertEqual(meta["model_id"], "mock")
            self.assertEqual(meta["contestant_backend_model"], "mock")
            self.assertEqual(meta["runner_version"], __import__("eval_bench").__version__)
            self.assertTrue((out_dir / "summary.json").is_file())
            self.assertTrue((out_dir / "results.json").is_file())
            self.assertTrue(list((out_dir / "cases").glob("*/score.json")))

            # 评分器真正执行：逐题 scores 与 summary.dimensions
            score_files = sorted((out_dir / "cases").glob("*/score.json"))
            self.assertEqual(len(score_files), 4)
            for score_file in score_files:
                scored = json.loads(score_file.read_text(encoding="utf-8"))
                self.assertEqual(scored["arm"], "bare")
                self.assertEqual(scored["env"], task["env"]["bare"])
                self.assertEqual(scored["scores"][0]["scorer"], "field_scene")
                self.assertEqual(scored["scores"][0]["value"], 1.0)
                self.assertTrue(scored["scores"][0]["applicable"])
                self.assertTrue(scored["scores"][0]["recorded"])
                self.assertEqual(scored["scores"][0]["measurement"], "valid")
            dim_lines = (out_dir / "dimension_scores.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(dim_lines), 4)
            first = json.loads(dim_lines[0])
            self.assertEqual(first["arm"], "bare")
            self.assertEqual(first["env"], task["env"]["bare"])
            self.assertEqual(first["backend_kind"], "mock")
            self.assertEqual(first["scores"][0]["scorer"], "field_scene")
            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            dim = summary["dimensions"]["correctness"]
            self.assertEqual(dim["dimension"], "correctness")
            self.assertEqual(dim["n"], 4)
            self.assertEqual(dim["applicable"], 4)
            self.assertEqual(dim["recorded"], 4)
            self.assertEqual(dim["measurement_failed"], 0)
            self.assertEqual(dim["denominator"], 4)
            self.assertEqual(dim["successes"], 4)
            self.assertEqual(dim["rate"], 1.0)
            self.assertIsNotNone(dim["wilson_ci95"])
            self.assertTrue(dim["small_sample"])
            self.assertEqual(dim["flags"], {})

    def test_expert_qa_run_meta_fields_sandbox_and_model_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fake_agent = tmp / "fake_agent.py"
            fake_agent.write_text("import sys; print('a:' + sys.stdin.read()[:3])\n", encoding="utf-8")
            own_cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}"
            out_dir = tmp / "qa-run"
            proc = _run(
                ["eval/bench/expert-qa-v1/scripts/run_qa_eval.py", "--split", "mini-dev",
                 "--ids", "DEV-D1-01", "--backend", "cmd", "--cmd", own_cmd,
                 "--model-id", "model-z", "--sandbox", "custom-sandbox", "--out-dir", str(out_dir)]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            task = tasks.load_tasks(ROOT / "eval" / "bench" / "expert-qa-v1")[0]
            self.assertEqual(meta["arm"], "bare")
            self.assertEqual(meta["env_arm"], task["env"]["bare"])
            self.assertEqual(meta["task_fingerprint"], tasks.task_fingerprint(task))
            self.assertEqual(meta["contestant_backend_model"], "model-z")
            self.assertEqual(meta["model_id"], "model-z")
            self.assertEqual(meta["contestant_backend"], "cmd")
            self.assertEqual(meta["cmd_sha256"], hashlib.sha256(own_cmd.encode("utf-8")).hexdigest())
            self.assertEqual(meta["sandbox"], "custom-sandbox")
            self.assertEqual(meta["score_version"], "qa-rubric-v1")
            self.assertEqual(
                meta["scorers"],
                [
                    {"name": "qa_rubric", "version": "qa-rubric-v1"},
                    {"name": "usage", "version": "usage-v1"},
                ],
            )
            self.assertEqual(meta["case_ids_sha256"], tasks.case_ids_sha256(["DEV-D1-01"]))
            self.assertEqual(len(meta["kb_digest"]), 64)
            self.assertEqual(len(meta["strip_set_sha256"]), 64)

            out_unknown = tmp / "qa-unknown"
            proc2 = _run(
                ["eval/bench/expert-qa-v1/scripts/run_qa_eval.py", "--split", "mini-dev",
                 "--ids", "DEV-D1-01", "--backend", "cmd", "--cmd", own_cmd, "--out-dir", str(out_unknown)]
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            meta2 = json.loads((out_unknown / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta2["contestant_backend_model"], "unknown")
            self.assertEqual(meta2["model_id"], "unknown")
            self.assertEqual(meta2["contestant_backend"], "cmd")

    def test_field_scene_cmd_model_id_omitted_records_unknown(self) -> None:
        fs_scripts = str(ROOT / "eval" / "bench" / "field-scene-v1" / "scripts")
        if fs_scripts not in sys.path:
            sys.path.append(fs_scripts)
        mod = pack.load(ROOT / "eval" / "bench" / "field-scene-v1" / "scripts" / "run_field_scene.py")
        pack_dir = ROOT / "eval" / "bench" / "field-scene-v1"
        meta = mod.build_run_meta(
            backend="cmd", model_id="", entries=[], pack_dir=pack_dir, arm="bare", sandbox="none", cmd="echo hi"
        )
        self.assertEqual(meta["contestant_backend_model"], "unknown")
        self.assertEqual(meta["model_id"], "unknown")
        self.assertEqual(meta["contestant_backend"], "cmd")
        self.assertEqual(meta["cmd_sha256"], hashlib.sha256(b"echo hi").hexdigest())
        meta2 = mod.build_run_meta(
            backend="cmd", model_id="m-1", entries=[], pack_dir=pack_dir, arm="bare", sandbox="none", cmd="echo hi"
        )
        self.assertEqual(meta2["contestant_backend_model"], "m-1")
        self.assertEqual(meta2["model_id"], "m-1")


class CompareCliTest(unittest.TestCase):
    def test_union_table_skeleton_fields_small_sample_and_output_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "base-inference"
            cand = tmp / "cand-inference"
            _write_run(
                base, "inference-v1",
                _meta(
                    "inference-v1", arm="bare", sandbox="none", contestant_backend="openai-api", temperature=0.0,
                    network_policy="not_applicable",
                ),
                variant="base",
            )
            _write_run(
                cand, "inference-v1",
                _meta("inference-v1", arm="full", sandbox="asof-sleuth:current-stripped", contestant_backend="cmd", temperature=None),
                variant="candidate",
            )
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["sandbox_pair"], ["none", "asof-sleuth:current-stripped"])
            self.assertFalse(payload["same_backend"])
            self.assertTrue(payload["cross_backend"])
            self.assertEqual(payload["sampling_pair"][0]["contestant_backend"], "openai-api")
            self.assertIsNone(payload["sampling_pair"][1]["temperature"])
            self.assertFalse(payload["record_env"]["enabled"])
            self.assertIn("reason", payload["record_env"])
            self.assertEqual(len(payload["cases"]), 3)
            for case in payload["cases"]:
                self.assertEqual(set(case), {"case_id", "delta_capability", "delta_efficiency", "flag"})
                self.assertIsNone(case["delta_efficiency"])
            flags = {c["case_id"]: c["flag"] for c in payload["cases"]}
            self.assertEqual(flags, {"c1": "both_pass", "c2": "gained", "c3": "regressed"})
            summary = payload["summary"]
            self.assertEqual(summary["baseline"]["n"], 3)
            self.assertEqual(summary["candidate"]["n"], 3)
            self.assertTrue(summary["baseline"]["small_sample"])
            self.assertTrue(summary["candidate"]["small_sample"])
            self.assertIsNotNone(summary["baseline"]["resolve_ci95"])
            self.assertEqual(
                summary["quadrants"],
                {
                    "capability_up_efficiency_up": 0,
                    "capability_up_efficiency_down": 0,
                    "capability_down_efficiency_up": 0,
                    "capability_down_efficiency_down": 0,
                    "unrecorded": 3,
                },
            )
            self.assertIn("mcnemar_p", summary)
            self.assertEqual(summary["common_n"], 3)
            self.assertIn("efficiency_median", summary)
            out_path = cand / "compare-base-inference-cand-inference.json"
            self.assertTrue(out_path.is_file())
            self.assertEqual(json.loads(out_path.read_text(encoding="utf-8")), payload)

    def test_compare_no_correctness_data_annotated_not_zero_percent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "bare"
            cand = tmp / "full"
            for run_dir, arm in ((base, "bare"), (cand, "full")):
                meta = _meta("inference-v1", arm=arm, judge_models=[])
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")
                rec = {
                    "id": "c1",
                    "outcome": None,
                    "flags": [],
                    "arm": arm,
                    "env": meta["env_arm"],
                }
                (run_dir / "results.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
                score_rec = {
                    "case_id": "c1",
                    "arm": arm,
                    "env": meta["env_arm"],
                    "backend_kind": "cmd",
                    "scores": [{
                        "dimension": "correctness",
                        "scorer": "inference_resolve",
                        "scorer_version": "inference-score-v2",
                        "value": None,
                        "applicable": True,
                        "recorded": False,
                        "measurement": "valid",
                        "flags": [],
                        "detail": {},
                    }],
                }
                (run_dir / "dimension_scores.jsonl").write_text(
                    json.dumps(score_rec) + "\n", encoding="utf-8"
                )
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            lines = proc.stdout.splitlines()
            self.assertIn("无评委，无正确性数据", lines[0])
            payload = json.loads("\n".join(lines[1:]))
            summary = payload["summary"]
            self.assertTrue(summary["no_correctness_data"])
            for side in ("baseline", "candidate"):
                self.assertEqual(summary[side]["denominator"], 0)
                self.assertIsNone(summary[side]["resolve_rate"])
            out_path = cand / "compare-bare-full.json"
            self.assertTrue(json.loads(out_path.read_text(encoding="utf-8"))["summary"]["no_correctness_data"])

    def test_compare_with_correctness_data_has_no_no_data_annotation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "base-inference"
            cand = tmp / "cand-inference"
            _write_run(base, "inference-v1", _meta("inference-v1", arm="bare"), variant="base")
            _write_run(cand, "inference-v1", _meta("inference-v1", arm="full"), variant="candidate")
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertNotIn("无评委", proc.stdout)
            payload = json.loads(proc.stdout)
            self.assertNotIn("no_correctness_data", payload["summary"])
            self.assertEqual(payload["summary"]["baseline"]["denominator"], 3)
            self.assertEqual(payload["summary"]["candidate"]["denominator"], 3)

    def test_union_table_small_sample_false_at_ten_cases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "b10"
            cand = tmp / "c10"
            _write_run(base, "inference-v1", _meta("inference-v1", arm="bare"), variant="ten")
            _write_run(cand, "inference-v1", _meta("inference-v1", arm="full"), variant="ten")
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            summary = json.loads(proc.stdout)["summary"]
            self.assertEqual(summary["baseline"]["n"], 10)
            self.assertFalse(summary["baseline"]["small_sample"])

    def test_four_packages_compare_behavior_is_consistent(self) -> None:
        for kind, _task_id, _pack_dir in PACKS:
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                base = tmp / "base"
                cand = tmp / "cand"
                if kind == "expert-qa-v1":
                    # 专家问答只声明 bare，这里用结构合法的合成 full 声明测试 compare 通道本身
                    base_meta = _meta(kind, arm="bare", sandbox="none", task_fingerprint="e" * 64)
                    cand_meta = _meta(kind, arm="full", sandbox="asof", task_fingerprint="e" * 64)
                else:
                    base_meta = _meta(kind, arm="bare", sandbox="none")
                    cand_meta = _meta(kind, arm="full", sandbox="asof")
                _write_run(base, kind, base_meta, variant="base")
                _write_run(cand, kind, cand_meta, variant="candidate")
                proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
                self.assertEqual(proc.returncode, 0, msg=f"{kind}: {proc.stderr}")
                payload = json.loads(proc.stdout)
                self.assertIn("summary", payload)
                self.assertIn("cases", payload)
                self.assertEqual(payload["sandbox_pair"], ["none", "asof"])
                self.assertTrue((cand / "compare-base-cand.json").is_file())

                # env_arm 结构键集不同拒绝
                bad_env = copy.deepcopy(cand_meta["env_arm"])
                bad_env.pop("budget")
                bad = _meta(kind, arm="full", env_arm=bad_env, task_fingerprint=cand_meta["task_fingerprint"])
                (cand / "run_meta.json").write_text(json.dumps(bad), encoding="utf-8")
                rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
                self.assertEqual(rejected.returncode, 2, kind)
                self.assertIn("env_arm", rejected.stderr)

                # arm 相同拒绝
                same_arm = dict(cand_meta, arm="bare")
                (cand / "run_meta.json").write_text(json.dumps(same_arm), encoding="utf-8")
                rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
                self.assertEqual(rejected.returncode, 2, kind)
                self.assertIn("arm", rejected.stderr)

                # missing -> unknown 拒绝
                missing = dict(cand_meta)
                missing.pop("kb_digest")
                (cand / "run_meta.json").write_text(json.dumps(missing), encoding="utf-8")
                rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
                self.assertEqual(rejected.returncode, 2, kind)
                self.assertIn("kb_digest", rejected.stderr)

                # 任务指纹不同拒绝
                fp_bad = dict(cand_meta, task_fingerprint="f" * 64)
                (cand / "run_meta.json").write_text(json.dumps(fp_bad), encoding="utf-8")
                rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
                self.assertEqual(rejected.returncode, 2, kind)
                self.assertIn("task_fingerprint", rejected.stderr)

    def test_inference_and_pr_lookup_shell_compare_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # inference: run_meta.json 优先，删掉后退回 outcomes 信封
            ib = tmp / "infer-base"
            ic = tmp / "infer-cand"
            _write_run(ib, "inference-v1", _meta("inference-v1", arm="bare", sandbox="s1"), variant="base")
            _write_run(ic, "inference-v1", _meta("inference-v1", arm="full", sandbox="s2"), variant="candidate")
            shell = ROOT / "eval" / "bench" / "inference-v1" / "scripts" / "score_objective.py"
            proc = _run([str(shell), "compare", "--baseline", str(ib / "outcomes.json"), "--candidate", str(ic / "outcomes.json")])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["sandbox_pair"], ["s1", "s2"])
            self.assertEqual(out["score_version"], "inference-score-v2")
            (ib / "run_meta.json").unlink()
            (ic / "run_meta.json").unlink()
            fallback = _run([str(shell), "compare", "--baseline", str(ib / "outcomes.json"), "--candidate", str(ic / "outcomes.json")])
            self.assertEqual(fallback.returncode, 0, msg=fallback.stderr)
            bad_env = copy.deepcopy(_meta("inference-v1", arm="full")["env_arm"])
            bad_env.pop("budget")
            bad_meta = _meta("inference-v1", arm="full", env_arm=bad_env)
            ic_dir_meta = json.loads((ic / "outcomes.json").read_text(encoding="utf-8"))
            ic_dir_meta["run_meta"] = bad_meta
            (ic / "outcomes.json").write_text(json.dumps(ic_dir_meta), encoding="utf-8")
            rejected = _run([str(shell), "compare", "--baseline", str(ib / "outcomes.json"), "--candidate", str(ic / "outcomes.json")])
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("env_arm", rejected.stderr)

            # pr-lookup: predictions.jsonl 无信封，只能靠同目录 run_meta.json
            pb = tmp / "pr-base"
            pc = tmp / "pr-cand"
            _write_run(pb, "pr-lookup-v1", _meta("pr-lookup-v1", arm="bare", sandbox="none"), variant="base")
            _write_run(pc, "pr-lookup-v1", _meta("pr-lookup-v1", arm="full", sandbox="asof-repos"), variant="candidate")
            pr_shell = ROOT / "eval" / "bench" / "pr-lookup-v1" / "scripts" / "score_objective.py"
            proc = _run([str(pr_shell), "compare", "--baseline", str(pb / "predictions.jsonl"),
                         "--candidate", str(pc / "predictions.jsonl"), "--json"])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["split"], "all")
            (pb / "run_meta.json").unlink()
            missing = _run([str(pr_shell), "compare", "--baseline", str(pb / "predictions.jsonl"),
                            "--candidate", str(pc / "predictions.jsonl")])
            self.assertEqual(missing.returncode, 2)
            self.assertIn("dataset", missing.stderr)

    def test_pr_lookup_dispatch_adds_truncate_flags_for_kb_arms(self) -> None:
        task = _task_for("pr-lookup-v1")
        pack_dir = PACK_BY_DATASET["pr-lookup-v1"]

        def _argv(arm: str) -> list[str]:
            args = run_task.build_parser().parse_args(
                ["run", "--task", "pr-lookup-sleuth-vs-bare", "--arm", arm, "--backend", "mock"]
            )
            return run_task._build_dispatch_argv(args, pack_dir, task, arm)

        bare = _argv("bare")
        self.assertNotIn("--truncate-sleuth", bare)
        self.assertNotIn("--kb-mode", bare)
        for arm in ("kb-only", "full"):
            argv = _argv(arm)
            self.assertIn("--truncate-sleuth", argv, arm)
            self.assertIn("--kb-mode", argv, arm)
            self.assertEqual(argv[argv.index("--kb-mode") + 1], "current-stripped")

    def test_compare_rejects_env_not_matching_task_decl_and_sampling_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "base"
            cand = tmp / "cand"
            _write_run(base, "inference-v1", _meta("inference-v1", arm="bare"), variant="base")
            bad_env_meta = _meta("inference-v1", arm="full")
            bad_env_meta["env_arm"]["kb_mode"] = "asof-git"  # 结构合法但不是该臂声明的值
            _write_run(cand, "inference-v1", bad_env_meta, variant="candidate")
            rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("env_arm", rejected.stderr)

            # 同后端采样参数不同拒绝
            _write_run(cand, "inference-v1", _meta("inference-v1", arm="full", seed=7), variant="candidate")
            rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("seed", rejected.stderr)

            # 跨后端 0.0 vs null 不拒并标出
            cross_base = _meta(
                "inference-v1", arm="bare", contestant_backend="openai-api", temperature=0.0,
                network_policy="not_applicable",
            )
            cross_cand = _meta("inference-v1", arm="full", contestant_backend="cmd", temperature=None)
            _write_run(base, "inference-v1", cross_base, variant="base")
            _write_run(cand, "inference-v1", cross_cand, variant="candidate")
            ok_proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(ok_proc.returncode, 0, msg=ok_proc.stderr)
            payload = json.loads(ok_proc.stdout)
            self.assertTrue(payload["cross_backend"])
            self.assertFalse(payload["same_backend"])
            self.assertEqual(payload["sampling_pair"][0]["contestant_backend"], "openai-api")
            self.assertIsNone(payload["sampling_pair"][1]["temperature"])

            # 跨后端缺 temperature/seed 仍拒
            missing_temp = _meta("inference-v1", arm="full", contestant_backend="cmd", temperature=None)
            missing_temp.pop("temperature")
            _write_run(cand, "inference-v1", missing_temp, variant="candidate")
            rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("temperature", rejected.stderr)

    def test_compare_consumes_dimension_scores_and_validates_record_env(self) -> None:
        task = _task_for("inference-v1")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "base"
            cand = tmp / "cand"
            base_meta = _meta("inference-v1", arm="bare")
            cand_meta = _meta("inference-v1", arm="full")
            _write_run(base, "inference-v1", base_meta, variant="base")
            _write_run(cand, "inference-v1", cand_meta, variant="base")

            def _set_native_env(run_dir: Path, meta: dict) -> None:
                payload = json.loads((run_dir / "outcomes.json").read_text(encoding="utf-8"))
                for outcome in payload["outcomes"].values():
                    outcome["arm"] = meta["arm"]
                    outcome["env"] = copy.deepcopy(meta["env_arm"])
                (run_dir / "outcomes.json").write_text(json.dumps(payload), encoding="utf-8")

            _set_native_env(base, base_meta)
            _set_native_env(cand, cand_meta)
            (base / "summary.json").write_text(
                json.dumps({"dimensions": {"correctness": {"marker": "base"}}}), encoding="utf-8"
            )
            (cand / "summary.json").write_text(
                json.dumps({"dimensions": {"correctness": {"marker": "cand"}}}), encoding="utf-8"
            )

            def _score(value: float) -> dict:
                return {
                    "dimension": "correctness",
                    "scorer": "inference_resolve",
                    "scorer_version": "inference-score-v2",
                    "value": value,
                    "applicable": True,
                    "recorded": True,
                    "measurement": "valid",
                    "flags": [],
                    "detail": {},
                }

            def _dim_scores(arm: str, env: dict, values: dict[str, float]) -> str:
                lines = []
                for cid, value in values.items():
                    lines.append(
                        json.dumps(
                            {
                                "case_id": cid,
                                "arm": arm,
                                "env": env,
                                "backend_kind": "cmd",
                                "scores": [_score(value)],
                            }
                        )
                    )
                return "\n".join(lines) + "\n"

            base_dim_text = _dim_scores("bare", task["env"]["bare"], {"c1": 1.0, "c2": 0.0, "c3": 1.0})
            cand_dim_text = _dim_scores("full", task["env"]["full"], {"c1": 1.0, "c2": 1.0, "c3": 1.0})
            (base / "dimension_scores.jsonl").write_text(base_dim_text, encoding="utf-8")
            (cand / "dimension_scores.jsonl").write_text(cand_dim_text, encoding="utf-8")

            # 两者一致 -> 0，且联合表消费 dimension_scores
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            flags = {c["case_id"]: c for c in payload["cases"]}
            self.assertEqual(flags["c2"]["flag"], "gained")
            self.assertEqual(flags["c2"]["delta_capability"], 1)
            self.assertTrue(payload["record_env"]["enabled"])
            self.assertTrue(payload["record_env"]["baseline"]["ok"])
            self.assertTrue(payload["record_env"]["candidate"]["ok"])
            self.assertEqual(payload["dimensions"]["baseline"]["correctness"]["marker"], "base")
            self.assertEqual(payload["dimensions"]["candidate"]["correctness"]["marker"], "cand")

            def _cand_native() -> dict:
                return json.loads((cand / "outcomes.json").read_text(encoding="utf-8"))

            def _write_native(payload: dict) -> None:
                (cand / "outcomes.json").write_text(json.dumps(payload), encoding="utf-8")

            # 只篡改原生记录的 arm/env -> 2
            native = _cand_native()
            native["outcomes"]["c2"]["env"] = copy.deepcopy(task["env"]["kb-only"])
            _write_native(native)
            rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("per-record arm/env mismatch", rejected.stderr)
            _write_native(_cand_native())
            (cand / "outcomes.json").write_text(
                json.dumps(
                    {
                        **json.loads((cand / "outcomes.json").read_text(encoding="utf-8")),
                        "outcomes": {
                            **json.loads((cand / "outcomes.json").read_text(encoding="utf-8"))["outcomes"],
                            "c2": {
                                **json.loads((cand / "outcomes.json").read_text(encoding="utf-8"))["outcomes"]["c2"],
                                "env": copy.deepcopy(cand_meta["env_arm"]),
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )

            # 只篡改 dimension_scores -> 2
            cand_scores = [json.loads(line) for line in cand_dim_text.splitlines()]
            wrong_dim_env = copy.deepcopy(task["env"]["full"])
            wrong_dim_env["kb_mode"] = "asof-git"
            cand_scores[1]["env"] = wrong_dim_env
            (cand / "dimension_scores.jsonl").write_text(
                "\n".join(json.dumps(x) for x in cand_scores) + "\n", encoding="utf-8"
            )
            rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("per-record arm/env mismatch", rejected.stderr)
            (cand / "dimension_scores.jsonl").write_text(cand_dim_text, encoding="utf-8")

            # 启用后原生记录缺 arm/env -> 2
            native = _cand_native()
            native["outcomes"]["c2"].pop("arm", None)
            native["outcomes"]["c2"].pop("env", None)
            _write_native(native)
            rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("missing_arm", rejected.stderr)
            _write_native(_cand_native())
            _set_native_env(cand, cand_meta)

            # 启用后 dimension_scores 缺 env -> 2
            cand_scores = [json.loads(line) for line in cand_dim_text.splitlines()]
            del cand_scores[1]["env"]
            (cand / "dimension_scores.jsonl").write_text(
                "\n".join(json.dumps(x) for x in cand_scores) + "\n", encoding="utf-8"
            )
            rejected = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("missing_env", rejected.stderr)

    def test_inference_without_judge_runs_and_compares(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fake_agent = tmp / "fake_agent.py"
            fake_agent.write_text("import sys; sys.stdin.read(); print('MOCK_ANSWER')\n", encoding="utf-8")
            cmd_str = f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_agent))}"
            base = tmp / "bare"
            cand = tmp / "full"
            common = ["--task", "inference-sleuth-vs-bare", "--backend", "cmd", "--cmd", cmd_str,
                      "--model-id", "model-x", "--ids", "vllm-ascend-1038"]
            base_proc = _run(
                [str(RUN_TASK), "run", "--arm", "bare", *common, "--out-dir", str(base)]
            )
            self.assertEqual(base_proc.returncode, 0, msg=base_proc.stderr)
            self.assertFalse((base / "outcomes.json").exists())
            self.assertTrue((base / "results.jsonl").is_file())
            base_meta = json.loads((base / "run_meta.json").read_text(encoding="utf-8"))
            task = _task_for("inference-v1")
            self.assertEqual(base_meta["judge_models"], [])
            self.assertEqual(base_meta["dataset"], "inference-v1")
            self.assertEqual(base_meta["arm"], "bare")
            self.assertEqual(base_meta["env_arm"], task["env"]["bare"])
            self.assertEqual(base_meta["case_ids_sha256"], tasks.case_ids_sha256(["vllm-ascend-1038"]))
            self.assertEqual(base_meta["contestant_backend"], "cmd")
            self.assertEqual(base_meta["model_id"], "model-x")
            base_rec = json.loads((base / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(base_rec["arm"], "bare")
            self.assertEqual(base_rec["env"], task["env"]["bare"])
            self.assertEqual(base_rec["scores"][0]["scorer"], "inference_resolve")
            self.assertFalse(base_rec["scores"][0]["recorded"])
            base_summary = json.loads((base / "summary.json").read_text(encoding="utf-8"))
            correctness = base_summary["dimensions"]["correctness"]
            self.assertEqual(correctness["applicable"], 1)
            self.assertEqual(correctness["recorded"], 0)
            self.assertEqual(correctness["not_recorded"], 1)
            self.assertEqual(correctness["denominator"], 0)
            self.assertIsNone(correctness["rate"])

            cand_proc = _run(
                [str(RUN_TASK), "run", "--arm", "full", *common, "--out-dir", str(cand)]
            )
            self.assertEqual(cand_proc.returncode, 0, msg=cand_proc.stderr)
            # 裸 agent 没有隔离：两侧 network_policy 都是 open，compare 按守卫 2 拒绝并说明原因。
            self.assertEqual(base_meta["network_policy"], "open")
            refused = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(refused.returncode, 2, msg=refused.stdout)
            self.assertIn("network_policy=open", refused.stderr)
            # 把两侧改成经桥审计的记录，再走原有的对照流程。
            for run_dir in (base, cand):
                meta_path = run_dir / "run_meta.json"
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                meta["network_policy"] = "audit-enforced"
                meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            lines = proc.stdout.splitlines()
            self.assertIn("无评委，无正确性数据", lines[0])
            payload = json.loads("\n".join(lines[1:]))
            self.assertTrue(payload["summary"]["no_correctness_data"])
            self.assertEqual(payload["network_policy_pair"], ["audit-enforced", "audit-enforced"])
            self.assertEqual(payload["budget_pair"], {"reasoning_effort": [None, None], "max_tokens": [None, None]})
            self.assertTrue(payload["record_env"]["enabled"])
            self.assertTrue(payload["record_env"]["baseline"]["ok"])
            self.assertTrue(payload["record_env"]["candidate"]["ok"])
            self.assertEqual(payload["arm_pair"], ["bare", "full"])

    def test_run_task_judge_argv_passthrough(self) -> None:
        task = _task_for("inference-v1")
        pack_dir = PACK_BY_DATASET["inference-v1"]
        args = run_task.build_parser().parse_args(
            [
                "run", "--task", "inference-sleuth-vs-bare", "--arm", "bare", "--backend", "cmd",
                "--judge", "--judge-model", "judge-a", "--judge-model", "judge-b",
                "--judge-base", "http://127.0.0.1:9", "--judge-key", "secret-k",
            ]
        )
        argv = run_task._build_dispatch_argv(args, pack_dir, task, "bare")
        self.assertIn("--judge", argv)
        model_values = [argv[i + 1] for i, token in enumerate(argv) if token == "--judge-model"]
        self.assertEqual(model_values, ["judge-a", "judge-b"])
        self.assertEqual(argv[argv.index("--judge-base") + 1], "http://127.0.0.1:9")
        self.assertEqual(argv[argv.index("--judge-key") + 1], "secret-k")
        args_no = run_task.build_parser().parse_args(
            ["run", "--task", "inference-sleuth-vs-bare", "--arm", "bare", "--backend", "cmd"]
        )
        argv_no = run_task._build_dispatch_argv(args_no, pack_dir, task, "bare")
        self.assertNotIn("--judge", argv_no)
        self.assertNotIn("--judge-model", argv_no)

    def test_run_task_concurrency_passthrough(self) -> None:
        passthrough = [
            ("inference-v1", "inference-sleuth-vs-bare"),
            ("pr-lookup-v1", "pr-lookup-sleuth-vs-bare"),
            ("expert-qa-v1", "expert-qa-bare"),
        ]
        for dataset, task_id in passthrough:
            task = _task_for(dataset)
            pack_dir = PACK_BY_DATASET[dataset]
            args_with = run_task.build_parser().parse_args(
                ["run", "--task", task_id, "--arm", "bare", "--backend", "cmd", "--concurrency", "1"]
            )
            argv = run_task._build_dispatch_argv(args_with, pack_dir, task, "bare")
            start = argv.index("--concurrency")
            self.assertEqual(argv[start : start + 2], ["--concurrency", "1"], dataset)
            args_no = run_task.build_parser().parse_args(
                ["run", "--task", task_id, "--arm", "bare", "--backend", "cmd"]
            )
            argv_no = run_task._build_dispatch_argv(args_no, pack_dir, task, "bare")
            self.assertNotIn("--concurrency", argv_no, dataset)

        # field-scene-v1 的 runner 没有 --concurrency：给了就退 2，不启动被测对象
        rejected = _run(
            [str(RUN_TASK), "run", "--task", "field-scene-sleuth-vs-bare", "--arm", "full", "--backend", "cmd",
             "--concurrency", "1", "--preflight-only"]
        )
        self.assertEqual(rejected.returncode, 2)
        self.assertIn("--concurrency", rejected.stderr)
        self.assertIn("field-scene-v1", rejected.stderr)

    def test_run_task_budget_passthrough_only_to_packs_that_accept_it(self) -> None:
        pack_dir = PACK_BY_DATASET["inference-v1"]
        task = _task_for("inference-v1")
        args_with = run_task.build_parser().parse_args(
            ["run", "--task", "inference-sleuth-vs-bare", "--arm", "full", "--backend", "cmd",
             "--reasoning-effort", "low", "--max-tokens", "8192"]
        )
        argv = run_task._build_dispatch_argv(args_with, pack_dir, task, "full")
        self.assertEqual(argv[argv.index("--reasoning-effort") + 1], "low")
        self.assertEqual(argv[argv.index("--max-tokens") + 1], "8192")
        args_no = run_task.build_parser().parse_args(
            ["run", "--task", "inference-sleuth-vs-bare", "--arm", "full", "--backend", "cmd"]
        )
        argv_no = run_task._build_dispatch_argv(args_no, pack_dir, task, "full")
        self.assertNotIn("--reasoning-effort", argv_no)
        self.assertNotIn("--max-tokens", argv_no)
        # pr-lookup-v1 / expert-qa-v1 / field-scene-v1 的 runner 不接预算参数：给了就退 2，不启动被测对象
        for task_id, arm in (("pr-lookup-sleuth-vs-bare", "full"), ("expert-qa-bare", "bare"), ("field-scene-sleuth-vs-bare", "full")):
            rejected = _run(
                [str(RUN_TASK), "run", "--task", task_id, "--arm", arm, "--backend", "cmd",
                 "--reasoning-effort", "low", "--preflight-only"]
            )
            self.assertEqual(rejected.returncode, 2, task_id)
            self.assertIn("--reasoning-effort", rejected.stderr)
            rejected_tokens = _run(
                [str(RUN_TASK), "run", "--task", task_id, "--arm", arm, "--backend", "cmd",
                 "--max-tokens", "8", "--preflight-only"]
            )
            self.assertEqual(rejected_tokens.returncode, 2, task_id)
            self.assertIn("--max-tokens", rejected_tokens.stderr)

    def test_run_task_sleuth_root_passed_only_to_supported_packs(self) -> None:
        """`--sleuth-root` 只传给 runner 接受它的三套包；expert-qa-v1 不传，没给时谁都不传。"""
        supported = ("inference-v1", "pr-lookup-v1", "field-scene-v1")
        sleuth_root = "/tmp/kb-source"
        # argparse 的 type=Path 在 Windows 上把 / 渲染成反斜杠，期望值也要经 str(Path(...))。
        expected_pair = ["--sleuth-root", str(Path(sleuth_root))]
        for kind, task_id, pack_dir in PACKS:
            task = _task_for(kind)
            arm = "bare" if kind == "expert-qa-v1" else "full"
            argv = ["run", "--task", task_id, "--arm", arm, "--backend", "cmd", "--sleuth-root", sleuth_root]
            args_with = run_task.build_parser().parse_args(argv)
            dispatch = run_task._build_dispatch_argv(args_with, pack_dir, task, arm)
            if kind in supported:
                start = dispatch.index("--sleuth-root")
                self.assertEqual(dispatch[start : start + 2], expected_pair, kind)
            else:
                self.assertNotIn("--sleuth-root", dispatch, kind)
            args_no = run_task.build_parser().parse_args(argv[:-2])
            dispatch_no = run_task._build_dispatch_argv(args_no, pack_dir, task, arm)
            self.assertNotIn("--sleuth-root", dispatch_no, kind)
        self.assertEqual(run_task.SLEUTH_ROOT_PACKS, supported)

    def test_run_task_sleuth_root_follows_into_run_meta(self) -> None:
        """run_meta 的 kb_digest / kb_source_commit 跟随 --sleuth-root，runner_commit 取运行器所在仓库。"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "kb-source"
            (src / "knowledge" / "inference").mkdir(parents=True)
            (src / "knowledge" / "inference" / "a.yaml").write_text("id: A\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(src), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(src), "add", "."], check=True)
            env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
            }
            subprocess.run(["git", "-C", str(src), "commit", "-q", "-m", "init"], env=env, check=True)
            head = subprocess.run(
                ["git", "-C", str(src), "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8",
                errors="replace", check=True,
            ).stdout.strip()
            out_dir = tmp / "run"
            proc = _run(
                [str(RUN_TASK), "run", "--task", "inference-sleuth-vs-bare", "--arm", "bare", "--backend", "mock",
                 "--ids", "vllm-ascend-8427", "--sleuth-root", str(src), "--out-dir", str(out_dir)]
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["kb_source_commit"], head)
            self.assertEqual(meta["sleuth_commit"], head)  # 别名同值
            self.assertEqual(meta["runner_commit"], runner.git_head(ROOT))
            self.assertNotEqual(meta["runner_commit"], head)
            self.assertEqual(meta["kb_digest"], asof.kb_digest(src))
            self.assertNotEqual(meta["kb_digest"], asof.kb_digest(ROOT))
            rec = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["run_meta_sha256"], runner.meta_sha256(meta))  # 后处理写回的 meta 就是记录引用的那份

    def test_compare_allow_different_runner_flag(self) -> None:
        """compare 默认拒绝两侧 runner_commit 不同；--allow-different-runner 放行并标 cross_runner。"""
        flag_names = {a.option_strings[0] for a in run_task.build_parser()._subparsers._group_actions[0].choices["compare"]._actions}  # noqa: SLF001
        self.assertIn("--allow-different-runner", flag_names)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base, cand = tmp / "base", tmp / "cand"
            _write_run(base, "inference-v1", _meta("inference-v1", arm="bare", runner_commit="1" * 40), variant="base")
            _write_run(cand, "inference-v1", _meta("inference-v1", arm="full", runner_commit="2" * 40), variant="candidate")
            argv = [str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)]
            rejected = _run(argv)
            self.assertEqual(rejected.returncode, 2, rejected.stderr)
            self.assertIn("runner_commit differs", rejected.stderr)
            self.assertIn("baseline=" + "1" * 40, rejected.stderr)
            self.assertIn("candidate=" + "2" * 40, rejected.stderr)
            self.assertFalse((cand / "compare-base-cand.json").exists())
            allowed = _run([*argv, "--allow-different-runner"])
            self.assertEqual(allowed.returncode, 0, msg=allowed.stderr)
            lines = allowed.stdout.splitlines()
            self.assertIn("cross_runner=true", lines[0])
            payload = json.loads("\n".join(lines[3:]))
            self.assertTrue(payload["cross_runner"])
            self.assertEqual(payload["runner_commit_pair"], ["1" * 40, "2" * 40])
            self.assertEqual(payload["kb_source_commit_pair"], ["c" * 40, "c" * 40])
            self.assertTrue((cand / "compare-base-cand.json").is_file())

    def test_aggregate_dimensions_separates_applicable_recorded_and_failed(self) -> None:
        def _score(dim: str, *, applicable: bool, recorded: bool, measurement: str, value: object, flags: list[str] | None = None) -> dict:
            return {
                "dimension": dim,
                "scorer": dim,
                "scorer_version": "v1",
                "value": value,
                "applicable": applicable,
                "recorded": recorded,
                "measurement": measurement,
                "flags": flags or [],
                "detail": {},
            }

        scored = {
            "c1": [_score("evidence", applicable=False, recorded=False, measurement="valid", value=None)],
            "c2": [_score("usage", applicable=True, recorded=False, measurement="valid", value=None)],
            "c3": [_score("correctness", applicable=True, recorded=True, measurement="measurement_failed", value=None, flags=["judge_error"])],
            "c4": [_score("correctness", applicable=True, recorded=True, measurement="valid", value=1.0)],
            "c5": [_score("correctness", applicable=True, recorded=True, measurement="valid", value=0.0, flags=["blank"])],
        }
        dims = run_task._aggregate_dimensions(scored)
        evidence = dims["evidence"]
        self.assertEqual(evidence["applicable"], 0)
        self.assertEqual(evidence["not_applicable"], 1)
        self.assertEqual(evidence["recorded"], 0)
        self.assertEqual(evidence["not_recorded"], 0)
        self.assertEqual(evidence["denominator"], 0)
        self.assertIsNone(evidence["rate"])
        self.assertIsNone(evidence["mean"])
        usage = dims["usage"]
        self.assertEqual(usage["applicable"], 1)
        self.assertEqual(usage["recorded"], 0)
        self.assertEqual(usage["not_recorded"], 1)
        self.assertEqual(usage["denominator"], 0)
        self.assertIsNone(usage["rate"])
        self.assertIsNone(usage["mean"])
        correctness = dims["correctness"]
        self.assertEqual(correctness["n"], 3)
        self.assertEqual(correctness["measurement_failed"], 1)
        self.assertEqual(correctness["denominator"], 2)
        self.assertEqual(correctness["successes"], 1)
        self.assertEqual(correctness["rate"], 0.5)
        self.assertEqual(correctness["wilson_ci95"], stats.wilson_ci95(1, 2))
        self.assertEqual(correctness["flags"], {"judge_error": 1, "blank": 1})

    def test_measurement_failed_cannot_be_flipped_back_to_valid(self) -> None:
        scores = run_task._call_case_scorers(
            [{"dimension": "correctness", "name": "field_scene", "version": "field-scene-v2"}],
            case_id="c1",
            answer="x",
            trace_path=None,
            truth={},
            sandbox_root=None,
            arm="bare",
            run_meta={},
            native={"passed": True},
            backend_kind="mock",
            initial_measurement="measurement_failed",
        )
        self.assertEqual(scores[0]["measurement"], "measurement_failed")
        dims = run_task._aggregate_dimensions({"c1": scores})
        self.assertEqual(dims["correctness"]["denominator"], 0)
        self.assertEqual(dims["correctness"]["measurement_failed"], 1)

    def test_add_dimension_only_needs_three_places(self) -> None:
        fixture_name = "tmp_fixture_dim"
        scorer_path = ROOT / "scripts" / "eval_bench" / "scorers" / f"{fixture_name}.py"
        self.assertFalse(scorer_path.exists())
        scorer_source = """
'''合成维度夹具：验证加维度只改三处。'''
from eval_bench.scorers import ScoreInput, ScoreRecord

DIMENSION = "fixture_dim"
SCORER_VERSION = "fixture-v1"
REQUIRES_TRACE = False


def score(inp: ScoreInput) -> ScoreRecord:
    return ScoreRecord(
        dimension=DIMENSION,
        scorer="tmp_fixture_dim",
        scorer_version=SCORER_VERSION,
        value=0.5,
        applicable=True,
        recorded=True,
        measurement="valid",
        flags=["fixture_flag"],
        detail={
            "case_id": inp.case_id,
            "arm": inp.arm,
            "backend_kind": inp.backend_kind,
            "native_keys": sorted(inp.native.keys()),
        },
    )
"""
        scorer_path.write_text(scorer_source, encoding="utf-8")
        try:
            importlib.invalidate_caches()
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                tests_root = tmp / "tests"
                tests_root.mkdir()
                # 第二处：评分器测试文件（预检只检查存在）
                (tests_root / "test_scorer_field_scene.py").write_text("", encoding="utf-8")
                (tests_root / "test_scorer_evidence.py").write_text("", encoding="utf-8")
                (tests_root / "test_scorer_compliance.py").write_text("", encoding="utf-8")
                (tests_root / "test_scorer_usage.py").write_text("", encoding="utf-8")
                (tests_root / "test_scorer_evidence.py").write_text("", encoding="utf-8")
                (tests_root / "test_scorer_compliance.py").write_text("", encoding="utf-8")
                (tests_root / f"test_scorer_{fixture_name}.py").write_text("", encoding="utf-8")
                pack_dir = tmp / "pack"
                shutil.copytree(ROOT / "eval" / "bench" / "field-scene-v1", pack_dir)
                manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
                task = manifest["tasks"][0]
                # 第三处：任务声明加一行
                task["scorers"].append(
                    {"dimension": "fixture_dim", "name": fixture_name, "version": "fixture-v1"}
                )
                (pack_dir / "manifest.json").write_text(
                    json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
                )
                out_dir = tmp / "out"
                proc = _run(
                    [
                        str(RUN_TASK), "run", "--task", task["id"], "--arm", "bare",
                        "--pack-dir", str(pack_dir), "--tests-root", str(tests_root),
                        "--backend", "mock", "--out-dir", str(out_dir),
                    ]
                )
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)
                dim_lines = (out_dir / "dimension_scores.jsonl").read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(dim_lines), 4)
                for line in dim_lines:
                    entry = json.loads(line)
                    names = {s["scorer"]: s for s in entry["scores"]}
                    self.assertIn(fixture_name, names)
                    self.assertEqual(names[fixture_name]["value"], 0.5)
                    self.assertIn("fixture_flag", names[fixture_name]["flags"])
                    self.assertEqual(names[fixture_name]["detail"]["backend_kind"], "mock")
                    self.assertIn("passed", names[fixture_name]["detail"]["native_keys"])
                summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
                fixture_dim = summary["dimensions"]["fixture_dim"]
                self.assertEqual(fixture_dim["n"], 4)
                self.assertEqual(fixture_dim["applicable"], 4)
                self.assertEqual(fixture_dim["recorded"], 4)
                self.assertEqual(fixture_dim["denominator"], 4)
                self.assertEqual(fixture_dim["mean"], 0.5)
                self.assertEqual(fixture_dim["flags"], {"fixture_flag": 4})
                self.assertIn("correctness", summary["dimensions"])
                self.assertIn(
                    {"name": fixture_name, "version": "fixture-v1"},
                    fixture_dim["scorers"],
                )
        finally:
            importlib.invalidate_caches()
            sys.modules.pop(f"eval_bench.scorers.{fixture_name}", None)
            if hasattr(scorers, fixture_name):
                delattr(scorers, fixture_name)
            scorer_path.unlink(missing_ok=True)
            importlib.invalidate_caches()

    def test_field_scene_compare_requires_persistent_out_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base = tmp / "temp-run-a"
            cand = tmp / "temp-run-b"
            for run in (base, cand):
                (run / "cases" / "c1").mkdir(parents=True)
                (run / "cases" / "c1" / "score.json").write_text(json.dumps({"passed": True}), encoding="utf-8")
                (run / "summary.json").write_text(json.dumps({"n": 1}), encoding="utf-8")
                (run / "results.json").write_text("{}", encoding="utf-8")
            proc = _run([str(RUN_TASK), "compare", "--baseline", str(base), "--candidate", str(cand)])
            self.assertEqual(proc.returncode, 2)
            self.assertIn("persistent --out-dir", proc.stderr)


if __name__ == "__main__":
    unittest.main()
