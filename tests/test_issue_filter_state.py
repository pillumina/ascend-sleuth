"""issue 记录的写入纪律：原子替换与幂等。

为什么单独测它：`ingest-state.json` 是 issue 去重的唯一依据。直接 `json.dump` 到目标文件时，
进程在写一半中断会留下半截 JSON，下一轮 `load_state` 直接失败，且没有第二份记录可恢复。
这份测试钉住两条契约：替换失败不能破坏上一版记录；重复标记同一批编号不改变结果。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import _fs  # noqa: E402
import issue_filter  # noqa: E402


class SaveStateTest(unittest.TestCase):
    def test_roundtrip_writes_readable_json(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ingest-state.json"
            state = {"sources": {"github/x/y": {"processed": [1, 2]}}}
            issue_filter.save_state(path, state)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), state)
            self.assertTrue(path.read_text(encoding="utf-8").endswith("\n"))

    def test_failed_replace_keeps_previous_state(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ingest-state.json"
            old = {"sources": {"github/x/y": {"processed": [1]}}}
            issue_filter.save_state(path, old)
            before = path.read_text(encoding="utf-8")

            with mock.patch.object(_fs.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    issue_filter.save_state(path, {"sources": {"github/x/y": {"processed": [1, 2]}}})

            self.assertEqual(path.read_text(encoding="utf-8"), before)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), old)
            # 失败时临时件要清掉，不能留半截记录给下一轮误读。
            self.assertEqual([p for p in Path(td).iterdir() if p.name.endswith(".tmp")], [])


class NoCursorTest(unittest.TestCase):
    """手挑编号的缓存不能写池游标：写进去会把增量/补拉边界挪坏。"""

    def run_cli(self, state: Path, cache: Path, *extra: str):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "issue_filter.py"),
             "--state", str(state), "--source", "github/x/y",
             "--cached", str(cache), "--min-comments", "0", *extra],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )

    def _fixture(self, td):
        state = Path(td) / "ingest-state.json"
        cache = Path(td) / "picked.json"
        issue_filter.save_state(state, {"sources": {"github/x/y": {
            "processed": [],
            "last_fetch_latest_closed": "2026-09-09T00:00:00Z",
            "last_fetch_oldest_closed": "2026-08-28T00:00:00Z",
        }}})
        cache.write_text(json.dumps([{
            "number": 1, "title": "t", "comments": 5,
            "closed_at": "2026-09-01T00:00:00Z", "labels": [],
        }]), encoding="utf-8")
        return state, cache

    def test_no_cursor_keeps_fetch_cursors(self):
        with tempfile.TemporaryDirectory() as td:
            state, cache = self._fixture(td)
            proc = self.run_cli(state, cache, "--no-cursor")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            src = json.loads(state.read_text(encoding="utf-8"))["sources"]["github/x/y"]
            self.assertEqual(src["last_fetch_latest_closed"], "2026-09-09T00:00:00Z")
            self.assertEqual(src["last_fetch_oldest_closed"], "2026-08-28T00:00:00Z")
            self.assertIn("游标未更新", proc.stdout)

    def test_pool_fetch_still_updates_cursor(self):
        with tempfile.TemporaryDirectory() as td:
            state, cache = self._fixture(td)
            proc = self.run_cli(state, cache)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            src = json.loads(state.read_text(encoding="utf-8"))["sources"]["github/x/y"]
            self.assertEqual(src["last_fetch_latest_closed"], "2026-09-01T00:00:00Z")
            self.assertIn("游标已更新", proc.stdout)


class MarkImportedTest(unittest.TestCase):
    def run_cli(self, state: Path, nums: str):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "issue_filter.py"),
             "--state", str(state), "--source", "github/x/y", "--mark-imported", nums],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )

    def test_marking_the_same_batch_twice_does_not_duplicate(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "ingest-state.json"
            first = self.run_cli(state, "1,2")
            self.assertEqual(first.returncode, 0, first.stderr)
            second = self.run_cli(state, "1,2")
            self.assertEqual(second.returncode, 0, second.stderr)
            data = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(data["sources"]["github/x/y"]["processed"], [1, 2])


if __name__ == "__main__":
    unittest.main()
