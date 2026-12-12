"""回填指令检查器的边界：能报假路径 / 假小节，不把 URL、普通「」与注释当指针。"""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_instruction_prompts as cip  # noqa: E402


class InstructionPromptsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "skills" / "diagnose").mkdir(parents=True)
        (self.root / "skills" / "diagnose" / "SKILL.md").write_text(
            "# Diagnose\n\n## 只查上游（不续接）\n\n正文\n", encoding="utf-8")
        (self.root / "triage-tree.d").mkdir()
        (self.root / "triage-tree.d" / "00-protocol.md").write_text("x\n", encoding="utf-8")
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "real.py").write_text("print(1)\n", encoding="utf-8")
        (self.root / "dsh-plugins" / "pkg").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, body: str) -> tuple[int, str]:
        (self.root / "dsh-plugins" / "pkg" / "prompt.js").write_text(body, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cip.main(["--root", str(self.root)])
        return code, out.getvalue()

    def test_valid_pointer_passes(self):
        code, out = self.check(
            "const a = '按 skills/diagnose/SKILL.md 的「只查上游」一节'\n"
            "const b = '见 triage-tree.d/00-protocol.md'\n"
            "const c = '用 /diagnose 处理'\n"
            "const d = 'python3 scripts/real.py'\n")
        self.assertEqual(code, 0, out)

    def test_missing_section_reported(self):
        code, out = self.check("const a = '按 skills/diagnose/SKILL.md 的「不存在的节」一节'\n")
        self.assertEqual(code, 1)
        self.assertIn("找不到「不存在的节」", out)

    def test_missing_doc_reported(self):
        code, out = self.check("const a = '见 skills/diagnose/nope.md'\n")
        self.assertEqual(code, 1)
        self.assertIn("不存在的文档路径", out)

    def test_url_and_plain_quotes_not_treated_as_pointers(self):
        code, out = self.check(
            "const a = 'https://x.test/skills/diagnose/SKILL.md'\n"
            "const b = '见 /home/user 的「说明」'\n"
            "const c = '看 /demo 时看「推测」'\n")
        self.assertEqual(code, 0, out)

    def test_comment_lines_ignored(self):
        code, out = self.check("// 旧前缀 /skill:diagnose 已废弃\nconst a = 'ok'\n")
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
