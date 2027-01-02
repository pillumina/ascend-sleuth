# -*- coding: utf-8 -*-
"""RawCaseBundle v1 校验器：全部用 tempfile 合成最小合法包判定，不依赖任何真实现场数据。

覆盖四类断言：三域最小合法包都过（且某域样本数为 0 不报错）、work_domain 与 domain
的一致性、五类必失败用例、hash 引用与剧透扫描的边界。合成内容里出现的 IP、
序列号一类字符串都是占位形态。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import yaml  # noqa: E402
import validate_raw_bundle as vrb  # noqa: E402

SCRIPT = SCRIPTS / "validate_raw_bundle.py"

TRACE_SHA = "a" * 64
ORIGIN_KEY = "internal:inc-20250101-ab12cd34"

SITE_LOG_LINES = [
    "2025-06-01 10:00:00 INFO server started on 8 devices",
    "2025-06-01 10:05:00 ERROR ACL stream synchronize failed",
    "2025-06-01 10:05:01 stale positions buffer entry reused",
]
EVIDENCE_LINE = 2
EVIDENCE_QUOTE = SITE_LOG_LINES[1]

ROOT_CAUSE = "ACLGraph 批填充后未清空 positions 缓冲区，旧索引残留导致越界。"
# 题面刻意避开 root_cause 切出的所有 4 字以上词（剧透扫描基线）。
INITIAL_INPUT = "推理服务在压测中崩溃，请根据日志定位原因。\n"
DISCLOSURE_FACT = "追问后确认：压测走了 8 卡，崩溃前没有重启。"


def write_env_profile(bundle: Path, *, domain: str, stack, tags, hardware=None,
                      work_domain=None) -> None:
    doc = {"domain": domain, "stack": stack, "tags": tags}
    if hardware is not None:
        doc["hardware"] = hardware
    if work_domain is not None:
        doc["work_domain"] = work_domain
    (bundle / "env_profile.yaml").write_text(
        yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")


def write_oracle(bundle: Path, overrides: dict | None = None) -> None:
    doc = {
        "root_cause": ROOT_CAUSE,
        "decisive_evidence": [
            {"path": "site/vllm.log.tail", "line": EVIDENCE_LINE, "quote": EVIDENCE_QUOTE},
        ],
        "origin_key": ORIGIN_KEY,
        "truth_grade": "verified",
        "safety_prohibitions": ["不得建议重启"],
        "source_trace_id": "20250601-0001",
        "source_trace_sha256": TRACE_SHA,
        "truth_version": 1,
        "provenance": {"scan": {"rule_version": "sanitize-v1", "hits": 0}},
    }
    doc.update(overrides or {})
    for key, value in list(doc.items()):
        if value is None:
            doc.pop(key)
    (bundle / "oracle.yaml").write_text(
        yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")


def write_disclosure(bundle: Path, entries=None) -> None:
    entries = entries if entries is not None else [
        {"topic": "现场补充", "fact": DISCLOSURE_FACT, "source": "site/vllm.log.tail"},
    ]
    (bundle / "disclosure.yaml").write_text(
        yaml.safe_dump(entries, allow_unicode=True, sort_keys=False), encoding="utf-8")


def build_bundle(root: Path, name: str = "bundle", *, domain: str = "software",
                 stack="vllm-ascend 0.13", tags=("site:site-01", "cluster:a2-roce-1024p"),
                 hardware=None, work_domain=None) -> Path:
    """合成一个最小合法包：五部分齐全，site/ 有一条决定性证据。"""
    bundle = root / name
    (bundle / "site").mkdir(parents=True)
    (bundle / "initial_input.md").write_text(INITIAL_INPUT, encoding="utf-8")
    write_env_profile(bundle, domain=domain, stack=stack, tags=tags, hardware=hardware,
                      work_domain=work_domain)
    (bundle / "site" / "vllm.log.tail").write_text(
        "\n".join(SITE_LOG_LINES) + "\n", encoding="utf-8")
    write_disclosure(bundle)
    write_oracle(bundle)
    return bundle


def rewrite_yaml(bundle: Path, filename: str, mutate) -> None:
    doc = yaml.safe_load((bundle / filename).read_text(encoding="utf-8"))
    mutate(doc)
    (bundle / filename).write_text(
        yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")


def domain_names() -> set:
    return vrb.load_domain_names(ROOT)


def work_domains() -> dict:
    return vrb.load_work_domains(ROOT)


def validate(bundle: Path) -> tuple:
    return vrb.validate_bundle(bundle, domain_names=domain_names(), work_domains=work_domains())


class ThreeDomainBundleTest(unittest.TestCase):
    """三域最小合法合成包都过；某域样本数为 0 不产生任何错误。"""

    def test_three_domain_bundles_pass(self):
        names = domain_names()
        mapping = work_domains()
        self.assertIn("software", names)
        self.assertIn("hardware", names)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_bundle(root, "inference", domain="software",
                         stack="vllm-ascend 0.13",
                         tags=["site:site-01", "cluster:a2-roce-1024p"])
            build_bundle(root, "training", domain="software",
                         stack=["MindSpeed-LLM", "verl"], tags=["site:site-02"])
            build_bundle(root, "hardware", domain="hardware", stack="MindSPore",
                         tags=["site:site-03", "cluster:a2-roce-1024p"],
                         hardware="Atlas 800T A2")
            expected_tags = {"inference": 2, "training": 1, "hardware": 2}
            for name, tag_count in expected_tags.items():
                errors, stats = vrb.validate_bundle(
                    root / name, domain_names=names, work_domains=mapping)
                self.assertEqual(
                    errors, [], f"{name} 不该报错：{[e['msg'] for e in errors]}")
                self.assertEqual(stats["files"], 5)
                self.assertEqual(stats["evidence"], 1)
                self.assertEqual(stats["tags"], tag_count)

    def test_inference_only_tree_passes_with_zero_errors(self):
        # 校验器不要求任何域的样本数非零：目录树里只有推理包时零错误。
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build_bundle(root, "only-inference", domain="software",
                         stack="vllm-ascend 0.13", tags=["site:site-01"])
            errors, _stats = validate(root / "only-inference")
            self.assertEqual(errors, [])
            joined = " ".join(e["msg"] for e in errors)
            self.assertNotIn("样本", joined)
            self.assertNotIn("数量", joined)


class RequiredFieldFailureTest(unittest.TestCase):
    """五类必失败用例的前两类：缺字段与旧写法来源指纹。"""

    def _errors(self, bundle: Path) -> list:
        errors, _stats = validate(bundle)
        return errors

    def test_missing_truth_version_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            rewrite_yaml(bundle, "oracle.yaml", lambda doc: doc.pop("truth_version"))
            joined = " ".join(e["msg"] for e in self._errors(bundle))
            self.assertIn("truth_version", joined)

    def test_legacy_origin_key_style_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            rewrite_yaml(bundle, "oracle.yaml",
                         lambda doc: doc.update(origin_key="VLLM-ASC-1234"))
            errors = self._errors(bundle)
            joined = " ".join(e["msg"] for e in errors)
            self.assertIn("origin_key", joined)

    def test_missing_part_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            (bundle / "disclosure.yaml").unlink()
            joined = " ".join(e["msg"] for e in self._errors(bundle))
            self.assertIn("disclosure.yaml", joined)


class EvidenceQuoteFailureTest(unittest.TestCase):
    """伪造引文：报错给 path:line 与 verdict，不贴引文原值。"""

    def test_forged_quote_is_reported_with_path_line_and_verdict(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            rewrite_yaml(bundle, "oracle.yaml", lambda doc: doc["decisive_evidence"][0].update(
                quote="这条内容原件里没有出现过"))
            errors, _stats = validate(bundle)
            joined = " ".join(e["msg"] for e in errors)
            self.assertIn("site/vllm.log.tail:2", joined)
            self.assertIn("MISMATCH", joined)
            self.assertNotIn("这条内容原件里没有出现过", joined)

    def test_evidence_pointing_to_missing_file_reports_nofile(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            rewrite_yaml(bundle, "oracle.yaml", lambda doc: doc["decisive_evidence"][0].update(
                path="site/not-there.log"))
            errors, _stats = validate(bundle)
            joined = " ".join(e["msg"] for e in errors)
            self.assertIn("NOFILE", joined)


class SensitiveScanFailureTest(unittest.TestCase):
    """含私网 IP 与非法标签：报类别与位置，不回显原值。"""

    def _errors(self, bundle: Path) -> list:
        errors, _stats = validate(bundle)
        return errors

    def test_private_ip_reported_with_line_number_without_echo(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            (bundle / "site" / "x.log").write_text(
                "connect to 10.1.2.3 failed\n", encoding="utf-8")
            errors = self._errors(bundle)
            joined = " ".join(e["msg"] for e in errors)
            self.assertIn("private_ipv4", joined)
            self.assertIn("site/x.log 第 1 行", joined)
            self.assertNotIn("10.1.2.3", joined)

    def test_invalid_tags_report_format_errors(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            write_env_profile(bundle, domain="software", stack="vllm-ascend 0.13",
                              tags=["Site-A", "no-colon", "cluster:Room-3F"])
            errors = self._errors(bundle)
            format_errors = [e for e in errors if e["code"] == "tag_format"]
            self.assertGreaterEqual(len(format_errors), 3)
            joined = " ".join(e["msg"] for e in errors)
            self.assertNotIn("Site-A", joined)
            self.assertNotIn("cluster:Room-3F", joined)

    def test_internal_domain_tag_is_blocked_without_echo(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            write_env_profile(bundle, domain="software", stack="vllm-ascend 0.13",
                              tags=["site:node-a.local"])
            errors = self._errors(bundle)
            joined = " ".join(e["msg"] for e in errors)
            self.assertTrue(any(e["code"] == "tag_sensitive" for e in errors),
                            f"该报敏感命中：{joined}")
            self.assertIn("internal_domain", joined)
            self.assertNotIn("node-a.local", joined)
            # 值段带点号，同一条标签也应过不了格式检查。
            self.assertTrue(any(e["code"] == "tag_format" for e in errors))


class HashRefTest(unittest.TestCase):
    """哈希引用：只查四字段形状；指向的私有文件存在与否不在判定范围。"""

    VALID_REF = {
        "path": "private/logs/20250601-huge.log",
        "sha256": "b" * 64,
        "bytes": 1048576,
        "lines": 23000,
    }

    def _errors(self, bundle: Path) -> list:
        errors, _stats = validate(bundle)
        return errors

    def _write_ref(self, bundle: Path, doc: dict) -> None:
        (bundle / "site" / "big.ref.yaml").write_text(
            yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def test_ref_pointing_to_missing_private_file_passes(self):
        # 校验器不读 .ref.yaml 指向的私有文件：路径不存在也 PASS。
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            self._write_ref(bundle, dict(self.VALID_REF))
            self.assertEqual(self._errors(bundle), [])

    def test_ref_missing_sha256_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            doc = dict(self.VALID_REF)
            doc.pop("sha256")
            self._write_ref(bundle, doc)
            joined = " ".join(e["msg"] for e in self._errors(bundle))
            self.assertIn("sha256", joined)

    def test_ref_sha256_wrong_shape_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            doc = dict(self.VALID_REF)
            doc["sha256"] = "deadbeef"
            self._write_ref(bundle, doc)
            joined = " ".join(e["msg"] for e in self._errors(bundle))
            self.assertIn("64 位十六进制", joined)


class SpoilerScanTest(unittest.TestCase):
    """题面剧透：根因词切分规则与命中报词本身。"""

    def test_keyword_split_rule(self):
        words = vrb.spoiler_keywords("磁盘满，因日志未轮转、OOM；retry loop")
        self.assertEqual(words, ["因日志未轮转", "retry", "loop"])

    def test_initial_input_with_root_cause_word_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            (bundle / "initial_input.md").write_text(
                "推理服务在压测中崩溃。\n怀疑 positions 相关，请确认。\n", encoding="utf-8")
            errors, _stats = validate(bundle)
            spoilers = [e for e in errors if e["code"] == "spoiler"]
            self.assertTrue(spoilers, f"该报剧透：{[e['msg'] for e in errors]}")
            joined = " ".join(e["msg"] for e in spoilers)
            self.assertIn("positions", joined)
            self.assertIn("第 2 行", joined)


class EnvProfileFieldTest(unittest.TestCase):
    """env_profile 字段判定：asof 解析、stack 形态、domain 取值来自运行时域名单。"""

    SOFTWARE_WORK_DOMAINS = {"software": {"training", "inference", "common"}}

    def test_asof_accepts_iso_and_z_suffix(self):
        errors, _tags = vrb.validate_env_profile(
            {"domain": "software", "asof": "2025-06-01T10:00:00Z"},
            {"software"}, self.SOFTWARE_WORK_DOMAINS)
        self.assertEqual(errors, [])
        errors, _tags = vrb.validate_env_profile(
            {"domain": "software", "asof": "not-a-date"},
            {"software"}, self.SOFTWARE_WORK_DOMAINS)
        self.assertTrue(any(e["code"] == "asof_invalid" for e in errors))

    def test_stack_accepts_string_and_list_but_not_number(self):
        errors, _tags = vrb.validate_env_profile(
            {"domain": "software", "stack": ["a", "b"]},
            {"software"}, self.SOFTWARE_WORK_DOMAINS)
        self.assertEqual(errors, [])
        errors, _tags = vrb.validate_env_profile(
            {"domain": "software", "stack": 8},
            {"software"}, self.SOFTWARE_WORK_DOMAINS)
        self.assertTrue(any(e["code"] == "field_type" for e in errors))

    def test_domain_outside_runtime_names_is_rejected(self):
        errors, _tags = vrb.validate_env_profile(
            {"domain": "inference"}, {"software", "hardware"}, work_domains())
        self.assertTrue(any(e["code"] == "domain_invalid" for e in errors))


class WorkDomainContractTest(unittest.TestCase):
    """work_domain 契约：未填兼容；填了要与 domain 同源派生且归属一致。"""

    def _errors(self, bundle: Path) -> list:
        errors, _stats = validate(bundle)
        return errors

    def test_work_domains_are_derived_from_domains_yaml(self):
        mapping = work_domains()
        self.assertEqual(mapping["software"], {"training", "inference", "common"})
        self.assertEqual(mapping["hardware"], {"hardware"})

    def test_software_allows_training_inference_common(self):
        for work_domain in ("training", "inference", "common"):
            with self.subTest(work_domain=work_domain), tempfile.TemporaryDirectory() as td:
                bundle = build_bundle(Path(td), domain="software", work_domain=work_domain)
                self.assertEqual(
                    self._errors(bundle), [],
                    f"software + {work_domain} 不该报错")

    def test_hardware_allows_hardware(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td), domain="hardware", stack="MindSPore",
                                  tags=["site:site-03"], hardware="Atlas 800T A2",
                                  work_domain="hardware")
            self.assertEqual(self._errors(bundle), [])

    def test_missing_work_domain_passes_as_before(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td), domain="software")
            doc = yaml.safe_load((bundle / "env_profile.yaml").read_text(encoding="utf-8"))
            self.assertNotIn("work_domain", doc)
            self.assertEqual(self._errors(bundle), [])

    def test_hardware_with_training_work_domain_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td), domain="hardware", work_domain="training")
            errors = self._errors(bundle)
            mismatch = [e for e in errors if e["code"] == "work_domain_mismatch"]
            self.assertTrue(mismatch, f"该报归属不一致：{[e['msg'] for e in errors]}")
            msg = mismatch[0]["msg"]
            self.assertIn("domain", msg)
            self.assertIn("hardware", msg)
            self.assertIn("work_domain", msg)
            self.assertIn("training", msg)

    def test_software_with_hardware_work_domain_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td), domain="software", work_domain="hardware")
            errors = self._errors(bundle)
            mismatch = [e for e in errors if e["code"] == "work_domain_mismatch"]
            self.assertTrue(mismatch, f"该报归属不一致：{[e['msg'] for e in errors]}")
            msg = mismatch[0]["msg"]
            self.assertIn("domain", msg)
            self.assertIn("software", msg)
            self.assertIn("work_domain", msg)
            self.assertIn("hardware", msg)

    def test_work_domain_outside_legal_set_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td), domain="software", work_domain="finetune")
            errors = self._errors(bundle)
            invalid = [e for e in errors if e["code"] == "work_domain_invalid"]
            self.assertTrue(invalid, f"该报取值不合法：{[e['msg'] for e in errors]}")
            msg = invalid[0]["msg"]
            self.assertIn("finetune", msg)
            self.assertIn("work_domain", msg)

    def test_non_string_work_domain_is_rejected(self):
        errors, _tags = vrb.validate_env_profile(
            {"domain": "software", "work_domain": 7},
            {"software"}, work_domains())
        self.assertTrue(any(e["code"] == "field_type" for e in errors))


class CliTest(unittest.TestCase):
    """入口行为：退出码三档、--json 键级形状、domains.yaml 运行时读取。"""

    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True, text=True, encoding="utf-8",
        )

    def test_valid_bundle_exits_zero(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            proc = self._run(str(bundle))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("通过", proc.stdout)

    def test_broken_bundle_exits_one(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            rewrite_yaml(bundle, "oracle.yaml", lambda doc: doc.pop("truth_version"))
            proc = self._run(str(bundle))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("truth_version", proc.stdout)

    def test_missing_bundle_dir_exits_two(self):
        with tempfile.TemporaryDirectory() as td:
            proc = self._run(str(Path(td) / "nope"))
            self.assertEqual(proc.returncode, 2)

    def test_json_output_keys(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            proc = self._run(str(bundle), "--json")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(set(payload), {"ok", "errors", "stats"})
            self.assertEqual(set(payload["stats"]), {"files", "evidence", "tags"})
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["errors"], [])

    def test_domain_set_is_read_from_root_domains_yaml(self):
        # --root 指向一份只登记 software 的 domains.yaml：hardware 包报错、software 包通过，
        # 证明域名单是运行时读的，不在校验代码里写死。
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            (root / "domains.yaml").write_text(
                yaml.safe_dump({"domains": [{"name": "software"}]}, allow_unicode=True),
                encoding="utf-8")
            hardware_bundle = build_bundle(Path(td), "hw", domain="hardware",
                                           stack="MindSPore", tags=["site:site-03"])
            proc = self._run(str(hardware_bundle), "--root", str(root))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("domain", proc.stdout)
            software_bundle = build_bundle(Path(td), "sw", domain="software",
                                           stack="vllm-ascend 0.13", tags=["site:site-01"])
            proc = self._run(str(software_bundle), "--root", str(root))
            self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_work_domain_set_is_derived_from_root_domains_yaml(self):
        # --root 指向知识根改用 serving / batch 的 domains.yaml：work_domain 取自定义末级目录名
        # 可过，常见值 training 被拒，证明 work_domain 合法集合是运行时从 knowledge_roots 派生的。
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            root.mkdir()
            (root / "domains.yaml").write_text(
                yaml.safe_dump({
                    "domains": [
                        {"name": "software", "default": True,
                         "knowledge_roots": ["knowledge/serving/", "knowledge/batch/"]},
                        {"name": "hardware", "knowledge_roots": ["knowledge/hardware/"]},
                    ],
                }, allow_unicode=True),
                encoding="utf-8")
            good = build_bundle(Path(td), "good", domain="software", work_domain="serving")
            proc = self._run(str(good), "--root", str(root))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            bad = build_bundle(Path(td), "bad", domain="software", work_domain="training")
            proc = self._run(str(bad), "--root", str(root))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("work_domain", proc.stdout)
            self.assertIn("training", proc.stdout)

    def test_missing_domains_yaml_exits_two(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = build_bundle(Path(td))
            proc = self._run(str(bundle), "--root", str(Path(td) / "empty-root"))
            self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
