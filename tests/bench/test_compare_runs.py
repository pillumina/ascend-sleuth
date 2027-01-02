"""eval_bench.stats.compare_runs：环境结构、后端/采样、逐题 env 与 unknown 规则。

另覆盖守卫 2 / 守卫 3 在 `tasks.compare_network_policy` / `compare_budget_params` 与 `run_task compare` 里的落地：
`not_applicable` 对 `kernel-isolated` 可比；任一 cmd 侧 `open` 或字段缺失以退出码 2 退出；`kernel-isolated` 对
`audit-enforced` 以退出码 2 退出；预算两侧都声明且不同以退出码 2 退出，一侧缺省可比。

比较键拆开「知识库版本」与「运行器版本」（`RunnerVersionSplitTest`）：`kb_digest` 与 `strip_set_sha256` 是强制键；
`runner_commit` 不是对照键，两侧不同默认以退出码 2 退出，`--allow-different-runner` 放行并标 `cross_runner`；
旧运行只有 `sleuth_commit` 时回退当 `runner_commit` 与 `kb_source_commit`。
"""

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import asof, run_task, stats, tasks

PACKS = [
    ROOT / "eval" / "bench" / "inference-v1",
    ROOT / "eval" / "bench" / "pr-lookup-v1",
    ROOT / "eval" / "bench" / "expert-qa-v1",
    ROOT / "eval" / "bench" / "field-scene-v1",
]
BASE_TASK = tasks.load_tasks(PACKS[0])[0]
COMMIT = "c" * 40


def _meta(
    task: dict | None = None,
    *,
    arm: str = "full",
    env_arm: dict | None = None,
    **overrides: object,
) -> dict[str, object]:
    sch = task or BASE_TASK
    meta: dict[str, object] = {
        "dataset": sch["dataset"],
        "case_ids_sha256": "a" * 64,
        "env_arm": copy.deepcopy(env_arm if env_arm is not None else sch["env"][arm]),
        "scorers": tasks.scorer_summaries(sch),
        "model_id": "model-x",
        "contestant_backend": "cmd",
        "contestant_backend_model": "model-x",
        "temperature": 0.0,
        "seed": None,
        "judge_models": [],
        # 当前 runner 写的身份字段：kb_digest / strip_set_sha256 是强制键，三个提交号只作溯源（sleuth_commit 是别名）。
        "sleuth_commit": COMMIT,
        "kb_source_commit": COMMIT,
        "runner_commit": COMMIT,
        "kb_digest": "d" * 64,
        "strip_set_sha256": "s" * 64,
        "arm": arm,
        "sandbox": "none",
        "task_fingerprint": tasks.task_fingerprint(sch),
        "network_policy": "kernel-isolated",
        "reasoning_effort": None,
        "max_tokens": None,
    }
    meta.update(overrides)
    return meta


class CompareRunsTest(unittest.TestCase):
    def test_real_manifest_env_declarations_validate_and_arms_pass(self) -> None:
        for pack in PACKS:
            task = tasks.load_tasks(pack)[0]
            for arm, env in task["env"].items():
                self.assertTrue(stats.env_structure_valid(env), f"{pack.name}/{arm}: {env}")
            arms = list(task["arms"])
            for i, base_arm in enumerate(arms):
                for cand_arm in arms[i + 1 :]:
                    baseline = _meta(task, arm=base_arm, sandbox="none")
                    candidate = _meta(task, arm=cand_arm, sandbox="asof")
                    check = stats.compare_runs(baseline, candidate, task_decl=task)
                    self.assertTrue(check["ok"], f"{pack.name}: {base_arm} vs {cand_arm}: {check}")
                    self.assertTrue(check["same_backend"])
                    self.assertFalse(check["cross_backend"])
                    self.assertEqual(check["sandbox_pair"], ("none", "asof"))
                    self.assertIn("sampling_pair", check)

    def test_bare_against_kb_only_and_full_pass_with_real_three_arm_decl(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        for other in ("kb-only", "full"):
            baseline = _meta(task, arm="bare")
            candidate = _meta(task, arm=other)
            self.assertNotEqual(baseline["env_arm"], candidate["env_arm"])
            check = stats.compare_runs(baseline, candidate, task_decl=task)
            self.assertTrue(check["ok"], check)

    def test_same_backend_sampling_difference_rejected(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        baseline = _meta(task, arm="bare", temperature=0.0, seed=None)
        cand_temp = _meta(task, arm="full", temperature=0.5, seed=None)
        check = stats.compare_runs(baseline, cand_temp, task_decl=task)
        self.assertFalse(check["ok"])
        self.assertIn("temperature", check["differing_keys"])
        cand_seed = _meta(task, arm="full", temperature=0.0, seed=7)
        check = stats.compare_runs(baseline, cand_seed, task_decl=task)
        self.assertFalse(check["ok"])
        self.assertIn("seed", check["differing_keys"])

    def test_cross_backend_sampling_not_rejected_but_marked(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        baseline = _meta(
            task, arm="bare", contestant_backend="openai-api", model_id="m1",
            temperature=0.0, seed=None,
        )
        candidate = _meta(
            task, arm="full", contestant_backend="cmd", model_id="m1",
            temperature=None, seed=None,
        )
        check = stats.compare_runs(baseline, candidate, task_decl=task)
        self.assertTrue(check["ok"], check)
        self.assertFalse(check["same_backend"])
        self.assertTrue(check["cross_backend"])
        self.assertEqual(check["sampling_pair"][0]["contestant_backend"], "openai-api")
        self.assertEqual(check["sampling_pair"][0]["temperature"], 0.0)
        self.assertEqual(check["sampling_pair"][1]["contestant_backend"], "cmd")
        self.assertIsNone(check["sampling_pair"][1]["temperature"])
        # model_id must still be identical across backends
        other_model = _meta(
            task, arm="full", contestant_backend="cmd", model_id="m2", temperature=None, seed=None
        )
        self.assertFalse(stats.compare_runs(baseline, other_model, task_decl=task)["ok"])

    def test_cross_backend_missing_temperature_or_seed_still_rejected(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        baseline = _meta(task, arm="bare", contestant_backend="openai-api", model_id="m")
        for missing in ("temperature", "seed"):
            cand = _meta(task, arm="full", contestant_backend="cmd", model_id="m", temperature=None)
            del cand[missing]
            check = stats.compare_runs(baseline, cand, task_decl=task)
            self.assertFalse(check["ok"], missing)
            self.assertIn(missing, check["differing_keys"], check)

    def test_env_structure_and_declaration_mismatches_rejected(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        baseline = _meta(task, arm="bare")
        # key set differs
        cand_env = dict(task["env"]["full"])
        cand_env.pop("budget")
        check = stats.compare_runs(baseline, _meta(task, arm="full", env_arm=cand_env), task_decl=task)
        self.assertFalse(check["ok"])
        self.assertIn("env_arm", check["differing_keys"])
        # invalid enum value
        cand_env = dict(task["env"]["full"])
        cand_env["kb_mode"] = "bogus"
        check = stats.compare_runs(baseline, _meta(task, arm="full", env_arm=cand_env), task_decl=task)
        self.assertFalse(check["ok"])
        self.assertIn("env_arm", check["differing_keys"])
        # structurally valid but not the declared env for that arm
        cand_env = dict(task["env"]["full"])
        cand_env["kb_mode"] = "asof-git"
        check = stats.compare_runs(baseline, _meta(task, arm="full", env_arm=cand_env), task_decl=task)
        self.assertFalse(check["ok"])
        self.assertIn("env_arm", check["differing_keys"])
        # budget: null is legal (bare)
        self.assertTrue(stats.compare_runs(_meta(task, arm="bare"), _meta(task, arm="full"), task_decl=task)["ok"])

    def test_arm_same_and_mock_and_unknown_rejected(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        baseline = _meta(task, arm="bare")
        self.assertIn("arm", stats.compare_runs(baseline, _meta(task, arm="bare"), task_decl=task)["differing_keys"])
        mock_meta = _meta(task, arm="full", contestant_backend="mock")
        self.assertIn(
            "contestant_backend",
            stats.compare_runs(baseline, mock_meta, task_decl=task)["differing_keys"],
        )
        for key in (
            "dataset",
            "case_ids_sha256",
            "env_arm",
            "scorers",
            "model_id",
            "contestant_backend",
            "judge_models",
            "kb_digest",
            "strip_set_sha256",
            "task_fingerprint",
            "arm",
        ):
            cand = _meta(task, arm="full")
            del cand[key]
            check = stats.compare_runs(baseline, cand, task_decl=task)
            self.assertFalse(check["ok"], key)
            self.assertIn(key, check["differing_keys"], f"{key}: {check}")
        # sleuth_commit 只是 kb_source_commit 的别名：新键齐全时缺它不影响比较。
        cand = _meta(task, arm="full")
        del cand["sleuth_commit"]
        self.assertTrue(stats.compare_runs(baseline, cand, task_decl=task)["ok"])
        # 缺 runner_commit 与 kb_source_commit 的任一个，回退到 sleuth_commit 后仍可比。
        for key in ("runner_commit", "kb_source_commit"):
            cand = _meta(task, arm="full")
            del cand[key]
            self.assertTrue(stats.compare_runs(baseline, cand, task_decl=task)["ok"], key)
        # 三个提交号都没有：运行器版本无法溯源，拒绝。
        cand = _meta(task, arm="full")
        for key in ("runner_commit", "kb_source_commit", "sleuth_commit"):
            del cand[key]
        check = stats.compare_runs(baseline, cand, task_decl=task)
        self.assertFalse(check["ok"])
        self.assertIn("runner_commit", check["differing_keys"])
        self.assertFalse(check["cross_runner"])
        # no alias guessing: contestant_backend_model alone does not satisfy model_id
        cand = _meta(task, arm="full", model_id="unknown")
        check = stats.compare_runs(baseline, cand, task_decl=task)
        self.assertFalse(check["ok"])
        self.assertIn("model_id", check["differing_keys"])
        self.assertIn("contestant_backend_model", baseline)

    def test_dataset_case_scorers_judges_versions_fingerprint_rejected(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        baseline = _meta(task, arm="bare")
        cases = {
            "dataset": _meta(task, arm="full", dataset="pr-lookup-v1"),
            "case_ids_sha256": _meta(task, arm="full", case_ids_sha256="f" * 64),
            "scorers": _meta(task, arm="full", scorers=[{"name": "inference_resolve", "version": "other"}]),
            "model_id": _meta(task, arm="full", model_id="other-model"),
            "judge_models": _meta(task, arm="full", judge_models=["judge-a"]),
            "kb_digest": _meta(task, arm="full", kb_digest="2" * 64),
            "task_fingerprint": _meta(task, arm="full", task_fingerprint="0" * 64),
        }
        for key, cand in cases.items():
            check = stats.compare_runs(baseline, cand, task_decl=task)
            self.assertFalse(check["ok"], key)
            self.assertIn(key, check["differing_keys"], f"{key}: {check}")
        # strip_set_sha256 的相等只在两侧都剥离时校验（bare 的清单是结构性空集），基线换成 kb-only。
        check = stats.compare_runs(
            _meta(task, arm="kb-only"), _meta(task, arm="full", strip_set_sha256="3" * 64), task_decl=task
        )
        self.assertFalse(check["ok"])
        self.assertIn("strip_set_sha256", check["differing_keys"])

    def test_structural_not_applicable_values_are_not_unknown_and_missing_seed_judges_reject(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        baseline = _meta(task, arm="bare", judge_models=[], seed=None, kb_digest="d" * 64)
        candidate = _meta(task, arm="full", judge_models=[], seed=None, kb_digest="d" * 64)
        self.assertTrue(stats.compare_runs(baseline, candidate, task_decl=task)["ok"])
        for key in ("seed", "judge_models"):
            cand = _meta(task, arm="full")
            del cand[key]
            check = stats.compare_runs(baseline, cand, task_decl=task)
            self.assertFalse(check["ok"])
            self.assertIn(key, check["differing_keys"])
        # explicit null seed/temperature are not sent (structural), missing key is unknown
        self.assertTrue(
            stats.compare_runs(
                _meta(task, arm="bare", temperature=None, seed=None),
                _meta(task, arm="full", temperature=None, seed=None),
                task_decl=task,
            )["ok"]
        )

    def test_task_decl_fingerprint_is_verified_when_provided(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        fp = tasks.task_fingerprint(task)
        baseline = _meta(task, arm="bare", task_fingerprint=fp)
        candidate = _meta(task, arm="full", task_fingerprint=fp)
        self.assertTrue(stats.compare_runs(baseline, candidate, task_decl=task)["ok"])
        changed = copy.deepcopy(task)
        changed["subset"] = "all"
        check = stats.compare_runs(baseline, candidate, task_decl=changed)
        self.assertFalse(check["ok"])
        self.assertIn("task_fingerprint", check["differing_keys"])

    def test_validate_record_envs_strict_when_enabled(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        good = [
            {"case_id": "c1", "arm": "bare", "env": copy.deepcopy(task["env"]["bare"])},
            {"case_id": "c2", "arm": "full", "env": copy.deepcopy(task["env"]["full"])},
        ]
        res = stats.validate_record_envs(good, task)
        self.assertTrue(res["enabled"])
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["checked"], 2)
        bad_env = copy.deepcopy(good)
        bad_env[1]["env"]["kb_mode"] = "asof-git"
        res = stats.validate_record_envs(bad_env, task)
        self.assertFalse(res["ok"])
        self.assertEqual(res["mismatches"][0]["reason"], "env_mismatch")
        missing_env = [{"case_id": "c1", "arm": "bare"}]
        res = stats.validate_record_envs(missing_env, task)
        self.assertFalse(res["ok"])
        self.assertEqual(res["mismatches"][0]["reason"], "missing_env")
        missing_arm = [{"case_id": "c1", "env": copy.deepcopy(task["env"]["bare"])}]
        res = stats.validate_record_envs(missing_arm, task)
        self.assertFalse(res["ok"])
        self.assertEqual(res["mismatches"][0]["reason"], "missing_arm")
        res = stats.validate_record_envs(good, None)
        self.assertFalse(res["ok"])
        self.assertTrue(all(m["reason"] == "task_decl_missing" for m in res["mismatches"]))
        res = stats.validate_record_envs(
            [{"case_id": "c1", "arm": "bare", "env": copy.deepcopy(task["env"]["bare"])}],
            task,
            expected_arm="full",
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["mismatches"][0]["reason"], "arm_mismatch")


def _write_inference_run(run_dir: Path, meta: dict) -> None:
    """一份可被 compare 读取的 inference-v1 运行目录：run_meta.json 加一行 results.jsonl。"""
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    rec = {
        "id": "vllm-ascend-8427", "arm": meta["arm"], "env": meta["env_arm"], "measurement": "valid", "flags": [],
        "outcome": {"resolved": True, "measurement": "valid", "flags": []},
    }
    (run_dir / "results.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")


def _run_compare(argv: list[str]) -> tuple[int, str, str]:
    """在进程内跑 run_task compare，返回 (退出码, stdout, stderr)。"""
    import contextlib
    import io

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = run_task.main(argv)
    return code, out.getvalue(), err.getvalue()


class NetworkPolicyAndBudgetMatrixTest(unittest.TestCase):
    """守卫 2（network_policy 矩阵）与守卫 3（预算参数规则）。"""

    NA, KERNEL, AUDIT, OPEN = "not_applicable", "kernel-isolated", "audit-enforced", "open"

    def _api(self, arm: str = "bare", **overrides) -> dict:
        overrides.setdefault("network_policy", self.NA)
        return _meta(arm=arm, contestant_backend="openai-api", temperature=0.0, **overrides)

    def test_not_applicable_compares_with_isolated_cmd_sides(self) -> None:
        for policy in (self.KERNEL, self.AUDIT):
            base, cand = self._api(), _meta(arm="full", network_policy=policy)
            self.assertTrue(stats.compare_runs(base, cand, task_decl=BASE_TASK)["ok"])  # 对照键本身不受影响
            self.assertEqual(tasks.compare_network_policy(base, cand), [], policy)
            self.assertEqual(tasks.compare_network_policy(cand, base), [], policy)  # 方向无关
        self.assertEqual(tasks.compare_network_policy(_meta(arm="bare"), _meta(arm="full")), [])
        self.assertEqual(tasks.compare_budget_params(self._api(), _meta(arm="full")), [])

    def test_open_or_missing_cmd_side_is_rejected(self) -> None:
        base = self._api()
        open_cand = _meta(arm="full", network_policy=self.OPEN)
        reasons = tasks.compare_network_policy(base, open_cand)
        self.assertTrue(any("network_policy=open" in r for r in reasons), reasons)
        for missing in (base, open_cand, _meta(arm="full")):
            broken = dict(missing)
            broken.pop("network_policy")
            reasons = tasks.compare_network_policy(base, broken)
            self.assertTrue(any("missing" in r for r in reasons), reasons)
        missing_base = self._api()
        missing_base.pop("network_policy")
        self.assertTrue(tasks.compare_network_policy(missing_base, _meta(arm="full")))
        invalid = _meta(arm="full", network_policy="bogus")
        self.assertTrue(tasks.compare_network_policy(base, invalid))
        wrong_api = self._api(network_policy=self.KERNEL)
        self.assertTrue(any("not_applicable" in r for r in tasks.compare_network_policy(wrong_api, _meta(arm="full"))))

    def test_two_cmd_sides_need_same_isolation(self) -> None:
        base = _meta(arm="kb-only", network_policy=self.KERNEL)
        self.assertEqual(tasks.compare_network_policy(base, _meta(arm="full", network_policy=self.KERNEL)), [])
        reasons = tasks.compare_network_policy(base, _meta(arm="full", network_policy=self.AUDIT))
        self.assertTrue(any("different isolation" in r for r in reasons), reasons)
        reasons = tasks.compare_network_policy(base, _meta(arm="full", network_policy=self.OPEN))
        self.assertTrue(any("network_policy=open" in r for r in reasons), reasons)
        self.assertTrue(tasks.compare_network_policy(_meta(arm="kb-only", network_policy=self.OPEN), _meta(arm="full", network_policy=self.OPEN)))

    def test_budget_params_only_checked_when_both_declared(self) -> None:
        base = _meta(arm="bare")
        self.assertEqual(tasks.compare_budget_params(base, _meta(arm="full")), [])  # 两侧都 null
        self.assertEqual(tasks.compare_budget_params(base, _meta(arm="full", reasoning_effort="low", max_tokens=4096)), [])  # 一侧缺省
        self.assertEqual(
            tasks.compare_budget_params(_meta(arm="bare", reasoning_effort="low"), _meta(arm="full", reasoning_effort="low", max_tokens=None)), []
        )
        self.assertEqual(
            tasks.compare_budget_params(_meta(arm="bare", reasoning_effort="low", max_tokens=1024), _meta(arm="full", reasoning_effort="low", max_tokens=1024)), []
        )
        reasons = tasks.compare_budget_params(_meta(arm="bare", reasoning_effort="low"), _meta(arm="full", reasoning_effort="high"))
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn("reasoning_effort differs", reasons[0])
        reasons = tasks.compare_budget_params(_meta(arm="bare", max_tokens=1024), _meta(arm="full", max_tokens=2048))
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn("max_tokens differs", reasons[0])
        reasons = tasks.compare_budget_params(_meta(arm="bare", reasoning_effort="low", max_tokens=1), _meta(arm="full", reasoning_effort="high", max_tokens=2))
        self.assertEqual(len(reasons), 2, reasons)
        for bad in ("", "  ", 3, True):
            reasons = tasks.compare_budget_params(_meta(arm="bare", reasoning_effort=bad), _meta(arm="full"))
            self.assertTrue(any("invalid value" in r for r in reasons), repr(bad))
        for bad in (0, -5, "1024", True):
            reasons = tasks.compare_budget_params(_meta(arm="bare", max_tokens=bad), _meta(arm="full"))
            self.assertTrue(any("invalid value" in r for r in reasons), repr(bad))
        # 缺键等同缺省
        no_key = _meta(arm="full", reasoning_effort="low")
        del no_key["reasoning_effort"]
        self.assertEqual(tasks.compare_budget_params(_meta(arm="bare", reasoning_effort="low"), no_key), [])

    def _write_inference_run(self, run_dir: Path, meta: dict) -> None:
        _write_inference_run(run_dir, meta)

    @staticmethod
    def _compare(argv: list[str]) -> tuple[int, str, str]:
        return _run_compare(argv)

    def test_run_task_compare_enforces_matrix_and_reports_pairs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base_dir, cand_dir = tmp / "bare", tmp / "full"
            self._write_inference_run(base_dir, self._api())
            self._write_inference_run(cand_dir, _meta(arm="full", network_policy=self.KERNEL, reasoning_effort="low", max_tokens=4096))
            code, out, err = self._compare(["compare", "--baseline", str(base_dir), "--candidate", str(cand_dir)])
            self.assertEqual(code, 0, err)
            payload = json.loads((cand_dir / f"compare-{base_dir.name}-{cand_dir.name}.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["network_policy_pair"], [self.NA, self.KERNEL])
            self.assertEqual(payload["budget_pair"], {"reasoning_effort": [None, "low"], "max_tokens": [None, 4096]})
            # open 一侧退 2 并打印原因
            bad_dir = tmp / "open"
            self._write_inference_run(bad_dir, _meta(arm="full", network_policy=self.OPEN))
            code, out, err = self._compare(["compare", "--baseline", str(base_dir), "--candidate", str(bad_dir)])
            self.assertEqual(code, 2)
            self.assertIn("network_policy=open", err)
            # 两侧都声明预算且不同退 2
            budget_dir = tmp / "budget"
            self._write_inference_run(tmp / "bare2", self._api(reasoning_effort="high"))
            self._write_inference_run(budget_dir, _meta(arm="full", network_policy=self.KERNEL, reasoning_effort="low"))
            code, out, err = self._compare(["compare", "--baseline", str(tmp / "bare2"), "--candidate", str(budget_dir)])
            self.assertEqual(code, 2)
            self.assertIn("reasoning_effort differs", err)
            # 字段缺失（旧运行）退 2
            old_dir = tmp / "old"
            old_meta = _meta(arm="full")
            old_meta.pop("network_policy")
            self._write_inference_run(old_dir, old_meta)
            code, out, err = self._compare(["compare", "--baseline", str(base_dir), "--candidate", str(old_dir)])
            self.assertEqual(code, 2)
            self.assertIn("network_policy missing", err)
            # 两个 cmd 侧隔离强度不同退 2
            audit_dir = tmp / "audit"
            self._write_inference_run(audit_dir, _meta(arm="full", network_policy=self.AUDIT))
            self._write_inference_run(tmp / "kernel", _meta(arm="kb-only", network_policy=self.KERNEL))
            code, out, err = self._compare(["compare", "--baseline", str(tmp / "kernel"), "--candidate", str(audit_dir)])
            self.assertEqual(code, 2)
            self.assertIn("different isolation", err)


class RunnerVersionSplitTest(unittest.TestCase):
    """比较键拆开「知识库版本」与「运行器版本」：kb_digest / strip_set_sha256 强制相等，runner_commit 只作门禁。"""

    R1, R2 = "1" * 40, "2" * 40
    K1, K2 = "a" * 40, "b" * 40

    def test_a_different_runner_rejected_by_default_and_allowed_with_flag(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        base = _meta(task, arm="bare", runner_commit=self.R1, kb_source_commit=self.K1)
        cand = _meta(task, arm="full", runner_commit=self.R2, kb_source_commit=self.K2)
        self.assertEqual(base["kb_digest"], cand["kb_digest"])
        self.assertEqual(base["strip_set_sha256"], cand["strip_set_sha256"])
        check = stats.compare_runs(base, cand, task_decl=task)
        self.assertFalse(check["ok"])
        self.assertEqual(check["differing_keys"], ["runner_commit"])
        self.assertTrue(check["cross_runner"])
        self.assertEqual(check["runner_commit_pair"], (self.R1, self.R2))
        self.assertEqual(check["kb_source_commit_pair"], (self.K1, self.K2))
        allowed = stats.compare_runs(base, cand, task_decl=task, allow_different_runner=True)
        self.assertTrue(allowed["ok"], allowed)
        self.assertEqual(allowed["differing_keys"], [])
        self.assertTrue(allowed["cross_runner"])
        self.assertEqual(allowed["runner_commit_pair"], (self.R1, self.R2))
        self.assertEqual(allowed["kb_source_commit_pair"], (self.K1, self.K2))
        # 同一运行器、不同知识库来源提交：kb_digest 相同就可比，kb_source_commit 只是溯源。
        same_runner = stats.compare_runs(
            _meta(task, arm="bare", runner_commit=self.R1, kb_source_commit=self.K1),
            _meta(task, arm="full", runner_commit=self.R1, kb_source_commit=self.K2),
            task_decl=task,
        )
        self.assertTrue(same_runner["ok"], same_runner)
        self.assertFalse(same_runner["cross_runner"])
        self.assertEqual(same_runner["kb_source_commit_pair"], (self.K1, self.K2))

    def test_b_kb_digest_or_strip_set_mismatch_rejected_even_with_flag(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]
        # kb_digest 任何两侧都强制相等（bare 也记源检出摘要）。
        base = _meta(task, arm="bare", runner_commit=self.R1)
        for cand_value in ("9" * 64, None):
            cand = _meta(task, arm="full", runner_commit=self.R2, kb_digest=cand_value)
            rejected = stats.compare_runs(base, cand, task_decl=task)
            self.assertFalse(rejected["ok"], f"kb_digest={cand_value!r}")
            self.assertIn("kb_digest", rejected["differing_keys"])
            still = stats.compare_runs(base, cand, task_decl=task, allow_different_runner=True)
            self.assertFalse(still["ok"], f"kb_digest={cand_value!r} with --allow-different-runner")
            self.assertIn("kb_digest", still["differing_keys"])
            self.assertNotIn("runner_commit", still["differing_keys"])  # 放行只免除运行器这一道
        # strip_set_sha256：两侧都 stage 剥离后的知识库（kb-only 对 full）时强制相等，放行也不例外。
        kb_base = _meta(task, arm="kb-only", runner_commit=self.R1)
        for cand_value in ("9" * 64, None):
            cand = _meta(task, arm="full", runner_commit=self.R2, strip_set_sha256=cand_value)
            rejected = stats.compare_runs(kb_base, cand, task_decl=task)
            self.assertFalse(rejected["ok"], f"strip_set_sha256={cand_value!r}")
            self.assertIn("strip_set_sha256", rejected["differing_keys"])
            self.assertTrue(rejected["strip_set_enforced"])
            still = stats.compare_runs(kb_base, cand, task_decl=task, allow_different_runner=True)
            self.assertFalse(still["ok"], f"strip_set_sha256={cand_value!r} with --allow-different-runner")
            self.assertIn("strip_set_sha256", still["differing_keys"])
            self.assertNotIn("runner_commit", still["differing_keys"])
            missing = _meta(task, arm="full", runner_commit=self.R2)
            del missing["strip_set_sha256"]
            still = stats.compare_runs(kb_base, missing, task_decl=task, allow_different_runner=True)
            self.assertFalse(still["ok"], "strip_set_sha256 missing with --allow-different-runner")
            self.assertIn("strip_set_sha256", still["differing_keys"])
        # bare 的清单是结构性空集：bare 对 full 的 strip_set_sha256 必然不同，记录并排但不拒绝。
        bare_base = _meta(task, arm="bare", runner_commit=self.R1, strip_set_sha256=asof.strip_set_sha256())
        full_cand = _meta(task, arm="full", runner_commit=self.R2, strip_set_sha256="7" * 64)
        check = stats.compare_runs(bare_base, full_cand, task_decl=task, allow_different_runner=True)
        self.assertTrue(check["ok"], check)
        self.assertFalse(check["strip_set_enforced"])
        self.assertEqual(check["strip_set_pair"], (asof.strip_set_sha256(), "7" * 64))
        # 但 bare 侧缺这个键仍是 unknown，照常拒绝。
        bare_missing = _meta(task, arm="bare")
        del bare_missing["strip_set_sha256"]
        rejected = stats.compare_runs(bare_missing, full_cand, task_decl=task, allow_different_runner=True)
        self.assertFalse(rejected["ok"])
        self.assertIn("strip_set_sha256", rejected["differing_keys"])
        # 放行不免除其他键：模型不同照样拒绝。
        other_model = stats.compare_runs(
            base,
            _meta(task, arm="full", runner_commit=self.R2, model_id="other"),
            task_decl=task,
            allow_different_runner=True,
        )
        self.assertFalse(other_model["ok"])
        self.assertIn("model_id", other_model["differing_keys"])
        # runner_commit 任一侧 unknown：放行开关也救不了，无法溯源。
        unknown = _meta(task, arm="full")
        for key in ("runner_commit", "sleuth_commit"):
            del unknown[key]
        still = stats.compare_runs(base, unknown, task_decl=task, allow_different_runner=True)
        self.assertFalse(still["ok"])
        self.assertIn("runner_commit", still["differing_keys"])
        self.assertFalse(still["cross_runner"])

    def test_c_old_runs_with_only_sleuth_commit_fall_back(self) -> None:
        task = tasks.load_tasks(PACKS[0])[0]

        def _old(commit: str, arm: str) -> dict:
            meta = _meta(task, arm=arm, sleuth_commit=commit)
            del meta["kb_source_commit"]
            del meta["runner_commit"]
            return meta

        same = stats.compare_runs(_old(COMMIT, "bare"), _old(COMMIT, "full"), task_decl=task)
        self.assertTrue(same["ok"], same)
        self.assertFalse(same["cross_runner"])
        self.assertEqual(same["runner_commit_pair"], (COMMIT, COMMIT))
        self.assertEqual(same["kb_source_commit_pair"], (COMMIT, COMMIT))
        diff = stats.compare_runs(_old(COMMIT, "bare"), _old(self.R2, "full"), task_decl=task)
        self.assertFalse(diff["ok"])
        self.assertTrue(diff["cross_runner"])
        self.assertEqual(diff["runner_commit_pair"], (COMMIT, self.R2))
        allowed = stats.compare_runs(_old(COMMIT, "bare"), _old(self.R2, "full"), task_decl=task, allow_different_runner=True)
        self.assertTrue(allowed["ok"], allowed)
        self.assertTrue(allowed["cross_runner"])
        self.assertEqual(allowed["kb_source_commit_pair"], (COMMIT, self.R2))
        # 新旧混合：新运行的 runner_commit 对旧运行的 sleuth_commit。
        mixed = stats.compare_runs(
            _old(COMMIT, "bare"), _meta(task, arm="full", runner_commit=self.R2), task_decl=task
        )
        self.assertFalse(mixed["ok"])
        self.assertTrue(mixed["cross_runner"])
        self.assertTrue(
            stats.compare_runs(
                _old(COMMIT, "bare"),
                _meta(task, arm="full", runner_commit=COMMIT, kb_source_commit=self.K2),
                task_decl=task,
            )["ok"]
        )

    def test_run_task_compare_runner_gate_and_cross_runner_output(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base_dir, cand_dir = tmp / "bare", tmp / "full"
            _write_inference_run(base_dir, _meta(arm="bare", runner_commit=self.R1, kb_source_commit=self.K1))
            _write_inference_run(cand_dir, _meta(arm="full", runner_commit=self.R2, kb_source_commit=self.K2))
            argv = ["compare", "--baseline", str(base_dir), "--candidate", str(cand_dir)]
            code, out, err = _run_compare(argv)
            self.assertEqual(code, 2, err)
            self.assertIn("runner_commit differs", err)
            self.assertIn(f"baseline={self.R1}", err)
            self.assertIn(f"candidate={self.R2}", err)
            self.assertIn(f"kb_source_commit baseline={self.K1}", err)
            self.assertIn(f"candidate={self.K2}", err)
            self.assertIn("--allow-different-runner", err)
            self.assertFalse((cand_dir / "compare-bare-full.json").exists())

            code, out, err = _run_compare([*argv, "--allow-different-runner"])
            self.assertEqual(code, 0, err)
            lines = out.splitlines()
            self.assertIn("cross_runner=true", lines[0])
            self.assertIn(f"runner_commit={self.R1}", lines[1])
            self.assertIn(f"kb_source_commit={self.K1}", lines[1])
            self.assertIn(f"runner_commit={self.R2}", lines[2])
            self.assertIn(f"kb_source_commit={self.K2}", lines[2])
            payload = json.loads("\n".join(lines[3:]))
            self.assertTrue(payload["cross_runner"])
            self.assertEqual(payload["runner_commit_pair"], [self.R1, self.R2])
            self.assertEqual(payload["kb_source_commit_pair"], [self.K1, self.K2])
            saved = json.loads((cand_dir / "compare-bare-full.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["cross_runner"])
            self.assertEqual(saved["runner_commit_pair"], [self.R1, self.R2])

            # 放行不免除 kb_digest：改坏候选的 kb_digest 仍以退出码 2 退出，不写结果文件。
            bad = _meta(arm="full", runner_commit=self.R2, kb_source_commit=self.K2, kb_digest="9" * 64)
            _write_inference_run(cand_dir, bad)
            code, out, err = _run_compare([*argv, "--allow-different-runner"])
            self.assertEqual(code, 2, err)
            self.assertIn("kb_digest", err)
            self.assertNotIn("runner_commit differs", err)
            self.assertEqual(
                json.loads((cand_dir / "compare-bare-full.json").read_text(encoding="utf-8"))["cross_runner"], True
            )  # 上一次放行的结果文件未被覆盖

    def test_run_task_compare_same_runner_by_default_has_no_cross_runner_output(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base_dir, cand_dir = tmp / "bare", tmp / "full"
            _write_inference_run(base_dir, _meta(arm="bare"))
            _write_inference_run(cand_dir, _meta(arm="full"))
            code, out, err = _run_compare(["compare", "--baseline", str(base_dir), "--candidate", str(cand_dir)])
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertFalse(payload["cross_runner"])
            self.assertEqual(payload["runner_commit_pair"], [COMMIT, COMMIT])
            self.assertEqual(payload["kb_source_commit_pair"], [COMMIT, COMMIT])
            self.assertNotIn("cross_runner=true", out)  # 只有放行时才打印提示行，默认输出形状不变


if __name__ == "__main__":
    unittest.main()
