# -*- coding: utf-8 -*-
"""install.py 的判定：更新怎么判、三步退出码怎么归一、下一步说了什么。

只测纯函数。install.py 的其余部分是子进程编排（git / enable / doctor），
那三步各自有自己的检查与测试，这里不重跑它们。
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import install  # noqa: E402


class DecideUpdateTest(unittest.TestCase):
    def test_no_update_wins_over_everything(self):
        self.assertEqual(install.UPDATE_SKIP, install.decide_update(True, True, True, True))

    def test_not_a_git_checkout(self):
        self.assertEqual(install.UPDATE_NOT_GIT, install.decide_update(False, False, False, False))

    def test_dirty_worktree_blocks_pull(self):
        self.assertEqual(install.UPDATE_DIRTY, install.decide_update(False, True, True, True))

    def test_no_upstream_blocks_pull(self):
        self.assertEqual(install.UPDATE_NO_UPSTREAM, install.decide_update(False, True, False, False))

    def test_clean_checkout_with_upstream_pulls(self):
        self.assertEqual(install.UPDATE_PULL, install.decide_update(False, True, False, True))


class SummarizeTest(unittest.TestCase):
    def test_all_green_is_success_without_findings(self):
        code, findings = install.summarize(0, 0, 0, False)
        self.assertEqual(0, code)
        self.assertEqual([], findings)

    def test_doctor_blocked_is_a_finding(self):
        code, findings = install.summarize(0, 0, 2, False)
        self.assertEqual(1, code)
        self.assertEqual(1, len(findings))

    def test_doctor_skipped_is_not_a_finding(self):
        code, findings = install.summarize(0, 0, None, False)
        self.assertEqual(0, code)
        self.assertEqual([], findings)

    def test_doctor_not_in_checkout_is_a_finding(self):
        code, findings = install.summarize(0, 0, 3, False)
        self.assertEqual(1, code)
        self.assertEqual(1, len(findings))

    def test_unknown_doctor_code_is_a_finding(self):
        code, findings = install.summarize(0, 0, 7, False)
        self.assertEqual(1, code)
        self.assertEqual(1, len(findings))

    def test_failed_update_is_a_finding_even_when_the_rest_is_green(self):
        code, findings = install.summarize(0, 0, 0, True)
        self.assertEqual(1, code)
        self.assertEqual(1, len(findings))

    def test_enable_and_check_failures_are_separate_findings(self):
        code, findings = install.summarize(1, 1, 0, False)
        self.assertEqual(1, code)
        self.assertEqual(2, len(findings))


class HeadlineTest(unittest.TestCase):
    def test_findings_take_precedence(self):
        self.assertIn("1 项", install.headline(0, ["x"]))

    def test_skipped_doctor_is_not_reported_as_clean(self):
        line = install.headline(None, [])
        self.assertIn("--no-doctor", line)

    def test_clean_run_with_doctor(self):
        line = install.headline(0, [])
        self.assertIn("体检无阻断项", line)


class ParseLinkedAgentsTest(unittest.TestCase):
    def test_reads_ok_lines_in_order_and_ignores_skipped(self):
        text = (
            "[DeepSeek Harness] ✅ 正常：/x/.dsh/skills -> ../skills（symlink）\n"
            "[Claude Code] ✅ 正常：/x/.claude/skills -> ../skills（symlink）\n"
            "[跳过] Cursor：~/.cursor 不存在、PATH 上没有 cursor\n"
        )
        self.assertEqual(
            ["DeepSeek Harness", "Claude Code"], install.parse_linked_agents(text),
        )

    def test_no_ok_lines_gives_empty_list(self):
        self.assertEqual([], install.parse_linked_agents("[跳过] Cursor：没有装\n"))

    def test_same_agent_is_not_listed_twice(self):
        text = "[Codex] ✅ 正常：a\n[Codex] ✅ 正常：b\n"
        self.assertEqual(["Codex"], install.parse_linked_agents(text))


class NextStepsTest(unittest.TestCase):
    def test_says_where_to_open_the_agent_and_how_to_diagnose(self):
        repo = Path("somewhere") / "ascend-sleuth"
        steps = install.next_steps(repo, [])
        joined = "\n".join(steps)
        self.assertIn(str(repo), joined)
        self.assertIn("/diagnose", joined)
        self.assertIn("不是全局安装", joined)

    def test_gives_one_open_hint_per_linked_agent(self):
        steps = install.next_steps(Path("x"), ["Claude Code", "DeepSeek Harness"])
        joined = "\n".join(steps)
        self.assertIn("Claude Code", joined)
        self.assertIn("claude", joined)
        self.assertIn("DSH", joined)

    def test_unknown_agent_label_gets_no_hint(self):
        steps = install.next_steps(Path("x"), ["Not An Agent"])
        self.assertFalse(any("Not An Agent" in line for line in steps))


class ShellEntryTest(unittest.TestCase):
    """install.sh 的参数与拒绝分支：这些行为没有别的门在钉，只能由用例钉。"""

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def _run(self, *args):
        return subprocess.run(
            ["sh", str(ROOT / "install.sh"), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def test_help_exits_zero(self):
        proc = self._run("--help")
        self.assertEqual(0, proc.returncode)
        self.assertIn("--dir", proc.stdout)

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def test_unknown_argument_is_usage_error(self):
        proc = self._run("--bogus")
        self.assertEqual(2, proc.returncode)
        self.assertIn("不认识的参数", proc.stderr)

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def test_missing_value_is_usage_error(self):
        for flag in ("--dir", "--repo", "--ref"):
            with self.subTest(flag=flag):
                proc = self._run(flag)
                self.assertEqual(2, proc.returncode)
                self.assertIn("缺少取值", proc.stderr)

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def test_empty_value_is_usage_error(self):
        for flag in ("--dir", "--repo", "--ref"):
            with self.subTest(flag=flag):
                proc = self._run(flag, "")
                self.assertEqual(2, proc.returncode)
                self.assertIn("缺少取值", proc.stderr)

    @unittest.skipUnless(os.name == "posix" and shutil.which("git") is not None,
                         "需要 sh 与 git")
    def test_existing_non_checkout_dir_is_left_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            keep = Path(tmp) / "keepme"
            keep.write_text("mine", encoding="utf-8")
            proc = self._run("--dir", tmp)
            self.assertEqual(2, proc.returncode)
            self.assertIn("未改动", proc.stderr)
            self.assertEqual("mine", keep.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
