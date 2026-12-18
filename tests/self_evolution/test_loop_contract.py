# -*- coding: utf-8 -*-
"""循环层契约：快照、预算、决策记录、注册表与两个新家族的最小实现。"""

import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.loops import (Budget, DecisionLog, LoopError, Snapshot,  # noqa: E402
                         get_loop, loop_ids, restore_loop, validate_action)
from evolve.loops.registry import param_help_gaps  # noqa: E402
from evolve.recipes import load_recipes  # noqa: E402
from evolve.loops.baseline import BaselineLoop  # noqa: E402
from evolve.loops.gepa import GepaSession  # noqa: E402
from evolve.loops.loo import AuditUnit, LooAudit  # noqa: E402
from evolve.loops.proposal import ProposalLoop  # noqa: E402
from evolve.loops.rrsi import RrsiLoop, edit_budget  # noqa: E402
from evolve.loops.skillopt import SkillOptLoop  # noqa: E402
from evolve.proposal_engine import (GepaPolicy, ProposalArchive,  # noqa: E402
                                    ProposalEngine)


class ToyPopulation:
    """群体演化家族的最小实现：评估 -> 交叉 -> 再评估。"""

    id = "toy_population"

    def __init__(self, seed, samples, population=3):
        self.samples = list(samples)
        self.population = population
        self.candidates = [Snapshot.from_text("seed", seed)]
        self.pending_crossover = False

    def next_action(self):
        for candidate in self.candidates:
            missing = [sid for sid in self.samples if sid not in candidate.scores]
            if missing:
                return {"kind": "evaluate", "candidate_id": candidate.id,
                        "sample_id": missing[0]}
        if len(self.candidates) >= self.population:
            return {"kind": "stop", "reason": "population"}
        self.pending_crossover = True
        return {"kind": "crossover", "parent_a": self.candidates[0].id,
                "parent_b": self.candidates[-1].id}

    def apply(self, action, result):
        kind = action["kind"]
        if kind == "evaluate":
            for candidate in self.candidates:
                if candidate.id == action["candidate_id"]:
                    candidate.scores[action["sample_id"]] = float(result["score"])
                    return
            raise LoopError("unknown candidate")
        if kind == "crossover":
            if not self.pending_crossover:
                raise LoopError("no crossover pending")
            self.pending_crossover = False
            self.candidates.append(Snapshot.from_text(
                f"c{len(self.candidates)}", result["text"],
                parent=action["parent_a"],
            ))
            return
        raise LoopError(f"unsupported action {kind!r}")

    def result(self):
        return {"loop": self.id, "candidates": len(self.candidates)}

    def to_dict(self):
        return {"state_schema": "toy-population-v1",
                "samples": list(self.samples), "population": self.population,
                "candidates": [c.to_dict() for c in self.candidates]}

    @classmethod
    def from_dict(cls, data):
        loop = cls("seed", data["samples"], data["population"])
        loop.candidates = [Snapshot.from_dict(item) for item in data["candidates"]]
        return loop


class ToyAllocation:
    """多保真分配家族的最小实现：先粗筛一半，再对幸存者深评。"""

    id = "toy_allocation"

    def __init__(self, candidates, samples):
        self.samples = list(samples)
        self.all_candidates = [Snapshot.from_text(cid, cid) for cid in candidates]
        self.active = list(self.all_candidates)
        self.stage = 1
        self.evaluated = []

    def next_action(self):
        for candidate in self.active:
            if "s1" not in candidate.scores:
                return {"kind": "evaluate", "candidate_id": candidate.id,
                        "sample_id": "s1"}
        if self.stage == 1:
            self.active = sorted(self.active, key=lambda c: -c.scores["s1"])[:2]
            self.stage = 2
        for candidate in self.active:
            if "s2" not in candidate.scores:
                return {"kind": "evaluate", "candidate_id": candidate.id,
                        "sample_id": "s2"}
        return {"kind": "stop", "reason": "allocation_complete"}

    def apply(self, action, result):
        for candidate in self.all_candidates:
            if candidate.id == action["candidate_id"]:
                candidate.scores[action["sample_id"]] = float(result["score"])
                self.evaluated.append((candidate.id, action["sample_id"]))
                return
        raise LoopError("unknown candidate")

    def result(self):
        return {"loop": self.id, "evaluated": list(self.evaluated),
                "survivors": [c.id for c in self.active]}

    def to_dict(self):
        return {"state_schema": "toy-allocation-v1",
                "active": [c.id for c in self.active], "stage": self.stage}


def drive(loop, scorer, limit=100):
    for _ in range(limit):
        action = loop.next_action()
        if action.get("kind") == "stop":
            return action
        loop.apply(action, scorer(action))
    raise AssertionError("loop did not stop")


class SnapshotTest(unittest.TestCase):
    def test_text_and_files_are_exclusive(self):
        with self.assertRaises(LoopError):
            Snapshot(id="x")
        with self.assertRaises(LoopError):
            Snapshot(id="x", text="a", files={"a.md": "a"})

    def test_files_digest_is_stable(self):
        one = Snapshot(id="x", files={"b.md": "B", "a.md": "A"})
        two = Snapshot(id="y", files={"a.md": "A", "b.md": "B"})
        self.assertEqual(one.digest(), two.digest())
        self.assertEqual(one.content(), {"b.md": "B", "a.md": "A"})

    def test_legacy_skill_field_is_read(self):
        snapshot = Snapshot.from_dict({"id": "seed", "skill": "text"})
        self.assertEqual(snapshot.text, "text")
        self.assertEqual(snapshot.skill, "text")


class BudgetTest(unittest.TestCase):
    def test_limits_and_stop_reason(self):
        budget = Budget(target_runs=2)
        self.assertTrue(budget.can_spend("target_runs"))
        budget.spend("target_runs", 2)
        self.assertFalse(budget.can_spend("target_runs"))
        self.assertEqual(budget.stop_reason(), "target_runs_budget")
        with self.assertRaises(LoopError):
            budget.spend("target_runs")

    def test_roundtrip(self):
        budget = Budget(target_runs=3, worker_calls=2, used={"target_runs": 1})
        self.assertEqual(Budget.from_dict(budget.to_dict()).to_dict(), budget.to_dict())

    def test_unknown_kind_rejected(self):
        with self.assertRaises(LoopError):
            Budget(target_runs=1).spend("rounds")


class DecisionLogTest(unittest.TestCase):
    def test_append_and_read(self):
        with tempfile.TemporaryDirectory() as td:
            log = DecisionLog(Path(td) / "decisions.jsonl")
            log.record("skillopt", "fast", run="r1", candidate="c1",
                       score=0.8, baseline=0.6, accepted=True, reason="dev")
            rows = log.read()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["loop"], "skillopt")
            self.assertTrue(rows[0]["accepted"])

    def test_missing_fields_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            log = DecisionLog(Path(td) / "d.jsonl")
            with self.assertRaises(LoopError):
                log.append({"kind": "fast"})


class RegistryTest(unittest.TestCase):
    def test_param_help_matches_each_loop(self):
        for loop_id in loop_ids():
            spec = get_loop(loop_id).validate()
            self.assertEqual(spec.params.keys(), spec.param_help.keys())
        spec = get_loop("gepa")
        for help_map in ({}, dict(spec.param_help, extra={}),
                         dict(spec.param_help, population={"label": " "}),
                         dict(spec.param_help, population={"label": "数量", "description": "用途"})):
            with self.assertRaisesRegex(LoopError, "gepa: .*param_help"):
                replace(spec, param_help=help_map).validate()

    def test_builtin_param_help_has_units_examples_and_enum_coverage(self):
        total = 0
        for loop_id in loop_ids():
            spec = get_loop(loop_id).validate()
            self.assertEqual(param_help_gaps(spec), [], loop_id)
            for key, info in spec.param_help.items():
                total += 1
                self.assertTrue(info.get("unit"), f"{loop_id}.{key} unit")
                self.assertTrue(info.get("example"), f"{loop_id}.{key} example")
                if isinstance(spec.params[key], str) and spec.params[key]:
                    if not info.get("freeform"):
                        self.assertIn(spec.params[key], info.get("values", {}),
                                      f"{loop_id}.{key} default explained")
                if isinstance(spec.params[key], (list, tuple)):
                    for item in spec.params[key]:
                        self.assertIn(item, info.get("values", {}),
                                      f"{loop_id}.{key} list default explained")
        self.assertEqual(total, 40)
        self.assertEqual(get_loop("reapo").param_help["optimizer_model"].get("freeform"), True)
        self.assertEqual(len(get_loop("gepa").param_help["select_stage"]["values"]), 3)

    def test_param_help_metadata_rejects_empty_or_unexplained_enum_values(self):
        gepa = get_loop("gepa")
        population = dict(gepa.param_help["population"])
        for broken in (dict(population, unit=""), dict(population, unit="  "),
                       dict(population, freeform="yes"), dict(population, values=[]),
                       dict(population, values={}), dict(population, values={"4": " "}),
                       dict(population, example="")):
            with self.assertRaisesRegex(LoopError, "gepa: .*param_help"):
                replace(gepa, param_help=dict(gepa.param_help, population=broken)).validate()
        stage = dict(gepa.param_help["select_stage"])
        with self.assertRaisesRegex(LoopError, "gepa: .*select_stage.*values"):
            replace(gepa, param_help=dict(gepa.param_help, select_stage=dict(stage, values={
                "select.best": "只留均分最高", "select.none": "不继续选",
            }))).validate()
        rrsi = get_loop("rrsi")
        components = dict(rrsi.param_help["components"])
        with self.assertRaisesRegex(LoopError, "rrsi: .*components.*values"):
            replace(rrsi, param_help=dict(rrsi.param_help, components=dict(components, values={
                "prompt": "只解释提示词",
            }))).validate()
        damaged = replace(gepa, param_help=dict(gepa.param_help, population=dict(population, unit="")))
        self.assertIn("gepa.population.unit", param_help_gaps(damaged))



    def test_all_registered_loops_validate(self):
        self.assertIn("gepa", loop_ids())
        self.assertIn("skillopt", loop_ids())
        self.assertIn("rrsi", loop_ids())
        for loop_id in loop_ids():
            get_loop(loop_id).validate()
        with self.assertRaises(LoopError):
            get_loop("nope")

    def test_registry_metadata_and_recipe_completeness(self):
        schemas = {}
        for loop_id in loop_ids():
            spec = get_loop(loop_id)
            self.assertTrue(spec.state_schema, loop_id)
            self.assertNotIn(spec.state_schema, schemas, loop_id)
            schemas[spec.state_schema] = loop_id
        recipes = load_recipes(ROOT)
        for recipe in recipes.values():
            self.assertIn(recipe.loop, loop_ids(), recipe.id)
        search_ids = {loop_id for loop_id in loop_ids()
                      if get_loop(loop_id).kind == "search"}
        missing = search_ids - {recipe.loop for recipe in recipes.values()}
        self.assertFalse(missing, "search loop 缺 recipe: " + sorted(missing).__repr__())

    def test_action_validation_uses_loop_spec(self):
        spec = get_loop("skillopt")
        validate_action({"kind": "evaluate", "candidate_id": "c", "sample_id": "s",
                         "phase": "dev", "skill": "x"}, spec)
        with self.assertRaises(LoopError):
            validate_action({"kind": "merge", "candidate_id": "c"}, spec)
        with self.assertRaises(LoopError):
            validate_action({"kind": "unknown"}, spec)

    def test_restore_roundtrip(self):
        gepa = GepaSession("seed", ["s1"], max_metric_calls=4, population=2)
        action = gepa.next_action()
        gepa.apply(action, {"score": 0.0})
        restored = restore_loop("gepa", gepa.to_dict())
        self.assertEqual(restored.calls, 1)

        loo = LooAudit([AuditUnit(id="u1")], ["s1"], max_audit_calls=4)
        action = loo.next_action()
        loo.apply(action, {"score": 0.5})
        restored = restore_loop("loo", loo.to_dict())
        self.assertEqual(restored.calls, 1)

        baseline = BaselineLoop("seed", ["s1"])
        action = baseline.next_action()
        baseline.apply(action, {"score": 0.5})
        restored = restore_loop("baseline", baseline.to_dict())
        self.assertEqual(restored.calls, 1)

        skillopt = SkillOptLoop("seed", ["s1"], ["d1"], epochs=1, batch_size=1)
        restored = restore_loop("skillopt", skillopt.to_dict())
        self.assertEqual(restored.result()["best_id"], "seed")

        rrsi = RrsiLoop("seed", ["s1", "s2"], rounds=1, candidates=1,
                        noise_trials=1, noise_band=0.0)
        rrsi.apply(rrsi.next_action(), {"score": 0.5})
        restored = restore_loop("rrsi", rrsi.to_dict())
        self.assertEqual(restored.budget.spent("target_runs"), 1)


class ConformanceTest(unittest.TestCase):
    def test_gepa_apply_protocol(self):
        loop = GepaSession("seed", ["s1"], max_metric_calls=4, population=2)
        action = loop.next_action()
        loop.apply(action, {"score": 0.0, "feedback": "miss"})
        action = loop.next_action()
        self.assertEqual(action["kind"], "reflect")
        loop.apply(action, {"text": "better"})
        self.assertEqual(loop.candidates[-1].parent, "seed")
        self.assertEqual(loop.calls, 1)

    def test_baseline_exact_budget_completes(self):
        loop = BaselineLoop("seed", ["s1", "s2"], budget=Budget(target_runs=2))
        action = drive(loop, lambda a: {"score": 0.5})
        self.assertEqual(action["reason"], "baseline_control")
        self.assertEqual(loop.calls, 2)

    def test_loo_apply_protocol(self):
        loop = LooAudit([AuditUnit(id="u1")], ["s1"], max_audit_calls=4)
        action = loop.next_action()
        loop.apply(action, {"score": 0.5})
        self.assertEqual(loop.result()["calls"], 1)

    def test_proposal_search_runs_on_contract(self):
        with tempfile.TemporaryDirectory() as td:
            engine = ProposalEngine(ProposalArchive(Path(td) / "proposals.jsonl"))
            loop = ProposalLoop(engine, ["s1"], max_rounds=1, population=2,
                                policy=GepaPolicy())
            action = loop.next_action()
            self.assertEqual(action["kind"], "reflect")
            loop.apply(action, {"drafts": [{
                "target_kind": "skill",
                "target_component": "diagnose.knowledge_usage",
                "summary": "只载筛出的候选",
                "change": {"files": ["skills/diagnose/SKILL.md"], "diff": "+ x"},
                "expected": "读取量下降", "risk": "低", "rollback": "恢复",
            }]})
            action = loop.next_action()
            self.assertEqual(action["kind"], "evaluate")
            loop.apply(action, {"scores": {"s1": 1.0}})
            self.assertEqual(loop.next_action()["kind"], "stop")
            self.assertEqual(loop.result()["evaluations"], 1)

    def test_population_family_runs_on_contract(self):
        loop = ToyPopulation("seed", ["s1"], population=2)
        action = drive(loop, lambda a: {"score": 1.0, "text": "child"})
        self.assertEqual(action["reason"], "population")
        self.assertEqual(len(loop.candidates), 2)
        self.assertEqual(loop.candidates[-1].parent, "seed")

    def test_allocation_family_schedules_subsets(self):
        loop = ToyAllocation(["c0", "c1", "c2", "c3"], ["s1", "s2"])
        scores = {"c0": 0.9, "c1": 0.8, "c2": 0.1, "c3": 0.2}
        action = drive(loop, lambda a: {"score": scores[a["candidate_id"]]})
        self.assertEqual(action["reason"], "allocation_complete")
        deep = [item for item in loop.evaluated if item[1] == "s2"]
        self.assertEqual(deep, [("c0", "s2"), ("c1", "s2")])
        self.assertEqual(loop.result()["survivors"], ["c0", "c1"])


class RrsiTest(unittest.TestCase):
    """RRSI 循环的确定性走查：加深预算、筛查、噪声带与成本规则各拦一次。"""

    def _loop(self, **options):
        values = dict(rounds=2, candidates=1, noise_trials=1, noise_band=0.0,
                      b_min=1, b_max=2)
        values.update(options)
        return RrsiLoop("seed text", ["s1", "s2"], **values)

    def _drive(self, loop, score_of, screen=None, tokens_of=None):
        for _ in range(200):
            action = loop.next_action()
            kind = action["kind"]
            if kind == "stop":
                return action
            if kind == "evaluate":
                tokens = (tokens_of or (lambda cid: 100))(action["candidate_id"])
                result = {"score": score_of(action["candidate_id"], action["sample_id"]),
                          "tokens": tokens}
            elif kind == "propose":
                result = {"text": f"text {action['candidate_id']}",
                          "edits": [{"component": "prompt", "hypothesis": "只改提示词"}]}
            elif kind == "screen":
                result = screen(action) if screen else {"ok": True, "reason": ""}
            else:
                raise AssertionError(f"unexpected action {kind!r}")
            loop.apply(action, result)
        raise AssertionError("loop did not stop")

    def test_edit_budget_anneals_to_one(self):
        schedule = [edit_budget(t, 4, 1, 4) for t in range(5)]
        self.assertEqual(schedule[0], 4)
        self.assertEqual(schedule[-1], 1)
        self.assertEqual(schedule, sorted(schedule, reverse=True))
        self.assertEqual(edit_budget(0, 4, 1, 1), 1)
        self.assertEqual(edit_budget(9, 0, 2, 5), 5)

    def test_round_accepts_gain_above_floor(self):
        loop = self._loop()
        action = self._drive(
            loop, lambda cid, sid: 0.4 if cid == "seed" else 0.7)
        self.assertEqual(action["reason"], "complete")
        # 第二轮候选与现任同分：落在噪声带内，分数不给分，也没有新组件，故不采纳。
        self.assertEqual(loop.result()["accepted_rounds"], 1)
        self.assertEqual(loop.result()["best_id"], "t0c0")
        self.assertEqual(loop.budget.spent("target_runs"), 2 + 2 * 1 * 2)

    def test_cost_rule_blocks_expensive_gain(self):
        loop = self._loop(beta0=0.0, beta1=0.0)
        action = self._drive(loop, lambda cid, sid: 0.4 if cid == "seed" else 0.8,
                             tokens_of=lambda cid: 100 if cid == "seed" else 500)
        self.assertEqual(action["reason"], "complete")
        self.assertEqual(loop.result()["best_id"], "seed")
        self.assertTrue(any("cost change" in row["reason"] for row in loop.candidate_records))

    def test_cheap_gain_is_accepted(self):
        loop = self._loop()
        self._drive(loop, lambda cid, sid: 0.4 if cid == "seed" else 0.8,
                    tokens_of=lambda cid: 100 if cid == "seed" else 130)
        self.assertEqual(loop.result()["best_id"], "t0c0")

    def test_screen_rejection_skips_evaluation(self):
        loop = self._loop()
        action = self._drive(
            loop, lambda cid, sid: 0.4 if cid == "seed" else 0.9,
            screen=lambda item: {"ok": False, "reason": "写入了训练样本名"})
        self.assertEqual(action["reason"], "complete")
        self.assertEqual(loop.result()["best_id"], "seed")
        self.assertEqual(loop.result()["screened_out"], 2)
        self.assertEqual(loop.budget.spent("target_runs"), 2)
        self.assertEqual(loop.budget.spent("worker_calls"), 4)

    def test_propose_respects_edit_budget_and_component_vocabulary(self):
        loop = self._loop(b_min=1, b_max=1)
        loop.apply(loop.next_action(), {"score": 0.4})
        loop.apply(loop.next_action(), {"score": 0.4})
        action = loop.next_action()
        self.assertEqual(action["kind"], "propose")
        self.assertEqual(action["max_edits"], 1)
        with self.assertRaises(LoopError):
            loop.apply(action, {"text": "x", "edits": [
                {"component": "prompt"}, {"component": "prompt"}]})
        with self.assertRaises(LoopError):
            loop.apply(action, {"text": "x", "edits": [{"component": "nope"}]})
        loop.apply(action, {"text": "x", "edits": [{"component": "prompt"}]})
        self.assertEqual(loop.round_candidates[0]["id"], "t0c0")

    def test_restore_keeps_pending_seed(self):
        loop = self._loop()
        loop.apply(loop.next_action(), {"score": 0.5})
        restored = restore_loop("rrsi", loop.to_dict())
        self.assertEqual(restored.budget.spent("target_runs"), 1)
        self.assertEqual(restored.next_action()["kind"], "evaluate")


if __name__ == "__main__":
    unittest.main()
