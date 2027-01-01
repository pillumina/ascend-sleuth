# -*- coding: utf-8 -*-
"""脱敏扫描器：五类规则、公开域名白名单、地址豁免，以及样本准入的脱敏记录判据。

测试里的密钥形态都是合成的占位值（``AKIA`` + 16 个 ``X`` 这类），不是真实凭据。
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import _sensitive_patterns as sp  # noqa: E402
import sanitize_scan  # noqa: E402
from evolve.contracts import Sample  # noqa: E402
from evolve.samples import SampleStore, sanitize_record_errors  # noqa: E402

SCRIPT = ROOT / "scripts" / "sanitize_scan.py"

# 合成的占位值：形态像凭据，内容不是凭据。
FAKE_AKIA = "AKIA" + "X" * 16
FAKE_SK = "sk-" + "X" * 32
FAKE_GHP = "ghp_" + "X" * 36
FAKE_MAC = "00:1A:2B:3C:4D:5E"
FAKE_SN = "SN: 0123456789AB"


class RuleCoverageTest(unittest.TestCase):
    """五类规则各有一个正例。"""

    def _categories(self, text):
        return [hit["category"] for hit in sp.scan_text(text)]

    def test_secret_rule_hits_credential_shapes(self):
        for text in (FAKE_AKIA, FAKE_SK, FAKE_GHP,
                     "Authorization: Bearer abcdefghijklmnopqrst",
                     "-----BEGIN RSA PRIVATE KEY-----",
                     "password=hunter2xyz"):
            with self.subTest(text=text[:12]):
                self.assertIn("secret", self._categories(text))

    def test_private_ipv4_rule_hits_private_ranges(self):
        for text in ("10.1.2.3", "172.16.0.9", "192.168.1.10"):
            with self.subTest(text=text):
                self.assertIn("private_ipv4", self._categories(text))

    def test_personal_path_rule_hits_home_directories(self):
        for text in ("/Users/sample-user/work", "/home/sample-user/work",
                     "C:\\Users\\sample-user\\work"):
            with self.subTest(text=text):
                self.assertIn("personal_path", self._categories(text))

    def test_internal_domain_rule_hits_internal_suffixes(self):
        for text in ("node01.local", "https://host.corp/x", "printer01.lan"):
            with self.subTest(text=text):
                self.assertIn("internal_domain", self._categories(text))

    def test_device_id_rule_hits_serial_numbers_and_mac(self):
        for text in (FAKE_MAC, FAKE_SN):
            with self.subTest(text=text[:8]):
                self.assertIn("device_id", self._categories(text))

    def test_line_number_is_reported(self):
        hits = sp.scan_text("第一行没有命中\n第二行有 10.1.2.3\n")
        self.assertEqual([hit["line"] for hit in hits], [2])


class PublicDomainTest(unittest.TestCase):
    """公开文档域名不是内部域名；内部后缀是。"""

    def test_public_huawei_document_domains_are_not_flagged(self):
        for domain in ("support.huawei.com", "e.huawei.com", "download.huawei.com",
                       "developer.huawei.com", "www.huawei.com", "huawei.com",
                       "support.huaweicloud.com"):
            with self.subTest(domain=domain):
                text = "参考 https://" + domain + "/enterprise/zh/index.html"
                self.assertEqual(sp.scan_text(text), [])

    def test_internal_suffix_is_flagged(self):
        # 弱后缀（``.local``）要多一条形状条件：首段标签带数字才报。
        self.assertEqual(sp.scan_text("build.local"), [])
        self.assertIn("internal_domain",
                      [hit["category"] for hit in sp.scan_text("node01.local")])


class AddressExemptionTest(unittest.TestCase):
    """回环与 RFC 5737 示例段不报；私网段要报。"""

    def _categories(self, text):
        return [hit["category"] for hit in sp.scan_text(text)]

    def test_loopback_and_documentation_ranges_are_exempt(self):
        for text in ("127.0.0.1", "192.0.2.10", "198.51.100.7", "203.0.113.9",
                     "0.0.0.0", "255.255.255.255"):
            with self.subTest(text=text):
                self.assertNotIn("private_ipv4", self._categories(text))

    def test_private_range_is_flagged(self):
        self.assertIn("private_ipv4", self._categories("10.1.2.3"))


class NoValueLeakTest(unittest.TestCase):
    """返回值与异常都不带命中的原值。"""

    def test_scan_text_result_has_no_matched_value(self):
        text = "server " + FAKE_AKIA + " at 10.1.2.3 in /Users/sample-user/x"
        result = sp.scan_text(text)
        dumped = json.dumps(result, ensure_ascii=False)
        for secret in (FAKE_AKIA, "10.1.2.3", "/Users/sample-user"):
            with self.subTest(value=secret):
                self.assertNotIn(secret, dumped)

    def test_scan_paths_result_has_no_matched_value(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sample.yaml"
            path.write_text("host 192.168.5.5\n", encoding="utf-8")
            result = sp.scan_paths([Path(td)], ("**/*",))
        dumped = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("192.168.5.5", dumped)
        self.assertEqual(result["hits"], 1)
        self.assertEqual(result["locations"][0]["category"], "private_ipv4")


class ScanPathsResultTest(unittest.TestCase):
    """``scan_paths`` 的结构：规则版本、命中数、按类别计数与位置。"""

    def test_result_shape(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.yaml").write_text("x 10.1.2.3\n", encoding="utf-8")
            (root / "b.yaml").write_text("y 192.168.1.1\nz 10.2.2.2\n", encoding="utf-8")
            result = sp.scan_paths([root], ("**/*.yaml",))
        self.assertEqual(result["rule_version"], sp.SCAN_RULE_VERSION)
        self.assertEqual(result["hits"], 3)
        self.assertEqual(result["by_category"]["private_ipv4"], 3)
        self.assertEqual(result["by_category"]["secret"], 0)
        lines = sorted(item["line"] for item in result["locations"])
        self.assertEqual(lines, [1, 1, 2])


class ProvenanceScanContractTest(unittest.TestCase):
    """``provenance.scan`` 的取值判据。"""

    @staticmethod
    def _sample(scan):
        return Sample(
            id="S-1", status="candidate", object_type="diagnosis", origin="field",
            purpose="evaluation", source="traces/x.yaml", expected={"resolution": "r"},
            provenance={
                "trigger": "manual_case", "sanitized": True, "redactions": [],
                "confidence": "maintainer-reviewed", "extraction": "manual",
                "scan": scan,
            },
        )

    def test_valid_scan_record_is_accepted(self):
        errors = self._sample({"rule_version": "sanitize-v1", "hits": 0}).errors()
        self.assertEqual(errors, [])

    def test_absent_scan_record_is_accepted(self):
        sample = Sample(
            id="S-1", status="candidate", object_type="diagnosis", origin="field",
            purpose="evaluation", source="traces/x.yaml", expected={"resolution": "r"},
            provenance={
                "trigger": "manual_case", "sanitized": True, "redactions": [],
                "confidence": "maintainer-reviewed", "extraction": "manual",
            },
        )
        self.assertEqual(sample.errors(), [])

    def test_negative_hits_is_rejected(self):
        errors = self._sample({"rule_version": "sanitize-v1", "hits": -1}).errors()
        self.assertTrue(any("hits" in message for message in errors))

    def test_boolean_hits_is_rejected(self):
        errors = self._sample({"rule_version": "sanitize-v1", "hits": True}).errors()
        self.assertTrue(any("hits" in message for message in errors))

    def test_empty_rule_version_is_rejected(self):
        errors = self._sample({"rule_version": "", "hits": 0}).errors()
        self.assertTrue(any("rule_version" in message for message in errors))

    def test_unknown_scan_field_is_rejected(self):
        errors = self._sample(
            {"rule_version": "sanitize-v1", "hits": 0, "extra": 1}).errors()
        self.assertTrue(any("unknown provenance.scan" in message for message in errors))


class AdmissionScanRecordTest(unittest.TestCase):
    """准入判据：新样本进评测或测试前要附脱敏记录；存量样本不受影响。"""

    def _store(self, td):
        return SampleStore(root=Path(td))

    @staticmethod
    def _sample(provenance):
        return Sample(
            id="S-1", status="candidate", object_type="diagnosis", origin="field",
            purpose="evaluation", source="traces/x.yaml", expected={"resolution": "r"},
            provenance=provenance,
        )

    def _base_provenance(self, **extra):
        provenance = {
            "trigger": "manual_case", "sanitized": True, "redactions": [],
            "confidence": "maintainer-reviewed", "extraction": "manual",
        }
        provenance.update(extra)
        return provenance

    def test_scan_record_admits_new_sample(self):
        sample = self._sample(self._base_provenance(
            scan={"rule_version": "sanitize-v1", "hits": 0}))
        self.assertEqual(sanitize_record_errors(sample), [])

    def test_redactions_admit_new_sample(self):
        sample = self._sample(self._base_provenance(redactions=["客户内网地址"]))
        self.assertEqual(sanitize_record_errors(sample), [])

    def test_neither_record_nor_redactions_is_rejected(self):
        sample = self._sample(self._base_provenance())
        errors = sanitize_record_errors(sample)
        self.assertEqual(len(errors), 1)
        self.assertIn("脱敏记录", errors[0])

    def test_public_source_is_not_judged(self):
        sample = Sample(
            id="S-2", status="candidate", object_type="diagnosis", origin="field",
            purpose="evaluation", source="https://example.com/issues/1",
            expected={"resolution": "r"},
            provenance=self._base_provenance(),
        )
        self.assertEqual(sanitize_record_errors(sample), [])

    def test_tracked_core_samples_are_exempt(self):
        """存量核心集样本（``eval/samples/``）不因缺记录被判不合格。"""
        store = SampleStore(root=ROOT)
        files = sorted((ROOT / "eval" / "samples").glob("*.yaml"))
        self.assertTrue(files)
        for path in files:
            sample = Sample.from_dict(yaml.safe_load(path.read_text(encoding="utf-8")))
            with self.subTest(sample=sample.id):
                self.assertEqual(store.check_sanitize_record(sample), [])


class ScanCliTest(unittest.TestCase):
    """入口行为：命中时退出码 1，``--no-fail-on-hit`` 时退出码 0，输出只有位置。"""

    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True, text=True, encoding="utf-8",
        )

    def test_hit_exits_one_and_prints_category_and_location(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "scene.yaml"
            path.write_text("server 10.1.2.3\n", encoding="utf-8")
            result = self._run("--paths", str(Path(td)))
            self.assertEqual(result.returncode, 1)
            self.assertIn("private_ipv4", result.stdout)
            self.assertIn("scene.yaml:1", result.stdout)
            self.assertNotIn("10.1.2.3", result.stdout)

    def test_no_fail_on_hit_exits_zero(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "scene.yaml"
            path.write_text("server 10.1.2.3\n", encoding="utf-8")
            result = self._run("--paths", str(Path(td)), "--no-fail-on-hit")
            self.assertEqual(result.returncode, 0)
            self.assertIn("private_ipv4", result.stdout)

    def test_clean_directory_exits_zero(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "scene.yaml"
            path.write_text("nothing sensitive here\n", encoding="utf-8")
            result = self._run("--paths", str(Path(td)))
            self.assertEqual(result.returncode, 0)
            self.assertIn("无命中", result.stdout)

    def test_json_output_is_machine_readable(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "scene.yaml"
            path.write_text("server 10.1.2.3\n", encoding="utf-8")
            result = self._run("--paths", str(Path(td)), "--json")
            payload = json.loads(result.stdout)
            self.assertEqual(payload["rule_version"], sp.SCAN_RULE_VERSION)
            self.assertEqual(payload["hits"], 1)
            self.assertEqual(payload["locations"][0]["line"], 1)


class DefaultScanScopeTest(unittest.TestCase):
    """默认扫描面：三个历史 eval 目录也在默认范围内，仓库根默认扫描零命中。

    ``eval/issue-replay``（回放日志与拉起命令行）、``eval/golden``（夹具输入）、
    ``eval/ask``（提示词样例）与前三面一样整段放「给模型的输入文本」——
    默认面少一处，历史遗留的现场值就多一处免检通道。
    """

    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True, text=True, encoding="utf-8", cwd=ROOT,
        )

    def test_default_paths_cover_historical_eval_dirs(self):
        # 断言拼出 ``root / 路径`` 后存在：路径字面量写错时默认扫描会静默少扫一面。
        for path in ("knowledge", "postmortems", "eval/samples",
                     "eval/issue-replay", "eval/golden", "eval/ask"):
            with self.subTest(path=path):
                self.assertIn(path, sanitize_scan.DEFAULT_PATHS)
                self.assertTrue((ROOT / path).is_dir())

    def test_default_scan_at_repo_root_reports_zero_hits(self):
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("无命中", result.stdout)


if __name__ == "__main__":
    unittest.main()
