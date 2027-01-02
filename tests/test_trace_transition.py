"""状态写入口的口径与边界回归。

护四件事，都是「错了不报错、只把记录写坏」的那一类：
1. 写集合按动作分开：收尾写 stop_reason/resolved_at，重开与补记不写；
2. 事件可回放：重开把旧 ending 放进 prev_ending，改收尾方式跨状态时是两条事件；
3. 必填按收尾方式合并：补记老 escalated 单同样要求 handed_to；
4. 文本定点替换不碰块标量、保留换行风格。
"""

import argparse
import base64
import hashlib
import importlib.util
import io
import json
import shutil
import sys
import contextlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import trace_transition as tt  # noqa: E402
import _trace_state as st  # noqa: E402


BASE = """session_id: "{sid}"
status: in_progress
summary: "训练挂起"
severity: service-affecting
fix_emitted: true
updated_at: "2026-10-30T09:00:00+08:00"
note_block: |
  status: resolved   # 块标量里的假状态
trace:
  - {{step: 1, role: user, content: "贴了栈"}}
"""

# 不带 note_block 的最小单：收尾自检会判顶层字段，测试夹具不该带真实 schema 之外的键。
PLAIN = """session_id: "{sid}"
status: in_progress
summary: "训练挂起"
severity: service-affecting
fix_emitted: true
updated_at: "2026-10-30T09:00:00+08:00"
trace:
  - {{step: 1, role: user, content: "贴了栈"}}
"""


def args(**kw):
    defaults = dict(reopen=False, correct_ending=False, backfill_ending=False, to=None, kind=None,
                    report_source=None, report_result=None, report_note=None,
                    verdict=None, review_note=None,
                    handed_to=None, duplicate_of=None, note=None, summary=None, severity=None,
                    fix_emitted=None, stop_reason=None, by="user", source="panel",
                    expect_sha256=None, field=None, state=None, case_id=None, inbox_path=None,
                    candidate_index=None, candidate_summary=None, ref_id=None, revert_candidate=False,
                    dry_run=False, scheme_version=None)
    defaults.update(kw)
    return argparse.Namespace(**defaults)


class StopReasonVocabTest(unittest.TestCase):
    """写侧词表：trace-status.yaml 必须收下 diagnose skill 文档的七个取值。"""

    VALUES = ("resolved_confirmed", "halted_ask_user", "budget_exhausted",
              "escalated_tier3", "abandoned", "closed_by_user", "unknown")

    def test_writer_accepts_all_documented_values(self):
        vocab = st.load_vocab(ROOT)
        for value in self.VALUES:
            tt.check_enums({}, vocab, args(stop_reason=value))

    def test_vocab_matches_metrics_list(self):
        from trace_metrics import KNOWN_STOP_REASONS  # noqa: E402
        vocab = st.load_vocab(ROOT)
        self.assertEqual(set(vocab["stopReasons"]), set(KNOWN_STOP_REASONS))


class _TraceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "traces").mkdir()
        self.traces = self.dir / "traces"

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, sid="s1", status="in_progress", extra=""):
        path = self.traces / (sid + ".yaml")
        body = BASE.format(sid=sid)
        if status != "in_progress":
            body = body.replace("status: in_progress", f"status: {status}")
        path.write_text(body + extra, encoding="utf-8")
        return path

    def make_plain(self, sid="s1", extra=""):
        path = self.traces / (sid + ".yaml")
        path.write_text(PLAIN.format(sid=sid) + extra, encoding="utf-8")
        return path

    def load(self, sid="s1"):
        return yaml.safe_load((self.traces / (sid + ".yaml")).read_text(encoding="utf-8"))

class WriterTest(_TraceCase):
    def test_close_escalated_writes_ending_event_and_stop_reason(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(to="escalated", handed_to="张工", stop_reason="escalated_tier3"))
        doc = self.load()
        self.assertEqual(doc["status"], "escalated")
        self.assertEqual(doc["ending"]["kind"], "handed_off")
        self.assertEqual(doc["stop_reason"], "escalated_tier3")
        self.assertEqual(len(doc["transitions"]), 1)
        self.assertIsNone(doc["transitions"][0]["prev_ending"])
        # 块标量里的假状态不能被改
        self.assertEqual(doc["note_block"].strip(), "status: resolved   # 块标量里的假状态")

    def test_close_with_explicit_stop_reason_writes_it(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertEqual(self.load()["stop_reason"], "resolved_confirmed")

    def test_escalated_requires_handed_to(self):
        self.make()
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1", args(to="escalated"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")
        self.assertIn("ending.handed_to", ctx.exception.extra["requirements"])

    def test_duplicate_requires_prefixed_target(self):
        self.make()
        with self.assertRaises(tt.Fail):
            tt.apply_transition(ROOT, self.traces, "s1", args(to="archived", kind="duplicate",
                                                             duplicate_of="VLLM-ASC-1"))
        with self.assertRaises(tt.Fail):
            tt.apply_transition(ROOT, self.traces, "s1", args(to="archived", kind="duplicate"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(to="archived", kind="duplicate", duplicate_of="case:VLLM-ASC-1"))
        self.assertEqual(self.load()["ending"]["duplicate_of"], "case:VLLM-ASC-1")

    def test_resolved_writes_resolved_at_only_once(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved"))
        first = self.load()["resolved_at"]
        self.assertTrue(first)
        tt.apply_transition(ROOT, self.traces, "s1", args(reopen=True))
        self.assertNotIn("ending", self.load())
        tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved"))
        # 第二次 resolved 时原状态是 in_progress（重开过），按规则应更新
        self.assertTrue(self.load()["resolved_at"])

    def test_resolved_defaults_to_root_cause(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved"))
        self.assertEqual(self.load()["ending"]["kind"], "root_cause")

    def test_now_iso_keeps_millisecond_precision(self):
        self.assertRegex(tt.now_iso(),
                         r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2}$")

    def test_reopen_handles_anchored_ending_in_both_orders(self):
        for shared_first in (True, False):
            with self.subTest(shared_first=shared_first):
                ending = {"kind": "root_cause", "handed_to": "", "duplicate_of": "", "note": ""}
                transition = {"action": "note-transition", "at": "2026-12-01T00:00:00+08:00",
                              "to": "resolved", "ending": ending}
                base = {"session_id": "s1", "status": "resolved", "summary": "已定位",
                        "severity": "service-affecting", "fix_emitted": True,
                        "transitions": [transition], "ending": ending, "trace": []}
                if shared_first:
                    base = {"session_id": "s1", "status": "resolved", "ending": ending,
                            "transitions": [transition], "summary": "已定位",
                            "severity": "service-affecting", "fix_emitted": True, "trace": []}
                path = self.traces / "s1.yaml"
                raw = yaml.safe_dump(base, allow_unicode=True, sort_keys=False)
                self.assertIn("&id", raw)
                path.write_text(raw, encoding="utf-8")
                result = tt.apply_transition(ROOT, self.traces, "s1",
                                             args(reopen=True, note="new problem"))
                self.assertEqual(result["to"], "in_progress")
                doc = self.load()
                self.assertEqual(doc["status"], "in_progress")
                self.assertNotIn("ending", doc)
                self.assertEqual(doc["transitions"][-1]["action"], "reopen")
                self.assertEqual(doc["transitions"][0]["ending"]["kind"], "root_cause")
                self.assertNotIn("&id", path.read_text(encoding="utf-8"))

    def test_invalid_generated_text_leaves_original_untouched(self):
        path = self.make()
        original = path.read_bytes()
        with mock.patch.object(tt, "put_block", return_value="status: [broken"):
            with self.assertRaises(tt.Fail) as ctx:
                tt.apply_transition(ROOT, self.traces, "s1",
                                    args(field="report", report_source="field",
                                         report_result="from_report"))
        self.assertEqual(ctx.exception.code, "E_IO")
        self.assertEqual(path.read_bytes(), original)

    def test_workaround_requires_note(self):
        self.make()
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved", kind="workaround"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")
        self.assertIn("ending.note", ctx.exception.extra["requirements"])

    def test_workaround_close_records_kind_and_note(self):
        self.make()
        tt.apply_transition(
            ROOT, self.traces, "s1",
            args(to="resolved", kind="workaround", note="关闭 MTP 后 20/20 通过；根因未定位"))
        doc = self.load()
        self.assertEqual(doc["status"], "resolved")
        self.assertEqual(doc["ending"]["kind"], "workaround")
        self.assertIn("关闭 MTP", doc["ending"]["note"])

    def test_correct_ending_can_switch_to_workaround(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(correct_ending=True, to="resolved", kind="workaround",
                                 note="改判为规避：根因未定位"))
        self.assertEqual(self.load()["ending"]["kind"], "workaround")

    def test_summary_change_on_transition_gets_revision(self):
        # 状态转移顺带改结论也要留修订：否则面板上「结论改过没」不可见。
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved", summary="新结论：HCCL 超时"))
        doc = self.load()
        self.assertEqual(len(doc["revisions"]), 1)
        rev = doc["revisions"][0]
        self.assertEqual(rev["kind"], "fact_corrected")
        self.assertEqual(rev["changes"][0]["target"], "summary")
        self.assertEqual(rev["changes"][0]["before"], "训练挂起")
        self.assertEqual(rev["changes"][0]["after"], "新结论：HCCL 超时")
        self.assertIn("summary", rev["hashes"])

    def test_same_summary_on_transition_adds_no_revision(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved", summary="训练挂起"))
        doc = self.load()
        self.assertNotIn("revisions", doc)

    def test_reopen_keeps_prev_ending_and_drops_top_level(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1", args(to="escalated", handed_to="张工"))
        tt.apply_transition(ROOT, self.traces, "s1", args(reopen=True))
        doc = self.load()
        self.assertEqual(doc["status"], "in_progress")
        self.assertNotIn("ending", doc)
        last = doc["transitions"][-1]
        self.assertIsNone(last["ending"])
        self.assertEqual(last["prev_ending"]["handed_to"], "张工")
        # 重开不写 stop_reason
        self.assertEqual(len(doc["transitions"]), 2)

    def test_correct_ending_cross_status_is_two_events(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1", args(to="archived", kind="withdrawn"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(correct_ending=True, to="escalated", handed_to="技术支持"))
        doc = self.load()
        self.assertEqual(doc["status"], "escalated")
        self.assertEqual([(e["from"], e["to"]) for e in doc["transitions"]],
                         [("in_progress", "archived"), ("archived", "in_progress"),
                          ("in_progress", "escalated")])

    def test_correct_ending_same_status_is_one_event(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1", args(to="escalated", handed_to="张工"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(correct_ending=True, to="escalated", handed_to="李工"))
        doc = self.load()
        self.assertEqual(len(doc["transitions"]), 2)
        last = doc["transitions"][-1]
        self.assertEqual((last["from"], last["to"]), ("escalated", "escalated"))
        self.assertEqual(last["prev_ending"]["handed_to"], "张工")
        self.assertEqual(doc["ending"]["handed_to"], "李工")

    def test_backfill_old_terminal_does_not_write_resolved_at_or_stop_reason(self):
        path = self.make("old", status="archived")
        tt.apply_transition(ROOT, self.traces, "old", args(backfill_ending=True, kind="no_diagnosis"))
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["ending"]["kind"], "no_diagnosis")
        self.assertEqual(len(doc["transitions"]), 1)
        self.assertEqual(len([e for e in doc["transitions"] if e["from"] == e["to"]]), 1)
        self.assertNotIn("resolved_at", doc)
        self.assertNotIn("stop_reason", doc)

    def test_backfill_handed_off_requires_handed_to(self):
        self.make("old", status="escalated")
        with self.assertRaises(tt.Fail):
            tt.apply_transition(ROOT, self.traces, "old",
                               args(backfill_ending=True, kind="handed_off"))

    def test_cas_mismatch(self):
        self.make()
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved", expect_sha256="deadbeef"))
        self.assertEqual(ctx.exception.code, "E_STATE_CHANGED")

    def test_lock_unavailable_fails_without_writing(self):
        # log_lock 返回 False 也可能是当前用户打不开已有锁文件。
        # 此时写状态会丢事件。写入口必须拒绝，而不是在无锁状态下写。
        path = self.make()
        before = path.read_bytes()

        @contextlib.contextmanager
        def unavailable(_path):
            yield False

        with mock.patch.object(tt, "log_lock", unavailable), \
                mock.patch.object(tt, "log_lock_error", return_value="Access denied"):
            with self.assertRaises(tt.Fail) as ctx:
                tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved"))
        self.assertEqual(ctx.exception.code, "E_IO")
        self.assertIn("写锁不可用", ctx.exception.message)
        self.assertIn("Access denied", ctx.exception.message)
        self.assertEqual(path.read_bytes(), before)

    def test_permission_error_message_carries_path_and_system_reason(self):
        # 面板把这一支说成「当前会话没有写权限」会把人引去查会话档位：文件级拒绝（ACL /
        # 只读 / 占用）与档位是两回事。这里钉住 message 带路径与系统原因，退出码与 JSON 形状不变。
        path = str(self.traces / "s1.yaml")

        def deny(*_args, **_kwargs):
            raise PermissionError(13, "Permission denied", path)

        with mock.patch.object(tt, "apply_transition", deny):
            rc, out = self.run_main(["s1", "--root", str(ROOT), "--traces", str(self.traces), "--json"])
        self.assertEqual(rc, 5, out)
        payload = json.loads(out)
        self.assertEqual(set(payload), {"ok", "code", "message"}, out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "E_PERM")
        self.assertIn(path, payload["message"])
        self.assertIn("Permission denied", payload["message"])
        self.assertIn("文件操作被系统拒绝", payload["message"])

    def test_permission_error_without_filename_keeps_system_reason(self):
        # 有的平台抛 PermissionError 时 filename 为空：不能因此退回一句「没有写权限」，
        # 系统原因仍要带出来。
        def deny(*_args, **_kwargs):
            raise PermissionError(13, "Access is denied")

        with mock.patch.object(tt, "apply_transition", deny):
            rc, out = self.run_main(["s1", "--root", str(ROOT), "--traces", str(self.traces), "--json"])
        self.assertEqual(rc, 5, out)
        self.assertEqual(json.loads(out)["message"], "文件操作被系统拒绝（Access is denied）")

    def test_fallback_command_shapes_apply(self):
        # 面板「生成指令」兜底生成的是可直接执行的命令：字段走 --payload-base64，会改变
        # 校验路径的标志留在命令行。形状错了，读者照抄会得到 E_SCHEMA 或写错字段。
        def run(payload, flags, sid="s1"):
            token = base64.b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("ascii")
            return self.run_main([sid, "--root", str(ROOT), "--traces", str(self.traces),
                                  "--by", "user", "--source", "panel", "--json",
                                  "--payload-base64=" + token, *flags])

        self.make()
        rc, out = run({"to": "resolved", "kind": "root_cause", "summary": "中文摘要 $var 'single'",
                       "severity": "service-affecting", "fix_emitted": True}, [])
        self.assertEqual(rc, 0, out)
        doc = self.load()
        self.assertEqual(doc["status"], "resolved")
        self.assertEqual(doc["severity"], "service-affecting")
        self.assertTrue(doc["fix_emitted"])

        rc, out = run({"reopen": True}, [])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.load()["status"], "in_progress")

        rc, out = run({"to": "escalated", "kind": "handed_off", "handed_to": "张工 · CANN 组"}, [])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.load()["status"], "escalated")

        rc, out = run({"to": "resolved", "kind": "root_cause"}, ["--correct-ending"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.load()["status"], "resolved")
        self.assertEqual(self.load()["ending"]["kind"], "root_cause")

        # 补记收尾方式：老单已 resolved 但没有 ending，命令行带 --backfill-ending。
        self.make("old", status="resolved")
        rc, out = run({"kind": "root_cause"}, ["--backfill-ending"], sid="old")
        self.assertEqual(rc, 0, out)
        old = yaml.safe_load((self.traces / "old.yaml").read_text(encoding="utf-8"))
        self.assertEqual(old["ending"]["kind"], "root_cause")

        # 沉淀状态：状态由命令行给，payload 是空对象（面板的 sedimented 写就是这样）。
        rc, out = run({}, ["--field", "sedimented", "--state", "submitted"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.load()["sedimented"]["state"], "submitted")

    def test_cas_token_is_single_use(self):
        path = self.make()
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved", expect_sha256=sha))
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1", args(reopen=True, expect_sha256=sha))
        self.assertEqual(ctx.exception.code, "E_STATE_CHANGED")

    def test_field_report_writes_outcome_and_marks_review(self):
        self.make(status="resolved")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="other_way",
                                 report_note="换驱动版本后好了"))
        doc = self.load()
        self.assertEqual(doc["feedback"]["outcome"], "resolved")
        self.assertEqual(doc["reports"][-1]["source"], "field")
        self.assertEqual(doc["reports"][-1]["result"], "other_way")
        # 回报不改状态（那是另一条轴）
        self.assertEqual(doc["status"], "resolved")

    def test_field_report_sets_confirmed_at_and_keeps_case(self):
        # diagnosis-trace.md 要求确认后 feedback 三字段齐全：case 保持原值，
        # outcome 跟着这次回报改，confirmed_at 记这次确认的时刻。
        self.make(status="resolved", extra=(
            'feedback:\n'
            '  case: "VLLM-ASC-1"\n'
            '  outcome: pending\n'
            '  confirmed_at: ""\n'))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report"))
        doc = self.load()
        self.assertEqual(doc["feedback"]["case"], "VLLM-ASC-1")
        self.assertEqual(doc["feedback"]["outcome"], "resolved")
        self.assertRegex(str(doc["feedback"]["confirmed_at"]), r"^\d{4}-\d{2}-\d{2}T")

    def test_field_report_fills_missing_case_from_active_case(self):
        # 命中 case 的单若 feedback.case 还是空，回报时按 active_case 补上：
        # 条目结算与 trace_entry_activity 都按 feedback.case 归属。
        self.make(status="resolved", extra=(
            'active_case: "VLLM-ASC-1"\n'
            'feedback:\n'
            '  case: ""\n'
            '  outcome: pending\n'
            '  confirmed_at: ""\n'))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report"))
        doc = self.load()
        self.assertEqual(doc["feedback"]["case"], "VLLM-ASC-1")
        self.assertEqual(doc["feedback"]["outcome"], "resolved")

    def _make_with_case(self):
        self.make(status="resolved", extra=(
            'active_case: "VLLM-ASC-1"\n'
            'feedback:\n'
            '  case: "VLLM-ASC-1"\n'
            '  outcome: pending\n'
            '  confirmed_at: ""\n'))

    def _feedback_events(self, doc):
        return [e for e in doc.get("trace") or [] if e.get("action") == "feedback"]

    def test_duplicate_report_does_not_inflate_event_stream(self):
        # 相邻幂等：同一结论、同一 case、同一备注的重复提交（面板双击）不追加第二条
        # reports 记录与 feedback 事件，文件逐字节不变。
        self._make_with_case()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field",
                                 report_result="from_report", report_note="好了"))
        doc = self.load()
        events = self._feedback_events(doc)
        self.assertEqual(len(events), 1)
        path = self.traces / "s1.yaml"
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        r = tt.apply_transition(ROOT, self.traces, "s1",
                                args(field="report", report_source="field",
                                     report_result="from_report", report_note="好了"))
        doc2 = self.load()
        self.assertEqual(self._feedback_events(doc2), events)
        self.assertEqual(len(doc2.get("reports") or []), 1)
        self.assertEqual(r["changed"], [])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), sha)

    def test_report_conclusion_change_still_appends(self):
        # 结论变了就不是重复：第二条照常追加，事件流两条，顶层 outcome 跟着最后一次走。
        self._make_with_case()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field",
                                 report_result="from_report", report_note="好了"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field",
                                 report_result="none", report_note="还是没好"))
        doc = self.load()
        self.assertEqual([e["outcome"] for e in self._feedback_events(doc)],
                         ["resolved", "not_resolved"])
        self.assertEqual(len(doc.get("reports") or []), 2)
        self.assertEqual(doc["feedback"]["outcome"], "not_resolved")

    def test_re_report_after_retract_appends_despite_same_content(self):
        # 撤销后重新提交同内容回报：末条 feedback 事件是撤销的 pending，结论不同，
        # 照常追加——不能因为 reports 里有过同内容的记录就把它吞掉。
        self._make_with_case()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field",
                                 report_result="from_report", report_note="好了"))
        sha = hashlib.sha256((self.traces / "s1.yaml").read_bytes()).hexdigest()
        written = tt.apply_transition(ROOT, self.traces, "s1",
                                      args(retract_report=True, retract_source="field",
                                           retract_result="from_report", retract_note="好了",
                                           expect_sha256=sha,
                                           undo_log=str(self.dir / "undo.jsonl")))
        doc = self.load()
        self.assertEqual(self._feedback_events(doc)[-1]["outcome"], "pending")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field",
                                 report_result="from_report", report_note="好了",
                                 expect_sha256=written["current"]["sha256"]))
        doc2 = self.load()
        self.assertEqual([e["outcome"] for e in self._feedback_events(doc2)],
                         ["resolved", "pending", "resolved"])
        self.assertEqual(len(doc2.get("reports") or []), 1)

    def test_review_requires_reports(self):
        # 没有回报记录就没有可复核的对象：早拒，别落一条无依据的 verdict。
        self.make(status="resolved")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(field="review", verdict="report_revision", review_note="x"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_retract_report_restores_pending(self):
        self.make(status="resolved")
        undo = self.dir / "report-undo.jsonl"
        written = tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 report_note="点错了"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(retract_report=True, retract_source="field",
                                 retract_result="from_report", retract_note="点错了",
                                 expect_sha256=written["current"]["sha256"],
                                 undo_log=str(undo)))
        doc = self.load()
        self.assertEqual(doc["reports"], [])
        self.assertEqual(doc["feedback"]["outcome"], "pending")
        self.assertEqual(doc["feedback"]["confirmed_at"], "")
        self.assertTrue(undo.is_file())
        self.assertIn("点错了", undo.read_text(encoding="utf-8"))

    def test_retract_report_restores_previous_field_outcome(self):
        self.make(status="resolved")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="partial",
                                 report_note="第一次"))
        written = tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 report_note="第二次"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(retract_report=True, retract_source="field",
                                 retract_result="from_report", retract_note="第二次",
                                 expect_sha256=written["current"]["sha256"],
                                 undo_log=str(self.dir / "undo.jsonl")))
        doc = self.load()
        self.assertEqual(len(doc["reports"]), 1)
        self.assertEqual(doc["reports"][0]["note"], "第一次")
        self.assertEqual(doc["feedback"]["outcome"], "partial")
        self.assertEqual(doc["feedback"]["confirmed_at"], doc["reports"][0]["at"])

    def test_retract_report_refuses_wrong_last_entry(self):
        self.make(status="resolved")
        written = tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 report_note="A"))
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(retract_report=True, retract_source="field",
                                     retract_result="from_report", retract_note="B",
                                     expect_sha256=written["current"]["sha256"],
                                     undo_log=str(self.dir / "undo.jsonl")))
        self.assertEqual(ctx.exception.code, "E_STATE_CHANGED")
        self.assertEqual(len(self.load()["reports"]), 1)

    def test_retract_report_requires_reports(self):
        self.make(status="resolved")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1", args(retract_report=True))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_retract_report_requires_fingerprint_and_cas(self):
        self.make(status="resolved")
        written = tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 report_note="A"))
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(retract_report=True,
                                     expect_sha256=written["current"]["sha256"]))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(retract_report=True, retract_source="field",
                                     retract_result="from_report", retract_note="A"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_retract_report_log_failure_is_reported(self):
        self.make(status="resolved")
        written = tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 report_note="A"))
        result = tt.apply_transition(ROOT, self.traces, "s1",
                            args(retract_report=True, retract_source="field",
                                 retract_result="from_report", retract_note="A",
                                 expect_sha256=written["current"]["sha256"],
                                 undo_log=str(self.dir)))  # 目录，写不进去
        self.assertTrue(result.get("ok"))
        self.assertFalse(result.get("undo_logged"))
        self.assertEqual(len(self.load()["reports"]), 0)

    def test_retract_vendor_only_restores_pending(self):
        self.make(status="resolved")
        written = tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="vendor", report_result="from_report",
                                 report_note="厂商答复"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(retract_report=True, retract_source="vendor",
                                 retract_result="from_report", retract_note="厂商答复",
                                 expect_sha256=written["current"]["sha256"],
                                 undo_log=str(self.dir / "undo.jsonl")))
        self.assertEqual(self.load()["feedback"]["outcome"], "pending")

    def test_retract_report_dry_run_writes_no_log(self):
        self.make(status="resolved")
        undo = self.dir / "undo.jsonl"
        written = tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 report_note="A"))
        before = (self.traces / "s1.yaml").read_text(encoding="utf-8")
        result = tt.apply_transition(ROOT, self.traces, "s1",
                            args(retract_report=True, retract_source="field",
                                 retract_result="from_report", retract_note="A",
                                 expect_sha256=written["current"]["sha256"],
                                 undo_log=str(undo), dry_run=True))
        self.assertTrue(result.get("dryRun"))
        self.assertFalse(undo.exists())
        self.assertEqual((self.traces / "s1.yaml").read_text(encoding="utf-8"), before)

    def test_block_mapping_serializes_unquoted_datetime(self):
        # 手写 trace 里 confirmed_at 没加引号会被 PyYAML 解析成 datetime；
        # block_mapping 要像 list_block 一样先归成字符串，否则回报写不进去（E_IO）。
        import datetime
        body = tt.block_mapping("feedback", {
            "case": "VLLM-ASC-1", "outcome": "pending",
            "confirmed_at": datetime.datetime(
                2026, 10, 30, 9, 0, 0,
                tzinfo=datetime.timezone(datetime.timedelta(hours=8))),
        })
        self.assertIn('confirmed_at: "2026-10-30T09:00:00+08:00"', body)

    def test_vendor_report_does_not_touch_outcome(self):
        self.make(status="resolved")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="vendor", report_result="from_report"))
        doc = self.load()
        self.assertNotIn("feedback", doc)
        self.assertEqual(doc["reports"][-1]["source"], "vendor")

    def test_unquoted_report_and_review_at_written_back(self):
        # 手写 trace 里 at 没加引号 → PyYAML 解析成 datetime：json.dumps 会抛 TypeError，
        # 写回后的字符串也会和旧 datetime 判不相等。写入口要能把旧记录原样写回去，
        # 连续回报（reports 增长）也不能被自己的写入后校验回滚。
        self.make(status="resolved", extra=(
            'reports:\n'
            '  - {at: 2026-10-30T09:00:00+08:00, by: user, source: field, result: resolved, note: "旧回报"}\n'
            'reviews:\n'
            '  - {at: 2026-10-30T09:10:00+08:00, by: user, verdict: report_revision, note: "旧复核"}\n'))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 report_note="第二次回报"))
        doc = self.load()
        self.assertEqual(len(doc["reports"]), 3)
        self.assertEqual(doc["reports"][0]["at"], "2026-10-30T09:00:00+08:00")
        self.assertEqual(doc["reports"][0]["note"], "旧回报")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="review", verdict="report_revision", review_note="补一句"))
        doc = self.load()
        self.assertEqual(len(doc["reviews"]), 2)
        self.assertEqual(doc["reviews"][0]["at"], "2026-10-30T09:10:00+08:00")
        self.assertEqual(doc["reviews"][0]["note"], "旧复核")

    def test_report_enum_rejected(self):
        self.make(status="resolved")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(field="report", report_source="field", report_result="bogus"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_review_clears_report_review_flag(self):
        self.make(status="resolved")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="other_way"))
        doc = self.load()
        self.assertTrue(st.derive(doc, set())["needReportReview"])
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="review", verdict="report_revision", review_note="补一句实际做法"))
        doc = self.load()
        self.assertEqual(doc["reviews"][-1]["verdict"], "report_revision")
        self.assertFalse(st.derive(doc, set())["needReportReview"])
        # 复核不改状态
        self.assertEqual(doc["status"], "resolved")

    def test_review_invalid_verdict_rejected(self):
        # 先有一条回报，才走得到 verdict 词表校验（没有 reports 时更早被守卫拒掉）。
        self.make(status="resolved")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="other_way"))
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1", args(field="review", verdict="bogus"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")
        self.assertIn("复核结论不在词表里", str(ctx.exception))

    def test_dry_run_does_not_write(self):
        path = self.make()
        before = path.read_text(encoding="utf-8")
        tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved", dry_run=True))
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_missing_summary_rejected(self):
        path = self.traces / "s1.yaml"
        path.write_text('session_id: "s1"\nstatus: in_progress\nupdated_at: "2026-10-30T09:00:00+08:00"\n',
                        encoding="utf-8")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved"))
        self.assertIn("summary", ctx.exception.extra["requirements"])

    def test_hit_case_resolved_requires_feedback(self):
        self.make(extra='active_case: VLLM-ASC-11312\n')
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved"))
        self.assertIn("feedback.outcome", ctx.exception.extra["requirements"])

    def test_crlf_preserved(self):
        self.make()
        path = self.traces / "s1.yaml"
        # Windows 上 make() 用 write_text 写出的文件已是 CRLF，直接替换会得到 \r\r\n。
        # 先归一成 LF，再统一转成 CRLF。
        raw = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        path.write_bytes(raw.replace(b"\n", b"\r\n"))
        tt.apply_transition(ROOT, self.traces, "s1", args(to="resolved"))
        self.assertIn(b"\r\n", path.read_bytes())

    # ── 复制到任意终端的输入通道：base64 单行 ──────────────────────────────────
    # 兜底命令要在 bash / zsh / PowerShell / cmd.exe 里原样可粘，所以 payload 只能是一个
    # 纯 ASCII 单行参数；这里守住「值原样进去、坏 token 不写盘」两件事。
    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = tt.main(argv)
        return rc, out.getvalue()

    def test_payload_base64_supplies_values(self):
        self.make()
        body = {"to": "resolved", "kind": "root_cause", "severity": "service-affecting",
                "fix_emitted": True,
                "summary": "中文摘要 $var 'single' 与 \"double\""}
        token = base64.b64encode(json.dumps(body, ensure_ascii=False).encode("utf-8")).decode("ascii")
        rc, out = self.run_main(["s1", "--root", str(ROOT), "--traces", str(self.traces),
                                 "--json", "--payload-base64=" + token])
        self.assertEqual(rc, 0, out)
        doc = self.load()
        self.assertEqual(doc["status"], "resolved")
        self.assertEqual(doc["summary"], body["summary"])

    def test_payload_base64_bad_tokens_write_nothing(self):
        # 四种手误分开报：空串 / 不是 base64 / 解出来不是 JSON / 不是对象。以前空串会落到
        # 转移校验那句「不允许转到该状态」，看不出是参数没带；混成一句读者只能猜。
        cases = [
            ("", "base64 参数是空的"),
            ("这不是base64", "base64 参数解不开"),
            (base64.b64encode(b"abc").decode("ascii"), "解出来不是 JSON"),
            (base64.b64encode(b"[1,2]").decode("ascii"), "payload 必须是对象"),
        ]
        for token, want in cases:
            path = self.make()
            before = path.read_bytes()
            rc, out = self.run_main(["s1", "--root", str(ROOT), "--traces", str(self.traces),
                                     "--json", "--payload-base64=" + token])
            self.assertEqual(rc, 2, out)
            self.assertIn("E_SCHEMA", out, out)
            self.assertIn(want, out, out)
            self.assertEqual(path.read_bytes(), before, token)

    def test_field_sedimented_writes_only_that_block(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="sedimented", state="submitted", inbox_path="postmortems/inbox/x.md"))
        doc = self.load()
        self.assertEqual(doc["sedimented"]["state"], "submitted")
        self.assertEqual(doc["status"], "in_progress")
        self.assertNotIn("transitions", doc)

    def test_field_sedimented_none_clears_target(self):
        # 撤回到「未沉淀」时，上一次的 case_id / inbox_path 必须一起清掉：留着它们，
        # 下游会把这份 trace 算成沉淀过那条 case（`trace_entry_activity.py` 的强度读数）。
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="sedimented", state="submitted",
                                 case_id="VLLM-ASC-1", inbox_path="postmortems/inbox/x.case.yaml"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="sedimented", state="none"))
        doc = self.load()
        self.assertEqual(doc["sedimented"]["state"], "none")
        self.assertEqual(doc["sedimented"]["case_id"], "")
        self.assertEqual(doc["sedimented"]["inbox_path"], "")


class OffloadSessionLockTest(_TraceCase):
    """外置模式下 sedimented 回写必须和后台写入器抢同一把按会话写锁。"""

    def test_transition_and_writer_share_per_session_lock(self):
        helper = ROOT / "dsh-plugins" / "dsh-sleuth-trace-offload" / "py" / "trace_offload_store.py"
        spec = importlib.util.spec_from_file_location("trace_offload_store_for_lock_test", helper)
        store = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(store)
        self.make()
        lock = store._lock_path(self.dir, "s1")
        self.assertEqual(tt.offload_lock_path(self.traces, "s1"), lock)

        store._acquire_lock(lock)
        try:
            with mock.patch.object(tt, "OFFLOAD_LOCK_WAIT_SEC", 0.05):
                with self.assertRaises(tt.Fail) as caught:
                    tt.apply_transition(ROOT, self.traces, "s1",
                                        args(field="sedimented", state="submitted"))
            self.assertEqual(caught.exception.code, "E_IO")
            self.assertIn("等不到 trace 写锁", caught.exception.message)
            self.assertIsNone(self.load().get("sedimented"))
        finally:
            store._release_lock(lock)

        tt.apply_transition(ROOT, self.traces, "s1", args(field="sedimented", state="submitted"))
        self.assertEqual(self.load()["sedimented"]["state"], "submitted")
        self.assertFalse(lock.exists())


class SedimentAuditTest(_TraceCase):
    def test_submitted_records_history_and_survives_next_write(self):
        self.make()
        tt.apply_transition(ROOT, self.traces, "s1", args(
            field="sedimented", state="submitted",
            inbox_path="postmortems/inbox/x.md", by="agent", source="agent"))
        doc = self.load()
        self.assertEqual(doc["status"], "in_progress")
        self.assertNotIn("transitions", doc)
        self.assertEqual(doc["sedimented"]["state"], "submitted")
        self.assertEqual(len(doc["sediment_history"]), 1)
        entry = doc["sediment_history"][0]
        self.assertEqual((entry["from"], entry["to"], entry["by"], entry["source"]),
                         ("none", "submitted", "agent", "agent"))
        self.assertEqual(entry["inbox_path"], "postmortems/inbox/x.md")
        self.assertTrue(entry["at"])

        tt.apply_transition(ROOT, self.traces, "s1", args(
            field="sedimented", state="knowledge", case_id="DEMO-1", by="user", source="panel"))
        doc = self.load()
        self.assertEqual([e["to"] for e in doc["sediment_history"]], ["submitted", "knowledge"])
        self.assertEqual(doc["sedimented"]["state"], "knowledge")
        self.assertEqual(doc["sedimented"]["case_id"], "DEMO-1")
        self.assertEqual(doc["sediment_history"][-1]["by"], "user")
        self.assertEqual(doc["sediment_history"][-1]["source"], "panel")

    def test_state_must_be_in_vocab(self):
        path = self.make()
        before = path.read_bytes()
        with self.assertRaises(tt.Fail) as caught:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(field="sedimented", state="done"))
        self.assertEqual(caught.exception.code, "E_SCHEMA")
        self.assertEqual(path.read_bytes(), before)


CANDS = (
    "sediment_candidates:\n"
    "  - kind: reference\n"
    "    summary: \"先验候选甲\"\n"
    "    evidence: \"日志与栈尾\"\n"
    "    suggested_skill: to-reference\n"
    "    status: proposed\n"
    "  - kind: case\n"
    "    summary: \"案例候选乙\"\n"
    "    status: proposed\n"
)


class CandidateWriteTest(_TraceCase):
    """`--field candidate`：只把一条 reference 候选改成 produced，别的轴不动。"""

    def setUp(self):
        super().setUp()
        self.root = self.dir
        shutil.copy2(ROOT / "trace-status.yaml", self.root / "trace-status.yaml")
        refdir = self.root / "references" / "tools"
        refdir.mkdir(parents=True)
        (refdir / "test-ref.yaml").write_text(
            "id: test-ref\ntype: tool\ntitle: T\nsummary: T\nsources: [{type: engineer-input}]\n"
            "last_verified: 2026-01-01\nstatus: active\n", encoding="utf-8")

    def apply(self, a):
        return tt.apply_transition(self.root, self.traces, "s1", a)

    def test_marks_one_reference_produced(self):
        self.make(extra=CANDS)
        result = self.apply(
                            args(field="candidate", candidate_index=0,
                                 ref_id="test-ref"))
        self.assertEqual(result.get("candidate", {}).get("candidateIndex"), 0)
        self.assertEqual(result.get("candidate", {}).get("refId"), "test-ref")
        doc = self.load()
        self.assertEqual(doc["sediment_candidates"][0]["status"], "produced")
        self.assertEqual(doc["sediment_candidates"][0]["ref_id"], "test-ref")
        self.assertEqual(doc["sediment_candidates"][1]["status"], "proposed")
        self.assertNotIn("ref_id", doc["sediment_candidates"][1])
        self.assertEqual(doc["status"], "in_progress")
        self.assertIn("note_block", doc, "块标量不能被这次写入吃掉")

    def test_summary_selector(self):
        self.make(extra=CANDS)
        self.apply(
                            args(field="candidate", candidate_summary="先验候选甲",
                                 ref_id="test-ref"))
        self.assertEqual(self.load()["sediment_candidates"][0]["status"], "produced")

    def test_case_candidate_rejected(self):
        self.make(extra=CANDS)
        with self.assertRaises(tt.Fail) as ctx:
            self.apply(
                                args(field="candidate", candidate_index=1,
                                     ref_id="test-ref"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_bad_ref_id_rejected(self):
        self.make(extra=CANDS)
        with self.assertRaises(tt.Fail) as ctx:
            self.apply(
                                args(field="candidate", candidate_index=0, ref_id="Bad_ID"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_unknown_ref_id_rejected(self):
        self.make(extra=CANDS)
        with self.assertRaises(tt.Fail) as ctx:
            self.apply(
                                args(field="candidate", candidate_index=0,
                                     ref_id="no-such-ref-id-xyz"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_revert_marks_proposed_and_clears_ref_id(self):
        self.make(extra=CANDS)
        self.apply(args(field="candidate", candidate_index=0, ref_id="test-ref"))
        result = self.apply(args(field="candidate", candidate_index=0, revert_candidate=True))
        self.assertTrue(result["candidate"].get("reverted"))
        self.assertEqual(result["candidate"].get("previousRefId"), "test-ref")
        doc = self.load()
        self.assertEqual(doc["sediment_candidates"][0]["status"], "proposed")
        self.assertNotIn("ref_id", doc["sediment_candidates"][0])
        self.assertEqual(doc["sediment_candidates"][1]["status"], "proposed")

    def test_revert_requires_produced(self):
        self.make(extra=CANDS)
        with self.assertRaises(tt.Fail) as ctx:
            self.apply(args(field="candidate", candidate_index=0, revert_candidate=True))
        self.assertEqual(ctx.exception.code, "E_NO_CHANGE")

    def test_revert_ref_id_mismatch_rejected(self):
        self.make(extra=CANDS)
        self.apply(args(field="candidate", candidate_index=0, ref_id="test-ref"))
        with self.assertRaises(tt.Fail) as ctx:
            self.apply(args(field="candidate", candidate_index=0, ref_id="other-ref",
                            revert_candidate=True))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_revert_case_candidate_rejected(self):
        self.make(extra=CANDS)
        with self.assertRaises(tt.Fail) as ctx:
            self.apply(args(field="candidate", candidate_index=1, revert_candidate=True))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_already_produced_is_no_change(self):
        self.make(extra=CANDS)
        self.apply(
                            args(field="candidate", candidate_index=0, ref_id="test-ref"))
        with self.assertRaises(tt.Fail) as ctx:
            self.apply(
                                args(field="candidate", candidate_index=0,
                                     ref_id="test-ref"))
        self.assertEqual(ctx.exception.code, "E_NO_CHANGE")

    def test_ambiguous_summary_rejected(self):
        self.make(extra=CANDS.replace('"案例候选乙"', '"先验候选甲"'))
        with self.assertRaises(tt.Fail) as ctx:
            self.apply(
                                args(field="candidate", candidate_summary="先验候选甲",
                                     ref_id="test-ref"))
        self.assertEqual(ctx.exception.code, "E_SCHEMA")

    def test_dry_run_does_not_write(self):
        self.make(extra=CANDS)
        path = self.traces / "s1.yaml"
        before = path.read_bytes()
        result = self.apply(
                                     args(field="candidate", candidate_index=0,
                                          ref_id="test-ref", dry_run=True))
        self.assertTrue(result["dryRun"])
        self.assertEqual(result["candidate"]["candidateIndex"], 0)
        self.assertEqual(path.read_bytes(), before)


class SelfCheckTest(_TraceCase):
    """收尾自检：进入终态时对当前单报字段问题，不阻止收尾。"""

    def test_missing_output_is_reported(self):
        self.make_plain(extra='  - {role: agent, step: 2, action: triage, output: "", routed: [inference/vllm-ascend/]}\n'
                              '  - {role: agent, step: 4, action: miss, output: "未命中"}\n')
        result = tt.apply_transition(ROOT, self.traces, "s1",
                                     args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertTrue(any("没有 output" in w for w in result.get("warnings", [])), result)

    def test_external_lookup_hit_without_output_is_reported(self):
        self.make_plain(extra='  - {role: agent, step: 2, action: triage, routed: [inference/vllm-ascend/]}\n'
                              '  - {role: agent, step: 4, action: miss}\n'
                              '  - {role: agent, step: 5, action: external_lookup, '
                              'capability: vllm_code, outcome: hit, reason: "查了版本"}\n')
        result = tt.apply_transition(ROOT, self.traces, "s1",
                                     args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertTrue(any("external_lookup" in w and "output 为空" in w
                            for w in result.get("warnings", [])), result)

    def test_unknown_top_level_field_is_reported(self):
        self.make_plain(extra='root_cause_status: "机制已确认、根因未确认"\n')
        result = tt.apply_transition(ROOT, self.traces, "s1",
                                     args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertTrue(any("root_cause_status" in w for w in result.get("warnings", [])), result)

    def test_clean_close_has_no_warnings(self):
        self.make_plain(extra='  - {role: agent, step: 2, action: triage, output: "判断为训练中断", routed: [training/mindspeed-llm/]}\n'
                              '  - {role: agent, step: 4, action: miss, output: "未命中"}\n')
        result = tt.apply_transition(ROOT, self.traces, "s1",
                                     args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertNotIn("warnings", result)

    def test_self_check_failure_does_not_fail_close(self):
        import verify_trace_status as vt
        self.make_plain()
        with mock.patch.object(vt, "trace_field_warnings", side_effect=RuntimeError("boom")):
            result = tt.apply_transition(ROOT, self.traces, "s1",
                                         args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertEqual(result["to"], "resolved")
        self.assertTrue(any("没跑成" in w for w in result.get("warnings", [])), result)

    def test_self_check_import_failure_does_not_fail_close(self):
        self.make_plain()
        with mock.patch.dict(sys.modules, {"verify_trace_status": None}):
            result = tt.apply_transition(ROOT, self.traces, "s1",
                                         args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertEqual(result["to"], "resolved")
        self.assertTrue(any("没跑成" in w for w in result.get("warnings", [])), result)

    def test_report_write_does_not_trigger_self_check(self):
        self.make_plain(extra='  - {role: agent, step: 2, action: triage, output: ""}\n')
        result = tt.apply_transition(ROOT, self.traces, "s1",
                                     args(field="report", report_source="field",
                                          report_result="from_report"))
        self.assertNotIn("warnings", result)

    def test_backfill_on_terminal_trace_skips_self_check(self):
        self.make(status="resolved",
                  extra='  - {role: agent, step: 2, action: triage, output: ""}\n')
        result = tt.apply_transition(ROOT, self.traces, "s1",
                                     args(backfill_ending=True, kind="root_cause"))
        self.assertNotIn("warnings", result)

    def test_main_prints_the_warnings(self):
        self.make_plain(extra='  - {role: agent, step: 2, action: triage, output: "", routed: [training/mindspeed-llm/]}\n'
                              '  - {role: agent, step: 4, action: miss, output: "未命中"}\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = tt.main(["s1", "--root", str(ROOT), "--traces", str(self.traces),
                          "--to", "resolved", "--kind", "root_cause",
                          "--stop-reason", "resolved_confirmed", "--json"])
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn("收尾自检", out.getvalue())
        self.assertIn("没有 output", out.getvalue())


class WriteEventTest(_TraceCase):
    """回报 / 撤销 / 复审经唯一写入口追加事件；收尾检查拒绝缺项。"""

    BODY = """session_id: s1
status: in_progress
summary: "训练挂起"
severity: service-affecting
fix_emitted: true
active_case: VLLM-ASC-1
updated_at: "2026-10-30T09:00:00+08:00"
trace:
  - {role: agent, step: 2, action: triage, routed: [inference/vllm-ascend/]}
  - {role: agent, step: 4, action: hit, case: VLLM-ASC-1}
"""

    def write_body(self):
        path = self.traces / "s1.yaml"
        path.write_text(self.BODY, encoding="utf-8")
        return path

    def test_report_appends_feedback_event_and_keeps_existing_events(self):
        self.write_body()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 by="user", source="panel"))
        doc = self.load()
        self.assertEqual([e.get("action") for e in doc["trace"]], ["triage", "hit", "feedback"])
        ev = doc["trace"][-1]
        self.assertEqual((ev["case"], ev["outcome"], ev["source"]), ("VLLM-ASC-1", "resolved", "panel"))

    def test_report_event_appends_to_indentless_trace(self):
        path = self.traces / "s1.yaml"
        doc = {
            "session_id": "s1", "status": "in_progress", "summary": "训练挂起",
            "severity": "service-affecting", "fix_emitted": True,
            "active_case": "VLLM-ASC-1", "updated_at": "2026-10-30T09:00:00+08:00",
            "trace": [{"role": "agent", "step": 2, "action": "hit", "case": "VLLM-ASC-1"}],
        }
        text = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)
        self.assertIn("\ntrace:\n- ", text)
        path.write_text(text, encoding="utf-8")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 by="user", source="panel"))
        parsed = self.load()
        self.assertEqual([e.get("action") for e in parsed["trace"]], ["hit", "feedback"])
        self.assertEqual(parsed["feedback"]["outcome"], "resolved")
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertTrue(any(line.startswith('- {"action": "feedback"') for line in lines),
                        lines)

    def test_retract_appends_pending_withdrawal_event(self):
        path = self.write_body()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 by="user", source="panel"))
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(retract_report=True, expect_sha256=sha,
                                 retract_source="field", retract_result="from_report", retract_note="",
                                 by="user", source="panel", undo_log=str(self.dir / "undo.jsonl")))
        evs = [e for e in self.load()["trace"] if e.get("action") == "feedback"]
        self.assertEqual([e["outcome"] for e in evs], ["resolved", "pending"])
        self.assertEqual(evs[-1]["source"], "panel-retract")

    def test_review_case_error_appends_attribution_event(self):
        self.write_body()
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="none",
                                 by="user", source="panel"))
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="review", verdict="case_error", review_note="判别力不足",
                                 by="user", source="panel"))
        attrs = [e for e in self.load()["trace"] if e.get("action") == "attribution"]
        self.assertEqual(len(attrs), 1)
        self.assertEqual((attrs[0]["verdict"], attrs[0]["case"]), ("case_error", "VLLM-ASC-1"))

    def test_report_on_no_hit_placeholder_writes_no_feedback_event(self):
        path = self.traces / "s1.yaml"
        path.write_text(
            "session_id: s1\nstatus: resolved\nsummary: \"未命中\"\n"
            "severity: service-affecting\nfix_emitted: false\n"
            "active_case: pending-investigation\n"
            "updated_at: \"2026-10-30T09:00:00+08:00\"\n"
            "trace:\n"
            "  - {role: agent, step: 2, action: triage, routed: [inference/vllm-ascend/]}\n"
            "  - {role: agent, step: 4, action: miss}\n", encoding="utf-8")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(field="report", report_source="field", report_result="from_report",
                                 by="user", source="panel"))
        doc = self.load()
        self.assertEqual([e.get("action") for e in doc["trace"]], ["triage", "miss"])
        self.assertEqual(doc["feedback"]["outcome"], "resolved")

    def test_correct_ending_is_gated_and_can_write_stop_reason(self):
        path = self.traces / "s1.yaml"
        path.write_text(
            "session_id: s1\nstatus: resolved\nsummary: \"已定位\"\n"
            "created_at: \"2026-12-20T09:00:00+08:00\"\n"
            "severity: service-affecting\nfix_emitted: false\n"
            "resolved_at: 2026-10-29\nending: {kind: root_cause}\n"
            "updated_at: \"2026-10-30T09:00:00+08:00\"\n"
            "trace:\n"
            "  - {role: agent, step: 2, action: triage, routed: [inference/vllm-ascend/]}\n"
            "  - {role: agent, step: 4, action: miss}\n", encoding="utf-8")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(correct_ending=True, to="archived", kind="withdrawn"))
        self.assertEqual(ctx.exception.code, "E_GATE")
        self.assertIn("stop_reason", ctx.exception.extra.get("requirements") or [])
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(correct_ending=True, to="archived", kind="withdrawn",
                                 stop_reason="unknown"))
        doc = self.load()
        self.assertEqual((doc["status"], doc["stop_reason"]), ("archived", "unknown"))

    def test_close_gate_rejects_missing_triage_routed(self):
        path = self.traces / "s1.yaml"
        path.write_text("""session_id: s1
status: in_progress
created_at: "2026-12-20T09:00:00+08:00"
summary: "训练挂起"
severity: service-affecting
fix_emitted: false
updated_at: "2026-10-30T09:00:00+08:00"
trace:
  - {role: agent, step: 2, action: triage}
  - {role: agent, step: 4, action: miss}
""", encoding="utf-8")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertEqual(ctx.exception.code, "E_GATE")
        self.assertIn("triage.routed", ctx.exception.extra.get("requirements") or [])


class ClosingGateOriginTest(_TraceCase):
    """收尾门禁按来源（origin）与收尾方式分档（issue #874）。"""

    REPORT_EVENT = '  - {role: agent, step: 6, action: report, output: "整理对话结论"}\n'

    def write(self, sid="s1", *, created="2026-12-20T09:00:00+08:00", origin=None,
              events=None, status="in_progress", extra=""):
        lines = [f'session_id: "{sid}"', f"status: {status}"]
        if origin is not None:
            lines.append(f"origin: {origin}")
        if created is not None:
            lines.append(f'created_at: "{created}"')
        lines += [
            'summary: "对话里已定位：算子 shape 不匹配"',
            "severity: service-affecting",
            "fix_emitted: false",
            'updated_at: "2026-12-20T09:00:00+08:00"',
        ]
        if extra:
            lines.append(extra.rstrip("\n"))
        lines.append("trace:")
        lines.append((events if events is not None else self.REPORT_EVENT).rstrip("\n"))
        path = self.traces / (sid + ".yaml")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_retrospective_with_report_closes_archived_without_process_events(self):
        self.write(origin="retrospective")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(to="archived", kind="not_reproducible", stop_reason="closed_by_user"))
        doc = self.load()
        self.assertEqual((doc["status"], doc["ending"]["kind"]), ("archived", "not_reproducible"))

    def test_retrospective_can_close_resolved_without_process_events(self):
        self.write(origin="retrospective")
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(to="resolved", stop_reason="resolved_confirmed"))
        doc = self.load()
        self.assertEqual((doc["status"], doc["ending"]["kind"]), ("resolved", "root_cause"))

    def test_retrospective_still_requires_stop_reason(self):
        self.write(origin="retrospective")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(to="archived", kind="not_reproducible"))
        self.assertEqual(ctx.exception.code, "E_GATE")
        self.assertEqual(ctx.exception.extra.get("requirements"), ["stop_reason"])

    def test_live_new_trace_missing_conclusion_event_is_rejected(self):
        self.write(events='  - {role: agent, step: 2, action: triage, routed: [inference/vllm-ascend/]}\n')
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertEqual(ctx.exception.code, "E_GATE")
        self.assertIn("conclusion_event", ctx.exception.extra.get("requirements") or [])
        self.assertTrue(str(ctx.exception).startswith("收尾校验未通过：")
                        or "收尾校验未通过" in ctx.exception.args[0], ctx.exception.args)

    def test_live_non_conclusion_endings_need_only_stop_reason(self):
        cases = [
            ("archived", {"kind": "not_reproducible"}),
            ("archived", {"kind": "no_diagnosis"}),
            ("archived", {"kind": "withdrawn"}),
            ("archived", {"kind": "duplicate", "duplicate_of": "session:other"}),
            ("escalated", {"handed_to": "张工 · CANN 组"}),
        ]
        for i, (target, extra) in enumerate(cases):
            with self.subTest(target=target, extra=extra):
                sid = f"s{i}"
                self.write(sid)
                tt.apply_transition(ROOT, self.traces, sid,
                                    args(to=target, stop_reason="closed_by_user", **extra))
                self.assertEqual(self.load(sid)["status"], target)

    def test_live_workaround_requires_conclusion_chain(self):
        self.write(events='  - {role: agent, step: 2, action: triage, routed: [inference/vllm-ascend/]}\n')
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(to="resolved", kind="workaround", note="回退版本后不复现",
                                     stop_reason="resolved_confirmed"))
        self.assertEqual(ctx.exception.code, "E_GATE")
        self.assertIn("conclusion_event", ctx.exception.extra.get("requirements") or [])

    def test_correct_ending_to_archived_needs_only_stop_reason(self):
        self.write(extra="resolved_at: 2026-12-20\nending: {kind: root_cause}")
        path = self.traces / "s1.yaml"
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc["status"] = "resolved"
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(correct_ending=True, to="archived", kind="withdrawn"))
        self.assertEqual(ctx.exception.code, "E_GATE")
        self.assertEqual(ctx.exception.extra.get("requirements"), ["stop_reason"])
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(correct_ending=True, to="archived", kind="withdrawn",
                                 stop_reason="closed_by_user"))
        self.assertEqual(self.load()["status"], "archived")

    def test_legacy_trace_before_cutoff_is_grandfathered(self):
        self.write(created="2026-12-18T09:00:00+08:00",
                   events='  - {role: agent, step: 2, action: triage}\n')
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertEqual(self.load()["status"], "resolved")

    def test_trace_without_created_at_is_grandfathered(self):
        self.write(created=None, events='  - {role: agent, step: 2, action: triage}\n')
        tt.apply_transition(ROOT, self.traces, "s1",
                            args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertEqual(self.load()["status"], "resolved")

    def test_unknown_origin_is_treated_as_diagnose(self):
        self.write(origin="retro")
        with self.assertRaises(tt.Fail) as ctx:
            tt.apply_transition(ROOT, self.traces, "s1",
                                args(to="resolved", stop_reason="resolved_confirmed"))
        self.assertEqual(ctx.exception.code, "E_GATE")
        reqs = ctx.exception.extra.get("requirements") or []
        self.assertIn("triage.routed", reqs)
        self.assertIn("conclusion_event", reqs)


if __name__ == "__main__":
    unittest.main()
