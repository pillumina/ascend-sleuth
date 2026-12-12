# -*- coding: utf-8 -*-
"""Review fixes: effective/spec consistency, package immutability, provenance, HTTP gate."""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import http.client
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.samples import SampleStore  # noqa: E402
from evolve.workspace import Workspace  # noqa: E402
from evolve.workspace import compare, config, package  # noqa: E402
from rsi_workspace_server import WorkspaceServer  # noqa: E402


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name) / ".s2-replay" / "evolve"
        self.ws = Workspace(ROOT, self.base)
        self.store = SampleStore(base=self.base)
        for index in (1, 2, 3):
            self.store.new(id=f"T-{index:03d}", object_type="diagnosis",
                           source=f"local/review/{index}", purpose="evaluation",
                           input={"title": f"T-{index}", "phenomenon": "p"},
                           expected={"resolution": "r"})

    def _draft(self, algorithm="skillopt", recipe="skillopt-fast",
               samples=None, override=None):
        return {
            "id": "review-draft", "algorithm": algorithm, "recipe": recipe,
            "target": "skill", "component": "skills/diagnose/SKILL.md",
            "seed": {"kind": "file", "path": "skills/diagnose/SKILL.md",
                     "region": "diagnose.routing_hints", "selection": {"startLine": 1, "endLine": 20}},
            "samples": samples or {"train": ["T-001"], "dev": ["T-002"]},
            "override": override or {"params": {}, "budget": {}, "seed": 0},
        }

    def test_spec_uses_effective_budget_and_selected_recipe(self):
        draft = self._draft(override={"params": {}, "budget": {}, "seed": 0})
        effective = config.effective_config(
            self.ws, "skillopt", override=draft["override"], recipe=draft["recipe"],
            target="skill", component=draft["component"])
        result = package.build_package(self.ws, draft)
        spec = yaml.safe_load((Path(result["path"]) / "experiment.yaml").read_text(
            encoding="utf-8"))
        candidate = next(arm for arm in spec["arms"] if arm["name"] == "candidate")
        self.assertEqual(candidate["budget"], effective["budget"])
        self.assertEqual(candidate["params"], effective["params"])
        self.assertEqual(candidate["recipe"], "skillopt-fast")

    def test_package_id_changes_with_inputs_and_reuses_unchanged(self):
        draft = self._draft(override={"params": {}, "budget": {}, "seed": 0})
        first = package.build_package(self.ws, draft)
        again = package.build_package(self.ws, draft)
        self.assertEqual(first["id"], again["id"])
        self.assertTrue(again.get("reused"))
        changed = dict(draft, override={"params": {}, "budget": {"target_runs": 5},
                                        "seed": 0})
        second = package.build_package(self.ws, changed)
        self.assertNotEqual(first["id"], second["id"])
        self.assertNotEqual(first["path"], second["path"])

    def test_alpha_scenario_is_resolved_from_override(self):
        draft = {
            "id": "alpha-review", "algorithm": "alphaevolve", "recipe": "",
            "target": "tooling", "component": "experiments/alphaevolve_demo.py",
            "seed": {},
            "samples": {},
            "override": {"params": {"dimensions": {"size": [20]},
                                    "max_evaluations": 1},
                         "budget": {"target_runs": 1}, "seed": 0},
        }
        result = package.build_package(self.ws, draft)
        path = Path(result["path"]) / "config" / "alphaevolve-sum.yaml"
        scenario = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(scenario["budget"], 1)
        self.assertEqual(scenario["dimensions"], {"size": [20]})
        task = (Path(result["path"]) / "AGENT-TASK.md").read_text(encoding="utf-8")
        self.assertIn("--origin execution", task)
        self.assertIn(result["id"], task)
        self.assertNotIn("--score 1", task)

    def test_alpha_custom_seed_is_blocked_until_entry_consumes_it(self):
        draft = {
            "id": "alpha-seed-block", "algorithm": "alphaevolve", "recipe": "",
            "target": "tooling", "component": "experiments/alphaevolve_demo.py",
            "seed": {"kind": "file", "path": "experiments/alphaevolve_demo.py"},
            "samples": {},
            "override": {"params": {}, "budget": {}, "seed": 0},
        }
        with self.assertRaises(Exception) as error:
            package.build_package(self.ws, draft)
        self.assertIn("未消费自定义 Seed", str(error.exception))

    def test_record_requires_origin_and_binds_package(self):
        draft = self._draft()
        built = package.build_package(self.ws, draft)
        payload = self._result_payload()
        with self.assertRaises(Exception):
            package.record_result(self.ws, payload)
        with self.assertRaises(Exception):
            package.record_result(self.ws, payload, origin="execution")
        with self.assertRaises(Exception) as error:
            package.record_result(self.ws, payload, origin="execution", package_id=built["id"])
        self.assertEqual(error.exception.code, "E_ARGS")  # 缺少真实 runId
        recorded = package.record_result(
            self.ws, payload, origin="manual", package_id=built["id"], evidence="人工补录测试")
        self.assertEqual(recorded["origin"], "manual")
        row = compare.list_experiments(self.ws)["experiments"][0]
        self.assertEqual(row["origin"], "manual")
        self.assertEqual(row["packageId"], built["id"])
        self.assertTrue(row["runId"])
        draft_copy = compare.draft_from_experiment(self.ws, row["experimentId"])
        self.assertTrue(draft_copy["recovered"])
        self.assertEqual(draft_copy["recipe"], "skillopt-fast")
        self.assertEqual(draft_copy["samples"], {"train": ["T-001"], "dev": ["T-002"]})

    def test_package_tamper_is_rejected(self):
        draft = self._draft()
        built = package.build_package(self.ws, draft)
        manifest = Path(built["path"]) / "package.yaml"
        data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        data["ready"] = not data.get("ready", True)
        manifest.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        with self.assertRaises(Exception):
            package.record_result(self.ws, self._result_payload(),
                                  origin="execution", package_id=built["id"])

    def test_datasets_and_pipeline_are_discovered(self):
        from evolve.workspace import datasets, pipeline
        data = datasets.inspect_datasets(self.ws, "gepa")
        ids = {source["id"] for source in data["sources"]}
        self.assertIn("eval-core", ids)
        self.assertTrue(next(s for s in data["sources"]
                             if s["id"] == "eval-core")["exists"])
        self.assertTrue(data["roles"])
        stages = pipeline.inspect_pipeline(self.ws, "gepa")
        self.assertEqual(len(stages["stages"]), 6)
        self.assertEqual(stages["stages"][0]["point"], "attribute")
        self.assertTrue(stages["presets"])

    def test_package_policy_snapshot_is_used_by_command(self):
        built = package.build_package(self.ws, self._draft())
        task = (Path(built["path"]) / "AGENT-TASK.md").read_text(encoding="utf-8")
        self.assertIn("experiment arms init", task)
        self.assertIn("--policy", task)
        self.assertIn("config/policy.yaml", built["manifest"]["files"])
        frozen_policy = yaml.safe_load((Path(built["path"]) / "config/policy.yaml").read_text(encoding="utf-8"))
        self.assertEqual(frozen_policy, self.ws.policy())
        self.assertNotIn("record --file results.json", task)
        self.assertNotIn("--score 1", task)

    def _result_payload(self):
        ids = ["T-001", "T-002"]
        experiment = {
            "target_kind": "skill", "target_component": "review",
            "algorithm": "skillopt", "algorithm_version": "v1",
            "execution": "manual", "eval_profile_id": "arena", "eval_ready": True,
            "decision": "insufficient", "summary": "review",
            "samples": ids,
            "baseline": {"score": 0.5, "samples": ids,
                         "per_sample": {"T-001": 1, "T-002": 0}},
            "candidate": {"score": 0.5, "samples": ids,
                          "per_sample": {"T-001": 1, "T-002": 0}},
        }
        return {"proposal": {"id": "P-REVIEW", "target": "skill", "component": "review",
                             "summary": "review"},
                "experiment": experiment,
                "conclusion": {"decision": "insufficient", "reason": "review"},
                "tasks": {"samples": [{"id": sid} for sid in ids]},
                "collected": {"arms": {"baseline": ids, "candidate": ids}},
                "decision": "insufficient"}


class HttpGateTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws = Workspace(ROOT, Path(self.temp.name) / "evolve")
        self.server = WorkspaceServer(("127.0.0.1", 0), self.ws)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def _post(self, headers=None, data=b"{}", content_type="application/json"):
        request = urllib.request.Request(
            self.base + "/api/bootstrap", data=data, method="POST",
            headers={"Content-Type": content_type, **(headers or {})})
        return urllib.request.urlopen(request, timeout=5)

    def test_token_origin_content_type_and_get(self):
        token = self.server.token
        with self.assertRaises(urllib.error.HTTPError) as error:
            self._post()
        self.assertEqual(error.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self._post({"X-RSI-Token": token, "Origin": "https://evil.example"})
        self.assertEqual(error.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self._post({"X-RSI-Token": token}, content_type="text/plain")
        self.assertEqual(error.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(self.base + "/api/bootstrap", timeout=5)
        self.assertEqual(error.exception.code, 405)
        response = self._post({"X-RSI-Token": token})
        self.assertEqual(response.status, 200)
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_address[1], timeout=5)
        conn.request("POST", "/api/bootstrap", body=b"{}", headers={
            "Host": "evil.example", "Content-Type": "application/json",
            "X-RSI-Token": token})
        self.assertEqual(conn.getresponse().status, 403)


if __name__ == "__main__":
    unittest.main()
