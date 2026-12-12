import json
import unittest

import yaml

from tests.self_evolution import test_rsi_prep as fixtures

prep = fixtures.prep


class WorkbenchConfigExperienceTest(unittest.TestCase):
    def setUp(self):
        fixtures.PrepTest.setUp(self)

    def test_form_save_preserves_types_and_rejects_concurrent_changes(self):
        opened = prep.action_read(self.root, self.base, {"kind": "recipe", "id": "gepa-default"})
        document = opened["document"]
        document["params"]["population"] = 7
        rendered = prep.action_config_render(self.root, self.base, {"document": document})
        assert yaml.safe_load(rendered["text"])["params"]["population"] == 7
        request = {"kind": "recipe", "id": "gepa-default", "document": document, "expectedSha": opened["sha256"]}
        saved = prep.action_save(self.root, self.base, request)
        assert saved["ok"], saved
        reread = prep.action_read(self.root, self.base, {"kind": "recipe", "id": "gepa-default"})
        assert reread["document"]["params"]["population"] == 7
        assert isinstance(reread["document"]["params"]["population"], int)
        assert prep.action_save(self.root, self.base, request)["conflict"]
        with self.assertRaises(prep.PrepError):
            prep.action_config_render(self.root, self.base, {"text": "params: ["})

    def scenario(self):
        return {"target_kind": "skill", "target_component": "diagnose.routing_hints", "samples": ["S-1"],
                "candidates": [{"draft": {"target_kind": "skill", "target_component": "diagnose.routing_hints",
                    "summary": "改善路由", "expected": "更准确", "risk": "无", "rollback": "恢复原文",
                    "change": {"files": ["skills/diagnose/SKILL.md"], "diff": "+ 路由提示"}},
                    "scores": {"S-1": 1, "correct": 1, "objective": 1}}]}

    def test_multiple_scenarios_are_frozen_separately_and_restored(self):
        first = self.root / "first.json"
        second = self.root / "second.yaml"
        first.write_text(json.dumps(self.scenario()), encoding="utf-8")
        second.write_text(yaml.safe_dump(self.scenario(), allow_unicode=True), encoding="utf-8")
        draft = fixtures.PrepTest.draft(self, algorithmKind="policy", policyId="alphaevolve", loop="", recipe="",
                                       seed={}, samples={}, scenarioPaths=[first.name, second.name])
        result = prep.action_generate(self.root, self.base, {"draft": draft})
        assert result["ok"], result
        assert len(result["scenarios"]) == 2
        assert result["commands"]["run"].count("experiment search") == 2
        assert "不跨场景选最优" in result["task"]
        second.write_text("changed", encoding="utf-8")
        loaded = prep.action_prep_load(self.root, self.base, {"id": result["id"]})
        assert loaded["ok"], loaded
        assert len(loaded["draft"]["scenarioPaths"]) == 2
        assert loaded["package"]["commands"]["run"].count("experiment search") == 2
        for item in result["scenarios"]:
            content = (self.root / item["path"]).read_text(encoding="utf-8")
            assert prep.sha256_text(content) == item["sha256"]
            assert json.loads(content)["samples"] == ["S-1"]
        (self.root / result["scenarios"][1]["path"]).write_text("{}", encoding="utf-8")
        assert not prep.action_prep_load(self.root, self.base, {"id": result["id"]})["ok"]

    def test_bad_second_scenario_does_not_generate_first_package(self):
        (self.root / "first.json").write_text(json.dumps(self.scenario()), encoding="utf-8")
        draft = fixtures.PrepTest.draft(self, algorithmKind="policy", policyId="alphaevolve", loop="", recipe="",
                                       scenarioPaths=["first.json", "missing.json"])
        result = prep.action_generate(self.root, self.base, {"draft": draft})
        assert not result["ok"]
        assert not (self.base / "workspace" / "prep").exists()
