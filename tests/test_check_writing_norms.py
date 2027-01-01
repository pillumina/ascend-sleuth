# -*- coding: utf-8 -*-
"""scripts/check_writing_norms.py 的单测：扫描面、禁用词规则与增量模式。

覆盖设计稿 PR 2 要求的五项：
  · 「收题面」放行（子串误报回归）
  · eval/bench/*/cases/**/prompt.md 跳过（封存数据面不改）
  · 全角弯引号与术语表禁用词命中
  · --base 增量筛选
  · 可选文件缺失不崩溃
"""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_writing_norms as cwn  # noqa: E402
from _stdio import write_text_lf  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True,
                   text=True, encoding="utf-8", errors="replace")


def _rules_of(hits) -> list[str]:
    return [rid for rid, _lineno, _desc, _frag in hits]


def _run_main(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cwn.main(argv)
    return code, out.getvalue(), err.getvalue()


class _InDir:
    """在指定目录里跑用例，退出时回到原处。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._old = os.getcwd()

    def __enter__(self) -> Path:
        os.chdir(self.path)
        return self.path

    def __exit__(self, *_exc) -> None:
        os.chdir(self._old)


class TerminologyRuleTest(unittest.TestCase):
    """规则 44：术语表 §3.1 禁用词。"""

    def _hits(self, text: str) -> list:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.md"
            write_text_lf(path, text)
            with _InDir(tmp):
                return cwn.check_file(Path("sample.md"))

    def test_banned_word_is_reported(self):
        hits = self._hits("这一轮的结论写进夹具说明。\n")
        self.assertIn("44", _rules_of(hits))
        self.assertTrue(any("夹具" in frag for _r, _l, _d, frag in hits))

    def test_shouti_mian_is_not_a_banned_word(self):
        """「收题面」是「接收题目原文」，不是 §3.1 的「收题（收尾）」。"""
        hits = self._hits("从标准输入收题面原文。\n")
        self.assertNotIn("44", _rules_of(hits))

    def test_jieshou_timu_is_not_a_banned_word(self):
        """「接收题目」里的「收题」也是复合词的一部分。"""
        hits = self._hits("程序负责接收题目原文。\n")
        self.assertNotIn("44", _rules_of(hits))

    def test_shouti_alone_is_reported(self):
        hits = self._hits("这一轮工作收题了。\n")
        self.assertIn("44", _rules_of(hits))

    def test_multi_arm_bandit_is_kept(self):
        """「多臂 bandit」是业界固定搭配，terminology §4 允许原样保留。"""
        hits = self._hits("这是多臂 bandit 的原始引用。\n")
        self.assertNotIn("44", _rules_of(hits))

    def test_curly_quotes_are_reported(self):
        hits = self._hits("这里有一对全角弯引号“示例”。\n")
        self.assertIn("42", _rules_of(hits))

    def test_inline_code_and_fence_are_skipped(self):
        text = "行内代码里的禁词不算：`夹具`。\n\n```\n夹具\n```\n"
        hits = self._hits(text)
        self.assertNotIn("44", _rules_of(hits))


class ScanFaceTest(unittest.TestCase):
    """扫描面：存在性判断与显式排除。"""

    def test_optional_files_absent_do_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _InDir(Path(tmp)):
                targets = [p.as_posix() for p in cwn.iter_targets([])]
        self.assertNotIn("CONTRIBUTING.md", targets)
        self.assertNotIn("CODEOWNERS.example", targets)

    def test_optional_files_present_are_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_text_lf(root / "CONTRIBUTING.md", "贡献说明。\n")
            write_text_lf(root / "CODEOWNERS.example", "* @someone\n")
            with _InDir(root):
                targets = [p.as_posix() for p in cwn.iter_targets([])]
        self.assertIn("CONTRIBUTING.md", targets)
        self.assertIn("CODEOWNERS.example", targets)

    def test_pr_templates_are_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tdir = root / ".github" / "PULL_REQUEST_TEMPLATE"
            tdir.mkdir(parents=True)
            write_text_lf(tdir / "methodology.md", "模板正文。\n")
            with _InDir(root):
                targets = [p.as_posix() for p in cwn.iter_targets([])]
        self.assertIn(".github/PULL_REQUEST_TEMPLATE/methodology.md", targets)

    def test_sealed_case_prompts_are_excluded(self):
        self.assertTrue(cwn.is_excluded("eval/bench/pr-lookup-v1/cases/dev_t2_01/prompt.md"))
        self.assertTrue(cwn.is_excluded("eval/golden/case.fixture.yaml"))
        self.assertTrue(cwn.is_excluded("docs/adr/0016-eval-dimensions-and-arms.md"))
        self.assertTrue(cwn.is_excluded("postmortems/2026/some.md"))
        self.assertTrue(cwn.is_excluded("research/scratch.md"))
        self.assertFalse(cwn.is_excluded("eval/bench/pr-lookup-v1/README.md"))

    def test_real_repo_scan_face_has_no_sealed_cases(self):
        with _InDir(ROOT):
            targets = [p.as_posix() for p in cwn.iter_targets([])]
        offenders = [t for t in targets if "/cases/" in t or t.startswith("eval/golden/")]
        self.assertEqual(offenders, [])

    def test_explicit_missing_path_is_a_usage_error(self):
        code, _out, err = _run_main(["no/such/file.md"])
        self.assertEqual(code, 2)
        self.assertTrue(err.strip())


class BaseModeTest(unittest.TestCase):
    """--base 增量模式：只查相对基线改动的文件。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)
        _git(self.repo, "init")
        write_text_lf(self.repo / "a.md", "第一行。\n")
        write_text_lf(self.repo / "b.md", "第一行。\n")
        _git(self.repo, "add", "a.md", "b.md")
        _git(self.repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
             "commit", "-m", "init")

    def test_changed_files_lists_only_modified(self):
        write_text_lf(self.repo / "a.md", "第一行。\n第二行夹具。\n")
        with _InDir(self.repo):
            changed = cwn.changed_files("HEAD")
        self.assertIn("a.md", changed)
        self.assertNotIn("b.md", changed)

    def test_base_filters_reported_files(self):
        write_text_lf(self.repo / "a.md", "第一行。\n第二行夹具。\n")
        with _InDir(self.repo):
            code, out, _err = _run_main(["--base", "HEAD", "a.md", "b.md"])
        self.assertEqual(code, 0)
        self.assertIn("a.md", out)
        self.assertNotIn("b.md", out)

    def test_strict_returns_nonzero_on_changed_hit(self):
        write_text_lf(self.repo / "a.md", "第一行。\n第二行夹具。\n")
        with _InDir(self.repo):
            code, out, _err = _run_main(["--base", "HEAD", "--strict", "a.md", "b.md"])
        self.assertEqual(code, 1)
        self.assertIn("a.md", out)

    def test_unknown_base_is_a_usage_error(self):
        with _InDir(self.repo):
            code, _out, err = _run_main(["--base", "no/such/ref"])
        self.assertEqual(code, 2)
        self.assertTrue(err.strip())


if __name__ == "__main__":
    unittest.main()
