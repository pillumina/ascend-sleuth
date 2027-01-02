"""任务声明（manifest.json tasks 节）校验与指纹。"""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import tasks

PACKS = [
    ROOT / "eval" / "bench" / "inference-v1",
    ROOT / "eval" / "bench" / "pr-lookup-v1",
    ROOT / "eval" / "bench" / "expert-qa-v1",
    ROOT / "eval" / "bench" / "field-scene-v1",
]


class TasksDeclarationTest(unittest.TestCase):
    def test_all_four_manifests_declare_valid_tasks(self) -> None:
        for pack in PACKS:
            errors = tasks.validate_pack_tasks(pack)
            self.assertEqual(errors, [], f"{pack}: {errors}")
            manifest = tasks.load_manifest(pack)
            self.assertTrue(manifest.get("tasks"))
            self.assertEqual(len(tasks.load_tasks(pack)), len(manifest["tasks"]))

    def test_expert_qa_declares_only_bare(self) -> None:
        manifest = tasks.load_manifest(ROOT / "eval" / "bench" / "expert-qa-v1")
        task = manifest["tasks"][0]
        self.assertEqual(task["arms"], ["bare"])
        self.assertEqual(set(task["env"]), {"bare"})
        self.assertEqual(
            task["env"]["bare"],
            {"kb_mode": "none", "repos": "none", "trace": "not_applicable", "budget": None},
        )

    def test_field_scene_counts_and_slices_unchanged(self) -> None:
        manifest = tasks.load_manifest(ROOT / "eval" / "bench" / "field-scene-v1")
        self.assertEqual(len(manifest["cases"]), 14)
        self.assertEqual(manifest["summary"]["by_slice"], {"log_noise": 6, "midway_correction": 4, "restricted_site": 4})
        self.assertTrue(manifest.get("tasks"))

    def test_kb_only_and_full_env_mismatches_are_rejected(self) -> None:
        base = copy.deepcopy(tasks.load_manifest(ROOT / "eval" / "bench" / "inference-v1"))
        for field, bad_value in (
            ("kb_mode", "asof-git"),
            ("budget", {"turns": 50}),
            ("repos", "required"),
        ):
            manifest = copy.deepcopy(base)
            manifest["tasks"][0]["env"]["full"][field] = bad_value
            errors = tasks.validate_manifest_tasks(manifest)
            self.assertTrue(
                any("kb-only and full" in e and field in e for e in errors),
                f"{field}: {errors}",
            )

    def test_task_referencing_missing_scorer_is_rejected(self) -> None:
        manifest = copy.deepcopy(tasks.load_manifest(ROOT / "eval" / "bench" / "inference-v1"))
        manifest["tasks"][0]["scorers"][0]["name"] = "ghost_scorer"
        errors = tasks.validate_manifest_tasks(manifest)
        self.assertTrue(any("ghost_scorer" in e for e in errors), errors)

    def test_task_scorer_version_mismatch_is_rejected(self) -> None:
        manifest = copy.deepcopy(tasks.load_manifest(ROOT / "eval" / "bench" / "inference-v1"))
        manifest["tasks"][0]["scorers"][0]["version"] = "not-the-version"
        errors = tasks.validate_manifest_tasks(manifest)
        self.assertTrue(any("version mismatch" in e for e in errors), errors)

    def test_task_fingerprint_and_case_ids_are_stable(self) -> None:
        manifest = tasks.load_manifest(ROOT / "eval" / "bench" / "inference-v1")
        task = manifest["tasks"][0]
        reordered = {k: task[k] for k in reversed(list(task.keys()))}
        self.assertEqual(tasks.task_fingerprint(task), tasks.task_fingerprint(reordered))
        changed = copy.deepcopy(task)
        changed["subset"] = "all"
        self.assertNotEqual(tasks.task_fingerprint(task), tasks.task_fingerprint(changed))
        self.assertEqual(
            tasks.case_ids_sha256(["b", "a"]),
            tasks.case_ids_sha256(["a", "b"]),
        )
        self.assertEqual(len(tasks.kb_digest(ROOT)), 64)
        self.assertEqual(len(tasks.strip_set_sha256()), 64)

    def test_bad_budget_and_env_enum_are_rejected(self) -> None:
        manifest = copy.deepcopy(tasks.load_manifest(ROOT / "eval" / "bench" / "expert-qa-v1"))
        manifest["tasks"][0]["env"]["bare"]["budget"] = {"turns": 0}
        errors = tasks.validate_manifest_tasks(manifest)
        self.assertTrue(any("budget" in e for e in errors), errors)
        manifest = copy.deepcopy(tasks.load_manifest(ROOT / "eval" / "bench" / "expert-qa-v1"))
        manifest["tasks"][0]["env"]["bare"]["kb_mode"] = "bogus"
        errors = tasks.validate_manifest_tasks(manifest)
        self.assertTrue(any("kb_mode" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
