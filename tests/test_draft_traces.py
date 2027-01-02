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
from tests.groom_fixtures import env, git, run_py  # noqa: E402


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
                with self.assertRaisesRegex(ValueError, "Windows 沙箱未授权该目录.*低完整性.*完全权限") as err:
                    auto.preflight(self.root, ROOT, "42")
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
            {"feedback": {"outcome": "resolved", "confirmed_at": "2026-12-02"},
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
                       {"report_status": "running"}, {"report_mode": "off"}):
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
