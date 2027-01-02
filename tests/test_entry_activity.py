"""条目使用记录的格式与聚合口径回归。

护四件事，它们的失效形态都是**静默**的：
  ① 一行一条且能解析回来——周文件配了 `merge=union`（行级合并），一旦写成多行，
     两人同周各追加一次就会拼出非法 YAML，而那时文件已经合进 main 了；
  ② 搬运行只进 `totals`、不进 `by_week` 与本期增量——它载的是生命周期累计值，
     混进增量会把排行与「长期零选中」一起污染；
  ③ `last_hit` 由最近一次 resolved / misdiagnosed 运行所处的周推出，**自证的那次不算**
     （自证不是独立命中，与结算脚本同一口径）；
  ④ 快照 `deploy-<部署>.yaml` 无游标全量覆盖——同一份行两次写出逐字节一致；历史周文件里的
     旧增量行不再读（否则与快照叠加就是双计）；同键两行只留一条并报出。
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from metrics import entries as ea  # noqa: E402


def case_row(**kw):
    row = {"run": "2026-10-16-0920", "deployment": "d1", "checkout": "abc", "kb_rev": "abc",
           "sessions": 1, "kind": "case", "id": "CASE-1",
           "selected": 0, "loaded": 0, "resolved": 0, "misdiagnosed": 0,
           "self_resolved": 0, "excluded": 0}
    row.update(kw)
    return row


def snap_case_row(**kw):
    """快照里的 case 行：run 固定 snapshot、带 week、不带 checkout / kb_rev。"""
    row = {"run": "snapshot", "deployment": "d1", "sessions": 1, "kind": "case", "id": "CASE-1",
           "week": "2026-W42",
           "selected": 0, "loaded": 0, "resolved": 0, "misdiagnosed": 0,
           "self_resolved": 0, "excluded": 0}
    row.update(kw)
    return row


def baseline_row(**kw):
    row = {"run": "baseline-2026-10-18", "deployment": "d1", "kind": "baseline", "id": "CASE-1",
           "resolved": 0, "misdiagnosed": 0, "self_resolved": 0}
    row.update(kw)
    return row


class RowRoundTripTest(unittest.TestCase):
    """一行一条：写成一行、能解回来、键序稳定。"""

    def test_row_is_one_line_and_parses_back(self):
        text = ea.format_row(case_row(selected=3, loaded=2, resolved=1))
        self.assertEqual(len(text.splitlines()), 1, "一条记录必须写在一行里（union 是行级合并）")
        back = ea.parse_row(text)
        self.assertEqual(back["id"], "CASE-1")
        self.assertEqual(back["selected"], 3)
        self.assertEqual(back["run"], "2026-10-16-0920")

    def test_snapshot_row_carries_week_after_meta(self):
        text = ea.format_row(snap_case_row(resolved=1))
        back = ea.parse_row(text)
        self.assertEqual(back["run"], "snapshot")
        self.assertEqual(back["week"], "2026-W42", "快照行的周在行里，不在文件名里")
        self.assertNotIn("checkout", back)
        keys = [k.strip().split(":")[0] for k in text[2:-1].split(", ")]
        self.assertLess(keys.index("deployment"), keys.index("week"))
        self.assertLess(keys.index("week"), keys.index("sessions"))

    def test_values_with_colon_and_hash_are_quoted(self):
        row = baseline_row(note="搬自 confidence 块，2026-10-18: 已核 #123")
        back = ea.parse_row(ea.format_row(row))
        self.assertEqual(back["note"], row["note"], "含 `: ` 或 ` #` 的值不加引号会被静默截断")

    def test_purpose_only_writes_nonzero_entries(self):
        row = {"run": "2026-10-16-0920", "deployment": "d1", "checkout": "abc", "kb_rev": "abc",
               "sessions": 1, "kind": "ref", "id": "ref-a", "lookups": 3, "hit": 2, "miss": 1,
               "skipped": 0, "purpose": {"signature": 2, "background": 0, "fix": 1}}
        back = ea.parse_row(ea.format_row(row))
        self.assertEqual(back["purpose"], {"signature": 2, "fix": 1})

    def test_shape_check_requires_every_count_key(self):
        bad = case_row()
        del bad["loaded"]
        problems = ea.check_row_shape(bad)
        self.assertTrue(any("缺计数键" in p for p in problems), problems)

    def test_shape_check_rejects_unknown_keys(self):
        problems = ea.check_row_shape(case_row(oops=1))
        self.assertTrue(any("不该有键" in p for p in problems), problems)

    def test_run_shape_is_enforced(self):
        self.assertTrue(ea.check_row_shape(case_row(run="2026-10-16")))
        self.assertFalse([p for p in ea.check_row_shape(case_row(run="2026-10-16-0920")) if "run" in p])

    def test_snapshot_row_shape_rules(self):
        """快照行：run 固定 snapshot、必须带 week、不许负数、不许记 checkout / kb_rev。"""
        self.assertEqual(ea.check_row_shape(snap_case_row()), [])
        self.assertTrue(any("week" in p for p in ea.check_row_shape({k: v for k, v in snap_case_row().items()
                                                                     if k != "week"})))
        self.assertTrue(any("不应为负" in p for p in ea.check_row_shape(snap_case_row(resolved=-1))),
                        "快照是全量值，没有 -1 冲销")
        self.assertTrue(any("checkout" in p for p in ea.check_row_shape(snap_case_row(checkout="abc"))))
        # 历史周文件里的 case 行仍允许 -1（旧机制的冲销行留在那里）
        self.assertEqual([p for p in ea.check_row_shape(case_row(resolved=-1)) if "负" in p], [])


class WeekTest(unittest.TestCase):
    def test_run_week(self):
        self.assertEqual(ea.week_of_run("2026-10-16-0920"), ea.iso_week(
            __import__("datetime").date(2026, 10, 16)))

    def test_baseline_run_week(self):
        self.assertEqual(ea.week_of_run("baseline-2026-10-18"), ea.iso_week(
            __import__("datetime").date(2026, 10, 18)))

    def test_snapshot_run_has_no_week(self):
        self.assertIsNone(ea.week_of_run("snapshot"), "快照行按行内 week 归周，不按 run")

    def test_last_hit_value_normalisation(self):
        self.assertEqual(ea.week_of_value("2026-W39"), "2026-W39")
        self.assertEqual(ea.week_of_value("2026-09-16"), ea.iso_week(
            __import__("datetime").date(2026, 9, 16)))
        self.assertIsNone(ea.week_of_value("下周三"), "认不出来就给 None，不猜一个周")


class AggregateTest(unittest.TestCase):
    def agg(self, rows, cases=10, refs=()):
        return ea.aggregate(rows, "d1", cases, list(refs))

    def test_counts_sum_across_runs_and_weeks(self):
        rows = [case_row(selected=3, loaded=2), case_row(run="2026-10-17-1005", selected=2, loaded=1)]
        doc = self.agg(rows)
        self.assertEqual(doc["cases"]["CASE-1"]["totals"]["selected"], 5)
        self.assertEqual(sorted(doc["cases"]["CASE-1"]["by_week"]), sorted(
            {ea.week_of_run("2026-10-16-0920"), ea.week_of_run("2026-10-17-1005")}))

    def test_snapshot_rows_aggregate_by_inline_week(self):
        rows = [{**snap_case_row(week="2026-W41", selected=2), "_week": "2026-W41", "_snapshot": True},
                {**snap_case_row(week="2026-W42", resolved=1), "_week": "2026-W42", "_snapshot": True}]
        doc = self.agg(rows)
        e = doc["cases"]["CASE-1"]
        self.assertEqual(e["by_week"]["2026-W41"]["selected"], 2)
        self.assertEqual(e["by_week"]["2026-W42"]["resolved"], 1)
        self.assertEqual(e["last_hit"], "2026-W42")
        self.assertEqual(doc["covered"]["runs"], 1, "一份快照就是一次运行")
        self.assertEqual(doc["covered"]["weeks"], ["2026-W41", "2026-W42"])
        self.assertEqual(doc["covered"]["checkouts"], [], "快照行不记检出")

    def test_baseline_enters_totals_only(self):
        rows = [baseline_row(resolved=4, misdiagnosed=1, last_hit="2026-W39")]
        doc = self.agg(rows)
        e = doc["cases"]["CASE-1"]
        self.assertEqual(e["totals"]["resolved"], 4)
        self.assertIs(e["totals"]["baseline"], True)
        self.assertEqual(e["by_week"], {}, "搬运行不计入本期增量")
        self.assertEqual(e["last_hit"], "2026-W39", "搬运行自带的 last_hit 透传")

    def test_baseline_and_snapshot_merge_into_one_entry(self):
        """历史 baseline 行与新快照行同时存在：totals 相加，by_week 只来自快照。"""
        rows = [{**baseline_row(self_resolved=1, last_hit="2026-W35"), "_week": "2026-W42"},
                {**snap_case_row(week="2026-W43", resolved=1), "_week": "2026-W43", "_snapshot": True}]
        e = self.agg(rows)["cases"]["CASE-1"]
        self.assertEqual((e["totals"]["self_resolved"], e["totals"]["resolved"]), (1, 1))
        self.assertIs(e["totals"]["baseline"], True)
        self.assertEqual(list(e["by_week"]), ["2026-W43"])
        self.assertEqual(e["last_hit"], "2026-W43", "取更近的那一周")

    def test_cold_counts_only_non_baseline_covered_cases(self):
        doc = self.agg([baseline_row(resolved=1), case_row()], cases=10)
        self.assertEqual(doc["cold"]["cases"], 9, "只有非 baseline 行覆盖的条目才算有活动")

    def test_last_hit_from_latest_outcome_run_not_self_report(self):
        rows = [case_row(run="2026-10-16-0920", resolved=1),
                case_row(run="2026-10-17-1005", self_resolved=1)]
        e = self.agg(rows)["cases"]["CASE-1"]
        self.assertEqual(e["last_hit"], ea.week_of_run("2026-10-16-0920"),
                         "自证的那次解决不计入「最后」")

    def test_last_hit_is_independent_of_row_order(self):
        """同一个 id 既有本期 resolved 又有搬运行时，「最后」取更近的那一周，与行序无关。"""
        case = case_row(run="2026-10-17-1005", resolved=1)
        base = baseline_row(run="baseline-2026-10-18", resolved=1, last_hit="2026-W35")
        a = self.agg([case, base])["cases"]["CASE-1"]["last_hit"]
        b = self.agg([base, case])["cases"]["CASE-1"]["last_hit"]
        self.assertEqual(a, b, "两种行序必须得同一个答案")
        self.assertEqual(a, ea.week_of_run("2026-10-17-1005"), "取更近的那一周")

    def test_other_deployments_are_not_merged(self):
        doc = self.agg([case_row(), case_row(deployment="d2", selected=9)])
        self.assertEqual(doc["cases"]["CASE-1"]["totals"]["selected"], 0)
        self.assertEqual(doc["covered"]["deployment"], "d1")

    def test_tool_percentile_is_call_weighted(self):
        rows = [
            {"run": "2026-10-16-0920", "deployment": "d1", "checkout": "a", "kb_rev": "a",
             "kind": "tool", "id": "read", "calls": 9, "p50_ms": 100, "p90_ms": 200,
             "errors": 0, "timeouts": 0},
            {"run": "2026-10-17-1005", "deployment": "d1", "checkout": "a", "kb_rev": "a",
             "kind": "tool", "id": "read", "calls": 1, "p50_ms": 9000, "p90_ms": 9000,
             "errors": 1, "timeouts": 0},
        ]
        t = self.agg(rows)["tools"]["read"]
        self.assertEqual(t["calls"], 10)
        self.assertEqual(t["errors"], 1)
        self.assertEqual(t["p50_ms"], 990, "跨运行的分位按调用次数加权，不给假装精确的数")

    def test_cold_never_looked_up_lists_library_refs(self):
        doc = self.agg([case_row()], refs=["ref-a", "ref-b"])
        self.assertEqual(doc["cold_never_looked_up"], ["ref-a", "ref-b"])
        doc2 = self.agg([case_row(), {"run": "2026-10-16-0920", "deployment": "d1", "checkout": "a",
                                      "kb_rev": "a", "sessions": 1, "kind": "ref", "id": "ref-a",
                                      "lookups": 1, "hit": 1, "miss": 0, "skipped": 0}],
                         refs=["ref-a", "ref-b"])
        self.assertEqual(doc2["cold_never_looked_up"], ["ref-b"])


class RenderAndSourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_week_file_appends_baseline_rows_with_header(self):
        """历史周文件只收搬运行；追加不改写已经写下的行。"""
        f = ea.append_rows(self.root, "2026-W42", [baseline_row()])
        first = f.read_text(encoding="utf-8")
        self.assertIn("kind: baseline", first)
        self.assertIn("只读兼容", first.splitlines()[0])
        ea.append_rows(self.root, "2026-W42", [baseline_row(id="CASE-2", run="baseline-2026-10-19")])
        second = f.read_text(encoding="utf-8")
        self.assertTrue(second.startswith(first.rstrip("\n")), "追加不得改写已经写下的行")
        rows, problems = ea.read_source(self.root)
        self.assertEqual(problems, [])
        self.assertEqual([r["id"] for r in rows], ["CASE-1", "CASE-2"])
        self.assertTrue(all(r["_week"] == "2026-W42" for r in rows))

    def test_generated_file_is_byte_stable(self):
        rows = [case_row(selected=1), baseline_row(resolved=2)]
        doc = ea.aggregate(rows, "d1", 10, [])
        self.assertEqual(ea.render(doc), ea.render(doc))

    def test_render_has_no_generated_date(self):
        doc = ea.aggregate([case_row()], "d1", 10, [])
        head = ea.render(doc).split("covered:")[0]
        self.assertNotRegex(head, r"\d{4}-\d{2}-\d{2}", "生成物头注不写日期（会随每次重建变）")


class SnapshotSourceTest(unittest.TestCase):
    """快照 `deploy-<部署>.yaml` 的读写：无游标、全量覆盖、同键只留一条、历史增量行不再读。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, name, text):
        f = self.root / "metrics" / "entry-activity.d" / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        return f

    def test_write_snapshot_is_overwrite_and_byte_stable(self):
        rows = [snap_case_row(id="CASE-2", week="2026-W43", selected=1),
                snap_case_row(id="CASE-1", week="2026-W42", resolved=1)]
        ea.write_snapshot(self.root, "d1", rows)
        first = ea.snapshot_file(self.root, "d1").read_text(encoding="utf-8")
        # 第二次只带一行：整体覆盖，不追加旧行
        ea.write_snapshot(self.root, "d1", rows[1:])
        second = ea.snapshot_file(self.root, "d1").read_text(encoding="utf-8")
        self.assertNotIn("CASE-2", second)
        # 同一份行再写一次逐字节一致；行序按 (week, kind, id) 排好
        ea.write_snapshot(self.root, "d1", list(reversed(rows[1:])))
        self.assertEqual(ea.snapshot_file(self.root, "d1").read_text(encoding="utf-8"), second)
        self.assertTrue(second.startswith(ea.SNAPSHOT_HEADER))
        self.assertEqual(len([l for l in second.splitlines() if l.startswith("- ")]), 1)

    def test_write_snapshot_rejects_bad_deployment_name(self):
        with self.assertRaises(ValueError):
            ea.write_snapshot(self.root, "../evil", [snap_case_row()])
        with self.assertRaises(ValueError):
            ea.write_snapshot(self.root, "", [])
        self.assertFalse((self.root / "metrics").exists(), "非法部署名在落盘前就拒绝")

    def test_read_source_takes_week_from_row_and_tags_snapshot(self):
        self.write("deploy-d1.yaml", "- {run: snapshot, deployment: d1, sessions: 1, kind: case, id: CASE-1, "
                                      "week: 2026-W42, selected: 3, loaded: 2, resolved: 0, misdiagnosed: 0, "
                                      "self_resolved: 0, excluded: 0}\n")
        rows, problems = ea.read_source(self.root)
        self.assertEqual(problems, [])
        self.assertEqual(rows[0]["_week"], "2026-W42")
        self.assertIs(rows[0]["_snapshot"], True)
        self.assertEqual(rows[0]["_file"], "deploy-d1.yaml")

    def test_legacy_week_file_only_contributes_baseline_rows(self):
        """旧增量机制的 case/ref/tool 行被快照取代：不读、给迁移提示、文件不动。"""
        f = self.write("2026-W42.yaml", ea.HEADER
                       + ea.format_row(case_row(resolved=1)) + "\n"
                       + ea.format_row(baseline_row(self_resolved=1)) + "\n")
        before = f.read_text(encoding="utf-8")
        notes = []
        rows, problems = ea.read_source(self.root, notes)
        self.assertEqual(problems, [])
        self.assertEqual([r["kind"] for r in rows], ["baseline"])
        self.assertEqual(len(notes), 1)
        self.assertIn("不再读取", notes[0])
        self.assertEqual(f.read_text(encoding="utf-8"), before, "不删用户本地文件")

    def test_snapshot_duplicate_identical_key_kept_once_with_note(self):
        line = ea.format_row(snap_case_row(resolved=1)) + "\n"
        notes = []
        self.write("deploy-d1.yaml", ea.SNAPSHOT_HEADER + line + line)
        rows, problems = ea.read_source(self.root, notes)
        self.assertEqual(problems, [])
        self.assertEqual(len(rows), 1, "union 把两份快照拼在一起时，逐字节相同的行只算一次")
        self.assertTrue(any("逐字节相同" in n for n in notes))

    def test_snapshot_duplicate_key_with_different_content_is_red(self):
        self.write("deploy-d1.yaml", ea.SNAPSHOT_HEADER
                   + ea.format_row(snap_case_row(resolved=1)) + "\n"
                   + ea.format_row(snap_case_row(resolved=2)) + "\n")
        rows, problems = ea.read_source(self.root)
        self.assertEqual(len(rows), 1, "只留第一行；红不红由校验脚本按 problems 判")
        self.assertTrue(any("出现两行且内容不同" in p and "重跑" in p for p in problems), problems)

    def test_snapshot_row_without_week_is_red(self):
        row = {k: v for k, v in snap_case_row().items() if k != "week"}
        self.write("deploy-d1.yaml", ea.SNAPSHOT_HEADER + ea.format_row(row) + "\n")
        rows, problems = ea.read_source(self.root)
        self.assertEqual(rows, [])
        self.assertTrue(any("缺 week" in p for p in problems), problems)

    def test_unknown_filename_shape_is_red(self):
        self.write("notes.yaml", "- {run: snapshot}\n")
        _rows, problems = ea.read_source(self.root)
        self.assertTrue(any("deploy-<部署>.yaml" in p for p in problems), problems)

    def test_snapshot_deployment_of(self):
        self.assertEqual(ea.snapshot_deployment_of("deploy-local-a2.yaml"), "local-a2")
        self.assertIsNone(ea.snapshot_deployment_of("2026-W42.yaml"))
        self.assertIsNone(ea.snapshot_deployment_of("deploy.yaml"))


if __name__ == "__main__":
    unittest.main()
