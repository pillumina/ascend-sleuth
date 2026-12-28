"""自动整理只读筛选、评估来源、回写和失败重试。全程在临时目录，模型结果用合成证据。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import sediment_auto as auto  # noqa: E402
from groom_common import assessment_path, load_yaml  # noqa: E402
from pr_status import ledger_path  # noqa: E402
from tests.groom_fixtures import (  # noqa: E402
    commit_all, init_repo, make_index, run_py, snapshot_meta, write_case, write_draft, write_json,
)


def put(path, doc):
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def sessions(result):
    return {item["session_id"] for item in result["items"]}


class PreflightTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.repo = self.base / "repo"
        self.traces = self.repo / "traces"
        self.inbox = self.repo / "postmortems" / "inbox"
        self.traces.mkdir(parents=True)

    def trace(self, sid, **fields):
        return put(self.traces / f"{sid}.yaml", {
            "session_id": sid, "status": "resolved", "summary": "合成现场", **fields})

    def cli(self, *args, code=0):
        p = run_py(self.base, ROOT / "scripts" / "sediment_auto.py", "--json",
                   "--repo", str(self.repo), *args)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_empty_and_historical_records_are_read_only(self):
        self.assertEqual(self.cli()["items"], [])
        self.assertEqual(self.cli("--ready")["items"], [])
        self.trace("old", trace=[{"action": "user", "evidence": {"inline": "现场原文"}}])
        self.trace("workaround", ending={"kind": "workaround", "note": "回退后未再复现"})
        self.trace("from-field", reports=[{"source": "field", "result": "from_report"}])
        self.trace("produced", sediment_candidates=[{"kind": "reference", "status": "produced"}])
        self.trace("mismatch").write_text("session_id: other\nstatus: resolved\n", encoding="utf-8")
        self.trace("broken").write_text("summary: [私密\n", encoding="utf-8")
        self.trace("wrong-shape").write_text("- 1", encoding="utf-8")
        before = {p: p.read_bytes() for p in self.traces.iterdir()}
        result = self.cli()
        self.assertEqual(sessions(result), {"old", "workaround", "from-field"})
        self.assertEqual(len(result["errors"]), 3)
        self.assertEqual(result, self.cli())
        self.assertEqual({p: p.read_bytes() for p in self.traces.iterdir()}, before)
        self.assertFalse(self.inbox.exists())
        self.assertTrue((ROOT / auto.REFERENCE).is_file())
        self.assertIn(auto.REFERENCE, result["prompt"])
        self.assertIn("禁止推送", result["prompt"])
        self.assertNotIn("现场原文", str(result))
        self.assertNotIn("私密", str(result))

    def test_require_current_feedback_even_when_summary_says_resolved(self):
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
        self.assertEqual(sessions(self.cli()), {"accepted", "old-placeholder"})

    def test_old_promotion_requires_evidence_after_it(self):
        old = {"sedimented": {"state": "knowledge"},
               "sediment_history": [{"at": "2026-10-01", "to": "knowledge"}]}
        self.trace("before", **old, reports=[{"at": "2026-09-30", "source": "field", "result": "from_report"}])
        self.trace("after", **old, trace=[{"at": "2026-10-02", "action": "user", "content": "实测新版"}])
        self.trace("time-only", **old, updated_at="2026-10-03", trace=[{"action": "report", "at": "2026-10-02"}])
        self.assertEqual(sessions(self.cli()), {"after"})

    def test_report_arrival_is_material_but_generation_metadata_is_not(self):
        path = self.trace("late", report_file="late.report.md")
        before = self.cli()["items"]
        put(path, dict(load_yaml(path), report_status="stale", report_basis_seq=2,
                       trace=[{"action": "report", "ts": 19}]))
        self.assertEqual(self.cli()["items"], before)
        path.with_suffix(".report.md").write_text("新增排除实验", encoding="utf-8")
        self.assertNotEqual(self.cli()["items"], before)

    def test_manual_drafts_and_withdrawals_do_not_block_another_hit(self):
        self.inbox.mkdir(parents=True)
        for name in ("a", "b", "c", "d", "e", "f", "g"):
            self.trace(name, active_case="CASE-A", feedback={"case": "CASE-A", "outcome": "resolved"})
        put(self.inbox / "hand.case.yaml", {"cases": [{"source_session": "a"}]})
        (self.inbox / "notes.md").write_text("traces/b.yaml\nsource_session: c\n", encoding="utf-8")
        self.trace("d", sedimented={"state": "submitted"})
        self.trace("e", sedimented={"state": "knowledge"})
        self.trace("f", sediment_history=[{"from": "submitted", "to": "none"}])
        self.trace("archived", sedimented="archived")
        write_json(ledger_path(self.repo), {"prs": {"hand": {"state": "closed"}}})
        (self.inbox / ".groom" / "undo-log.jsonl").write_text(
            '{"trace":{"session":"g"}}' + "\n", encoding="utf-8")
        self.trace("new", active_case="CASE-A", feedback={"case": "CASE-A", "outcome": "resolved"})
        self.assertEqual(sessions(self.cli()), {"new"})

    def test_feedback_does_not_survive_a_new_round(self):
        doc = {"status": "resolved", "active_case": "CASE-A",
               "feedback": {"case": "CASE-A", "outcome": "resolved", "confirmed_at": "2026-11-30"},
               "transitions": [{"action": "reopen", "at": "2026-12-01"}]}
        self.assertFalse(auto.closed(doc))
        doc["feedback"]["confirmed_at"] = "2026-12-02"
        self.assertTrue(auto.closed(doc))


class LocalWorkflowTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sed-auto-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.repo = init_repo(self.base / "repo", {
            "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml": {"cid": "CASE-A"}})
        make_index(self.repo)
        self.meta = write_json(self.base / "meta.json", snapshot_meta(self.repo))
        self.traces = self.repo / "traces"
        self.traces.mkdir()
        self.inbox = self.repo / "postmortems" / "inbox"
        self.inbox.mkdir(parents=True)

    def cli(self, *args, code=0):
        p = run_py(self.repo, "scripts/sediment_auto.py", "--json", *args)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def prepare(self, actions, *, manual=False):
        for sid in actions:
            put(self.traces / f"{sid}.yaml", {"session_id": sid, "status": "resolved", "summary": "证据甲"})
        self.items = {i["session_id"]: i for i in self.cli()["items"]}
        paths, results = [], self.base / "results"
        work = self.base / "work.json"
        for sid, action in actions.items():
            item = self.items[sid]
            key = item["draft_key"]
            header = f"sediment-auto/v1 {item['fingerprint']}"
            if action in ("variant", "new_pattern"):
                symptoms = ("测试症状",) if sid == "unchanged" else (f"新增信号 {sid}",)
                path = write_draft(self.repo, key=key, cid="DRAFT-A", symptoms=symptoms)
                raw = path.read_text(encoding="utf-8")
                path.write_text(f"# {header}\n{raw}    source_session: {sid}\n", encoding="utf-8")
            else:
                path = self.inbox / f"{key}.md"
                path.write_text(f"<!-- {header} -->\n# 规避措施\nsource_session: {sid}\n", encoding="utf-8")
            paths.extend(["--draft", str(path)])
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(self.meta),
                   *paths, "--run-id", "manual" if manual else "sediment-auto/v1", "--out", str(work))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        orders = json.loads(work.read_text(encoding="utf-8"))["orders"]
        self.assertEqual(len(orders), len(actions))
        for order in orders:
            key = order["draft"]["draft_key"]
            sid = next(s for s, item in self.items.items() if item["draft_key"] == key)
            action = actions[sid]
            extra = {
                "new_pattern": {"independent_cause": "实验证实原因", "distinguish": "检查链路"},
                "variant": {"same_cause": "复现同因", "distinguish": "核对版本",
                            "candidate_case": "CASE-A", "increment": "新增信号"},
                "postmortem_only": {"increment": "已验证规避"},
                None: {"missing_evidence": "待确认版本"},
            }.get(action, {})
            write_json(results / f"{key}.result.json", {
                "draft_key": key, "agent": {"id": "fixture"}, "work_order_id": order["work_order_id"],
                "snapshot_commit": order["snapshot"]["commit"], "draft_sha256": order["draft"]["case_sha256"],
                "candidate_ids": [c["id"] for c in order["candidates"]],
                "final_decision": {"action": action, "needs_human": False, "reason": "现场依据", **extra},
            })
        p = run_py(self.repo, "scripts/groom_record.py", "--snapshot", str(self.meta),
                   "--work-orders", str(work), "--results-dir", str(results))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def record(self, sid, code=0):
        return self.cli("--record", sid, self.items[sid]["fingerprint"], code=code)

    def test_successful_batch_with_local_and_failed_items(self):
        self.prepare({"new": "new_pattern", "update": "variant", "covered": "skip",
                      "review": "postmortem_only", "gap": None, "invalid": "typo", "unchanged": "variant"})
        self.assertEqual(self.cli("--ready")["items"], [])
        steps = {i["session_id"]: i["step"] for i in self.cli()["items"]}
        self.assertEqual(steps["review"], "record")
        self.assertEqual(steps["invalid"], "refresh")
        self.assertEqual(steps["unchanged"], "refresh")
        for sid, group in (("new", "ready"), ("update", "ready"), ("covered", "skipped"),
                           ("review", "local_only"), ("gap", "deferred")):
            self.assertEqual(self.record(sid)["group"], group)
        self.record("invalid", code=2)
        self.record("unchanged", code=2)
        self.record("new")
        self.assertEqual(sessions(self.cli()), {"invalid", "unchanged"})
        ready = self.cli("--ready")
        self.assertEqual(sessions(ready), {"new", "update"})
        self.assertEqual(ready, self.cli("--ready"))
        self.assertEqual(ready["prompt"], "")
        new = load_yaml(self.traces / "new.yaml")
        self.assertEqual(len(new["sediment_history"]), 1)
        self.assertEqual(new["status"], "resolved")
        self.assertNotIn("feedback", new)
        # 写回和时间戳不触发重评，新增的现场事实才触发。
        gap = self.traces / "gap.yaml"
        put(gap, dict(load_yaml(gap), updated_at="2026-12-22"))
        self.assertEqual(sessions(self.cli()), {"invalid", "unchanged"})
        put(gap, dict(load_yaml(gap), trace=[{"action": "user", "content": "版本 2"}]))
        result = self.cli()
        self.assertEqual(sessions(result), {"invalid", "gap", "unchanged"})
        current = next(i for i in result["items"] if i["session_id"] == "gap")
        self.assertNotEqual(current["draft_key"], self.items["gap"]["draft_key"])
        self.record("gap", code=2)
        # 目标推进只影响就绪项，不让本地结论反复进模型。
        write_case(self.repo, "knowledge/common/interrupt/CASE-B.yaml", cid="CASE-B")
        commit_all(self.repo)
        self.assertEqual(self.cli("--ready")["items"], [])
        self.assertEqual(sessions(self.cli()), {"new", "update", "gap", "invalid", "unchanged"})

    def test_foreign_assessment_never_becomes_automatic(self):
        self.prepare({"hand": "new_pattern"}, manual=True)
        self.record("hand", code=2)
        self.assertEqual(self.cli()["items"], [])
        self.assertEqual(self.cli("--ready")["items"], [])

    def test_no_work_but_ready_until_registered_or_changed(self):
        self.prepare({"one": "new_pattern", "two": "variant"})
        for sid in self.items:
            self.record(sid)
        self.assertEqual(self.cli()["prompt"], "")
        self.assertEqual(sessions(self.cli("--ready")), {"one", "two"})
        key = self.items["one"]["draft_key"]
        original = load_yaml(assessment_path(self.inbox, key))
        broken = dict(original, provenance=dict(original["provenance"], candidate_titles=["损坏"]))
        put(assessment_path(self.inbox, key), broken)
        partial = self.cli("--ready")
        self.assertEqual(sessions(partial), {"two"})
        self.assertEqual(partial["errors"][0]["session_id"], "one")
        put(assessment_path(self.inbox, key), original)
        ledger = ledger_path(self.repo)
        for state in ("open", "closed", "unknown", "merged"):
            write_json(ledger, {"prs": {key: {"state": state}}})
            self.assertEqual(sessions(self.cli("--ready")), {"two"})
            self.assertEqual(self.cli()["items"], [])
        write_json(ledger, {"prs": {}})
        doc = load_yaml(assessment_path(self.inbox, key))
        put(assessment_path(self.inbox, key), dict(doc, submission={"head": "pushed"}))
        self.assertEqual(sessions(self.cli("--ready")), {"two"})
        put(assessment_path(self.inbox, key), doc)
        (self.inbox / f"{key}.md").write_text("人后来补写的手稿", encoding="utf-8")
        self.assertEqual(sessions(self.cli("--ready")), {"two"})
        self.assertEqual(self.cli()["items"], [])
        trace = self.traces / "two.yaml"
        put(trace, dict(load_yaml(trace), status="in_progress"))
        self.assertEqual(self.cli("--ready")["items"], [])

    def test_record_checks_trace_again_under_lock(self):
        self.prepare({"race": "new_pattern"})
        trace = self.traces / "race.yaml"
        original = auto.mark_submitted

        def reopen(*args, **kwargs):
            put(trace, dict(load_yaml(trace), status="in_progress"))
            return original(*args, **kwargs)

        with mock.patch.object(auto, "mark_submitted", side_effect=reopen), self.assertRaises(ValueError):
            auto.Batch(self.repo).record("race", self.items["race"]["fingerprint"])
        self.assertNotIn("sedimented", load_yaml(trace))
        put(trace, dict(load_yaml(trace), status="resolved", summary="证据乙"))
        pending = self.cli()["items"]
        self.assertEqual(len(pending), 1)
        self.assertNotEqual(pending[0]["draft_key"], self.items["race"]["draft_key"])
        self.assertEqual(self.cli("--ready")["items"], [])
