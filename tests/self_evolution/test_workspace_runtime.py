"""Runtime contracts exercised through real ExperimentSession actions."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.experiment_session import ExperimentSession, ExperimentError, init_session
from evolve.experiment_spec import ExperimentSpec, ExperimentSpecError
from evolve.workspace.context import Workspace, WorkspaceError
from evolve.workspace.dataset import inspect_dataset
from evolve.workspace.datasets import read_dataset_file, _safe_files


def make_spec(**overrides):
    raw = {"id": "package-id", "target": "skill", "component": "skills/diagnose/SKILL.md",
           "seed_text": "seed\n", "seed": 7, "samples": {"eval": ["search"], "dev": ["held"]},
           "arms": [{"name": "A", "loop": "gepa", "params": {"population": 3, "seed": 7},
                     "budget": {"target_runs": 6}}], "eval_role": "dev",
           "mutation_scope": {"target": "skill", "component": "skills/diagnose/SKILL.md",
                              "region": "diagnose.routing_hints", "selection": None}}
    raw.update(overrides)
    return ExperimentSpec.from_dict(raw)


def drive(session):
    for _ in range(100):
        pending = session.next_action()
        if pending.get("kind") == "stop":
            return session.result()
        action = pending["action"]
        if action["kind"] == "evaluate":
            output = {"score": 0.25 if action["skill"].startswith("seed") else 0.75,
                      "feedback": "functional feedback", "usage": {"tokens": 2}}
        else:
            output = {"text": action["skill"] + "edit\n", "usage": {"tokens": 3}}
        session.apply(pending, output)
    raise AssertionError("session failed to terminate")


class RuntimeSessionTest(unittest.TestCase):
    def test_native_multigeneration_history_survives_roundtrip_and_run_identity(self):
        session = ExperimentSession(make_spec(), run_id="run-one")
        first = session.next_action()
        session.apply(first, {"score": 0.25, "feedback": "first", "usage": {"tokens": 2}})
        session = ExperimentSession.from_dict(session.to_dict())
        result = drive(session)
        arm = result["arms"][0]
        state = arm["loop_state"]
        self.assertEqual(state["run_id"], "run-one/A")
        self.assertEqual(state["seed"], 7)
        self.assertEqual(len(state["candidates"]), 3)
        self.assertEqual(state["candidates"][1]["parent"], "seed")
        self.assertEqual(state["candidates"][0]["feedback"]["search"], "first")
        self.assertTrue(arm["eval_independent"])
        self.assertEqual(len(arm["action_history"]), 5)
        self.assertEqual(arm["action_history"][0]["pending"], first)
        self.assertEqual(arm["action_history"][0]["result"]["feedback"], "first")
        self.assertEqual(arm["action_history"][-1]["loop_state"], state)
        restored = ExperimentSession.from_dict(session.to_dict())
        self.assertEqual(restored.result(), result)
        self.assertEqual(restored.action_history, session.action_history)
        other = ExperimentSession(make_spec(), run_id="run-two")
        other.next_action()
        self.assertEqual(other.loop.run_id, "run-two/A")

    def test_parallel_seed_and_sequential_best_handoff(self):
        arms = [{"name": name, "loop": "gepa", "params": {"population": 2, "seed": 7},
                 "budget": {"target_runs": 4}} for name in ("A", "B")]
        parallel = drive(ExperimentSession(make_spec(arms=arms)))
        self.assertEqual([a["loop_state"]["candidates"][0]["skill"] for a in parallel["arms"]],
                         ["seed\n", "seed\n"])
        sequential = drive(ExperimentSession(make_spec(arms=arms, composition="sequential")))
        self.assertEqual(sequential["arms"][1]["loop_state"]["candidates"][0]["skill"],
                         sequential["arms"][0]["best_skill"])

    def test_observed_overrun_stops_next_action_and_records_actual_usage(self):
        spec = make_spec()
        spec.arms[0].budget["tokens"] = 3
        session = ExperimentSession(spec)
        session.apply(session.next_action(), {"score": .2, "usage": {"tokens": 8}})
        self.assertEqual(session.next_action()["kind"], "stop")
        arm = session.result()["arms"][0]
        self.assertEqual(arm["stop_reason"], "tokens_budget")
        self.assertEqual(arm["loop_state"]["budget"]["used"]["tokens"], 8)
        self.assertEqual(arm["measurements"]["tokens"], 8)
        self.assertNotIn("eval_scores", arm)

    def test_native_reapo_usage_is_not_counted_twice(self):
        spec = make_spec(samples={"train": ["search"], "dev": ["held"]},
                         arms=[{"name": "A", "loop": "reapo", "params": {"seed": 7},
                                "budget": {"target_runs": 4, "tokens": 10}}])
        session = ExperimentSession(spec)
        pending = session.next_action()
        action = pending["action"]
        session.apply(pending, {"action_id": action["action_id"], "score": .2,
                                "usage": {"tokens": 3}})
        self.assertEqual(session.loop.budget.spent("tokens"), 3)
        self.assertEqual(session.action_history[-1]["loop_state"]["budget"]["used"]["tokens"], 3)

    def test_budget_requires_usage_before_accepting_result(self):
        spec = make_spec()
        spec.arms[0].budget["tokens"] = 3
        session = ExperimentSession(spec)
        pending = session.next_action()
        with self.assertRaisesRegex(ExperimentError, "usage.tokens"):
            session.apply(pending, {"score": .2})
        self.assertEqual(session.loop.calls, 0)
        self.assertEqual(session.pending, pending)

    def test_eval_token_budget_and_repeated_evaluation_label(self):
        spec = make_spec(eval_role="eval")
        spec.arms[0].params["population"] = 1
        spec.arms[0].budget["tokens"] = 3
        session = ExperimentSession(spec)
        session.apply(session.next_action(), {"score": .2, "usage": {"tokens": 1}})
        pending = session.next_action()
        self.assertTrue(pending["eval"])
        session.apply(pending, {"score": .4, "usage": {"tokens": 5}})
        session.next_action()
        arm = session.result()["arms"][0]
        self.assertFalse(arm["eval_independent"])
        self.assertEqual(arm["eval_loop_state"]["budget"]["used"]["tokens"], 5)
        self.assertEqual(arm["eval_stop_reason"], "tokens_budget")

    def test_frozen_recipe_never_reads_current_defaults(self):
        spec = make_spec().to_dict()
        spec.update(frozen=True)
        spec["arms"][0]["recipe"] = "deleted-recipe"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spec.yaml"
            path.write_text(yaml.safe_dump(spec), encoding="utf-8")
            with patch("evolve.experiment_session.get_recipe", side_effect=AssertionError("recipe read")):
                session = init_session(str(path), policy={"experiment": {"recipe": "new"}}, run_id="run")
            self.assertEqual(session.spec.arms[0].params["population"], 3)
            self.assertTrue(session.to_dict()["spec"]["frozen"])

    def test_seed_conflict_and_invalid_seed_rejected(self):
        spec = make_spec()
        spec.arms[0].params["seed"] = 8
        with self.assertRaisesRegex(ExperimentSpecError, "conflicts"):
            ExperimentSession(spec)
        for seed in (True, "7", 1.5):
            with self.subTest(seed=seed), self.assertRaises(ExperimentSpecError):
                ExperimentSession(make_spec(seed=seed))

    def test_candidate_path_size_and_structure_checked_before_native_accept(self):
        session = ExperimentSession(make_spec())
        session.apply(session.next_action(), {"score": .2})
        pending = session.next_action()
        for output in ({"text": "x", "path": "eval/judge.py"},
                       {"text": "x" * 8001}, {"text": None, "skill": "x" * 8001}, {"snapshot": {"files": {"eval/judge.py": "x"}}}):
            with self.subTest(output=str(output)[:30]), self.assertRaises((ExperimentError, ExperimentSpecError)):
                session.apply(session.next_action(), output)
            self.assertEqual(len(session.loop.candidates), 1)
        session.apply(session.next_action(), {"text": "valid"})
        self.assertEqual(len(session.loop.candidates), 2)
        self.assertFalse(session.action_history[1]["accepted"])

    def test_slice_preserves_frozen_context_and_validates_reconstructed_python(self):
        spec = make_spec(target="tooling", component="scripts/src_fetch.py", seed_text="    return 1\n",
                         mutation_scope={"target": "tooling", "component": "scripts/src_fetch.py",
                                         "region": "tooling.source_fetch", "selection": {"startLine": 2, "endLine": 2},
                                         "context_text": "def f():\n    return 1\n# frozen end\n"})
        session = ExperimentSession(spec)
        self.assertEqual(spec.validate_candidate("    return 2\n"), "def f():\n    return 2\n# frozen end\n")
        session.apply(session.next_action(), {"score": .2})
        with self.assertRaisesRegex(ExperimentSpecError, "ArtifactRule"):
            session.apply(session.next_action(), {"text": "    return (\n"})
        session.apply(session.next_action(), {"text": "    return 2\n"})
        self.assertEqual(session.loop.candidates[-1].text, "    return 2\n")

    def test_scope_binding_rejects_invalid_paths_regions_and_selection(self):
        for changes in ({"region": "unknown"}, {"region": "tooling.source_fetch"},
                        {"target": "tooling"}, {"component": "../eval/judge.py"},
                        {"selection": {"startLine": 1, "endLine": 9}, "context_text": "seed\n"},
                        {"selection": {"startLine": 1, "endLine": 1}, "context_text": "other\n"}):
            spec = make_spec()
            spec.mutation_scope.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ExperimentSpecError):
                ExperimentSession(spec)
        for path in ("skills/diagnose/../x.md", "/skills/diagnose/x.md", "C:/x.md", "eval/x.md"):
            spec = make_spec(component=path)
            spec.mutation_scope["component"] = path
            with self.subTest(path=path), self.assertRaises(ExperimentSpecError):
                ExperimentSession(spec)
        self.assertIsNone(make_spec(mutation_scope=None).validate().mutation_scope)


class DatasetBoundaryTest(unittest.TestCase):
    def test_protected_regression_cannot_be_relabelled_as_search_eval(self):
        raw = {"id": "P", "purpose": "regression", "input": {"title": "issue"},
               "expected": {"resolution": "answer", "confidence": "maintainer-reviewed"}}
        ws = SimpleNamespace(policy=lambda: {})
        with patch("evolve.workspace.dataset._raw_sample", return_value=(raw, "sample.yaml")):
            search = inspect_dataset(ws, {"eval": ["P"]})
            independent = inspect_dataset(ws, {"independent_eval": ["P"]})
        self.assertTrue(any(c["id"] == "dataset.test_exposure" and c["level"] == "error" for c in search["checks"]))
        self.assertFalse(any(c["id"] == "dataset.test_exposure" for c in independent["checks"]))

    def test_absolute_parent_and_symlink_paths_rejected_without_parent_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp, Path(tmp) / "runtime")
            source = Path(tmp) / "eval/core/samples"
            source.mkdir(parents=True)
            (source / "ok.yaml").write_text("id: ok", encoding="utf-8")
            for rel in (str(source / "ok.yaml"), "../outside.yaml", "C:/outside.yaml", "../../x"):
                with self.subTest(rel=rel), self.assertRaises(WorkspaceError):
                    read_dataset_file(ws, "eval-core", rel)
            self.assertEqual(read_dataset_file(ws, "eval-core", "ok.yaml")["raw"], "id: ok")
            try:
                (source / "cycle").symlink_to(source, target_is_directory=True)
                outside = Path(tmp) / "secret.yaml"
                outside.write_text("secret", encoding="utf-8")
                (source / "link.yaml").symlink_to(outside)
            except OSError as exc:
                self.skipTest(f"symlink creation unavailable: {exc}")
            with self.assertRaises(WorkspaceError):
                read_dataset_file(ws, "eval-core", "link.yaml")
            self.assertEqual([p.name for p in _safe_files(source)], ["ok.yaml"])


if __name__ == "__main__":
    unittest.main()
