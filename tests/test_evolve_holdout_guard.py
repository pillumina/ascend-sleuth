"""封存隔离检查：全领域前缀编号与来源指纹都要认。

封存集里不只有 vllm-ascend 的 GitHub 号——训练域（``MSLLM-`` / ``VERL-``）、
通用域（``COMMON-``）、硬件域（``hw-``）的编号与内部故障的来源指纹同样要判重。
"""

import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.holdout_guard import is_holdout_source, issue_numbers  # noqa: E402


def _root_with_fixtures(tmp: str, fixtures: list[str]) -> Path:
    root = Path(tmp)
    (root / "eval").mkdir()
    (root / "eval" / "holdout.yaml").write_text(
        yaml.safe_dump({"entries": [{"fixture": f} for f in fixtures]}), encoding="utf-8")
    return root


class HoldoutGuardTest(unittest.TestCase):
    def test_domain_prefixed_fixtures_are_extracted(self):
        with tempfile.TemporaryDirectory() as td:
            root = _root_with_fixtures(td, ["MSLLM-1234.fixture.yaml", "hw-link-cqe.fixture.yaml"])
            numbers = issue_numbers(root)
            self.assertIn("1234", numbers)
            self.assertIn("link-cqe", numbers)
            self.assertTrue(is_holdout_source("MSLLM-1234", numbers))
            self.assertTrue(is_holdout_source("hw-link-cqe", numbers))
            self.assertFalse(is_holdout_source("MSLLM-9999", numbers))

    def test_origin_key_fixture_is_extracted(self):
        with tempfile.TemporaryDirectory() as td:
            root = _root_with_fixtures(td, ["internal:inc-20270101-deadbeef.fixture.yaml"])
            numbers = issue_numbers(root)
            self.assertIn("internal:inc-20270101-deadbeef", numbers)
            self.assertTrue(is_holdout_source("internal:inc-20270101-deadbeef", numbers))
            self.assertFalse(is_holdout_source("internal:inc-20270101-00000000", numbers))

    def test_github_prefixed_fixture_is_extracted(self):
        with tempfile.TemporaryDirectory() as td:
            root = _root_with_fixtures(td, ["github:owner/repo#11459.fixture.yaml"])
            numbers = issue_numbers(root)
            self.assertIn("github:owner/repo#11459", numbers)
            self.assertTrue(is_holdout_source("github:owner/repo#11459", numbers))

    def test_github_issue_number_still_recognised(self):
        with tempfile.TemporaryDirectory() as td:
            root = _root_with_fixtures(td, ["VLLM-ASC-13329.fixture.yaml"])
            numbers = issue_numbers(root)
            self.assertIn("13329", numbers)
            self.assertTrue(is_holdout_source("https://github.com/vllm-project/vllm-ascend/issues/13329", numbers))
            self.assertFalse(is_holdout_source("https://github.com/vllm-project/vllm-ascend/issues/99999", numbers))


if __name__ == "__main__":
    unittest.main()
