"""eval_bench.stats.compare_runs：环境结构、后端/采样、逐题 env 与 unknown 规则。"""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import stats, tasks

PACKS = [
    ROOT / "eval" / "bench" / "inference-v1",
    ROOT / "eval" / "bench" / "pr-lookup-v1",
    ROOT / "eval" / "bench" / "expert-qa-v1",
    ROOT / "eval" / "bench" / "field-scene-v1",
]
BASE_TASK = tasks.load_tasks(PACKS[0])[0]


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
        "sleuth_commit": "c" * 40,
        "kb_digest": "d" * 64,
        "arm": arm,
        "sandbox": "none",
        "task_fingerprint": tasks.task_fingerprint(sch),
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
            "sleuth_commit",
            "kb_digest",
            "task_fingerprint",
            "arm",
        ):
            cand = _meta(task, arm="full")
            del cand[key]
            check = stats.compare_runs(baseline, cand, task_decl=task)
            self.assertFalse(check["ok"], key)
            self.assertIn(key, check["differing_keys"], f"{key}: {check}")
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
            "sleuth_commit": _meta(task, arm="full", sleuth_commit="1" * 40),
            "kb_digest": _meta(task, arm="full", kb_digest="2" * 64),
            "task_fingerprint": _meta(task, arm="full", task_fingerprint="0" * 64),
        }
        for key, cand in cases.items():
            check = stats.compare_runs(baseline, cand, task_decl=task)
            self.assertFalse(check["ok"], key)
            self.assertIn(key, check["differing_keys"], f"{key}: {check}")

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


if __name__ == "__main__":
    unittest.main()
