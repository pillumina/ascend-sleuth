"""生成物由主干机器人维护：PR 只交源、合入后重建、PR 守卫拦手改。

三条主张，每条用一次真 git 操作回答：
  ① 两个只改源文件的 PR 合入时不碰生成物 → 不冲突；
  ② 每次合入后跑一次 rebuild_generated.py → 索引与路由聚合覆盖两个 PR 的改动，门全绿；
  ③ PR 手改生成物 → 守卫红，并给出还原命令；只改源文件 → 守卫绿。

为什么用临时仓库而不是 mock：这里要证的正是 git 合并行为（不冲突）与生成器覆盖
（两个 PR 的内容都在），mock 掉任何一边都证不到。
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

CASE = """cases:
  - id: {cid}
    title: "生成物机器人实验 {cid}"
    category: interrupt
    tags: [exp]
    confidence:
      score: 0.5
    symptoms:
      - "机器人实验症状 {cid}"
"""


def sh(cwd: Path, *args):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False)


def index_score(repo: Path, cid: str):
    """总表 `knowledge/_index.yaml` 里某条 case 的索引分数；查不到返回 None。

    走整棵树找 id，不认命名空间与性质的层级：索引换了分片形状，这里不用跟着改。
    """
    doc = yaml.safe_load((repo / "knowledge" / "_index.yaml").read_text(encoding="utf-8"))
    todo = [doc]
    while todo:
        node = todo.pop()
        if isinstance(node, dict):
            if node.get("id") == cid:
                return (node.get("confidence") or {}).get("score")
            todo.extend(node.values())
        elif isinstance(node, list):
            todo.extend(node)
    return None


class GeneratedViewsBotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="generated-views-bot-")
        self.repo = Path(self.tmp.name) / "repo"
        r = self.repo
        r.mkdir(parents=True)
        for name in ("knowledge", "references", "scripts", "metrics"):
            shutil.copytree(
                ROOT / name,
                r / name,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        shutil.copytree(ROOT / "triage-tree.d", r / "triage-tree.d")
        for name in (".gitattributes", ".gitignore", "README.md", "triage-tree.yaml", "domains.yaml"):
            shutil.copy2(ROOT / name, r / name)
        sh(r, "git", "init", "-q", "-b", "main")
        sh(r, "git", "config", "user.email", "t@example.com")
        sh(r, "git", "config", "user.name", "t")
        sh(r, "git", "add", "-A")
        sh(r, "git", "commit", "-qm", "base")

    def tearDown(self):
        self.tmp.cleanup()

    # ---------------------------------------------------------------- 人的动作
    def add_case(self, cid: str):
        p = self.repo / "knowledge" / "inference" / "vllm-ascend" / "interrupt" / f"{cid}.yaml"
        p.write_text(CASE.format(cid=cid), encoding="utf-8")

    def add_route_word(self, word: str, family: str = "10-interrupt.yaml", branch: str = "interrupt"):
        p = self.repo / "triage-tree.d" / family
        lines = p.read_text(encoding="utf-8").split("\n")
        start = next(i for i, l in enumerate(lines) if l.strip() == f"- id: {branch}")
        si = next(i for i in range(start, len(lines)) if lines[i].strip() == "symptoms:")
        at = si + 1
        while at < len(lines) and (not lines[at].strip() or lines[at].startswith("      ")):
            at += 1
        lines.insert(at, f'      - ["{word}"]')
        p.write_text("\n".join(lines), encoding="utf-8")

    def commit(self, msg: str):
        sh(self.repo, "git", "add", "-A")
        p = sh(self.repo, "git", "commit", "-qm", msg)
        self.assertEqual(p.returncode, 0, p.stderr)

    def branch(self, name: str):
        p = sh(self.repo, "git", "checkout", "-q", "-b", name, "main")
        self.assertEqual(p.returncode, 0, p.stderr)

    # ---------------------------------------------------------------- 机器人的动作
    def rebuild(self):
        p = sh(self.repo, sys.executable, "scripts/rebuild_generated.py", "--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def guard(self, base: str = "main"):
        return sh(self.repo, sys.executable, "scripts/check_generated_untouched.py", "--base", base)

    # ---------------------------------------------------------------- ① + ②
    def test_two_source_only_prs_merge_and_bot_rebuild_covers_both(self):
        self.branch("kb/a")
        self.add_case("TEST-BOT-A")
        self.add_route_word("botWordA")
        self.commit("a: case + route word")

        sh(self.repo, "git", "checkout", "-q", "main")
        self.branch("kb/b")
        self.add_case("TEST-BOT-B")
        self.add_route_word("botWordB")
        self.commit("b: case + route word")

        sh(self.repo, "git", "checkout", "-q", "main")

        # a 合入：只改源，无生成物冲突；合入后机器人重建。
        p = sh(self.repo, "git", "merge", "--no-ff", "-m", "merge kb/a", "kb/a")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.rebuild()
        self.commit("chore: rebuild generated views")

        # b 合入：仍然只改源；a 的生成物已在主干，b 没有改它，不冲突。
        p = sh(self.repo, "git", "merge", "--no-ff", "-m", "merge kb/b", "kb/b")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.rebuild()
        self.commit("chore: rebuild generated views")

        index = (self.repo / "knowledge" / "_index.yaml").read_text(encoding="utf-8")
        self.assertIn("TEST-BOT-A", index)
        self.assertIn("TEST-BOT-B", index)

        triage = (self.repo / "triage-tree.yaml").read_text(encoding="utf-8")
        self.assertIn("botWordA", triage)
        self.assertIn("botWordB", triage)
        yaml.safe_load(triage)

    def test_rebuild_uses_fresh_usage_records_for_index_scores(self):
        """使用记录变了，重建一遍索引就吃到新记录（生成器顺序不能倒）。

        索引行里的 score 由 score_entries.py 从生成物 metrics/entry-activity/<部署>.yaml 派生，
        那份文件由 build_entry_activity.py 写。谁先谁后只有在"记录这次改了分"时才看得出来：
        顺序倒过来时索引拿上一版记录算分，随后记录被更新，紧跟的 --check 用新记录重算就对不上。
        2026-12-08 合入带 self_resolved/misdiagnosed 的 MR 时主干写回 job 就挂在这里。
        记录写 3 条：排序分有最小有效反馈条数（3 条），1 条记录不动排序分，
        这条用例就测不到"记录改了分"。
        断言钉的是「分数变了」而不是具体数值：先重建一次拿基线，加记录后再重建一次。
        """
        self.rebuild()
        before = index_score(self.repo, "COMMON-HCCL-ADDR-ALIGN")

        self.branch("kb/record")
        p = self.repo / "metrics" / "entry-activity.d" / "2026-W48.yaml"
        # 本机运行行不进 PR，干净检出里没有这一周的文件：没有就新建，有就接着追加。
        rows = "".join(
            "- {run: 2026-11-26-12%02d, deployment: ascend-sleuth, checkout: deadbee1, "
            "kb_rev: deadbee1, sessions: 1, kind: case, id: COMMON-HCCL-ADDR-ALIGN, "
            "selected: 1, loaded: 1, resolved: 1, misdiagnosed: 0, self_resolved: 0, "
            "excluded: 0}\n" % (i * 30) for i in range(3))
        p.write_text(
            (p.read_text(encoding="utf-8") if p.exists() else "")
            + rows,
            encoding="utf-8",
        )
        self.commit("record: one resolved run for COMMON-HCCL-ADDR-ALIGN")

        sh(self.repo, "git", "checkout", "-q", "main")
        p = sh(self.repo, "git", "merge", "--no-ff", "-m", "merge kb/record", "kb/record")
        self.assertEqual(p.returncode, 0, p.stderr)

        self.rebuild()
        after = index_score(self.repo, "COMMON-HCCL-ADDR-ALIGN")
        self.assertNotEqual(
            before, after,
            "加一条记录后索引分数没变：这条记录没影响分数（id 不在库里，或分数被 score_override 覆盖）",
        )

    # ---------------------------------------------------------------- ③
    def test_guard_rejects_hand_edited_generated_file(self):
        self.branch("kb/hand")
        p = self.repo / "knowledge" / "_index.yaml"
        p.write_text(p.read_text(encoding="utf-8") + "\n# 手改一行\n", encoding="utf-8")
        self.commit("hand edit index")

        g = self.guard()
        self.assertEqual(g.returncode, 1, g.stdout + g.stderr)
        self.assertIn("knowledge/_index.yaml", g.stdout)
        self.assertIn("git checkout main --", g.stdout)

    def test_guard_allows_source_only_change(self):
        self.branch("kb/src")
        self.add_case("TEST-BOT-SRC")
        self.commit("source only")

        g = self.guard()
        self.assertEqual(g.returncode, 0, g.stdout + g.stderr)

    # ---------------------------------------------------------------- ④ 手动同步
    def make_remote(self):
        remote = Path(self.tmp.name) / "remote.git"
        sh(self.tmp.name, "git", "init", "--bare", "-q", str(remote))
        sh(self.repo, "git", "remote", "add", "origin", str(remote))
        p = sh(self.repo, "git", "push", "-q", "-u", "origin", "main")
        self.assertEqual(p.returncode, 0, p.stderr)

        other = Path(self.tmp.name) / "other"
        p = sh(self.tmp.name, "git", "clone", "-q", "-b", "main", str(remote), str(other))
        self.assertEqual(p.returncode, 0, p.stderr)
        sh(other, "git", "config", "user.email", "t@example.com")
        sh(other, "git", "config", "user.name", "t")
        return remote, other

    def test_sync_pulls_rebuilds_commits_and_pushes_in_one_command(self):
        remote, other = self.make_remote()
        p = other / "knowledge" / "inference" / "vllm-ascend" / "interrupt" / "TEST-SYNC-1.yaml"
        p.write_text(CASE.format(cid="TEST-SYNC-1"), encoding="utf-8")
        sh(other, "git", "add", "-A")
        sh(other, "git", "commit", "-qm", "add case")
        p = sh(other, "git", "push", "-q", "origin", "main")
        self.assertEqual(p.returncode, 0, p.stderr)

        p = sh(
            self.repo,
            sys.executable,
            "scripts/rebuild_generated.py",
            "--sync",
            "--remote",
            "origin",
            "--main-branch",
            "main",
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("已推送到 origin/main", p.stdout)
        self.assertIn(
            "TEST-SYNC-1",
            (self.repo / "knowledge" / "_index.yaml").read_text(encoding="utf-8"),
        )
        log = sh(remote, "git", "log", "-1", "--format=%s", "main").stdout.strip()
        self.assertEqual(log, "chore: rebuild generated views")

    def test_sync_refuses_non_generated_dirty_change(self):
        p = self.repo / "README.md"
        p.write_text(p.read_text(encoding="utf-8") + "\n本地改动\n", encoding="utf-8")
        r = sh(self.repo, sys.executable, "scripts/rebuild_generated.py", "--sync", "--dry-run")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("非生成物", r.stdout)

    def test_sync_refuses_staged_generated_change(self):
        p = self.repo / "knowledge" / "_index.yaml"
        p.write_text(p.read_text(encoding="utf-8") + "\n# 手改\n", encoding="utf-8")
        sh(self.repo, "git", "add", "knowledge/_index.yaml")
        r = sh(self.repo, sys.executable, "scripts/rebuild_generated.py", "--sync", "--dry-run")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("已暂存", r.stdout)

    def test_sync_refuses_untracked_generated_file_instead_of_deleting(self):
        extra = self.repo / "knowledge" / "_index" / "extra.list"
        extra.write_text("手放的文件\n", encoding="utf-8")
        p = sh(
            self.repo,
            sys.executable,
            "scripts/rebuild_generated.py",
            "--sync",
            "--dry-run",
        )
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("未跟踪文件", p.stdout)
        self.assertIn("git clean -fd --", p.stdout)
        self.assertTrue(extra.exists())

    def test_sync_gives_recovery_when_push_is_rejected_after_dry_run(self):
        remote, other = self.make_remote()
        p = other / "knowledge" / "inference" / "vllm-ascend" / "interrupt" / "TEST-SYNC-3.yaml"
        p.write_text(CASE.format(cid="TEST-SYNC-3"), encoding="utf-8")
        sh(other, "git", "add", "-A")
        sh(other, "git", "commit", "-qm", "add case 3")
        p = sh(other, "git", "push", "-q", "origin", "main")
        self.assertEqual(p.returncode, 0, p.stderr)

        hook = remote / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'protected: refused' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)

        p = sh(
            self.repo,
            sys.executable,
            "scripts/rebuild_generated.py",
            "--sync",
            "--remote",
            "origin",
            "--main-branch",
            "main",
        )
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("提交已在本地", p.stderr)
        self.assertIn("git branch -f", p.stderr)
        log = sh(self.repo, "git", "log", "-1", "--format=%s").stdout.strip()
        self.assertEqual(log, "chore: rebuild generated views")

    def test_sync_pr_branch_pushes_branch_and_leaves_main_alone(self):
        remote, other = self.make_remote()
        p = other / "knowledge" / "inference" / "vllm-ascend" / "interrupt" / "TEST-SYNC-2.yaml"
        p.write_text(CASE.format(cid="TEST-SYNC-2"), encoding="utf-8")
        sh(other, "git", "add", "-A")
        sh(other, "git", "commit", "-qm", "add case 2")
        p = sh(other, "git", "push", "-q", "origin", "main")
        self.assertEqual(p.returncode, 0, p.stderr)

        p = sh(
            self.repo,
            sys.executable,
            "scripts/rebuild_generated.py",
            "--sync",
            "--remote",
            "origin",
            "--main-branch",
            "main",
            "--pr-branch",
            "chore/rebuild-generated",
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("已推送分支 chore/rebuild-generated", p.stdout)

        main_log = sh(remote, "git", "log", "-1", "--format=%s", "main").stdout.strip()
        self.assertEqual(main_log, "add case 2")
        branch_log = sh(remote, "git", "log", "-1", "--format=%s", "chore/rebuild-generated").stdout.strip()
        self.assertEqual(branch_log, "chore: rebuild generated views")


if __name__ == "__main__":
    unittest.main()
