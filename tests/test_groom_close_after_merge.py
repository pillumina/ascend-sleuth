"""submission 驱动的合入后收尾：证据核对、逐稿执行与故障恢复。"""

import argparse
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tests.groom_fixtures import (  # noqa: E402
    commit_all, git, init_repo, make_index, run_py, snapshot_meta, write_case, write_draft, write_json,
)
from groom_common import (  # noqa: E402
    assessment_path, canonical_content_sha, compute_submission_id, sha256_full,
)
import groom_close_after_merge as gam  # noqa: E402
import pr_status  # noqa: E402

TRACE_TMPL = """session_id: "{sid}"
status: resolved
summary: "HCCL 超时，链路恢复后自愈"
severity: service-affecting
fix_emitted: true
updated_at: "2026-11-01T09:00:00+08:00"
sedimented:
  state: submitted
  case_id: ""
  inbox_path: "postmortems/inbox/{key}.case.yaml"
trace:
  - {{step: 1, role: user, content: "贴了栈"}}
"""
CASE_REL = "knowledge/inference/vllm-ascend/interrupt/DRAFT-A.yaml"
OTHER_CASE_REL = "knowledge/inference/vllm-ascend/interrupt/DRAFT-B.yaml"
PM_REL = "postmortems/2026-Q4/draft-a.md"
KEY = "draft-a"
AID = "a" * 64


class AfterMergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groom-after-merge-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = init_repo(self.base / "repo")
        git(self.repo, "remote", "add", "origin", "https://github.com/owner/repo.git")
        self.inbox = self.repo / "postmortems" / "inbox"
        (self.repo / "traces").mkdir(parents=True, exist_ok=True)
        self.make_draft(KEY, "DRAFT-A", self.case_kwargs("DRAFT-A"))
        case_path = write_case(self.repo, CASE_REL, **self.case_kwargs("DRAFT-A"))
        self.case_sha = canonical_content_sha(
            yaml.safe_load(case_path.read_text(encoding="utf-8"))["cases"][0])
        self.head = commit_all(self.repo, "case")
        self.base_commit = git(self.repo, "rev-parse", f"{self.head}^").stdout.strip()
        self.merge = self.head
        self.write_sidecar(KEY)
        self.write_pr(KEY)
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.merge)

    @staticmethod
    def case_kwargs(cid):
        return dict(cid=cid, title="HCCL timeout", symptoms=("HCCL timeout",),
                    root_cause="link failure", fix="restore link", tags=("hccl",))

    def make_draft(self, key, cid, kwargs):
        sid = f"2026-11-01-{key}"
        draft = write_draft(self.repo, key=key, **kwargs)
        draft.write_text(f"# 来源: traces/{sid}.yaml\n" + draft.read_text(encoding="utf-8"),
                         encoding="utf-8")
        trace = self.repo / "traces" / f"{sid}.yaml"
        trace.write_text(TRACE_TMPL.format(sid=sid, key=key), encoding="utf-8")
        return sid

    def submission(self, key=KEY, action="new_pattern", case_id="DRAFT-A",
                   target_path=CASE_REL, assessed_sha=None, submitted_sha=None,
                   head=None, base_commit=None, assessment_id=AID):
        record = {
            "schema": "groom-submission/v1", "draft": key,
            "action": action, "decision": action,
            "case_id": case_id, "submitted_case_id": case_id,
            "category": "interrupt",
            "candidate_case": case_id if action in ("covered", "variant") else "",
            "assessment_id": assessment_id,
            "assessed_commit": self.base_commit,
            "assessed_content_sha256": assessed_sha or self.case_sha,
            "submitted_content_sha256": submitted_sha or self.case_sha,
            "target_path": target_path,
            "base_commit": base_commit or self.base_commit,
            "head_commit": head or self.head, "head": head or self.head,
            "validation": {"content_sha256": assessed_sha or self.case_sha,
                           "checks": {"structure": True, "gate": True},
                           "cosign": True},
        }
        record["submission_id"] = compute_submission_id(record)
        return record

    def write_sidecar(self, key=KEY, **submission_kwargs):
        submission = self.submission(key=key, **submission_kwargs)
        doc = {
            "assessment_id": submission["assessment_id"],
            "content_binding": {"sha256": submission["assessed_content_sha256"]},
            "draft_case_id": submission["case_id"], "draft_category": "interrupt",
            "assessment": {"proposed_novelty": submission["action"],
                           "candidate_case": submission["candidate_case"]},
            "submission": submission,
            "provenance": {"compared_against_commit": submission["assessed_commit"]},
        }
        path = assessment_path(self.inbox, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        return submission

    def write_pr(self, key=KEY, merge=None, head=None, state="merged", url=None,
                 submission_id=None, base="main"):
        ledger = pr_status.load_ledger(self.repo)
        if submission_id is None:
            doc = yaml.safe_load(assessment_path(self.inbox, key).read_text(encoding="utf-8"))
            submission_id = doc["submission"]["submission_id"]
        ledger["prs"][key] = {
            "platform": "github", "repo": "owner/repo", "number": 7,
            "url": url or "https://github.com/owner/repo/pull/7",
            "state": state, "source": "platform", "merge_commit": merge or self.merge,
            "head": head or self.head, "submission_id": submission_id, "base": base,
        }
        pr_status.save_ledger(self.repo, ledger)

    def run_local(self, *keys, merge=None, apply=True, cleanup=False, extra=()):
        merge = merge or self.merge
        args = ["scripts/groom_close_after_merge.py", "--repo", str(self.repo),
                "--merge", merge, "--base-ref", "origin/main", "--pr-head", self.head,
                "--pr-url", "https://github.com/owner/repo/pull/7", "--json"]
        for key in keys or (KEY,):
            args += ["--draft-key", key]
        if apply:
            args.append("--apply")
        if not cleanup:
            args.append("--no-cleanup")
        args += list(extra)
        return run_py(self.repo, *args)

    def direct_args(self, *keys, cleanup=False):
        return argparse.Namespace(
            pr_body_file=None, draft_key=list(keys or (KEY,)), merge=self.merge,
            base=None, base_ref="origin/main", allow_unmerged=False,
            repo=str(self.repo), traces=None, apply=True, no_cleanup=not cleanup,
            json=True, pr_url="https://github.com/owner/repo/pull/7", pr_head=self.head,
        )

    def trace_doc(self, key=KEY):
        path = self.repo / "traces" / f"2026-11-01-{key}.yaml"
        return yaml.safe_load(path.read_text(encoding="utf-8"))

    def close_logs(self):
        path = self.inbox / ".groom" / "close-log.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def ordinary_merge(self):
        git(self.repo, "checkout", "-q", "-b", "ordinary-merge", self.base_commit)
        git(self.repo, "merge", "--no-ff", self.head, "-m", "merge PR #7")
        self.merge = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.merge)
        git(self.repo, "checkout", "-q", "main")
        self.write_pr(KEY, merge=self.merge)

    def squash_merge(self):
        git(self.repo, "checkout", "-q", "-b", "squash-merge", self.base_commit)
        git(self.repo, "merge", "--squash", self.head)
        git(self.repo, "commit", "-qm", "squash PR #7")
        self.merge = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.merge)
        git(self.repo, "checkout", "-q", "main")
        self.write_pr(KEY, merge=self.merge)

    def make_covered(self):
        text = "# 复盘正文\n\n根因与修复证据。\n"
        path = self.repo / PM_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        previous_head = self.head
        self.head = commit_all(self.repo, "covered postmortem")
        self.merge = self.head
        submitted_sha = sha256_full(text)
        submission = self.write_sidecar(
            KEY, action="covered", target_path=PM_REL, submitted_sha=submitted_sha,
            head=self.head, base_commit=previous_head)
        self.write_pr(KEY)
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.merge)
        return submission

    def test_fast_forward_close_preserves_validation(self):
        proc = self.run_local(KEY)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "knowledge")
        self.assertFalse((self.inbox / f"{KEY}.case.yaml").exists())
        log = self.close_logs()[-1]
        self.assertEqual(log["submission_id"], self.submission()["submission_id"])
        self.assertTrue(log["validation"]["cosign"])

    def test_ordinary_merge_uses_first_parent_diff(self):
        self.ordinary_merge()
        proc = self.run_local(KEY, merge=self.merge)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "knowledge")

    def test_squash_merge_uses_submission_head_and_merged_content(self):
        self.squash_merge()
        proc = self.run_local(KEY, merge=self.merge)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "knowledge")

    def test_markdown_only_stays_local_and_previously_open_pr_can_still_close(self):
        key = "timeout"
        body = "# 连接超时\n\nsource_session: example-timeout\n\n切换网卡复测仍超时，未确认根因。\n"
        trace = self.repo / "traces" / "example-timeout.yaml"
        trace.write_text(TRACE_TMPL.format(sid="example-timeout", key=key).replace(
            'case_id: ""', 'case_id: "OLD-ID"'), encoding="utf-8")
        (self.inbox / f"{key}.md").write_text(body, encoding="utf-8")
        (self.inbox / "README.md").write_text("# 说明", encoding="utf-8")
        make_index(self.repo)
        base = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "update-ref", "refs/remotes/origin/main", base)
        meta = write_json(self.base / "meta.json", snapshot_meta(self.repo))
        work = self.base / "orders.json"

        def ok(*args):
            p = run_py(self.repo, *args)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            return p.stdout

        ok("scripts/groom_candidates.py", "--snapshot", str(meta), "--all", "--out", str(work))
        orders = json.loads(work.read_text(encoding="utf-8"))["orders"]
        self.assertEqual([o["draft"]["draft_key"] for o in orders], [key])
        order = orders[0]
        self.assertIn("切换网卡", order["draft"]["postmortem_text"])
        result = {"draft_key": key, "work_order_id": order["work_order_id"],
                  "draft_sha256": order["draft"]["case_sha256"], "snapshot_commit": base,
                  "candidate_ids": [c["id"] for c in order["candidates"]],
                  "final_decision": {"action": "postmortem_only", "needs_human": False,
                                     "increment": "换网卡的排除实验", "reason": "只有排除实验可验证"}}
        results = self.base / "results"
        write_json(results / f"{key}.result.json", result)
        ok("scripts/groom_record.py", "--snapshot", str(meta), "--work-orders", str(work),
           "--results-dir", str(results))
        sidecar = assessment_path(self.inbox, key)
        doc = yaml.safe_load(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(doc["assessment"]["disposition"], "local_only")
        self.assertFalse(doc["promotion_gate"]["allowed"])
        self.assertNotIn("submission", doc)
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")
        snapshot = json.loads(ok("scripts/groom_status.py", "--snapshot", str(meta), "--json"))
        row = next(d for d in snapshot["drafts"] if d["draft"] == key)
        self.assertEqual(row["group"], "local_only", row.get("stale_reasons"))
        result = json.loads(ok("scripts/groom_recheck.py", "--draft-key", key, "--base", base,
                               "--head", base, "--json"))
        self.assertEqual(result["pr_preview"], [])
        self.assertEqual(result["submissions"], [])
        self.assertEqual(result["draft_results"][0]["status"], "local_only")
        pm = self.repo / "postmortems" / "2026-Q4" / f"{key}.md"
        self.assertFalse(pm.exists())

        # 模拟策略切换前已经提过 PR 的绑定，仍可按原文和提交核对收尾。
        pm.parent.mkdir(exist_ok=True)
        pm.write_text(body, encoding="utf-8")
        self.head = self.merge = commit_all(self.repo, "historical postmortem")
        doc["assessment"]["disposition"] = doc["review_state"] = "ready"
        doc["promotion_gate"] = {"allowed": True, "blocked_reason": None}
        doc["submission"] = self.submission(
            key=key, action="postmortem_only", case_id="", base_commit=base,
            target_path=pm.relative_to(self.repo).as_posix(),
            assessed_sha=doc["content_binding"]["sha256"], submitted_sha=sha256_full(body),
            assessment_id=doc["assessment_id"])
        sidecar.write_text(yaml.safe_dump(doc), encoding="utf-8")
        self.write_pr(key)
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.merge)
        draft = self.inbox / f"{key}.md"
        draft.write_text(body.replace("example-timeout", "other"), encoding="utf-8")
        self.assertEqual(self.run_local(key).returncode, 2)
        self.assertTrue(draft.is_file())
        draft.write_text(body, encoding="utf-8")
        p = self.run_local(key, cleanup=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        state = yaml.safe_load(trace.read_text(encoding="utf-8"))["sedimented"]
        self.assertEqual((state["state"], state["case_id"]), ("archived", ""))
        self.assertTrue((self.inbox / ".done" / key / f"{key}.md").is_file())
        self.assertFalse(assessment_path(self.inbox, key).exists())
        self.assertEqual(self.close_logs()[-1]["decision"], "postmortem_only")

    def test_covered_checks_full_text_hash(self):
        self.make_covered()
        proc = self.run_local(KEY)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "archived")
        self.assertEqual(self.close_logs()[-1]["content_sha256"],
                         self.close_logs()[-1]["submitted_content_sha256"])

    def test_covered_text_change_is_not_closed(self):
        submission = self.make_covered()
        path = self.repo / PM_REL
        path.write_text("# 评审改过的复盘\n", encoding="utf-8")
        self.merge = commit_all(self.repo, "review edits postmortem")
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.merge)
        proc = self.run_local(KEY, merge=self.merge)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("content-mismatch", proc.stdout)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "submitted")
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())
        self.assertEqual(submission["head_commit"], self.head)

    def test_trace_error_blocks_move_and_log(self):
        out = io.StringIO()
        with mock.patch.object(gam, "writeback_trace", return_value="error:mock trace failure"), \
                mock.patch.object(gam, "move_draft") as move, \
                contextlib.redirect_stdout(out):
            rc = gam.run(self.direct_args(KEY))
        self.assertEqual(rc, 2, out.getvalue())
        move.assert_not_called()
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "submitted")
        self.assertEqual(self.close_logs(), [])

    def test_close_log_failure_recovers_without_duplicate_trace(self):
        out = io.StringIO()
        with mock.patch.object(gam, "append_log", side_effect=OSError("mock log full")), \
                contextlib.redirect_stdout(out):
            rc = gam.run(self.direct_args(KEY))
        self.assertEqual(rc, 2, out.getvalue())
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "knowledge")
        self.assertFalse((self.inbox / f"{KEY}.case.yaml").exists())
        before = (self.repo / "traces" / f"2026-11-01-{KEY}.yaml").read_bytes()
        proc = self.run_local(KEY)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((self.repo / "traces" / f"2026-11-01-{KEY}.yaml").read_bytes(), before)
        self.assertEqual(len(self.close_logs()), 1)

    def add_second_valid_draft(self, bad_content=False):
        second_head_base = self.head
        self.make_draft("draft-b", "DRAFT-B", self.case_kwargs("DRAFT-B"))
        write_case(self.repo, OTHER_CASE_REL, **self.case_kwargs("DRAFT-B"))
        case_b = yaml.safe_load((self.repo / OTHER_CASE_REL).read_text(encoding="utf-8"))["cases"][0]
        sha_b = canonical_content_sha(case_b)
        self.head = commit_all(self.repo, "second case")
        self.merge = self.head
        first = self.write_sidecar(KEY, head=self.head)
        second = self.write_sidecar(
            "draft-b", action="new_pattern", case_id="DRAFT-B", target_path=OTHER_CASE_REL,
            assessed_sha=sha_b, submitted_sha=("0" * 64 if bad_content else sha_b),
            head=self.head, base_commit=second_head_base, assessment_id="b" * 64)
        self.write_pr(KEY)
        self.write_pr("draft-b")
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.merge)
        return first, second, sha_b

    def test_partial_success_and_retry_only_remaining_item(self):
        _first, _second, sha_b = self.add_second_valid_draft(bad_content=True)
        proc = self.run_local(KEY, "draft-b")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["summary"]["completed"], 1)
        self.assertEqual(payload["summary"]["failed"], 1)
        self.assertEqual(self.trace_doc(KEY)["sedimented"]["state"], "knowledge")
        self.assertEqual(self.trace_doc("draft-b")["sedimented"]["state"], "submitted")
        self.assertFalse((self.inbox / f"{KEY}.case.yaml").exists())
        self.assertTrue((self.inbox / "draft-b.case.yaml").exists())
        trace_a = (self.repo / "traces" / f"2026-11-01-{KEY}.yaml").read_bytes()

        second_base = yaml.safe_load(assessment_path(self.inbox, "draft-b").read_text(
            encoding="utf-8"))["submission"]["base_commit"]
        self.write_sidecar(
            "draft-b", action="new_pattern", case_id="DRAFT-B", target_path=OTHER_CASE_REL,
            assessed_sha=sha_b, submitted_sha=sha_b, head=self.head,
            base_commit=second_base, assessment_id="b" * 64)
        self.write_pr("draft-b")
        retry = self.run_local(KEY, "draft-b")
        self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
        statuses = {item["draft"]: item["status"] for item in json.loads(retry.stdout)["results"]}
        self.assertEqual(statuses, {KEY: "already-done", "draft-b": "closed"})
        self.assertEqual((self.repo / "traces" / f"2026-11-01-{KEY}.yaml").read_bytes(), trace_a)
        self.assertEqual(len([row for row in self.close_logs() if row["draft"] == KEY]), 1)
        self.assertEqual(self.trace_doc("draft-b")["sedimented"]["state"], "knowledge")

    def test_old_pr_result_cannot_close_new_assessment(self):
        path = assessment_path(self.inbox, KEY)
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc["assessment_id"] = "c" * 64
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        proc = self.run_local(KEY)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("submission-mismatch", proc.stdout)
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_head_mismatch_is_not_closed(self):
        self.write_pr(KEY, head=self.base_commit)
        proc = self.run_local(KEY)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("head-mismatch", proc.stdout)
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_pr_identity_mismatch_is_not_closed(self):
        proc = self.run_local(KEY, extra=("--pr-url", "https://github.com/other/repo/pull/7"))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("identity-mismatch", proc.stdout)
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_same_target_is_ambiguous_for_all_drafts(self):
        self.make_draft("draft-b", "DRAFT-A", self.case_kwargs("DRAFT-A"))
        self.write_sidecar("draft-b", assessment_id="b" * 64)
        self.write_pr("draft-b")
        proc = self.run_local(KEY, "draft-b")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        results = json.loads(proc.stdout)["results"]
        self.assertCountEqual([(r["draft"], r["code"]) for r in results],
                              [(KEY, "ambiguous-target"), ("draft-b", "ambiguous-target")])
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())
        self.assertTrue((self.inbox / "draft-b.case.yaml").exists())

    def test_body_cannot_replace_missing_submission(self):
        path = assessment_path(self.inbox, KEY)
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc.pop("submission")
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        body = self.base / "body.md"
        body.write_text("人工摘要，没有机器 marker\n", encoding="utf-8")
        proc = self.run_local(KEY, extra=("--pr-body-file", str(body)))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("missing-submission-binding", proc.stdout)

    def test_missing_draft_without_close_record_is_error(self):
        (self.inbox / f"{KEY}.case.yaml").unlink()
        proc = self.run_local(KEY)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("missing-draft", proc.stdout)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "submitted")


if __name__ == "__main__":
    unittest.main()
