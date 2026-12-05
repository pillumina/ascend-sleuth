# -*- coding: utf-8 -*-
"""域注册表与签名条目校验：注册表形状、样本回放、同形签名提醒。"""

import copy
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_signature_entry as cse  # noqa: E402

CASE = {
    "id": "hw-ei0002-heartbeat-001",
    "title": "EI0002 通知等待超时",
    "category": "link",
    "verified": True,
    "signature": {
        "primary": "(?i)EI0002.*Notify register times out",
        "fallback": "(?i)Heartbeat Lost Occurred",
    },
    "symptoms": ["日志报 EI0002"],
    "cause": "对端退出或链路断链",
    "platforms": [],
    "sample_log": [
        "EI0002: The wait execution of the Notify register times out.",
        "ExceptionType:[Heartbeat Lost Occurred]",
    ],
    "evidence_commands": [{"cmd": "npu-smi info", "side_effect": "none"}],
    "actions": [{"do": "复位网口", "severity": "service-affecting"}],
    "evidence_level": "official-doc",
    "confirm_with": {"cmd": "npu-smi info -t health -i 0", "expect": "Health Status : OK"},
    "differential": "若对端也丢心跳，先查对端与交换平面",
    "source": "https://example.invalid/doc",
    "last_verified": "2026-12-05",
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


def _write(root: Path, rel: str, doc) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _registry(**overrides):
    reg = {
        "domains": [
            {"name": "software", "default": True,
             "knowledge_roots": ["knowledge/common/"],
             "entry_schema": "docs/spec/case-schema.md"},
            {"name": "hardware",
             "knowledge_roots": ["knowledge/hardware/"],
             "pack": "domain-packs/hardware/"},
        ]
    }
    for key, value in overrides.items():
        for d in reg["domains"]:
            if d["name"] == key:
                d.update(value)
    return reg


class SignatureEntryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "knowledge" / "common").mkdir(parents=True)
        (self.root / "docs" / "spec").mkdir(parents=True)
        (self.root / "docs" / "spec" / "case-schema.md").write_text("x", encoding="utf-8")
        _write(self.root, "domain-packs/hardware/entry-schema.yaml", SCHEMA)
        _write(self.root, "domain-packs/hardware/flow.md", "x")
        _write(self.root, "domain-packs/hardware/sedimentation.md", "x")
        _write(self.root, "domains.yaml", _registry())

    def tearDown(self):
        self._tmp.cleanup()

    def _write_entry(self, case=None, family="集合通信链路超时"):
        _write(self.root, "knowledge/hardware/link/hw-ei0002-heartbeat-001.yaml",
               {"family": family, "cases": [case or copy.deepcopy(CASE)]})

    def _problems(self):
        problems, warnings = cse.check(self.root)
        return problems, warnings

    def test_valid_entry_passes(self):
        self._write_entry()
        problems, warnings = self._problems()
        self.assertEqual(problems, [])
        self.assertEqual(warnings, [])

    def test_missing_sample_fails_when_verified(self):
        case = copy.deepcopy(CASE)
        case["sample_log"] = []
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("sample_log 不能为空" in p for p in problems))

    def test_sample_must_match_primary(self):
        case = copy.deepcopy(CASE)
        case["sample_log"] = ["ExceptionType:[Heartbeat Lost Occurred]"]
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("没有样本命中 signature.primary" in p for p in problems))

    def test_fallback_needs_sample_of_its_own(self):
        case = copy.deepcopy(CASE)
        case["sample_log"] = [
            "EI0002 Notify register times out. ExceptionType:[Heartbeat Lost Occurred]"
        ]
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("只命中自己" in p for p in problems))

    def test_unverified_allows_empty_sample(self):
        case = copy.deepcopy(CASE)
        case["verified"] = False
        case["sample_log"] = []
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertEqual(problems, [])

    def test_bad_regex_fails(self):
        case = copy.deepcopy(CASE)
        case["signature"]["primary"] = "(?i)EI0002["
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("正则编译失败" in p for p in problems))

    def test_duplicate_signature_warns(self):
        self._write_entry()
        second = copy.deepcopy(CASE)
        second["id"] = "hw-ei0002-heartbeat-002"
        _write(self.root, "knowledge/hardware/link/hw-ei0002-heartbeat-002.yaml",
               {"family": "同族", "cases": [second]})
        problems, warnings = self._problems()
        self.assertEqual(problems, [])
        self.assertTrue(any("signature.primary 相同" in w for w in warnings))

    def test_two_defaults_fail(self):
        reg = _registry()
        reg["domains"][1]["default"] = True
        _write(self.root, "domains.yaml", reg)
        problems, _ = self._problems()
        self.assertTrue(any("恰好一个" in p for p in problems))

    def test_overlapping_roots_fail(self):
        reg = _registry()
        reg["domains"][0]["knowledge_roots"] = ["knowledge/"]
        _write(self.root, "domains.yaml", reg)
        problems, _ = self._problems()
        self.assertTrue(any("知识根重叠" in p for p in problems))

    def test_projection_paths_must_resolve(self):
        schema = copy.deepcopy(SCHEMA)
        schema["index_projection"] = {"sig": ["signature.missing"]}
        _write(self.root, "domain-packs/hardware/entry-schema.yaml", schema)
        self._write_entry()
        problems, _ = self._problems()
        self.assertTrue(any("都取不到值" in p for p in problems))

    def test_schema_requires_projection(self):
        schema = copy.deepcopy(SCHEMA)
        del schema["index_projection"]
        _write(self.root, "domain-packs/hardware/entry-schema.yaml", schema)
        self._write_entry()
        problems, _ = self._problems()
        self.assertTrue(any("缺 index_projection.sig" in p for p in problems))

    def test_variants_valid(self):
        case = copy.deepcopy(CASE)
        case["variants"] = [{
            "platforms": ["A5-950"],
            "actions": [{"do": "用 950 三段式命令", "severity": "service-affecting"}],
            "evidence_commands": [{"cmd": "hccn_tool -g -link_stat -i {npu_id} -u {unit} -p {port}",
                                   "side_effect": "none"}],
        }]
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertEqual([p for p in problems if "variants" in p], [])

    def test_variants_need_platforms(self):
        case = copy.deepcopy(CASE)
        case["variants"] = [{"actions": [{"do": "x", "severity": "benign"}]}]
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("platforms 应为非空字符串列表" in p for p in problems))

    def test_variants_cannot_carry_signature(self):
        case = copy.deepcopy(CASE)
        case["variants"] = [{"platforms": ["A5-950"], "signature": {"primary": "(?i)X"}}]
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("不允许的字段" in p for p in problems))

    def test_evidence_level_enum(self):
        case = copy.deepcopy(CASE)
        case["evidence_level"] = "device-observed"
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertEqual([p for p in problems if "evidence_level" in p], [])
        case["evidence_level"] = "looks-good"
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("evidence_level" in p for p in problems))

    def test_confirm_with_needs_expect(self):
        case = copy.deepcopy(CASE)
        case["confirm_with"] = {"cmd": "npu-smi info -t health -i 0"}
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("confirm_with" in p for p in problems))

    def test_differential_must_be_string(self):
        case = copy.deepcopy(CASE)
        case["differential"] = ["a", "b"]
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("differential" in p for p in problems))

    def test_missing_evidence_level_warns(self):
        case = copy.deepcopy(CASE)
        case.pop("evidence_level", None)
        self._write_entry(case)
        _, warnings = self._problems()
        self.assertTrue(any("缺 evidence_level" in w for w in warnings))

    def test_pack_dir_must_exist(self):
        reg = _registry()
        reg["domains"][1]["pack"] = "domain-packs/missing/"
        _write(self.root, "domains.yaml", reg)
        problems, _ = self._problems()
        self.assertTrue(any("pack 指向的目录不存在" in p for p in problems))

    def test_pack_needs_core_files(self):
        (self.root / "domain-packs/hardware/flow.md").unlink()
        problems, _ = self._problems()
        self.assertTrue(any("域包缺 flow.md" in p for p in problems))

    def test_domain_name_must_match_root_dir(self):
        reg = _registry()
        reg["domains"][1]["knowledge_roots"] = ["knowledge/other/"]
        (self.root / "knowledge" / "other").mkdir(parents=True)
        _write(self.root, "domains.yaml", reg)
        problems, _ = self._problems()
        self.assertTrue(any("域名与知识根的顶层目录不一致" in p for p in problems))

    def test_id_must_match_filename(self):
        case = copy.deepcopy(CASE)
        case["id"] = "hw-other-001"
        self._write_entry(case)
        problems, _ = self._problems()
        self.assertTrue(any("与文件名" in p for p in problems))

    def test_file_family_required(self):
        _write(self.root, "knowledge/hardware/link/hw-ei0002-heartbeat-001.yaml",
               {"cases": [copy.deepcopy(CASE)]})
        problems, _ = self._problems()
        self.assertTrue(any("文件级必填字段 family" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
