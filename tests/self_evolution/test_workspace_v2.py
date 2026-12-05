# -*- coding: utf-8 -*-
"""V2: seed selection/region binding and user Arms compilation."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.workspace import Workspace, WorkspaceError  # noqa: E402
from evolve.workspace import package as package_mod  # noqa: E402
from evolve.workspace import seeds as seeds_mod  # noqa: E402
from evolve.workspace import datasets as datasets_mod  # noqa: E402
from evolve.experiment_spec import ExperimentSpec  # noqa: E402
from evolve.experiment_session import ExperimentSession  # noqa: E402


class SeedSelectionTest(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace(ROOT, Path(tempfile.mkdtemp()) / "evolve")
        self.path = "skills/diagnose/SKILL.md"

    def test_selection_is_seed_content_not_full_file(self):
        full = (ROOT / self.path).read_text(encoding="utf-8")
        first = "".join(full.splitlines(keepends=True)[:3])
        data = seeds_mod.inspect_seed(self.ws, {
            "kind": "file", "path": self.path, "target": "skill",
            "region": "diagnose.routing_hints",
            "selection": {"startLine": 1, "endLine": 3},
        })
        self.assertEqual(data["digest"], hashlib.sha256(first.encode()).hexdigest())
        self.assertEqual(data["selection"], {"startLine": 1, "endLine": 3})
        self.assertFalse(data["wholeFile"])
        self.assertLess(data["bytes"], data["fullBytes"])
        self.assertEqual(data["scope"]["region"], "diagnose.routing_hints")
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)
            meta = seeds_mod.materialize_seed(self.ws, {
                "kind": "file", "path": self.path, "target": "skill",
                "region": "diagnose.routing_hints",
                "selection": {"startLine": 1, "endLine": 3},
            }, target)
            written = (target / meta["file"]).read_text(encoding="utf-8")
            self.assertEqual(hashlib.sha256(written.encode()).hexdigest(), data["digest"])

    def test_out_of_range_and_unknown_region_are_errors(self):
        base = {"kind": "file", "path": self.path, "target": "skill"}
        with self.assertRaises(WorkspaceError):
            seeds_mod.inspect_seed(self.ws, {**base, "selection": {"startLine": 1,
                                                                   "endLine": 99999}})
        with self.assertRaises(WorkspaceError):
            seeds_mod.inspect_seed(self.ws, {**base, "region": "no.such.region"})

    def test_regions_filtered_by_target(self):
        rows = seeds_mod.list_regions("skill", self.path)
        self.assertTrue(rows)
        self.assertTrue(all(row["targetKind"] == "skill" for row in rows))


class ArmCompileTest(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace(ROOT, Path(tempfile.mkdtemp()) / "evolve")
        self.descriptor = self.ws.algorithm("gepa")

    def test_custom_arms_and_primary(self):
        draft = {
            "id": "v2-arms", "algorithm": "gepa", "target": "skill",
            "component": "diagnose", "composition": "parallel",
            "primaryArm": "B",
            "arms": [
                {"name": "A", "loop": "gepa", "recipe": "gepa-default",
                 "params": {"population": 4}, "budget": {"target_runs": 6}},
                {"name": "B", "loop": "gepa", "recipe": "gepa-default",
                 "params": {"population": 8, "seed": 11},
                 "budget": {"target_runs": 6}},
                {"name": "off", "loop": "gepa", "enabled": False},
            ],
            "override": {"seed": 2},
            "samples": {"eval": ["S-1", "S-2"]},
        }
        spec = package_mod._arm_spec(draft, self.descriptor, {"params": {}, "budget": {}},
                                     {"eval": ["S-1", "S-2"]})
        self.assertEqual([arm["name"] for arm in spec["arms"]], ["A", "B"])
        self.assertEqual(spec["primary_arm"], "B")
        self.assertEqual(spec["arms"][1]["params"]["population"], 8)
        self.assertEqual(spec["arms"][1]["params"]["seed"], 11)
        self.assertEqual(spec["seed"], 2)

    def test_default_arms_unchanged(self):
        draft = {"id": "v2-default", "algorithm": "gepa", "target": "skill",
                 "component": "diagnose", "override": {"seed": 2},
                 "samples": {"eval": ["S-1"]}}
        spec = package_mod._arm_spec(draft, self.descriptor,
                                     {"params": {"population": 4},
                                      "budget": {"target_runs": 1}},
                                     {"eval": ["S-1"]})
        self.assertEqual([arm["name"] for arm in spec["arms"]], ["control", "candidate"])
        self.assertEqual(spec["primary_arm"], "candidate")


    def test_sequential_second_arm_uses_previous_best_text(self):
        spec = ExperimentSpec.from_dict({
            "id": "E2", "target": "skill", "component": "diagnose",
            "composition": "sequential", "samples": {"eval": ["S-1"]}, "eval_role": "eval",
            "seed_text": "original", "seed": 3,
            "arms": [{"name": "A", "loop": "gepa"}, {"name": "B", "loop": "gepa"}],
        })
        seen = []
        class Loop:
            def __init__(self, cfg): seen.append(cfg)
        class Descriptor:
            factory = Loop
        with mock.patch("evolve.experiment_session.get_loop", return_value=Descriptor()):
            session = ExperimentSession(spec)
            session.arm_results = [{"best_skill": "best-from-A"}]
            session.arm_index = 1
            session._start_arm()
        self.assertEqual(seen[-1]["seed_text"], "best-from-A")


class ArmSeedTest(unittest.TestCase):
    def test_shared_random_seed_is_not_overridden_by_chain_defaults(self):
        spec = ExperimentSpec.from_dict({
            "id": "E", "target": "skill", "component": "diagnose",
            "composition": "parallel", "samples": {"eval": ["S-1"]}, "eval_role": "eval",
            "seed": 2, "seed_text": "base",
            "arms": [
                {"name": "A", "loop": "gepa", "params": {"population": 4}},
                {"name": "B", "loop": "gepa", "params": {"population": 4, "seed": 11}},
            ],
        })
        seen = []
        class Loop:
            def __init__(self, cfg): seen.append(cfg)
        class Descriptor:
            factory = Loop
        with mock.patch("evolve.experiment_session.get_loop", return_value=Descriptor()):
            session = ExperimentSession(spec)
            session._start_arm()
            self.assertEqual(seen[-1]["seed"], 2)
            session.arm_index = 1
            session._start_arm()
            self.assertEqual(seen[-1]["seed"], 2)


class DatasetFileTest(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace(ROOT, Path(tempfile.mkdtemp()) / "evolve")

    def test_read_source_file_and_reject_traversal(self):
        preview = datasets_mod.preview_dataset(self.ws, "eval-core")
        self.assertTrue(preview["available"])
        first = next(row["path"] for row in preview["files"] if row["bytes"] <= 12000)
        data = datasets_mod.read_dataset_file(self.ws, "eval-core", first)
        self.assertIn("raw", data)
        with self.assertRaises(WorkspaceError):
            datasets_mod.read_dataset_file(self.ws, "eval-core", "../../config/rsi/algorithms/gepa.yaml")

    def test_sensitive_source_file_is_restricted(self):
        with self.assertRaises(WorkspaceError):
            datasets_mod.read_dataset_file(self.ws, "traces", "anything.yaml")


if __name__ == "__main__":
    unittest.main()
