# -*- coding: utf-8 -*-
"""实验工作区的确定性测试：算法发现、配置合并、数据检查、执行包与比较。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.workspace import Workspace  # noqa: E402
from evolve.workspace import config as config_mod  # noqa: E402
from evolve.workspace import dataset as dataset_mod  # noqa: E402
from evolve.workspace import package as package_mod  # noqa: E402
from evolve.workspace import seeds as seeds_mod  # noqa: E402
from evolve.workspace import compare as compare_mod  # noqa: E402
from evolve.workspace.materials import material_status  # noqa: E402
from evolve.samples import SampleStore  # noqa: E402
from evolve.store import open_store  # noqa: E402


def _sample(store, sample_id, *, resolution="ok", source=None, title=None):
    return store.new(
        id=sample_id, object_type="diagnosis", origin="field",
        purpose="evaluation", source=source or f"local/test/{sample_id}",
        input={"title": title or sample_id, "phenomenon": f"{sample_id} 的现象"},
        expected={"resolution": resolution}, expected_kind="resolution",
    )


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name) / ".s2-replay" / "evolve"
        self.ws = Workspace(ROOT, self.base)
        self.store = SampleStore(base=self.base)
        _sample(self.store, "T-001")
        _sample(self.store, "T-002")

    def test_audit_compiler_uses_only_audit_arm(self):
        descriptor = self.ws.algorithm("loo")
        spec = package_mod._arm_spec(
            {"id": "audit-compile", "target": "skill", "component": "skills/diagnose/SKILL.md"},
            descriptor, {"params": {}, "budget": {}}, {"audit": ["T-001"]})
        self.assertEqual([a["loop"] for a in spec["arms"]], ["loo"])
        self.assertNotIn("primary_arm", spec)
        self.assertNotIn("eval_role", spec)

    def test_comparison_missing_conditions_are_not_equal(self):
        row = {"target": "skill", "component": "c", "evalProfile": "arena", "algorithm": "gepa", "samples": []}
        checks = compare_mod._comparability([row, row], [], [], [], "seed", False)
        self.assertEqual(next(c for c in checks if c["id"] == "declared")["level"], "manual")
        checks = compare_mod._comparability([dict(row, seed=0), dict(row, seed=0)], [], [], [], "seed", False)
        self.assertEqual(next(c for c in checks if c["id"] == "declared")["level"], "info")
        event = {"data": {"conclusion": {"metrics": {"cost_dimensions": {"calls": 0}}}}}
        self.assertNotIn("no_cost", compare_mod.summarize_event(event)["gaps"])

    def test_discovers_mainline_algorithms(self):
        algorithms, warnings = self.ws.algorithms()
        ids = {item.id for item in algorithms}
        self.assertTrue({"baseline", "gepa", "loo", "skillopt"} <= ids)
        self.assertEqual(warnings, [])
        gepa = next(item for item in algorithms if item.id == "gepa")
        self.assertTrue(gepa.declared)
        self.assertEqual(gepa.recipe, "gepa-default")
        self.assertIn("population", [param.name for param in gepa.params])
        self.assertTrue(any(param.description for param in gepa.params))

    def test_effective_override_wins(self):
        result = config_mod.effective_config(
            self.ws, "gepa", override={"params": {"population": 2},
                                       "budget": {"target_runs": 4}},
            target="skill", component="skills/diagnose/SKILL.md")
        self.assertTrue(result["validation"]["ok"], result["validation"])
        self.assertEqual(result["params"]["population"], 2)
        self.assertEqual(result["budget"]["target_runs"], 4)
        row = next(item for item in result["diff"] if item["key"] == "population")
        self.assertEqual(row["source"], "本次实验覆盖")
        self.assertTrue(row["changed"])

    def test_effective_rejects_unknown_param(self):
        result = config_mod.effective_config(
            self.ws, "baseline", override={"params": {"population": 3}},
            target="skill", component="skills/diagnose/SKILL.md")
        self.assertFalse(result["validation"]["ok"])
        self.assertTrue(any("unknown params" in error
                            for error in result["validation"]["errors"]))

    def test_dataset_flags_missing_answer_and_overlap(self):
        _sample(self.store, "T-003", resolution="")
        result = dataset_mod.inspect_dataset(
            self.ws, {"eval": ["T-001", "T-003"], "train": ["T-001"]},
            target="skill")
        ids = {check["id"] for check in result["checks"]}
        self.assertIn("dataset.role_overlap", ids)
        self.assertIn("dataset.required_fields", ids)
        self.assertGreaterEqual(result["summary"]["errors"], 2)

    def test_materials_are_algorithm_specific(self):
        gepa = self.ws.algorithm("gepa")
        status = material_status(self.ws, gepa, {
            "seed": {"kind": "file", "path": "skills/diagnose/SKILL.md",
                     "region": "diagnose.routing_hints", "selection": {"startLine": 1, "endLine": 20}},
            "samples": {"eval": ["T-001"]},
        }, {"checks": []})
        by_id = {row["id"]: row for row in status["materials"]}
        self.assertEqual(by_id["seed"]["status"], "prepared")
        self.assertEqual(by_id["eval"]["status"], "prepared")
        skillopt = self.ws.algorithm("skillopt")
        status = material_status(self.ws, skillopt, {
            "seed": {"kind": "file", "path": "skills/diagnose/SKILL.md",
                     "region": "diagnose.routing_hints", "selection": {"startLine": 1, "endLine": 20}},
            "samples": {"train": ["T-001"]},
            "target": "skill",
        }, {"checks": []})
        by_id = {row["id"]: row for row in status["materials"]}
        self.assertEqual(by_id["dev"]["status"], "missing")
        self.assertEqual(status["summary"]["blocked"], 1)

    def test_seed_from_file_and_commit(self):
        info = seeds_mod.inspect_seed(
            self.ws, {"kind": "file", "path": "skills/diagnose/SKILL.md"})
        self.assertEqual(info["path"], "skills/diagnose/SKILL.md")
        self.assertEqual(len(info["digest"]), 64)
        self.assertTrue(info["rev"])
        commit = seeds_mod.inspect_seed(
            self.ws, {"kind": "commit", "rev": "HEAD",
                      "path": "skills/diagnose/SKILL.md"})
        self.assertEqual(commit["kind"], "commit")

    def test_package_builds_valid_spec(self):
        draft = {
            "id": "pkg-test",
            "algorithm": "gepa", "recipe": "gepa-default",
            "target": "skill", "component": "skills/diagnose/SKILL.md",
            "goal": "测试执行包",
            "seed": {"kind": "file", "path": "skills/diagnose/SKILL.md",
                     "region": "diagnose.routing_hints", "selection": {"startLine": 1, "endLine": 20}},
            "samples": {"eval": ["T-001", "T-002"]},
            "override": {"params": {"population": 2},
                         "budget": {"target_runs": 4}, "seed": 0},
        }
        result = package_mod.build_package(self.ws, draft)
        self.assertTrue(result["ready"], result["blocking"])
        self.assertIn("experiment.yaml", result["files"])
        self.assertIn("AGENT-TASK.md", result["files"])
        spec_path = Path(result["path"]) / "experiment.yaml"
        spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
        self.assertEqual(package_mod._validate_spec(spec), [])
        self.assertEqual(spec["primary_arm"], "candidate")
        self.assertIn("control", [arm["name"] for arm in spec["arms"]])

    def test_record_and_compare(self):
        ids = ["T-001", "T-002"]
        for algorithm, before, after in (
                ("baseline", {"T-001": 0, "T-002": 1}, {"T-001": 0, "T-002": 1}),
                ("gepa", {"T-001": 0, "T-002": 1}, {"T-001": 1, "T-002": 1})):
            experiment = {
                "target_kind": "skill", "target_component": "diagnose.flow",
                "algorithm": algorithm, "algorithm_version": "test",
                "execution": "manual", "decision": "insufficient",
                "exploratory": True, "summary": f"{algorithm} test",
                "samples": ids,
                "baseline": {"score": sum(before.values()) / 2, "samples": ids,
                             "per_sample": before},
                "candidate": {"score": sum(after.values()) / 2, "samples": ids,
                              "per_sample": after},
                "budget": {"target_runs": 2}, "seed": 0,
            }
            package_mod.record_result(self.ws, {
                "proposal": {"id": f"P-{algorithm}", "target": "skill",
                             "component": "diagnose.flow", "summary": algorithm},
                "experiment": experiment,
                "conclusion": {"decision": "insufficient", "reason": "test",
                               "b": 0, "c": 0, "n": 2},
                "tasks": {"samples": [{"id": sid} for sid in ids]},
                "collected": {"arms": {"baseline": ids, "candidate": ids}},
                "decision": "insufficient",
            }, origin="probe", evidence="workspace test fixture")
        listing = compare_mod.list_experiments(self.ws)
        self.assertEqual(listing["count"], 2)
        keys = [row["eventId"] for row in listing["experiments"]]
        result = compare_mod.compare(self.ws, keys, goal_variable="algorithm")
        self.assertTrue(result["perSample"]["available"])
        self.assertEqual(len(result["perSample"]["commonSamples"]), 2)
        self.assertEqual(result["scores"][0]["paired"]["b"]
                         + result["scores"][1]["paired"]["b"], 1)
        checks = {item["id"]: item for item in result["comparability"]["checks"]}
        self.assertIn("algorithm", checks)
        self.assertEqual(checks["budget"]["level"], "info")


if __name__ == "__main__":
    unittest.main()
