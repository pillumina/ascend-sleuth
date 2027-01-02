"""本地诊断打包。只使用临时 Git 仓库与合成诊断。"""
import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pack_traces as auto  # noqa: E402
from tests.groom_fixtures import env, git, run_py  # noqa: E402


class TracePackTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Windows 临时目录可能含 RUNNER~1。直接测 collect 和 read_trace 时也要像 pack 一样先展开短路径。
        self.repo = Path(tmp.name).resolve() / "repo"
        self.traces = self.repo / "traces"
        self.traces.mkdir(parents=True)
        git(self.repo, "init", "-q")
        (self.repo / ".gitignore").write_text("traces/\n", encoding="utf-8")
        self.zip = self.traces / "exports" / auto.ARCHIVE
        self.index = self.zip.with_name(".packed.json")

    def trace(self, sid, **fields):
        path = self.traces / f"{sid}.yaml"
        text = yaml.safe_dump({"session_id": sid, "status": "resolved", "summary": "合成诊断", **fields},
                              allow_unicode=True, sort_keys=False)
        path.write_text(text, encoding="utf-8")
        return path

    def collect(self, full=False):
        # 只测 ZIP 内容时，直接进入收集流程。目录权限、Git 忽略和加锁另走 pack。
        self.zip.parent.mkdir(exist_ok=True)
        return auto.collect(self.traces, self.zip, full, lambda: None, {})

    def contents(self, path=None):
        with zipfile.ZipFile(path or self.zip) as archive:
            names = archive.namelist()
            self.assertEqual(len(names), len(set(names)))
            return {name: archive.read(name) for name in names}

    def packed_index(self):
        return json.loads(self.index.read_text(encoding="utf-8"))

    def shared_logs(self):
        for sid in ("one", "two"):
            self.trace(sid, evidence={"file": "worker.log"})
            self.material(f"evidence/{sid}/worker.log", "private")
            self.material(f"redacted/{sid}/worker.log", "clean")

    def test_reopened_record_stays_until_material_is_removed(self):
        self.trace("one")
        self.assertEqual(self.collect()["removed"], 0)
        path = self.trace("one", status="in_progress", transitions=[{"action": "reopen"}])
        report = self.material("one.report.md", "仍在排查")
        result = self.collect()
        self.assertEqual((result["total"], result["changed"], result["removed"]), (1, 1, 0))
        packed = self.contents()
        self.assertEqual(packed["one.yaml"], path.read_bytes())
        self.assertEqual(packed["one.report.md"], report.read_bytes())
        report.unlink()
        result = self.collect()
        self.assertEqual((result["total"], result["changed"], result["removed"]), (0, 0, 1))
        self.assertEqual(self.contents(), {})

    def test_existing_exports_denied_before_lock(self):
        self.zip.parent.mkdir()
        self.zip.write_bytes(b"unchanged")
        config = dict(repo=str(self.repo), sandboxMode="workspace-write", id="1", action="enable")
        (self.traces / "packing.json").write_text(json.dumps(config), encoding="utf-8")
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(auto, "log_lock") as lock, \
                mock.patch.object(auto, "open", create=True, side_effect=PermissionError("denied")) as probe:
            with self.assertRaisesRegex(ValueError, "Windows 沙箱未授权该导出目录.*低完整性.*exports"):
                auto.pack(self.repo, request="1")
            probe.assert_called_once()
            lock.assert_not_called()
            with self.assertRaises(PermissionError):
                auto.pack(self.repo)
        self.assertEqual(self.zip.read_bytes(), b"unchanged")
        self.assertFalse(self.index.exists())

    def test_first_run_incremental_update_and_full_repack(self):
        keep = self.material("exports/keep.txt", "keep")
        self.assertEqual(auto.pack(self.repo)["total"], 0)
        self.assertFalse(self.zip.exists())
        self.assertEqual(keep.read_bytes(), b"keep")
        self.assertFalse(list(self.zip.parent.glob(".pack-probe-*")))
        path = self.trace("one", report_file="../other.md")
        before = path.read_bytes()
        report = self.material("one.report.md", "合成报告")
        self.material("../other.md", "unrelated")
        self.material("evidence/raw.yaml", "raw")
        self.assertEqual(auto.pack(self.repo)["changed"], 1)
        packed = self.contents()
        self.assertEqual(json.loads(packed.pop("one.evidence.json")),
                         {"session_id": "one", "inline": [], "files": [],
                          "fingerprint": self.packed_index()["members"]["one"]})
        self.assertEqual(packed, {"one.yaml": before, "one.report.md": report.read_bytes()})
        self.assertEqual(path.read_bytes(), before)
        stamp = self.zip.stat().st_mtime_ns
        self.trace("one", report_file="../other.md", updated_at="2026-01-02")
        self.assertEqual(auto.pack(self.repo)["changed"], 0)
        self.assertEqual(stamp, self.zip.stat().st_mtime_ns)
        self.trace("two")
        self.assertEqual(auto.pack(self.repo)["total"], 2)
        report.write_text("补充证据", encoding="utf-8")
        self.assertEqual(auto.pack(self.repo)["changed"], 1)
        self.assertEqual(self.contents()["one.report.md"], report.read_bytes())
        self.zip.rename(self.zip.with_name("moved.zip"))
        self.assertEqual(auto.pack(self.repo)["total"], 0)
        self.assertFalse(self.zip.exists())
        self.trace("two", root_cause="新证据")
        self.assertEqual(auto.pack(self.repo)["total"], 1)
        self.assertEqual(set(self.contents()), {"two.yaml", "two.evidence.json"})
        self.assertEqual(auto.pack(self.repo, full=True)["total"], 2)
        (self.traces / "two.yaml").write_text("status: in_progress\n", encoding="utf-8")
        self.assertEqual(auto.pack(self.repo)["total"], 1)
        self.assertNotIn("two.yaml", self.contents())
        self.trace("two", root_cause="新证据")
        self.assertEqual(auto.pack(self.repo)["total"], 2)

    def test_bad_inputs_do_not_leak_or_replace_pack(self):
        marker = "BAD_YAML_MARKER_7f3c9a"
        self.trace("ok")
        self.trace("bad").write_text(f"secret: [{marker}", encoding="utf-8")
        self.trace("other").write_text("session_id: mismatch\nstatus: resolved\n", encoding="utf-8")
        child = dict(env(), GIT_CONFIG_COUNT="1")
        child.pop("GIT_CONFIG_KEY_0", None)
        with mock.patch("tests.groom_fixtures.env", return_value=child):
            p = run_py(self.repo, ROOT / "scripts" / "pack_traces.py")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotIn(marker, p.stdout)
        self.assertNotIn(marker, p.stderr)
        self.assertEqual(json.loads(p.stdout)["errors"], ["bad.yaml", "other.yaml"])
        self.assertEqual(set(self.contents()), {"ok.yaml", "ok.evidence.json"})
        saved = self.zip.read_bytes()
        saved_index = self.index.read_bytes()
        self.trace("ok").write_text(f"bad: [{marker}", encoding="utf-8")
        with self.assertRaises(ValueError):
            auto.pack(self.repo)
        self.assertEqual(self.zip.read_bytes(), saved)
        self.assertEqual(self.index.read_bytes(), saved_index)

    def test_destination_and_request(self):
        self.trace("ok")
        for folder in ("public", "../outside", "traces/exports/../other"):
            with self.assertRaises(ValueError):
                auto.pack(self.repo, out=folder)
        cfg = self.traces / "packing.json"
        cfg.write_text(json.dumps({"id": "1", "repo": str(self.repo)}), encoding="utf-8")
        with self.assertRaises(ValueError):
            auto.pack(self.repo, request="2")
        self.assertFalse(self.zip.exists())
        self.assertEqual(auto.pack(self.repo, request="1")["total"], 1)
        with zipfile.ZipFile(self.zip, "w") as foreign:
            foreign.writestr("unrelated", b"other")
        with self.assertRaises(ValueError):
            auto.pack(self.repo, full=True)
        self.assertIn("unrelated", self.contents())

    def test_interrupt_retry_and_parallel_writers(self):
        self.trace("one")
        auto.pack(self.repo)
        before = self.zip.read_bytes(), self.index.read_bytes()
        self.trace("two")
        with mock.patch.object(auto.os, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                auto.pack(self.repo)
        self.assertEqual(before, (self.zip.read_bytes(), self.index.read_bytes()))
        self.assertFalse(list(self.zip.parent.glob("*.tmp")))
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(auto.pack, [self.repo] * 2))
        self.assertEqual(sum(r["changed"] for r in results), 1)
        self.assertEqual(set(self.contents()), {"one.yaml", "two.yaml", "one.evidence.json", "two.evidence.json"})

    def test_export_material_without_requiring_verified_feedback(self):
        pending = dict(status="in_progress", active_case="CASE-A", feedback={"outcome": "pending"})
        paths = [
            self.trace("closed"),
            self.trace("waiting", **pending, report_file="waiting.report.md"),
            self.trace("candidate", **pending, sediment_candidates=[{"kind": "case", "summary": "待验证"}]),
            self.trace("produced", **pending, sediment_candidates=[{"kind": "reference", "status": "produced"}]),
            self.trace("other", status="in_progress", reports=[{"source": "field", "result": "other_way"}]),
            self.trace("draft", **pending, sedimented={"state": "submitted", "inbox_path": "private",
                                                       "caseId": "private-case", "inboxPath": "private-path"}),
            self.trace("known", **pending, sedimented={"state": "knowledge", "case_id": "CASE-A"}),
            self.trace("archived", **pending, sedimented="archived"),
        ]
        self.trace("blank", status="in_progress", summary="", sediment_candidates=[], report_file="")
        self.trace("empty-resolved", summary="", ending={"kind": ""}, evidence={"files": []})
        self.trace("empty-candidates", status="in_progress", summary="", sediment_candidates=["  ", {"summary": ""}])
        self.trace("empty-report", status="in_progress", summary="")
        self.material("empty-report.report.md", "\ufeff   ")
        originals = {path: path.read_bytes() for path in paths}
        result = self.collect()
        self.assertEqual((result["total"], result["errors"]), (len(paths), []))
        packed = self.contents()
        self.assertEqual({name for name in packed if name.endswith(".yaml")}, {p.name for p in paths})
        for path, raw in originals.items():
            self.assertEqual(path.read_bytes(), raw)
            if path.stem != "draft":
                self.assertEqual(packed[path.name], raw)
        draft = yaml.safe_load(packed["draft.yaml"])
        self.assertEqual((draft["status"], draft["feedback"]), ("in_progress", pending["feedback"]))
        self.assertEqual(draft["sedimented"]["state"], "none")
        self.assertNotIn(b"private", packed["draft.yaml"])

    def test_automatic_drafting_still_requires_current_feedback(self):
        hit = {"active_case": "CASE-A", "feedback": {"case": "CASE-A", "outcome": "resolved"}}
        self.trace("accepted", **hit)
        self.trace("old-placeholder", active_case="pending-investigation")
        for status in ("in_progress", "archived", "escalated", "unknown"):
            self.trace(status, status=status, report_file="report.md", **hit)
        for outcome in ("pending", "partial", "not_resolved", ""):
            self.trace("outcome-" + outcome, active_case="CASE-A", feedback={"case": "CASE-A", "outcome": outcome})
        self.trace("wrong", active_case="CASE-A", feedback={"case": "CASE-B", "outcome": "resolved"})
        self.trace("orphan", feedback=hit["feedback"])
        self.trace("empty", active_case="CASE-A", feedback="resolved")
        self.trace("late-hit", **hit, trace=[{"action": "feedback", **hit["feedback"]},
                                            {"action": "hit", "case": "CASE-A"}])
        self.trace("stale-event", **hit, trace=[{"action": "feedback", "case": "CASE-B", "outcome": "resolved"}])
        self.trace("reopened", **hit, transitions=[{"action": "reopen", "at": "2026-12-01"}])
        for result in ("none", "partial", "other_way"):
            self.trace("field-" + result, reports=[{"source": "field", "result": result},
                                                    {"source": "vendor", "result": "from_report"}], **hit)
        self.trace("no-hit-negative", reports=[{"source": "field", "result": "none"}])
        self.trace("waiting", feedback_pending_since="2026-11-08")
        self.trace("skeleton", summary="")
        self.trace("prior-hit", active_case="CASE-A", feedback={**hit["feedback"], "confirmed_at": "2026-11-07"},
                   trace=[{"action": "hit", "case": "CASE-A", "at": "2026-11-08"}])
        eligible = {p.stem for p in self.traces.glob("*.yaml") if auto.read_trace(p)}
        self.assertEqual(eligible, {"accepted", "old-placeholder"})

    def material(self, name, text):
        path = self.traces / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_export_evidence_inventory_and_incremental_updates(self):
        ev = dict(inline="粘贴内容", files=["traces/evidence/one/sub/worker.log", "raw.log"],
                  quotes=[dict(file="sub/worker.log", line=2, quote="error"),
                          dict(file="lost.log", line=1, quote="timeout")])
        path = self.trace("one", trace=[dict(role="user", evidence=ev)],
                          failure_process={"nodes": [dict(quote="stopped", evidence={"file": "stop.txt"})]},
                          incident_timeline=[dict(evidence={"files": ["evidence/one/incident.yaml"]})])
        self.material("evidence/one/raw.log", "private")
        self.material("redacted/one/unused.txt", "private")
        self.material("evidence/one/unused.log", "private")
        self.material("redacted/one/incident.yaml", "event")
        self.material("redacted/one/stop.txt", "stopped")
        member = "redacted/one/sub/worker.log"
        copy = self.material(member, "error")
        self.assertEqual(set(auto.read_trace(path)[1]), {"one.yaml"})
        result = self.collect()
        self.assertEqual((result["attached"], result["originals"], result["omitted"]), (4, 1, 1))
        packed = self.contents()
        self.assertEqual(set(packed), {"one.yaml", "one.evidence.json", member, "evidence/one/raw.log",
                                       "redacted/one/incident.yaml", "redacted/one/stop.txt"})
        manifest = json.loads(packed["one.evidence.json"])
        self.assertEqual(manifest["inline"], ["trace[0].evidence.inline"])
        entries = {entry["ref"]: entry for entry in manifest["files"]}
        self.assertEqual(len(manifest["files"]), 5)
        self.assertEqual(entries["raw.log"]["status"], "original")
        self.assertEqual(packed[entries["raw.log"]["member"]], b"private")
        self.assertEqual(entries["lost.log"]["status"], "missing")
        self.assertTrue(entries["lost.log"]["quoted"])
        self.assertTrue(entries["sub/worker.log"]["quoted"])
        self.assertEqual(entries["sub/worker.log"]["member"], member)
        copy.write_bytes(b"updated")
        self.assertEqual(self.collect()["changed"], 1)
        self.assertEqual(self.contents()[member], b"updated")
        copy.unlink()
        self.assertEqual(self.collect()["changed"], 1)
        self.assertNotIn(member, self.contents())

    def test_shared_attachment_tracks_each_diagnosis_independently(self):
        first = self.trace("one", evidence={"file": "device/logs.zip", "quote": "error"})
        self.trace("two", evidence={"file": "copy.zip"})
        self.trace("three", evidence={"files": ["copy.zip", "missing", "../outside.log"]})
        self.material("evidence/one/device/logs.zip", "same")
        copy = self.material("evidence/two/copy.zip", "same")
        self.material("evidence/three/copy.zip", "else")
        result = self.collect()
        self.assertEqual((result["attached"], result["originals"], result["omitted"]), (2, 2, 2))
        packed = self.contents()
        self.assertCountEqual([e["status"] for e in json.loads(packed["three.evidence.json"])["files"]],
                              ["original", "missing", "excluded"])
        one, two, three = [json.loads(packed[sid + ".evidence.json"])["files"][0]
                           for sid in ("one", "two", "three")]
        self.assertEqual((one["ref"], one["quoted"]), ("device/logs.zip", True))
        self.assertEqual((two["ref"], two["quoted"]), ("copy.zip", False))
        self.assertEqual(one["member"], two["member"])
        self.assertEqual(packed[two["member"]], b"same")
        self.assertEqual(list(packed.values()).count(b"same"), 1)
        self.assertEqual(packed[three["member"]], b"else")
        with mock.patch.object(auto, "publish", side_effect=AssertionError("无改动不重写")):
            self.assertEqual(self.collect()["changed"], 0)

        copy.write_bytes(b"diff")
        self.assertEqual(self.collect()["changed"], 1)
        packed = self.contents()
        self.assertEqual(packed["evidence/one/device/logs.zip"], b"same")
        self.assertEqual(packed["evidence/two/copy.zip"], b"diff")
        copy.write_bytes(b"same")
        self.assertEqual(self.collect()["changed"], 1)
        first.unlink()
        result = self.collect()
        self.assertEqual((result["removed"], result["changed"]), (1, 0))
        self.assertEqual(self.contents()["evidence/two/copy.zip"], b"same")

    def test_incremental_pack_repairs_actual_report_members(self):
        self.shared_logs()
        self.trace("two", evidence={"file": "attachment.report.md"})
        self.material("redacted/two/attachment.report.md", "脱敏附件")
        report = self.material("one.report.md", "当前报告")
        self.collect()
        expected = self.contents()
        index = self.index.read_bytes()
        for body in (None, b"different report", b""):
            with self.subTest(body=body):
                # 只改包内报告，保留指纹、证据清单、其余成员与格式注释。
                with zipfile.ZipFile(self.zip, "w", zipfile.ZIP_DEFLATED) as archive:
                    archive.comment = auto.SIGNATURE
                    for name, raw in expected.items():
                        if name != report.name:
                            archive.writestr(name, raw)
                        elif body is not None:
                            archive.writestr(name, body)
                result = self.collect()
                self.assertEqual((result["total"], result["changed"]), (2, 1))
                self.assertEqual(self.contents(), expected)
                self.assertEqual(self.index.read_bytes(), index)
                with mock.patch.object(auto, "publish", side_effect=AssertionError("无改动不重写")):
                    self.assertEqual(self.collect()["changed"], 0)

        # 包内多出本轮不应附带的同名报告也要移除。
        with zipfile.ZipFile(self.zip, "a") as archive:
            archive.writestr("two.report.md", b"old report")
        self.assertEqual(self.collect()["changed"], 1)
        self.assertEqual(self.contents(), expected)
        # 来源报告更新与包内报告修复属于同一份诊断，只计一次。
        report.write_text("新增结论", encoding="utf-8")
        self.assertEqual(self.collect()["changed"], 1)
        self.assertEqual(self.contents()[report.name], report.read_bytes())
        with mock.patch.object(auto, "publish", side_effect=AssertionError("无改动不重写")):
            self.assertEqual(self.collect()["changed"], 0)

    def test_deduplicate_selected_files_only_and_keep_redaction(self):
        self.shared_logs()
        result = self.collect(full=True)
        self.assertEqual((result["attached"], result["originals"], result["omitted"]), (1, 0, 0))
        packed = self.contents()
        self.assertNotIn(b"private", packed.values())
        self.assertEqual(list(packed.values()).count(b"clean"), 1)
        self.zip.unlink()
        self.trace("two", evidence={"file": "worker.log"}, summary="updated")
        self.assertEqual(self.collect()["total"], 1)
        packed = self.contents()
        self.assertNotIn("one.yaml", packed)
        self.assertEqual(packed["redacted/two/worker.log"], b"clean")

        result = auto.pack(self.repo, include_logs=["two/worker.log", "one/worker.log"])
        self.assertEqual((result["attached"], result["originals"], result["omitted"]), (1, 1, 0))
        logs = self.contents(result["path"])
        self.assertEqual(list(logs.values()).count(b"private"), 1)
        for sid in ("one", "two"):
            entry = json.loads(logs[sid + ".evidence.json"])["files"][0]
            self.assertEqual(logs[entry["member"]], b"private")
            self.assertEqual(entry["sha256"], hashlib.sha256(b"private").hexdigest())
        self.assertEqual(self.contents(), packed)

    def test_incremental_pack_consolidates_v2_even_when_fingerprints_match(self):
        self.zip.parent.mkdir()
        seen = {}
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.comment = b"ascend-sleuth/traces/v2"
            for sid in ("one", "two"):
                path = self.trace(sid, evidence={"file": "logs.zip"})
                self.material(f"evidence/{sid}/logs.zip", "same")
                seen[sid], files = auto.read_trace(path, exporting=True)
                for name, body in files.items():
                    archive.writestr(name, body if isinstance(body, bytes) else b"same")
        self.index.write_text(json.dumps(seen), encoding="utf-8")
        result = self.collect()
        self.assertEqual((result["changed"], result["attached"]), (0, 1))
        self.assertEqual(list(self.contents().values()).count(b"same"), 1)
        payload = self.packed_index()
        self.assertEqual(payload["seen"], seen)
        self.assertEqual(payload["members"], seen)
        with mock.patch.object(auto, "publish", side_effect=AssertionError("只升级一次")):
            self.assertEqual(self.collect()["changed"], 0)

    def test_retry_after_index_failure_restores_shared_redacted_copy(self):
        self.shared_logs()
        self.collect()
        before = self.contents()
        copy = self.traces / "redacted/two/worker.log"
        copy.unlink()
        with mock.patch.object(auto, "atomic_write_text", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.collect()
        self.assertIn(b"private", self.contents().values())
        copy.write_bytes(b"clean")
        result = self.collect()
        self.assertEqual((result["attached"], result["originals"]), (1, 0))
        self.assertEqual(self.contents(), before)

    def test_retry_after_index_failure_repacks_restored_diagnosis(self):
        one = self.trace("one")
        self.trace("two")
        self.collect()
        original = one.read_bytes()
        self.trace("one", status="in_progress", summary="")
        with mock.patch.object(auto, "atomic_write_text", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.collect()
        self.assertEqual(set(self.contents()), {"two.yaml", "two.evidence.json"})
        payload = self.packed_index()
        self.assertEqual(set(payload["members"]), {"one", "two"})
        self.assertEqual(set(payload["seen"]), {"one", "two"})
        one.write_bytes(original)
        result = self.collect()
        self.assertEqual((result["total"], result["changed"], result["removed"]), (2, 0, 0))
        self.assertEqual(set(self.contents()),
                         {"one.yaml", "one.evidence.json", "two.yaml", "two.evidence.json"})
        payload = self.packed_index()
        self.assertEqual(set(payload["members"]), {"one", "two"})
        self.assertEqual(set(payload["seen"]), {"one", "two"})

    def test_retry_after_index_failure_cleans_removed_entry_without_publish(self):
        self.trace("one")
        self.trace("two")
        self.collect()
        self.trace("one", status="in_progress", summary="")
        with mock.patch.object(auto, "atomic_write_text", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.collect()
        before = self.zip.read_bytes()
        with mock.patch.object(auto, "publish", side_effect=AssertionError("无改动不重写")):
            result = self.collect()
        self.assertEqual((result["total"], result["changed"], result["removed"]), (1, 0, 0))
        self.assertEqual(self.zip.read_bytes(), before)
        payload = self.packed_index()
        self.assertEqual(set(payload["members"]), {"two"})
        self.assertEqual(set(payload["seen"]), {"two"})

    def test_retry_does_not_repack_history_after_archive_moved(self):
        self.trace("one", evidence={"file": "private.log"})
        self.material("evidence/one/private.log", "synthetic original")
        self.collect()
        self.zip.rename(self.zip.with_name("moved.zip"))
        self.trace("two")
        first = self.collect()
        self.assertEqual((first["total"], first["changed"]), (1, 1))
        self.assertEqual(set(self.contents()), {"two.yaml", "two.evidence.json"})
        saved = self.zip.read_bytes()
        second = self.collect()
        self.assertEqual((second["total"], second["changed"], second["removed"]), (1, 0, 0))
        self.assertEqual(self.zip.read_bytes(), saved)
        self.assertEqual(set(self.contents()), {"two.yaml", "two.evidence.json"})
        payload = self.packed_index()
        self.assertEqual(set(payload["members"]), {"two"})
        self.assertEqual(set(payload["seen"]), {"one", "two"})

    def test_index_failure_after_moved_archive_keeps_history_out_of_new_zip(self):
        self.trace("one")
        self.collect()
        self.zip.rename(self.zip.with_name("moved.zip"))
        self.trace("two")
        original_write = auto.atomic_write_text
        writes = []

        def write_index(*args, **kwargs):
            if writes:
                raise OSError("disk full")
            writes.append(1)
            return original_write(*args, **kwargs)

        with mock.patch.object(auto, "atomic_write_text", side_effect=write_index):
            with self.assertRaises(OSError):
                self.collect()
        self.assertEqual(set(self.contents()), {"two.yaml", "two.evidence.json"})
        payload = self.packed_index()
        self.assertEqual(payload["members"], {})
        self.assertEqual(set(payload["seen"]), {"one"})
        self.collect()
        self.assertEqual(set(self.contents()), {"two.yaml", "two.evidence.json"})
        payload = self.packed_index()
        self.assertEqual(set(payload["members"]), {"two"})
        self.assertEqual(set(payload["seen"]), {"one", "two"})

    def test_export_drops_local_sediment_history(self):
        history = [
            {"at": "2026-12-01T10:00:00+08:00", "from": "none", "to": "submitted",
             "by": "agent", "source": "agent", "case_id": "LOCAL-CASE-1",
             "inbox_path": "/home/private/draft-1.md"},
            {"at": "2026-12-02T10:00:00+08:00", "from": "submitted", "to": "knowledge",
             "by": "user", "source": "panel", "case_id": "CASE-A",
             "inbox_path": "C:\\Users\\private\\draft.md"},
        ]
        draft = self.trace("draft", status="in_progress", sediment_candidates=[{"kind": "case"}],
                           sedimented={"state": "submitted", "case_id": "LOCAL-CASE-1",
                                       "inbox_path": "/home/private/draft-1.md"},
                           sediment_history=history)
        known = self.trace("known", status="in_progress", sediment_candidates=[{"kind": "case"}],
                           sedimented={"state": "knowledge", "case_id": "CASE-A"},
                           sediment_history=history)
        self.assertEqual(self.collect()["total"], 2)
        packed = self.contents()
        for path in (draft, known):
            text = packed[path.name].decode("utf-8")
            doc = yaml.safe_load(text)
            self.assertNotIn("sediment_history", doc)
            self.assertNotIn("private", text)
            self.assertNotIn("LOCAL-CASE-1", text)
        draft_doc = yaml.safe_load(packed["draft.yaml"])
        self.assertEqual((draft_doc["sedimented"]["state"], draft_doc["sedimented"]["case_id"],
                          draft_doc["sedimented"]["inbox_path"]), ("none", "", ""))
        known_doc = yaml.safe_load(packed["known.yaml"])
        self.assertEqual((known_doc["sedimented"]["state"], known_doc["sedimented"]["case_id"]),
                         ("knowledge", "CASE-A"))
        self.assertIn("sediment_history", yaml.safe_load(draft.read_text(encoding="utf-8")))

    def test_incremental_pack_rebuilds_old_signature_without_history(self):
        fields = {"case_id": "LOCAL-TEST", "inbox_path": "C:/private/example.md"}
        path = self.trace("one", sedimented=dict(state="submitted", **fields),
                          sediment_history=[{"from": "none", "to": "submitted", **fields}])
        original = path.read_bytes()
        fp, files = auto.read_trace(path, exporting=True)
        self.zip.parent.mkdir()
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.comment = auto.V3
            archive.writestr("one.yaml", original)
            archive.writestr("one.evidence.json", files["one.evidence.json"])
        self.index.write_text(json.dumps({"version": 2, "members": {"one": fp},
                                          "seen": {"one": fp}}), encoding="utf-8")
        result = self.collect()
        self.assertEqual((result["total"], result["changed"]), (1, 0))
        raw = self.contents()["one.yaml"]
        self.assertNotIn(b"sediment_history", raw)
        self.assertNotIn(b"LOCAL-TEST", raw)
        self.assertNotIn(b"C:/private/example.md", raw)
        self.assertEqual(path.read_bytes(), original)
        with zipfile.ZipFile(self.zip) as archive:
            self.assertEqual(archive.comment, auto.SIGNATURE)
        saved = self.zip.read_bytes()
        with mock.patch.object(auto, "publish", side_effect=AssertionError("只升级一次")):
            self.assertEqual(self.collect()["changed"], 0)
        self.assertEqual(self.zip.read_bytes(), saved)

    def test_legacy_index_is_migrated_before_upgrade_replaces_archive(self):
        one = self.trace("one")
        self.trace("two")
        original = one.read_bytes()
        self.collect()
        self.index.write_text(json.dumps(self.packed_index()["seen"]), encoding="utf-8")
        members = self.contents()
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.comment = auto.V3
            for name, body in members.items():
                archive.writestr(name, body)
        self.trace("one", status="in_progress", summary="")
        write = auto.atomic_write_text

        def fail_after_publish(*args, **kwargs):
            if "one.yaml" not in self.contents():
                raise OSError("disk full")
            return write(*args, **kwargs)

        with mock.patch.object(auto, "atomic_write_text", side_effect=fail_after_publish):
            with self.assertRaises(OSError):
                self.collect()
        self.assertEqual(set(self.contents()), {"two.yaml", "two.evidence.json"})
        payload = self.packed_index()
        self.assertEqual(set(payload["members"]), {"one", "two"})
        one.write_bytes(original)
        for _ in range(2):
            result = self.collect()
            self.assertEqual(result["total"], 2)
            self.assertIn("one.yaml", self.contents())

    def test_retry_reconciles_report_and_final_status_without_attachments(self):
        self.trace("one")
        report = self.material("one.report.md", "A")
        self.collect()
        report.write_bytes(b"B")
        with mock.patch.object(auto, "atomic_write_text", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.collect()
        report.write_bytes(b"A")
        self.collect()
        self.assertEqual(self.contents()["one.report.md"], b"A")
        for state in ("knowledge", "archived"):
            updated = self.trace("one", sedimented={"state": state, "case_id": "CASE-A"})
            self.assertEqual(self.collect()["changed"], 1)
            self.assertEqual(self.contents()["one.yaml"], updated.read_bytes())

    def test_shared_member_must_match_both_manifests_and_content(self):
        self.trace("one", evidence={"file": "raw.log"})
        self.trace("two", evidence={"file": "safe.log"})
        self.material("evidence/one/raw.log", "same")
        self.material("evidence/two/safe.log", "unshared")
        self.material("redacted/two/safe.log", "same")
        result = self.collect()
        self.assertEqual((result["attached"], result["originals"]), (1, 1))
        packed = self.contents()
        self.assertNotIn(b"unshared", packed.values())
        doc = json.loads(packed["two.evidence.json"])
        entry = doc["files"][0]
        self.assertEqual(entry["status"], "redacted")
        member = entry["member"]
        self.assertEqual(json.loads(packed["one.evidence.json"])["files"][0]["member"], member)
        entry["member"] = "evidence/one/raw.log"
        for replacement in ({"two.evidence.json": json.dumps(doc).encode()}, {member: b"other"}):
            with zipfile.ZipFile(self.zip, "w") as archive:
                archive.comment = auto.SIGNATURE
                for name, body in {**packed, **replacement}.items():
                    archive.writestr(name, body)
            before = self.zip.read_bytes(), self.index.read_bytes()
            with self.assertRaisesRegex(ValueError, "清单不符"):
                self.collect(full=True)
            self.assertEqual((self.zip.read_bytes(), self.index.read_bytes()), before)

    def test_original_changes_and_switch_to_redacted_copy(self):
        member = "evidence/one/log.txt"
        path = self.material(member, "original")
        self.trace("one", evidence={"files": [str(path.resolve()), "traces/" + member]})
        self.assertEqual(self.collect()["attached"], 1)
        self.assertEqual(self.contents()[member], b"original")
        path.write_text("new", encoding="utf-8")
        self.assertEqual(self.collect()["changed"], 1)
        self.assertEqual(self.contents()[member], b"new")
        copy = self.material("redacted/one/log.txt", "clean")
        self.assertEqual(self.collect()["originals"], 0)
        packed = self.contents()
        self.assertNotIn(member, packed)
        self.assertEqual(packed["redacted/one/log.txt"], b"clean")
        copy.unlink()
        self.assertEqual(self.collect()["originals"], 1)
        self.assertEqual(self.contents()[member], b"new")
        path.unlink()
        self.assertEqual(self.collect()["omitted"], 1)
        self.assertNotIn(member, self.contents())

    def test_explicit_log_archive_only_includes_requested_originals(self):
        self.trace("one", status="in_progress", sediment_candidates=[{"kind": "case"}],
                   evidence={"files": ["raw.log", "other.log"]})
        self.trace("two")
        self.material("evidence/one/raw.log", "private")
        self.material("evidence/one/other.log", "unrelated")
        self.material("redacted/one/raw.log", "safe")
        auto.pack(self.repo)
        before = self.zip.read_bytes(), self.index.read_bytes()
        packed = self.contents()
        self.assertEqual(packed["redacted/one/raw.log"], b"safe")
        self.assertNotIn("evidence/one/raw.log", packed)
        self.assertEqual(packed["evidence/one/other.log"], b"unrelated")
        p = run_py(self.repo, ROOT / "scripts" / "pack_traces.py", "--include-log", "one/raw.log")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        target = self.zip.with_name(auto.LOG_ARCHIVE)
        # Windows 临时目录可能使用 8.3 短名，命令行输出的是解析后的长路径。
        self.assertTrue(Path(json.loads(p.stdout)["path"]).samefile(target))
        logs = self.contents(target)
        self.assertEqual(set(logs), {"one.yaml", "one.evidence.json", "evidence/one/raw.log"})
        self.assertEqual(logs["evidence/one/raw.log"], b"private")
        self.assertEqual([e["status"] for e in json.loads(logs["one.evidence.json"])["files"]],
                         ["original", "withheld"])
        self.assertEqual((self.zip.read_bytes(), self.index.read_bytes()), before)
        saved = target.read_bytes()
        for opts in (dict(request="1"), dict(full=True)):
            with self.assertRaises(ValueError):
                auto.pack(self.repo, include_logs=["one/raw.log"], **opts)
        for name in ("one/../other", "one/missing", "/absolute", "one/C:/bad", "one/raw.log:stream"):
            with self.assertRaises(ValueError):
                auto.pack(self.repo, include_logs=[name])
        self.trace("one", status="active")
        with self.assertRaises(ValueError):
            auto.pack(self.repo, include_logs=["one/raw.log"])
        self.assertEqual(target.read_bytes(), saved)

    def test_report_cannot_attach_unreferenced_log_by_hardlink(self):
        self.trace("one", status="in_progress")
        log = self.material("evidence/one/unused.log", "private")
        (self.traces / "one.report.md").hardlink_to(log)
        result = self.collect()
        self.assertEqual((result["total"], result["errors"]), (0, ["one.yaml"]))
        self.assertFalse(self.zip.exists())

    def test_untrusted_paths_and_links(self):
        outside = self.material("redacted/two/other.log", "private")
        refs = ["../two/other.log", "traces/evidence/two/other.log", str(outside), "link.log",
                "C:\\other.log", "bad:stream", "nested/../../other.log", "NUL.txt"]
        link = self.traces / "redacted/one/link.log"
        link.parent.mkdir()
        link.hardlink_to(outside)
        self.trace("one", status="in_progress", report_file="../two/other.log", evidence={"files": refs})
        self.collect()
        packed = self.contents()
        self.assertEqual(set(packed), {"one.yaml", "one.evidence.json"})
        entries = json.loads(packed["one.evidence.json"])["files"]
        self.assertEqual([e["status"] for e in entries], ["excluded"] * len(refs))

    def test_upgrade_legacy_and_reject_unrelated_members(self):
        path = self.trace("one")
        moved = self.trace("moved")
        self.zip.parent.mkdir()
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.comment = auto.LEGACY
            archive.writestr("one.yaml", path.read_bytes())
        seen = {"one": auto.read_trace(path)[0], "moved": auto.read_trace(moved)[0]}
        self.index.write_text(json.dumps(seen), encoding="utf-8")
        self.assertEqual(self.collect()["changed"], 1)
        packed = self.contents()
        self.assertIn("one.evidence.json", packed)
        self.assertNotIn("moved.yaml", packed)
        with zipfile.ZipFile(self.zip, "a") as archive:
            archive.writestr("redacted/one/../two/bad", "private")
        with self.assertRaises(ValueError):
            self.collect(full=True)

    def test_evidence_changed_before_publish_keeps_previous_pack(self):
        self.trace("one", evidence={"file": "logs.zip"})
        first = self.material("redacted/one/logs.zip", "same")
        self.collect()
        saved = self.zip.read_bytes(), self.index.read_bytes()
        self.trace("two", evidence={"file": "logs.zip"})
        duplicate = self.material("redacted/two/logs.zip", "same")
        publish = auto.publish

        # 实际写入的文件和去重后省略的文件都必须复核。
        for source in (first, duplicate):
            def change(*args):
                source.write_bytes(b"diff")
                return publish(*args)

            with self.subTest(source=source), mock.patch.object(auto, "publish", side_effect=change):
                with self.assertRaisesRegex(ValueError, "证据文件已变化"):
                    self.collect()
                self.assertEqual((self.zip.read_bytes(), self.index.read_bytes()), saved)
            source.write_bytes(b"same")

    def test_repeated_hit_without_time_needs_current_feedback(self):
        hit = dict(action="hit", case="CASE-A")
        doc = dict(status="resolved", active_case="CASE-A", summary="故障", trace=[hit, hit],
                   feedback=dict(case="CASE-A", outcome="resolved"))
        self.assertFalse(auto.closed(doc))
        doc["trace"].append(dict(action="feedback", **doc["feedback"]))
        self.assertTrue(auto.closed(doc))

    def test_feedback_does_not_survive_a_new_round(self):
        doc = {"status": "resolved", "active_case": "CASE-A",
               "feedback": {"case": "CASE-A", "outcome": "resolved", "confirmed_at": "2026-11-30"},
               "transitions": [{"action": "reopen", "at": "2026-12-01"}]}
        self.assertFalse(auto.closed(doc))
        doc["feedback"]["confirmed_at"] = "2026-12-02"
        self.assertTrue(auto.closed(doc))
