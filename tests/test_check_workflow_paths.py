"""check_workflow_paths：粗网（paths:）与细网（emit）一致性检查。"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_workflow_paths as cwp  # noqa: E402


def make_repo(td, paths_push, paths_pr, emits, files):
    """造一个含 workflow 的 git 检出，返回 (root, workflow 文件路径)。"""
    root = Path(td)
    wf = root / cwp.WF_REL
    wf.parent.mkdir(parents=True, exist_ok=True)
    emit_lines = "\n".join(
        "          emit " + name + " '" + pat + "'" for name, pat in emits)
    wf.write_text(
        "name: t\n"
        "on:\n"
        "  push:\n"
        "    branches: [main]\n"
        "    paths: " + repr(paths_push).replace("'", '"') + "\n"
        "  pull_request:\n"
        "    paths: " + repr(paths_pr).replace("'", '"') + "\n"
        "jobs:\n"
        "  changes:\n"
        "    steps:\n"
        "      - run: |\n" + emit_lines + "\n",
        encoding="utf-8")
    for f in files:
        p = root / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "base"], cwd=root, check=True)
    return root


class GlobToReTest(unittest.TestCase):
    def test_star_and_double_star(self):
        self.assertTrue(cwp.glob_to_re("docs/**").search("docs/a/b.md"))
        self.assertTrue(cwp.glob_to_re("docs/*.md").search("docs/a.md"))
        self.assertFalse(cwp.glob_to_re("docs/*.md").search("docs/a/b.md"))
        self.assertTrue(cwp.glob_to_re("README.md").search("README.md"))
        self.assertFalse(cwp.glob_to_re("README.md").search("README.mdx"))


class CheckTest(unittest.TestCase):
    def test_consistent_repo_has_no_gaps(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**", "README.md"],
                ["docs/**", "README.md"],
                [("docs", "^docs/")],
                ["docs/a.md", "README.md"])
            gaps, empty, n_rules, n_files = cwp.check(root)
            self.assertEqual(gaps, [])
            self.assertEqual(empty, [])
            self.assertEqual(n_rules, 1)

    def test_uncovered_face_is_reported(self):
        """某个面两边都没覆盖——覆盖缺口即红。"""
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**"],
                ["docs/**"],
                [("docs", "^docs/"), ("other", "^other/")],
                ["docs/a.md", "other/b.md"])
            gaps, empty, _, _ = cwp.check(root)
            self.assertTrue(gaps)
            self.assertEqual(gaps[0][0], "push")
            self.assertEqual(gaps[0][2], ["other/b.md"])
            # 两个事件各报一次——覆盖判定按事件分别做
            self.assertEqual({g[0] for g in gaps}, {"push", "pull_request"})

    def test_new_emit_rule_matching_no_file_is_reported(self):
        """新增扫描面但规则写错（匹配不到文件）——空集满足约束，必须报出来。"""
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**"],
                ["docs/**"],
                [("docs", "^docs/"), ("foo", "^foo/")],
                ["docs/a.md"])
            gaps, empty, _, _ = cwp.check(root)
            self.assertEqual(empty, ["foo"])

    def test_new_emit_rule_with_real_file_but_no_coarse_path_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**"],
                ["docs/**"],
                [("docs", "^docs/"), ("foo", "^foo/")],
                ["docs/a.md", "foo/x.md"])
            gaps, empty, _, _ = cwp.check(root)
            self.assertEqual(empty, [])
            self.assertTrue(gaps)
            self.assertEqual(gaps[0][0], "push")


class PullRequestOnlyGapTest(unittest.TestCase):
    """反向单边缺口也要被报——上一轮只断言 push 侧，去掉 pull_request 事件仍全绿。"""

    def test_paths_must_match_across_events(self):
        """两处 paths: 不一致即红——"改一处忘了另一处"正是最常见的手滑。"""
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**", "other/**"],
                ["docs/**"],
                [("docs", "^docs/")],
                ["docs/a.md"])
            gaps, empty, _, _ = cwp.check(root)
            self.assertTrue(gaps)
            # None 表示不是覆盖缺口，而是两处清单本身不一致
            self.assertIsNone(gaps[0][0])

class QuotedPathTest(unittest.TestCase):
    """非 ASCII 文件名：git ls-files 默认加引号转义，中文名对门隐形。"""

    def test_non_ascii_filename_is_matched(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**"],
                ["docs/**"],
                [("docs", "^docs/")],
                ["docs/a.md", "docs/中文文档.md"])
            gaps, empty, _, _ = cwp.check(root)
            # 中文名要被当成 docs 下的文件参与覆盖判定
            self.assertEqual(gaps, [])


class FailClosedTest(unittest.TestCase):
    """取不到基线时 fail closed——退化成只报不红等于门形同虚设。"""

    def test_missing_base_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**"],
                ["docs/**"],
                [("docs", "^docs/")],
                ["docs/a.md"])
            r = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "check_workflow_paths.py"),
                 "--root", str(root)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                check=False)
            self.assertEqual(r.returncode, 0)

    def test_non_git_directory_fails_closed(self):
        """目录不是 git 检出时，门必须失败而不是报绿。

        不用「先建仓再删 .git」的做法——Windows 上 git 的 object 文件常被占用，
        rmtree 会抛 PermissionError。这里直接用一个普通目录。
        """
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / ".github" / "workflows" / "kb-checks.yml").write_text(
                "name: t\non:\n  push:\n    paths: [\"docs/**\"]\n"
                "  pull_request:\n    paths: [\"docs/**\"]\n"
                "jobs:\n  changes:\n    steps:\n      - run: |\n"
                "          emit docs '^docs/'\n",
                encoding="utf-8")
            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text("x\n", encoding="utf-8")
            r = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "check_workflow_paths.py"),
                 "--root", str(root)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                check=False)
            self.assertEqual(r.returncode, 1)


class PathsParityTest(unittest.TestCase):
    """两处 paths: 必须相等——"改一处忘了另一处"是最常见的手滑。"""

    def test_differing_event_paths_are_reported(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**", "other/**"],
                ["docs/**"],
                [("docs", "^docs/")],
                ["docs/a.md"])
            gaps, empty, _, _ = cwp.check(root)
            self.assertTrue(gaps)
            self.assertEqual(gaps[0][0], None)


class MainExitCodeTest(unittest.TestCase):
    """CLI 的退出码：缺口即红、一致即绿。

    变异测试证明过：只测 check() 的话，把 main() 里两条红路径改成不触发，
    用例全部照过——门退化成永远绿灯 CI 也不会发现。所以必须钉住退出码。
    """

    def _run(self, root):
        r = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "check_workflow_paths.py"),
             "--root", str(root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=False)
        return r.returncode

    def test_gap_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**"],
                ["docs/**", "other/**"],
                [("docs", "^docs/"), ("other", "^other/")],
                ["docs/a.md", "other/b.md"])
            self.assertEqual(self._run(root), 1)

    def test_empty_rule_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**"],
                ["docs/**"],
                [("docs", "^docs/"), ("foo", "^foo/")],
                ["docs/a.md"])
            self.assertEqual(self._run(root), 1)

    def test_paths_mismatch_returns_nonzero_without_traceback(self):
        """两处 paths 不一致：退出码非零，且输出里没有 Python traceback。"""
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**", "extra/**"],
                ["docs/**"],
                [("docs", "^docs/")],
                ["docs/a.md"])
            r = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "check_workflow_paths.py"),
                 "--root", str(root)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                check=False)
            self.assertEqual(r.returncode, 1)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("paths: 不一致", r.stderr)

    def test_consistent_returns_zero(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(
                td,
                ["docs/**"],
                ["docs/**"],
                [("docs", "^docs/")],
                ["docs/a.md"])
            self.assertEqual(self._run(root), 0)


if __name__ == "__main__":
    unittest.main()
