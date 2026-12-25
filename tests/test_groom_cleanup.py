"""Groom 收尾清理：复核失败、绑定不一致、锁、删除失败、快照引用、日志与幂等。"""

import contextlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import groom_cleanup  # noqa: E402
import groom_common  # noqa: E402
from groom_cleanup import cleanup  # noqa: E402
from groom_common import assessment_path, atomic_write_text, dump_yaml, sanitize_key, short_sha  # noqa: E402
from tests.groom_fixtures import git, init_repo  # noqa: E402


def _sidecar(inbox: Path, key: str, commit: str, decision="new_pattern",
             assessment_id="AID", content_sha="SHA"):
    doc = {
        "schema": "groom-assessment/v1",
        "draft": key,
        "draft_case_id": key,
        "assessment_id": assessment_id,
        "content_binding": {"sha256": content_sha},
        "provenance": {"compared_against_commit": commit},
        "human_decision": {"decision": decision, "by": "owner",
                           "decided_at": "2026-11-02T00:00:00+08:00",
                           "note": "测试批注",
                           "assessment_id": assessment_id, "content_sha256": content_sha},
        "human_decision_valid": True,
    }
    path = assessment_path(inbox, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, dump_yaml(doc))
    path.with_suffix(path.suffix + ".lock").write_text("0", encoding="utf-8")
    return path


def _marker(key, commit, decision="new_pattern", stale="false",
            assessment_id="AID", content_sha="SHA"):
    return {"draft": key, "human_decision": decision, "approval_stale": stale,
            "assessed_commit": commit, "assessment_id": assessment_id,
            "assessed_content_sha256": content_sha,
            "human_decision_assessment_id": assessment_id,
            "human_decision_content_sha256": content_sha,
            "proposed_novelty": "new_pattern", "candidate_case": None}


def _check_ok(markers):
    def _fn(body, repo, base, head, enforce, **kw):
        return [], {"base": base, "head": head, "markers": markers}
    return _fn


def _check_fail(body, repo, base, head, enforce, **kw):
    return ([{"severity": "error", "code": "assessment-stale", "message": "评估过期"}],
            {"base": base, "head": head, "markers": []})


class CleanupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groom-cleanup-")
        self.addCleanup(self.tmp.cleanup)
        self.repo = init_repo(Path(self.tmp.name) / "repo", {
            "knowledge/common/interrupt/CASE-A.yaml": dict(cid="CASE-A", sig="CASE-A"),
        })
        self.commit = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.inbox = self.repo / "postmortems" / "inbox"
        self.snap_dir = self.inbox / ".groom" / "snapshots"

    # —— 工具 ——
    def _run(self, markers, apply=True, **kw):
        return cleanup("body", self.repo, "origin/main", "HEAD", apply=apply,
                       check_fn=_check_ok(markers), **kw)

    def _make_snapshot(self):
        wt = self.snap_dir / f"main-{short_sha(self.commit)}"
        (wt / "knowledge").mkdir(parents=True, exist_ok=True)
        (wt / "knowledge" / "x.yaml").write_text("x", encoding="utf-8")
        meta = self.snap_dir / f"main-{short_sha(self.commit)}.json"
        meta.write_text("{}", encoding="utf-8")
        return wt, meta

    # —— fail-closed ——
    def test_snapshot_referenced_by_other_assessment_is_skipped(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        _sidecar(self.inbox, "draft-b", self.commit)
        self._make_snapshot()
        report = self._run([_marker("draft-a", self.commit)])
        reasons = [s.get("reason") for s in report["skipped_snapshots"]]
        self.assertIn("仍被其他评估引用", reasons)
        self.assertFalse(report["complete"])

    def test_second_round_marks_sidecar_already_deleted(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        marker = _marker("draft-a", self.commit)
        first = self._run([marker])
        self.assertIn("draft-a", first["deleted"]["assessments"])
        second = self._run([marker])
        self.assertIn("draft-a", second["already_deleted"]["assessments"])
        self.assertNotIn("draft-a", second["deleted"]["kept"])

    def test_old_record_with_other_assessment_id_is_not_already_deleted(self):
        _sidecar(self.inbox, "draft-a", self.commit, assessment_id="OLD")
        self._run([_marker("draft-a", self.commit, assessment_id="OLD")])
        report = self._run([_marker("draft-a", self.commit,
                                    assessment_id="NEW", content_sha="OTHER")])
        self.assertNotIn("draft-a", report["already_deleted"]["assessments"])
        self.assertIn("draft-a", report["deleted"]["kept"])

    def test_snapshot_on_other_branch_is_found_and_removed(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        short = short_sha(self.commit)
        wt = self.snap_dir / f"develop-{short}"
        (wt / "knowledge").mkdir(parents=True, exist_ok=True)
        (wt / "knowledge" / "x.yaml").write_text("x", encoding="utf-8")
        (self.snap_dir / f"develop-{short}.json").write_text("{}", encoding="utf-8")
        calls = []

        def _fake(repo, snapshot_dir=None, commit=None, branch="main"):
            calls.append(branch)
            return {"ok": True, "worktree_removed": True, "meta_removed": True}

        report = self._run([_marker("draft-a", self.commit)],
                           cleanup_snapshot_fn=_fake)
        self.assertIn("develop", calls)
        self.assertEqual(report["deleted"]["snapshot_records"][0]["branch"], "develop")

    def test_all_branch_snapshots_are_removed(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        short = short_sha(self.commit)
        for branch in ("main", "develop"):
            wt = self.snap_dir / f"{branch}-{short}"
            (wt / "knowledge").mkdir(parents=True, exist_ok=True)
            (wt / "knowledge" / "x.yaml").write_text("x", encoding="utf-8")
            (self.snap_dir / f"{branch}-{short}.json").write_text("{}", encoding="utf-8")
        calls = []

        def _fake(repo, snapshot_dir=None, commit=None, branch="main"):
            calls.append(branch)
            return {"ok": True, "worktree_removed": True, "meta_removed": True}

        report = self._run([_marker("draft-a", self.commit)], cleanup_snapshot_fn=_fake)
        self.assertEqual(sorted(calls), ["develop", "main"])
        self.assertEqual(len(report["deleted"]["snapshot_records"]), 2)

    def test_partial_cleanup_can_resume_after_reference_removed(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        b = _sidecar(self.inbox, "draft-b", self.commit)
        self._make_snapshot()
        first = self._run([_marker("draft-a", self.commit)])
        self.assertTrue(first["skipped_snapshots"])
        b.unlink()
        second = self._run([_marker("draft-a", self.commit)])
        self.assertTrue(second["complete"], second)
        self.assertFalse((self.snap_dir / f"main-{short_sha(self.commit)}").exists())

    def test_blocking_recheck_deletes_nothing(self):
        sidecar = _sidecar(self.inbox, "draft-a", self.commit)
        report = cleanup("body", self.repo, "origin/main", "HEAD", apply=True, check_fn=_check_fail)
        self.assertFalse(report["ok"])
        self.assertTrue(sidecar.exists())

    def test_no_marker_is_fail_closed(self):
        a = _sidecar(self.inbox, "draft-a", self.commit)
        self.assertFalse(self._run([])["ok"])
        self.assertTrue(a.exists())

    def test_post_merge_is_forwarded_to_recheck(self):
        seen = {}

        def _fn(body, repo, base, head, enforce, **kw):
            seen.update(kw)
            return [], {"base": base, "head": head,
                        "markers": [_marker("draft-a", self.commit)]}

        _sidecar(self.inbox, "draft-a", self.commit)
        report = cleanup("body", self.repo, "origin/main", "HEAD", apply=True,
                         check_fn=_fn, post_merge=True)
        self.assertTrue(report["ok"], report)
        self.assertTrue(seen.get("post_merge"))

    # —— 按 key 隔离 ——
    def test_only_marker_keys_are_deleted(self):
        a = _sidecar(self.inbox, "draft-a", self.commit)
        b = _sidecar(self.inbox, "draft-b", self.commit)
        report = self._run([_marker("draft-a", self.commit)])
        self.assertTrue(report["ok"], report)
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())

    def test_non_terminal_decision_kept(self):
        a = _sidecar(self.inbox, "draft-a", self.commit, decision="defer")
        report = self._run([_marker("draft-a", self.commit, decision="defer")])
        self.assertTrue(a.exists())
        self.assertEqual(report["deleted"]["kept"], ["draft-a"])

    def test_stale_approval_kept(self):
        a = _sidecar(self.inbox, "draft-a", self.commit)
        report = self._run([_marker("draft-a", self.commit, stale="true")])
        self.assertTrue(a.exists())
        self.assertEqual(report["deleted"]["kept"], ["draft-a"])

    # —— 绑定一致性 ——
    def test_old_marker_does_not_delete_new_assessment(self):
        a = _sidecar(self.inbox, "draft-a", self.commit, assessment_id="NEW")
        report = self._run([_marker("draft-a", self.commit, assessment_id="OLD")])
        self.assertTrue(a.exists())
        self.assertIn("assessment_id", report["kept_reasons"]["draft-a"])

    def test_old_marker_does_not_delete_when_local_decision_changed(self):
        a = _sidecar(self.inbox, "draft-a", self.commit, decision="defer")
        report = self._run([_marker("draft-a", self.commit, decision="new_pattern")])
        self.assertTrue(a.exists())
        self.assertIn("human_decision", report["kept_reasons"]["draft-a"])

    def test_content_change_keeps_sidecar(self):
        a = _sidecar(self.inbox, "draft-a", self.commit, content_sha="NEW_CONTENT")
        report = self._run([_marker("draft-a", self.commit)])
        self.assertTrue(a.exists())
        self.assertIn("content_sha256", report["kept_reasons"]["draft-a"])

    # —— 锁与删除失败 ——
    def test_lock_unavailable_keeps_sidecar(self):
        a = _sidecar(self.inbox, "draft-a", self.commit)

        @contextlib.contextmanager
        def _no_lock(_path):
            yield False

        with mock.patch.object(groom_cleanup, "log_lock", _no_lock):
            report = self._run([_marker("draft-a", self.commit)])
        self.assertTrue(a.exists())
        codes = [f["code"] for f in report["findings"]]
        self.assertIn("lock-unavailable", codes)

    def test_delete_failure_reports_and_keeps(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("busy")):
            report = self._run([_marker("draft-a", self.commit)])
        codes = [f["code"] for f in report["findings"]]
        self.assertIn("delete-failed", codes)
        self.assertFalse(report["ok"])

    def test_lock_file_is_not_deleted(self):
        a = _sidecar(self.inbox, "draft-a", self.commit)
        lock = a.with_suffix(a.suffix + ".lock")
        self._run([_marker("draft-a", self.commit)])
        self.assertTrue(lock.exists())

    def _patched_lock(self, guard_fails=False, sidecar_raises=False):
        real = groom_cleanup.log_lock

        @contextlib.contextmanager
        def _fake(path):
            name = Path(path).name
            if name == ".guard" and guard_fails:
                yield False
                return
            if name.endswith(".yaml") and sidecar_raises:
                raise OSError("lock dir not writable")
            with real(path) as ok:
                yield ok

        return mock.patch.object(groom_cleanup, "log_lock", _fake)

    def test_guard_lock_unavailable_deletes_nothing(self):
        a = _sidecar(self.inbox, "draft-a", self.commit)
        self._make_snapshot()
        with self._patched_lock(guard_fails=True):
            report = self._run([_marker("draft-a", self.commit)])
        self.assertTrue(a.exists())
        self.assertFalse(report["ok"])
        self.assertIn("lock-unavailable", [f["code"] for f in report["findings"]])

    def test_sidecar_lock_open_error_reports_and_continues(self):
        a = _sidecar(self.inbox, "draft-a", self.commit)
        b = _sidecar(self.inbox, "draft-b", self.commit)
        with self._patched_lock(sidecar_raises=True):
            report = self._run([_marker("draft-a", self.commit), _marker("draft-b", self.commit)])
        self.assertTrue(a.exists())
        self.assertTrue(b.exists())
        self.assertFalse(report["ok"])
        self.assertIn("lock-error", [f["code"] for f in report["findings"]])

    def test_guard_lock_is_taken(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        self._run([_marker("draft-a", self.commit)])
        self.assertTrue((self.inbox / ".groom" / "assessments" / ".guard.lock").exists())

    def test_write_assessment_refuses_without_guard(self):
        from groom_common import write_assessment

        @contextlib.contextmanager
        def _no_lock(_path):
            yield False

        with mock.patch.object(groom_common, "log_lock", _no_lock):
            with self.assertRaises(RuntimeError):
                write_assessment(self.inbox, "draft-x", {"draft": "draft-x"})

    def test_unexpected_error_is_reported_and_logged(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        with mock.patch.object(groom_cleanup, "_delete_sidecars",
                               side_effect=RuntimeError("boom")):
            report = self._run([_marker("draft-a", self.commit)])
        self.assertFalse(report["ok"])
        self.assertIn("internal-error", [f["code"] for f in report["findings"]])
        # 报告不能消失，日志也要留一行（这是删掉 sidecar 后唯一的本地记录）
        self.assertTrue((self.inbox / ".groom" / "cleanup-log.jsonl").exists())

    # —— 工作单与残锁 ——
    def _make_run(self, name, age_days):
        run = self.inbox / ".groom" / "runs" / name
        run.mkdir(parents=True, exist_ok=True)
        (run / "work-orders.json").write_text("{}", encoding="utf-8")
        old = time.time() - age_days * 86400
        os.utime(run, (old, old))
        return run

    def _make_lock(self, name, age_days, with_sidecar=False):
        lock = self.inbox / ".groom" / "assessments" / name
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text("0", encoding="utf-8")
        if with_sidecar:
            lock.with_suffix("").write_text("cases: []\n", encoding="utf-8")
        old = time.time() - age_days * 86400
        os.utime(lock, (old, old))
        return lock

    def test_runs_cleaned_only_when_old(self):
        old = self._make_run("run-old", 2)
        fresh = self._make_run("run-fresh", 0.01)
        _sidecar(self.inbox, "draft-a", self.commit)
        report = self._run([_marker("draft-a", self.commit)])
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertEqual(report["deleted"]["runs"], ["run-old"])

    def test_stale_locks_cleaned_only_when_orphan_and_old(self):
        stale = self._make_lock("GONE-1234.yaml.lock", 10)
        fresh_orphan = self._make_lock("NEW-5678.yaml.lock", 0.01)
        live = self._make_lock("LIVE-9999.yaml.lock", 30, with_sidecar=True)
        _sidecar(self.inbox, "draft-a", self.commit)
        report = self._run([_marker("draft-a", self.commit)])
        self.assertFalse(stale.exists())
        self.assertTrue(fresh_orphan.exists(), "不到期的残锁不清")
        self.assertTrue(live.exists(), "有对应 sidecar 的锁不清")
        self.assertIn("GONE-1234.yaml.lock", report["deleted"]["locks"])

    def test_guard_lock_never_cleaned(self):
        guard = self._make_lock(".guard.lock", 30)
        _sidecar(self.inbox, "draft-a", self.commit)
        self._run([_marker("draft-a", self.commit)])
        self.assertTrue(guard.exists())

    def test_sidecar_deleted_directly(self):
        a = _sidecar(self.inbox, "draft-a", self.commit)
        self._run([_marker("draft-a", self.commit)])
        self.assertFalse(a.exists())
        self.assertFalse((self.inbox / ".groom" / "trash").exists())

    # —— 预览/执行一致 ——
    def test_preview_matches_apply(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        self._make_snapshot()
        preview = self._run([_marker("draft-a", self.commit)], apply=False)
        applied = self._run([_marker("draft-a", self.commit)], apply=True)
        self.assertEqual(preview["deleted"]["snapshots"], applied["deleted"]["snapshots"])
        self.assertEqual(preview["deleted"]["assessments"], applied["deleted"]["assessments"])

    def test_preview_unreadable_also_fails(self):
        sidecar = assessment_path(self.inbox, "draft-a")
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        sidecar.write_text("not: [valid", encoding="utf-8")
        report = self._run([_marker("draft-a", self.commit)], apply=False)
        self.assertFalse(report["ok"])
        codes = [f["code"] for f in report["findings"]]
        self.assertIn("unreadable-assessment", codes)

    # —— 快照 ——
    def test_snapshot_deleted_only_after_last_reference_gone(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        wt, meta = self._make_snapshot()
        report = self._run([_marker("draft-a", self.commit)])
        self.assertEqual(report["deleted"]["snapshots"], [short_sha(self.commit)])
        self.assertFalse(wt.exists())
        self.assertFalse(meta.exists())

    def test_snapshot_kept_while_other_sidecar_references_it(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        _sidecar(self.inbox, "draft-b", self.commit)
        self._make_snapshot()
        report = self._run([_marker("draft-a", self.commit)])
        self.assertEqual(report["deleted"]["snapshots"], [])

    def test_unreadable_sidecar_blocks_snapshot_cleanup(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        self._make_snapshot()
        bad = self.inbox / ".groom" / "assessments" / f"{sanitize_key('draft-b')}.yaml"
        bad.write_text("not: [valid", encoding="utf-8")
        report = self._run([_marker("draft-a", self.commit)])
        self.assertFalse(report["ok"])
        self.assertEqual(report["deleted"]["snapshots"], [])

    def test_snapshot_skipped_when_it_is_fresh_latest(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        self._make_snapshot()
        (self.snap_dir / "latest.json").write_text(
            json.dumps({"commit": self.commit}), encoding="utf-8")
        report = self._run([_marker("draft-a", self.commit)])
        self.assertEqual(report["deleted"]["snapshots"], [])
        self.assertEqual(len(report["skipped_snapshots"]), 1)

    def test_unresolvable_commit_blocks_snapshot(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        self._make_snapshot()
        report = self._run([_marker("draft-a", "deadbeef")])
        codes = [f["code"] for f in report["findings"]]
        self.assertIn("commit-unresolved", codes)
        self.assertEqual(report["deleted"]["snapshots"], [])

    def test_snapshot_failure_reports_partial(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        self._make_snapshot()

        def _fail(repo, snapshot_dir=None, commit=None, branch="main"):
            return {"ok": False, "error": "模拟删除失败"}

        report = self._run([_marker("draft-a", self.commit)], cleanup_snapshot_fn=_fail)
        self.assertFalse(report["ok"])
        self.assertEqual(report["deleted"]["snapshots"], [])

    # —— 新增：工作单文件、临时文件、无主快照、归档残锁 ——
    def test_runs_file_cleaned_when_old(self):
        runs = self.inbox / ".groom" / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        old = runs / "stale.tmp"
        old.write_text("x", encoding="utf-8")
        stamp = time.time() - 2 * 86400
        os.utime(old, (stamp, stamp))
        _sidecar(self.inbox, "draft-a", self.commit)
        report = self._run([_marker("draft-a", self.commit)])
        self.assertFalse(old.exists())
        self.assertIn("stale.tmp", report["deleted"]["runs"])

    def test_temp_files_cleaned_only_when_old(self):
        tmp_dir = self.inbox / ".groom" / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        old = tmp_dir / "old.tmp"
        old.write_text("x", encoding="utf-8")
        fresh = tmp_dir / "fresh.tmp"
        fresh.write_text("x", encoding="utf-8")
        stamp = time.time() - 2 * 86400
        os.utime(old, (stamp, stamp))
        _sidecar(self.inbox, "draft-a", self.commit)
        report = self._run([_marker("draft-a", self.commit)])
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(any("old.tmp" in p for p in report["deleted"]["temp_files"]))

    def test_orphan_snapshot_cleaned(self):
        (self.repo / "knowledge" / "x.yaml").write_text("x", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "second")
        other = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        wt = self.snap_dir / f"main-{short_sha(other)}"
        wt.mkdir(parents=True, exist_ok=True)
        meta = self.snap_dir / f"main-{short_sha(other)}.json"
        meta.write_text(json.dumps({"commit": other}), encoding="utf-8")
        stamp = time.time() - 2 * 86400
        os.utime(wt, (stamp, stamp))
        calls = []

        def _fake(repo, snapshot_dir=None, commit=None, branch="main"):
            calls.append(commit)
            path = Path(snapshot_dir) / f"{branch.replace('/', '_')}-{short_sha(commit)}"
            if path.exists():
                shutil.rmtree(path)
            return {"ok": True, "worktree_removed": True}

        _sidecar(self.inbox, "draft-a", self.commit)
        report = self._run([_marker("draft-a", self.commit)], cleanup_snapshot_fn=_fake)
        self.assertEqual(calls, [other])
        self.assertIn(short_sha(other), report["deleted"]["orphan_snapshots"])

    def test_orphan_snapshot_on_other_branch_uses_actual_branch(self):
        (self.repo / "knowledge" / "x.yaml").write_text("x", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "second")
        other = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        wt = self.snap_dir / f"develop-{short_sha(other)}"
        wt.mkdir(parents=True, exist_ok=True)
        meta = self.snap_dir / f"develop-{short_sha(other)}.json"
        meta.write_text(json.dumps({"commit": other, "branch": "develop"}), encoding="utf-8")
        stamp = time.time() - 2 * 86400
        os.utime(wt, (stamp, stamp))
        branches = []

        def _fake(repo, snapshot_dir=None, commit=None, branch="main"):
            branches.append(branch)
            path = Path(snapshot_dir) / f"{branch.replace('/', '_')}-{short_sha(commit)}"
            if path.exists():
                shutil.rmtree(path)
            return {"ok": True, "worktree_removed": True}

        _sidecar(self.inbox, "draft-a", self.commit)
        report = self._run([_marker("draft-a", self.commit)], cleanup_snapshot_fn=_fake)
        self.assertEqual(branches, ["develop"],
                         "无主快照要按自身分支删，不能拿本轮 branch 去猜")
        self.assertFalse(wt.exists())
        self.assertIn(short_sha(other), report["deleted"]["orphan_snapshots"])

    def test_orphan_snapshot_still_there_is_not_reported_deleted(self):
        (self.repo / "knowledge" / "x.yaml").write_text("x", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "second")
        other = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        wt = self.snap_dir / f"main-{short_sha(other)}"
        wt.mkdir(parents=True, exist_ok=True)
        meta = self.snap_dir / f"main-{short_sha(other)}.json"
        meta.write_text(json.dumps({"commit": other}), encoding="utf-8")
        stamp = time.time() - 2 * 86400
        os.utime(wt, (stamp, stamp))
        _sidecar(self.inbox, "draft-a", self.commit)
        report = self._run([_marker("draft-a", self.commit)],
                           cleanup_snapshot_fn=lambda *a, **k: {"ok": True, "worktree_removed": True})
        self.assertTrue(wt.exists())
        self.assertFalse(report["ok"])
        self.assertNotIn(short_sha(other), report["deleted"]["orphan_snapshots"])
        codes = [f["code"] for f in report["findings"]]
        self.assertIn("orphan-snapshot-still-there", codes)

    def test_orphan_snapshot_kept_when_referenced(self):
        wt = self.snap_dir / f"main-{short_sha(self.commit)}"
        wt.mkdir(parents=True, exist_ok=True)
        meta = self.snap_dir / f"main-{short_sha(self.commit)}.json"
        meta.write_text(json.dumps({"commit": self.commit}), encoding="utf-8")
        stamp = time.time() - 2 * 86400
        os.utime(wt, (stamp, stamp))
        _sidecar(self.inbox, "draft-a", self.commit)
        _sidecar(self.inbox, "draft-b", self.commit)
        report = self._run([_marker("draft-a", self.commit)],
                           cleanup_snapshot_fn=lambda *a, **k: {"ok": True})
        self.assertEqual(report["deleted"]["orphan_snapshots"], [])

    def test_archived_lock_cleaned_immediately(self):
        done = self.inbox / ".done" / "draft-a"
        done.mkdir(parents=True, exist_ok=True)
        (done / "assessment.yaml").write_text("cases: []\n", encoding="utf-8")
        lock = self._make_lock(f"{sanitize_key('draft-a')}.yaml.lock", 0.01)
        _sidecar(self.inbox, "draft-a", self.commit)
        assessment_path(self.inbox, "draft-a").unlink()
        report = self._run([_marker("draft-a", self.commit)])
        self.assertFalse(lock.exists())

    def test_orphan_snapshot_skipped_when_work_order_unreadable(self):
        runs = self.inbox / ".groom" / "runs" / "run-x"
        runs.mkdir(parents=True)
        (runs / "work-orders.json").write_text("not json", encoding="utf-8")
        wt = self.snap_dir / f"main-{short_sha(self.commit)}"
        wt.mkdir(parents=True, exist_ok=True)
        (self.snap_dir / f"main-{short_sha(self.commit)}.json").write_text(
            json.dumps({"commit": self.commit}), encoding="utf-8")
        _sidecar(self.inbox, "draft-a", self.commit)
        report = self._run([_marker("draft-a", self.commit)],
                           cleanup_snapshot_fn=lambda *a, **k: {"ok": True})
        self.assertFalse(report["ok"])
        self.assertEqual(report["deleted"]["orphan_snapshots"], [])
        codes = [f["code"] for f in report["findings"]]
        self.assertIn("orphan-snapshot-scan-skipped", codes)

    # —— 日志 ——
    def test_cleanup_log_is_jsonl_with_decision_details(self):
        _sidecar(self.inbox, "draft-a", self.commit)
        self._run([_marker("draft-a", self.commit)])
        _sidecar(self.inbox, "draft-b", self.commit)
        self._run([_marker("draft-b", self.commit)])
        log = self.inbox / ".groom" / "cleanup-log.jsonl"
        lines = log.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 2)
        entry = json.loads(lines[0])
        self.assertTrue(entry["applied"])
        decision = entry["decisions"][0]
        self.assertEqual(decision["assessment_id"], "AID")
        self.assertEqual(decision["human_decision"], "new_pattern")


class SubmissionCleanupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groom-cleanup-records-")
        self.addCleanup(self.tmp.cleanup)
        self.repo = init_repo(Path(self.tmp.name) / "repo")
        self.inbox = self.repo / "postmortems" / "inbox"
        self.head = git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def record(self, key="draft-a", status="closed"):
        record = {
            "schema": "groom-submission/v1", "draft": key,
            "action": "new_pattern", "decision": "new_pattern",
            "case_id": "CASE-A", "submitted_case_id": "CASE-A",
            "category": "interrupt", "candidate_case": "",
            "assessment_id": "a" * 64, "assessed_commit": self.head,
            "assessed_content_sha256": "b" * 64,
            "submitted_content_sha256": "b" * 64,
            "target_path": "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml",
            "base_commit": self.head, "head_commit": self.head, "head": self.head,
            "status": status,
            "validation": {"content_sha256": "b" * 64, "cosign": True},
        }
        record["submission_id"] = groom_common.compute_submission_id(record)
        return record

    def write_sidecar(self, record):
        doc = {
            "assessment_id": record["assessment_id"],
            "content_binding": {"sha256": record["assessed_content_sha256"]},
            "assessment": {"proposed_novelty": record["action"],
                           "candidate_case": record["candidate_case"]},
            "submission": {k: v for k, v in record.items() if k != "status"},
            "provenance": {"compared_against_commit": self.head},
        }
        path = assessment_path(self.inbox, record["draft"])
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, dump_yaml(doc))
        return path

    def test_cleanup_records_deletes_only_successful_matching_submission(self):
        record = self.record()
        sidecar = self.write_sidecar(record)
        other = self.write_sidecar(self.record("draft-b"))
        report = groom_cleanup.cleanup_records(
            [record], self.repo, self.head, self.head, apply=True, post_merge=True)
        self.assertTrue(report["ok"], report)
        self.assertFalse(sidecar.exists())
        self.assertTrue(other.exists())
        log = (self.inbox / ".groom" / "cleanup-log.jsonl").read_text(encoding="utf-8")
        decision = json.loads(log.splitlines()[-1])["decisions"][0]
        self.assertEqual(decision["submission_id"], record["submission_id"])
        self.assertTrue(decision["validation"]["cosign"])

    def test_missing_sidecar_after_log_failure_resumes_as_already_deleted(self):
        record = self.record()
        report = groom_cleanup.cleanup_records(
            [record], self.repo, self.head, self.head, apply=True, post_merge=True)
        self.assertTrue(report["ok"], report)
        self.assertIn("draft-a", report["already_deleted"]["assessments"])
        self.assertNotIn("draft-a", report["deleted"]["kept"])

    def test_old_record_does_not_delete_new_submission(self):
        record = self.record()
        replacement = self.record()
        replacement["assessment_id"] = "c" * 64
        replacement["submission_id"] = groom_common.compute_submission_id(replacement)
        sidecar = self.write_sidecar(replacement)
        report = groom_cleanup.cleanup_records(
            [record], self.repo, self.head, self.head, apply=True, post_merge=True)
        self.assertTrue(sidecar.exists())
        self.assertIn("draft-a", report["deleted"]["kept"])
        self.assertIn("assessment_id", report["kept_reasons"]["draft-a"])

    def test_failed_record_is_rejected_before_deletion(self):
        record = self.record(status="error")
        sidecar = self.write_sidecar(record)
        report = groom_cleanup.cleanup_records(
            [record], self.repo, self.head, self.head, apply=True, post_merge=True)
        self.assertFalse(report["ok"])
        self.assertTrue(sidecar.exists())
        self.assertIn("invalid-cleanup-record",
                      [finding["code"] for finding in report["findings"]])


if __name__ == "__main__":
    unittest.main()
