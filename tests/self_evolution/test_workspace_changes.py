# -*- coding: utf-8 -*-
"""ChangeView / Diff / PR delivery tests (fixtures only; no network)."""

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT / "scripts"))

from evolve.workspace import Workspace, WorkspaceError  # noqa: E402
from evolve.workspace import api, change_diff, changes, delivery  # noqa: E402
from rsi_workspace_server import WorkspaceServer  # noqa: E402


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def write_jsonl(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                    encoding="utf-8")


class ChangeFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name) / ".s2-replay" / "evolve"
        self.ws = Workspace(ROOT, self.base)
        self.run = self.base / "run-a"
        before = "alpha\nbeta\ngamma\n"
        after = "alpha\nbeta changed\ngamma\ndelta\n"
        rows = [
            {"id": "P-1", "parent": None, "status": "evaluated", "decision": None,
             "artifact": {"diff": before, "files": ["skills/a.md"]},
             "scores": {"objective": 0.25}, "feedback": {"f": False},
             "at": "2026-01-01T00:00:00+00:00"},
            {"id": "P-1", "parent": None, "status": "evaluated", "decision": None,
             "artifact": {"diff": before, "files": ["skills/a.md"]},
             "scores": {"objective": 0.25}, "feedback": {"f": False},
             "at": "2026-01-01T00:01:00+00:00"},
            {"id": "P-2", "parent": "P-1", "status": "evaluated", "decision": "accept",
             "artifact": {"diff": after, "files": ["skills/a.md"]},
             "scores": {"objective": 0.75}, "feedback": {"f": True},
             "at": "2026-01-01T00:02:00+00:00"},
        ]
        write_jsonl(self.run / "proposals.jsonl", rows)
        write_json(self.run / "state.json", {"reports": {
            "P-2": {"feedback": {"f": True}, "details": {"f": "changed"},
                    "regression": {"r1": True}}}})
        write_json(self.run / "recorded.json", {"experiment_id": "EX-1"})

    def test_view_dedup_parent_scores(self):
        view = changes.build_view(self.ws, "EX-1")
        nodes = [n for r in view["runs"] for n in r["nodes"]]
        self.assertEqual(len(nodes), 2)
        p2 = next(n for n in nodes if n["nativeId"] == "P-2")
        self.assertEqual(p2["parentId"], "P-1")
        self.assertEqual(p2["scores"]["objective"], 0.75)
        self.assertEqual(p2["snapshotCount"], 1)
        self.assertTrue(p2["experimentId"] == "EX-1")
        self.assertEqual(p2["regression"], {"r1": True})
        self.assertEqual(p2["feedbackDetails"], {"f": "changed"})
        self.assertEqual(view["gate"]["accepted"][0]["nodeId"], p2["nodeId"])

    def test_missing_parent_is_gap(self):
        write_jsonl(self.run / "proposals.jsonl", [
            {"id": "P-9", "parent": "missing", "artifact": {"diff": "x"},
             "at": "2026-01-01T00:00:00+00:00"}])
        node = changes.build_view(self.ws, "EX-1")["runs"][0]["nodes"][0]
        self.assertIn("parent_missing", [g["code"] for g in node["gaps"]])

    def test_diff_parent_seed_and_side(self):
        node = next(n for n in changes.build_view(self.ws, "EX-1")["runs"][0]["nodes"]
                    if n["nativeId"] == "P-2")
        parent = changes.diff_view(self.ws, node["nodeId"], "parent", "unified", "EX-1")
        self.assertTrue(parent["available"])
        self.assertEqual(parent["additions"], 2)
        self.assertEqual(parent["deletions"], 1)
        self.assertIn("+delta", parent["unified"])
        seed = changes.diff_view(self.ws, node["nodeId"], "seed", "side", "EX-1")
        self.assertTrue(seed["available"])
        self.assertTrue(any(row["kind"] == "insert" for row in seed["rows"]))
        recorded = changes.diff_view(self.ws, node["nodeId"], "recorded", "unified", "EX-1")
        self.assertFalse(recorded["available"])
        self.assertEqual(recorded["gaps"][0]["code"], "recorded_not_unified")

    def test_missing_content_never_uses_worktree(self):
        write_jsonl(self.run / "proposals.jsonl", [
            {"id": "P-1", "parent": None, "artifact": {"diff": "seed", "files": ["x"]},
             "at": "2026-01-01T00:00:00+00:00"},
            {"id": "P-3", "parent": "P-1",
             "artifact": {"diff": "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"},
             "files": ["x"], "scores": {}, "at": "2026-01-01T00:00:01+00:00"}])
        view = changes.build_view(self.ws, "EX-1")
        node = next(n for n in view["runs"][0]["nodes"] if n["nativeId"] == "P-3")
        self.assertIsNone(node["content"])
        diff = changes.diff_view(self.ws, node["nodeId"], "parent", "unified", "EX-1")
        self.assertFalse(diff["available"])
        self.assertEqual(diff["gaps"][0]["code"], "content_missing")

    def test_api_routes_read_and_link(self):
        view = api.api_experiments_changes(self.ws, {"experiment": "EX-1"})
        node = next(n for n in view["runs"][0]["nodes"] if n["nativeId"] == "P-2")
        detail = api.api_changes_detail(self.ws, {"node": node["nodeId"],
                                                  "experiment": "EX-1"})
        self.assertEqual(detail["node"]["nativeId"], "P-2")
        diff = api.api_changes_diff(self.ws, {"node": node["nodeId"], "against": "parent",
                                              "mode": "unified", "experiment": "EX-1"})
        self.assertTrue(diff["available"])
        linked = api.api_delivery_link(self.ws, {
            "node": node["nodeId"], "repo": "o/r", "number": "7", "experiment": "EX-1"})
        self.assertTrue(linked["linked"])
        shown = api.api_changes_delivery(self.ws, {"node": node["nodeId"]})
        self.assertTrue(shown["linked"])
        self.assertIsNone(shown["snapshot"])
        with self.assertRaises(WorkspaceError):
            api.api_changes_detail(self.ws, {"node": "missing/node"})

    def test_state_gepa_candidates_and_bounded_coverage(self):
        write_json(self.base / "run-b" / "state.json", {"loop": {"state": {
            "state_schema": "agent-gepa-v1",
            "candidates": [
                {"id": "c0", "parent": None, "skill": "seed", "scores": {}, "feedback": {}},
                {"id": "c1", "parent": "c0", "skill": "next", "scores": {"s": 0.5},
                 "feedback": {"f": "x"}}]}}})
        nodes = [n for r in changes.build_view(self.ws)["runs"] for n in r["nodes"]
                 if r["runId"] == "run-b"]
        self.assertEqual({n["nativeId"] for n in nodes}, {"c0", "c1"})
        self.assertEqual(nodes[0]["content"], "seed")


class DiffTest(unittest.TestCase):
    def test_add_delete_binary_mode(self):
        added = change_diff.unified_diff(None, "a\nb\n", "new.txt")
        self.assertEqual(added["change"], "added")
        self.assertIsNone(added["before_sha256"])
        deleted = change_diff.unified_diff("a\n", None, "old.txt")
        self.assertEqual(deleted["change"], "deleted")
        binary = change_diff.binary_diff(b"\x00\x01", b"\x00\x02", "blob.bin", mode="100755")
        self.assertTrue(binary["binary"])
        self.assertEqual(binary["mode"], "100755")

    def test_side_by_side_and_truncation(self):
        side = change_diff.side_by_side("a\nb\n", "a\nc\n", "x")
        self.assertTrue(any(row["kind"] == "replace" for row in side["rows"]))
        huge = "x\n" * (change_diff.MAX_ROWS + 10)
        side_huge = change_diff.side_by_side("y\n", huge, "x")
        self.assertTrue(side_huge["truncated"])

    def test_patch_id_is_assist_only(self):
        left = "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"
        right = "--- a/x\n+++ b/x\n@@ -9 +9 @@\n-a\n+b\n"
        self.assertEqual(change_diff.patch_id(left), change_diff.patch_id(right))
        self.assertNotEqual(change_diff.patch_id("+a\n"), change_diff.patch_id("+b\n"))


class DeliveryTest(ChangeFixture):
    def _snapshot(self, head_sha="h1", base_sha="b1", head_text="alpha\nbeta changed\ngamma\ndelta\n",
                  base_text="alpha\nbeta\ngamma\n", extra=False, stale=False):
        files = [{"filename": "skills/a.md", "status": "modified", "patch": "@@ -1 +1 @@",
                  "patchTruncated": True}]
        if extra:
            files.append({"filename": "other.txt", "status": "added", "patch": None,
                          "patchTruncated": True})
        return {
            "schema": "rsi-delivery-v1", "repo": "o/r", "number": 7,
            "url": "https://github.com/o/r/pull/7", "title": "t", "state": "open",
            "merged": False, "base": {"ref": "main", "sha": base_sha},
            "head": {"ref": "feat", "sha": head_sha}, "merge_commit_sha": None,
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-02T00:00:00Z",
            "merged_at": None, "files": files,
            "reviews": [{"state": "APPROVED", "commit_id": head_sha, "submitted_at": "x"},
                        {"state": "APPROVED", "commit_id": "old", "submitted_at": "y"}],
            "checks": [{"name": "ci", "conclusion": "success", "head_sha": head_sha},
                       {"name": "old", "conclusion": "failure", "head_sha": "old"}],
            "contents": {"skills/a.md": {
                "base": {"sha256": delivery.hashlib.sha256(base_text.encode()).hexdigest()},
                "head": {"sha256": delivery.hashlib.sha256(head_text.encode()).hexdigest()}}},
            "complete": {"files": False, "reviews": True, "checks": True},
            "truncatedFiles": ["skills/a.md"], "errors": [],
            "fetched_at": "2026-01-03T00:00:00Z", "source": "github_api",
            "stale": stale,
        }

    def test_link_requires_content_and_writes_archive(self):
        node = next(n for n in changes.build_view(self.ws, "EX-1")["runs"][0]["nodes"]
                    if n["nativeId"] == "P-2")
        result = delivery.link_delivery(self.ws, node["nodeId"], "o/r", 7, "EX-1")
        self.assertTrue(result["linked"])
        shown = delivery.delivery_for(self.ws, node["nodeId"])
        self.assertTrue(shown["linked"])
        self.assertEqual(shown["link"]["number"], 7)
        self.assertIsNotNone(shown["link"]["testedBaseSha256"])

    def test_exact_head_match_and_stale_review_ci(self):
        snap = self._snapshot()
        node = {"files": ["skills/a.md"], "contentSha256":
                delivery.hashlib.sha256("alpha\nbeta changed\ngamma\ndelta\n".encode()).hexdigest()}
        cons = delivery.consistency(node, snap)
        self.assertEqual(cons["level"], "verified")
        self.assertEqual(cons["reviewCountAtHead"], 1)
        self.assertEqual(cons["checkCountAtHead"], 1)

    def test_head_changed_and_extra_files(self):
        node = {"files": ["skills/a.md"], "contentSha256":
                delivery.hashlib.sha256("different\n".encode()).hexdigest()}
        cons = delivery.consistency(node, self._snapshot())
        self.assertEqual(cons["level"], "error")
        extra = delivery.consistency(
            {"files": ["skills/a.md"], "contentSha256": delivery.hashlib.sha256(
                "alpha\nbeta changed\ngamma\ndelta\n".encode()).hexdigest()},
            self._snapshot(extra=True))
        self.assertEqual(extra["level"], "warn")
        self.assertIn("pr_extra_files", [c["code"] for c in extra["checks"]])

    def test_base_changed_requires_revalidation(self):
        node = {"files": ["skills/a.md"], "contentSha256":
                delivery.hashlib.sha256("alpha\nbeta changed\ngamma\ndelta\n".encode()).hexdigest()}
        tested = {"testedBaseSha256": delivery.hashlib.sha256(b"old base\n").hexdigest()}
        cons = delivery.consistency(node, self._snapshot(), tested)
        self.assertEqual(cons["level"], "revalidate")
        self.assertIn("base_changed", [c["code"] for c in cons["checks"]])

    def test_head_updated_invalidates_old_verification(self):
        node = {"files": ["skills/a.md"], "contentSha256":
                delivery.hashlib.sha256("alpha\nbeta changed\ngamma\ndelta\n".encode()).hexdigest()}
        cons = delivery.consistency(node, self._snapshot(), previous_head="old-head")
        self.assertEqual(cons["level"], "revalidate")
        self.assertIn("head_changed", [c["code"] for c in cons["checks"]])

    def test_refresh_failure_keeps_stale_snapshot(self):
        node = next(n for n in changes.build_view(self.ws, "EX-1")["runs"][0]["nodes"]
                    if n["nativeId"] == "P-2")
        delivery.link_delivery(self.ws, node["nodeId"], "o/r", 7, "EX-1")
        good = lambda repo, number: self._snapshot()  # noqa: E731
        delivery.refresh_delivery(self.ws, node["nodeId"], query=good)
        bad = lambda repo, number: (_ for _ in ()).throw(WorkspaceError("E_GH", "network"))  # noqa: E731
        result = delivery.refresh_delivery(self.ws, node["nodeId"], query=bad)
        self.assertTrue(result["stale"])
        self.assertTrue(result["snapshot"]["stale"])
        self.assertIsNotNone(result["snapshot"]["fetched_at"])

    def test_invalid_link_args(self):
        node = changes.build_view(self.ws, "EX-1")["runs"][0]["nodes"][0]
        with self.assertRaises(WorkspaceError):
            delivery.link_delivery(self.ws, node["nodeId"], "bad repo", 7)
        with self.assertRaises(WorkspaceError):
            delivery.link_delivery(self.ws, node["nodeId"], "o/r", 0)


class ApiHttpTest(unittest.TestCase):
    def test_changes_routes_exist_and_require_token(self):
        with tempfile.TemporaryDirectory() as temp:
            ws = Workspace(ROOT, Path(temp) / "evolve")
            server = WorkspaceServer(("127.0.0.1", 0), ws)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.shutdown)
            base = f"http://127.0.0.1:{server.server_address[1]}"
            payload = json.dumps({"experiment": "EX-none"}).encode()
            request = urllib.request.Request(
                base + "/api/experiments/changes", data=payload, method="POST",
                headers={"Content-Type": "application/json",
                         "X-RSI-Token": server.token})
            with urllib.request.urlopen(request, timeout=5) as response:
                data = json.loads(response.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertEqual(data["value"]["coverage"]["nodes"], 0)
            try:
                urllib.request.urlopen(urllib.request.Request(
                    base + "/api/experiments/changes", data=payload, method="POST",
                    headers={"Content-Type": "application/json"}), timeout=5)
            except urllib.error.HTTPError as exc:
                self.assertEqual(exc.code, 403)
            else:
                self.fail("未带 token 的请求不应成功")


class CaptureTest(unittest.TestCase):
    def test_capture_binds_base_and_file_hashes(self):
        from evolve.flow import _capture_binding
        from evolve.proposal_engine import Proposal
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "repo"
            root.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
            (root / "x.txt").write_text("before\n", encoding="utf-8")
            subprocess.run(["git", "add", "x.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True,
                                  capture_output=True, text=True, encoding="utf-8").stdout.strip()
            workspace = Path(temp) / "ws"
            workspace.mkdir()
            (workspace / "x.txt").write_text("after\n", encoding="utf-8")
            proposal = Proposal(
                id="P-1", target="tooling", component="x.txt", summary="s",
                artifact_kind="code", artifact={"files": ["x.txt"]}, draft={},
                candidate={"base_rev": base, "file": "x.txt"})
            capture = _capture_binding(root, proposal, workspace, "--- a/x\n+++ b/x\n",
                                        ["S-1"], {"budget": 1})
            self.assertEqual(capture["status"], "captured")
            self.assertEqual(capture["baseCommit"], base)
            self.assertNotEqual(capture["files"][0]["beforeSha256"],
                                capture["files"][0]["afterSha256"])
            self.assertEqual(len(capture["diffDigest"]), 64)


class DeliveryPlatformTest(unittest.TestCase):
    def test_pages_flatten_and_truncated_patch(self):
        pr = {"html_url": "u", "title": "t", "state": "open", "draft": False,
              "merged": False, "mergeable": True,
              "base": {"ref": "main", "sha": "b"}, "head": {"ref": "f", "sha": "h"},
              "merge_commit_sha": None, "created_at": "c", "updated_at": "u",
              "merged_at": None}
        files = [[{"filename": "a.py", "status": "modified", "patch": None}]]
        reviews = [[{"id": 1, "state": "APPROVED", "commit_id": "h",
                     "submitted_at": "t", "user": {"login": "u"}}]]
        checks = {"check_runs": [{"name": "ci", "status": "completed",
                                  "conclusion": "success", "head_sha": "h"}]}
        def fake(args):
            if "files" in args[1]:
                return json.dumps(files)
            if "reviews" in args[1]:
                return json.dumps(reviews)
            if "check-runs" in args[1]:
                return json.dumps(checks)
            return json.dumps(pr)
        with mock.patch.object(delivery, "_gh", side_effect=fake):
            snap = delivery.github_snapshot("o/r", 7, fetch_contents=False)
        self.assertEqual(snap["files"][0]["filename"], "a.py")
        self.assertTrue(snap["files"][0]["patchTruncated"])
        self.assertEqual(snap["truncatedFiles"], ["a.py"])
        self.assertFalse(snap["complete"]["files"])
        self.assertEqual(snap["reviews"][0]["commit_id"], "h")
        self.assertEqual(snap["checks"][0]["name"], "ci")


if __name__ == "__main__":
    unittest.main()
