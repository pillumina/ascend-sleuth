"""trace_entry_activity 的口径回归：轨迹 → 触达计数，会话日志 → 工具分布与账单，快照 → 全量覆盖。

三件事值得单测，因为它们的失效都不报错：
  ① **触达口径**：被选中（进候选集）、被加载（读了正文）、被排除是三种不同的触达，
     混成一个数就看不出「检索到了但每次都排除」这条信号；
  ② **无游标全量重算**：快照每次从本地全部 trace 重算、整体覆盖——同一份 trace 跑两次逐字节
     一致，轨迹追加事件后重跑直接体现为新的全量值，不按「处理过一次就跳过」也不写增量；
  ③ **先验 id 归一**：schema 要求写词条 id，历史 trace 里有写文件路径的；不归一就会
     在记录里生出一条 id 是路径的假条目（面板上按 id 点不进任何词条）。
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from metrics import entries as ea  # noqa: E402
from metrics.activity import build_snapshot, compute_snapshot  # noqa: E402
import trace_entry_activity as tea  # noqa: E402

TRACE = {
    "session_id": "2026-10-16-12000-demo",
    "harness_session": "demo-sid",
    "status": "resolved",
    "created_at": "2026-10-16T12:00:00+08:00",
    "updated_at": "2026-10-16T13:00:00+08:00",
    "detected_framework": "vllm-ascend",
    "detected_platform": "A2-910B",
    "detected_category": "interrupt",
    "excluded_cases": ["CASE-EX"],
    "feedback": {"case": "CASE-A", "outcome": "resolved", "confirmed_at": "2026-10-16"},
    "sedimented": {"state": "knowledge", "case_id": "CASE-A"},
    "trace": [
        {"role": "agent", "step": 1, "action": "triage", "routed": ["inference/vllm-ascend", "common"]},
        {"role": "agent", "step": 3, "action": "load_index", "namespaces": ["inference/vllm-ascend"],
         "n_cases": 85},
        {"role": "agent", "step": 3, "action": "hit", "case": "CASE-HIT"},
        {"role": "agent", "step": 3, "action": "load_full", "candidates": ["CASE-HIT", "CASE-B"]},
        {"role": "agent", "step": 3, "action": "quickly_check", "case": "CASE-HIT", "result": "match"},
        {"role": "agent", "step": 3, "action": "quickly_check", "case": "CASE-B", "result": "mismatch"},
        {"role": "agent", "step": 2, "action": "reference_lookup", "ref_id": "ref-one",
         "purpose": "signature", "outcome": "hit"},
        {"role": "agent", "step": 2, "action": "reference_lookup",
         "ref_ids": ["ref-two", "ref-three"], "purpose": "background", "outcome": "miss"},
        {"role": "agent", "step": 4, "action": "reference_lookup", "ref_id": "ref-no-outcome",
         "purpose": "fix"},
        {"role": "agent", "step": 6, "action": "feedback", "case": "CASE-A", "outcome": "resolved"},
    ],
}

SESSION_LOG = "\n".join([
    json.dumps({"type": "assistant/message", "data": {
        "turn": 1, "step": 1,
        "usage": {"inputTokens": 100, "cacheReadTokens": 10, "cacheWriteTokens": 5,
                  "outputTokens": 20}}}),
    json.dumps({"type": "tool/call", "time": 1000, "data": {
        "turn": 1, "step": 1, "callId": "c1", "name": "read", "arguments": '{"file_path": "/x/y.yaml"}'}}),
    json.dumps({"type": "tool/result", "time": 1100, "data": {"message": {
        "source": {"kind": "tool", "callId": "c1"},
        "content": [{"type": "tool-result", "content": [{"type": "text", "text": "ok"}]}]}}}),
    json.dumps({"type": "tool/call", "time": 2000, "data": {
        "turn": 1, "step": 1, "callId": "c2", "name": "grep", "arguments": '{"pattern": "507014"}'}}),
    json.dumps({"type": "tool/result", "time": 2300, "data": {
        "message": {"source": {"kind": "tool", "callId": "c2"},
                    "content": [{"type": "tool-result", "content": [{"type": "text", "text": "err"}],
                                 "isError": True}]},
        "error": {"name": "TimeoutError", "code": "TIMEOUT"}}}),
])


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.traces = self.root / "traces"
        self.traces.mkdir()
        self.sessions = self.root / "sessions"
        (self.sessions / "ws" / "demo-sid").mkdir(parents=True)
        (self.sessions / "ws" / "demo-sid" / "session.jsonl.zstd").write_text(
            SESSION_LOG, encoding="utf-8")
        self.local = self.root / "metrics" / "entry-activity.local"
        os.environ["ASCEND_SLEUTH_DEPLOYMENT"] = "test-dep"
        self.addCleanup(lambda: os.environ.pop("ASCEND_SLEUTH_DEPLOYMENT", None))
        self.write_lib()

    def write_lib(self, cases=("CASE-A", "CASE-B", "CASE-HIT", "CASE-EX"),
                  refs=("ref-one", "ref-two", "ref-three", "ref-no-outcome")):
        for cid in cases:
            p = self.root / "knowledge" / "inference" / "vllm-ascend" / "interrupt" / f"{cid}.yaml"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"cases:\n  - id: {cid}\n    category: interrupt\n"
                         "    investigation_quality: medium\n", encoding="utf-8")
        for rid in refs:
            p = self.root / "references" / "errors" / f"{rid}.yaml"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"id: {rid}\ntype: error-code\nstatus: active\n", encoding="utf-8")

    def write_trace(self, doc=None):
        d = doc or TRACE
        (self.traces / f"{d['session_id']}.yaml").write_text(
            yaml.safe_dump(d, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def run_code(self, **kw):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = build_snapshot(self.root, self.traces, kw.pop("sessions_root", self.sessions),
                                  local_dir=self.local, **kw)
        return code, buf.getvalue()

    def run_summarize(self, apply=False, sessions_root=None, use_log=True, local_only=False,
                      session_ids=None):
        code, out = self.run_code(apply=apply, sessions_root=sessions_root or self.sessions,
                                  use_log=use_log, local_only=local_only, session_ids=session_ids)
        self.assertEqual(code, 0, out)
        return out

    def snap(self, use_log=True, session_ids=None):
        return compute_snapshot(self.root, self.traces, self.sessions, use_log=use_log,
                                local_dir=self.local, session_ids=session_ids)

    def rows(self):
        return ea.read_source(self.root)[0]

    def snapshot_text(self):
        return ea.snapshot_file(self.root, "test-dep").read_text(encoding="utf-8")


class FactsTest(Fixture):
    def test_selected_loaded_excluded_are_three_different_things(self):
        facts = tea.trace_facts(TRACE)
        self.assertEqual(facts["cases"]["CASE-HIT"]["selected"], 3)
        self.assertEqual(facts["cases"]["CASE-HIT"]["loaded"], 2)
        self.assertEqual(facts["cases"]["CASE-B"]["selected"], 2)
        self.assertEqual(facts["cases"]["CASE-B"]["loaded"], 2)
        self.assertEqual(facts["cases"]["CASE-EX"]["excluded"], 1)
        self.assertEqual(facts["cases"]["CASE-EX"]["selected"], 0)

    def test_miss_event_excluded_cases_counted_once(self):
        """`miss` 事件带 `excluded_cases` 只计一次（同一事件曾被通用循环与 miss 分支各计一遍）。"""
        facts = tea.trace_facts({"trace": [
            {"role": "agent", "action": "miss", "excluded_cases": ["CASE-X", "CASE-Y"]}]})
        self.assertEqual(facts["cases"]["CASE-X"]["excluded"], 1)
        self.assertEqual(facts["cases"]["CASE-Y"]["excluded"], 1)

    def test_top_level_rollup_is_not_counted_twice(self):
        """顶层 `excluded_cases` 是这一单的汇总，与事件里的同名列表是同一个事实，只计一次。"""
        facts = tea.trace_facts({"excluded_cases": ["CASE-X"], "trace": [
            {"role": "agent", "action": "miss", "excluded_cases": ["CASE-X"]}]})
        self.assertEqual(facts["cases"]["CASE-X"]["excluded"], 1)

    def test_two_separate_exclusions_count_twice(self):
        """两次各自排除同一个候选 = 两次触达，计 2。"""
        facts = tea.trace_facts({"trace": [
            {"role": "agent", "action": "miss", "excluded_cases": ["CASE-X"]},
            {"role": "agent", "action": "miss", "excluded_cases": ["CASE-X"]}]})
        self.assertEqual(facts["cases"]["CASE-X"]["excluded"], 2)

    def test_one_event_counting_both_candidate_fields_counts_once(self):
        """同一事件同时写 `candidates` 与 `considered_candidates` 时按集合算（后者是超集）。"""
        facts = tea.trace_facts({"trace": [{"role": "agent", "action": "load_full",
                                            "candidates": ["C"], "considered_candidates": ["C", "D"]}]})
        self.assertEqual(facts["cases"]["C"]["selected"], 1)
        self.assertEqual(facts["cases"]["C"]["loaded"], 1)
        self.assertEqual(facts["cases"]["D"]["selected"], 1)
        self.assertEqual(facts["cases"]["D"]["loaded"], 0, "D 只是被看过，没取全文")

    def test_route_and_hit_case(self):
        facts = tea.trace_facts(TRACE)
        self.assertEqual(facts["routed"], "inference/vllm-ascend", "common 不是路由目标")
        self.assertEqual(facts["hit_case"], "CASE-HIT")

    def test_reference_three_states_and_unrecorded_outcome(self):
        facts = tea.trace_facts(TRACE)
        self.assertEqual(facts["refs"]["ref-one"], {"lookups": 1, "hit": 1, "miss": 0, "skipped": 0,
                                                    "purpose": {"signature": 1}})
        self.assertEqual(facts["refs"]["ref-two"]["lookups"], 1)
        self.assertEqual(facts["refs"]["ref-two"]["miss"], 1)
        # 没写 outcome 的事件：算查过，但不落进三态——差值就是记账缺口的读数
        self.assertEqual(facts["refs"]["ref-no-outcome"]["lookups"], 1)
        self.assertEqual(sum(facts["refs"]["ref-no-outcome"][k] for k in ("hit", "miss", "skipped")), 0)

    def test_cross_domain_lookup_is_not_counted_as_reference(self):
        """跨面读取读的是知识层条目：不建 ref 行，也不进 ref_ids。

        进了 ref_ids 会被 normalize 报成「归不到任何词条 id」，让例行整理多出无意义的告警。
        """
        facts = tea.trace_facts({"trace": [
            {"role": "agent", "action": "reference_lookup", "ref_id": "ref-normal",
             "purpose": "fix", "outcome": "hit"},
            {"role": "agent", "action": "reference_lookup", "ref_id": "hw-drvfw-mismatch",
             "purpose": "cross_domain", "outcome": "hit"},
        ]})
        self.assertEqual(list(facts["refs"]), ["ref-normal"])
        self.assertEqual(facts["ref_ids"], ["ref-normal"])
        # 但它是**条目的使用记录**：读一次正文记一次 loaded，硬件健康检查读这一行
        self.assertEqual(facts["cases"]["hw-drvfw-mismatch"]["loaded"], 1)
        self.assertEqual(facts["cases"]["hw-drvfw-mismatch"]["selected"], 1)

    def test_strength_self_report_when_source_session_settled_it(self):
        facts = tea.trace_facts(TRACE)
        facts["case_verification_source"] = None
        self.assertTrue(tea.is_self_resolve(TRACE["session_id"], facts))
        self.assertEqual(tea.strength_of(facts, True), "self-report")

    def test_strength_falls_back_to_investigation(self):
        facts = tea.trace_facts(TRACE)
        self.assertEqual(tea.strength_of(facts, False), "investigation")


class SessionLogTest(Fixture):
    def test_tokens_are_summed_by_turn_step(self):
        log, why = tea.read_session_log(
            self.sessions / "ws" / "demo-sid" / "session.jsonl.zstd")
        self.assertIsNone(why)
        self.assertEqual(log["tokens"], {"uncached": 100, "cache_read": 10,
                                         "cache_write": 5, "out": 20})

    def test_tool_latency_and_error_are_recorded(self):
        log, _ = tea.read_session_log(
            self.sessions / "ws" / "demo-sid" / "session.jsonl.zstd")
        by = {c["tool"]: c for c in log["tool_calls"]}
        self.assertEqual(by["read"]["ms"], 100)
        self.assertTrue(by["read"]["ok"])
        self.assertEqual(by["grep"]["ms"], 300)
        self.assertFalse(by["grep"]["ok"])
        self.assertEqual(by["grep"]["error"], "TimeoutError")
        self.assertEqual(log["tools"]["grep"]["timeouts"], 1, "错误名带 timeout 的另计超时")

    def test_tool_totals_follow_the_log_without_doubling(self):
        """会话日志增长后重跑：快照是全量值（调用 2、错误 1），不是把两轮相加。"""
        self.write_trace()
        self.run_summarize(apply=True)
        first = [r for r in self.rows() if r["kind"] == "tool" and r["id"] == "grep"][0]
        self.assertEqual((first["calls"], first["errors"]), (1, 1))
        # 追加一次无错误的调用：日志变了，错误数没变
        log = self.sessions / "ws" / "demo-sid" / "session.jsonl.zstd"
        log.write_text(SESSION_LOG + "\n" + "\n".join([
            json.dumps({"type": "tool/call", "time": 5000,
                        "data": {"turn": 1, "step": 3, "callId": "c4", "name": "grep",
                                 "arguments": '{"pattern": "x"}'}}),
            json.dumps({"type": "tool/result", "time": 5100,
                        "data": {"message": {"source": {"kind": "tool", "callId": "c4"},
                                             "content": [{"type": "tool-result",
                                                          "content": [{"type": "text", "text": "ok"}]}]}}}),
        ]), encoding="utf-8")
        self.run_summarize(apply=True)
        rows = [r for r in self.rows() if r["kind"] == "tool" and r["id"] == "grep"]
        self.assertEqual(len(rows), 1, "一个 (week, tool) 只有一行")
        self.assertEqual((rows[0]["calls"], rows[0]["errors"], rows[0]["timeouts"]), (2, 1, 1),
                         "全量值：两次调用、一次错误、一次超时")

    def test_args_summary_keeps_only_the_identifying_bit(self):
        log, _ = tea.read_session_log(
            self.sessions / "ws" / "demo-sid" / "session.jsonl.zstd")
        by = {c["tool"]: c for c in log["tool_calls"]}
        self.assertEqual(by["read"]["args"], "/x/y.yaml")
        self.assertEqual(by["grep"]["args"], "507014")


class StepCostTest(Fixture):
    """每步成本：靠 `ts` 切窗口把会话日志折进诊断步。"""

    def test_no_ts_means_no_guess(self):
        """轨迹没有 ts → 返回 None（面板显示「本次没记」），不按顺序猜。"""
        log, _ = tea.read_session_log(self.sessions / "ws" / "demo-sid" / "session.jsonl.zstd")
        self.assertIsNone(tea.step_cost([{"step": 1}, {"step": 2}], log))

    def test_one_timestamped_step_is_not_enough(self):
        log, _ = tea.read_session_log(self.sessions / "ws" / "demo-sid" / "session.jsonl.zstd")
        self.assertIsNone(tea.step_cost([{"step": 1, "ts": 1000}], log))

    def test_calls_and_tokens_are_folded_into_their_window(self):
        log = {
            "tool_calls": [
                {"tool": "read", "t": 1000, "ms": 100, "step": 1},
                {"tool": "grep", "t": 2500, "ms": 300, "step": 1},
                {"tool": "bash", "t": 4000, "ms": 50, "step": 2},
            ],
            "usage_points": [
                {"t": 1100, "uncached": 10, "cache_read": 5, "cache_write": 0, "out": 2},
                {"t": 2600, "uncached": 7, "cache_read": 3, "cache_write": 0, "out": 1},
                {"t": 4100, "uncached": 1, "cache_read": 0, "cache_write": 0, "out": 9},
            ],
        }
        trace = [{"step": 1, "ts": 900}, {"step": 2, "ts": 3000}]
        out = {r["step"]: r for r in tea.step_cost(trace, log)}
        self.assertEqual((out[1]["calls"], out[1]["ms"]), (2, 400))
        self.assertEqual((out[2]["calls"], out[2]["ms"]), (1, 50))
        self.assertEqual(out[1]["tokens"]["uncached"], 17)
        self.assertEqual(out[2]["tokens"]["out"], 9)
        self.assertEqual(out[1]["tools"], ["grep", "read"])

    def test_ts_accepts_epoch_ms_seconds_and_iso(self):
        self.assertEqual(tea._epoch_ms(1792222333444), 1792222333444)
        self.assertEqual(tea._epoch_ms(1792222333.444), 1792222333444)
        self.assertEqual(tea._epoch_ms("1970-01-01T00:00:01+00:00"), 1000)
        self.assertIsNone(tea._epoch_ms("刚刚"))

    def test_real_row_shape_survives_the_join(self):
        """每步成本只留本机明细，不进记录行（明细含命令摘要与现场信息）。"""
        log, _ = tea.read_session_log(self.sessions / "ws" / "demo-sid" / "session.jsonl.zstd")
        self.assertIn("usage_points", log)
        self.assertTrue(all("t" in c for c in log["tool_calls"]))


class SessionLogDiscoveryTest(unittest.TestCase):
    """会话日志根不止一个：面板调子进程时环境里不一定有 DSH_HOME。"""

    def test_finds_the_session_under_any_candidate_root(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty" / "sessions"
            empty.mkdir(parents=True)
            real = Path(tmp) / "real" / "sessions"
            d = real / "ws" / "sid-x"
            d.mkdir(parents=True)
            (d / "session.v4.jsonl.zstd").write_text("x", encoding="utf-8")
            path, why = tea.find_session_log("sid-x", [empty, real])
            self.assertIsNone(why)
            self.assertEqual(path.parent, d, "第二个候选根里有这一单，也要找得到")

    def test_finds_bare_and_prefixed_session_dirs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "sessions"
            bare = root / "ws" / "41b83c2c-a23d-46c0-91d0-ef717f5d3611"
            prefixed = root / "ws" / "session-79ddff11-219d-4fa7-a68f-76144ebacdca"
            bare.mkdir(parents=True)
            prefixed.mkdir(parents=True)
            (bare / "session.v4.jsonl.zstd").write_text("x", encoding="utf-8")
            (prefixed / "session.v4.jsonl.zstd").write_text("x", encoding="utf-8")
            # 带前缀的 id 要找到裸目录，裸 id 要找到带前缀目录。
            path, why = tea.find_session_log("session-41b83c2c-a23d-46c0-91d0-ef717f5d3611",
                                             [root])
            self.assertIsNone(why)
            self.assertEqual(path.parent, bare)
            path, why = tea.find_session_log("79ddff11-219d-4fa7-a68f-76144ebacdca", [root])
            self.assertIsNone(why)
            self.assertEqual(path.parent, prefixed)

    def test_miss_lists_the_roots_it_tried(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "a"
            b = Path(tmp) / "b"
            a.mkdir(); b.mkdir()
            path, why = tea.find_session_log("nope", [a, b])
            self.assertIsNone(path)
            self.assertIn(str(a), why)
            self.assertIn(str(b), why)

    def test_env_root_comes_first(self):
        old = os.environ.get("DSH_HOME")
        os.environ["DSH_HOME"] = "/tmp/dsh-home-x"
        try:
            self.assertEqual(tea.harness_homes()[0], Path("/tmp/dsh-home-x"))
        finally:
            if old is None:
                os.environ.pop("DSH_HOME", None)
            else:
                os.environ["DSH_HOME"] = old

    def test_default_lookup_walks_harness_homes(self):
        """不传 sessions_root 时真的按 harness_homes() 逐个找（面板调子进程的路径）。"""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "dsh-home"
            d = home / "sessions" / "ws" / "sid-env"
            d.mkdir(parents=True)
            (d / "session.v4.jsonl.zstd").write_text("x", encoding="utf-8")
            old = os.environ.get("DSH_HOME")
            os.environ["DSH_HOME"] = str(home)
            try:
                path, why = tea.find_session_log("sid-env")
            finally:
                if old is None:
                    os.environ.pop("DSH_HOME", None)
                else:
                    os.environ["DSH_HOME"] = old
            self.assertIsNone(why)
            self.assertEqual(path.parent, d)

    def test_desktop_app_dirs_are_scanned_one_level(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            good = base / "dsh-desktop" / "harness" / "sessions"
            good.mkdir(parents=True)
            (base / "other-app" / "harness").mkdir(parents=True)
            homes = tea.app_harness_roots(base)
            self.assertEqual([h.parent.name for h in homes], ["dsh-desktop"],
                             "只收 sessions/ 存在的应用目录")


class WindowCostTest(Fixture):
    """诊断窗口内的成本：同一条会话里做过两单时，两单的读数必须分开。

    会话日志记的是整条会话的账。窗口切错时不会报错：两行读数一模一样，读者会读成
    「两次诊断一样贵」——这正是这组用例要钉住的那类失效。
    """

    def trace_doc(self, **kw):
        d = {"created_at": "2026-10-16T12:00:00+08:00",
             "updated_at": "2026-10-16T13:00:00+08:00"}
        d.update(kw)
        return d

    def ms(self, iso):
        return tea._epoch_ms(iso)

    def log(self):
        inside = self.ms("2026-10-16T12:30:00+08:00")
        before = self.ms("2026-10-16T11:00:00+08:00")
        after = self.ms("2026-10-16T14:00:00+08:00")
        return {
            "tool_calls": [
                {"tool": "read", "t": before, "ms": 1000, "step": 1},
                {"tool": "read", "t": inside, "ms": 120, "step": 1},
                {"tool": "grep", "t": inside + 500, "ms": 300, "step": 2},
                {"tool": "bash", "t": after, "ms": 5000, "step": 9},
            ],
            "usage_points": [
                {"t": before, "uncached": 999, "cache_read": 0, "cache_write": 0, "out": 0},
                {"t": inside, "uncached": 100, "cache_read": 10, "cache_write": 5, "out": 20},
                {"t": after, "uncached": 777, "cache_read": 0, "cache_write": 0, "out": 0},
            ],
        }

    def test_calls_and_tokens_outside_the_window_are_not_counted(self):
        w = tea.window_cost(self.trace_doc(), self.log())
        self.assertEqual(w["calls"], 2)
        self.assertEqual(w["ms"], 420)
        self.assertEqual(w["tokens"], {"uncached": 100, "cache_read": 10,
                                       "cache_write": 5, "out": 20})
        self.assertEqual((w["outside_calls"], w["outside_ms"]), (2, 6000),
                         "窗口外的调用只计数，不进这一单的成本")

    def test_updated_at_marks_the_window_truncated(self):
        w = tea.window_cost(self.trace_doc(), self.log())
        self.assertEqual(w["bound_to"], "updated_at")
        self.assertTrue(w["truncated"], "没有 ended_at 时后段可能混进诊断之外的活，要标出来")
        w2 = tea.window_cost(self.trace_doc(ended_at="2026-10-16T12:45:00+08:00"), self.log())
        self.assertEqual(w2["bound_to"], "ended_at")
        self.assertFalse(w2["truncated"])

    def test_missing_endpoints_are_not_guessed(self):
        self.assertIsNone(tea.window_cost({"created_at": "2026-10-16T12:00:00+08:00"}, self.log()),
                          "缺右边界时不给数，不拿整份日志顶替")
        self.assertIsNone(tea.window_cost({"updated_at": "2026-10-16T13:00:00+08:00"}, self.log()))
        self.assertIsNone(tea.window_cost(self.trace_doc(), None))

    def test_end_before_start_is_not_a_window(self):
        """结束早于开始（或相等）时切不出区间：返回 None，不拿它去统计。"""
        self.assertIsNone(tea.window_cost(self.trace_doc(ended_at="2026-10-16T11:00:00+08:00"),
                                          self.log()))
        self.assertIsNone(tea.window_cost(self.trace_doc(ended_at="2026-10-16T12:00:00+08:00"),
                                          self.log()))

    def test_long_calls_are_counted_separately(self):
        """机器休眠会让一次调用的墙钟时长到小时级：合计里标出来，不从合计里扣。"""
        inside = self.ms("2026-10-16T12:30:00+08:00")
        log = {"tool_calls": [
            {"tool": "read", "t": inside, "ms": tea.LONG_CALL_MS + 1, "step": 1},
            {"tool": "bash", "t": inside + 10, "ms": 40, "step": 1},
        ], "usage_points": []}
        w = tea.window_cost(self.trace_doc(), log)
        self.assertEqual((w["long_calls"], w["long_ms"]), (1, tea.LONG_CALL_MS + 1))
        self.assertEqual(w["long_threshold_ms"], tea.LONG_CALL_MS)
        self.assertEqual(w["ms"], tea.LONG_CALL_MS + 41, "长调用仍计入合计")
        # 阈值口径：文案写「超过 10 分钟」，恰好 10 分钟不算
        edge = {"tool_calls": [{"tool": "read", "t": inside, "ms": tea.LONG_CALL_MS, "step": 1}],
                "usage_points": []}
        self.assertEqual(tea.window_cost(self.trace_doc(), edge)["long_calls"], 0)

    def test_pending_calls_are_reported_not_counted_as_zero_ms(self):
        inside = self.ms("2026-10-16T12:30:00+08:00")
        log = {"tool_calls": [{"tool": "bash", "t": inside, "ms": None, "step": 1}],
               "usage_points": []}
        w = tea.window_cost(self.trace_doc(), log)
        self.assertEqual((w["calls"], w["pending"], w["ms_complete"]), (1, 1, False))

    def test_detail_record_carries_the_window(self):
        """本机明细里必须有 cost.window：面板的耗时与 token 两列读它。"""
        self.write_trace()
        self.run_summarize(apply=True)
        doc = ea.read_local_record(self.local, TRACE["session_id"])
        w = doc["cost"]["window"]
        self.assertIsNotNone(w)
        self.assertEqual(w["calls"], 0, "夹具日志的时间戳在 1970 年，落在窗口外")
        self.assertEqual(w["outside_calls"], 2)
        self.assertEqual(doc["cost"]["tokens"]["out"], 20, "本会话累计仍原样保留")

    def test_local_only_writes_detail_without_rows_or_cursor(self):
        """面板自动重建走这一档：只写 gitignored 的本机明细，不写快照、不动游标。"""
        self.write_trace()
        out = self.run_summarize(apply=True, local_only=True)
        self.assertIn("只写本机明细", out)
        doc = ea.read_local_record(self.local, TRACE["session_id"])
        self.assertIsNotNone(doc, "本机明细要写出来")
        self.assertIn("window", doc["cost"])
        self.assertFalse(ea.snapshot_file(self.root, "test-dep").exists(), "不得写 deploy-<部署>.yaml")
        self.assertFalse((self.root / ".settle-state.json").exists(), "无游标可动")

    def test_local_only_reports_even_when_no_new_rows(self):
        """第二轮没有新行时也要打印「只写本机明细」，不能打印成「不写任何行」——明细确实写了。"""
        self.write_trace()
        self.run_summarize(apply=True)
        out = self.run_summarize(apply=True, local_only=True)
        self.assertIn("只写本机明细", out)

    def test_detail_record_counts_calls_inside_the_window(self):
        """窗口内的调用与用量进 cost.window；与 cost.tokens（本会话累计）分开写。"""
        doc = dict(TRACE)
        doc["created_at"] = "1970-01-01T00:00:00+00:00"
        doc["updated_at"] = "1970-01-01T00:00:10+00:00"
        self.write_trace(doc)
        self.run_summarize(apply=True)
        rec = ea.read_local_record(self.local, TRACE["session_id"])
        w = rec["cost"]["window"]
        self.assertEqual((w["calls"], w["ms"]), (2, 400), "夹具里的两次调用都落在窗口内")
        self.assertEqual(w["tokens"]["uncached"], 100)
        self.assertEqual(w["outside_calls"], 0)
        self.assertEqual(rec["cost"]["tokens"]["out"], 20, "本会话累计同时保留")


class NoDegradationTest(Fixture):
    """会话日志没了的那一轮，不得把已有的好明细覆盖成空，也不得把快照里的工具分布抹掉。"""

    def test_existing_detail_is_kept_when_session_log_disappears(self):
        self.write_trace()
        self.run_summarize(apply=True, local_only=True)   # 第一轮：日志在，明细里成本齐全
        good = ea.read_local_record(self.local, TRACE["session_id"])
        self.assertTrue(good["cost"]["tokens"], "前置：第一轮明细里有四类 token")
        # 模拟面板子进程拿不到 DSH_HOME：日志目录找不到
        shutil.rmtree(self.sessions / "ws" / "demo-sid")
        rc, out = self.run_code(apply=True, use_log=True, local_only=True)
        self.assertEqual(rc, 2, "没找到日志时要非零退出，面板据此报失败")
        after = ea.read_local_record(self.local, TRACE["session_id"])
        self.assertEqual(after["cost"]["tokens"], good["cost"]["tokens"], "旧明细不被空记录覆盖")
        self.assertIn("保留原明细", out)

    def test_apply_refuses_to_wipe_tools_when_logs_disappear(self):
        """--apply 遇到同样的降级：快照不写（否则工具分布整段消失），已有快照保持原样。"""
        self.write_trace()
        self.run_summarize(apply=True)
        before = self.snapshot_text()
        self.assertIn("kind: tool", before)
        shutil.rmtree(self.sessions / "ws" / "demo-sid")
        rc, out = self.run_code(apply=True, use_log=True)
        self.assertEqual(rc, 2)
        self.assertIn("快照未写入", out)
        self.assertEqual(self.snapshot_text(), before)

    def test_offline_mode_is_not_treated_as_degraded(self):
        """`--no-session-log` 是文档化的离线模式：不读日志不是"日志缺席"，不该拦。"""
        self.write_trace()
        self.run_summarize(apply=True, local_only=True)
        good = ea.read_local_record(self.local, TRACE["session_id"])
        rc, out = self.run_code(apply=True, use_log=False, local_only=True)
        self.assertEqual(rc, 0, "离线模式不该按失败退出")
        after = ea.read_local_record(self.local, TRACE["session_id"])
        self.assertIsNone(after["cost"]["tokens"], "离线那一轮本来就该写空的成本字段")
        self.assertNotIn("保留原明细", out)
        self.assertEqual(good["cost"]["tokens"]["out"], 20)


class SnapshotTest(Fixture):
    """无游标全量快照：同一份输入两次写出逐字节一致；轨迹变了直接体现为新的全量值。"""

    def test_first_run_writes_rows_for_every_touched_entry(self):
        self.write_trace()
        self.run_summarize(apply=True)
        kinds = {(r["kind"], r["id"]) for r in self.rows()}
        self.assertIn(("case", "CASE-HIT"), kinds)
        self.assertIn(("ref", "ref-one"), kinds)
        self.assertIn(("tool", "read"), kinds)
        self.assertTrue(ea.snapshot_file(self.root, "test-dep").exists())
        self.assertTrue(all(r["_snapshot"] for r in self.rows()))

    def test_case_row_merges_touch_and_feedback_into_one_row(self):
        """同一个 case 在同一周只有一行：触达与现场回报六个计数写全。"""
        self.write_trace()
        row = [r for r in self.snap().rows if r["kind"] == "case" and r["id"] == "CASE-A"][0]
        # CASE-A 只被 feedback 事件点名（顶层 feedback 不是事件），没有触达；它是本会话沉淀的
        # 案例，所以结论落 self_resolved（自证），不计 resolved
        self.assertEqual((row["selected"], row["loaded"], row["resolved"], row["self_resolved"]),
                         (0, 0, 0, 1))
        row = [r for r in self.snap().rows if r["kind"] == "case" and r["id"] == "CASE-HIT"][0]
        self.assertEqual((row["selected"], row["loaded"], row["resolved"]), (3, 2, 0))
        self.assertEqual(len([r for r in self.snap().rows if r["kind"] == "case" and r["id"] == "CASE-HIT"]), 1)

    def test_second_run_is_byte_identical(self):
        self.write_trace()
        first = self.snap().text
        second = self.snap().text
        self.assertEqual(first, second)
        self.run_summarize(apply=True)
        on_disk = self.snapshot_text()
        self.run_summarize(apply=True)
        self.assertEqual(self.snapshot_text(), on_disk, "重跑不改一个字节")

    def test_appended_events_show_up_as_new_totals(self):
        """轨迹追加事件后重跑：快照直接是新全量值，不是增量、也不是累计相加。"""
        self.write_trace()
        self.run_summarize(apply=True)
        hit_before = [r for r in self.rows() if r["kind"] == "case" and r["id"] == "CASE-HIT"][0]["selected"]
        doc = dict(TRACE)
        doc["trace"] = TRACE["trace"] + [
            {"role": "agent", "step": 5, "action": "hit", "case": "CASE-NEW"}]
        self.write_lib(cases=("CASE-A", "CASE-B", "CASE-HIT", "CASE-EX", "CASE-NEW"))
        self.write_trace(doc)
        self.run_summarize(apply=True)
        rows = self.rows()
        new = [r for r in rows if r["id"] == "CASE-NEW"]
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["selected"], 1)
        hit_after = [r for r in rows if r["kind"] == "case" and r["id"] == "CASE-HIT"][0]["selected"]
        self.assertEqual(hit_after, hit_before, "没变的事实不翻倍")

    def test_rows_follow_trace_created_week_not_run_week(self):
        """选中/加载行按 trace 的 created_at 所在周落；缺 created_at 才退当前周。"""
        doc = dict(TRACE, session_id="2026-10-09-12000-demo",
                   created_at="2026-10-09T12:00:00+08:00")
        self.write_trace(doc)
        self.run_summarize(apply=True)
        rows = [r for r in self.rows() if r["kind"] == "case"]
        self.assertTrue(rows)
        self.assertTrue(all(r["_week"] == "2026-W41" for r in rows), rows)
        self.assertTrue(all(r["week"] == "2026-W41" for r in rows))

    def test_local_detail_is_written_with_tool_calls(self):
        self.write_trace()
        self.run_summarize(apply=True)
        doc = ea.read_local_record(self.local, TRACE["session_id"])
        self.assertEqual(doc["session_id"], TRACE["session_id"])
        self.assertEqual(doc["detected"]["framework"], "vllm-ascend")
        self.assertEqual(len(doc["tool_calls"]), 2)
        self.assertEqual(doc["cost"]["tokens"]["out"], 20)
        self.assertEqual(doc["strength"], "self-report")

    def test_missing_session_log_is_reported_not_estimated(self):
        self.write_trace(dict(TRACE, harness_session="nonexistent"))
        out = self.run_summarize(apply=True)
        self.assertIn("会话成本与工具分布缺席", out)
        self.assertEqual([r for r in self.rows() if r["kind"] == "tool"], [])
        doc = ea.read_local_record(self.local, TRACE["session_id"])
        self.assertIsNone(doc["cost"]["tokens"])

    def test_session_filter_is_only_for_dry_run_or_local_only(self):
        """--session 配 --apply 会写出一份残缺快照：拒绝。dry-run 与 --local-only 照常。"""
        self.write_trace()
        rc, out = self.run_code(apply=True, session_ids=[TRACE["session_id"]])
        self.assertEqual(rc, 2)
        self.assertIn("--session", out)
        self.assertFalse(ea.snapshot_file(self.root, "test-dep").exists())
        code, out = self.run_code(apply=False, session_ids=[TRACE["session_id"]])
        self.assertEqual(code, 0)
        self.run_summarize(apply=True, local_only=True, session_ids=[TRACE["session_id"]])
        rc, _ = self.run_code(apply=True, session_ids=["nope"])
        self.assertEqual(rc, 2, "显式指定却对不上：参数错，非零")

    def test_empty_snapshot_is_refused_on_apply(self):
        self.assertFalse(ea.snapshot_file(self.root, "test-dep").exists())
        rc, out = self.run_code(apply=True)
        self.assertEqual(rc, 2)
        self.assertIn("不写空快照", out)
        self.assertFalse(ea.snapshot_file(self.root, "test-dep").exists())


class RefNormalisationTest(Fixture):
    def test_path_shaped_ref_id_is_normalised_to_entry_id(self):
        self.write_lib(refs=("cann-runtime-error-codes",))
        doc = dict(TRACE)
        doc["trace"] = [{"role": "agent", "step": 2, "action": "reference_lookup",
                         "ref_id": "references/errors/cann-runtime-error-codes.yaml",
                         "purpose": "signature", "outcome": "hit"}]
        self.write_trace(doc)
        self.run_summarize(apply=True)
        ids = [r["id"] for r in self.rows() if r["kind"] == "ref"]
        self.assertEqual(ids, ["cann-runtime-error-codes"], "记录按词条 id 建键，不按文件路径")

    def test_unresolvable_ref_value_is_reported_and_not_recorded(self):
        """归不到词条的写法（如指向索引生成物）不写进记录，但要在输出里报出来。"""
        doc = dict(TRACE)
        doc["trace"] = [{"role": "agent", "step": 2, "action": "reference_lookup",
                         "ref_id": "references/_procedure-index.yaml",
                         "purpose": "procedure", "outcome": "skipped"}]
        self.write_trace(doc)
        out = self.run_summarize(apply=True)
        self.assertIn("归不到任何词条 id", out)
        self.assertEqual([r["id"] for r in self.rows() if r["kind"] == "ref"],
                         [], "归不到词条的值不写进记录（不造 id 是路径的假条目）")


class IndexReadAccountTest(Fixture):
    def test_four_components_are_reported_or_none(self):
        self.write_lib(refs=("ref-one",))
        (self.root / "knowledge" / "_index").mkdir(parents=True, exist_ok=True)
        (self.root / "knowledge" / "_index" / "inference__vllm-ascend__interrupt.list").write_text(
            "id: CASE-A | title: x\n", encoding="utf-8")
        facts = tea.trace_facts(TRACE)
        facts["_ref_paths"] = tea.ref_index(self.root)[0]
        acc = tea.index_read_account(self.root, facts, tea.case_index(self.root)[0],
                                     category="interrupt")
        self.assertIsNotNone(acc["class_view"])
        self.assertIsNotNone(acc["reference_layer"])
        self.assertIsNotNone(acc["candidates_full"])
        self.assertIsNone(acc["fallback_view"], "没读兜底视图就是 None，不是 0")


class LegacyNamesReExportedTest(unittest.TestCase):
    """旧调用方（link_harness_sessions、evolve/knowledge_usage）按本模块名取函数：名字不能丢。"""

    def test_names_exist(self):
        for name in ("HARNESS_LOG_PATTERNS", "app_harness_roots", "find_session_log", "harness_homes",
                     "read_log_text", "read_session_log", "window_cost", "trace_facts", "case_index",
                     "ref_index"):
            self.assertTrue(hasattr(tea, name), name)


if __name__ == "__main__":
    unittest.main()
