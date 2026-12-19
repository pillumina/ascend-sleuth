# -*- coding: utf-8 -*-
"""本地实验准备桥：配置读写校验、Seed、样本、材料、生效值、生成与记录链路。"""

import json
import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import rsi_prep as prep  # noqa: E402
from evolve.experiment_session import ExperimentSession  # noqa: E402
from evolve.experiment_spec import ExperimentSpec  # noqa: E402
from evolve.store import open_store  # noqa: E402

SAMPLE = """\
id: S-1
status: active
object_type: diagnosis
origin: core
purpose: regression
source: github/example/repo#1
input:
  title: 路由命中测试样本
expected:
  resolution: 修复路由
"""

SKILL = """\
---
name: diagnose
description: 诊断
---

# Diagnose

## 路由

路由提示与追问顺序。
"""

BIG_SKILL = SKILL * 30


def run_cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "evolve.py"), *args],
                          capture_output=True, text=True, encoding="utf-8",
                          cwd=str(ROOT))


class PrepTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.base = self.root / ".s2-replay" / "evolve"
        self.base.mkdir(parents=True)
        shutil.copy(ROOT / "sleuth.config.yaml", self.root / "sleuth.config.yaml")
        shutil.copytree(ROOT / "config" / "rsi", self.root / "config" / "rsi")
        skill = self.root / "skills" / "diagnose" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(SKILL, encoding="utf-8")
        sample = self.root / "eval" / "samples" / "S-1.yaml"
        sample.parent.mkdir(parents=True)
        sample.write_text(SAMPLE, encoding="utf-8")

    def draft(self, **overrides):
        data = {
            "experimentName": "prep-gepa-test",
            "target": "skill",
            "component": "diagnose.routing_hints",
            "loop": "gepa",
            "recipe": "gepa-default",
            "control": False,
            "evalRole": "eval",
            "goal": "验证路由提示改写",
            "userRules": ["不修改 phase 与工具"],
            "seed": {"kind": "file", "path": "skills/diagnose/SKILL.md",
                     "start": 1, "end": 6, "text": SKILL},
            "samples": {"eval": ["S-1"]},
            "override": {"params": {"population": 2},
                         "budget": {"target_runs": 4}, "seed": 0},
        }
        data.update(overrides)
        return data

    def test_bootstrap_lists_native_surfaces(self):
        data = prep.action_bootstrap(self.root, self.base)
        self.assertTrue(data["ok"])
        self.assertEqual([item["id"] for item in data["loops"]],
                         ["baseline", "gepa", "loo", "reapo", "rrsi", "skillopt"])
        for loop in data["loops"]:
            self.assertEqual(loop["paramHelp"], prep.get_loop(loop["id"]).param_help)
            self.assertEqual(loop["fixedRoles"],
                             list(prep.get_loop(loop["id"]).fixed_roles))
        self.assertIn("gepa-default", [item["id"] for item in data["recipes"]])
        self.assertIn("reapo-default", [item["id"] for item in data["recipes"]])
        self.assertIn("rrsi-default", [item["id"] for item in data["recipes"]])
        self.assertEqual(data["proposalPolicies"][0]["id"], "alphaevolve")
        self.assertIn("skill", [item["id"] for item in data["targets"]])
        self.assertIn("diagnose.routing_hints",
                      [item["id"] for item in data["regions"]])
        self.assertEqual([item["id"] for item in data["samples"]], ["S-1"])
        self.assertEqual(data["defaults"]["target"], "skill")

    def test_mount_returns_first_screen_data_in_one_call(self):
        data = prep.action_mount(self.root, self.base, {})
        self.assertTrue(data["ok"])
        self.assertIn("loops", data["bootstrap"])
        self.assertIsInstance(data["preps"], list)
        self.assertIsInstance(data["validationPackages"], list)
        self.assertIsInstance(data["proposals"], list)
        self.assertIn("experiments", data["list"])

    def test_mount_keeps_history_when_bootstrap_fails(self):
        with mock.patch.object(prep, "action_bootstrap", side_effect=RuntimeError("boom")):
            data = prep.action_mount(self.root, self.base, {})
        self.assertTrue(data["ok"], data)
        self.assertFalse(data["bootstrap"]["ok"])
        self.assertIn("boom", data["bootstrap"]["error"])
        self.assertIn("experiments", data["list"])

    def test_explore_state_bundles_seed_files_and_effective(self):
        data = prep.action_explore_state(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(data["ok"])
        self.assertIsInstance(data["seedFiles"], list)
        self.assertIn("effective", data)

    def test_global_validate_save_conflict_and_backup(self):
        current = prep.action_read(self.root, self.base, {"kind": "global"})
        self.assertTrue(current["exists"])
        bad = prep.action_validate(self.root, self.base,
                                   {"kind": "global", "text": "schema: ["})
        self.assertFalse(bad["ok"])
        text = current["text"] + "\n# prep 测试注释\n"
        good = prep.action_validate(self.root, self.base,
                                    {"kind": "global", "text": text})
        self.assertTrue(good["ok"])
        conflict = prep.action_save(self.root, self.base, {
            "kind": "global", "text": text, "expectedSha": "stale"})
        self.assertFalse(conflict["ok"])
        self.assertTrue(conflict["conflict"])
        blind = prep.action_save(self.root, self.base, {"kind": "global", "text": text})
        self.assertFalse(blind["ok"])
        self.assertTrue(blind["conflict"])
        saved = prep.action_save(self.root, self.base, {
            "kind": "global", "text": text, "expectedSha": current["sha256"]})
        self.assertTrue(saved["ok"])
        self.assertEqual((self.root / "sleuth.config.yaml")
                         .read_text(encoding="utf-8"), text)
        self.assertTrue(saved["backup"])
        self.assertTrue((self.root / saved["backup"]).is_file())

    def test_config_save_digest_survives_crlf_input(self):
        current = prep.action_read(self.root, self.base, {"kind": "global"})
        text = current["text"].replace("\n", "\r\n") + "\r\n# 连续保存测试\r\n"
        first = prep.action_save(self.root, self.base, {
            "kind": "global", "text": text, "expectedSha": current["sha256"]})
        self.assertTrue(first["ok"], first)
        self.assertNotIn("\r", (self.root / "sleuth.config.yaml")
                         .read_bytes().decode("utf-8"))
        second = prep.action_save(self.root, self.base, {
            "kind": "global", "text": text, "expectedSha": first["sha256"]})
        self.assertTrue(second["ok"], second)

    def test_config_backups_restore_conflict_and_rebackup(self):
        path = self.root / "sleuth.config.yaml"
        current = prep.action_read(self.root, self.base, {"kind": "global"})
        self.assertEqual(prep.action_config_backups(self.root, self.base, {"kind": "global"})["backups"], [])
        v2 = current["text"] + "\n# prep 第二版\n"
        first = prep.action_save(self.root, self.base, {
            "kind": "global", "text": v2, "expectedSha": current["sha256"]})
        self.assertTrue(first["ok"], first)
        v3 = v2 + "# prep 第三版\n"
        second = prep.action_save(self.root, self.base, {
            "kind": "global", "text": v3, "expectedSha": first["sha256"]})
        self.assertTrue(second["ok"], second)
        self.assertEqual(path.read_text(encoding="utf-8"), v3)

        listing = prep.action_config_backups(self.root, self.base, {"kind": "global"})
        self.assertTrue(listing["ok"])
        self.assertEqual(listing["total"], 2)
        self.assertEqual(listing["currentSha"], second["sha256"])
        latest, oldest = listing["backups"]
        self.assertEqual(latest["sha256"], first["sha256"])
        self.assertEqual(oldest["sha256"], current["sha256"])
        self.assertEqual(latest["bytes"], len(v2.encode("utf-8")))
        self.assertTrue(latest["path"].endswith("/" + latest["name"])
                        or latest["path"].endswith("\\" + latest["name"]))

        stale = prep.action_config_restore(self.root, self.base, {
            "kind": "global", "name": latest["name"], "backupSha": latest["sha256"],
            "expectedSha": current["sha256"]})
        self.assertFalse(stale["ok"])
        self.assertTrue(stale["conflict"])
        self.assertEqual(path.read_text(encoding="utf-8"), v3)
        self.assertEqual(len(prep.action_config_backups(self.root, self.base, {"kind": "global"})["backups"]), 2)
        changed_backup = prep.action_config_restore(self.root, self.base, {
            "kind": "global", "name": latest["name"], "backupSha": "not-the-backup",
            "expectedSha": second["sha256"]})
        self.assertFalse(changed_backup["ok"])
        self.assertTrue(changed_backup["conflict"])
        self.assertEqual(path.read_text(encoding="utf-8"), v3)

        restored = prep.action_config_restore(self.root, self.base, {
            "kind": "global", "name": latest["name"], "backupSha": latest["sha256"],
            "expectedSha": second["sha256"]})
        self.assertTrue(restored["ok"], restored)
        self.assertEqual(restored["restored"], latest["name"])
        self.assertEqual(restored["sha256"], first["sha256"])
        self.assertTrue(restored["backup"])
        self.assertEqual(path.read_text(encoding="utf-8"), v2)
        after = prep.action_config_backups(self.root, self.base, {"kind": "global"})
        self.assertEqual(after["total"], 3)
        safety = next(row for row in after["backups"] if row["path"] == restored["backup"])
        self.assertEqual(safety["sha256"], second["sha256"])

        back_to_v3 = prep.action_config_restore(self.root, self.base, {
            "kind": "global", "name": safety["name"], "backupSha": safety["sha256"],
            "expectedSha": restored["sha256"]})
        self.assertTrue(back_to_v3["ok"], back_to_v3)
        self.assertEqual(path.read_text(encoding="utf-8"), v3)
        self.assertEqual(prep.action_config_backups(self.root, self.base, {"kind": "global"})["total"], 4)

    def test_config_restore_rejects_unknown_invalid_or_foreign_backups(self):
        path = self.root / "sleuth.config.yaml"
        original = path.read_text(encoding="utf-8")
        current = prep.action_read(self.root, self.base, {"kind": "global"})
        backups = self.base / "workspace" / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        invalid_name = "20260101T000000000000-sleuth.config.yaml"
        (backups / invalid_name).write_text("schema: [\n", encoding="utf-8")
        bad = prep.action_config_restore(self.root, self.base, {
            "kind": "global", "name": invalid_name, "expectedSha": current["sha256"]})
        self.assertFalse(bad["ok"])
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual(len(list(backups.iterdir())), 1, "无效备份不应先写恢复前备份")
        for name in ["../sleuth.config.yaml", "nested/20260101T000000000000-sleuth.config.yaml",
                     "20260101T000000000000-other.yaml", "20260101T000000000000-sleuth.config.yaml/"]:
            with self.assertRaises(prep.PrepError) as raised:
                prep.action_config_restore(self.root, self.base, {
                    "kind": "global", "name": name, "expectedSha": current["sha256"]})
            self.assertEqual(raised.exception.code, "E_ARGS")
        with self.assertRaises(prep.PrepError) as missing:
            prep.action_config_restore(self.root, self.base, {
                "kind": "global", "name": "20260101T000000000001-sleuth.config.yaml",
                "expectedSha": current["sha256"]})
        self.assertEqual(missing.exception.code, "E_BACKUP_NOT_FOUND")
        with self.assertRaises(prep.PrepError) as wrong_kind:
            prep.action_config_backups(self.root, self.base, {"kind": "seed"})
        self.assertEqual(wrong_kind.exception.code, "E_ARGS")
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_recipe_backups_only_list_that_recipe(self):
        saved = prep.action_save(self.root, self.base, {
            "kind": "recipe", "id": "gepa-default",
            "text": prep.action_read(self.root, self.base, {"kind": "recipe", "id": "gepa-default"})["text"],
            "expectedSha": prep.action_read(self.root, self.base, {"kind": "recipe", "id": "gepa-default"})["sha256"]})
        self.assertTrue(saved["ok"], saved)
        global_config = prep.action_read(self.root, self.base, {"kind": "global"})
        prep.action_save(self.root, self.base, {
            "kind": "global", "text": global_config["text"] + "\n# 全局备份\n",
            "expectedSha": global_config["sha256"]})
        recipe_rows = prep.action_config_backups(self.root, self.base, {"kind": "recipe", "id": "gepa-default"})["backups"]
        global_rows = prep.action_config_backups(self.root, self.base, {"kind": "global"})["backups"]
        self.assertEqual(len(recipe_rows), 1)
        self.assertTrue(recipe_rows[0]["name"].endswith("-gepa-default.yaml"))
        self.assertEqual(len(global_rows), 1)
        self.assertTrue(global_rows[0]["name"].endswith("-sleuth.config.yaml"))

    def test_recipe_validate_save_and_backup(self):
        current = prep.action_read(self.root, self.base,
                                   {"kind": "recipe", "id": "gepa-default"})
        text = current["text"].replace("population: 4", "population: 2")
        self.assertNotEqual(text, current["text"])
        result = prep.action_save(self.root, self.base, {
            "kind": "recipe", "id": "gepa-default",
            "text": text, "expectedSha": current["sha256"]})
        self.assertTrue(result["ok"])
        self.assertIn("population: 2",
                      (self.root / "config" / "rsi" / "recipes"
                       / "gepa-default.yaml").read_text(encoding="utf-8"))
        bad = prep.action_validate(self.root, self.base, {
            "kind": "recipe", "id": "gepa-default",
            "text": "id: gepa-default\nloop: nope\n"})
        self.assertFalse(bad["ok"])

    def test_validate_recipe_rejects_path_like_id(self):
        config = self.root / "sleuth.config.yaml"
        before = config.read_text(encoding="utf-8")
        bad = prep.action_validate(self.root, self.base, {
            "kind": "recipe", "id": "../sleuth.config",
            "text": "id: x\nloop: gepa\n"})
        self.assertFalse(bad["ok"])
        self.assertEqual(config.read_text(encoding="utf-8"), before)
        bad_abs = prep.action_validate(self.root, self.base, {
            "kind": "recipe", "id": str(self.root / "evil"),
            "text": "id: evil\nloop: gepa\n"})
        self.assertFalse(bad_abs["ok"])
        self.assertFalse((self.root / "evil.yaml").exists())

    def test_seed_read_slice_and_outside_root(self):
        data = prep.action_read(self.root, self.base, {
            "kind": "seed", "path": "skills/diagnose/SKILL.md",
            "target": "skill", "component": "diagnose.routing_hints"})
        self.assertTrue(data["ok"])
        self.assertTrue(data["allowed"])
        sliced = prep.action_seed_slice(self.root, self.base, {
            "path": "skills/diagnose/SKILL.md", "start": 1, "end": 3,
            "target": "skill", "component": "diagnose.routing_hints"})
        self.assertEqual(sliced["start"], 1)
        self.assertIn("name: diagnose", sliced["text"])
        with self.assertRaises(prep.PrepError):
            prep.action_read(self.root, self.base,
                             {"kind": "seed", "path": "../outside.md"})

    def test_effective_layers_and_override(self):
        data = prep.action_effective(self.root, self.base,
                                     {"draft": self.draft()})
        self.assertTrue(data["ok"])
        self.assertEqual(data["loop"], "gepa")
        self.assertEqual(data["params"]["population"], 2)
        self.assertEqual(data["budget"]["target_runs"], 4)
        sources = {row["key"]: row["source"] for row in data["paramDetail"]}
        self.assertEqual(sources["population"], "本次实验覆盖")
        population = next(row for row in data["paramDetail"]
                          if row["key"] == "population")
        self.assertGreaterEqual(len(population["layers"]), 3)
        # recipe 优先：显式 recipe 时 policy.experiment.loops 不再叠加；不用 recipe 才读它。
        config = yaml.safe_load((self.root / "sleuth.config.yaml")
                                .read_text(encoding="utf-8"))
        config["evolution"]["policy"]["experiment"]["loops"] = {
            "gepa": {"params": {"population": 9}, "budget": {"target_runs": 9}},
        }
        (self.root / "sleuth.config.yaml").write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8")
        no_override = self.draft(override={"params": {}, "budget": {}, "seed": 0})
        with_recipe = prep.action_effective(self.root, self.base,
                                            {"draft": no_override})
        self.assertEqual(with_recipe["params"]["population"], 4)
        without_recipe = prep.action_effective(
            self.root, self.base, {"draft": self.draft(
                recipe="", override={"params": {}, "budget": {}, "seed": 0})})
        self.assertEqual(without_recipe["params"]["population"], 9)
        self.assertEqual(without_recipe["budget"]["target_runs"], 9)
        bad = prep.action_effective(self.root, self.base, {
            "draft": self.draft(override={"params": {"nope": 1}})})
        self.assertFalse(bad["ok"])

    def test_materials_ready_and_missing(self):
        data = prep.action_materials(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(data["ok"])
        self.assertEqual(data["summary"]["blocked"], 0)
        self.assertTrue(data["summary"]["ready"])
        missing = prep.action_materials(self.root, self.base, {
            "draft": self.draft(seed={}, samples={})})
        ids = {row["id"]: row["status"] for row in missing["materials"]}
        # 种子还能从现有文件选，因此是 convertible 而不是 missing。
        self.assertEqual(ids["seed"], "convertible")
        self.assertEqual(ids["eval"], "missing")

    def test_protocol_items(self):
        data = prep.action_protocol(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(data["ok"])
        ids = {item["id"] for item in data["items"]}
        self.assertIn("goal", ids)
        self.assertIn("object", ids)
        self.assertIn("user-0", ids)
        self.assertGreater(data["counts"]["enforced"], 0)
        scoring = next(item for item in data["items"] if item["id"] == "scoring")
        self.assertIn("主指标 case_hit", scoring["detail"])
        self.assertIn("主成本维度 tokens", scoring["detail"])
        self.assertIn("质量不许下降（delta=0）", scoring["detail"])
        self.assertIn("主成本至少降低 10%", scoring["detail"])
        self.assertIn("成本上升上限 10%", scoring["detail"])
        self.assertNotIn("未配置", scoring["detail"])

    def test_protocol_scoring_uses_effective_defaults_and_overrides(self):
        config_path = self.root / "sleuth.config.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        # 删除显式值时仍展示加载器提供的默认值，而不是假报未配置。
        config["evolution"]["policy"].pop("objective", None)
        config["evolution"]["policy"].pop("cost", None)
        config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        data = prep.action_protocol(self.root, self.base, {"draft": self.draft()})
        scoring = next(item for item in data["items"] if item["id"] == "scoring")
        self.assertIn("主指标 case_hit", scoring["detail"])
        self.assertIn("生效策略（含默认值）", scoring["source"])
        config["evolution"]["policy"].update({
            "objective": {"primary": "root_cause"},
            "cost": {"primary_dimension": "calls", "delta": 0.03,
                     "epsilon": 0.25, "B": 0},
        })
        config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        data = prep.action_protocol(self.root, self.base, {"draft": self.draft()})
        detail = next(item["detail"] for item in data["items"] if item["id"] == "scoring")
        self.assertIn("主指标 root_cause", detail)
        self.assertIn("主成本维度 calls", detail)
        self.assertIn("允许的质量下降 delta=0.03", detail)
        self.assertIn("主成本至少降低 25%", detail)
        self.assertIn("成本上升上限 0%", detail)
        config["evolution"]["policy"]["objective"]["primary"] = None
        config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "objective.primary"):
            prep.action_protocol(self.root, self.base, {"draft": self.draft()})

    def test_generate_bundle_and_spec(self):
        data = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(data["ok"], data.get("errors"))
        bundle = self.root / data["dir"]
        spec = yaml.safe_load((bundle / "experiment.yaml").read_text(encoding="utf-8"))
        ExperimentSpec.from_dict(spec).validate()
        self.assertEqual(spec["target"], "skill")
        self.assertEqual(spec["component"], "diagnose.routing_hints")
        self.assertEqual(spec["arms"][0]["loop"], "gepa")
        self.assertEqual(spec["samples"]["eval"], ["S-1"])
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], "rsi-prep-v1")
        self.assertEqual(manifest["seedSha256"], prep.sha256_text(SKILL))
        self.assertTrue((bundle / "AGENT-TASK.md").is_file())
        self.assertIn("实验任务", data["task"])
        self.assertIn("arms init", data["commands"]["init"])

    def test_generate_auto_multifile_seed_from_scope(self):
        (self.root / "scripts").mkdir(parents=True, exist_ok=True)
        (self.root / "scripts" / "src_fetch.py").write_text("timeout = 30\n", encoding="utf-8")
        catalog = self.root / "source-catalog.d"
        catalog.mkdir(parents=True, exist_ok=True)
        (catalog / "cann.yaml").write_text("id: cann\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email",
                        "prep@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "Prep"], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-qm", "prep fixture"], check=True)
        draft = self.draft(
            scopeRegions=["diagnose.routing_hints", "tooling.source_fetch"])
        draft.pop("seed", None)
        data = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(data["ok"], data.get("errors"))
        spec = data["spec"]
        self.assertEqual(spec["seed_text"], "")
        self.assertEqual(
            set(spec["seed_files"]),
            {"skills/diagnose/SKILL.md", "scripts/src_fetch.py",
             "source-catalog.d/cann.yaml"})
        self.assertEqual(len(spec["seed_meta"]["regions"]), 2)
        experiment = ExperimentSpec.from_dict(spec).validate()
        session = ExperimentSession(experiment)
        action = session.next_action()
        self.assertEqual(action["action"]["kind"], "evaluate")
        self.assertEqual(action["action"]["files"], spec["seed_files"])
        restored = ExperimentSession.from_dict(session.to_dict())
        self.assertEqual(restored.to_dict()["spec"]["seed_files"], spec["seed_files"])

    def test_prep_load_restores_scope_runtime_limits_and_version_without_run_identity(self):
        extra = self.root / "skills" / "diagnose" / "extra" / "note.md"
        extra.parent.mkdir(parents=True, exist_ok=True)
        extra.write_text("excluded\n", encoding="utf-8")
        source = self.root / "scripts" / "src_fetch.py"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("timeout = 30\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email",
                        "prep@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "Prep"], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-qm", "prep fixture"], check=True)
        old_head = prep._git_head(self.root)
        draft = self.draft(
            experimentName="d19-scope-roundtrip",
            scopeRegions=["diagnose.routing_hints", "tooling.source_fetch"],
            scopeInclude=["./skills/diagnose/SKILL.md", "skills/diagnose/SKILL.md"],
            scopeExclude=[r".\skills\diagnose\extra\\"])
        draft.pop("seed", None)
        generated = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(generated["ok"], generated.get("errors"))
        self.assertEqual(generated["spec"]["seed_meta"]["scopeInclude"],
                         ["skills/diagnose/SKILL.md"])
        self.assertEqual(generated["spec"]["seed_meta"]["scopeExclude"],
                         ["skills/diagnose/extra"])
        self.assertEqual(generated["manifest"]["scopeInclude"], ["skills/diagnose/SKILL.md"])
        self.assertEqual(generated["manifest"]["scopeExclude"], ["skills/diagnose/extra"])
        self.assertEqual(set(generated["spec"]["seed_files"]),
                         {"skills/diagnose/SKILL.md", "scripts/src_fetch.py"})

        bundle = self.root / generated["dir"]
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
        manifest["baseRev"] = old_head
        manifest["head"] = old_head
        (bundle / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (bundle / "state.json").write_text(json.dumps({
            "phase": "arm", "paused": True, "stop_reason": "budget",
            "runId": "old-run", "sessionId": "old-session",
            "pending": {"kind": "evaluate"},
            "automation": {"mode": "automatic", "started_epoch": 123,
                           "limits": {"max_seconds": 3600, "target_score": 0.85}},
        }), encoding="utf-8")

        loaded = prep.action_prep_load(self.root, self.base, {"id": generated["id"]})
        self.assertTrue(loaded["ok"], loaded.get("errors"))
        restored = loaded["draft"]
        self.assertEqual(restored["scopeInclude"], ["skills/diagnose/SKILL.md"])
        self.assertEqual(restored["scopeExclude"], ["skills/diagnose/extra"])
        self.assertEqual(restored["maxSeconds"], 3600)
        self.assertEqual(restored["targetScore"], 0.85)
        self.assertIn("-reuse-", restored["experimentName"])
        for identity in ("runId", "sessionId", "phase", "paused", "stop_reason",
                         "pending", "automation", "mode", "started_epoch"):
            self.assertNotIn(identity, restored)
        self.assertEqual(set(loaded["package"]["version"]),
                         {"baseRev", "currentRev", "changed"})
        self.assertEqual(loaded["version"]["baseRev"], old_head)
        self.assertEqual(loaded["version"]["currentRev"], old_head)
        self.assertFalse(loaded["version"]["changed"])
        self.assertFalse(any("版本已变化" in warning for warning in loaded["warnings"]))

        with mock.patch.object(prep, "_git_head", return_value="newrev"):
            changed = prep.action_prep_load(self.root, self.base, {"id": generated["id"]})
        self.assertTrue(changed["version"]["changed"])
        self.assertEqual(changed["version"]["baseRev"], old_head)
        self.assertEqual(changed["version"]["currentRev"], "newrev")
        self.assertEqual(changed["draft"]["baseRev"], old_head)
        self.assertTrue(any("版本已变化" in warning for warning in changed["warnings"]))
        self.assertEqual(changed["draft"]["scopeInclude"], ["skills/diagnose/SKILL.md"])
        self.assertEqual(changed["draft"]["scopeExclude"], ["skills/diagnose/extra"])
        # 恢复草稿携带历史 seed.files；之后在范围里排除其中一个文件，生成时必须同样剔除。
        edited = changed["draft"]
        edited["experimentName"] = "d19-explicit-scope-exclude"
        edited["scopeExclude"] = ["scripts/src_fetch.py"]
        regenerated = prep.action_generate(self.root, self.base, {"draft": edited})
        self.assertTrue(regenerated["ok"], regenerated.get("errors"))
        self.assertEqual(set(regenerated["spec"]["seed_files"]),
                         {"skills/diagnose/SKILL.md"})
        self.assertEqual(regenerated["spec"]["seed_meta"]["scopeExclude"],
                         ["scripts/src_fetch.py"])
        preview = prep.action_scope_preview(self.root, self.base, {"draft": edited})
        self.assertEqual(preview["count"], 1)
        self.assertEqual([row["path"] for row in preview["files"]],
                         ["skills/diagnose/SKILL.md"])

    def test_scope_seed_limit_reports_total_and_directory_exclusion_recovers(self):
        from evolve.regions import resolve_scope

        scope = resolve_scope(["diagnose.routing_hints"])
        names = ["skills/diagnose/SKILL.md"] + [
            f"skills/diagnose/extra/part-{index:03d}.md" for index in range(100)
        ]
        texts = {name: ("core" if index == 0 else "x") for index, name in enumerate(names)}
        with mock.patch.object(prep, "_git_files", return_value=names), \
                mock.patch.object(prep, "_git_show", side_effect=lambda root, rev, name: texts.get(name)):
            with self.assertRaises(prep.PrepError) as caught:
                prep._scope_seed_files(self.root, "rev", scope)
            message = str(caught.exception)
            self.assertIn("101 个文件", message)
            self.assertIn("104 B（104 字节）", message)
            self.assertIn("最多 100 个文件、512 KiB（524288 字节）", message)
            self.assertIn("“高级设置”的“排除文件或目录”", message)
            self.assertIn("只会增加文件，不能缩小范围", message)
            recovered = prep.action_scope_preview(self.root, self.base, {"draft": {
                "scopeRegions": ["diagnose.routing_hints"],
                "baseRev": "rev",
                "scopeExclude": ["skills/diagnose/extra"],
            }})
            self.assertTrue(recovered["ok"], recovered.get("error"))
            self.assertEqual(recovered["count"], 1)
            self.assertEqual([row["path"] for row in recovered["files"]], ["skills/diagnose/SKILL.md"])

    def test_scope_seed_preview_reports_actual_bytes_and_512_kib_limit(self):
        from evolve.regions import resolve_scope

        scope = resolve_scope(["diagnose.routing_hints"])
        names = ["skills/diagnose/SKILL.md", "skills/diagnose/extra.md"]
        texts = {names[0]: "a" * 400000, names[1]: "b" * 200000}
        draft = {"scopeRegions": ["diagnose.routing_hints"], "baseRev": "rev"}
        with mock.patch.object(prep, "_git_files", return_value=names), \
                mock.patch.object(prep, "_git_show", side_effect=lambda root, rev, name: texts.get(name)):
            data = prep.action_scope_preview(self.root, self.base, {"draft": draft})
        self.assertFalse(data["ok"])
        message = data["error"]["message"]
        self.assertIn("2 个文件", message)
        self.assertIn("585.9 KiB（600000 字节）", message)
        self.assertIn("最多 100 个文件、512 KiB（524288 字节）", message)
        self.assertIn("排除文件或目录", message)

    def test_scope_seed_rejects_traversal_absolute_and_missing_extra_paths(self):
        from evolve.regions import resolve_scope

        scope = resolve_scope(["diagnose.routing_hints"])
        names = ["skills/diagnose/SKILL.md", "eval/holdout.yaml"]
        texts = {names[0]: "route", names[1]: "sealed: true\n"}
        cases = {
            "../skills/diagnose/SKILL.md": "包含“..”路径分量",
            r"..\skills\diagnose\SKILL.md": "包含“..”路径分量",
            "skills/diagnose/../../eval/holdout.yaml": "包含“..”路径分量",
            "/etc/passwd": "是绝对路径",
            "//server/share/file": "是绝对路径",
            "C:/Windows/win.ini": "是绝对路径",
            r"C:\Windows\win.ini": "是绝对路径",
            "skills/diagnose/not-there.md": "不存在于固定 Git 基线",
        }
        def listed(root, rev, prefix):
            return [name for name in names
                    if name == prefix or name.startswith(prefix.rstrip("/") + "/")]

        with mock.patch.object(prep, "_git_files", side_effect=listed), \
                mock.patch.object(prep, "_git_show", side_effect=lambda root, rev, name: texts.get(name)):
            for raw, expected in cases.items():
                with self.subTest(raw=raw), self.assertRaises(prep.PrepError) as caught:
                    prep._scope_seed_files(self.root, "rev", scope, [raw])
                self.assertEqual(caught.exception.code, "E_SCOPE")
                self.assertIn(expected, str(caught.exception))
                self.assertIn(raw.replace("\\", "/"), str(caught.exception))
            with self.assertRaises(prep.PrepError) as caught:
                prep._scope_seed_files(self.root, "rev", scope, ["eval/holdout.yaml"])
            self.assertIn("不在已选修改范围内", str(caught.exception))

    def test_scope_seed_rejects_unsafe_excludes_but_keeps_relative_forms(self):
        from evolve.regions import resolve_scope

        scope = resolve_scope(["diagnose.routing_hints"])
        names = ["skills/diagnose/SKILL.md", "skills/diagnose/extra/note.md"]
        texts = {name: "route" for name in names}
        with mock.patch.object(prep, "_git_files", return_value=names), \
                mock.patch.object(prep, "_git_show", side_effect=lambda root, rev, name: texts.get(name)):
            for raw, expected in {
                "../eval": "包含“..”路径分量",
                r"..\eval": "包含“..”路径分量",
                "/skills/diagnose": "是绝对路径",
                "C:/Windows": "是绝对路径",
            }.items():
                with self.subTest(raw=raw), self.assertRaises(prep.PrepError) as caught:
                    prep._scope_seed_files(self.root, "rev", scope, None, [raw])
                self.assertEqual(caught.exception.code, "E_SCOPE")
                self.assertIn(expected, str(caught.exception))
            kept = prep._scope_seed_files(
                self.root, "rev", scope, [r".\skills\diagnose\extra\note.md"],
                ["./skills/diagnose/extra/"])
            self.assertEqual(sorted(kept), ["skills/diagnose/SKILL.md"])
            data = prep.action_scope_preview(self.root, self.base, {"draft": {
                "scopeRegions": ["diagnose.routing_hints"], "baseRev": "rev",
                "scopeInclude": ["../eval/holdout.yaml"],
            }})
            self.assertFalse(data["ok"])
            self.assertIn("包含“..”路径分量", data["error"]["message"])

    def test_generate_rejects_absolute_or_traversal_in_explicit_seed_files(self):
        for index, raw in enumerate((
                "scripts/src_fetch.py/../../eval/holdout.yaml",
                "/scripts/src_fetch.py",
                "C:/eval/holdout.yaml",
                r"..\eval\holdout.yaml",
        )):
            draft = self.draft(
                experimentName=f"b13-bad-seed-{index}", target="tooling",
                component="tooling.source_fetch",
                scopeRegions=["tooling.source_fetch"],
                seed={"kind": "files", "files": {raw: "sealed: true\n"}})
            data = prep.action_generate(self.root, self.base, {"draft": draft})
            with self.subTest(raw=raw):
                self.assertFalse(data["ok"])
                self.assertTrue(any(
                    "初始文件路径" in error
                    and ("包含“..”路径分量" in error or "是绝对路径" in error)
                    for error in data["errors"]), data["errors"])
                self.assertFalse((self.base / "workspace" / "prep" / draft["experimentName"]).exists())

    def test_generate_normalizes_safe_seed_file_key_and_rejects_alias_collision(self):
        draft = self.draft(
            experimentName="b13-safe-seed", target="skill",
            component="diagnose.routing_hints", scopeRegions=["diagnose.routing_hints"],
            seed={"kind": "files", "files": {r".\skills\diagnose\SKILL.md": SKILL}})
        data = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(data["ok"], data.get("errors"))
        self.assertEqual(list(data["spec"]["seed_files"]), ["skills/diagnose/SKILL.md"])
        draft["experimentName"] = "b13-alias-seed"
        draft["seed"]["files"] = {
            "skills/diagnose/SKILL.md": SKILL,
            "./skills/diagnose/SKILL.md": SKILL + "\n",
        }
        data = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertFalse(data["ok"])
        self.assertTrue(any("指向同一个仓库路径" in error for error in data["errors"]))
        self.assertFalse((self.base / "workspace" / "prep" / draft["experimentName"]).exists())

    def test_goal_preset_freezes_policy_and_exploration_without_global_write(self):
        before = (self.root / "sleuth.config.yaml").read_bytes()
        draft = self.draft(goalPreset="calls", confirmMaterials=True)
        data = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(data["ok"], data.get("errors"))
        bundle = self.root / data["dir"]
        policy = yaml.safe_load((bundle / "policy.yaml").read_text(encoding="utf-8"))
        self.assertEqual(policy["cost"]["primary_dimension"], "calls")
        self.assertEqual(policy["cost"]["delta"], 0)
        self.assertEqual(policy["cost"]["epsilon"], 0.1)
        self.assertFalse(data["manifest"]["exploratory"])
        self.assertEqual(data["spec"]["workbench"]["goalPreset"], "calls")
        self.assertEqual((self.root / "sleuth.config.yaml").read_bytes(), before)
        reopened = prep.action_prep_load(self.root, self.base, {"id": data["id"], "reuse": False})
        self.assertEqual(reopened["draft"]["experimentName"], data["id"])
        self.assertEqual(reopened["draft"]["goalPreset"], "calls")
        copied = prep.action_prep_load(self.root, self.base, {"id": data["id"]})
        self.assertIn("-reuse-", copied["draft"]["experimentName"])
        explored = prep.action_generate(self.root, self.base, {"draft": self.draft(
            experimentName="custom-explore")})
        self.assertTrue(explored["manifest"]["exploratory"])
        self.assertIn("不能据此直接采纳", explored["task"])
        with self.assertRaisesRegex(prep.PrepError, "未知的实验目标"):
            prep._draft_policy(self.root, self.draft(goalPreset="unknown"))

    def test_sample_answers_are_visible_except_protected_purposes(self):
        sample = self.root / "eval" / "samples" / "S-1.yaml"
        for purpose in ("regression", "test", "holdout"):
            sample.write_text(SAMPLE.replace("purpose: regression", "purpose: " + purpose), encoding="utf-8")
            data = prep.action_read(self.root, self.base, {"kind": "sample", "id": "S-1"})["sample"]
            self.assertTrue(data["path"])
            self.assertEqual(data["version"], "未记录")
            if purpose == "regression":
                self.assertTrue(data["contentDigest"])
                self.assertEqual(data["contentDigest"], data["currentDigest"])
                self.assertEqual(data["fileSha256"],
                                 hashlib.sha256(sample.read_bytes()).hexdigest())
                self.assertIn("resolution", data["expected"])
            else:
                self.assertIsNone(data["expected"])
                self.assertIsNone(data["rubric"])
                self.assertIsNone(data["hasGroundTruth"])
                self.assertIsNone(data["contentDigest"])
                self.assertIsNone(data["currentDigest"])
                self.assertIsNone(data["fileSha256"])
                self.assertIn("受保护", data["digestAccess"])

    def test_judge_preview_checks_location_scope_size_and_digest(self):
        judge = self.root / "judge.json"
        judge.write_text('{"meta": {"agent": "demo"}, "candidate": {"S-1": 1}}',
                         encoding="utf-8")
        digest = hashlib.sha256(judge.read_bytes()).hexdigest()
        store = open_store(self.base)
        store.append("experiment", {
            "experiment": {
                "judge_sha256": digest,
                "validation": {"input": {"judge": str(judge)}},
            },
        }, experiment_id="EX-J")
        event_id = next(row["event_id"] for row in store.read()
                        if row.get("experiment_id") == "EX-J"
                        and row.get("kind") == "experiment")
        ok = prep.action_judge_preview(self.root, self.base, {"eventId": event_id})
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(ok["status"], "ok")
        self.assertIn("demo", ok["text"])
        judge.write_text('{"meta": {"agent": "changed"}}', encoding="utf-8")
        changed = prep.action_judge_preview(self.root, self.base, {"eventId": event_id})
        self.assertEqual(changed["status"], "digest_mismatch")
        self.assertIsNone(changed["text"])
        outside = self.root.parent / (self.root.name + "-outside-judge.json")
        outside.write_text("{}", encoding="utf-8")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        store.append("experiment", {
            "experiment": {
                "judge_sha256": hashlib.sha256(outside.read_bytes()).hexdigest(),
                "validation": {"input": {"judge": str(outside)}},
            },
        }, experiment_id="EX-OUTSIDE")
        outside_event = next(row["event_id"] for row in store.read()
                             if row.get("experiment_id") == "EX-OUTSIDE"
                             and row.get("kind") == "experiment")
        blocked = prep.action_judge_preview(self.root, self.base, {"eventId": outside_event})
        self.assertEqual(blocked["status"], "outside_root")
        self.assertIsNone(blocked["text"])

        bad_event = prep.action_judge_preview(self.root, self.base, {"eventId": "bad;event"})
        self.assertFalse(bad_event["ok"])
        self.assertEqual(bad_event["reason"], "bad_event")
        missing = prep.action_judge_preview(self.root, self.base, {"eventId": "missing"})
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["reason"], "not_found")

        store.append("experiment", {
            "experiment": {
                "validation": {"input": {"judge": str(self.root / "missing-judge.json")}},
            },
        }, experiment_id="EX-MISSING-JUDGE")
        missing_event = next(row["event_id"] for row in store.read()
                             if row.get("experiment_id") == "EX-MISSING-JUDGE"
                             and row.get("kind") == "experiment")
        missing = prep.action_judge_preview(self.root, self.base, {"eventId": missing_event})
        self.assertEqual(missing["status"], "missing")

        judge.write_text('{"meta": {"agent": "nohash"}}', encoding="utf-8")
        store.append("experiment", {
            "experiment": {
                "validation": {"input": {"judge": str(judge)}},
            },
        }, experiment_id="EX-NO-JUDGE-SHA")
        no_sha_event = next(row["event_id"] for row in store.read()
                            if row.get("experiment_id") == "EX-NO-JUDGE-SHA"
                            and row.get("kind") == "experiment")
        no_sha = prep.action_judge_preview(self.root, self.base, {"eventId": no_sha_event})
        self.assertEqual(no_sha["status"], "digest_missing")

        large = self.root / "large-judge.json"
        large.write_bytes(b"x" * (prep.JUDGE_PREVIEW_LIMIT + 1))
        store.append("experiment", {
            "experiment": {
                "judge_sha256": hashlib.sha256(large.read_bytes()).hexdigest(),
                "validation": {"input": {"judge": str(large)}},
            },
        }, experiment_id="EX-LARGE-JUDGE")
        large_event = next(row["event_id"] for row in store.read()
                           if row.get("experiment_id") == "EX-LARGE-JUDGE"
                           and row.get("kind") == "experiment")
        too_large = prep.action_judge_preview(self.root, self.base, {"eventId": large_event})
        self.assertEqual(too_large["status"], "too_large")
        self.assertIsNone(too_large["text"])

    def test_list_and_load_prep_bundle(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        listed = prep.action_preps(self.root, self.base)
        self.assertTrue(listed["ok"])
        row = next(item for item in listed["preps"]
                   if item["id"] == "prep-gepa-test")
        self.assertEqual(row["kind"], "experiment")
        self.assertEqual(row["loop"], "gepa")
        self.assertFalse(row["broken"])
        loaded = prep.action_prep_load(self.root, self.base, {"id": "prep-gepa-test"})
        self.assertTrue(loaded["ok"], loaded.get("errors"))
        draft = loaded["draft"]
        self.assertEqual(draft["loop"], "gepa")
        self.assertEqual(draft["recipe"], "gepa-default")
        self.assertEqual(draft["samples"]["eval"], ["S-1"])
        self.assertEqual(draft["goal"], "验证路由提示改写")
        self.assertEqual(draft["userRules"], ["不修改 phase 与工具"])
        self.assertIn("-reuse-", draft["experimentName"])
        self.assertIn("实验任务", loaded["package"]["task"])
        self.assertIn("arms init", loaded["package"]["commands"]["init"])

    def test_list_and_load_policy_bundle(self):
        scenario = self.root / "scenario.json"
        scenario.write_text(json.dumps({
            "target_kind": "skill",
            "target_component": "diagnose.routing_hints",
            "samples": ["S-1"],
            "candidates": [{
                "draft": {
                    "target_kind": "skill",
                    "target_component": "diagnose.routing_hints",
                    "summary": "candidate",
                    "expected": "路由命中",
                    "risk": "无",
                    "rollback": "恢复原文",
                    "change": {"files": ["skills/diagnose/SKILL.md"],
                               "diff": "+ 路由提示"},
                },
                "scores": {"S-1": 1, "objective": 1, "correct": 1},
            }],
            "alphaevolve": {"objective": "objective", "correctness": "correct",
                            "dimensions": {}, "seed": 0},
        }), encoding="utf-8")
        draft = self.draft(algorithmKind="policy", policyId="alphaevolve",
                           scenarioPath="scenario.json", loop="", recipe="",
                           seed={}, samples={})
        generated = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(generated["ok"], generated.get("errors"))
        listed = prep.action_preps(self.root, self.base)
        row = next(item for item in listed["preps"]
                   if item["id"] == generated["id"])
        self.assertEqual(row["kind"], "policy")
        loaded = prep.action_prep_load(self.root, self.base,
                                       {"id": generated["id"]})
        self.assertTrue(loaded["ok"], loaded.get("errors"))
        self.assertEqual(loaded["draft"]["algorithmKind"], "policy")
        self.assertEqual(loaded["draft"]["policyId"], "alphaevolve")
        self.assertIn("--policy alphaevolve", loaded["package"]["commands"]["run"])

    def test_broken_prep_is_listed_but_not_loadable(self):
        broken = self.base / "workspace" / "prep" / "broken-pack"
        broken.mkdir(parents=True)
        (broken / "AGENT-TASK.md").write_text("x", encoding="utf-8")
        listed = prep.action_preps(self.root, self.base)
        row = next(item for item in listed["preps"]
                   if item["id"] == "broken-pack")
        self.assertTrue(row["broken"])
        loaded = prep.action_prep_load(self.root, self.base, {"id": "broken-pack"})
        self.assertFalse(loaded["ok"])
        self.assertTrue(loaded["errors"])

    def test_reapo_prep_adds_eval_role_and_recipe(self):
        # 固定 train 角色的循环不接受 regression/test 训练样本；用 evaluation 样本。
        train = self.root / "eval" / "samples" / "S-1.yaml"
        train.write_text(SAMPLE.replace("purpose: regression", "purpose: evaluation"),
                         encoding="utf-8")
        sample = self.root / "eval" / "samples" / "S-2.yaml"
        sample.write_text(SAMPLE.replace("id: S-1", "id: S-2").replace(
            "purpose: regression", "purpose: evaluation").replace(
            "github/example/repo#1", "github/example/repo#2"), encoding="utf-8")
        draft = self.draft(loop="reapo", recipe="reapo-default",
                           samples={"train": ["S-1"], "eval": ["S-2"]},
                           override={"params": {}, "budget": {"target_runs": 3},
                                     "seed": 0})
        effective = prep.action_effective(self.root, self.base, {"draft": draft})
        self.assertTrue(effective["ok"], effective.get("errors"))
        self.assertEqual(effective["loop"], "reapo")
        self.assertEqual(effective["params"]["rounds"], 3)
        materials = prep.action_materials(self.root, self.base, {"draft": draft})
        ids = {row["id"]: row["status"] for row in materials["materials"]}
        self.assertEqual(ids["train"], "prepared")
        self.assertEqual(ids["eval"], "prepared")
        generated = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(generated["ok"], generated.get("errors"))
        spec = yaml.safe_load((self.root / generated["files"]["experiment"])
                              .read_text(encoding="utf-8"))
        self.assertEqual(spec["arms"][0]["loop"], "reapo")
        self.assertEqual(spec["arms"][0]["recipe"], "reapo-default")
        self.assertIn("--kind optimize", generated["commands"]["applyOptimize"])

    def test_reapo_prep_rejects_regression_train_sample(self):
        eval_sample = self.root / "eval" / "samples" / "S-2.yaml"
        eval_sample.write_text(SAMPLE.replace("id: S-1", "id: S-2").replace(
            "purpose: regression", "purpose: evaluation").replace(
            "github/example/repo#1", "github/example/repo#2"), encoding="utf-8")
        draft = self.draft(loop="reapo", recipe="reapo-default",
                           samples={"train": ["S-1"], "eval": ["S-2"]},
                           override={"params": {}, "budget": {"target_runs": 3},
                                     "seed": 0})
        result = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertFalse(result["ok"])
        self.assertTrue(any("regression" in item or "隔离" in item
                            for item in result["errors"]))

    def test_generate_policy_snapshot_commands_and_no_overwrite(self):
        first = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(first["ok"], first.get("errors"))
        bundle = self.root / first["dir"]
        self.assertTrue((bundle / "policy.yaml").is_file())
        self.assertIn("--policy", first["commands"]["init"])
        self.assertIn("--kind reflect", first["commands"]["applyReflect"])
        self.assertIn("--kind merge", first["commands"]["applyMerge"])
        self.assertIn("--actor", first["commands"]["handoff"])
        self.assertIn("--samples <样本文件路径>", first["commands"]["handoff"])
        again = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(again["ok"], again.get("errors"))
        self.assertTrue(again.get("recovered"))
        self.assertEqual(again["id"], first["id"])
        changed = prep.action_generate(self.root, self.base, {
            "draft": self.draft(goal="另一个实验目标")})
        self.assertFalse(changed["ok"])
        self.assertTrue(changed.get("exists"))
        (bundle / "state.json").write_text("{}", encoding="utf-8")
        forced = prep.action_generate(self.root, self.base, {
            "draft": self.draft(overwrite=True)})
        self.assertTrue(forced["ok"], forced.get("errors"))
        self.assertFalse((bundle / "state.json").exists())

    def test_generate_same_request_adopts_saved_package_without_rewriting(self):
        draft = self.draft()
        first = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(first["ok"], first.get("errors"))
        bundle = self.root / first["dir"]
        manifest_path = bundle / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertTrue(manifest.get("requestDigest"))
        self.assertEqual(manifest.get("warnings"), first.get("warnings"))
        before = {path.name: path.read_bytes() for path in bundle.iterdir() if path.is_file()}
        again = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(again["ok"], again.get("errors"))
        self.assertTrue(again.get("recovered"))
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(again["manifest"], manifest)
        self.assertEqual(again["task"], first["task"])
        self.assertEqual(again["commands"], first["commands"])
        self.assertEqual(len(list((self.base / "workspace" / "prep").iterdir())), 1)
        after = {path.name: path.read_bytes() for path in bundle.iterdir() if path.is_file()}
        self.assertEqual(after, before)
        changed = prep.action_generate(self.root, self.base, {
            "draft": self.draft(goal="另一个实验目标")})
        self.assertFalse(changed["ok"])
        self.assertTrue(changed.get("exists"))
        manifest_path.unlink()
        incomplete = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertFalse(incomplete["ok"])
        self.assertTrue(incomplete.get("exists"))
        self.assertFalse(manifest_path.exists())

    def test_generate_rejects_test_purpose_sample(self):
        path = self.root / "eval" / "samples" / "T-9.yaml"
        path.write_text(SAMPLE.replace("id: S-1", "id: T-9")
                        .replace("purpose: regression", "purpose: test"),
                        encoding="utf-8")
        draft = self.draft(samples={"eval": ["T-9"]})
        result = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertFalse(result["ok"])
        self.assertTrue(any("test" in item for item in result["errors"]))

    def test_generate_rejects_candidate_status_sample(self):
        path = self.root / "eval" / "samples" / "C-9.yaml"
        path.write_text(SAMPLE.replace("id: S-1", "id: C-9")
                        .replace("status: active", "status: candidate"),
                        encoding="utf-8")
        result = prep.action_generate(self.root, self.base, {
            "draft": self.draft(samples={"eval": ["C-9"]})})
        self.assertFalse(result["ok"])
        joined = " ".join(result["errors"])
        self.assertIn("C-9", joined)
        self.assertIn("未启用", joined)
        self.assertIn("candidate", joined)
        self.assertFalse((self.base / "workspace" / "prep" / "prep-gepa-test").exists())

    def test_run_start_accepts_active_sample_and_creates_state(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        started = prep.action_run_start(self.root, self.base, {
            "prepId": generated["id"], "mode": "manual"})
        self.assertTrue(started["ok"], started)
        bundle = self.root / generated["dir"]
        self.assertTrue((bundle / "state.json").is_file())
        self.assertTrue((bundle / "run.json").is_file())

    def test_run_start_retry_adopts_existing_state_and_run(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        payload = {"prepId": generated["id"], "mode": "manual", "maxSeconds": 120,
                   "targetScore": 0.5}
        started = prep.action_run_start(self.root, self.base, payload)
        self.assertTrue(started["ok"], started)
        bundle = self.root / generated["dir"]
        state_before = (bundle / "state.json").read_bytes()
        run_before = (bundle / "run.json").read_bytes()
        decisions_before = (bundle / "state.json.decisions.jsonl").read_bytes()
        again = prep.action_run_start(self.root, self.base, payload)
        self.assertTrue(again["ok"], again)
        self.assertTrue(again.get("recovered"))
        self.assertNotIn("rebuiltRegistration", again)
        self.assertEqual((bundle / "state.json").read_bytes(), state_before)
        self.assertEqual((bundle / "run.json").read_bytes(), run_before)
        self.assertEqual((bundle / "state.json.decisions.jsonl").read_bytes(),
                         decisions_before)
        self.assertEqual(len(prep.action_runs(self.root, self.base)["runs"]), 1)
        changed = prep.action_run_start(self.root, self.base, {
            "prepId": generated["id"], "mode": "assisted", "approvals": ["reflect"],
            "maxSeconds": 120, "targetScore": 0.5})
        self.assertFalse(changed["ok"])
        self.assertIn("执行方式或运行上限", " ".join(changed["errors"]))
        self.assertEqual((bundle / "state.json").read_bytes(), state_before)
        self.assertEqual((bundle / "run.json").read_bytes(), run_before)

    def test_run_start_rebuilds_missing_registration_from_state_only(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        payload = {"prepId": generated["id"], "mode": "manual"}
        started = prep.action_run_start(self.root, self.base, payload)
        self.assertTrue(started["ok"], started)
        bundle = self.root / generated["dir"]
        state_before = (bundle / "state.json").read_bytes()
        decisions_before = (bundle / "state.json.decisions.jsonl").read_bytes()
        original_run = json.loads((bundle / "run.json").read_text(encoding="utf-8"))
        (bundle / "run.json").unlink()
        recovered = prep.action_run_start(self.root, self.base, payload)
        self.assertTrue(recovered["ok"], recovered)
        self.assertTrue(recovered.get("recovered"))
        self.assertTrue(recovered.get("rebuiltRegistration"))
        self.assertEqual((bundle / "state.json").read_bytes(), state_before)
        self.assertEqual((bundle / "state.json.decisions.jsonl").read_bytes(),
                         decisions_before)
        rebuilt = json.loads((bundle / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rebuilt, original_run)
        self.assertEqual(rebuilt["started_at"], original_run["started_at"])
        self.assertEqual(recovered["run"]["prepId"], generated["id"])
        self.assertIsNone(recovered["run"]["agentSessionId"])
        self.assertEqual(len(prep.action_runs(self.root, self.base)["runs"]), 1)
        (bundle / "run.json").unlink()
        changed = prep.action_run_start(self.root, self.base, {
            "prepId": generated["id"], "mode": "assisted", "approvals": []})
        self.assertFalse(changed["ok"])
        self.assertFalse((bundle / "run.json").exists())
        self.assertEqual((bundle / "state.json").read_bytes(), state_before)

    def test_run_start_refuses_broken_state_or_registration_without_rewriting(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        payload = {"prepId": generated["id"], "mode": "manual"}
        started = prep.action_run_start(self.root, self.base, payload)
        self.assertTrue(started["ok"], started)
        bundle = self.root / generated["dir"]
        state_path = bundle / "state.json"
        run_path = bundle / "run.json"
        state_before = state_path.read_bytes()
        run_path.write_text("{not json", encoding="utf-8")
        bad_run = prep.action_run_start(self.root, self.base, payload)
        self.assertFalse(bad_run["ok"])
        self.assertIn("没有改动已有文件", " ".join(bad_run["errors"]))
        self.assertEqual(state_path.read_bytes(), state_before)
        self.assertEqual(run_path.read_text(encoding="utf-8"), "{not json")
        run_path.write_text(json.dumps({"schema": "rsi-run-registration-v1",
                                       "prep_id": "another-package", "state": str(state_path),
                                       "spec": str(bundle / "experiment.yaml"),
                                       "root": str(self.root), "started_at": "2000-01-01T00:00:00+00:00",
                                       "decisions": str(bundle / "state.json.decisions.jsonl")},
                                      ensure_ascii=False), encoding="utf-8")
        foreign = prep.action_run_start(self.root, self.base, payload)
        self.assertFalse(foreign["ok"])
        self.assertIn("属于别的执行包", " ".join(foreign["errors"]))
        self.assertEqual(state_path.read_bytes(), state_before)
        run_path.unlink()
        state_path.write_text(json.dumps({"state_schema": "rsi-experiment-v1", "prep": {
            "id": generated["id"], "bundle": str(bundle), "started_at": "x"}}), encoding="utf-8")
        broken_state = state_path.read_bytes()
        bad_state = prep.action_run_start(self.root, self.base, payload)
        self.assertFalse(bad_state["ok"])
        self.assertEqual(state_path.read_bytes(), broken_state)
        self.assertFalse(run_path.exists())

    def test_run_start_rejects_sample_disabled_after_generate(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        path = self.root / "eval" / "samples" / "S-1.yaml"
        path.write_text(SAMPLE.replace("status: active", "status: candidate"),
                        encoding="utf-8")
        started = prep.action_run_start(self.root, self.base, {
            "prepId": generated["id"], "mode": "manual"})
        self.assertFalse(started["ok"])
        joined = " ".join(started["errors"])
        self.assertIn("S-1", joined)
        self.assertIn("未启用", joined)
        self.assertIn("候选", joined)
        bundle = self.root / generated["dir"]
        self.assertFalse((bundle / "state.json").exists())
        self.assertFalse((bundle / "run.json").exists())

    def test_run_start_rejects_sample_changed_after_generate(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        path = self.root / "eval" / "samples" / "S-1.yaml"
        path.write_text(SAMPLE.replace("resolution: 修复路由", "resolution: 修复路由（已修改）"),
                        encoding="utf-8")
        started = prep.action_run_start(self.root, self.base, {
            "prepId": generated["id"], "mode": "manual"})
        self.assertFalse(started["ok"])
        joined = " ".join(started["errors"])
        self.assertIn("S-1", joined)
        self.assertIn("哈希变化", joined)
        bundle = self.root / generated["dir"]
        self.assertFalse((bundle / "state.json").exists())
        self.assertFalse((bundle / "run.json").exists())

    def test_run_start_rejects_missing_sample_after_generate(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        (self.root / "eval" / "samples" / "S-1.yaml").unlink()
        started = prep.action_run_start(self.root, self.base, {
            "prepId": generated["id"], "mode": "manual"})
        self.assertFalse(started["ok"])
        joined = " ".join(started["errors"])
        self.assertIn("S-1", joined)
        self.assertIn("已缺失", joined)
        bundle = self.root / generated["dir"]
        self.assertFalse((bundle / "state.json").exists())
        self.assertFalse((bundle / "run.json").exists())

    def test_run_start_rejects_regression_sample_in_fixed_role(self):
        train_sample = self.root / "eval" / "samples" / "S-2.yaml"
        train_sample.write_text(SAMPLE.replace("id: S-1", "id: S-2").replace(
            "purpose: regression", "purpose: evaluation").replace(
            "github/example/repo#1", "github/example/repo#2"), encoding="utf-8")
        eval_sample = self.root / "eval" / "samples" / "S-3.yaml"
        eval_sample.write_text(SAMPLE.replace("id: S-1", "id: S-3").replace(
            "purpose: regression", "purpose: evaluation").replace(
            "github/example/repo#1", "github/example/repo#3"), encoding="utf-8")
        draft = self.draft(loop="reapo", recipe="reapo-default",
                           samples={"train": ["S-2"], "eval": ["S-3"]},
                           override={"params": {}, "budget": {"target_runs": 3}, "seed": 0})
        generated = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(generated["ok"], generated.get("errors"))
        train_sample.write_text(train_sample.read_text(encoding="utf-8").replace(
            "purpose: evaluation", "purpose: regression"), encoding="utf-8")
        started = prep.action_run_start(self.root, self.base, {
            "prepId": generated["id"], "mode": "manual"})
        self.assertFalse(started["ok"])
        joined = " ".join(started["errors"])
        self.assertIn("S-2", joined)
        self.assertIn("样本角色不兼容", joined)
        bundle = self.root / generated["dir"]
        self.assertFalse((bundle / "state.json").exists())
        self.assertFalse((bundle / "run.json").exists())

    def test_generate_non_native_policy_card(self):
        scenario = {
            "target_kind": "skill",
            "samples": ["S-1"],
            "candidates": [{
                "draft": {
                    "target_kind": "skill",
                    "target_component": "diagnose.routing_hints",
                    "summary": "candidate",
                    "expected": "路由命中",
                    "risk": "无",
                    "rollback": "恢复原文",
                    "change": {"files": ["skills/diagnose/SKILL.md"],
                               "diff": "+ 路由提示"},
                },
                "scores": {"S-1": 1, "objective": 1, "correct": 1},
            }],
        }
        (self.root / "scenario.json").write_text(
            json.dumps(scenario), encoding="utf-8")
        draft = self.draft(algorithmKind="policy", policyId="alphaevolve",
                           scenarioPath="scenario.json", loop="", recipe="",
                           seed={}, samples={})
        generated = prep.action_generate(self.root, self.base, {"draft": draft})
        self.assertTrue(generated["ok"], generated.get("errors"))
        self.assertEqual(generated["kind"], "policy")
        self.assertIn("scenario.json", generated["files"]["scenario"])
        self.assertIn("--policy alphaevolve", generated["commands"]["run"])
        self.assertIn("AGENT-TASK", generated["files"]["task"])

    def test_generate_rejects_control_recipe_as_primary(self):
        data = prep.action_generate(self.root, self.base, {
            "draft": self.draft(loop="baseline", recipe="control")})
        self.assertFalse(data["ok"])
        self.assertTrue(any("control" in item for item in data["errors"]))

    def test_generate_rejects_missing_materials(self):
        data = prep.action_generate(self.root, self.base, {
            "draft": self.draft(seed={}, samples={})})
        self.assertFalse(data["ok"])
        self.assertTrue(any("样本" in item or "候选文本" in item
                            for item in data["errors"]))

    def test_generate_and_record_chain(self):
        """从生成的 spec 建状态、确定性驱动、写搜索记录，再经 open_store 读出。"""
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        spec_path = self.root / generated["files"]["experiment"]
        state = self.root / "chain-state.json"
        policy_path = self.root / generated["files"]["policy"]
        init = run_cli("experiment", "arms", "init", "--spec", str(spec_path),
                       "--state", str(state), "--root", str(self.root),
                       "--policy", str(policy_path))
        self.assertEqual(init.returncode, 0, init.stderr)
        data = json.loads(state.read_text(encoding="utf-8"))
        session = ExperimentSession.from_dict(data)

        def scorer(action):
            if action["kind"] == "evaluate":
                return {"score": 0.2, "feedback": ""}
            if action["kind"] == "reflect":
                return {"text": "better routing text"}
            if action["kind"] == "merge":
                return {"text": action["proposals"][0]}
            raise AssertionError(action["kind"])

        for _ in range(500):
            pending = session.next_action()
            if pending.get("kind") == "stop":
                break
            session.apply(pending, scorer(pending["action"]))
        state.write_text(json.dumps(session.to_dict(), ensure_ascii=False, indent=2),
                         encoding="utf-8")
        result = run_cli("experiment", "arms", "result", "--state", str(state),
                         "--root", str(self.root))
        self.assertEqual(result.returncode, 0, result.stderr)
        store = open_store(self.base)
        events = [row for row in store.read("experiment")
                  if (row.get("data") or {}).get("phase") == "search"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["experiment_id"], "prep-gepa-test")
        self.assertTrue(events[0]["data"]["candidates"])

    def test_runs_lists_in_progress_prepared_run(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        bundle = self.root / generated["dir"]
        spec_path = self.root / generated["files"]["experiment"]
        policy_path = self.root / generated["files"]["policy"]
        state = bundle / "state.json"
        init = run_cli("experiment", "arms", "init", "--spec", str(spec_path),
                       "--state", str(state), "--root", str(self.root),
                       "--policy", str(policy_path), "--actor", "alice",
                       "--purpose", "跑一轮 gepa")
        self.assertEqual(init.returncode, 0, init.stderr)
        run = json.loads((bundle / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(run["schema"], "rsi-run-registration-v1")
        self.assertEqual(run["prep_id"], "prep-gepa-test")
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["prep"]["id"],
                         "prep-gepa-test")

        # 走两步再留一个 pending：面板据此区分正在跑哪一臂、等的是哪类动作。
        session = ExperimentSession.from_dict(
            json.loads(state.read_text(encoding="utf-8")))
        for _ in range(2):
            pending = session.next_action()
            if pending.get("kind") == "stop":
                break
            action = pending["action"]
            result = ({"score": 0.2, "feedback": ""} if action["kind"] == "evaluate"
                      else {"text": "更好的路由提示"})
            session.apply(pending, result)
        self.assertTrue(session.next_action().get("action"))
        state.write_text(json.dumps(session.to_dict(), ensure_ascii=False, indent=2),
                         encoding="utf-8")

        data = prep.action_runs(self.root, self.base)
        self.assertEqual(data["source"]["base"], str(self.base))
        self.assertTrue(data["generated_at"].endswith("+00:00"))
        self.assertEqual(len(data["runs"]), 1)
        row = data["runs"][0]
        self.assertEqual(row["prepId"], "prep-gepa-test")
        self.assertEqual(Path(row["state"]), state.resolve())
        self.assertEqual(row["phase"], "arm")
        self.assertEqual(row["arm"], "gepa")
        self.assertEqual(row["loop"], "gepa")
        self.assertEqual(row["armIndex"], 0)
        self.assertEqual(row["armCount"], 1)
        self.assertEqual(row["pendingKind"], "evaluate")
        self.assertGreaterEqual(row["decisions"], 1)
        self.assertEqual(row["budget"],
                         {"gepa": {"target_runs": 4, "worker_calls": None, "tokens": None,
                                   "used": {"target_runs": 1, "worker_calls": 1}}})
        self.assertEqual(row["datasetRoles"], {"eval": ["S-1"]})
        self.assertEqual(row["target"], "skill")
        self.assertEqual(row["component"], "diagnose.routing_hints")
        self.assertIsInstance(row["startedEpoch"], float)
        self.assertIsNone(row["stateError"])
        self.assertIsNone(row["finishedAt"])
        self.assertIsNone(row["eventId"])

    def test_run_session_bind_records_agent_session(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        bundle = self.root / generated["dir"]
        state = bundle / "state.json"
        init = run_cli("experiment", "arms", "init",
                       "--spec", str(self.root / generated["files"]["experiment"]),
                       "--state", str(state), "--root", str(self.root),
                       "--policy", str(self.root / generated["files"]["policy"]))
        self.assertEqual(init.returncode, 0, init.stderr)
        session_id = "01a2831a-6217-70e0-b084-2a1216ef0482"
        bound = prep.action_run_session_bind(self.root, self.base, {
            "prepId": "prep-gepa-test", "agentSessionId": session_id})
        self.assertTrue(bound["ok"])
        self.assertEqual(bound["run"]["agentSessionId"], session_id)
        self.assertIsNotNone(bound["run"]["agentSessionBoundAt"])
        runs = prep.action_runs(self.root, self.base)
        self.assertEqual(runs["runs"][0]["agentSessionId"], session_id)
        bad = prep.action_run_session_bind(self.root, self.base, {
            "prepId": "prep-gepa-test", "agentSessionId": "bad/id"})
        self.assertFalse(bad["ok"])
        missing = prep.action_run_session_bind(self.root, self.base, {
            "prepId": "missing", "agentSessionId": session_id})
        self.assertFalse(missing["ok"])

    def test_runs_reports_state_outside_checkout_and_skips_broken_run(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        bundle = self.root / generated["dir"]
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        run = {
            "schema": "rsi-run-registration-v1",
            "prep_id": "prep-gepa-test",
            "spec": str((bundle / "experiment.yaml").resolve()),
            "state": str(Path(outside.name) / "state.json"),
            "decisions": "",
            "root": str(self.root),
            "started_at": "2026-12-09T01:02:03+00:00",
            "finished_at": None,
            "event_id": None,
            "stop_reason": None,
        }
        (bundle / "run.json").write_text(json.dumps(run), encoding="utf-8")
        broken = self.base / "workspace" / "prep" / "prep-broken"
        broken.mkdir(parents=True)
        (broken / "run.json").write_text("{not json", encoding="utf-8")

        data = prep.action_runs(self.root, self.base)
        self.assertEqual(len(data["runs"]), 1)
        row = data["runs"][0]
        self.assertEqual(row["phase"], "unknown")
        self.assertIn("不在检出", row["stateError"])
        self.assertEqual(row["decisions"], 0)

    def test_run_monitor_returns_candidate_tree_events_and_increments(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        bundle = self.root / generated["dir"]
        state = bundle / "state.json"
        init = run_cli("experiment", "arms", "init",
                       "--spec", str(self.root / generated["files"]["experiment"]),
                       "--state", str(state), "--root", str(self.root),
                       "--policy", str(self.root / generated["files"]["policy"]),
                       "--actor", "alice", "--purpose", "monitor test")
        self.assertEqual(init.returncode, 0, init.stderr)

        text_file = self.root / "reflect.txt"
        text_file.write_text("improved routing text", encoding="utf-8")
        applied = 0
        while applied < 2:
            pending = json.loads(run_cli("experiment", "arms", "next",
                                         "--state", str(state)).stdout)
            if pending.get("kind") == "stop":
                break
            action = pending["action"]
            if action["kind"] == "evaluate":
                result = run_cli("experiment", "arms", "apply", "--state", str(state),
                                 "--kind", "evaluate", "--score", "0.25",
                                 "--feedback", "missing route", "--tokens", "50")
            elif action["kind"] == "reflect":
                result = run_cli("experiment", "arms", "apply", "--state", str(state),
                                 "--kind", "reflect", "--text-file", str(text_file))
            else:
                self.fail(f"unexpected action {action!r}")
            self.assertEqual(result.returncode, 0, result.stderr)
            applied += 1
        self.assertEqual(applied, 2)

        first = prep.action_run_monitor(self.root, self.base, {
            "prepId": "prep-gepa-test", "runId": "prep-gepa-test"})
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["experimentId"], "prep-gepa-test")
        self.assertEqual(first["runId"], "prep-gepa-test")
        self.assertTrue(first["full"])
        self.assertTrue(first["candidates"])
        seed = next(item for item in first["candidates"] if item["candidateId"] == "seed")
        child = next(item for item in first["candidates"] if item["candidateId"] != "seed")
        self.assertEqual(seed["parentIds"], [])
        self.assertEqual(child["parentIds"], ["seed"])
        self.assertTrue(any(item["isBest"] for item in first["candidates"]))
        self.assertIn("totals", first["budget"])
        self.assertIn("target_runs", first["budget"]["totals"])
        self.assertTrue(first["events"])
        kinds = [item["kind"] for item in first["events"]]
        self.assertIn("run_started", kinds)
        self.assertIn("evaluate", kinds)
        self.assertIn("reflect", kinds)
        self.assertTrue(first["evaluations"])
        self.assertTrue(first["nextCursor"].isdigit())

        # 再做一个动作，再用旧游标查询：只返回新事件。
        pending = json.loads(run_cli("experiment", "arms", "next",
                                     "--state", str(state)).stdout)
        if pending.get("kind") != "stop":
            self.assertEqual(pending["action"]["kind"], "evaluate")
            result = run_cli("experiment", "arms", "apply", "--state", str(state),
                             "--kind", "evaluate", "--score", "0.5")
            self.assertEqual(result.returncode, 0, result.stderr)
        second = prep.action_run_monitor(self.root, self.base, {
            "prepId": "prep-gepa-test", "runId": "prep-gepa-test",
            "cursor": first["nextCursor"]})
        self.assertTrue(second["ok"], second)
        self.assertFalse(second["full"])
        self.assertFalse(second["cursorReset"])
        old_seqs = {item["seq"] for item in first["events"]}
        self.assertTrue(second["events"], "新动作应产生新事件")
        self.assertTrue(all(item["seq"] not in old_seqs for item in second["events"]))
        self.assertGreater(int(second["nextCursor"]), int(first["nextCursor"]))

    def test_run_monitor_resets_stale_cursor_and_reads_partial_last_line(self):
        path = self.root / "decisions.jsonl"
        path.write_text('{"loop":"gepa","kind":"evaluate","at":"2026-12-18T00:00:00+00:00"}\n'
                        '{"loop":"gepa","kind":"reflect"}\n'
                        '{"loop":"gepa"', encoding="utf-8")
        data = prep._read_decisions_cursor(path)
        self.assertEqual(len(data["records"]), 2)
        self.assertTrue(data["incomplete"])
        self.assertEqual(data["next"], 2)
        path.write_text(path.read_text(encoding="utf-8") + ',"kind":"control"}\n',
                        encoding="utf-8")
        data = prep._read_decisions_cursor(path)
        self.assertEqual(len(data["records"]), 3)
        self.assertEqual(data["next"], 3)

        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        bundle = self.root / generated["dir"]
        state = bundle / "state.json"
        init = run_cli("experiment", "arms", "init",
                       "--spec", str(self.root / generated["files"]["experiment"]),
                       "--state", str(state), "--root", str(self.root),
                       "--policy", str(self.root / generated["files"]["policy"]))
        self.assertEqual(init.returncode, 0, init.stderr)
        reset = prep.action_run_monitor(self.root, self.base, {
            "prepId": "prep-gepa-test", "runId": "prep-gepa-test", "cursor": "999999"})
        self.assertTrue(reset["ok"], reset)
        self.assertTrue(reset["full"])
        self.assertTrue(reset["cursorReset"])
        bad = prep.action_run_monitor(self.root, self.base, {
            "prepId": "missing", "runId": "missing"})
        self.assertFalse(bad["ok"])

    def test_monitor_evaluations_keep_search_and_post_arm_eval_apart(self):
        rows = prep._monitor_evaluations([
            {"seq": 1, "kind": "evaluate", "arm": "gepa", "candidateId": "seed",
             "sampleId": "S-1", "score": 0.0, "eval": False},
            {"seq": 2, "kind": "evaluate", "arm": "gepa", "candidateId": "seed",
             "sampleId": "S-1", "score": 1.0, "eval": True},
        ])
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["scope"] for row in rows}, {"search", "eval"})
        self.assertEqual(len({row["evaluationId"] for row in rows}), 2)

    def test_monitor_status_keeps_last_phase_while_waiting_for_result(self):
        row = {
            "pendingKind": "evaluate", "automationMode": "assisted",
            "agentSessionId": "session-1", "stateError": None,
            "finishedAt": None, "stopReason": None, "waitingApproval": False,
            "paused": False,
        }
        state = {"phase": "arm", "paused": False}
        self.assertEqual(prep._monitor_status(row, state), "waiting_result")
        row["pendingKind"] = None
        self.assertEqual(prep._monitor_status(row, state), "waiting_agent")
        state.update({"phase": "done", "stop_reason": "complete"})
        self.assertEqual(prep._monitor_status(row, state), "completed")

    def test_run_arm_row_falls_back_to_the_last_recorded_arm(self):
        arms = [{"name": "gepa", "loop": "gepa"}, {"name": "skillopt", "loop": "skillopt"}]
        done = {
            "spec": {"arms": arms}, "arm_index": 2, "phase": "done",
            "pending": None, "arm_results": [{"arm": "gepa", "loop": "gepa"},
                                              {"arm": "skillopt", "loop": "skillopt"}],
        }
        self.assertEqual(prep._run_arm_row(done), ("skillopt", "skillopt", 1, 2))
        only_gepa = dict(done, arm_results=[{"arm": "gepa", "loop": "gepa"}])
        self.assertEqual(prep._run_arm_row(only_gepa), ("gepa", "gepa", 0, 2))
        no_loop = dict(done, arm_results=[{"arm": "gepa"}])
        self.assertEqual(prep._run_arm_row(no_loop), ("gepa", "gepa", 0, 2))
        self.assertEqual(prep._run_arm_row(dict(done, arm_results=[])), ("", "", 2, 2))

        active = {
            "spec": {"arms": arms}, "arm_index": 1, "phase": "arm",
            "pending": None, "arm_results": [{"arm": "gepa", "loop": "gepa"}],
        }
        self.assertEqual(prep._run_arm_row(active), ("skillopt", "skillopt", 1, 2))
        pending = dict(active, arm_index=0, pending={"arm": "gepa", "loop": "gepa"})
        self.assertEqual(prep._run_arm_row(pending), ("gepa", "gepa", 0, 2))

    def test_run_monitor_keeps_algorithm_after_the_last_arm_finished(self):
        generated = prep.action_generate(self.root, self.base, {"draft": self.draft()})
        self.assertTrue(generated["ok"], generated.get("errors"))
        bundle = self.root / generated["dir"]
        state = bundle / "state.json"
        init = run_cli("experiment", "arms", "init",
                       "--spec", str(self.root / generated["files"]["experiment"]),
                       "--state", str(state), "--root", str(self.root),
                       "--policy", str(self.root / generated["files"]["policy"]))
        self.assertEqual(init.returncode, 0, init.stderr)
        text_file = self.root / "reflect.txt"
        text_file.write_text(SKILL + "\n\n补充路由证据。", encoding="utf-8")
        for _ in range(60):
            pending = json.loads(run_cli("experiment", "arms", "next",
                                         "--state", str(state)).stdout)
            if pending.get("kind") == "stop":
                break
            action = pending["action"]
            if action["kind"] == "evaluate":
                result = run_cli("experiment", "arms", "apply", "--state", str(state),
                                 "--kind", "evaluate", "--score", "0.5",
                                 "--feedback", "路由已命中", "--tokens", "10")
            elif action["kind"] == "reflect":
                result = run_cli("experiment", "arms", "apply", "--state", str(state),
                                 "--kind", "reflect", "--text-file", str(text_file))
            else:
                self.fail(f"unexpected action {action!r}")
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.fail("实验没有在 60 个动作内收尾")

        saved = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(saved["phase"], "done")
        self.assertEqual(saved["arm_index"], len(saved["spec"]["arms"]))
        self.assertFalse(saved.get("loop"))
        monitor = prep.action_run_monitor(self.root, self.base, {
            "prepId": "prep-gepa-test", "runId": "prep-gepa-test"})
        self.assertTrue(monitor["ok"], monitor)
        self.assertEqual(monitor["status"], "completed")
        self.assertEqual(monitor["loop"], "gepa")
        self.assertEqual(monitor["arm"], "gepa")
        run_record = json.loads((bundle / "run.json").read_text(encoding="utf-8"))
        self.assertTrue(run_record.get("started_at"))
        self.assertEqual(monitor["startedAt"], run_record["started_at"])


class ValidationPrepTest(PrepTest):
    def test_candidate_proposal_builds_requirements_and_keeps_parent(self):
        candidate = {"ok": True, "candidateId": "c1", "target": "skill",
                     "component": "diagnose.routing_hints", "source": {"candidate_id": "c1"}}
        for extra in ("", "保留现有接口"):
            with self.subTest(extra=extra), mock.patch.object(prep, "action_candidate_read", return_value=candidate), \
                    mock.patch.object(prep, "action_proposal_task", return_value={"ok": True}) as task:
                prep.action_candidate_proposal(self.root, self.base, {"requirement": extra, "proposalId": "parent"})
                payload = task.call_args.args[2]
                self.assertIn("根据原始搜索候选确定修改方案", payload["requirement"])
                self.assertEqual(payload["proposalId"], "parent")
                self.assertEqual(payload["component"], candidate["component"])
                self.assertEqual(payload["source"], candidate["source"])
                if extra:
                    self.assertIn(extra, payload["requirement"])

    def test_candidate_proposal_preserves_source_error(self):
        error = {"ok": False, "reason": "state_missing", "errors": ["缺少状态文件"]}
        with mock.patch.object(prep, "action_candidate_read", return_value=error), \
                mock.patch.object(prep, "action_proposal_task") as task:
            self.assertEqual(prep.action_candidate_proposal(self.root, self.base, {}), error)
            task.assert_not_called()

    def test_default_candidate_names_distinguish_search_sources(self):
        names = []
        for experiment in ("exp-A", "exp-B", "exp-A"):
            candidate = {"ok": True, "candidateId": "c1", "target": "skill",
                         "component": "diagnose.routing_hints",
                         "source": {"experiment_id": experiment, "run_id": "run", "candidate_id": "c1"}}
            with mock.patch.object(prep, "action_candidate_read", return_value=candidate), \
                    mock.patch.object(prep, "action_proposal_task", return_value={"ok": True}) as task:
                prep.action_candidate_proposal(self.root, self.base, {})
                names.append(task.call_args.args[2]["name"])
        self.assertNotEqual(prep._proposal_id_for(names[0], ""), prep._proposal_id_for(names[1], ""))
        self.assertEqual(names[0], names[2])

    def _state(self, candidate_id="c1", text=None):
        bundle = self.base / "workspace" / "prep" / "demo"
        bundle.mkdir(parents=True, exist_ok=True)
        (bundle / "manifest.json").write_text(json.dumps({"id": "demo"}), encoding="utf-8")
        state = {
            "candidates": [
                {"id": "seed", "text": SKILL},
                {"id": candidate_id, "text": text or SKILL},
            ]
        }
        (bundle / "state.json").write_text(json.dumps(state), encoding="utf-8")
        return bundle

    def test_candidate_read_finds_state_text_and_target_file(self):
        self._state(text=SKILL)
        with mock.patch.object(prep, "_git_show", return_value=SKILL):
            data = prep.action_candidate_read(self.root, self.base, {
                "experimentId": "demo", "candidateId": "c1",
                "target": "skill", "component": "diagnose.routing_hints",
                "sourceRevision": "abc123", "textDigest": prep.sha256_text(SKILL),
            })
        self.assertTrue(data["ok"])
        self.assertEqual(data["text"], SKILL)
        self.assertTrue(data["digestMatch"])
        self.assertEqual(data["textKind"], "hint")
        self.assertEqual(data["file"], "skills/diagnose/SKILL.md")
        self.assertIn("workspace/prep/demo/state.json", data["statePath"])

    def test_candidate_read_classifies_full_text(self):
        self._state(text=BIG_SKILL)
        with mock.patch.object(prep, "_git_show", return_value=BIG_SKILL):
            data = prep.action_candidate_read(self.root, self.base, {
                "experimentId": "demo", "candidateId": "c1",
                "target": "skill", "component": "diagnose.routing_hints",
                "sourceRevision": "abc123", "textDigest": prep.sha256_text(BIG_SKILL),
            })
        self.assertTrue(data["ok"])
        self.assertEqual(data["textKind"], "full")

    def test_candidate_read_flags_digest_mismatch_and_missing_state(self):
        self._state(text=SKILL)
        bad = prep.action_candidate_read(self.root, self.base, {
            "experimentId": "demo", "candidateId": "c1",
            "target": "skill", "component": "diagnose.routing_hints",
            "textDigest": "deadbeef",
        })
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["reason"], "digest_mismatch")
        missing = prep.action_candidate_read(self.root, self.base, {
            "experimentId": "no-such", "candidateId": "c1",
        })
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["reason"], "state_missing")

    def test_candidate_read_parent_and_initial_text_diffs(self):
        bundle = self.base / "workspace" / "prep" / "demo"
        bundle.mkdir(parents=True, exist_ok=True)
        (bundle / "manifest.json").write_text(json.dumps({"id": "demo"}), encoding="utf-8")
        seed = "旧路由提示\n"
        changed = "新路由提示\n"
        state = {
            "candidates": [
                {"id": "seed", "text": seed, "parent": None},
                {"id": "c1", "text": changed, "parent": "seed"},
            ]
        }
        (bundle / "state.json").write_text(json.dumps(state), encoding="utf-8")
        with mock.patch.object(prep, "_git_show", return_value=seed):
            data = prep.action_candidate_read(self.root, self.base, {
                "experimentId": "demo", "candidateId": "c1",
                "target": "skill", "component": "diagnose.routing_hints",
                "textDigest": prep.sha256_text(changed),
            })
        self.assertTrue(data["ok"])
        diffs = data["diffs"]
        self.assertEqual(diffs["label"], "候选文本差异")
        self.assertTrue(diffs["parent"]["available"])
        self.assertTrue(diffs["initial"]["available"])
        self.assertEqual(diffs["parent"]["files"][0]["path"], "skills/diagnose/SKILL.md")
        self.assertIn("-旧路由提示", diffs["parent"]["files"][0]["diff"])
        self.assertIn("+新路由提示", diffs["parent"]["files"][0]["diff"])
        self.assertIn("content", data)

    def test_candidate_read_multifile_diff_and_missing_parent_is_explicit(self):
        bundle = self.base / "workspace" / "prep" / "demo"
        bundle.mkdir(parents=True, exist_ok=True)
        (bundle / "manifest.json").write_text(json.dumps({"id": "demo"}), encoding="utf-8")
        seed = {
            "skills/diagnose/SKILL.md": "旧提示\n",
            "scripts/src_fetch.py": "timeout = 30\n",
        }
        changed = {
            "skills/diagnose/SKILL.md": "新提示\n",
            "scripts/src_fetch.py": "timeout = 10\n",
        }
        state = {
            "spec": {"scope_regions": ["diagnose.routing_hints", "tooling.source_fetch"]},
            "candidates": [
                {"id": "seed", "files": seed, "parent": None},
                {"id": "c1", "files": changed, "parent": "seed"},
                {"id": "c2", "files": changed, "parent": "missing"},
            ],
        }
        (bundle / "state.json").write_text(json.dumps(state), encoding="utf-8")
        data = prep.action_candidate_read(self.root, self.base, {
            "experimentId": "demo", "candidateId": "c1",
            "target": "skill", "component": "diagnose.routing_hints",
            "textDigest": prep.content_digest(changed),
        })
        self.assertTrue(data["ok"])
        self.assertEqual(data["textKind"], "files")
        self.assertEqual(set(data["content"]["files"]), set(changed))
        self.assertEqual(data["diffs"]["basis"], "files")
        self.assertEqual(data["diffs"]["parent"]["fileCount"], 2)
        self.assertEqual(data["diffs"]["initial"]["fileCount"], 2)
        self.assertEqual(data["scopeRegions"], ["diagnose.routing_hints", "tooling.source_fetch"])
        missing = prep.action_candidate_read(self.root, self.base, {
            "experimentId": "demo", "candidateId": "c2",
            "target": "skill", "component": "diagnose.routing_hints",
            "textDigest": prep.content_digest(changed),
        })
        self.assertTrue(missing["ok"])
        self.assertFalse(missing["diffs"]["parent"]["available"])
        self.assertFalse(missing["diffs"]["initial"]["available"])
        self.assertEqual(missing["diffs"]["parent"]["files"], [])

    def test_validation_save_writes_proposal_and_instruction(self):
        self._state(text=BIG_SKILL)
        with mock.patch.object(prep, "_git_show", return_value=BIG_SKILL):
            data = prep.action_validation_save(self.root, self.base, {
                "experimentId": "demo", "candidateId": "c1",
                "candidateText": BIG_SKILL + "\n# candidate\n",
                "target": "skill", "component": "diagnose.routing_hints",
                "sourceRevision": "abc123", "confirmFull": True,
                "summary": "验证路由提示改动", "expected": "路由命中提升",
                "risk": "低", "rollback": "恢复原 skill",
                "samples": ["eval/samples/S-1.yaml"],
            })
        self.assertTrue(data["ok"], data)
        bundle = self.root / data["dir"]
        proposal = json.loads((bundle / "proposal.json").read_text(encoding="utf-8"))
        self.assertEqual(proposal["candidate"]["old_text"], BIG_SKILL)
        self.assertEqual(proposal["candidate"]["file"], "skills/diagnose/SKILL.md")
        self.assertTrue((bundle / "validation.json").is_file())
        self.assertTrue((bundle / "AGENT-TASK.md").is_file())
        self.assertIn("experiment flow", data["command"])
        self.assertIn("--source-experiment-id", data["command"])

    def test_validation_task_read_and_finalize_round_trip(self):
        self._state(text=SKILL)
        with mock.patch.object(prep, "_git_show", return_value=SKILL):
            task = prep.action_validation_task(self.root, self.base, {
                "id": "hint-demo",
                "experimentId": "demo", "runId": "demo/gepa", "candidateId": "c1",
                "text": SKILL, "textDigest": prep.sha256_text(SKILL),
                "target": "skill", "component": "diagnose.routing_hints",
                "sourceRevision": "abc123",
                "samples": ["eval/samples/S-1.yaml"],
            })
        self.assertTrue(task["ok"], task)
        bundle = self.root / task["dir"]
        self.assertTrue((bundle / "hint.json").is_file())
        self.assertTrue((bundle / "AGENT-TASK.md").is_file())
        proposal = {
            "target_kind": "skill",
            "target_component": "diagnose.routing_hints",
            "summary": "扩写后的路由候选",
            "expected": "路由命中提升",
            "risk": "低",
            "rollback": "恢复原文件",
            "candidate": {
                "candidate_id": "hint-c1",
                "target_kind": "skill",
                "target_component": "diagnose.routing_hints",
                "region": "diagnose.routing_hints",
                "skill": "diagnose",
                "file": "skills/diagnose/SKILL.md",
                "action": "modify",
                "old_text": BIG_SKILL,
                "new_text": BIG_SKILL + "\n# derived candidate\n",
                "base_rev": "abc123",
            },
        }
        (bundle / "proposal.json").write_text(
            json.dumps(proposal, ensure_ascii=False), encoding="utf-8")
        read = prep.action_validation_read(self.root, self.base, {"id": "hint-demo"})
        self.assertTrue(read["ok"], read)
        self.assertEqual(read["candidate"]["candidate_id"], "hint-c1")
        final = prep.action_validation_finalize(self.root, self.base, {
            "id": "hint-demo", "samples": ["eval/samples/S-1.yaml"],
        })
        self.assertTrue(final["ok"], final)
        self.assertTrue((bundle / "validation.json").is_file())
        self.assertIn("experiment flow", final["command"])
        stored = json.loads((bundle / "validation.json").read_text(encoding="utf-8"))
        self.assertIn("derivedFromHint", stored)

    def test_validation_save_rejects_hint_text(self):
        self._state(text=SKILL)
        with mock.patch.object(prep, "_git_show", return_value=SKILL):
            data = prep.action_validation_save(self.root, self.base, {
                "experimentId": "demo", "candidateId": "c1",
                "candidateText": SKILL, "target": "skill",
                "component": "diagnose.routing_hints", "sourceRevision": "abc123",
                "summary": "s", "expected": "e", "risk": "r", "rollback": "b",
                "samples": ["eval/samples/S-1.yaml"], "confirmFull": True,
            })
        self.assertFalse(data["ok"])
        self.assertEqual(data["reason"], "candidate_text_not_full")


class WorkbenchProposalTest(PrepTest):
    def setUp(self):
        super().setUp()
        from evolve.candidate import git
        (self.root / ".gitignore").write_text(".s2-replay/\n__pycache__/\n", encoding="utf-8")
        (self.root / "eval/holdout.yaml").write_text("entries: []\n", encoding="utf-8")
        git(self.root, "init", "-q")
        git(self.root, "config", "user.email", "test@example.com")
        git(self.root, "config", "user.name", "Test")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "base")

    def _task(self, name="路由提示验收提案", requirement="把路由提示按现象分组", parent=None):
        return prep.action_proposal_task(self.root, self.base, {
            "name": name, "requirement": requirement, "proposalId": parent,
            "target": "skill", "component": "diagnose.routing_hints",
        })

    def _write_draft(self, task, summary, diff="+路由提示\n"):
        work = Path(task["task"]["workspace"])
        (work / "skills/diagnose/SKILL.md").write_text(SKILL + "\n路由：" + summary + "\n", encoding="utf-8")
        draft = {
            "target_kind": "skill",
            "target_component": "diagnose.routing_hints",
            "summary": summary,
            "change": {"files": ["skills/diagnose/SKILL.md"], "diff": diff},
            "expected": "路由命中提升",
            "risk": "低",
            "rollback": "恢复原文件",
            "evidence": ["验收测试"],
        }
        Path(task["outputPath"]).write_text(
            json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        return draft

    def test_proposal_task_and_import_gives_same_id_and_new_versions(self):
        first = self._task()
        self.assertTrue(first["ok"], first)
        self.assertTrue(first["instruction"].find("proposal.json") >= 0)
        self.assertIn("对应区域", first["instruction"])
        draft = self._write_draft(first, "路由提示按现象分组")
        imported = prep.action_proposal_import(self.root, self.base, {"taskId": first["taskId"]})
        self.assertTrue(imported["ok"], imported)
        self.assertTrue(imported["proposalId"].startswith(first["proposalId"]))

        tasks = prep.action_proposal_tasks(self.root, self.base)
        self.assertTrue(tasks["tasks"][0]["imported"])

        second = self._task(parent=imported["proposalId"])
        self.assertEqual(second["proposalId"], imported["proposalId"])
        self.assertEqual(second["parentEventId"], imported["eventId"])
        self._write_draft(second, "路由提示按现象分组（第二版）", diff="+路由提示\n+补充\n")
        again = prep.action_proposal_import(self.root, self.base, {"taskId": second["taskId"]})
        self.assertTrue(again["ok"], again)
        self.assertNotEqual(again["eventId"], imported["eventId"])

        rows = [row for row in prep._store_rows(self.base)
                if row.get("kind") == "proposal"]
        self.assertEqual(len(rows), 2)
        proposals = prep._proposal_rows(self.base)
        self.assertEqual(len(proposals), 2)
        self.assertEqual(rows[0]["data"]["proposal"]["id"], imported["proposalId"])
        self.assertNotEqual(rows[0]["proposal_id"], rows[1]["proposal_id"])
        self.assertEqual(rows[1]["data"]["proposal"]["parent"], imported["proposalId"])

    def test_proposal_task_requires_known_target_and_region(self):
        bad = prep.action_proposal_task(self.root, self.base, {
            "name": "x", "requirement": "y", "target": "skill", "component": "no.such.region",
        })
        self.assertFalse(bad["ok"])
        mismatch = prep.action_proposal_task(self.root, self.base, {
            "name": "x", "requirement": "y", "target": "knowledge",
            "component": "diagnose.routing_hints",
        })
        self.assertFalse(mismatch["ok"])

    def test_derive_without_requirements_reads_parent_snapshot(self):
        first = self._task()
        self._write_draft(first, "路由提示按现象分组")
        imported = prep.action_proposal_import(self.root, self.base, {"taskId": first["taskId"]})
        self.assertTrue(imported["ok"], imported)
        task = prep.action_proposal_task(self.root, self.base, {
            "derive": True, "proposalId": imported["proposalId"],
            "requirement": "", "target": "knowledge", "component": "wrong.region",
        })
        self.assertTrue(task["ok"], task)
        self.assertEqual(task["task"]["target"], "skill")
        self.assertEqual(task["task"]["component"], "diagnose.routing_hints")
        previous = Path(task["task"]["previousPath"])
        self.assertTrue(previous.is_file())
        self.assertIn(str(previous), task["instruction"])
        self.assertIn("没有修改依据时说明原因", task["instruction"])
        self.assertEqual(task["parentEventId"], imported["eventId"])

    def test_derive_requires_parent_and_manual_still_requires_goal(self):
        missing = prep.action_proposal_task(self.root, self.base, {"derive": True, "proposalId": "missing"})
        self.assertFalse(missing["ok"])
        self.assertIn("父提案不存在", missing["errors"][0])
        manual = self._task(requirement="")
        self.assertFalse(manual["ok"])
        self.assertIn("请填写改动要求", manual["errors"])

    def test_proposal_import_reports_missing_and_invalid_draft(self):
        task = self._task()
        missing = prep.action_proposal_import(self.root, self.base, {"taskId": task["taskId"]})
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["reason"], "not_written")
        Path(task["outputPath"]).write_text("not json", encoding="utf-8")
        bad = prep.action_proposal_import(self.root, self.base, {"taskId": task["taskId"]})
        self.assertFalse(bad["ok"])

    def test_validation_package_uses_recorded_proposal_and_evaluation_sample(self):
        (self.root / "eval" / "samples" / "S-2.yaml").write_text(
            SAMPLE.replace("id: S-1", "id: S-2").replace(
                "purpose: regression", "purpose: evaluation"), encoding="utf-8")
        task = self._task()
        draft = self._write_draft(task, "验证路由提示改动")
        draft["candidate"] = {
            "candidate_id": "acceptance-c1",
            "target_kind": "skill",
            "target_component": "diagnose.routing_hints",
            "region": "diagnose.routing_hints",
            "skill": "diagnose",
            "file": "skills/diagnose/SKILL.md",
            "action": "modify",
            "old_text": SKILL,
            "new_text": SKILL + "\n# 验收候选\n",
            "base_rev": "abc123",
        }
        Path(task["outputPath"]).write_text(
            json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        imported = prep.action_proposal_import(self.root, self.base, {"taskId": task["taskId"]})
        self.assertTrue(imported["ok"], imported)
        stored = [row for row in prep._store_rows(self.base)
                  if row.get("proposal_id") == imported["proposalId"]][0]
        artifact = stored["data"]["proposal"]["artifact"]
        self.assertIn("@@", artifact["diff"])
        self.assertTrue(artifact["sha256"])
        package = prep.action_validation_package(self.root, self.base, {
            "proposalId": imported["proposalId"], "samples": ["S-2"],
        })
        self.assertTrue(package["ok"], package)
        bundle = self.root / package["dir"]
        validation = json.loads((bundle / "validation.json").read_text(encoding="utf-8"))
        self.assertEqual(validation["proposalId"], imported["proposalId"])
        self.assertEqual(validation["sampleIds"], ["S-2"])
        self.assertEqual(validation["sample_purposes"], {"S-2": "evaluation"})
        draft = json.loads((bundle / "proposal.json").read_text(encoding="utf-8"))
        self.assertEqual(draft["target"], "skill")
        self.assertEqual(draft["artifact"]["sha256"], artifact["sha256"])
        self.assertNotIn("candidate", draft)
        self.assertIn("--proposal-id", package["command"])
        self.assertIn("experiment flow", package["command"])
        self.assertIn("不生成新提案", package["instruction"])
        listed = prep.action_validation_packages(self.root, self.base)
        self.assertEqual([item["id"] for item in listed["packages"]], [package["id"]])
        loaded = prep.action_validation_package_load(self.root, self.base, {"id": package["id"]})
        self.assertTrue(loaded["ok"], loaded)
        self.assertIn("proposal", loaded)

    def test_validation_package_status_and_broken_packages(self):
        (self.root / "eval" / "samples" / "S-2.yaml").write_text(
            SAMPLE.replace("id: S-1", "id: S-2").replace(
                "purpose: regression", "purpose: evaluation"), encoding="utf-8")
        task = self._task()
        draft = self._write_draft(task, "验证包状态测试")
        draft["candidate"] = {
            "candidate_id": "acceptance-c1",
            "target_kind": "skill",
            "target_component": "diagnose.routing_hints",
            "region": "diagnose.routing_hints",
            "skill": "diagnose",
            "file": "skills/diagnose/SKILL.md",
            "action": "modify",
            "old_text": SKILL,
            "new_text": SKILL + "\n# 状态测试候选\n",
            "base_rev": "abc123",
        }
        Path(task["outputPath"]).write_text(
            json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        imported = prep.action_proposal_import(self.root, self.base, {"taskId": task["taskId"]})
        self.assertTrue(imported["ok"], imported)

        def package(package_id, **extra):
            made = prep.action_validation_package(self.root, self.base, {
                "proposalId": imported["proposalId"], "samples": ["S-2"],
                "id": package_id, **extra})
            self.assertTrue(made["ok"], made)
            return made, self.root / made["dir"]

        def row(package_id):
            listed = prep.action_validation_packages(self.root, self.base)
            return next(item for item in listed["packages"] if item["id"] == package_id)

        def record_run(package_id, run_id, decision="accept"):
            from evolve.store import RSIStore
            bundle = prep._validation_bundle_root(self.base) / package_id
            validation = json.loads((bundle / "validation.json").read_text(encoding="utf-8"))
            RSIStore(self.base).append("experiment", {
                "phase": "validation", "run_id": run_id,
                "proposal_ref": validation["proposal_ref"],
                "conclusion": {"decision": decision},
                "experiment": {
                    "decision": decision,
                    "proposal_ref": validation["proposal_ref"],
                    "validation": {"input": validation},
                },
            }, proposal_id=validation["proposalId"], experiment_id="EX-" + package_id)

        repeat, _ = package("smoke-repeat", repetitions=2)
        output = Path(repeat["output"])
        self.assertEqual(row("smoke-repeat")["status"], "new")
        self.assertEqual(row("smoke-repeat")["expectedRuns"], 2)
        output.mkdir(parents=True)
        (output / "experiments.jsonl").write_text("", encoding="utf-8")
        self.assertEqual(row("smoke-repeat")["status"], "unconfirmed")
        record_run("smoke-repeat", "run-1")
        partial = row("smoke-repeat")
        self.assertEqual(partial["status"], "unconfirmed")
        self.assertEqual((partial["completedRuns"], partial["expectedRuns"]), (1, 2))
        record_run("smoke-repeat", "run-2", decision="insufficient")
        complete = row("smoke-repeat")
        self.assertEqual(complete["status"], "done")
        self.assertEqual((complete["completedRuns"], complete["expectedRuns"]), (2, 2))

        custom, _ = package("smoke-custom", output=str(self.root / "custom" / "run"))
        record_run("smoke-custom", "custom-1")
        self.assertEqual(row("smoke-custom")["status"], "done")

        bad_files, bad_files_dir = package("smoke-bad-files")
        bad_samples, bad_samples_dir = package("smoke-bad-samples")
        wrong, wrong_dir = package("smoke-wrong")
        wrong_sha, wrong_sha_dir = package("smoke-wrong-sha")
        good, _ = package("smoke-good")
        (bad_files_dir / "proposal.json").write_text("{不完整", encoding="utf-8")
        (bad_files_dir / "AGENT-TASK.md").unlink()
        validation = json.loads((bad_samples_dir / "validation.json").read_text(encoding="utf-8"))
        validation["samples"] = 5
        (bad_samples_dir / "validation.json").write_text(
            json.dumps(validation, ensure_ascii=False), encoding="utf-8")
        wrong_proposal = json.loads((wrong_dir / "proposal.json").read_text(encoding="utf-8"))
        wrong_proposal["id"] = "P-unrelated"
        (wrong_dir / "proposal.json").write_text(
            json.dumps(wrong_proposal, ensure_ascii=False), encoding="utf-8")
        wrong_sha_proposal = json.loads(
            (wrong_sha_dir / "proposal.json").read_text(encoding="utf-8"))
        wrong_sha_proposal["artifact"]["sha256"] = "0" * 64
        (wrong_sha_dir / "proposal.json").write_text(
            json.dumps(wrong_sha_proposal, ensure_ascii=False), encoding="utf-8")
        listed = prep.action_validation_packages(self.root, self.base)
        ids = {item["id"] for item in listed["packages"]}
        self.assertTrue({"smoke-bad-files", "smoke-bad-samples", "smoke-wrong",
                         "smoke-wrong-sha", "smoke-good"} <= ids, ids)
        self.assertTrue(any("proposal.json" in item for item
                            in row("smoke-bad-files")["errors"]),
                        row("smoke-bad-files")["errors"])
        self.assertTrue(any("AGENT-TASK.md" in item for item
                            in row("smoke-bad-files")["errors"]))
        self.assertTrue(any("samples" in item for item in row("smoke-bad-samples")["errors"]))
        self.assertEqual(row("smoke-wrong")["status"], "broken")
        self.assertTrue(any("proposalId" in item for item
                            in row("smoke-wrong")["errors"]))
        self.assertEqual(row("smoke-wrong-sha")["status"], "broken")
        self.assertTrue(any("patch_sha256" in item for item
                            in row("smoke-wrong-sha")["errors"]))
        broken = prep.action_validation_package_load(
            self.root, self.base, {"id": "smoke-bad-files"})
        self.assertFalse(broken["ok"])
        self.assertTrue(broken["broken"])
        self.assertIn("validation", broken)
        bad_type = prep.action_validation_package_load(
            self.root, self.base, {"id": "smoke-bad-samples"})
        self.assertFalse(bad_type["ok"])
        self.assertTrue(bad_type["broken"])
        wrong_loaded = prep.action_validation_package_load(
            self.root, self.base, {"id": "smoke-wrong"})
        self.assertFalse(wrong_loaded["ok"])
        self.assertTrue(wrong_loaded["broken"])
        self.assertTrue(any("proposalId" in item for item in wrong_loaded["errors"]))
        loaded = prep.action_validation_package_load(
            self.root, self.base, {"id": "smoke-good"})
        self.assertTrue(loaded["ok"], loaded)

    def test_validation_path_cannot_bypass_sample_purpose(self):
        path = self.root / "eval" / "samples" / "S-3.yaml"
        path.write_text(SAMPLE.replace("id: S-1", "id: S-3"), encoding="utf-8")
        paths, ids, warnings, errors = prep._resolve_validation_samples(
            self.root, self.base, ["eval/samples/S-3.yaml"])
        self.assertEqual(paths, [])
        self.assertEqual(ids, [])
        self.assertTrue(errors)
        self.assertIn("regression", errors[0])

    def test_legacy_proposal_without_verified_patch_is_rejected(self):
        from evolve.store import RSIStore
        RSIStore(self.base).append("proposal", {"proposal": {
            "id": "P-legacy", "target": "skill", "component": "diagnose.routing_hints",
            "summary": "legacy suggestion", "artifact": {"diff": "suggestion only"}}},
            proposal_id="P-legacy")
        package = prep.action_validation_package(self.root, self.base, {
            "proposalId": "P-legacy", "samples": ["eval/samples/S-1.yaml"]})
        self.assertFalse(package["ok"])
        self.assertEqual(package["reason"], "no_candidate")

    def test_legacy_proposal_export_and_pr_point_at_derive(self):
        from evolve.store import RSIStore
        RSIStore(self.base).append("proposal", {"proposal": {
            "id": "P-legacy-out", "target": "skill", "component": "diagnose.routing_hints",
            "summary": "legacy suggestion", "artifact": {"diff": "suggestion only"}}},
            proposal_id="P-legacy-out")
        exported = prep.action_proposal_export(self.root, self.base, {"proposalId": "P-legacy-out"})
        self.assertEqual(exported["reason"], "no_candidate", exported)
        self.assertIn("派生新提案", exported["errors"][0])
        preview = prep._delivery_action(self.root, self.base, {"proposalId": "P-legacy-out"}, "preview")
        self.assertEqual(preview["reason"], "no_candidate", preview)
        self.assertIn("派生新提案", preview["errors"][0])

    def test_generate_records_readable_trace_name(self):
        bundle = prep.action_generate(self.root, self.base, {"draft": self.draft(experimentName="")})
        self.assertTrue(bundle["ok"], bundle)
        self.assertEqual(bundle["id"], "skill-routing-hints-gepa")
        self.assertIn("诊断说明", bundle["traceName"])
        self.assertIn("GEPA", bundle["traceName"])
        manifest = json.loads((self.root / bundle["dir"] / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["traceName"], bundle["traceName"])
        self.assertEqual(manifest["traceId"], bundle["id"])
        rows = prep.action_preps(self.root, self.base)["preps"]
        row = next(item for item in rows if item["id"] == bundle["id"])
        self.assertEqual(row["traceName"], bundle["traceName"])


if __name__ == "__main__":
    unittest.main()
