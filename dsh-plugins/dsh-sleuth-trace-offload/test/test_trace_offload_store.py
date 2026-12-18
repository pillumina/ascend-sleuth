#!/usr/bin/env python3
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
HELPER = HERE.parent / "py" / "trace_offload_store.py"
spec = importlib.util.spec_from_file_location("trace_offload_store", HELPER)
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)


def plan(notes=None, filename="2026-12-15-trace-abc12345.yaml", seq=1):
    notes = notes or []
    return {
        "filename": filename,
        "header": {
            "session_id": filename[:-5], "harness_session": "session-abc12345",
            "current_step": notes[-1]["args"]["step"] if notes else 0, "created_at": "2026-12-15T00:00:00.000Z",
            "updated_at": "2026-12-15T00:00:01.000Z", "trace": [],
            "facts": [], "gaps": [], "offload_session_seq": seq,
            "offload_substantive_seq": seq, "offload_scope": "full",
            "offload_report_requested": True,
        },
        "notes": notes,
    }


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "traces").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_apply_creates_marked_trace_and_applies_notes_once(self):
        notes = [
            {"id": "c1:0", "seq": 2, "ts": 1000, "args": {
                "step": 1, "action": "triage", "output": "out", "reason": "why",
                "routed": ["inference/vllm-ascend"], "scope": "full", "summary": "s1",
            }},
            {"id": "c2:0", "seq": 4, "ts": 2000, "args": {
                "step": 3, "action": "hit", "case": "DEMO-CASE-1", "output": "fix",
                "reason": "port out of range", "summary": "最终摘要",
                "transition": {"to": "resolved", "kind": "root_cause", "severity": "benign",
                               "fix_emitted": True, "stop_reason": "resolved_confirmed"},
                "report": True,
            }},
        ]
        p = plan(notes=notes, seq=4)
        out = store.do_apply(self.root, p)
        self.assertTrue(out["ok"])
        doc = yaml.safe_load(Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["trace_producer"], store.PRODUCER)
        self.assertEqual(doc["current_step"], 3)
        self.assertEqual(doc["summary"], "最终摘要")
        self.assertEqual(doc["status"], "resolved")
        self.assertEqual(doc["ending"]["kind"], "root_cause")
        self.assertEqual(doc["feedback"]["outcome"], "")
        self.assertEqual(len(doc["transitions"]), 1)
        # replay same plan must not duplicate workflow effects
        out2 = store.do_apply(self.root, p)
        self.assertTrue(out2["ok"])
        doc2 = yaml.safe_load(Path(out2["path"]).read_text(encoding="utf-8"))
        self.assertEqual(len(doc2["transitions"]), 1)
        self.assertEqual(doc2["offload_applied_notes"], ["c1:0", "c2:0"])

    def test_note_summary_wins_over_transition_summary(self):
        note_summary = "A3 推理报错：MoE routing TopK 越界。排除权重损坏；根因是 routing 阈值。先改阈值，等待回报。"
        p = plan(seq=2, notes=[{
            "id": "c1:0", "seq": 2, "ts": 2000, "args": {
                "step": 4, "action": "hit", "case": "DEMO-CASE-1", "output": "先改阈值",
                "reason": "routing 越界", "summary": note_summary,
                "transition": {"to": "resolved", "kind": "root_cause", "summary": "已解决"},
            },
        }])
        out = store.do_apply(self.root, p)
        self.assertTrue(out["ok"])
        doc = yaml.safe_load(Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["summary"], note_summary)

    def test_transition_summary_is_fallback_only_when_note_summary_missing(self):
        p = plan(seq=2, notes=[{
            "id": "c1:0", "seq": 2, "ts": 2000, "args": {
                "step": 4, "action": "hit", "case": "DEMO-CASE-1", "output": "先改阈值",
                "reason": "routing 越界",
                "transition": {"to": "resolved", "kind": "root_cause", "summary": "兜底的一句结论"},
            },
        }])
        out = store.do_apply(self.root, p)
        self.assertTrue(out["ok"])
        doc = yaml.safe_load(Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["summary"], "兜底的一句结论")

    def test_manual_trace_is_not_overwritten(self):
        traces = self.root / "traces"
        (traces / "2026-12-15-trace-abc12345.yaml").write_text(
            "session_id: x\nharness_session: session-abc12345\ntrace: []\n", encoding="utf-8")
        out = store.do_apply(self.root, plan(seq=1))
        self.assertFalse(out["ok"])
        self.assertEqual(out["code"], "E_MANUAL_TRACE")
        text = (traces / "2026-12-15-trace-abc12345.yaml").read_text(encoding="utf-8")
        self.assertNotIn("trace_producer", text)

    def test_deferred_resume_plan_is_not_applied(self):
        p = plan(seq=1)
        p["deferred_resume"] = True
        out = store.do_apply(self.root, p)
        self.assertFalse(out["ok"])
        self.assertEqual(out["code"], "E_DEFERRED_RESUME")
        self.assertEqual(list((self.root / "traces").glob("*.yaml")), [])

    def test_workflow_fields_from_panel_are_preserved(self):
        p = plan(seq=1)
        out = store.do_apply(self.root, p)
        path = Path(out["path"])
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc["status"] = "resolved"
        doc["summary"] = "面板写入的摘要"
        doc["feedback"]["outcome"] = "resolved"
        doc["reports"] = [{"at": "2026-12-15T01:00:00", "result": "from_report"}]
        doc["sedimented"] = {"state": "submitted", "case_id": "", "inbox_path": "inbox/x.md"}
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        p2 = plan(seq=2)
        out2 = store.do_apply(self.root, p2)
        self.assertTrue(out2["ok"])
        doc2 = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc2["status"], "resolved")
        self.assertEqual(doc2["summary"], "面板写入的摘要")
        self.assertEqual(doc2["feedback"]["outcome"], "resolved")
        self.assertEqual(doc2["reports"][0]["result"], "from_report")
        self.assertEqual(doc2["sedimented"]["state"], "submitted")

    def test_feedback_note_updates_feedback_not_existing_summary(self):
        p = plan(seq=3, notes=[
            {"id": "fb:0", "seq": 3, "ts": 3000, "args": {
                "step": 4, "action": "feedback", "outcome": "not_resolved",
                "case": "DEMO-CASE-1", "output": "还没好", "reason": "复现",
            }},
        ])
        out = store.do_apply(self.root, p)
        doc = yaml.safe_load(Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["feedback"]["outcome"], "not_resolved")
        self.assertEqual(doc["feedback"]["case"], "DEMO-CASE-1")
        self.assertEqual(doc["feedback"]["confirmed_at"], "1970-01-01")

    def test_cases_used_accumulates_and_dedupes_by_id(self):
        p = plan(seq=3, notes=[
            {"id": "c1:0", "seq": 1, "ts": 1000, "args": {
                "step": 4, "action": "run_check", "output": "版本不匹配，只当线索", "reason": "compat mismatch",
                "cases_used": [
                    {"id": "DEMO-CASE-1", "compat_state": "mismatch",
                     "used_fields": ["symptoms", "quickly_check", "source_ref"]},
                    {"id": "DEMO-CASE-2", "compat_state": "match",
                     "used_fields": ["quickly_check", "fix"]},
                ],
            }},
            {"id": "c2:0", "seq": 2, "ts": 2000, "args": {
                "step": 6, "action": "report", "output": "收尾", "reason": "整理 case 清单",
                "cases_used": [
                    {"id": "DEMO-CASE-1", "compat_state": "mismatch",
                     "used_fields": ["symptoms", "quickly_check", "source_ref", "diagnosis"]},
                ],
            }},
        ])
        out = store.do_apply(self.root, p)
        self.assertTrue(out["ok"])
        doc = yaml.safe_load(Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["cases_used"], [
            {"id": "DEMO-CASE-2", "compat_state": "match",
             "used_fields": ["quickly_check", "fix"]},
            {"id": "DEMO-CASE-1", "compat_state": "mismatch",
             "used_fields": ["symptoms", "quickly_check", "source_ref", "diagnosis"]},
        ])

    def test_cases_used_without_used_fields_keeps_previous_fields(self):
        p = plan(seq=2, notes=[
            {"id": "c1:0", "seq": 1, "ts": 1000, "args": {
                "step": 4, "action": "run_check", "output": "线索", "reason": "mismatch",
                "cases_used": [{"id": "DEMO-CASE-1", "compat_state": "mismatch",
                                "used_fields": ["source_ref"]}],
            }},
            {"id": "c2:0", "seq": 2, "ts": 2000, "args": {
                "step": 6, "action": "report", "output": "收尾", "reason": "补 compat_state",
                "cases_used": [{"id": "DEMO-CASE-1", "compat_state": "mismatch"}],
            }},
        ])
        out = store.do_apply(self.root, p)
        self.assertTrue(out["ok"])
        doc = yaml.safe_load(Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["cases_used"], [
            {"id": "DEMO-CASE-1", "compat_state": "mismatch", "used_fields": ["source_ref"]},
        ])

    def test_report_apply_writes_panel_fields_and_revision_then_stales(self):
        out = store.do_apply(self.root, plan(seq=1))
        path = Path(out["path"])
        rep = store.do_apply_report(self.root, {
            "harness_session": "session-abc12345", "filename": Path(out["path"]).name,
            "report_update": {
                "report_file": "2026-12-15-trace-abc12345.report.md",
                "panel_fields": {
                    "incident_env": "A2 环境",
                    "incident_timeline": [{"id": "inc-1", "what": "报错"}],
                    "failure_process": {"axis": "time", "nodes": []},
                    "upstream_timeline": [],
                },
                "basis_seq": 4, "basis_version": "v4",
                "report_event_id": "report:4:abcd",
            },
        })
        self.assertTrue(rep["ok"])
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["report_status"], "ok")
        self.assertEqual(doc["incident_env"], "A2 环境")
        self.assertEqual([e for e in doc["trace"] if e.get("action") == "report"][0]["report_file"],
                         "2026-12-15-trace-abc12345.report.md")
        self.assertEqual(doc["revisions"][-1]["by"], "background_report")
        # applying the same report event twice does not duplicate report event
        rep2 = store.do_apply_report(self.root, {
            "harness_session": "session-abc12345",
            "report_update": {"report_file": "2026-12-15-trace-abc12345.report.md",
                              "basis_seq": 4, "basis_version": "v4",
                              "report_event_id": "report:4:abcd"},
        })
        self.assertTrue(rep2["ok"])
        doc2 = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(len([e for e in doc2["trace"] if e.get("action") == "report"]), 1)
        # a new substantive record stales the report, and keeps the old panel fields
        out3 = store.do_apply(self.root, plan(seq=7))
        doc3 = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc3["report_status"], "stale")
        self.assertEqual(doc3["incident_env"], "A2 环境")
        self.assertEqual(out3["report_status"], "stale")


    def test_resume_appends_to_old_trace_keeps_identity_and_uses_cumulative_sequence(self):
        original = plan(filename="diag-1.yaml", seq=10, notes=[
            {"id": "old:0", "seq": 2, "ts": 1000, "args": {
                "step": 1, "action": "triage", "output": "旧判断", "reason": "旧理由",
                "routed": ["inference/vllm-ascend"], "scope": "full",
            }},
        ])
        original["header"].update({
            "session_id": "diag-1", "harness_session": "session-old", "created_at": "2026-12-15T00:00:00.000Z",
            "trace": [
                {"role": "agent", "step": 1, "action": "triage", "output": "旧判断", "reason": "旧理由",
                 "note_id": "old:0", "source_seq": 2, "source": "trace_note"},
                {"role": "user", "step": 1, "ts": 1000, "content": "旧用户事件", "source_seq": 1},
            ],
        })
        original["notes"][0]["args"].update({"routed": ["inference/vllm-ascend"], "scope": "full"})
        base = store.do_apply(self.root, original)
        self.assertTrue(base["ok"])
        report = store.do_apply_report(self.root, {
            "harness_session": "session-old", "filename": "diag-1.yaml",
            "report_update": {
                "report_file": "diag-1.report.md", "panel_fields": {"incident_env": "旧环境"},
                "basis_seq": 10, "basis_version": "v10", "report_event_id": "report:10:old",
            },
        })
        self.assertTrue(report["ok"])

        resume = {
            "filename": "diag-1.yaml", "resume_from": "diag-1",
            "header": {
                "session_id": "new-slug", "harness_session": "session-new", "current_step": 2,
                "created_at": "2026-12-16T00:00:00.000Z", "updated_at": "2026-12-16T00:00:01.000Z",
                "trace": [
                    {"role": "user", "step": 2, "ts": 2000, "content": "新用户事件", "source_seq": 1},
                    {"role": "agent", "step": 2, "action": "resume", "output": "续接 diag-1，恢复到 step 2",
                     "reason": "恢复旧诊断", "scope": "full", "resume_from": "diag-1",
                     "harness_session": "session-new", "note_id": "new:0", "source_seq": 2, "source": "trace_note"},
                ],
                "facts": [], "gaps": [], "offload_session_seq": 3, "offload_substantive_seq": 2,
                "offload_scope": "full", "offload_report_requested": False,
            },
            "notes": [{"id": "new:0", "seq": 2, "ts": 2000, "args": {
                "step": 2, "action": "resume", "output": "续接 diag-1，恢复到 step 2",
                "reason": "恢复旧诊断", "scope": "full", "resume_from": "diag-1",
            }}],
        }
        out = store.do_apply(self.root, resume)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["filename"], "diag-1.yaml")
        self.assertEqual(out["resume_offset"], 10)
        self.assertEqual(out["session_seq"], 13)
        self.assertEqual(out["substantive_seq"], 12)
        self.assertEqual(out["report_status"], "stale")
        self.assertEqual(out["report_new_records"], 2)
        doc = yaml.safe_load((self.root / "traces" / "diag-1.yaml").read_text(encoding="utf-8"))
        self.assertEqual(doc["session_id"], "diag-1")
        self.assertEqual(doc["harness_session"], "session-old")
        self.assertEqual(doc["created_at"], "2026-12-15T00:00:00.000Z")
        self.assertEqual(doc["offload_seq_offset"], 10)
        self.assertEqual(doc["offload_resume_session"], "session-new")
        self.assertEqual(doc["offload_report_requested"], False)
        self.assertEqual([e.get("action") for e in doc["trace"] if e.get("role") == "agent"],
                         ["triage", "report", "resume"])
        self.assertEqual([e.get("harness_session") for e in doc["trace"] if e.get("action") == "resume"], ["session-new"])
        self.assertEqual(len([e for e in doc["trace"] if e.get("role") == "user"]), 2)
        # 同一会话再次刷写：不重复追加旧事件或新事件，续接偏移不累加。
        out2 = store.do_apply(self.root, resume)
        self.assertEqual(out2["resume_offset"], 10)
        self.assertEqual(out2["session_seq"], 13)
        doc2 = yaml.safe_load((self.root / "traces" / "diag-1.yaml").read_text(encoding="utf-8"))
        self.assertEqual(len(doc2["trace"]), len(doc["trace"]))

    def test_resume_can_take_over_manual_trace_and_missing_target_fails(self):
        traces = self.root / "traces"
        (traces / "old-manual.yaml").write_text(
            "session_id: old-manual\nharness_session: session-original\ncreated_at: '2026-12-01T00:00:00.000Z'\n"
            "status: in_progress\ntrace:\n- role: agent\n  action: triage\n  step: 1\n  output: 旧手工事件\n",
            encoding="utf-8",
        )
        missing = store.do_apply(self.root, {
            "filename": "new.yaml", "resume_from": "no-such-trace",
            "header": {"session_id": "new", "harness_session": "session-new", "trace": [],
                       "facts": [], "gaps": [], "offload_session_seq": 1, "offload_substantive_seq": 1},
            "notes": [],
        })
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["code"], "E_RESUME_TARGET_NOT_FOUND")
        resume = {
            "filename": "new.yaml", "resume_from": "old-manual",
            "header": {"session_id": "new", "harness_session": "session-new", "current_step": 2,
                       "created_at": "2026-12-16T00:00:00.000Z", "trace": [
                           {"role": "agent", "step": 2, "action": "resume", "output": "续接手工单",
                            "reason": "恢复", "harness_session": "session-new", "note_id": "res:0",
                            "source_seq": 1, "source": "trace_note", "scope": "full"},
                       ], "facts": [], "gaps": [], "offload_session_seq": 1,
                       "offload_substantive_seq": 1, "offload_scope": "full", "offload_report_requested": False},
            "notes": [{"id": "res:0", "seq": 1, "ts": 1000, "args": {
                "step": 2, "action": "resume", "output": "续接手工单", "reason": "恢复",
                "scope": "full", "resume_from": "old-manual",
            }}],
        }
        out = store.do_apply(self.root, resume)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["filename"], "old-manual.yaml")
        doc = yaml.safe_load((traces / "old-manual.yaml").read_text(encoding="utf-8"))
        self.assertEqual(doc["trace_producer"], store.PRODUCER)
        self.assertEqual(doc["session_id"], "old-manual")
        self.assertEqual(doc["harness_session"], "session-original")
        self.assertEqual(doc["trace"][0]["output"], "旧手工事件")
        self.assertEqual(doc["trace"][-1]["action"], "resume")

    def test_report_fail_does_not_change_judgments(self):
        out = store.do_apply(self.root, plan(seq=1))
        path = Path(out["path"])
        before = yaml.safe_load(path.read_text(encoding="utf-8"))
        res = store.do_report_fail(self.root, {
            "harness_session": "session-abc12345", "filename": path.name,
            "basis_seq": 4, "error": "lint failed",
        })
        self.assertTrue(res["ok"])
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["report_status"], "failed")
        self.assertEqual(doc["report_error"], "lint failed")
        self.assertEqual(doc["trace"], before["trace"])

    def test_report_start_running_then_ok_and_stale_after_new_records(self):
        out = store.do_apply(self.root, plan(seq=1))
        path = Path(out["path"])
        started = store.do_report_start(self.root, {
            "harness_session": "session-abc12345", "filename": path.name,
        })
        self.assertTrue(started["ok"])
        self.assertEqual(started["report_status"], "running")
        self.assertTrue(started["report_started_at"])
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["report_status"], "running")
        self.assertTrue(doc["report_started_at"])

        rep = store.do_apply_report(self.root, {
            "harness_session": "session-abc12345", "filename": path.name,
            "report_update": {
                "report_file": "2026-12-15-trace-abc12345.report.md",
                "panel_fields": {"incident_env": "A2"},
                "basis_seq": 1, "basis_version": "v1", "report_event_id": "report:1:a",
            },
        })
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["report_status"], "ok")

        # 报告生成期间又来新记录：状态保持 running，完成后依据版本落后就落 stale。
        restarted = store.do_report_start(self.root, {
            "harness_session": "session-abc12345", "filename": path.name,
        })
        self.assertEqual(restarted["report_status"], "running")
        later = plan(seq=3, notes=[{
            "id": "n:0", "seq": 3, "ts": 3000, "args": {
                "step": 4, "action": "feedback", "case": "DEMO-CASE-1", "outcome": "not_resolved",
                "output": "还没好", "reason": "复现",
            },
        }])
        during = store.do_apply(self.root, later)
        self.assertTrue(during["ok"])
        self.assertEqual(during["report_status"], "running")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["report_status"], "running")
        self.assertEqual(doc["report_new_records"], 2)

        stale = store.do_apply_report(self.root, {
            "harness_session": "session-abc12345", "filename": path.name,
            "report_update": {
                "report_file": "2026-12-15-trace-abc12345.report.md",
                "panel_fields": {"incident_env": "A2"},
                "basis_seq": 1, "basis_version": "v1", "report_event_id": "report:1:a",
            },
        })
        self.assertTrue(stale["ok"])
        self.assertEqual(stale["report_status"], "stale")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["report_status"], "stale")
        self.assertEqual(doc["report_new_records"], 2)

    def test_report_start_then_fail_sets_failed_and_error(self):
        out = store.do_apply(self.root, plan(seq=1))
        path = Path(out["path"])
        self.assertTrue(store.do_report_start(self.root, {
            "harness_session": "session-abc12345", "filename": path.name,
        })["ok"])
        res = store.do_report_fail(self.root, {
            "harness_session": "session-abc12345", "filename": path.name,
            "basis_seq": 1, "error": "model unavailable",
        })
        self.assertTrue(res["ok"])
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["report_status"], "failed")
        self.assertEqual(doc["report_error"], "model unavailable")

    def test_missing_report_basis_does_not_invent_new_record_count(self):
        out = store.do_apply(self.root, plan(seq=1))
        path = Path(out["path"])
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc["report_file"] = "2026-12-15-trace-abc12345.report.md"
        doc["report_status"] = "ok"
        doc["report_basis_seq"] = None
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        later = store.do_apply(self.root, plan(seq=40))
        self.assertEqual(later["report_status"], "stale")
        self.assertEqual(later["report_new_records"], 0)

    def test_empty_or_non_numeric_report_basis_is_tolerated(self):
        for raw in ("", "not-a-number"):
            with self.subTest(raw=raw):
                out = store.do_apply(self.root, plan(seq=1))
                path = Path(out["path"])
                doc = yaml.safe_load(path.read_text(encoding="utf-8"))
                doc["report_file"] = "2026-12-15-trace-abc12345.report.md"
                doc["report_status"] = "ok"
                doc["report_basis_seq"] = raw
                path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
                later = store.do_apply(self.root, plan(seq=40))
                self.assertTrue(later["ok"])
                self.assertEqual(later["report_status"], "stale")
                self.assertEqual(later["report_new_records"], 0)

    def test_cli_writes_non_gbk_panel_fields_on_gbk_stdout(self):
        out = store.do_apply(self.root, plan(seq=1))
        filename = Path(out["path"]).name
        plan_path = self.root / "plan.json"
        plan_path.write_text(json.dumps({
            "harness_session": "session-abc12345", "filename": filename,
            "report_update": {
                "report_file": filename.replace(".yaml", ".report.md"),
                "panel_fields": {"incident_env": {"note": "prefill ↔ decode 双向 🚀"}},
                "basis_seq": 1, "basis_version": "v1", "report_event_id": "report:1:gbk",
            },
        }, ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, PYTHONIOENCODING="gbk", PYTHONUTF8="0")
        proc = subprocess.run(
            [sys.executable, str(HELPER), "apply-report", "--root", str(self.root), "--plan", str(plan_path)],
            capture_output=True, env=env, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        payload = json.loads(proc.stdout.decode("utf-8"))
        self.assertTrue(payload["ok"], payload)
        self.assertEqual(payload["report_status"], "ok")
        doc = yaml.safe_load(Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["report_status"], "ok")
        self.assertEqual(doc["incident_env"], {"note": "prefill ↔ decode 双向 🚀"})
        self.assertTrue(any(r.get("kind") == "report_revision" for r in doc.get("revisions", [])))


if __name__ == "__main__":
    unittest.main()
