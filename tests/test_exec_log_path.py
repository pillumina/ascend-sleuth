"""exec_log_path 的路径解析：主检出与 traces 必须是绝对路径。

回归：git 2.28 不认识 --path-format，会把它原样打进 stdout（多一行）；旧实现取首行当路径，
父目录退化成 "."，resolve_traces 便返回相对的 "traces"。面板带这个相对 tracesDir 读时间线，
被 Host 拒为「traces 目录必须是绝对路径」。
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import exec_log_path  # noqa: E402


class LockTest(unittest.TestCase):
    def test_windows_denial_preserves_reason_until_next_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".transition-write"
            with mock.patch.dict(sys.modules, {"fcntl": None, "msvcrt": mock.Mock()}), \
                    mock.patch.object(exec_log_path.time, "monotonic", side_effect=[0, 1, 12]), \
                    mock.patch.object(exec_log_path, "open", create=True, side_effect=PermissionError("Access denied")):
                with exec_log_path.log_lock(path) as held:
                    self.assertFalse(held)
                    self.assertIn("Access denied", exec_log_path.log_lock_error())
                    self.assertIn(".transition-write.lock", exec_log_path.log_lock_error())
            with exec_log_path.log_lock(path) as held:
                self.assertTrue(held)
                self.assertEqual(exec_log_path.log_lock_error(), "")


class GitCommonDirTest(unittest.TestCase):
    def test_old_git_echo_does_not_make_traces_relative(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / ".git").mkdir()

            def fake_run(args, **kwargs):
                # 模拟老 git：--path-format 被当作未知参数原样打进 stdout。
                if "--path-format=absolute" in args:
                    return subprocess.CompletedProcess(
                        args, 0, "--path-format=absolute\n.git\n", "")
                return subprocess.CompletedProcess(args, 0, ".git\n", "")

            with mock.patch.object(exec_log_path.subprocess, "run", side_effect=fake_run):
                self.assertEqual(exec_log_path._git_common_dir(root), root / ".git")
                self.assertEqual(exec_log_path.resolve_traces(root), root / "traces")
                self.assertTrue(exec_log_path.resolve_traces(root).is_absolute())


if __name__ == "__main__":
    unittest.main()
