"""无 PR 正式收尾与本地归档：评估动作、Trace 和队列边界。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tests.groom_fixtures import init_repo, run_py, write_case, write_draft  # noqa: E402
from groom_common import (  # noqa: E402
    assessment_path, case_fingerprint, draft_cases, find_drafts, read_postmortem, source_fingerprint,
)
from groom_close_draft import promoted_postmortem  # noqa: E402
import pr_status  # noqa: E402

TRACE_TMPL = """session_id: "{sid}"
status: resolved
summary: "HCCL 超时，链路恢复后自愈"
severity: service-affecting
fix_emitted: true
updated_at: "2026-10-30T09:00:00+08:00"
sedimented:
  state: submitted
  case_id: ""
  inbox_path: "postmortems/inbox/{key}.case.yaml"
trace:
  - {{step: 1, role: user, content: "贴了栈"}}
"""


class CloseDraftTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groom-close-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = init_repo(self.base / "repo")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml",
                   cid="CASE-A", title="HCCL timeout", symptoms=("HCCL timeout",),
                   root_cause="link failure", fix="restore link", tags=("hccl",))
        self.inbox = self.repo / "postmortems" / "inbox"
        self.sid = "2026-10-01-close-draft"
        (self.repo / "traces").mkdir(parents=True, exist_ok=True)

    def make_draft(self, key="draft-a", sid=None):
        draft = write_draft(self.repo, key=key, cid="DRAFT-A",
                            title="HCCL timeout", symptoms=("HCCL timeout",),
                            root_cause="link failure", fix="restore link", tags=("hccl",))
        header = f"# 来源: traces/{sid or self.sid}.yaml\n"
        draft.write_text(header + draft.read_text(encoding="utf-8"), encoding="utf-8")
        if sid is None:
            (self.repo / "traces" / f"{self.sid}.yaml").write_text(
                TRACE_TMPL.format(sid=self.sid, key=key), encoding="utf-8")
        return key

    def assess(self, key, action, candidate=None, gate=None):
        doc = {
            "schema": "groom-assessment/v2", "draft": key, "draft_case_id": "DRAFT-A",
            "assessment_id": "a" * 64,
            "assessment": {"proposed_novelty": action, "candidate_case": candidate,
                           "confidence": "high", "review_required": False},
            "content_binding": {"sha256": "b" * 64},
            "promotion_gate": gate or {"allowed": True, "blocked_reason": None},
        }
        path = assessment_path(self.inbox, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        return path

    def close(self, *args):
        return run_py(self.repo, "scripts/groom_close_draft.py", "--no-pr", *args)

    def trace_doc(self, sid=None):
        return yaml.safe_load((self.repo / "traces" / f"{sid or self.sid}.yaml")
                              .read_text(encoding="utf-8"))

    def write_pr(self, key, state):
        ledger = pr_status.empty_ledger()
        ledger["prs"][key] = {
            "platform": "github", "repo": "owner/repo", "number": 7,
            "url": "https://github.com/owner/repo/pull/7", "state": state,
            "source": "platform", "created_at": "2026-11-04T10:00:00+08:00",
        }
        pr_status.save_ledger(self.repo, ledger)

    def write_new_knowledge(self, cid="DRAFT-A"):
        write_case(self.repo, f"knowledge/inference/vllm-ascend/interrupt/{cid}.yaml",
                   cid=cid, title="HCCL timeout", symptoms=("HCCL timeout",),
                   root_cause="link failure", fix="restore link", tags=("hccl",))

    def test_postmortem_only_needs_same_text_and_no_case_id(self):
        key = "timeout"
        self.inbox.mkdir(parents=True, exist_ok=True)
        draft = self.inbox / f"{key}.md"
        draft.write_text("# 超时排查，未确认根因", encoding="utf-8")
        sidecar = self.assess(key, "postmortem_only")
        doc = yaml.safe_load(sidecar.read_text(encoding="utf-8"))
        doc["draft_sha256"] = case_fingerprint(read_postmortem(draft))
        sidecar.write_text(yaml.safe_dump(doc), encoding="utf-8")
        promoted = self.repo / "postmortems" / "2026-Q4" / draft.name
        promoted.parent.mkdir(parents=True, exist_ok=True)
        promoted.write_text("# 另一份复盘", encoding="utf-8")
        self.assertEqual(self.close("--draft-key", key, "--apply").returncode, 2)
        self.assertTrue(draft.exists())
        promoted.write_text(draft.read_text(encoding="utf-8"), encoding="utf-8")
        proc = self.close("--draft-key", key, "--apply", "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        row = json.loads(proc.stdout)["results"][0]
        self.assertEqual((row["state"], row["case_id"]), ("archived", ""))

    def test_paired_postmortem_must_match_assessment_and_quarterly_copy(self):
        key = self.make_draft()
        pm = self.inbox / f"{key}.md"
        body = "# 链路复测\n\n未能复现"
        pm.write_text(body, encoding="utf-8")
        draft = find_drafts(self.inbox)[0]
        sidecar = self.assess(key, "postmortem_only")
        doc = yaml.safe_load(sidecar.read_text(encoding="utf-8"))
        doc.update(draft_sha256=case_fingerprint(draft_cases(draft)[0]),
                   source_sha256=source_fingerprint(draft))
        sidecar.write_text(yaml.safe_dump(doc), encoding="utf-8")
        promoted = self.repo / "postmortems" / "2026-Q4" / pm.name
        promoted.parent.mkdir(parents=True, exist_ok=True)
        promoted.write_text("# 无关复盘", encoding="utf-8")
        self.assertEqual(self.close("--draft-key", key, "--apply").returncode, 2)
        pm.write_text("# 无关复盘", encoding="utf-8")
        self.assertEqual(self.close("--draft-key", key, "--apply").returncode, 2)
        pm.write_text(body, encoding="utf-8")
        promoted.write_text(body, encoding="utf-8")
        self.assertEqual(self.close("--draft-key", key, "--apply").returncode, 0)

    def test_duplicate_maps_to_covered_and_moves_draft(self):
        key = self.make_draft()
        self.assess(key, "duplicate", candidate="CASE-A")
        promoted = self.repo / "postmortems" / "2026-Q4" / f"{key}.md"
        promoted.parent.mkdir(parents=True, exist_ok=True)
        promoted.write_text("# 案例\n", encoding="utf-8")
        proc = self.close("--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "archived")
        self.assertEqual(self.trace_doc()["sedimented"]["case_id"], "CASE-A")
        self.assertFalse((self.inbox / f"{key}.case.yaml").exists())

    def test_covered_requires_promoted_postmortem(self):
        key = self.make_draft()
        self.assess(key, "covered", candidate="CASE-A")
        proc = self.close("--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "submitted")
        self.assertTrue((self.inbox / f"{key}.case.yaml").exists())

    def test_new_pattern_uses_case_id_override(self):
        key = self.make_draft()
        self.assess(key, "new_pattern")
        self.write_new_knowledge("CASE-NEW")
        proc = self.close("--draft-key", key, "--case-id", "CASE-NEW", "--apply")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "knowledge")
        self.assertEqual(self.trace_doc()["sedimented"]["case_id"], "CASE-NEW")

    def test_non_terminal_assessment_is_ignored(self):
        key = self.make_draft()
        self.assess(key, "ambiguous")
        proc = self.close("--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "submitted")
        self.assertTrue((self.inbox / f"{key}.case.yaml").exists())

    def test_human_decision_is_not_authorization(self):
        key = self.make_draft()
        path = self.assess(key, "new_pattern")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc["human_decision"] = {"decision": "reject"}
        doc["human_decision_valid"] = False
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        self.write_new_knowledge()
        proc = self.close("--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "knowledge")

    def test_gate_blocked_blocks_close(self):
        key = self.make_draft()
        self.assess(key, "new_pattern", gate={"allowed": False, "blocked_reason": "stale-snapshot"})
        self.write_new_knowledge()
        proc = self.close("--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("stale-snapshot", proc.stdout)
        self.assertTrue((self.inbox / f"{key}.case.yaml").exists())

    def test_ambiguous_source_session_blocks_close(self):
        key = self.make_draft()
        self.assess(key, "new_pattern")
        self.write_new_knowledge()
        path = self.inbox / f"{key}.case.yaml"
        path.write_text(path.read_text(encoding="utf-8")
                        + "# 来源: traces/2026-10-02-another.yaml\n", encoding="utf-8")
        proc = self.close("--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("多个", proc.stdout)
        self.assertTrue(path.exists())

    def test_promoted_postmortem_override(self):
        promoted = self.repo / "postmortems" / "2026-Q4" / "CASE-DIR.md"
        promoted.parent.mkdir(parents=True, exist_ok=True)
        promoted.write_text("# 案例\n", encoding="utf-8")
        self.assertEqual(promoted_postmortem(self.repo, "draft-dir", str(promoted)), promoted)
        self.assertIsNone(promoted_postmortem(self.repo, "draft-dir", str(self.inbox / "missing.md")))

    def test_open_pr_blocks_formal_close_and_archive(self):
        key = self.make_draft()
        self.assess(key, "new_pattern")
        self.write_new_knowledge()
        self.write_pr(key, "open")
        proc = run_py(self.repo, "scripts/groom_close_draft.py", "--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("PR 还没合入", proc.stdout)
        archive = run_py(self.repo, "scripts/groom_close_draft.py", "--draft-key", key,
                         "--archive", "--reason", "无复用价值", "--apply")
        self.assertEqual(archive.returncode, 2, archive.stdout + archive.stderr)
        self.assertTrue((self.inbox / f"{key}.case.yaml").exists())
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "submitted")

    def test_closed_pr_blocks_formal_close(self):
        key = self.make_draft()
        self.assess(key, "new_pattern")
        self.write_pr(key, "closed")
        proc = self.close("--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("PR 已关闭、没有合入", proc.stdout)

    def test_missing_record_requires_no_pr(self):
        key = self.make_draft()
        self.assess(key, "new_pattern")
        self.write_new_knowledge()
        proc = run_py(self.repo, "scripts/groom_close_draft.py", "--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("--no-pr", proc.stdout)

    def test_merged_record_uses_after_merge_or_explicit_bypass(self):
        key = self.make_draft()
        self.assess(key, "new_pattern")
        self.write_new_knowledge()
        self.write_pr(key, "merged")
        proc = self.close("--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("groom_close_after_merge.py", proc.stdout)
        bypass = self.close("--draft-key", key, "--allow-close-merged", "--apply")
        self.assertEqual(bypass.returncode, 0, bypass.stdout + bypass.stderr)
        log = (self.inbox / ".groom" / "close-log.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(log[-1])["mode"], "merged-local")

    def test_archive_without_pr_moves_without_trace_or_assessment(self):
        key = self.make_draft()
        before = (self.repo / "traces" / f"{self.sid}.yaml").read_bytes()
        proc = run_py(self.repo, "scripts/groom_close_draft.py", "--draft-key", key,
                      "--archive", "--reason", "证据不足且无复用价值", "--apply", "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse((self.inbox / f"{key}.case.yaml").exists())
        self.assertTrue((self.inbox / ".done" / key / f"{key}.case.yaml").exists())
        self.assertEqual((self.repo / "traces" / f"{self.sid}.yaml").read_bytes(), before)
        log = json.loads((self.inbox / ".groom" / "close-log.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(log["mode"], "local-archive")
        self.assertEqual(log["trace"], "skipped")

    def test_archive_preserves_assessment_outside_active_queue(self):
        key = self.make_draft()
        path = self.assess(key, "new_pattern")
        previous = path.read_bytes()
        args = ["scripts/groom_close_draft.py", "--draft-key", key,
                "--archive", "--reason", "没有复用价值", "--json"]
        preview = run_py(self.repo, *args)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertEqual(path.read_bytes(), previous)
        proc = run_py(self.repo, *args, "--apply")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(path.exists())
        self.assertEqual((self.inbox / ".done" / key / "assessment.yaml").read_bytes(), previous)
        self.assertEqual(self.trace_doc()["sedimented"]["state"], "submitted")

    def test_archive_requires_reason(self):
        key = self.make_draft()
        proc = run_py(self.repo, "scripts/groom_close_draft.py", "--draft-key", key,
                      "--archive", "--apply")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("--reason", proc.stderr)
        self.assertTrue((self.inbox / f"{key}.case.yaml").exists())

    def test_mixed_done_and_active_keys_continue(self):
        key = self.make_draft("draft-a")
        self.assess(key, "new_pattern")
        self.write_new_knowledge()
        (self.inbox / ".done" / "draft-b").mkdir(parents=True)
        proc = self.close("--draft-key", "draft-b", "--draft-key", key, "--apply")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("draft-b: 已出队", proc.stdout)
        self.assertFalse((self.inbox / f"{key}.case.yaml").exists())

    def test_json_on_empty_inbox(self):
        self.inbox.mkdir(parents=True, exist_ok=True)
        proc = self.close("--all", "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["results"], [])


if __name__ == "__main__":
    unittest.main()
