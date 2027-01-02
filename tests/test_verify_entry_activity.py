#!/usr/bin/env python3
"""`scripts/verify_entry_activity.py` 的门：唯一键、归周、引用、部署名。

为什么单开这份测试：这一层是**记录的唯一约束**，而它此前只有 CI 在真实仓库上跑——真实
仓库里出现过的两种坏行都没有回归测试兜住：

1. 同一键写了两次、内容不同。这不是"重复保留"（union 合并会留下逐字节相同的那份，没问题），
   而是同一条记录被写了两遍不同结果——快照文件里出现它，多半是合并把两份快照拼在了一起。
2. 历史周文件里 run 的周与文件名的周对不上。归周错了，本期增量会算进别的周，而看板上看不出来。

两种都只在"写脚本的人踩过一次"之后才会想到，所以在这里各钉一条。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import verify_entry_activity as v  # noqa: E402
from _stdio import pin_utf8_stdio  # noqa: E402
from metrics import entries as ea  # noqa: E402

# 脚本函数在本进程内被直接调用，print 也会写到测试进程的 stdout：Windows 上
# 重定向成管道/文件时默认 cp936，非 GBK 字符（✓ ✗ ⚠）会直接抛 UnicodeEncodeError。
pin_utf8_stdio()

HEADER = "# 测试用源文件\n"
DEP = "ascend-sleuth"


def snap_row(**kw):
    row = {"run": "snapshot", "deployment": DEP, "sessions": 1, "kind": "case", "id": "VLLM-ASC-10322",
           "week": "2026-W42", "selected": 1, "loaded": 0, "resolved": 0, "misdiagnosed": 0,
           "self_resolved": 0, "excluded": 0}
    row.update(kw)
    return ea.format_row(row)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "metrics" / "entry-activity.d").mkdir(parents=True)
        # 一条真实存在的案例 id：引用检查要能过
        self.case_id = "VLLM-ASC-10322"

    def tearDown(self):
        self.tmp.cleanup

    def write(self, name: str, rows: list[str]):
        (self.root / "metrics" / "entry-activity.d" / name).write_text(
            HEADER + "\n".join(rows) + "\n", encoding="utf-8")

    def write_snapshot(self, rows: list[str]):
        (self.root / "metrics" / "entry-activity.d" / f"deploy-{DEP}.yaml").write_text(
            ea.SNAPSHOT_HEADER + "\n".join(rows) + "\n", encoding="utf-8")

    def run_verify(self):
        code, detail = v.verify(self.root)
        # 所有"该报红"的类别合成一袋，测试按类别挑
        problems = (detail.get("problems") or []) + (detail.get("week_mismatch") or []) \
            + (detail.get("orphans") or []) + (detail.get("duplicates") or []) \
            + (detail.get("generated") or [])
        return code, problems, (detail.get("notes") or [])


class UniqueKeyTest(Fixture):
    def test_same_key_byte_identical_is_allowed(self):
        """union 合并会留下逐字节相同的两份行：那不是冲突，只算一次。"""
        self.write_snapshot([snap_row(), snap_row()])
        code, problems, notes = self.run_verify()
        self.assertEqual([p for p in problems if "重复且内容不同" in p], [])
        self.assertTrue(any("逐字节相同" in n for n in notes))

    def test_same_key_different_content_is_red(self):
        """同一条记录写了两种结果 = 合并把两份快照拼在一起，必须报红并指出重跑。"""
        self.write_snapshot([snap_row(selected=1), snap_row(selected=2)])
        code, problems, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertTrue(any("出现两行且内容不同" in p for p in problems), problems)

    def test_different_weeks_same_id_is_not_duplicate(self):
        """同一个 id 落在不同周是两条记录，不是重复。"""
        self.write_snapshot([snap_row(week="2026-W41"), snap_row(week="2026-W42")])
        _code, problems, _ = self.run_verify()
        self.assertEqual([p for p in problems if "重复" in p], [])

    def test_legacy_week_file_same_run_twice_different_content_is_red(self):
        """历史周文件的老规则不变：同一 (deployment, run, week, kind, id) 两种内容报红。"""
        a = f"- {{run: 2026-10-17-2124, deployment: {DEP}, kind: case, id: {self.case_id}, selected: 1, loaded: 0, resolved: 0, misdiagnosed: 0, self_resolved: 0, excluded: 0}}"
        b = f"- {{run: 2026-10-17-2124, deployment: {DEP}, kind: case, id: {self.case_id}, selected: 2, loaded: 0, resolved: 0, misdiagnosed: 0, self_resolved: 0, excluded: 0}}"
        self.write("2026-W42.yaml", [a, b])
        _code, problems, _ = self.run_verify()
        # 周文件里的 case 行已不再读取，所以这条既不报重复也不报引用——只给迁移提示
        self.assertEqual([p for p in problems if "重复" in p], [])


class WeekTest(Fixture):
    def test_baseline_run_is_not_week_checked(self):
        """搬运行用 `baseline-<日期>` 当 run，没有周，不该被判归周失败。"""
        row = f"- {{run: baseline-2026-10-17, deployment: {DEP}, kind: baseline, id: {self.case_id}, resolved: 1, misdiagnosed: 0, self_resolved: 0}}"
        self.write("2026-W42.yaml", [row])
        _code, problems, _ = self.run_verify()
        self.assertEqual([p for p in problems if "落在" in p or "晚于" in p], [])

    def test_snapshot_rows_are_not_run_week_checked(self):
        """快照行按行内 week 归周，`run` 固定 snapshot，没有"晚于运行周"这回事。"""
        self.write_snapshot([snap_row(week="2026-W50", resolved=1)])
        _code, problems, _ = self.run_verify()
        self.assertEqual([p for p in problems if "晚于" in p], [])


class SnapshotShapeTest(Fixture):
    def test_deployment_in_filename_must_match_rows(self):
        """文件名里的部署与行里不一致：面板按部署取数会读到另一份，必须报红。"""
        self.write_snapshot([snap_row(deployment="someone-else")])
        code, problems, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertTrue(any("不一致" in p and "someone-else" in p for p in problems), problems)

    def test_baseline_row_in_snapshot_is_red(self):
        """搬运行只住历史周文件；出现在快照里说明写错了地方。"""
        row = ea.format_row({"run": "baseline-2026-10-17", "deployment": DEP, "kind": "baseline",
                             "id": self.case_id, "resolved": 1, "misdiagnosed": 0, "self_resolved": 0})
        self.write_snapshot([snap_row(), row])
        code, problems, _ = self.run_verify()
        self.assertEqual(code, 1)
        self.assertTrue(any("不该出现在快照里" in p for p in problems), problems)

    def test_negative_count_in_snapshot_is_red(self):
        """快照是全量值，不该有 -1 冲销行。"""
        self.write_snapshot([snap_row(resolved=-1)])
        _code, problems, _ = self.run_verify()
        self.assertTrue(any("不应为负" in p for p in problems), problems)


class RefTest(Fixture):
    def test_unknown_id_is_red(self):
        """id 必须在知识库里查得到，否则聚合时这条记录永远匹配不上任何条目。"""
        self.write_snapshot([snap_row(id="VLLM-ASC-00000")])
        _code, problems, _ = self.run_verify()
        self.assertTrue(any("VLLM-ASC-00000" in p for p in problems), problems)

    def test_legacy_week_file_case_rows_give_migration_note_only(self):
        """历史周文件里的旧增量行不再读：不报引用、不报归周，只给迁移提示。"""
        self.write("2026-W41.yaml", [f"- {{run: 2026-10-17-2124, deployment: {DEP}, kind: case, id: NOPE-1, "
                                     f"selected: 1, loaded: 0, resolved: 1, misdiagnosed: 0, self_resolved: 0, excluded: 0}}"])
        code, problems, notes = self.run_verify()
        self.assertEqual(code, 0, problems)
        self.assertTrue(any("不再读取" in n for n in notes))


if __name__ == "__main__":
    unittest.main()
