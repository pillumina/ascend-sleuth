"""ReAPO 工具协议、隔离、断点续跑和三组实验的合成检查。"""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.cli import main  # noqa: E402
from evolve.experiment_spec import ArmSpec, ExperimentSpec  # noqa: E402
from evolve.loops import Budget, LoopError, get_loop, restore_loop  # noqa: E402
from evolve.loops.reapo import ReapoLoop  # noqa: E402
from evolve.recipes import get_recipe  # noqa: E402


def reply(loop, **result):
    action = loop.next_action()
    loop.apply(action, {"action_id": action["action_id"], **result})
    return action


def tool(loop, name, **args):
    action = reply(loop, tool=name, **args)
    if action["kind"] != "optimize":
        raise AssertionError(action)


def score(loop, *scores, **fields):
    for value in scores:
        action = reply(loop, score=value, **fields)
        if action["kind"] != "evaluate":
            raise AssertionError(action)


class ReapoTest(unittest.TestCase):
    def test_plugin_and_recipe(self):
        recipe = get_recipe("reapo-default", ROOT)
        self.assertEqual(recipe.loop, "reapo")
        spec = get_loop(recipe.loop)
        self.assertEqual(spec.required_roles, ("train",))
        loop = spec.factory({"seed_text": "seed", "data": {"train": ["a"]},
                             "optimizer_model": "fixture", "seed": 29})
        self.assertEqual(loop.next_action()["skill"], "seed")
        score(loop, 0)
        action = loop.next_action()
        self.assertEqual((action["kind"], action["model"], action["seed"]),
                         ("optimize", "fixture", 29))
        self.assertEqual(action["observation"]["score"], 0)

    def test_feedback_only_for_allowed_failures(self):
        loop = ReapoLoop("seed", ["partial", "failed", "good"], failure_limit=1)
        score(loop, 0.5, 0, 1, feedback="divergence", expected="gold",
              actual="observed", trace="tool call")
        tool(loop, "scores")
        self.assertEqual(loop.observation["scores"], {"partial": 0.5, "failed": 0, "good": 1})
        tool(loop, "failures")
        self.assertEqual(loop.observation["failures"], [{
            "sample_id": "failed", "score": 0, "feedback": "divergence",
            "expected": "gold", "actual": "observed",
        }])
        for denied in ("dev-id", "test-id", "../raw-trace", "partial", "good", ["failed"]):
            tool(loop, "trace", sample_id=denied)
            self.assertIn("outside", loop.observation["error"])
        tool(loop, "trace", sample_id="failed")
        self.assertEqual(loop.observation["trace"], "tool call")
        self.assertNotIn("tool call", json.dumps(loop.result()))

    def test_feedback_modes_do_not_persist_excluded_fields(self):
        for mode, expected_fields in (("scores", {"sample_id", "score"}),
                                      ("feedback", {"sample_id", "score", "feedback"})):
            with self.subTest(mode=mode):
                loop = ReapoLoop("seed", ["a"], feedback_mode=mode)
                score(loop, 0, feedback="hint", expected="gold", trace="trace text")
                tool(loop, "failures")
                self.assertEqual(set(loop.observation["failures"][0]), expected_fields)
                tool(loop, "trace", sample_id="a")
                self.assertIsNone(loop.observation["trace"])
                self.assertNotIn("gold", json.dumps(loop.to_dict()))

    def test_lineage_checkpoint_rollback_and_best(self):
        loop = ReapoLoop("seed", ["a", "b"], rounds=4)
        score(loop, 0, 0)
        tool(loop, "inspect")
        self.assertEqual(loop.observation["text"], "seed")
        tool(loop, "revise", text="v1", reason="generalize the checks")
        self.assertEqual(loop.active, "c1")
        self.assertEqual(loop.result()["best_id"], "seed")
        action = loop.next_action()
        resumed = restore_loop("reapo", json.loads(json.dumps(loop.to_dict())))
        self.assertEqual(resumed.next_action(), action)
        with self.assertRaisesRegex(LoopError, "action_id"):
            resumed.apply(action, {"action_id": "different-run:1", "tool": "evaluate"})
        self.assertEqual(resumed.next_action(), action)
        resumed.apply(action, {"action_id": action["action_id"], "tool": "evaluate"})
        score(resumed, 1, 0.75)
        tool(resumed, "rollback", candidate_id="seed")
        self.assertEqual(resumed.active, "seed")
        tool(resumed, "inspect")
        self.assertEqual(resumed.observation["text"], "seed")
        tool(resumed, "revise", text="v2", reason="use a different general strategy")
        tool(resumed, "evaluate")
        score(resumed, 0.5, 1)
        tool(resumed, "rollback", candidate_id="c1")
        self.assertIn("ancestor", resumed.observation["error"])
        tool(resumed, "finish")
        result = resumed.result()
        self.assertEqual((result["active_id"], result["best_id"], result["best_skill"]),
                         ("c2", "c1", "v1"))
        self.assertEqual(result["best_score"], 0.875)
        self.assertEqual([item["parent"] for item in result["candidates"]], [None, "seed", "seed"])
        self.assertEqual(resumed.next_action()["reason"], "optimizer_finished")

    def test_regression_rolls_back_and_round_limit_stops(self):
        loop = ReapoLoop("seed", ["a"], rounds=1, rollback_policy="on_regression")
        score(loop, 0.7)
        tool(loop, "revise", text="regressive", reason="test a rule")
        tool(loop, "evaluate")
        score(loop, 0.4)
        self.assertEqual(loop.active, "seed")
        self.assertEqual(loop.observation["restored"], "seed")
        self.assertEqual(loop.result()["best_id"], "seed")
        self.assertEqual(loop.next_action()["reason"], "rounds")

    def test_rollout_and_worker_budget(self):
        short = ReapoLoop("seed", ["a", "b"], budget=Budget(target_runs=1))
        self.assertEqual(short.next_action()["reason"], "target_runs_budget")
        self.assertIsNone(short.result()["best_id"])
        loop = ReapoLoop("seed", ["a", "b"], budget=Budget(target_runs=3))
        score(loop, 0, 0)
        self.assertEqual(loop.next_action()["reason"], "target_runs_budget")
        self.assertEqual(loop.budget.spent("target_runs"), 2)
        loop = ReapoLoop("seed", ["a"], budget=Budget(target_runs=4, worker_calls=2))
        score(loop, 0)
        tool(loop, "revise", text="  seed ", reason="whitespace only")
        self.assertIn("must change", loop.observation["error"])
        tool(loop, "budget")
        self.assertEqual(loop.observation["remaining"]["worker_calls"], 0)
        self.assertEqual(loop.next_action()["reason"], "worker_calls_budget")
        self.assertEqual(loop.result()["best_id"], "seed")
        self.assertEqual(len(loop.candidates), 1)

    def test_token_budget_and_reported_execution_failure(self):
        loop = ReapoLoop("seed", ["a", "b"], budget=Budget(target_runs=4, tokens=10))
        with self.assertRaisesRegex(LoopError, "usage.tokens"):
            reply(loop, score=1)
        self.assertEqual(loop.budget.spent("target_runs"), 1)
        score(loop, 1, usage={"tokens": 12, "api_cost_usd": 0.01})
        self.assertEqual(loop.next_action()["reason"], "tokens_budget")
        self.assertIsNone(loop.result()["best_id"])
        self.assertEqual(loop.result()["measurements"]["tokens"], 12)
        loop = ReapoLoop("seed", ["a"], budget=Budget(target_runs=4, tokens=10))
        score(loop, 0, usage={"tokens": 1})
        tool(loop, "revise", text="v1", reason="trial", usage={"tokens": 1})
        tool(loop, "evaluate", usage={"tokens": 1})
        reply(loop, error="fixture timed out")
        self.assertEqual(loop.next_action()["reason"], "execution_error")
        self.assertEqual(loop.result()["best_id"], "seed")

    def test_recipe_and_experiment_reject_cross_role_search_inputs(self):
        loop_spec = get_loop("reapo")
        with self.assertRaisesRegex(LoopError, "only data.train"):
            loop_spec.factory({"seed_text": "seed", "data": {"train": ["a"], "test": ["c"]}})
        experiment = ExperimentSpec(id="isolation", target="skill", component="part",
                                    arms=[ArmSpec("reapo", "reapo", roles={"train": "dev"})],
                                    samples={"train": ["a"], "dev": ["b"]})
        with self.assertRaisesRegex(LoopError, "cannot map"):
            experiment.validate()
        experiment.arms[0].roles = {}
        experiment.arms.append(ArmSpec("gepa", "gepa", roles={"eval": "dev"}))
        with self.assertRaisesRegex(LoopError, "cannot be search input"):
            experiment.validate()


class ReapoCliTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)

    def run_cli(self, *args, error=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main([str(arg) for arg in args])
        if error:
            self.assertNotEqual(code, 0)
            self.assertIn(error, stderr.getvalue())
            return None
        self.assertEqual(code, 0, stderr.getvalue())
        return json.loads(stdout.getvalue())

    def write(self, name, payload):
        path = self.path / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_loop_apply_injects_pending_action_id(self):
        state = self.path / "loop.json"
        cfg = self.write("loop.yaml", {"seed_text": "seed",
                                       "data": {"train": ["mock-a"]}})
        self.run_cli("loop", "init", "--recipe", "reapo-default",
                     "--config", cfg, "--state", state, "--root", ROOT)
        action = self.run_cli("loop", "next", "--state", state)
        self.assertEqual(action["kind"], "evaluate")
        self.run_cli("loop", "apply", "--state", state, "--score", "0.5")

    def test_arms_apply_evaluate_gets_action_id(self):
        state = self.path / "arms.json"
        spec = self.write("spec.json", {
            "id": "reapo-arms-action",
            "target": "skill",
            "component": "diagnose.routing_hints",
            "composition": "parallel",
            "primary_arm": "reapo",
            "eval_role": "eval",
            "seed_text": "seed",
            "samples": {"train": ["mock-train"], "eval": ["mock-eval"]},
            "arms": [{"name": "reapo", "loop": "reapo",
                      "budget": {"target_runs": 2}}],
        })
        self.run_cli("experiment", "arms", "init", "--state", state,
                     "--root", ROOT, "--spec", spec)
        action = self.run_cli("experiment", "arms", "next", "--state", state)
        self.assertEqual(action["action"]["kind"], "evaluate")
        self.run_cli("experiment", "arms", "apply", "--state", state,
                     "--score", "0.5")

    def test_single_loop_apply_and_protected_pool(self):
        state = self.path / "loop.json"
        seed_cfg = {"seed_text": "seed", "data": {"train": ["19562"]}}
        cfg = self.write("loop.yaml", seed_cfg)
        init = ("loop", "init", "--recipe", "reapo-default", "--config", cfg,
                "--state", state, "--root", ROOT)
        for alias in ("19562", "VLLM-ASC-19562", "LOCAL-VLLM-PROJECT-VLLM-ASCEND-19562",
                      "vllm-ascend-19562"):
            self.write("loop.yaml", {**seed_cfg, "data": {"train": [alias]}})
            self.run_cli(*init, error="protected sample")
        self.write("loop.yaml", {"seed_text": "seed", "data": {"train": ["mock-a"]}})
        self.run_cli(*init)
        evaluate = self.run_cli("loop", "next", "--state", state)
        result = self.write("result.json", {"action_id": evaluate["action_id"], "score": 0.5})
        self.run_cli("loop", "apply", "--state", state, "--result-file", result)
        optimize = self.run_cli("loop", "next", "--state", state)
        self.assertEqual(optimize["observation"]["score"], 0.5)
        self.write("result.json", {"action_id": optimize["action_id"], "tool": "finish"})
        self.run_cli("loop", "apply", "--state", state, "--kind", "optimize", "--result-file", result)
        self.assertEqual(self.run_cli("loop", "next", "--state", state)["reason"], "optimizer_finished")

    def test_three_arm_fixture_uses_common_holdback_without_feedback_to_optimizer(self):
        state = self.path / "arms.json"
        base = ("experiment", "arms")
        # 每轮换 id：搜索记录按 (experiment_id, run_id) 去重，固定 id 会撞上一次测试的记录。
        raw = yaml.safe_load((ROOT / "examples" / "rsi-gepa-reapo.yaml")
                             .read_text(encoding="utf-8"))
        raw["id"] = "gepa-vs-reapo-" + uuid4().hex[:8]
        spec_path = self.path / "spec.yaml"
        spec_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
                             encoding="utf-8")
        self.run_cli(*base, "init", "--state", state, "--root", ROOT,
                     "--spec", spec_path)
        worker_tools = iter([
            {"tool": "failures"},
            {"tool": "revise", "text": "ReAPO revision", "reason": "general correction"},
            {"tool": "evaluate"}, {"tool": "finish"},
        ])
        for _ in range(55):
            pending = self.run_cli(*base, "next", "--state", state)
            if pending.get("kind") == "stop":
                break
            action = pending["action"]
            if action["kind"] == "optimize":
                self.assertNotIn("mock-dev", json.dumps(action))
                value = next(worker_tools)
            elif action["kind"] == "reflect":
                self.assertTrue(all(row["sample_id"].startswith("mock-train") for row in action["failures"]))
                value = {"text": "GEPA revision"}
            elif pending.get("eval"):
                self.assertTrue(action["sample_id"].startswith("mock-dev"))
                value = {"score": 0.25}
            else:
                self.assertTrue(action["sample_id"].startswith("mock-train"))
                value = {"score": int(action["candidate_id"] != "seed"), "feedback": "common evidence"}
            value["usage"] = {"tokens": 1, "api_cost_usd": 0.001}
            if "action_id" in action:
                value["action_id"] = action["action_id"]
            result_file = self.write("result.json", value)
            self.run_cli(*base, "apply", "--state", state, "--result-file", result_file)
        else:
            self.fail("experiment did not stop")
        from evolve.store import open_store
        store_path = ROOT / ".s2-replay" / "evolve"
        before = len(open_store(store_path).read()) if store_path.exists() else 0
        for _ in range(2):
            result = self.run_cli(*base, "result", "--state", state, "--no-record")
            self.assertTrue(result["done"])
        after = len(open_store(store_path).read()) if store_path.exists() else 0
        self.assertEqual(after, before, "只读检查三组结果不应向工作台记录库写入实验")
        rows = result["arms"]
        self.assertEqual([row["arm"] for row in rows], ["control", "gepa", "reapo"])
        self.assertEqual([row["best_score"] for row in rows], [0, 1, 1])
        self.assertEqual([row["eval_score"] for row in rows], [0.25] * 3)
        self.assertEqual([row["measurements"]["evaluation_rollouts"] for row in rows], [3, 6, 6])
        self.assertEqual([row["measurements"]["optimizer_calls"] for row in rows], [0, 1, 4])
        self.assertEqual([row["measurements"]["tokens"] for row in rows], [3, 7, 10])
        self.assertEqual([row["eval_measurements"]["tokens"] for row in rows], [2] * 3)
