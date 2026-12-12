# -*- coding: utf-8 -*-
"""Package lifecycle closed loop: build -> scan -> restore -> derive -> rerun -> export/import."""

import tempfile
import copy
import shutil
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.samples import SampleStore  # noqa: E402
from evolve.workspace import Workspace, package, package_lifecycle  # noqa: E402
from evolve.workspace import package_migrate  # noqa: E402


class PackageLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name) / ".s2-replay" / "evolve"
        self.ws = Workspace(ROOT, self.base)
        store = SampleStore(base=self.base)
        for index in (1, 2):
            store.new(id=f"L-{index}", object_type="diagnosis",
                      source=f"local/lifecycle/{index}", purpose="evaluation",
                      input={"title": f"L-{index}", "phenomenon": "p"},
                      expected={"resolution": "r"})
        self.draft = {
            "id": "lifecycle-pkg", "algorithm": "gepa", "recipe": "gepa-default",
            "target": "skill", "component": "skills/diagnose/SKILL.md",
            "seed": {"kind": "file", "path": "skills/diagnose/SKILL.md",
                     "target": "skill", "region": "diagnose.routing_hints",
                     "selection": {"startLine": 1, "endLine": 20}},
            "samples": {"eval": ["L-1", "L-2"]},
            "override": {"params": {}, "budget": {}, "seed": 7},
        }

    def test_experiment_name_and_package_identity(self):
        draft = dict(self.draft, experimentName="同名实验", experimentKind="functional")
        first = package.build_package(self.ws, draft)
        again = package.build_package(self.ws, draft)
        self.assertEqual(first["id"], again["id"])
        self.assertTrue(again.get("reused"))
        self.assertEqual(first["experimentName"], "同名实验")
        self.assertIn("gepa", first["displayName"])
        self.assertIn("同名实验", first["displayName"])
        self.assertTrue(Path(first["path"]).is_dir())
        self.assertEqual(Path(first["agentTaskPath"]).name, "AGENT-TASK.md")
        self.assertIn("实验类型：functional",
                      Path(first["agentTaskPath"]).read_text(encoding="utf-8"))
        changed = dict(draft, override={"params": {"population": 9}, "budget": {}, "seed": 7})
        second = package.build_package(self.ws, changed)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(second["experimentName"], "同名实验")
        real = package.build_package(self.ws, dict(draft, experimentKind="real"))
        self.assertNotEqual(first["id"], real["id"])
        renamed = package.build_package(self.ws, dict(draft, experimentName="改名实验"))
        self.assertNotEqual(first["id"], renamed["id"])
        restored = package_lifecycle.restore_draft(self.ws, first["id"])
        self.assertEqual(restored["draft"]["experimentName"], "同名实验")
        self.assertEqual(restored["draft"]["experimentKind"], "functional")
        real = package.build_package(self.ws, dict(self.draft, id="real-draft"))
        task = Path(real["agentTaskPath"]).read_text(encoding="utf-8")
        self.assertNotIn("<独立 Run", task)
        self.assertIn("/runs/", task.replace("\\", "/"))

    def test_full_lifecycle(self):
        built = package.build_package(self.ws, self.draft)
        self.assertTrue(built["ready"])
        info = package_lifecycle.inspect_package(self.ws, built["id"])
        self.assertEqual(info["integrity"]["status"], "reproducible")
        self.assertEqual(info["runCount"], 0)

        restored = package_lifecycle.restore_draft(self.ws, built["id"])
        self.assertEqual(restored["draft"]["algorithm"], "gepa")
        self.assertEqual(restored["draft"]["seed"]["originalSelection"],
                         {"startLine": 1, "endLine": 20})

        derived = package_lifecycle.build_derived(
            self.ws, built["id"], {"override.params.population": 8})
        self.assertNotEqual(derived["id"], built["id"])
        self.assertEqual(derived["provenance"]["parentPackageId"], built["id"])
        self.assertIn("override.params.population", derived["provenance"]["changedVariables"])
        self.assertIn("arms.1.params.population", derived["provenance"]["changedVariables"])
        derived_manifest = package_lifecycle._load(self.ws, derived["id"])
        self.assertEqual(derived_manifest["effective"]["params"]["population"], 8)
        self.assertEqual(package_lifecycle.inspect_package(
            self.ws, derived["id"])["runs"], [])

        run = package_lifecycle.rerun_plan(self.ws, built["id"])
        self.assertTrue(Path(run["packagePath"], "run.yaml").is_file())
        self.assertEqual(run["parentPackageId"], built["id"])
        payload = {
            "runId": run["runId"],
            "proposal": {"id": "P-LIFE", "target": "skill",
                         "component": "skills/diagnose/SKILL.md"},
            "experiment": {"target_kind": "skill",
                           "target_component": "skills/diagnose/SKILL.md",
                           "algorithm": "gepa", "algorithm_version": "v2",
                           "execution": "manual", "eval_profile_id": "arena",
                           "eval_ready": True, "decision": "insufficient",
                           "summary": "lifecycle", "samples": ["L-1", "L-2"],
                           "baseline": {"score": 0.5, "samples": ["L-1", "L-2"],
                                        "per_sample": {"L-1": 1, "L-2": 0}},
                           "candidate": {"score": 0.5, "samples": ["L-1", "L-2"],
                                         "per_sample": {"L-1": 1, "L-2": 0}}},
            "conclusion": {"decision": "insufficient", "reason": "lifecycle"},
            "tasks": {"samples": [{"id": "L-1"}, {"id": "L-2"}]},
            "collected": {"arms": {"baseline": ["L-1", "L-2"],
                                   "candidate": ["L-1", "L-2"]}},
            "decision": "insufficient",
        }
        first = package.record_result(self.ws, payload, origin="manual",
                                      package_id=built["id"], evidence="lifecycle")
        second = package.record_result(self.ws, payload, origin="manual",
                                       package_id=built["id"], evidence="lifecycle")
        self.assertTrue(first["recorded"])
        self.assertTrue(second.get("reused"))
        self.assertEqual(len(package_lifecycle.inspect_package(
            self.ws, built["id"])["runs"]), 1)
        conflict = copy.deepcopy(payload)
        conflict["experiment"]["candidate"]["score"] = 0.9
        with self.assertRaises(Exception) as error:
            package.record_result(self.ws, conflict, origin="manual",
                                  package_id=built["id"], evidence="lifecycle")
        self.assertEqual(error.exception.code, "E_RUN_CONFLICT")
        self.assertEqual(package_lifecycle.inspect_package(
            self.ws, built["id"])["integrity"]["status"], "reproducible")

        archive = Path(self.temp.name) / "pkg.zip"
        exported = package_lifecycle.export_package(self.ws, built["id"], str(archive))
        self.assertEqual(exported["packageDigest"], built["digest"])
        imported = package_lifecycle.import_package(self.ws, str(archive))
        self.assertNotEqual(imported["packageId"], built["id"])
        self.assertEqual(imported["source"]["packageId"], built["id"])
        self.assertTrue(Path(imported["path"], "package.yaml").is_file())

    def test_directory_import_keeps_identity(self):
        built = package.build_package(self.ws, self.draft)
        source = Path(self.temp.name) / "handoff" / built["id"]
        shutil.copytree(built["path"], source)
        shutil.rmtree(built["path"])
        imported = package_lifecycle.import_directory(self.ws, str(source))
        self.assertEqual(imported["packageId"], built["id"])
        self.assertFalse(imported["reused"])
        self.assertEqual(imported["integrity"]["status"], "reproducible")
        again = package_lifecycle.import_directory(self.ws, str(source))
        self.assertTrue(again["reused"])

    def test_directory_import_validates_content_and_concurrent_identity(self):
        from concurrent.futures import ThreadPoolExecutor
        from evolve.workspace.context import WorkspaceError
        built = package.build_package(self.ws, dict(self.draft, id="x" * 80))
        self.assertGreater(len(built["id"]), 81)
        source = Path(self.temp.name) / "handoff"
        shutil.copytree(built["path"], source)
        shutil.rmtree(built["path"])
        extra = source / "private-log.txt"
        extra.write_text("not in manifest", encoding="utf-8")
        with self.assertRaises(WorkspaceError):
            package_lifecycle.import_directory(self.ws, str(source))
        self.assertFalse(Path(built["path"]).exists())
        extra.unlink()
        seed = source / "seed" / "candidate.md"
        original = seed.read_bytes()
        seed.write_bytes(b"changed")
        with self.assertRaises(WorkspaceError):
            package_lifecycle.import_directory(self.ws, str(source))
        seed.write_bytes(original)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: package_lifecycle.import_directory(
                self.ws, str(source)), range(2)))
        self.assertEqual(sorted(r["reused"] for r in results), [False, True])
        self.assertFalse(list(Path(built["path"]).parent.glob(".import-*")))

    def test_directory_import_rejects_manifest_changed_during_copy(self):
        import yaml
        from evolve.workspace.context import WorkspaceError
        built = package.build_package(self.ws, self.draft)
        source = Path(self.temp.name) / "changing-source"
        shutil.copytree(built["path"], source)
        shutil.rmtree(built["path"])
        original_copy = shutil.copytree
        def changed_copy(src, dst, *args, **kwargs):
            manifest = Path(src) / "package.yaml"
            if manifest.is_file():
                value = yaml.safe_load(manifest.read_text(encoding="utf-8"))
                value["digest"] = "0" * 64
                manifest.write_text(yaml.safe_dump(value), encoding="utf-8")
            return original_copy(src, dst, *args, **kwargs)
        with mock.patch.object(package_lifecycle.shutil, "copytree", side_effect=changed_copy):
            with self.assertRaises(WorkspaceError) as error:
                package_lifecycle.import_directory(self.ws, str(source))
        self.assertEqual(error.exception.code, "E_PACKAGE_TAMPERED")
        self.assertFalse(Path(built["path"]).exists())
        self.assertFalse(list(Path(built["path"]).parent.glob(".import-*")))

    def test_tampered_seed_is_inconsistent(self):
        built = package.build_package(self.ws, self.draft)
        pkg = self.ws.runtime_path("packages", built["id"])
        seed = pkg / "seed" / "candidate.md"
        seed.write_text("tampered\n", encoding="utf-8")
        info = package_lifecycle.inspect_package(self.ws, built["id"])
        self.assertEqual(info["integrity"]["status"], "inconsistent")
        with self.assertRaises(Exception):
            package_lifecycle.rerun_plan(self.ws, built["id"])
        self.assertFalse(package_migrate.detect(self.ws, built["id"])["migratable"])

    def test_crlf_only_migration_preserves_original(self):
        built = package.build_package(self.ws, self.draft)
        pkg = self.ws.runtime_path("packages", built["id"])
        seed = pkg / "seed" / "candidate.md"
        text = seed.read_text(encoding="utf-8")
        seed.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
        before = seed.read_bytes()
        found = package_migrate.detect(self.ws, built["id"])
        self.assertTrue(found["migratable"])
        self.assertEqual(found["reason"], "seed_crlf_only")
        dry = package_migrate.migrate(self.ws, built["id"])
        self.assertFalse(dry["applied"])
        self.assertEqual(seed.read_bytes(), before)
        migrated = package_migrate.migrate(self.ws, built["id"], apply=True)
        self.assertTrue(migrated["applied"])
        self.assertEqual(seed.read_bytes(), before)
        self.assertEqual(migrated["parentPackageId"], built["id"])
        self.assertEqual(migrated["integrity"]["status"], "reproducible")
        self.assertEqual(package_lifecycle.inspect_package(
            self.ws, migrated["packageId"])["provenance"]["migration"]["reason"],
            "seed_crlf_only")


if __name__ == "__main__":
    unittest.main()
