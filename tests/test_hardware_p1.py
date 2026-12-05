# -*- coding: utf-8 -*-
"""P1：硬件条目健康检查与条目草案升格。"""

import copy
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import hardware_health as hh  # noqa: E402
import promote_entry_draft as ped  # noqa: E402

REGISTRY = {
    "domains": [
        {"name": "software", "default": True,
         "knowledge_roots": ["knowledge/training/", "knowledge/inference/", "knowledge/common/"],
         "entry_schema": "docs/spec/case-schema.md"},
        {"name": "hardware", "knowledge_roots": ["knowledge/hardware/"],
         "entry_schema": "knowledge/hardware/_meta/entry-schema.yaml",
         "flow_appendix": "skills/diagnose/references/hardware-flow.md"},
    ]
}

SCHEMA = {
    "domain": "hardware",
    "category": {"field": "category", "values": ["link", "chip"]},
    "file_required": ["family"],
    "required": ["id", "title", "category", "verified", "signature", "symptoms", "cause",
                 "platforms", "sample_log", "evidence_commands", "actions", "source",
                 "last_verified"],
    "index_projection": {"sig": ["signature.primary", "signature.fallback"],
                         "tags": ["family"], "symptoms": "symptoms"},
}


def entry(cid, verified=True, last_verified="2026-12-05", sample="BASEONLY 日志",
          sig="(?i)BASEONLY"):
    return {
        "family": "测试家族",
        "cases": [{
            "id": cid, "title": "测试条目", "category": "link", "verified": verified,
            "signature": {"primary": sig},
            "symptoms": ["日志报 EI0002"], "cause": "测试", "platforms": [],
            "sample_log": [sample],
            "evidence_commands": [{"cmd": "npu-smi info", "side_effect": "none"}],
            "actions": [{"do": "复位", "severity": "service-affecting"}],
            "source": "https://example.invalid/x", "last_verified": last_verified,
        }],
    }


def _write(root: Path, rel: str, doc) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root, "domains.yaml", REGISTRY)
        _write(self.root, "docs/spec/case-schema.md", {"note": "stub"})
        _write(self.root, "skills/diagnose/references/hardware-flow.md", {"note": "stub"})
        _write(self.root, "knowledge/hardware/_meta/entry-schema.yaml", SCHEMA)
        _write(self.root, "knowledge/hardware/link/hw-base-001.yaml", entry("hw-base-001"))
        for name in ("training", "inference", "common"):
            (self.root / "knowledge" / name).mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self._tmp.cleanup()


class HealthTest(Base):
    def _activity(self, rows):
        _write(self.root, "metrics/entry-activity/ascend-sleuth.yaml", {"cases": rows})

    def test_degrade_and_stale_flags(self):
        _write(self.root, "knowledge/hardware/link/hw-old-002.yaml",
               entry("hw-old-002", last_verified="2020-01-01"))
        _write(self.root, "knowledge/hardware/link/hw-new-003.yaml",
               entry("hw-new-003", last_verified=date.today().isoformat()))
        self._activity({
            "hw-base-001": {"totals": {"loaded": 4, "resolved": 0, "misdiagnosed": 1},
                            "last_hit": "2026-W48"},
            "hw-old-002": {"totals": {"loaded": 1, "resolved": 1}},
            "hw-new-003": {"totals": {"loaded": 1, "resolved": 1}},
        })
        rows = {r["id"]: r for r in hh.collect(self.root, 90)}
        self.assertIn("退化候选", rows["hw-base-001"]["flags"])
        self.assertIn("过期待复核", rows["hw-old-002"]["flags"])
        self.assertEqual(rows["hw-new-003"]["flags"], [])

    def test_unverified_flagged(self):
        _write(self.root, "knowledge/hardware/link/hw-new-002.yaml",
               entry("hw-new-002", verified=False, last_verified=date.today().isoformat(),
                     sample="no match here"))
        rows = {r["id"]: r for r in hh.collect(self.root, 90)}
        self.assertIn("待核实", rows["hw-new-002"]["flags"])


class PromoteTest(Base):
    def _draft(self, cid="hw-draft-001", **overrides):
        overrides.setdefault("sig", "(?i)EI0002")
        overrides.setdefault("sample", "EI0002 Notify register times out")
        doc = entry(cid, **overrides)
        doc["draft"] = {"note": "来自一次现场"}
        return _write(self.root, f"postmortems/inbox/{cid}.entry.yaml", doc)

    def test_promote_valid_draft(self):
        draft = self._draft()
        self.assertEqual(ped.promote(draft, self.root, "hardware"), 0)
        target = self.root / "knowledge/hardware/link/hw-draft-001.yaml"
        self.assertTrue(target.is_file())
        doc = yaml.safe_load(target.read_text(encoding="utf-8"))
        self.assertNotIn("draft", doc)
        self.assertEqual(doc["cases"][0]["id"], "hw-draft-001")

    def test_sample_must_match(self):
        draft = self._draft(sample="完全不相干的日志")
        self.assertEqual(ped.promote(draft, self.root, "hardware"), 1)
        self.assertFalse((self.root / "knowledge/hardware/link/hw-draft-001.yaml").exists())

    def test_duplicate_signature_refused(self):
        _write(self.root, "knowledge/hardware/link/hw-same-002.yaml",
               entry("hw-same-002", sig="(?i)EI0002", sample="EI0002 Notify register times out"))
        draft = self._draft()
        self.assertEqual(ped.promote(draft, self.root, "hardware"), 1)
        self.assertEqual(
            ped.promote(draft, self.root, "hardware", allow_duplicate=True), 0)

    def test_id_must_match_filename(self):
        path = _write(self.root, "postmortems/inbox/hw-other.entry.yaml", entry("hw-draft-001"))
        self.assertEqual(ped.promote(path, self.root, "hardware"), 1)

    def test_check_only_does_not_write(self):
        draft = self._draft()
        self.assertEqual(ped.promote(draft, self.root, "hardware", check_only=True), 0)
        self.assertFalse((self.root / "knowledge/hardware/link/hw-draft-001.yaml").exists())

    def test_update_requires_flag(self):
        draft = self._draft()
        self.assertEqual(ped.promote(draft, self.root, "hardware"), 0)
        again = self._draft()
        self.assertEqual(ped.promote(again, self.root, "hardware"), 1)
        self.assertEqual(ped.promote(again, self.root, "hardware", update=True), 0)


if __name__ == "__main__":
    unittest.main()
