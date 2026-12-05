# -*- coding: utf-8 -*-
"""case 的 related_entries：只认非默认域里存在的条目 id。"""

import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import verify_case_draft as vcd  # noqa: E402

CASE = {
    "id": "C-1", "title": "t", "category": "interrupt", "symptoms": ["s"],
    "quickly_check": {"primary": {"command_template": "grep x", "expected": "regex: x"}},
    "diagnosis": [{"command_template": "grep x", "expected": "regex: x"}],
    "root_cause": "rc", "fix": "f", "severity": "benign", "fix_type": "env-var",
    "tags": [], "platforms": [], "compat": [], "investigation_quality": "medium",
}


class RelatedEntriesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "knowledge" / "common").mkdir(parents=True)
        registry = {"domains": [
            {"name": "software", "default": True,
             "knowledge_roots": ["knowledge/common/"],
             "entry_schema": "docs/spec/case-schema.md"},
            {"name": "hardware", "knowledge_roots": ["knowledge/hardware/"],
             "entry_schema": "knowledge/hardware/_meta/entry-schema.yaml"},
        ]}
        (self.root / "domains.yaml").write_text(
            yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
        entry = self.root / "knowledge" / "hardware" / "link" / "hw-x.yaml"
        entry.parent.mkdir(parents=True)
        entry.write_text(yaml.safe_dump({"family": "f", "cases": [{"id": "hw-x"}]},
                                        allow_unicode=True), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _fails(self, related):
        case = dict(CASE, related_entries=related)
        fails = []
        vcd.check_case(case, Path("x.yaml"), {}, fails.append, lambda *a: None, self.root)
        return [f for f in fails if "related_entries" in f]

    def test_existing_entry_passes(self):
        self.assertEqual(self._fails(["hw-x"]), [])

    def test_missing_entry_fails(self):
        fails = self._fails(["hw-missing"])
        self.assertTrue(fails and "指向不存在" in fails[0])

    def test_bad_shape_fails(self):
        fails = self._fails([""])
        self.assertTrue(fails and "应为" in fails[0])


if __name__ == "__main__":
    unittest.main()
