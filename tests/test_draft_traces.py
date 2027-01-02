"""定时起草的本地边界和手动沉淀兼容性。"""
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import draft_traces as auto  # noqa: E402
import pack_traces  # noqa: E402
import trace_transition as tt  # noqa: E402
import _trace_state as state  # noqa: E402
from tests.groom_fixtures import env, git, run_py  # noqa: E402


class _FixedTime:
    def time(self):
        return 1767225660.5

    def time_ns(self):
        return 1767225660500000000


class DraftTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        git(self.root, "init", "-q")
        self.inbox = self.root / "postmortems/inbox"
        self.inbox.mkdir(parents=True)
        self.traces = self.root / "traces"
        self.traces.mkdir()
        self.path = self.traces / "one.yaml"
        self.path.write_text("session_id: one\nstatus: resolved\nsummary: 合成诊断\n", encoding="utf-8")
        (self.traces / "drafting.json").write_text(json.dumps(
            {"id": "42", "action": "enable", "repo": str(ROOT)}), encoding="utf-8")
        self.case = dict(id="demo", source_session="one", title="模拟", category="interrupt",
                         symptoms=["failed"], quickly_check={"primary": {"command_template": "echo a", "expected": "a"}},
                         diagnosis=[{"check": "验证配置"}], root_cause="模拟", fix="检查配置",
                         severity="benign", fix_type="config-change")
        self.item = auto.scan(self.root)["items"][0]

    def save(self, request="42"):
        return auto.save(self.root, ROOT, request, dict(self.item, markdown="模拟复盘",
                         yaml=yaml.safe_dump({"cases": [self.case]})))

    def _load_store(self):
        import importlib.util
        helper = ROOT / "dsh-plugins" / "dsh-sleuth-trace-offload" / "py" / "trace_offload_store.py"
        spec = importlib.util.spec_from_file_location("trace_offload_store_for_draft_test", helper)
        store = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(store)
        return store

    def _transition_args(self, **kw):
        from argparse import Namespace
        values = dict(dry_run=False, scheme_version=None, expect_sha256=None, to=None,
                      field=None, report_source=None, report_result=None, report_note=None,
                      retract_report=False, retract_source=None, retract_result=None,
                      retract_note=None, undo_log=None, by="user", source="panel",
                      content_file=None, verdict=None, review_note=None, state=None,
                      case_id=None, inbox_path=None, candidate_index=None,
                      candidate_summary=None, ref_id=None, revert_candidate=False,
                      reopen=False, correct_ending=False, backfill_ending=False, kind=None,
                      handed_to=None, duplicate_of=None, note=None, summary=None,
                      severity=None, fix_emitted=None, stop_reason=None)
        values.update(kw)
        return Namespace(**values)

    def _write_report_traces(self, *, case=True, report_ts=1767225600000):
        doc = {
            "session_id": "one",
            "trace_schema": "ascend-sleuth-trace/2",
            "trace_producer": "dsh-sleuth-trace-offload",
            "status": "resolved",
            "summary": "合成诊断",
            "current_step": 4,
            "offload_substantive_seq": 4,
            "offload_session_seq": 4,
            "feedback": {"case": "CASE-A" if case else "", "outcome": "pending", "confirmed_at": ""},
            "trace": [{"role": "user", "step": 1, "ts": report_ts, "content": "合成现场"}],
        }
        if case:
            doc["active_case"] = "CASE-A"
        self.path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def _produce_report_and_confirm(self, *, case=True):
        self._write_report_traces(case=case)
        report = self.path.with_suffix(".report.md")
        report.write_text("合成报告", encoding="utf-8")
        store = self._load_store()
        plan = {"filename": "one.yaml", "harness_session": "h1", "report_update": {
            "report_file": report.name, "basis_seq": 4, "basis_version": "v4",
            "report_event_id": "r1"}}
        with patch.object(store, "time", _FixedTime()):
            result = store.do_apply_report(self.root, plan)
        self.assertTrue(result["ok"], result)
        with patch.object(tt, "now_iso", return_value="2026-01-01T00:02:00+00:00"):
            tt.apply_transition(ROOT, self.traces, "one", self._transition_args(
                field="report", report_source="field", report_result="from_report"))
        return report

    def test_incomplete_git_environment(self):
        child = dict(env(), GIT_CONFIG_COUNT="1", PYTHONPATH=str(ROOT / "scripts"))
        child.pop("GIT_CONFIG_KEY_0", None)
        script = self.root / "scripts/draft_traces.py"
        script.parent.mkdir()
        shutil.copyfile(ROOT / "scripts/draft_traces.py", script)
        (self.traces / "drafting.json").write_text(json.dumps(
            {"id": "42", "action": "enable", "repo": str(self.root)}), encoding="utf-8")
        with patch("tests.groom_fixtures.env", return_value=child):
            result = run_py(self.root, script, "--request", "42")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["items"], [self.item])

    def test_preflight_each_lock_directory(self):
        (self.traces / "drafting.json").write_text(json.dumps(
            {"id": "42", "action": "enable", "repo": str(ROOT), "sandboxMode": "workspace-write"}), encoding="utf-8")
        for folder in (self.inbox, self.traces, self.traces / ".offload-locks"):
            def deny(path, mode):
                if path.parent == folder or (path.parent.parent == folder and path.parent.name.startswith(".draft-probe-")):
                    raise PermissionError(13, "Access denied", str(path))
                return open(path, mode)

            with self.subTest(folder=folder), patch.object(sys, "platform", "win32"), \
                    patch.object(pack_traces, "open", create=True, side_effect=deny):
                with self.assertRaisesRegex(ValueError, "Windows 沙箱未授权该目录.*低完整性") as err:
                    auto.preflight(self.root, ROOT, "42")
                self.assertNotIn("切换会话", str(err.exception))
                self.assertIn(str(folder), str(err.exception))
        self.assertFalse(list(self.root.rglob("*.tmp")))
        self.assertFalse(list(self.root.rglob("*.lock")))

    def test_saved_draft_is_skipped_locally_but_available_to_recipient(self):
        key = self.save()["key"]
        self.assertTrue((self.inbox / (key + ".case.yaml")).exists())
        self.assertEqual((self.inbox / (key + ".md")).read_text(encoding="utf-8"), "模拟复盘")
        self.assertEqual(auto.load_text(self.path.read_text(encoding="utf-8"))["sedimented"]["state"], "submitted")
        self.assertEqual(auto.scan(self.root)["items"], [])
        self.assertFalse((self.inbox / ".groom").exists())
        self.assertFalse((self.traces / "exports").exists())

        original = self.path.read_bytes()
        (self.root / ".gitignore").write_text("traces/\n", encoding="utf-8")
        result = pack_traces.pack(self.root)
        receiver = self.root / "receiver"
        (receiver / "traces").mkdir(parents=True)
        with zipfile.ZipFile(result["path"]) as archive:
            (receiver / "traces/one.yaml").write_bytes(archive.read("one.yaml"))
        self.assertEqual(auto.scan(receiver)["items"][0]["sid"], "one")
        self.assertEqual(self.path.read_bytes(), original)

    def test_stale_grant_or_report(self):
        with self.assertRaises(ValueError):
            self.save("41")
        self.path.with_suffix(".report.md").write_text("补充报告", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.save()
        self.assertFalse(list(self.inbox.glob("*.md")))

    def test_defer_invalid_existing_reports_but_keep_reportless_traces(self):
        original = self.path.read_bytes()
        report = self.path.with_suffix(".report.md")
        variants = [
            {"report_status": status} for status in ("stale", "failed", "running")
        ] + [
            {"report_mode": "off"}, {"report_mode": False},
            {"revisions": [{"at": "2026-12-03", "by": "user", "kind": "fact_corrected"}],
             "feedback": {"outcome": "resolved", "confirmed_at": "2026-12-02"},
             "trace": [{"action": "report", "ts": "2026-12-01"}]},
            {"trace": [{"action": "report", "ts": "2026-12-01"},
                       {"role": "user", "ts": "2026-12-03", "content": "新事实"}],
             "feedback": {"outcome": "resolved", "confirmed_at": "2026-12-02"}},
            {"report_status": "ok", "report_basis_seq": 4, "offload_substantive_seq": 7,
             "report_new_records": 3,
             "feedback": {"outcome": "resolved", "confirmed_at": "2026-12-02"},
             "trace": [{"action": "report", "ts": "2026-12-01"}]},
            {"reports": [{"at": "2026-12-02", "source": "vendor", "result": "from_report"}],
             "trace": [{"action": "report", "ts": "2026-12-01"}]},
        ]
        for fields in variants:
            for declared in (False, True):
                with self.subTest(fields=fields, declared=declared):
                    doc = yaml.safe_load(original)
                    doc.update(fields)
                    if declared:
                        doc["report_file"] = "one.report.md"
                    text = yaml.safe_dump(doc)
                    if fields.get("report_mode") is False:
                        text = text.replace("report_mode: false", "report_mode: off")
                    self.path.write_text(text, encoding="utf-8")
                    # 没有同名报告时，仍可只根据合法诊断起草。
                    self.assertEqual(len(auto.scan(self.root)["items"]), 1)
                    report.write_text("旧报告", encoding="utf-8")
                    self.assertEqual(auto.scan(self.root), {"items": [], "errors": 0})
                    # 日常收集仍保留报告原文。
                    self.assertEqual(pack_traces.read_trace(self.path, exporting=True)[1][report.name],
                                     report.read_bytes())
                    report.unlink()

    def test_report_becoming_invalid_after_scan_cannot_save(self):
        report = self.path.with_suffix(".report.md")
        report.write_text("正常报告", encoding="utf-8")
        original = self.path.read_bytes()
        for fields in ({"report_status": "stale"}, {"report_status": "failed"},
                       {"report_status": "running"}, {"report_mode": "off"},
                       {"report_mode": False},
                       {"revisions": [{"at": "2026-12-03", "by": "user", "kind": "fact_corrected"}],
                        "trace": [{"action": "report", "ts": "2026-12-01"}]}):
            with self.subTest(fields=fields):
                self.path.write_bytes(original)
                self.item = auto.scan(self.root)["items"][0]
                doc = yaml.safe_load(original)
                doc.update(fields)
                self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
                before = self.path.read_bytes()
                with self.assertRaisesRegex(ValueError, "来源已变化"):
                    self.save()
                self.assertEqual(self.path.read_bytes(), before)
                self.assertFalse(list(self.inbox.glob("*.md")))
                self.assertFalse(list(self.inbox.glob("*.case.yaml")))

    def test_current_report_can_be_saved(self):
        doc = yaml.safe_load(self.path.read_bytes())
        doc.update(report_status="ok", report_file="one.report.md",
                   feedback={"outcome": "resolved", "confirmed_at": "2026-12-01"},
                   trace=[{"action": "report", "ts": "2026-12-02"}])
        self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        self.path.with_suffix(".report.md").write_text("当前报告", encoding="utf-8")
        self.item = auto.scan(self.root)["items"][0]
        self.assertTrue(self.item["report"])
        self.assertTrue(self.save()["key"])

    def _assert_positive_confirmation(self, case):
        report = self._produce_report_and_confirm(case=case)
        doc = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        derived = state.derive(doc, set())
        self.assertTrue(derived["closed"])
        self.assertEqual(doc["report_status"], "ok")
        self.assertTrue(derived["reportStale"])
        self.assertEqual(doc["feedback"]["outcome"], "resolved")
        self.assertEqual(doc["reports"][-1]["at"], "2026-01-01T00:02:00+00:00")
        events = [e for e in doc.get("trace") or [] if e.get("action") == "feedback"]
        if case:
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["outcome"], "resolved")
            self.assertEqual(events[0]["case"], "CASE-A")
        else:
            self.assertEqual(events, [])
        result = auto.scan(self.root)
        self.assertEqual(result["errors"], 0)
        self.assertEqual([item["sid"] for item in result["items"]], ["one"])
        self.item = result["items"][0]
        self.assertEqual(self.item["report"],
                         pack_traces.hashlib.sha256(report.read_bytes()).hexdigest())
        key = self.save()["key"]
        self.assertTrue((self.inbox / (key + ".md")).exists())
        self.assertTrue((self.inbox / (key + ".case.yaml")).exists())
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 0})
        exported = pack_traces.read_trace(self.path, exporting=True)
        self.assertEqual(exported[1][report.name], report.read_bytes())

    def test_positive_confirmation_with_case_scans_and_saves_once(self):
        self._assert_positive_confirmation(case=True)

    def test_positive_confirmation_without_case_scans_and_saves_once(self):
        self._assert_positive_confirmation(case=False)

    def test_positive_confirmation_with_only_confirmed_at(self):
        doc = yaml.safe_load(self.path.read_bytes())
        doc.update(
            report_status="ok",
            feedback={"outcome": "resolved", "confirmed_at": "2026-12-02T00:02:00+00:00"},
            trace=[{"action": "report", "ts": "2026-12-01T00:01:00+00:00"}])
        self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        self.path.with_suffix(".report.md").write_text("当前报告", encoding="utf-8")
        result = auto.scan(self.root)
        self.assertEqual(result["errors"], 0)
        self.assertEqual([item["sid"] for item in result["items"]], ["one"])

    def test_fact_correction_before_report_does_not_block(self):
        doc = yaml.safe_load(self.path.read_bytes())
        doc.update(
            report_status="ok",
            feedback={"outcome": "resolved", "confirmed_at": "2026-12-02T00:02:00+00:00"},
            revisions=[{"at": "2026-12-01T00:00:30+00:00", "by": "user", "kind": "fact_corrected"}],
            trace=[{"action": "report", "ts": "2026-12-01T00:01:00+00:00"}])
        self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        self.path.with_suffix(".report.md").write_text("当前报告", encoding="utf-8")
        self.assertEqual([item["sid"] for item in auto.scan(self.root)["items"]], ["one"])

    def test_fact_correction_after_report_blocks_until_rebuilt(self):
        self._produce_report_and_confirm(case=True)
        self.assertEqual(len(auto.scan(self.root)["items"]), 1)
        content = self.root / "content.json"
        content.write_text(json.dumps(
            {"set": {"summary": "更正后的摘要"}, "kind": "fact_corrected", "reason": "补充事实"},
            ensure_ascii=False), encoding="utf-8")
        with patch.object(tt, "now_iso", return_value="2026-01-01T00:03:00+00:00"):
            tt.apply_transition(ROOT, self.traces, "one", self._transition_args(
                field="content", content_file=str(content), by="user"))
        doc = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        self.assertEqual(doc["status"], "resolved")
        self.assertEqual(doc["report_status"], "ok")
        self.assertEqual(doc["report_basis_seq"], 4)
        self.assertEqual(doc["offload_substantive_seq"], 4)
        self.assertEqual(doc["revisions"][-1]["kind"], "fact_corrected")
        self.assertEqual(doc["revisions"][-1]["at"], "2026-01-01T00:03:00+00:00")
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 0})
        # 后台生成报告自己写的修订不算新事实。
        doc["revisions"] = [{"at": "2026-01-01T00:04:00+00:00",
                             "by": "background_report", "kind": "report_revision"}]
        self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        self.assertEqual(len(auto.scan(self.root)["items"]), 1)
        # 后台新事实把报告标成 stale 后仍然暂缓。
        doc.update(offload_substantive_seq=7, report_basis_seq=4, report_status="stale",
                   report_new_records=3)
        self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 0})

    def test_stale_detection_uses_timestamps_not_trace_order(self):
        doc = yaml.safe_load(self.path.read_bytes())
        doc.update(
            report_status="ok",
            feedback={"outcome": "resolved", "confirmed_at": "2026-12-02T00:02:00+00:00"},
            trace=[{"role": "user", "ts": "2026-12-03T00:03:00+00:00", "content": "新事实"},
                   {"action": "report", "ts": "2026-12-01T00:01:00+00:00"}])
        self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        self.path.with_suffix(".report.md").write_text("当前报告", encoding="utf-8")
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 0})

    def test_same_second_fact_correction_is_not_treated_as_earlier(self):
        self._produce_report_and_confirm(case=True)
        doc = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        report_ms = 1767225660057
        doc["trace"] = [e for e in doc["trace"] if e.get("action") != "report"]
        doc["trace"].append({"action": "report", "ts": report_ms})
        for at, blocked in (
            ("2026-01-01T00:01:00+00:00", True),       # 旧秒精度落回同一秒，不能判序
            ("2026-01-01T00:01:00.057+00:00", True),   # 与报告同一毫秒
            ("2026-01-01T00:01:00.424+00:00", True),   # 同秒更晚
            ("2026-01-01T00:01:00.042+00:00", False),  # 同秒更早，明确在报告前
        ):
            with self.subTest(at=at, blocked=blocked):
                doc["revisions"] = [{"at": at, "by": "user", "kind": "fact_corrected"}]
                self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
                result = auto.scan(self.root)
                self.assertEqual(len(result["items"]), 0 if blocked else 1)
                self.assertEqual(result["errors"], 0)

    def test_old_yaml_time_types_block_same_second_correction(self):
        self.path.with_suffix(".report.md").write_text("当前报告", encoding="utf-8")
        for at_line in (
            "at: 2026-01-01T00:01:00+00:00",
            "at: '2026-01-01T00:01:00+00:00'",
            "at: 2026-01-01",
        ):
            with self.subTest(at_line=at_line):
                self.path.write_text(
                    "session_id: one\nstatus: resolved\nsummary: observed\n"
                    "report_status: ok\nreport_mode: full\n"
                    "feedback:\n  outcome: resolved\n"
                    "  confirmed_at: '2026-01-01T00:02:00+00:00'\n"
                    "reports:\n- at: '2026-01-01T00:02:00+00:00'\n  source: field\n  result: from_report\n"
                    "trace:\n- action: report\n  ts: 1767225660057\n"
                    "revisions:\n- " + at_line + "\n  by: user\n  kind: fact_corrected\n",
                    encoding="utf-8")
                parsed = yaml.safe_load(self.path.read_text(encoding="utf-8"))
                self.assertIn(type(parsed["revisions"][0]["at"]).__name__,
                              ("datetime", "date", "str"))
                result = auto.scan(self.root)
                self.assertEqual(result, {"items": [], "errors": 0})

    def test_report_without_timestamp_does_not_skip_fact_correction(self):
        self.path.write_text(
            "session_id: one\nstatus: resolved\nsummary: observed\n"
            "report_status: ok\nreport_mode: full\n"
            "trace:\n- {role: agent, step: 6, action: report, output: 报告}\n"
            "revisions:\n- at: '2026-01-01T00:01:00.300+00:00'\n  by: user\n  kind: fact_corrected\n",
            encoding="utf-8")
        self.path.with_suffix(".report.md").write_text("当前报告", encoding="utf-8")
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 0})

    def test_untimed_early_event_is_history_but_later_untimed_fact_blocks(self):
        self.path.with_suffix(".report.md").write_text("当前报告", encoding="utf-8")
        base = {
            "session_id": "one", "status": "resolved", "summary": "observed",
            "report_status": "ok", "report_mode": "full",
            "trace": [{"role": "agent", "step": 1, "action": "triage"},
                      {"action": "report", "ts": 1767225660057}],
        }
        self.path.write_text(yaml.safe_dump(base, allow_unicode=True, sort_keys=False),
                             encoding="utf-8")
        scan = auto.scan(self.root)
        self.assertEqual(scan["errors"], 0)
        self.assertEqual([item["sid"] for item in scan["items"]], ["one"])
        base.update(
            feedback={"outcome": "resolved", "confirmed_at": "2026-01-01T00:02:00+00:00"},
            reports=[{"at": "2026-01-01T00:02:00+00:00", "source": "field", "result": "from_report"}])
        base["trace"].append({"action": "feedback", "at": "2026-01-01T00:02:00+00:00",
                              "outcome": "resolved"})
        self.path.write_text(yaml.safe_dump(base, allow_unicode=True, sort_keys=False),
                             encoding="utf-8")
        scan = auto.scan(self.root)
        self.assertEqual(scan["errors"], 0)
        self.assertEqual([item["sid"] for item in scan["items"]], ["one"])
        base["trace"].append({"role": "user", "step": 2, "content": "报告后新增事实"})
        self.path.write_text(yaml.safe_dump(base, allow_unicode=True, sort_keys=False),
                             encoding="utf-8")
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 0})

    def test_untimed_event_source_seq_uses_top_level_report_basis(self):
        self.path.with_suffix(".report.md").write_text("当前报告", encoding="utf-8")
        doc = {
            "session_id": "one", "status": "resolved", "summary": "observed",
            "report_status": "ok", "report_mode": "full", "report_basis_seq": 4,
            "feedback": {"outcome": "resolved", "confirmed_at": "2026-01-01T00:02:00+00:00"},
            "reports": [{"at": "2026-01-01T00:02:00+00:00", "source": "field",
                         "result": "from_report"}],
            "trace": [
                {"role": "agent", "action": "triage", "step": 1, "source_seq": 7},
                {"action": "report", "step": 6, "ts": 1767225660057},
                {"action": "feedback", "at": "2026-01-01T00:02:00+00:00", "outcome": "resolved"},
            ],
        }
        self.path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
                             encoding="utf-8")
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 0})
        doc["trace"][0]["source_seq"] = 3
        self.path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
                             encoding="utf-8")
        scan = auto.scan(self.root)
        self.assertEqual(scan["errors"], 0)
        self.assertEqual([item["sid"] for item in scan["items"]], ["one"])

    def test_numeric_second_precision_matches_equivalent_representations(self):
        self.path.with_suffix(".report.md").write_text("当前报告", encoding="utf-8")
        for value, expected in (
            ("1767225660", 0),
            (1767225660, 0),
            (1767225660.042, 1),
            (1767225660042, 1),
        ):
            with self.subTest(value=value, expected=expected):
                doc = {
                    "session_id": "one", "status": "resolved", "summary": "observed",
                    "report_status": "ok", "report_mode": "full",
                    "feedback": {"outcome": "resolved",
                                 "confirmed_at": "2026-01-01T00:02:00+00:00"},
                    "reports": [{"at": "2026-01-01T00:02:00+00:00", "source": "field",
                                 "result": "from_report"}],
                    "trace": [
                        {"role": "agent", "step": 2, "action": "check", "ts": value},
                        {"action": "report", "ts": 1767225660057},
                        {"action": "feedback", "at": "2026-01-01T00:02:00+00:00",
                         "outcome": "resolved"},
                    ],
                }
                self.path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
                                     encoding="utf-8")
                scan = auto.scan(self.root)
                self.assertEqual(scan["errors"], 0)
                self.assertEqual(len(scan["items"]), expected)

    def test_zip_restores_confirmed_report_for_receiver(self):
        report = self._produce_report_and_confirm(case=True)
        self.item = auto.scan(self.root)["items"][0]
        self.save()
        original = self.path.read_bytes()
        (self.root / ".gitignore").write_text("traces/\n", encoding="utf-8")
        result = pack_traces.pack(self.root)
        receiver = self.root / "receiver"
        (receiver / "traces").mkdir(parents=True)
        with zipfile.ZipFile(result["path"]) as archive:
            (receiver / "traces/one.yaml").write_bytes(archive.read("one.yaml"))
            (receiver / "traces/one.report.md").write_bytes(archive.read("one.report.md"))
        scanned = auto.scan(receiver)
        self.assertEqual(scanned["errors"], 0)
        self.assertEqual([item["sid"] for item in scanned["items"]], ["one"])
        self.assertEqual(scanned["items"][0]["report"],
                         pack_traces.hashlib.sha256(report.read_bytes()).hexdigest())
        self.assertEqual(self.path.read_bytes(), original)

    def test_state_change_during_save_rolls_back_draft(self):
        report = self.path.with_suffix(".report.md")
        report.write_text("正常报告", encoding="utf-8")
        self.item = auto.scan(self.root)["items"][0]
        submit = auto.mark_submitted

        def update_before_submit(*args, **kwargs):
            doc = yaml.safe_load(self.path.read_bytes())
            doc["report_status"] = "running"
            self.path.write_text(yaml.safe_dump(doc), encoding="utf-8")
            return submit(*args, **kwargs)

        with patch.object(auto, "mark_submitted", side_effect=update_before_submit):
            with self.assertRaisesRegex(ValueError, "别处被改过"):
                self.save()
        self.assertEqual(yaml.safe_load(self.path.read_bytes())["report_status"], "running")
        self.assertNotIn("sedimented", yaml.safe_load(self.path.read_bytes()))
        self.assertFalse(list(self.inbox.glob("*.md")))
        self.assertFalse(list(self.inbox.glob("*.case.yaml")))

    def test_skip_all_sources_in_manual_draft(self):
        (self.traces / "two.yaml").write_bytes(b"session_id: two\nstatus: resolved\nsummary: ok\n")
        (self.inbox / "batch.case.yaml").write_text(
            "cases:\n  - source_session: one\n  - source_session: two\n", encoding="utf-8")
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 0})

    def test_reject_hardlinked_report(self):
        raw = self.traces / "raw.log"
        raw.write_bytes(b"private")
        self.path.with_suffix(".report.md").hardlink_to(raw)
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 1})

    def test_reopened_and_unreadable(self):
        self.path.write_text("session_id: one\nstatus: active\n", encoding="utf-8")
        (self.traces / "broken.yaml").write_text("[", encoding="utf-8")
        self.assertEqual(auto.scan(self.root), {"items": [], "errors": 1})
        with self.assertRaises(ValueError):
            self.save()

    def test_validation_and_rollback(self):
        self.case["source_session"] = "other"
        with self.assertRaises(ValueError):
            self.save()
        self.case["source_session"] = "one"
        with patch.object(auto, "mark_submitted", return_value=([], [], [("one", "记录已变化")])):
            with self.assertRaises(ValueError):
                self.save()
        self.assertEqual(auto.find_drafts(self.inbox), [])
        self.assertFalse(list(self.inbox.glob("*.md")))
