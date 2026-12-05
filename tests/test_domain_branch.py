# -*- coding: utf-8 -*-
"""非默认域的索引分支与草稿校验跳过：域根下的条目按域声明折 ns、按索引轴分组。"""

import sys
import tempfile
import types
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_index as bi  # noqa: E402
import verify_case_draft as vcd  # noqa: E402

REGISTRY = {
    "domains": [
        {"name": "software", "default": True,
         "knowledge_roots": ["knowledge/common/"],
         "entry_schema": "docs/spec/case-schema.md"},
        {"name": "hardware",
         "knowledge_roots": ["knowledge/hardware/"],
         "entry_schema": "knowledge/hardware/_meta/entry-schema.yaml",
         "flow_appendix": "skills/diagnose/references/hardware-flow.md"},
    ]
}

SCHEMA = {
    "domain": "hardware",
    "category": {"field": "category", "values": ["link"]},
    "file_required": ["family"],
    "required": ["id"],
    "index_projection": {"sig": ["signature.primary", "signature.fallback"],
                         "tags": ["family"], "symptoms": "symptoms"},
}

SOFTWARE_CASE = """cases:
  - id: COMMON-1
    title: "软件 case"
    category: interrupt
    symptoms:
      - "训练中断"
"""


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _entry(cid: str, verified: bool, platforms=None) -> str:
    doc = {
        "family": "测试家族",
        "cases": [{
            "id": cid,
            "title": "测试条目",
            "category": "link",
            "verified": verified,
            "signature": {"primary": "(?i)EI0002"},
            "symptoms": ["日志报 EI0002"],
            "cause": "测试",
            "platforms": platforms or [],
            "sample_log": ["EI0002"],
            "evidence_commands": [{"cmd": "npu-smi info", "side_effect": "none"}],
            "actions": [{"do": "复位", "severity": "service-affecting"}],
            "source": "https://example.invalid/x",
            "last_verified": "2026-12-05",
        }],
    }
    return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)


class DomainBranchTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root, "docs/spec/case-schema.md", "x")
        _write(self.root, "skills/diagnose/references/hardware-flow.md", "x")
        _write(self.root, "domains.yaml", yaml.safe_dump(REGISTRY, allow_unicode=True))
        _write(self.root, "knowledge/hardware/_meta/entry-schema.yaml",
               yaml.safe_dump(SCHEMA, allow_unicode=True))
        _write(self.root, "knowledge/common/interrupt/COMMON-1.yaml", SOFTWARE_CASE)
        _write(self.root, "knowledge/hardware/link/hw-a-001.yaml",
               _entry("hw-a-001", True, ["A2-910B"]))
        _write(self.root, "knowledge/hardware/link/hw-b-002.yaml", _entry("hw-b-002", False))

    def tearDown(self):
        self._tmp.cleanup()

    def test_collect_folds_domain_root_and_drops_unverified(self):
        ns = bi.collect(self.root, scores={})
        self.assertIn("common", ns)
        self.assertIn("hardware", ns)
        rows = ns["hardware"]["link"]
        self.assertEqual([r["id"] for r in rows], ["hw-a-001"])
        self.assertIn("(?i)EI0002", rows[0]["sig"])
        self.assertEqual(rows[0]["category"], "link")
        self.assertEqual(rows[0]["file"], "knowledge/hardware/link/hw-a-001.yaml")
        self.assertEqual(rows[0]["platforms"], ["A2-910B"])
        # 代际视图：同一行按 platforms 派生一份（消费方已知平台时直读），不进总表
        derived = bi.derived_views(ns, __import__("_domains").load_registry(self.root))
        self.assertIn("hardware__a2", derived)
        self.assertEqual([r["id"] for r in derived["hardware__a2"]["link"]], ["hw-a-001"])

    def test_dir_check_is_quiet_for_domain_root(self):
        self.assertEqual(bi.dir_category_problems(self.root), [])

    def test_verify_case_draft_skips_other_domains(self):
        paths = vcd.collect_targets(self.root, types.SimpleNamespace(all=True, targets=[]))
        names = {p.name for p in paths}
        self.assertEqual(names, {"COMMON-1.yaml"})


if __name__ == "__main__":
    unittest.main()
