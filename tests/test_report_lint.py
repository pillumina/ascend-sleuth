"""report_lint 的可选节规则：没内容的节可以不写，写了就不能是空壳。"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

REQUIRED_ONLY = """# 测试报告

## 0 元信息

最后更新：2026-01-01。诊断日期：2026-01-01。环境与状态写在这里，够长就行。

## 1 TL;DR

当前判断与下一步。写满三十个字符以上的摘要正文就好，这里再补几个字凑够门槛。

## 2 背景与现场材料

背景与现场材料写在这里，说明现象、材料与还缺什么。写满六十个字以上，方便通过内容长度门槛的检查，内容本身不作质量判断。再多写一点凑字数。

## 3 依据链

依据链写在这里，列出证据与推断。写满一百二十个字以上，方便通过内容长度门槛的检查，内容本身不作质量判断。这里继续补充几句，把这一节的字数补足到门槛以上，避免因为内容过短被自检拦下。再多写一点凑字数。再多写一点凑字数。再多写一点凑字数。再多写一点凑字数。再多写一点凑字数。

## 6 修复方案

修复方案写在这里，包含前提核验、动作与验证。写满八十个字以上，方便通过内容长度门槛的检查，内容本身不作质量判断。再多写一点凑字数。再多写一点凑字数。再多写一点凑字数。

## 7 当前状态与下一步

当前状态与下一步写在这里，写明等待什么回报、谁去查什么。写满四十个字以上，方便通过内容长度门槛的检查，这里再多写一点凑字数。

## 10 修订记录

- 2026-01-01 初稿
"""


class ReportLintOptionalSectionsTest(unittest.TestCase):
    def run_lint(self, text: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "sample.report.md"
            report.write_text(text, encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "report_lint.py"), str(report), "--quiet"],
                capture_output=True, text=True, encoding="utf-8",
            )

    def test_report_without_optional_sections_passes(self):
        result = self.run_lint(REQUIRED_ONLY)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_short_optional_section_is_reported(self):
        result = self.run_lint(REQUIRED_ONLY + "\n## 4 源码分析\n\n太短\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("可选小节", result.stdout)


if __name__ == "__main__":
    unittest.main()
