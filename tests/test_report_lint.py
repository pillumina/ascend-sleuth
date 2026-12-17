"""report_lint 的节规则：可选节可以不写，写了不能是空壳；旧节名仍可识别。"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import report_lint  # noqa: E402

REQUIRED_ONLY = """# 测试报告

## 0 基本信息

最后更新：2026-01-01。诊断日期：2026-01-01。环境与状态写在这里，够长就行。

## 1 TL;DR

当前判断与下一步。写满三十个字符以上的摘要正文就好，这里再补几个字凑够门槛。

## 2 背景与现场材料

背景与现场材料写在这里，说明现象、材料与还缺什么。写满六十个字以上，方便通过内容长度门槛的检查，内容本身不作质量判断。再多写一点凑字数。

## 3 证据链

```bash
echo ok
```

证据链写在这里，列出证据与推断。写满一百二十个字以上，方便通过内容长度门槛的检查，内容本身不作质量判断。这里继续补充几句，把这一节的字数补足到门槛以上，避免因为内容过短被自检拦下。再多写一点凑字数。再多写一点凑字数。再多写一点凑字数。再多写一点凑字数。再多写一点凑字数。

## 6 修复方案

修复方案写在这里，包含前提核验、动作与验证。写满八十个字以上，方便通过内容长度门槛的检查，内容本身不作质量判断。再多写一点凑字数。再多写一点凑字数。再多写一点凑字数。

## 7 当前状态与下一步

当前状态与下一步写在这里，写明等待什么回报、谁去查什么。写满四十个字以上，方便通过内容长度门槛的检查，这里再多写一点凑字数。

## 10 修订记录

- 2026-01-01 初稿
"""


class ReportLintSectionsTest(unittest.TestCase):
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

    def test_old_section_names_still_accepted(self):
        old = REQUIRED_ONLY.replace("## 0 基本信息", "## 0 元信息").replace("## 3 证据链", "## 3 依据链")
        result = self.run_lint(old)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_old_optional_section_alias_still_accepted(self):
        self.assertIsNotNone(report_lint.find_section({"8 沉淀建议": "old"}, "后续整理建议"))

    def test_tldr_over_600_chars_passes_when_lines_within_limit(self):
        sentence = "这一行写当前判断与关键证据，下一步与未验证边界写清楚，机制和细节移到后面的小节。"
        tldr = "\n".join(f"第 {i} 行：{sentence * 3}" for i in range(1, 7))[:650]
        self.assertEqual(len(tldr), 650)
        self.assertEqual(len([ln for ln in tldr.splitlines() if ln.strip()]), 6)
        report = REQUIRED_ONLY.replace(
            "当前判断与下一步。写满三十个字符以上的摘要正文就好，这里再补几个字凑够门槛。", tldr)
        result = self.run_lint(report)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_tldr_with_seven_nonempty_lines_is_still_reported(self):
        tldr = "\n".join(f"第 {i} 行：结论" for i in range(1, 8))
        report = REQUIRED_ONLY.replace(
            "当前判断与下一步。写满三十个字符以上的摘要正文就好，这里再补几个字凑够门槛。", tldr)
        result = self.run_lint(report)
        self.assertEqual(result.returncode, 1)
        self.assertIn("TL;DR 有 7 行非空内容", result.stdout)

    def test_flowchart_without_required_classes_is_reported(self):
        block = "```mermaid\nflowchart TD\n  A[\"问题\"] --> B[\"结论\"]\n```\n图注：因果顺序。\n"
        result = self.run_lint(REQUIRED_ONLY + "\n## 5 机制图\n\n" + block)
        self.assertEqual(result.returncode, 1)
        self.assertIn("缺少 classDef 与 class 语义配色", result.stdout)

    def test_flowchart_without_caption_is_reported(self):
        block = (
            "```mermaid\nflowchart TD\n  A[\"问题\"] --> B[\"结论\"]\n"
            "  classDef prob fill:#FEE2E2,stroke:#DC2626,color:#7F1D1D\n  class A prob\n```\n"
        )
        result = self.run_lint(REQUIRED_ONLY + "\n## 5 机制图\n\n" + block)
        self.assertEqual(result.returncode, 1)
        self.assertIn("图注", result.stdout)

    def test_flowchart_with_classes_and_caption_passes(self):
        block = (
            "```mermaid\nflowchart TD\n  A[\"问题\"] --> B[\"结论\"]\n"
            "  classDef prob fill:#FEE2E2,stroke:#DC2626,color:#7F1D1D\n  class A prob\n```\n"
            "图注：因果顺序。\n"
        )
        result = self.run_lint(REQUIRED_ONLY + "\n## 5 机制图\n\n" + block)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_sequence_diagram_passes_with_caption_and_without_classes(self):
        block = "```mermaid\nsequenceDiagram\n  A->>B: 调用\n```\n图注：先后顺序。\n"
        result = self.run_lint(REQUIRED_ONLY + "\n## 5 机制图\n\n" + block)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_evidence_chain_without_command_or_no_logs_is_reported(self):
        report = REQUIRED_ONLY.replace("```bash\necho ok\n```\n\n", "")
        result = self.run_lint(report)
        self.assertEqual(result.returncode, 1)
        self.assertIn("证据链缺少可复制的", result.stdout)

    def test_evidence_chain_with_no_logs_note_passes(self):
        report = REQUIRED_ONLY.replace("```bash\necho ok\n```\n\n", "本轮无日志材料（构造样例）。\n\n")
        result = self.run_lint(report)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_long_table_and_appendix_still_pass(self):
        table = "| 项 | 值 |\n|---|---|\n" + "\n".join(f"| 项 {i} | 值 {i} |" for i in range(26))
        appendix = "补充说明。" * 800
        self.assertGreater(len(appendix), 3500)
        report = REQUIRED_ONLY + "\n" + table + "\n\n## 9 附录\n\n" + appendix + "\n"
        result = self.run_lint(report)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
