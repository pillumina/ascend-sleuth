# -*- coding: utf-8 -*-
"""scripts/check_docs_paths.py 的单测：死链、仓库路径存在性与数量对账。

覆盖三类检查的正反例，外加增量模式与用法错误：

  · 相对链接：目标不存在报死链；存在、外部链接、纯锚点不报
  · 反引号仓库路径：真不存在 / 唯一可补（缺前缀、缺后缀、缺中间目录）/ 占位符跳过
  · 数量对账：「N 个已知缺口」与紧随其后的编号列表条目数一致与否
  · --base 增量只扫改动的文件；显式路径不存在退出码 2；命中时退出码仍是 0（只报告）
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

import check_docs_paths as cdp  # noqa: E402
from _stdio import write_text_lf  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True,
                   text=True, encoding="utf-8", errors="replace")


def _run_main(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cdp.main(argv)
    return code, out.getvalue(), err.getvalue()


class _Repo:
    """一个临时「仓库」：建文件、跑检查。"""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name)

    def cleanup(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_lf(path, text)
        return path

    def findings(self, rel: str) -> list:
        path = self.path / rel
        known = cdp.tracked_files(self.path) + cdp.tracked_dirs(cdp.tracked_files(self.path))
        return cdp.scan_files([path], self.path, known, set())


class LinkCheckTest(unittest.TestCase):
    """相对链接死链。"""

    def setUp(self) -> None:
        self.repo = _Repo()
        self.addCleanup(self.repo.cleanup)

    def test_dead_relative_link_is_reported(self):
        self.repo.write("docs/a.md", "看 [结论](result.md)。\n")
        hits = self.repo.findings("docs/a.md")
        self.assertEqual([h.category for h in hits], ["dead-link"])
        self.assertIn("result.md", hits[0].message)

    def test_existing_relative_link_is_not_reported(self):
        self.repo.write("docs/a.md", "看 [结论](result.md)。\n")
        self.repo.write("docs/result.md", "结论在这里。\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])

    def test_external_and_anchor_links_are_skipped(self):
        self.repo.write("docs/a.md", "[站外](https://example.com/x) [本页](#小节)\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])

    def test_link_inside_inline_code_is_skipped(self):
        self.repo.write("docs/a.md", "写法示例 `[x](result.md)` 不是链接。\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])

    def test_placeholder_link_target_is_skipped(self):
        self.repo.write("docs/a.md", "[模板](...)\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])

    def test_link_inside_code_fence_is_skipped(self):
        self.repo.write("docs/a.md", "```\n[结论](result.md)\n```\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])


class BacktickPathTest(unittest.TestCase):
    """反引号里的仓库路径。"""

    def setUp(self) -> None:
        self.repo = _Repo()
        self.addCleanup(self.repo.cleanup)

    def test_missing_path_is_reported(self):
        self.repo.write("docs/a.md", "跑 `scripts/nope.py` 看结果。\n")
        hits = self.repo.findings("docs/a.md")
        self.assertEqual([h.category for h in hits], ["path-missing"])

    def test_existing_path_is_not_reported(self):
        self.repo.write("docs/a.md", "跑 `scripts/ok.py` 看结果。\n")
        self.repo.write("scripts/ok.py", "print('ok')\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])

    def test_missing_suffix_with_unique_candidate_is_fixable(self):
        self.repo.write("docs/a.md", "见 `docs/adr/0008`。\n")
        self.repo.write("docs/adr/0008-prior-knowledge-framework.md", "# 记录\n")
        hits = self.repo.findings("docs/a.md")
        self.assertEqual([h.category for h in hits], ["path-fixable"])
        self.assertIn("docs/adr/0008-prior-knowledge-framework.md", hits[0].message)

    def test_missing_prefix_with_unique_candidate_is_fixable(self):
        self.repo.write("docs/a.md", "见 `metrics/entries.py`。\n")
        self.repo.write("scripts/metrics/entries.py", "# 代码\n")
        hits = self.repo.findings("docs/a.md")
        self.assertEqual([h.category for h in hits], ["path-fixable"])
        self.assertIn("scripts/metrics/entries.py", hits[0].message)

    def test_placeholder_path_is_skipped(self):
        self.repo.write("docs/a.md", "见 `docs/adr/<编号>` 与 `postmortems/YYYY-QN/`。\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])

    def test_non_repo_path_is_not_checked(self):
        self.repo.write("docs/a.md", "见 `a/b` 与 `http://x/y`。\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])

    def test_doc_relative_reference_is_not_reported(self):
        """skill 正文里的 `references/x.md` 指自己的子目录，不是仓根。"""
        self.repo.write("skills/s/SKILL.md", "见 `references/x.md`。\n")
        self.repo.write("skills/s/references/x.md", "# 支撑文件\n")
        self.assertEqual(self.repo.findings("skills/s/SKILL.md"), [])


class CountClaimTest(unittest.TestCase):
    """「N 个已知缺口」与编号列表条目数对账。"""

    def setUp(self) -> None:
        self.repo = _Repo()
        self.addCleanup(self.repo.cleanup)

    def test_mismatch_is_reported(self):
        text = "**七个**已知缺口，按危害排序：\n\n1. 甲\n2. 乙\n3. 丙\n4. 丁\n5. 戊\n6. 己\n"
        self.repo.write("docs/a.md", text)
        hits = self.repo.findings("docs/a.md")
        self.assertEqual([h.category for h in hits], ["count-mismatch"])
        self.assertIn("6", hits[0].message)

    def test_match_is_not_reported(self):
        text = "**六个**已知缺口，按危害排序：\n\n1. 甲\n2. 乙\n3. 丙\n4. 丁\n5. 戊\n6. 己\n"
        self.repo.write("docs/a.md", text)
        self.assertEqual(self.repo.findings("docs/a.md"), [])

    def test_arabic_number_is_parsed(self):
        text = "3 个已知缺口：\n\n1. 甲\n2. 乙\n"
        self.repo.write("docs/a.md", text)
        self.assertEqual([h.category for h in self.repo.findings("docs/a.md")], ["count-mismatch"])

    def test_number_without_measure_word_is_not_a_claim(self):
        """「R8 缺口候选」里的 8 是编号，不是数量声明。"""
        self.repo.write("docs/a.md", "R8 缺口候选、R9 样本候选：\n\n1. 甲\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])

    def test_claim_without_following_list_is_not_reported(self):
        self.repo.write("docs/a.md", "7 个已知缺口分散在多处，本文不逐条列。\n")
        self.assertEqual(self.repo.findings("docs/a.md"), [])


class CliTest(unittest.TestCase):
    """命令行行为：退出码、增量模式、显式路径。"""

    def setUp(self) -> None:
        self.repo = _Repo()
        self.addCleanup(self.repo.cleanup)
        _git(self.repo.path, "init")
        self.repo.write("docs/a.md", "看 [结论](missing.md)。\n")
        self.repo.write("docs/b.md", "没有命中。\n")
        _git(self.repo.path, "add", "docs/a.md", "docs/b.md")
        _git(self.repo.path, "-c", "user.email=t@example.com", "-c", "user.name=t",
             "commit", "-m", "init")

    def test_findings_do_not_change_exit_code(self):
        code, out, _err = _run_main(["--root", str(self.repo.path)])
        self.assertEqual(code, 0)
        self.assertIn("dead-link", out)

    def test_base_mode_scans_only_changed_files(self):
        self.repo.write("docs/b.md", "看 [结论](missing.md)。\n")
        code, out, _err = _run_main(["--root", str(self.repo.path), "--base", "HEAD"])
        self.assertEqual(code, 0)
        self.assertIn("docs/b.md", out)
        self.assertNotIn("docs/a.md", out)

    def test_ignored_path_is_runtime_not_defect(self):
        """落在 .gitignore 里的路径是运行时件，单列一类，不算缺陷。"""
        self.repo.write(".gitignore", "metrics/runtime/\n")
        self.repo.write("docs/a.md", "跑 `metrics/runtime/x.yaml` 看结果。\n")
        _git(self.repo.path, "add", ".gitignore", "docs/a.md")
        _git(self.repo.path, "-c", "user.email=t@example.com", "-c", "user.name=t",
             "commit", "-m", "add ignore")
        code, out, _err = _run_main(["--root", str(self.repo.path)])
        self.assertEqual(code, 0)
        self.assertIn("runtime-path", out)
        self.assertNotIn("path-missing", out)

    def test_unknown_base_is_a_usage_error(self):
        code, _out, err = _run_main(["--root", str(self.repo.path), "--base", "no/such/ref"])
        self.assertEqual(code, 2)
        self.assertTrue(err.strip())

    def test_explicit_missing_path_is_a_usage_error(self):
        code, _out, err = _run_main(["--root", str(self.repo.path), "no/such/file.md"])
        self.assertEqual(code, 2)
        self.assertTrue(err.strip())


class PayloadTest(unittest.TestCase):
    """喂给 git check-ignore 的字节串只用 LF——CRLF 会让忽略规则匹配不上。"""

    def test_payload_has_no_carriage_return(self):
        payload = cdp.check_ignore_payload(["metrics/runtime/x.yaml", "docs/a.md"])
        self.assertNotIn(b"\r", payload)
        self.assertEqual(payload.split(b"\n")[:2],
                         [b"metrics/runtime/x.yaml", b"docs/a.md"])


class ScanFaceTest(unittest.TestCase):
    """扫描面：与 check_writing_norms 的 iter_targets 一致，不另造一套。"""

    def test_face_is_reused_from_writing_norms(self):
        import check_writing_norms as cwn

        with _InDir(ROOT):
            expected = [p.as_posix() for p in cwn.iter_targets([])]
        with _InDir(ROOT):
            actual = [p.relative_to(ROOT).as_posix() for p in cdp.iter_doc_paths(ROOT, [])]
        self.assertEqual(sorted(actual), sorted(expected))

    def test_explicit_paths_replace_the_face(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.md"
            write_text_lf(path, "正文。\n")
            self.assertEqual(cdp.iter_doc_paths(ROOT, [str(path)]), [Path(str(path))])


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


if __name__ == "__main__":
    unittest.main()
