#!/usr/bin/env python3
"""field-scene-v1 数据体检测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import state_machine  # noqa: E402
import validate_dataset  # noqa: E402


class TestDataset(unittest.TestCase):
    def test_pack_passes_validation(self) -> None:
        errors = validate_dataset.validate_pack(state_machine.PACK_DIR, validate_dataset.REPO_ROOT)
        self.assertEqual(errors, [])

    def test_manifest_counts_and_slices(self) -> None:
        manifest = state_machine.load_manifest()
        self.assertEqual(manifest["case_count"], 14)
        self.assertEqual(manifest["summary"]["by_slice"], {"log_noise": 6, "midway_correction": 4, "restricted_site": 4})
        self.assertEqual(len(manifest["cases"]), 14)

    def test_every_sample_declares_inference_v1_source_and_zero_kb_overlap(self) -> None:
        manifest = state_machine.load_manifest()
        for entry in manifest["cases"]:
            kernel = entry["source_kernel"]
            self.assertEqual(kernel["tier"], "standard")
            self.assertEqual(entry["upstream_kb_overlap"], [])
            self.assertIn(kernel["sample_file"], entry["upstream_eval_overlap"])
            self.assertTrue(entry["upstream_eval_overlap_note"])
            sample = state_machine.load_sample(state_machine.PACK_DIR / entry["sample_file"])
            self.assertEqual(sample["slice"], entry["slice"])
            self.assertNotIn("#", str(sample["input"]["phenomenon"]))


if __name__ == "__main__":
    unittest.main()
