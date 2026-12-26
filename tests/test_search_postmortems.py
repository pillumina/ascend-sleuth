"""深度排查检索本地草稿，不依赖开发者的 inbox。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

from tests.groom_fixtures import git, init_repo, run_py


class PostmortemSearchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="postmortem-search-")
        self.addCleanup(tmp.cleanup)
        self.repo = init_repo(Path(tmp.name) / "repo")
        self.inbox = self.repo / "postmortems/inbox"
        self.inbox.mkdir(parents=True)

    def search(self, keyword, *, cwd=None, code=0):
        proc = run_py(cwd or self.repo, "scripts/search_postmortems.py", "--", keyword)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_worktree_reads_ignored_main_inbox_and_its_own_quarter(self):
        worktree = self.repo.parent / "other checkout"
        git(self.repo, "worktree", "add", "-q", "--detach", str(worktree))
        local = self.inbox / "连接超时.md"
        local.write_text("# 记录\nHCCL[7] 降低并发后恢复\n", encoding="utf-8")
        git(self.repo, "check-ignore", "postmortems/inbox/连接超时.md")
        # 当前工作树还没有季度复盘时也能找到主检出的草稿。
        first = self.search("hccl[7]", cwd=worktree)
        self.assertEqual(first["quarterly"], [])
        self.assertEqual(first["local_unreviewed"], [{"path": str(local.resolve()), "line": 2}])
        published = worktree / "postmortems/2026-Q4/net.md"
        published.parent.mkdir(parents=True, exist_ok=True)
        published.write_text("HCCL[7] 超时", encoding="utf-8")
        result = self.search("hccl[7]", cwd=worktree)
        self.assertEqual(result["quarterly"], [{"path": str(published.resolve()), "line": 1}])
        self.assertEqual(result["local_unreviewed"], [{"path": str(local.resolve()), "line": 2}])
        self.assertNotIn("降低并发", str(result))
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout, "")

    def test_only_active_draft_content_and_one_hit_per_pair(self):
        for name in ("pair.case.yaml", "pair.md", "only.case.yaml", "dir/case.yaml",
                     "dir/postmortem.md", "dir/sources.yaml", ".groom/assessments/old.yaml",
                     "hidden/case.yaml", "hidden/sources.yaml", ".done/archive/case.yaml",
                     ".done/old.md", "README.md", "other/sources.yaml"):
            path = self.inbox / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("无关" if name == "hidden/case.yaml" else "超时", encoding="utf-8")
        result = self.search("超时")
        self.assertCountEqual([Path(row["path"]).name for row in result["local_unreviewed"]],
                              ["pair.md", "only.case.yaml", "postmortem.md"])
        self.assertEqual(self.search("从未出现的症状"),
                         {"local_unreviewed": [], "quarterly": [], "unreadable": []})

    def test_hardware_postmortem_is_searchable_with_entry_present(self):
        for name in ("card.entry.yaml", "card-postmortem.md", "board.entry.yaml", "board.md"):
            (self.inbox / name).write_text("ECC_DEMO_7", encoding="utf-8")
        result = self.search("ecc_demo_7")
        self.assertCountEqual([Path(row["path"]).name for row in result["local_unreviewed"]],
                              ["card-postmortem.md", "board.md"])

    def test_quarter_link_cannot_publish_a_draft(self):
        draft = self.inbox / "local.md"
        draft.write_text("排查线索", encoding="utf-8")
        quarter = self.inbox.parent / "2026-Q4"
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(self.inbox), str(quarter))
            self.addCleanup(quarter.rmdir)
        else:
            quarter.symlink_to(self.inbox, target_is_directory=True)
        result = self.search("排查线索")
        self.assertEqual(result["quarterly"], [])
        self.assertEqual(result["local_unreviewed"], [{"path": str(draft.resolve()), "line": 1}])

    def test_unreadable_draft_does_not_hide_other_hits(self):
        (self.inbox / "bad.md").write_bytes(b"\xff")
        (self.inbox / "good.md").write_text("问题复现", encoding="utf-8")
        result = self.search("复现", code=2)
        self.assertEqual(Path(result["unreadable"][0]["path"]).name, "bad.md")
        self.assertEqual(Path(result["local_unreviewed"][0]["path"]).name, "good.md")
