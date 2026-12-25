"""评估复用：绑定与知识仍有效就不重跑，在途 PR 不重复评估。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tests.groom_fixtures import (  # noqa: E402
    commit_all, init_repo, make_index, run_py, snapshot_meta, write_case, write_draft, write_json,
)
from groom_common import assessment_path, canonical_content_sha, case_fingerprint  # noqa: E402
import pr_status  # noqa: E402


class SkipOpenPrTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groom-skip-pr-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = init_repo(self.base / "repo")
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-A.yaml",
                   cid="CASE-A", title="HCCL timeout", symptoms=("HCCL timeout",),
                   root_cause="link failure", fix="restore link", tags=("hccl",))
        make_index(self.repo)
        self.meta_doc = snapshot_meta(self.repo)
        self.meta = write_json(self.base / "meta.json", self.meta_doc)
        self.inbox = self.repo / "postmortems" / "inbox"
        self.key = "draft-a"
        draft = write_draft(self.repo, key=self.key, cid="DRAFT-A", title="HCCL timeout",
                            symptoms=("HCCL timeout",), root_cause="link failure",
                            fix="restore link", tags=("hccl",))
        self.draft = draft
        case = yaml.safe_load(draft.read_text(encoding="utf-8"))["cases"][0]
        self.sha = canonical_content_sha(case)
        self.draft_sha = case_fingerprint(case)
        self.write_sidecar()
        self.write_ledger("open")

    def write_sidecar(self, sha=None, legacy_valid=True):
        doc = {
            "schema": "groom-assessment/v1", "draft": self.key,
            "draft_case_id": "DRAFT-A", "draft_category": "interrupt",
            "draft_sha256": self.draft_sha,
            "assessment_id": "a" * 64,
            "content_binding": {"sha256": sha or self.sha},
            "assessment": {"proposed_novelty": "new_pattern", "candidate_case": None,
                           "confidence": "high", "review_required": False,
                           "disposition": "ready"},
            "review_state": "ready",
            "promotion_gate": {"allowed": True, "blocked_reason": None},
            "provenance": {"compared_against_commit": self.meta_doc["commit"],
                           "snapshot_authoritative": True, "binding_ok": True},
            "human_decision": {"decision": "new_pattern", "assessment_id": "a" * 64,
                               "content_sha256": sha or self.sha},
            "human_decision_valid": legacy_valid,
        }
        path = assessment_path(self.inbox, self.key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def write_ledger(self, state):
        ledger = pr_status.empty_ledger()
        ledger["prs"][self.key] = {
            "platform": "github", "repo": "owner/repo", "number": 7,
            "url": "https://github.com/owner/repo/pull/7", "state": state,
            "source": "ledger", "created_at": "2026-11-04T10:00:00+08:00",
        }
        pr_status.save_ledger(self.repo, ledger)

    def candidates(self, *args, meta=None):
        out = self.base / "work-orders.json"
        p = run_py(self.repo, "scripts/groom_candidates.py", "--snapshot", str(meta or self.meta),
                   "--all", "--out", str(out), *args)
        return p, out

    def skipped(self, p, out):
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(doc["orders"], [])
        self.assertEqual(len(doc["skipped"]), 1)
        return doc["skipped"][0]

    def test_open_pr_with_valid_assessment_is_skipped(self):
        p, out = self.candidates("--skip-open-pr")
        item = self.skipped(p, out)
        self.assertEqual(item["group"], "in_flight")

    def test_unknown_pr_is_also_in_flight(self):
        self.write_ledger("unknown")
        p, out = self.candidates()
        item = self.skipped(p, out)
        self.assertEqual(item["group"], "in_flight")

    def test_fresh_assessment_is_reused_without_pr(self):
        pr_status.save_ledger(self.repo, pr_status.empty_ledger())
        p, out = self.candidates()
        item = self.skipped(p, out)
        self.assertEqual(item["group"], "ready")

    def test_closed_pr_reuses_fresh_assessment(self):
        self.write_ledger("closed")
        p, out = self.candidates()
        item = self.skipped(p, out)
        self.assertEqual(item["group"], "deferred")
        self.assertIn("复用评估", item["reason"])
        self.assertIn("重新关联", item["reason"])

    def test_old_human_authorization_does_not_gate_reuse(self):
        self.write_sidecar(legacy_valid=False)
        p, out = self.candidates()
        item = self.skipped(p, out)
        self.assertEqual(item["group"], "in_flight")

    def test_in_flight_and_merged_drafts_ignore_unrelated_main_progress(self):
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-B.yaml",
                   cid="CASE-B", title="another PR")
        commit_all(self.repo, "merge another PR")
        meta = write_json(self.base / "meta-advanced.json", snapshot_meta(self.repo))
        for state in ("open", "unknown", "merged"):
            with self.subTest(state=state):
                self.write_ledger(state)
                result = self.skipped(*self.candidates(meta=meta))
                self.assertEqual(result["group"], "in_flight")

    def test_knowledge_progress_generates_new_work_order(self):
        pr_status.save_ledger(self.repo, pr_status.empty_ledger())
        write_case(self.repo, "knowledge/inference/vllm-ascend/interrupt/CASE-B.yaml",
                   cid="CASE-B", title="new knowledge")
        commit_all(self.repo, "advance knowledge")
        meta = write_json(self.base / "meta-advanced.json", snapshot_meta(self.repo))
        p, out = self.candidates(meta=meta)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(len(doc["orders"]), 1)
        self.assertEqual(doc["skipped"], [])

    def test_draft_changed_is_not_reused_after_pr_closed(self):
        self.write_ledger("closed")
        text = self.draft.read_text(encoding="utf-8").replace("restore link", "restore link with retry")
        self.draft.write_text(text, encoding="utf-8")
        p, out = self.candidates()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(len(doc["orders"]), 1)

    def test_open_pr_with_stale_assessment_is_not_regenerated(self):
        text = self.draft.read_text(encoding="utf-8").replace("restore link", "different fix")
        self.draft.write_text(text, encoding="utf-8")
        p, out = self.candidates()
        item = self.skipped(p, out)
        self.assertEqual(item["group"], "stale")

    def test_multi_or_empty_case_draft_is_deferred(self):
        original = self.draft.read_text(encoding="utf-8")
        for count in (0, 2):
            with self.subTest(count=count):
                pr_status.save_ledger(self.repo, pr_status.empty_ledger())
                doc = yaml.safe_load(original)
                if count == 0:
                    doc["cases"] = []
                else:
                    doc["cases"] = [doc["cases"][0], dict(doc["cases"][0], id="DRAFT-B")]
                self.draft.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
                                      encoding="utf-8")
                p, out = self.candidates()
                item = self.skipped(p, out)
                self.assertEqual(item["group"], "deferred")
                self.assertIn("恰好 1 条", item["reason"])

    def test_broken_ledger_fails_closed(self):
        path = pr_status.ledger_path(self.repo)
        path.write_text("{broken", encoding="utf-8")
        p, _out = self.candidates()
        self.assertEqual(p.returncode, 2)
        self.assertIn("不生成工作单", p.stderr)


if __name__ == "__main__":
    unittest.main()
