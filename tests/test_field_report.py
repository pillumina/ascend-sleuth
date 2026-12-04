"""现场读数（field_report）的口径回归测试。

护四件事：
  ① 跨 session / 跨部署的求和是**按分母加权**的，不是把比率平均；
  ② 分母为 0 的比率写 None，不写 0 冒充（与 timeline 同一条约定）；
  ③ 生成物里每台部署只取最新一份报告，周视图是**累计**口径；
  ④ 未登记 / 字段越界 / 比率越界都要报得能让人知道下一步做什么。
"""

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import field_report as fr  # noqa: E402


def metrics(sessions=1, tier2=0, routed=None, misdiag=None, cats=None, fb=None):
    return {
        "sessions_total": sessions,
        "tier2_hit": tier2,
        "routed_accuracy": routed,
        "misdiagnosis_rate": misdiag,
        "by_category_hit": cats or {},
        "feedback_capture": fb or {"resolved": 0, "not_resolved": 0, "partial": 0},
        "trace_completeness": None,
        "triage_miss_classes": {},
        "stop_reasons": {},
    }


def source(dep, stamp, m):
    return {"deployment": dep, "generated_at": stamp, "metrics": fr.normalize_metrics(m),
            "sources": {"traces": "t", "state": "s"}, "_path": f"metrics/field.d/{dep}.yaml"}


ROSTER = [
    {"id": "dep-a", "owner": "alice", "cadence_days": 14, "joined_at": "2026-11-01", "note": None},
    {"id": "dep-b", "owner": "bob", "cadence_days": 7, "joined_at": "2026-11-01", "note": None},
]


class SumTest(unittest.TestCase):
    def test_ratios_are_weighted_by_denominator(self):
        a = metrics(sessions=2, tier2=1, routed={"ok": 1, "total": 1},
                    misdiag={"ok": 0, "total": 1}, cats={"interrupt": {"hit": 1, "total": 2}})
        b = metrics(sessions=3, tier2=2, routed={"ok": 2, "total": 3},
                    misdiag={"ok": 2, "total": 2}, cats={"interrupt": {"hit": 0, "total": 1}})
        got = fr.sum_metrics([a, b])
        self.assertEqual(got["sessions_total"], 5)
        self.assertEqual(got["tier2_hit"], 3)
        self.assertEqual(got["routed_accuracy"], {"ok": 3, "total": 4})
        self.assertEqual(got["misdiagnosis_rate"], {"ok": 2, "total": 3})
        self.assertEqual(got["by_category_hit"]["interrupt"], {"hit": 1, "total": 3})

    def test_zero_denominator_is_none_not_zero(self):
        got = fr.sum_metrics([metrics()])
        self.assertIsNone(got["routed_accuracy"])
        self.assertIsNone(got["misdiagnosis_rate"])
        self.assertIsNone(got["trace_completeness"])

    def test_stop_reasons_are_summed(self):
        a = metrics()
        a["stop_reasons"] = {"halted_ask_user": 1}
        b = metrics()
        b["stop_reasons"] = {"halted_ask_user": 2, "resolved_confirmed": 1}
        got = fr.sum_metrics([a, b])
        self.assertEqual(got["stop_reasons"], {"halted_ask_user": 3, "resolved_confirmed": 1})


class NormalizeTest(unittest.TestCase):
    def test_identifier_fields_are_dropped(self):
        got = fr.normalize_metrics({
            "sessions_total": 1, "reference_detail": {"R-1": {"hits": 9}},
            "triage_miss_sessions": {"lexical_gap": ["s1"]}, "unknown": 1,
        })
        self.assertNotIn("reference_detail", got)
        self.assertNotIn("triage_miss_sessions", got)
        self.assertNotIn("unknown", got)

    def test_malformed_ratio_is_dropped(self):
        got = fr.normalize_metrics({"routed_accuracy": {"ok": 3, "total": 2}})
        self.assertIsNone(got["routed_accuracy"])


class BuildViewTest(unittest.TestCase):
    def test_latest_per_deployment_and_cumulative_weeks(self):
        a1 = source("dep-a", "2026-12-01T10:00:00+08:00", metrics(sessions=1, tier2=1))
        a2 = source("dep-a", "2026-12-03T10:00:00+08:00", metrics(sessions=2, tier2=1))
        b1 = source("dep-b", "2026-12-08T10:00:00+08:00", metrics(sessions=3, tier2=2))
        view, errors = fr.build_view([a1, a2, b1], ROSTER)
        self.assertEqual(errors, [])
        deps = {d["id"]: d for d in view["deployments"]}
        self.assertEqual(deps["dep-a"]["sessions_total"], 2)     # 取最新一份，不相加
        self.assertEqual(deps["dep-a"]["last_report"], "2026-12-03T10:00:00+08:00")
        self.assertEqual(view["as_of"], "2026-12-08T10:00:00+08:00")
        weeks = {w["week"]: w for w in view["weeks"]}
        self.assertEqual(len(weeks), 2)                          # 12-01 与 12-03 同周（W49），12-08 是 W50
        self.assertIn("2026-W49", weeks)
        self.assertIn("2026-W50", weeks)
        self.assertEqual(weeks["2026-W49"]["sessions_total"], 2)  # 当周结束前只有 dep-a 的 2 单
        self.assertEqual(weeks["2026-W50"]["sessions_total"], 5)  # 累计：dep-a 2 + dep-b 3
        self.assertEqual(weeks["2026-W50"]["deployments"], ["dep-a", "dep-b"])

    def test_earlier_report_is_not_dropped_by_a_later_one(self):
        """周视图取"截至当周末的最新一份"，不是只看全局最新。

        反例：dep-a 在 W49 与 W50 各一份，只看最新会让 W49 少掉 dep-a 的整份报告。
        """
        roster = [{"id": "dep-a", "owner": "a", "cadence_days": 14, "joined_at": None, "note": None},
                  {"id": "dep-b", "owner": "b", "cadence_days": 14, "joined_at": None, "note": None}]
        docs = [source("dep-a", "2026-12-01T10:00:00+08:00", metrics(sessions=1)),
                source("dep-b", "2026-12-03T10:00:00+08:00", metrics(sessions=3)),
                source("dep-a", "2026-12-10T10:00:00+08:00", metrics(sessions=2))]
        view, errors = fr.build_view(docs, roster)
        self.assertEqual(errors, [])
        weeks = {w["week"]: w for w in view["weeks"]}
        self.assertEqual(weeks["2026-W49"]["sessions_total"], 4)   # 1 + 3，不是只剩 dep-b 的 3
        self.assertEqual(weeks["2026-W49"]["deployments"], ["dep-a", "dep-b"])
        self.assertEqual(weeks["2026-W50"]["sessions_total"], 5)   # 2 + 3

    def test_entry_sections_are_summed_across_deployments(self):
        a = source("dep-a", "2026-12-01T10:00:00+08:00", metrics())
        a["entries"] = {"CASE-1": {"selected": 2, "loaded": 2, "resolved": 1, "misdiagnosed": 1,
                                   "case_error": 1, "execution_error": 0, "unattributed": 0,
                                   "attribution_conflict": 0, "last_bad_week": "2026-W49"}}
        a["references"] = {"ref-one": {"lookups": 3, "hit": 3, "miss": 0, "skipped": 0,
                                       "fix_basis": 1, "last_bad_week": "2026-W49"}}
        b = source("dep-b", "2026-12-02T10:00:00+08:00", metrics())
        b["entries"] = {"CASE-1": {"selected": 1, "loaded": 1, "resolved": 0, "misdiagnosed": 1,
                                   "case_error": 0, "execution_error": 1, "unattributed": 0,
                                   "attribution_conflict": 0, "last_bad_week": "2026-W50"}}
        view, errors = fr.build_view([a, b], ROSTER,
                                     case_meta_map={"CASE-1": {"title": "示例", "category": "interrupt"}})
        self.assertEqual(errors, [])
        entry = view["entries"][0]
        self.assertEqual(entry["id"], "CASE-1")
        self.assertEqual((entry["selected"], entry["misdiagnosed"]), (3, 2))
        self.assertEqual((entry["case_error"], entry["execution_error"]), (1, 1))
        self.assertEqual(entry["deployments"], 2)
        self.assertEqual(entry["last_bad_week"], "2026-W50")
        self.assertEqual(entry["title"], "示例")
        self.assertEqual(entry["category"], "interrupt")
        self.assertEqual(view["references"][0]["fix_basis"], 1)
        self.assertEqual(view["review_window_days"], 90)

    def test_bad_entry_with_zero_misdiagnosis_is_rejected(self):
        doc = source("dep-a", "2026-12-01T10:00:00+08:00", metrics())
        doc["entries"] = {"CASE-1": {"selected": 1, "loaded": 1, "resolved": 1, "misdiagnosed": 0,
                                     "case_error": 0, "execution_error": 0, "unattributed": 0,
                                     "attribution_conflict": 0, "last_bad_week": None}}
        errors = fr.validate_source(doc)
        self.assertTrue(any("只收 misdiagnosed>0" in e for e in errors))

    def test_entries_come_from_the_latest_report_per_deployment(self):
        a1 = source("dep-a", "2026-12-01T10:00:00+08:00", metrics())
        a1["entries"] = {"CASE-1": {"selected": 1, "loaded": 1, "resolved": 0, "misdiagnosed": 1,
                                    "case_error": 1, "execution_error": 0, "unattributed": 0,
                                    "attribution_conflict": 0, "last_bad_week": "2026-W49"}}
        a2 = source("dep-a", "2026-12-03T10:00:00+08:00", metrics())
        a2["entries"] = {"CASE-1": {"selected": 2, "loaded": 2, "resolved": 1, "misdiagnosed": 1,
                                    "case_error": 1, "execution_error": 0, "unattributed": 0,
                                    "attribution_conflict": 0, "last_bad_week": "2026-W49"}}
        view, errors = fr.build_view([a1, a2], ROSTER)
        self.assertEqual(errors, [])
        entry = view["entries"][0]
        self.assertEqual(entry["selected"], 2)      # 不是 1 + 2 = 3：每份报告本身是累计
        self.assertEqual(entry["misdiagnosed"], 1)
        self.assertEqual(entry["deployments"], 1)

    def test_unregistered_deployment_is_an_error(self):
        view, errors = fr.build_view([source("ghost-1", "2026-12-01T10:00:00+08:00", metrics())],
                                     ROSTER)
        self.assertIsNone(view)
        self.assertTrue(any("没有在 metrics/deployments.yaml 登记" in e for e in errors))

    def test_skipped_traces_are_carried_per_deployment_and_week(self):
        doc = source("dep-a", "2026-12-01T10:00:00+08:00", metrics(sessions=1))
        doc["skipped_traces"] = 2
        view, errors = fr.build_view([doc], ROSTER)
        self.assertEqual(errors, [])
        self.assertEqual(view["deployments"][0]["skipped_traces"], 2)
        self.assertEqual(view["weeks"][0]["skipped_traces"], 2)

    def test_left_at_is_kept_in_the_view(self):
        roster = [{"id": "dep-a", "owner": "a", "cadence_days": 14, "joined_at": "2026-11-01",
                   "left_at": "2026-11-20", "note": None}]
        view, errors = fr.build_view([], roster)
        self.assertEqual(errors, [])
        self.assertEqual(view["deployments"][0]["left_at"], "2026-11-20")

    def test_roster_entry_without_report_is_still_listed(self):
        view, errors = fr.build_view([], ROSTER)
        self.assertEqual(errors, [])
        self.assertEqual([d["id"] for d in view["deployments"]], ["dep-a", "dep-b"])
        self.assertIsNone(view["deployments"][0]["last_report"])
        self.assertEqual(view["weeks"], [])

    def test_source_validation_catches_shape_drift(self):
        doc = source("dep-a", "2026-12-01T10:00:00+08:00", metrics())
        doc["metrics"]["routed_accuracy"] = {"ok": 2, "total": 1}
        doc["extra"] = True
        errors = fr.validate_source(doc)
        self.assertTrue(any("routed_accuracy" in e for e in errors))
        self.assertTrue(any("白名单外的顶层字段" in e for e in errors))


class EntrySectionsTest(unittest.TestCase):
    """源行 → 报告的条目段：只收坏条目、带分母与归因、旧行归入未归因。"""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "metrics" / "entry-activity.d").mkdir(parents=True)
        self.path = self.root / "metrics" / "entry-activity.d" / "2026-W49.yaml"

    def tearDown(self):
        self.tmp.cleanup()

    def write_rows(self, rows):
        self.path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    def test_only_bad_entries_are_kept_with_denominators(self):
        self.write_rows([
            "- {run: 2026-12-01-1000, deployment: dep-a, checkout: a, kb_rev: a, sessions: 2, kind: case, id: CASE-1, selected: 3, loaded: 2, resolved: 1, misdiagnosed: 1, self_resolved: 0, excluded: 0, case_error: 1, execution_error: 0, unattributed: 0, attribution_conflict: 0}",
            "- {run: 2026-12-01-1000, deployment: dep-a, checkout: a, kb_rev: a, sessions: 2, kind: case, id: CASE-2, selected: 1, loaded: 1, resolved: 1, misdiagnosed: 0, self_resolved: 0, excluded: 0, case_error: 0, execution_error: 0, unattributed: 0, attribution_conflict: 0}",
            "- {run: 2026-12-01-1000, deployment: dep-a, checkout: a, kb_rev: a, sessions: 1, kind: ref, id: ref-one, lookups: 3, hit: 3, miss: 0, skipped: 0, fix_basis: 1}",
            "- {run: 2026-12-01-1000, deployment: dep-b, checkout: b, kb_rev: b, sessions: 1, kind: case, id: CASE-1, selected: 9, loaded: 9, resolved: 0, misdiagnosed: 9, self_resolved: 0, excluded: 0, case_error: 9, execution_error: 0, unattributed: 0, attribution_conflict: 0}",
        ])
        attribution = {"cases": {"CASE-1": {"case_error": 1, "execution_error": 0,
                                            "attribution_conflict": 0, "last_week": "2026-W49"}},
                       "refs": {"ref-one": {"fix_basis": 1, "last_week": "2026-W49"}}}
        entries, refs = fr.entry_sections(self.root, "dep-a", attribution)
        self.assertNotIn("CASE-2", entries)                 # 好条目不进报告
        self.assertEqual(entries["CASE-1"]["misdiagnosed"], 1)
        self.assertEqual(entries["CASE-1"]["selected"], 3)
        self.assertEqual(entries["CASE-1"]["case_error"], 1)
        self.assertEqual(entries["CASE-1"]["unattributed"], 0)
        self.assertEqual(entries["CASE-1"]["last_bad_week"], "2026-W49")
        self.assertEqual(refs["ref-one"]["fix_basis"], 1)

    def test_last_bad_week_takes_the_later_of_row_and_attribution(self):
        self.write_rows([
            "- {run: 2026-12-01-1000, deployment: dep-a, checkout: a, kb_rev: a, sessions: 1, kind: case, id: CASE-1, selected: 1, loaded: 1, resolved: 0, misdiagnosed: 1, self_resolved: 0, excluded: 0}",
        ])
        entries, _refs = fr.entry_sections(
            self.root, "dep-a",
            {"cases": {"CASE-1": {"case_error": 1, "execution_error": 0,
                                  "attribution_conflict": 0, "last_week": "2026-W50"}}})
        self.assertEqual(entries["CASE-1"]["last_bad_week"], "2026-W50")

    def test_legacy_row_without_attribution_is_unattributed(self):
        # 2026-12-04 之前写下的行没有归因字段；读取时归入 unattributed，不猜成 case_error。
        self.write_rows([
            "- {run: 2026-10-01-1000, deployment: dep-a, checkout: a, kb_rev: a, sessions: 1, kind: case, id: CASE-1, selected: 1, loaded: 1, resolved: 0, misdiagnosed: 1, self_resolved: 0, excluded: 0}",
        ])
        entries, _refs = fr.entry_sections(self.root, "dep-a", {})
        self.assertEqual(entries["CASE-1"]["unattributed"], 1)
        self.assertEqual(entries["CASE-1"]["case_error"], 0)


class RosterTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "metrics").mkdir()
        self.path = self.root / "metrics" / "deployments.yaml"

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_owner_is_an_error(self):
        self.path.write_text(
            "deployments:\n  - id: dep-a\n    cadence_days: 14\n", encoding="utf-8")
        entries, errors = fr.load_roster(self.root)
        self.assertEqual(entries, [])
        self.assertTrue(any("缺 owner" in e for e in errors))

    def test_duplicate_id_is_an_error(self):
        self.path.write_text(
            "deployments:\n"
            "  - id: dep-a\n    owner: a\n"
            "  - id: dep-a\n    owner: b\n", encoding="utf-8")
        entries, errors = fr.load_roster(self.root)
        self.assertTrue(any("重复" in e for e in errors))

    def test_auto_registration_appends_one_line_and_is_idempotent(self):
        self.path.write_text("deployments: []\n", encoding="utf-8")
        added = fr.register_deployment(self.root, "dep-x", "alice", today=date(2026, 12, 4))
        self.assertTrue(added)
        added_again = fr.register_deployment(self.root, "dep-x", "alice", today=date(2026, 12, 4))
        self.assertFalse(added_again)
        entries, errors = fr.load_roster(self.root)
        self.assertEqual(errors, [])
        self.assertEqual([e["id"] for e in entries], ["dep-x"])
        self.assertEqual(entries[0]["owner"], "alice")
        self.assertIn("deployments:", self.path.read_text(encoding="utf-8"))
        self.assertNotIn("deployments: []", self.path.read_text(encoding="utf-8"))

    def test_auto_registration_normalizes_block_entries(self):
        self.path.write_text(
            "deployments:\n"
            "  - id: dep-a\n    owner: a\n    cadence_days: 14\n", encoding="utf-8")
        added = fr.register_deployment(self.root, "dep-b", "b", today=date(2026, 12, 4))
        self.assertTrue(added)
        entries, errors = fr.load_roster(self.root)
        self.assertEqual(errors, [])
        self.assertEqual([e["id"] for e in entries], ["dep-a", "dep-b"])

    def test_auto_registration_refuses_a_malformed_roster(self):
        original = "deployments:\n  - id: old-dep\n    owner: [\n"
        self.path.write_text(original, encoding="utf-8")
        with self.assertRaises(ValueError):
            fr.register_deployment(self.root, "new-dep", "alice")
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_auto_registration_refuses_a_row_without_owner(self):
        original = "deployments:\n  - id: old-dep\n    cadence_days: 14\n"
        self.path.write_text(original, encoding="utf-8")
        with self.assertRaises(ValueError):
            fr.register_deployment(self.root, "new-dep", "alice")
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_auto_registration_refuses_a_nonempty_inline_list(self):
        original = "deployments: [{id: old-dep, owner: a, cadence_days: 14}]\n"
        self.path.write_text(original, encoding="utf-8")
        with self.assertRaises(ValueError):
            fr.register_deployment(self.root, "new-dep", "alice")
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_inline_comment_on_empty_section_is_supported(self):
        self.path.write_text("deployments: []  # 自动追加\n", encoding="utf-8")
        self.assertTrue(fr.register_deployment(self.root, "dep-x", "alice"))
        entries, errors = fr.load_roster(self.root)
        self.assertEqual(errors, [])
        self.assertEqual([e["id"] for e in entries], ["dep-x"])

    def test_empty_section_is_legal(self):
        self.path.write_text("deployments:\n# 还没有部署\n", encoding="utf-8")
        entries, errors = fr.load_roster(self.root)
        self.assertEqual((entries, errors), ([], []))

    def test_empty_roster_is_legal(self):
        self.path.write_text("deployments: []\n", encoding="utf-8")
        entries, errors = fr.load_roster(self.root)
        self.assertEqual((entries, errors), ([], []))


class RenderTest(unittest.TestCase):
    def test_generated_header_and_stable_order(self):
        view = {"schema": fr.SCHEMA, "as_of": None, "deployments": [], "weeks": []}
        text = fr.render_view(view)
        self.assertIn("GENERATED by scripts/build_field.py", text)
        self.assertLess(text.index("as_of:"), text.index("deployments:"))
        self.assertLess(text.index("deployments:"), text.index("weeks:"))

    def test_items_are_one_line_flow_maps(self):
        """面板的解析器逐行读；条目压成行内流映射，不依赖缩进状态机。"""
        view = {"schema": fr.SCHEMA, "as_of": "2026-12-03T10:00:00+08:00",
                "deployments": [{"id": "dep-a", "sessions_total": 2,
                                 "routed_accuracy": {"ok": 1, "total": 1}}],
                "weeks": [{"week": "2026-W49", "deployments": ["dep-a"], "sessions_total": 2}]}
        text = fr.render_view(view)
        item_lines = [l for l in text.splitlines() if l.startswith("  - ")]
        self.assertEqual(len(item_lines), 2)
        for line in item_lines:
            self.assertTrue(line.strip().startswith("- {"))
        self.assertIn("routed_accuracy: {ok: 1, total: 1}", text)
        self.assertIn("deployments: [dep-a]", text)


if __name__ == "__main__":
    unittest.main()
