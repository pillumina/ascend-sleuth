# -*- coding: utf-8 -*-
"""硬件检查库：形状校验、只读约束与样本回放。"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_evidence as ce  # noqa: E402

REGISTRY = {"domains": [
    {"name": "software", "default": True,
     "knowledge_roots": ["knowledge/common/"],
     "entry_schema": "docs/spec/case-schema.md"},
    {"name": "hardware", "knowledge_roots": ["knowledge/hardware/"],
     "entry_schema": "knowledge/hardware/_meta/entry-schema.yaml"},
]}

SCHEMA = {"domain": "hardware", "category": {"values": ["chip", "link"]},
          "required": ["id"], "index_projection": {"sig": ["signature.primary"]}}

CHECK = {
    "id": "hw-chip-sibling-health",
    "title": "同机其它卡的 health 与 ECC",
    "when": {"layer": "chip", "platforms": []},
    "commands": [{"cmd": "npu-smi info -t health -i {other}", "side_effect": "none"}],
    "facts": [
        {"name": "sibling_critical", "pattern": "(?i)Health Status\\s*:\\s*Critical"},
        {"name": "sibling_double_bit", "pattern": "(?i)HBM Double Bit Error Count\\s*:\\s*(?!0\\b)\\d+"},
    ],
    "samples": [
        {"input": "Health Status : Critical\nHBM Double Bit Error Count : 0",
         "expected": {"sibling_critical": True, "sibling_double_bit": False}},
        {"input": "Health Status : OK\nHBM Double Bit Error Count : 3",
         "expected": {"sibling_critical": False, "sibling_double_bit": True}},
    ],
    "source": "https://example.invalid/x",
    "last_verified": "2026-12-05",
}


def _write(root: Path, rel: str, doc) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


class CheckEvidenceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root, "domains.yaml", REGISTRY)
        _write(self.root, "knowledge/hardware/_meta/entry-schema.yaml", SCHEMA)
        _write(self.root, "knowledge/hardware/_meta/checks.yaml", {"checks": [CHECK]})

    def tearDown(self):
        self._tmp.cleanup()

    def _problems(self):
        problems, _ = ce.validate(self.root)
        return problems

    def test_valid_check_passes(self):
        self.assertEqual(self._problems(), [])

    def test_evaluate_returns_facts(self):
        facts = ce.evaluate(CHECK, CHECK["samples"][1]["input"])
        self.assertEqual(facts, {"sibling_critical": False, "sibling_double_bit": True})

    def test_sample_mismatch_fails(self):
        bad = dict(CHECK)
        bad["samples"] = [{"input": "Health Status : OK", "expected": {"sibling_critical": True,
                                                                       "sibling_double_bit": False}}]
        _write(self.root, "knowledge/hardware/_meta/checks.yaml", {"checks": [bad]})
        self.assertTrue(any("回放不一致" in p for p in self._problems()))

    def test_non_readonly_command_fails(self):
        bad = dict(CHECK)
        bad["commands"] = [{"cmd": "reboot", "side_effect": "restart"}]
        _write(self.root, "knowledge/hardware/_meta/checks.yaml", {"checks": [bad]})
        self.assertTrue(any("不是只读" in p for p in self._problems()))

    def test_bad_regex_fails(self):
        bad = dict(CHECK)
        bad["facts"] = [{"name": "x", "pattern": "(["}]
        _write(self.root, "knowledge/hardware/_meta/checks.yaml", {"checks": [bad]})
        self.assertTrue(any("正则编译失败" in p for p in self._problems()))

    def test_layer_must_be_declared(self):
        bad = dict(CHECK)
        bad["when"] = {"layer": "gpu"}
        _write(self.root, "knowledge/hardware/_meta/checks.yaml", {"checks": [bad]})
        self.assertTrue(any("不在域声明的层级" in p for p in self._problems()))


if __name__ == "__main__":
    unittest.main()
