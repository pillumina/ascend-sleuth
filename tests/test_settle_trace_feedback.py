"""settle_trace_feedback 的口径回归测试（无游标、全量重算）。

护的是学习环的核心口径：**只有 feedback.resolved 计 resolved**；来源 session 自己的
resolve 记 self_resolved、**不计入 resolved**（同一份证据不能数两次）；not_resolved /
partial 计 misdiagnosed；每个 `(session, case)` 只看最后一条有效事件。

**写哪里也是口径的一部分**：计数写进 `metrics/entry-activity.d/deploy-<部署>.yaml` 的
`kind: case` 行，**不再写回案例文件**，也不再读写 `.settle-state.json`。写错地方不会报错——
它只是让计数落在一个没人读的字段上，而读数看起来一切正常。

幂等靠"每次从全部 trace 重算、整体覆盖"：同一份 trace 跑两次文件逐字节一致；改判或撤销直接
体现在重算结果里（旧周归零、新周生效），不写 `-1` 冲销行。这几条各钉一个用例。
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from metrics import entries as ea  # noqa: E402
from metrics.activity import build_snapshot, compute_snapshot  # noqa: E402
import settle_trace_feedback as stf  # noqa: E402

CASE_TMPL = """cases:
  - id: {cid}
    title: "结算测试"
    category: interrupt
{extra}    investigation_quality: medium
    root_cause: x
    fix: y
"""

TRACE_TMPL = """session_id: {sid}
status: {status}
created_at: "2026-09-16T09:00:00+08:00"
trace:
  - role: agent
    action: triage
    namespace: {ns}
  - role: agent
    action: hit
    case: {cid}
  - role: agent
    action: feedback
    case: {cid}
    outcome: {outcome}
"""

RUN = "2026-10-16-0920"


class SettleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.kb = self.root / "knowledge"
        self.traces = self.root / "traces"
        self.kb.mkdir()
        self.traces.mkdir()
        self.state = self.root / ".settle-state.json"
        self._env = os.environ.get("ASCEND_SLEUTH_DEPLOYMENT")
        os.environ["ASCEND_SLEUTH_DEPLOYMENT"] = "test-dep"
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self._env is None:
            os.environ.pop("ASCEND_SLEUTH_DEPLOYMENT", None)
        else:
            os.environ["ASCEND_SLEUTH_DEPLOYMENT"] = self._env

    def write_case(self, cid="SETTLE-1", source_session=None):
        extra = f"    source_session: {source_session}\n" if source_session else ""
        p = self.kb / "inference" / "vllm-ascend" / "interrupt" / f"{cid}.yaml"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(CASE_TMPL.format(cid=cid, extra=extra), encoding="utf-8")
        return p

    def write_trace(self, sid, cid="SETTLE-1", outcome="resolved", status="resolved",
                    ns="inference/vllm-ascend"):
        (self.traces / f"{sid}.yaml").write_text(
            TRACE_TMPL.format(sid=sid, cid=cid, outcome=outcome, status=status, ns=ns),
            encoding="utf-8")

    def append_event(self, sid, text):
        with (self.traces / f"{sid}.yaml").open("a", encoding="utf-8") as fh:
            fh.write(text)

    def snap(self):
        """算一遍快照（不写盘、不读会话日志）。"""
        return compute_snapshot(self.root, self.traces, use_log=False, local_dir=self.root / "local")

    def case_rows(self, cid):
        """某个 case 在快照里的 case 行（按周）。"""
        return [r for r in self.snap().rows if r["kind"] == "case" and r["id"] == cid]

    def counts(self, cid):
        out = {"resolved": 0, "misdiagnosed": 0, "self_resolved": 0}
        for r in self.case_rows(cid):
            for k in out:
                out[k] += int(r.get(k, 0) or 0)
        return out

    @staticmethod
    def assert_no_negative(text):
        """快照行里不得出现负计数（-1 冲销行）；头注里提到 -1 不算。"""
        bad = [line for line in text.splitlines() if line.startswith("- ") and ": -" in line]
        assert not bad, bad

    def run_apply(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = build_snapshot(self.root, self.traces, apply=True, use_log=False,
                                  local_dir=self.root / "local", view="feedback")
        self.assertIn(code, (0, 2))
        return code, buf.getvalue()

    # ---------------------------------------------------------------- 正/负信号
    def test_resolved_from_consumer_counts_resolved(self):
        self.write_case()
        self.write_trace("2026-09-16-10000-consumer")
        self.assertEqual(self.counts("SETTLE-1"), {"resolved": 1, "misdiagnosed": 0, "self_resolved": 0})

    def test_not_resolved_counts_misdiagnosed(self):
        self.write_case()
        self.write_trace("2026-09-16-10001-consumer", outcome="not_resolved")
        self.assertEqual(self.counts("SETTLE-1")["misdiagnosed"], 1)

    def test_partial_counts_misdiagnosed(self):
        self.write_case()
        self.write_trace("2026-09-16-10002-consumer", outcome="partial")
        self.assertEqual(self.counts("SETTLE-1")["misdiagnosed"], 1)

    def test_feedback_lands_in_the_event_week(self):
        """week 锚事件自身时间；没写 at 时退 trace 的 created_at 所在周。"""
        self.write_case()
        self.write_trace("2026-09-16-10003-consumer")
        self.assertEqual([r["week"] for r in self.case_rows("SETTLE-1")], ["2026-W38"])

    # ---------------------------------------------------------------- 跨面条目回报
    def write_entry(self, cid="hw-test-entry", layer="board"):
        p = self.kb / "hardware" / layer / f"{cid}.yaml"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"cases:\n  - id: {cid}\n    title: \"结算测试条目\"\n", encoding="utf-8")
        return p

    def write_trace_with_entries(self, sid, entries, cid="SETTLE-1", outcome="resolved"):
        body = "\n".join(f"    - {{id: {i}, outcome: {o}}}" for i, o in entries)
        (self.traces / f"{sid}.yaml").write_text(
            f"session_id: {sid}\nstatus: resolved\ncreated_at: \"2026-09-16T09:00:00+08:00\"\ntrace:\n"
            f"  - role: agent\n    action: feedback\n    case: {cid}\n"
            f"    outcome: {outcome}\n    entries:\n{body}\n", encoding="utf-8")

    def test_entry_resolved_counts_for_entry(self):
        self.write_case()
        self.write_entry("hw-test-entry")
        self.write_trace_with_entries("2026-09-16-10004-consumer", [("hw-test-entry", "resolved")])
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)
        self.assertEqual(self.counts("hw-test-entry")["resolved"], 1)

    def test_entry_not_applied_is_not_counted(self):
        """读了条目、动作没执行：不计 resolved 也不计误诊（使用次数由轨迹侧记）。"""
        self.write_case()
        self.write_entry("hw-test-entry")
        self.write_trace_with_entries("2026-09-16-10005-consumer", [("hw-test-entry", "not_applied")])
        c = self.counts("hw-test-entry")
        self.assertEqual((c["resolved"], c["misdiagnosed"]), (0, 0))
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1, "case 自己的结论照常计")

    def test_missing_entry_skips_whole_event_until_it_exists(self):
        """任一目标找不到，整条事件不计数；条目落库后重跑即补上——没有"待结算"状态。"""
        self.write_case()
        self.write_trace_with_entries("2026-09-16-10006-consumer", [("hw-not-yet", "resolved")])
        snap = self.snap()
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 0)
        self.assertTrue(any("未在 knowledge/ 找到" in n for n in snap.notes))
        self.write_entry("hw-not-yet")
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)
        self.assertEqual(self.counts("hw-not-yet")["resolved"], 1)

    def test_pending_case_outcome_not_counted_but_entries_are(self):
        """case 的 outcome 停在 pending：case 不计数，条目结果照常落地。"""
        self.write_case()
        self.write_entry("hw-test-entry")
        self.write_trace_with_entries("2026-09-16-10009-consumer",
                                      [("hw-test-entry", "resolved")], outcome="pending")
        self.assertEqual(self.counts("SETTLE-1"), {"resolved": 0, "misdiagnosed": 0, "self_resolved": 0})
        self.assertEqual(self.counts("hw-test-entry")["resolved"], 1)

    def test_invalid_entry_keeps_whole_event_out(self):
        """entries 里有非法项：整条事件不落地并告警，不静默丢。"""
        self.write_case()
        (self.traces / "2026-09-16-10010-consumer.yaml").write_text(
            "session_id: x\nstatus: resolved\ncreated_at: \"2026-09-16T09:00:00+08:00\"\ntrace:\n  - role: agent\n"
            "    action: feedback\n    case: SETTLE-1\n    outcome: resolved\n"
            "    entries:\n    - {id: hw-test-entry, outcome: not_aplied}\n",
            encoding="utf-8")
        snap = self.snap()
        self.assertTrue(any("不合法" in n for n in snap.notes))
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 0)

    # ---------------------------------------------------------------- 自证口径
    def test_source_session_self_resolved_does_not_touch_resolved(self):
        """来源 session 自己的 resolve = 自证：记 self_resolved，resolved 保持不动。"""
        self.write_case(source_session="2026-09-16-10003-author")
        self.write_trace("2026-09-16-10003-author")
        c = self.counts("SETTLE-1")
        self.assertEqual(c["resolved"], 0, "自证不得计入独立解决的计数（同一证据不数两次）")
        self.assertEqual(c["self_resolved"], 1)

    def test_sedimented_case_id_also_marks_self(self):
        """互证的第二条来源：本会话 trace 的 sedimented.case_id 就是那条 case。"""
        self.write_case()
        self.write_trace("2026-09-16-10004-sed")
        self.append_event("2026-09-16-10004-sed", "sedimented: {state: knowledge, case_id: SETTLE-1}\n")
        self.assertEqual(self.counts("SETTLE-1")["self_resolved"], 1)

    def test_consumer_resolved_on_authored_case_still_counts_resolved(self):
        """同一条 case 被别人消费并 resolve → 仍计 resolved（自证只挡产地那一次）。"""
        self.write_case(source_session="2026-09-16-10004-author")
        self.write_trace("2026-09-16-10005-other")
        c = self.counts("SETTLE-1")
        self.assertEqual(c["resolved"], 1)
        self.assertEqual(c["self_resolved"], 0)

    def test_case_file_is_not_touched(self):
        """结算不再改知识条目：案例文件在结算前后逐字节相同。"""
        p = self.write_case()
        before = p.read_text(encoding="utf-8")
        self.write_trace("2026-09-16-10030-consumer")
        self.run_apply()
        self.assertEqual(p.read_text(encoding="utf-8"), before, "计数写进快照，不写回案例")

    def test_row_carries_the_full_case_key_set(self):
        """行必须带齐 case 的全部计数键（含 0）：缺键会被读成「这轮没记」而不是 0。"""
        self.write_case()
        self.write_trace("2026-09-16-10031-consumer")
        row = self.case_rows("SETTLE-1")[0]
        for k in ea.COUNT_KEYS["case"]:
            self.assertIn(k, row, f"快照写出的行缺 {k}")
        self.assertEqual(row["run"], "snapshot")
        self.assertNotIn("checkout", row)

    # ---------------------------------------------------------------- 幂等（无游标）
    def test_running_twice_is_byte_identical(self):
        self.write_case()
        self.write_trace("2026-09-16-10006-consumer")
        first = self.snap().text
        second = self.snap().text
        self.assertEqual(first, second)
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)

    def test_apply_twice_leaves_one_file_and_no_cursor(self):
        """--apply 两次：快照还是那一份、逐字节相同；.settle-state.json 不出现。"""
        self.write_case()
        self.write_trace("2026-09-16-10006-consumer")
        code, _ = self.run_apply()
        self.assertEqual(code, 0)
        f = ea.snapshot_file(self.root, "test-dep")
        first = f.read_text(encoding="utf-8")
        code, out = self.run_apply()
        self.assertEqual(code, 0)
        self.assertEqual(f.read_text(encoding="utf-8"), first)
        self.assertFalse(self.state.exists(), "无游标：不得落 .settle-state.json")
        self.assert_no_negative(first)
        self.assertIn("快照已整体覆盖", out)

    def test_deleting_local_state_does_not_double_count(self):
        """删掉任何本地临时状态再跑：计数不变（没有状态可丢，也就没有翻倍）。"""
        self.write_case()
        self.write_trace("2026-09-16-10006-consumer")
        self.run_apply()
        for p in (self.root / "local").rglob("*") if (self.root / "local").exists() else []:
            if p.is_file():
                p.unlink()
        self.state.write_text(json.dumps({"_trace_feedback": {"x": {}}}), encoding="utf-8")
        code, _ = self.run_apply()
        self.assertEqual(code, 0)
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)
        self.assertTrue(self.state.exists(), "残留游标文件只忽略，不删用户本地文件")

    def test_legacy_cursor_file_is_ignored_not_deleted(self):
        """本地残留旧游标：只打印一行迁移提示，不删、不读。"""
        self.write_case()
        self.write_trace("2026-09-16-10007-consumer")
        self.state.write_text(json.dumps({"_trace_feedback": {"2026-09-16-10007-consumer": {"schema": 3}},
                                          "_s2_feedback": {"keep": True}}), encoding="utf-8")
        hint = stf.legacy_cursor_hint(self.root)
        self.assertIn("_trace_feedback", hint)
        self.assertIn("未删除", hint)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = build_snapshot(self.root, self.traces, apply=True, use_log=False,
                                  local_dir=self.root / "local", view="feedback")
        self.assertEqual(code, 0)
        self.assertTrue(self.state.exists(), "不删用户本地文件")
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["_s2_feedback"], {"keep": True})
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)

    def test_cursor_hint_is_silent_without_stale_sections(self):
        self.assertIsNone(stf.legacy_cursor_hint(self.root))

    def test_same_week_reversal_rewrites_in_place(self):
        """同周改判：resolved 归零、misdiagnosed 记 1；没有 -1 行。"""
        self.write_case()
        self.write_trace("2026-09-16-10007-consumer")
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)
        self.append_event("2026-09-16-10007-consumer",
                          "  - role: agent\n    action: feedback\n    case: SETTLE-1\n    outcome: not_resolved\n")
        self.assertEqual(self.counts("SETTLE-1"), {"resolved": 0, "misdiagnosed": 1, "self_resolved": 0})
        self.assert_no_negative(self.snap().text)

    def test_cross_week_reversal_zeroes_old_week_without_offset_rows(self):
        """跨周改判：旧周归零、新周计 misdiagnosed；不写 -1 冲销行。"""
        self.write_case()
        sid = "2026-10-05-10008-consumer"
        (self.traces / f"{sid}.yaml").write_text(
            "session_id: %s\nstatus: resolved\ncreated_at: \"2026-10-05T09:00:00+08:00\"\ntrace:\n"
            "  - {role: agent, action: feedback, case: SETTLE-1, outcome: resolved, "
            "at: '2026-10-05T09:00:00+08:00'}\n" % sid, encoding="utf-8")
        self.assertEqual([(r["week"], r["resolved"]) for r in self.case_rows("SETTLE-1")], [("2026-W41", 1)])
        self.append_event(sid, "  - {role: agent, action: feedback, case: SETTLE-1, outcome: not_resolved, "
                               "at: '2026-10-20T09:00:00+08:00'}\n")
        rows = self.case_rows("SETTLE-1")
        self.assertEqual([(r["week"], r["resolved"], r["misdiagnosed"]) for r in rows],
                         [("2026-W43", 0, 1)], "旧周不再有行，新周记 1")
        self.assert_no_negative(self.snap().text)

    def test_withdraw_returns_to_zero(self):
        """面板撤销写 pending + panel-retract：最后结论不计数，快照归零。"""
        self.write_case()
        self.write_trace("2026-09-16-10027-consumer")
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)
        self.append_event("2026-09-16-10027-consumer",
                          "  - {role: agent, action: feedback, case: SETTLE-1, outcome: pending, source: panel-retract}\n")
        self.assertEqual(self.counts("SETTLE-1"), {"resolved": 0, "misdiagnosed": 0, "self_resolved": 0})
        for r in self.case_rows("SETTLE-1"):
            self.assertEqual((r["resolved"], r["misdiagnosed"], r["self_resolved"]), (0, 0, 0),
                             "触达行可以留着，三桶必须归零")

    def test_old_pending_event_without_retract_source_is_ignored(self):
        """旧 trace 里无 source 的 pending 事件不是一次结论：不能把 resolved 抹掉。"""
        self.write_case()
        self.write_trace("2026-09-16-10013-consumer")
        self.append_event("2026-09-16-10013-consumer",
                          "  - {role: agent, action: feedback, case: SETTLE-1, outcome: pending}\n")
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)

    def test_rewritten_trace_is_simply_recomputed(self):
        """事件被改写：快照反映现在的 trace（没有游标可对不上，也就没有"拒绝重放"）。"""
        self.write_case()
        self.write_case(cid="SETTLE-OTHER")
        self.write_trace("2026-09-16-10020-consumer")
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)
        self.write_trace("2026-09-16-10020-consumer", cid="SETTLE-OTHER")
        self.assertEqual(self.counts("SETTLE-1"), {"resolved": 0, "misdiagnosed": 0, "self_resolved": 0})
        self.assertEqual(self.counts("SETTLE-OTHER")["resolved"], 1)

    # ---------------------------------------------------------------- dry-run / 写盘
    def test_dry_run_writes_nothing(self):
        self.write_case()
        self.write_trace("2026-09-16-10008-consumer")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = build_snapshot(self.root, self.traces, apply=False, use_log=False,
                                  local_dir=self.root / "local", view="feedback")
        self.assertEqual(code, 0)
        self.assertIn("resolved", buf.getvalue())
        self.assertFalse(ea.snapshot_file(self.root, "test-dep").exists(), "dry-run 不得写快照")
        self.assertFalse((self.root / "local").exists(), "dry-run 不得写本机明细")
        self.assertFalse(self.state.exists())

    def test_empty_snapshot_is_refused_on_apply(self):
        """本地没有任何活动：--apply 不写空快照，明确报错（已有快照保持原样）。"""
        self.write_case()
        f = ea.snapshot_file(self.root, "test-dep")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(ea.SNAPSHOT_HEADER + ea.format_row(
            {"run": "snapshot", "deployment": "test-dep", "sessions": 1, "kind": "case", "id": "SETTLE-1",
             "week": "2026-W38", "selected": 1, "loaded": 0, "resolved": 0, "misdiagnosed": 0,
             "self_resolved": 0, "excluded": 0}) + "\n", encoding="utf-8")
        before = f.read_text(encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = build_snapshot(self.root, self.traces, apply=True, use_log=False,
                                  local_dir=self.root / "local", view="feedback")
        self.assertEqual(code, 2)
        self.assertIn("不写空快照", buf.getvalue())
        self.assertEqual(f.read_text(encoding="utf-8"), before)

    # ---------------------------------------------------------------- 无效输入
    def test_feedback_without_case_field_is_skipped(self):
        """feedback 缺 case → 跳过并告警，不得把它算到任何 case 上。"""
        self.write_case()
        (self.traces / "2026-09-16-10010-consumer.yaml").write_text(
            "session_id: s\nstatus: resolved\ncreated_at: \"2026-09-16T09:00:00+08:00\"\ntrace:\n"
            "  - role: agent\n    action: feedback\n    outcome: resolved\n", encoding="utf-8")
        snap = self.snap()
        self.assertTrue(any("缺 case 字段" in n for n in snap.notes))
        self.assertEqual([r for r in snap.rows if r["id"] == "SETTLE-1" and r["resolved"]], [])

    def test_unknown_case_is_skipped(self):
        self.write_case(cid="SETTLE-1")
        self.write_trace("2026-09-16-10011-consumer", cid="NOT-EXIST")
        snap = self.snap()
        self.assertTrue(any("未在 knowledge/ 找到" in n for n in snap.notes))

    def test_unparseable_trace_does_not_abort_others(self):
        """一条 trace 解析失败不得拖垮整批结算。"""
        self.write_case()
        (self.traces / "bad.yaml").write_text("trace: [\n", encoding="utf-8")
        self.write_trace("2026-09-16-10012-consumer")
        snap = self.snap()
        self.assertTrue(any("解析失败" in n for n in snap.notes))
        self.assertEqual(self.counts("SETTLE-1")["resolved"], 1)

    def test_invalid_deployment_name_is_refused(self):
        """部署名含非法字符：--apply 拒绝写入并说明怎么改。"""
        os.environ["ASCEND_SLEUTH_DEPLOYMENT"] = "bad name/with slash"
        self.write_case()
        self.write_trace("2026-09-16-10012-consumer")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = build_snapshot(self.root, self.traces, apply=True, use_log=False,
                                  local_dir=self.root / "local", view="feedback")
        self.assertEqual(code, 2)
        self.assertIn("部署名非法", buf.getvalue())
        self.assertFalse((self.root / "metrics").exists())


class S2HelpersStillExportedTest(unittest.TestCase):
    """settle_s2_feedback.py 仍从本模块 import 游标辅助：名字不能丢。"""

    def test_names_exist(self):
        self.assertEqual(stf.SETTLE_STATE_REL, Path(".settle-state.json"))
        self.assertTrue(callable(stf.load_cursors))
        self.assertTrue(callable(stf.resolve_default_state))


if __name__ == "__main__":
    unittest.main()
