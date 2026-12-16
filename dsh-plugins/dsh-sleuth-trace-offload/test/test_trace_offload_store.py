#!/usr/bin/env python3
import importlib.util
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

    def test_manual_trace_is_not_overwritten(self):
        traces = self.root / "traces"
        (traces / "2026-12-15-trace-abc12345.yaml").write_text(
            "session_id: x\nharness_session: session-abc12345\ntrace: []\n", encoding="utf-8")
        out = store.do_apply(self.root, plan(seq=1))
        self.assertFalse(out["ok"])
        self.assertEqual(out["code"], "E_MANUAL_TRACE")
        text = (traces / "2026-12-15-trace-abc12345.yaml").read_text(encoding="utf-8")
        self.assertNotIn("trace_producer", text)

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


if __name__ == "__main__":
    unittest.main()
