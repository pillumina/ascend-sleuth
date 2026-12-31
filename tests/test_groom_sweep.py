"""每日 sweep：从记录挑已合入项，取证后调统一收尾入口。

护四件事：
1. 记录带 body 与合入提交时，sweep 能把草稿收尾并出队；
2. 缺证据时只报缺失，不动草稿与 trace；
3. 没有已合入项时输出「无事可做」，退出 0；
4. dry-run 不写任何文件。
"""

import argparse
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from tests.groom_fixtures import (  # noqa: E402
    causal_review, commit_all, git, init_repo, run_py, write_case, write_draft,
)
from groom_common import assessment_path, canonical_content_sha, case_fingerprint  # noqa: E402
import groom_sweep  # noqa: E402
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
  inbox_path: "postmortems/inbox/draft-a.case.yaml"
trace:
  - {{step: 1, role: user, content: "贴了栈"}}
"""

CASE_REL = "knowledge/inference/vllm-ascend/interrupt/DRAFT-A.yaml"
KEY = "draft-a"
AID = "a" * 64


class PRIdentityTest(unittest.TestCase):
    def test_platform_identity_mismatch_ignores_query_number(self):
        entry = {"repo": "owner/repo", "number": 8,
                 "url": "https://github.com/owner/repo/pull/7?redirect=/pulls/8"}

        class GitHub:
            hosts = ["github.com"]

            def fetch(self, _entry):
                return {"ok": True, "state": "merged", "merge_commit": "b" * 40}

        adapters = [{"id": "github", "hosts": ["github.com"], "module": GitHub()}]
        with mock.patch.object(pr_status, "load_adapters", return_value=adapters):
            fetched, why = groom_sweep._adapter_fetch(entry)
        self.assertIsNone(fetched)
        self.assertIn("不一致", why)

    def test_adapter_fetch_rejects_number_mismatch(self):
        entry = {"repo": "owner/repo", "number": 8,
                 "url": "https://github.com/owner/repo/pull/7"}
        fetched, why = groom_sweep._adapter_fetch(entry)
        self.assertIsNone(fetched)
        self.assertIn("不一致", why)

    def test_adapter_fetch_rejects_evidence_other_number(self):
        entry = {"repo": "owner/repo", "number": 7,
                 "url": "https://gitlab.com/owner/repo/-/merge_requests/7"}

        class GitLab:
            hosts = ["gitlab.com"]

            def fetch(self, _entry):
                return {"ok": True, "state": "merged", "merge_commit": "b" * 40,
                        "url": "https://gitlab.com/owner/repo/-/merge_requests/8"}

        adapters = [{"id": "gitlab", "hosts": ["gitlab.com"], "module": GitLab()}]
        with mock.patch.object(pr_status, "load_adapters", return_value=adapters):
            fetched, why = groom_sweep._adapter_fetch(entry)
        self.assertIsNone(fetched)
        self.assertIn("不属于同一 PR", why)

    def test_adapter_fetch_uses_parsed_host(self):
        entry = {"platform": "gitlab", "repo": "owner/repo", "number": 7,
                 "url": "https://gitlab.com/owner/repo/-/merge_requests/7?redirect=github.com"}

        class GitLab:
            hosts = ["gitlab.com"]

            def fetch(self, _entry):
                return {"ok": True, "state": "merged", "merge_commit": "b" * 40}

        class GitHub:
            hosts = ["github.com"]

            def fetch(self, _entry):
                return {"ok": True, "state": "merged", "merge_commit": "a" * 40}

        adapters = [{"id": "github", "hosts": ["github.com"], "module": GitHub()},
                    {"id": "gitlab", "hosts": ["gitlab.com"], "module": GitLab()}]
        with mock.patch.object(pr_status, "load_adapters", return_value=adapters):
            fetched, why = groom_sweep._adapter_fetch(entry)
        self.assertIsNone(why)
        self.assertEqual(fetched["merge_commit"], "b" * 40)

    def test_adapter_fetch_rejects_other_pr_evidence(self):
        entry = {"repo": "owner/repo", "number": 7,
                 "url": "https://gitlab.com/owner/repo/-/merge_requests/7"}

        class GitLab:
            hosts = ["gitlab.com"]

            def fetch(self, _entry):
                return {"ok": True, "state": "merged", "merge_commit": "b" * 40,
                        "url": "https://github.com/other/repo/pull/7"}

        adapters = [{"id": "gitlab", "hosts": ["gitlab.com"], "module": GitLab()}]
        with mock.patch.object(pr_status, "load_adapters", return_value=adapters):
            fetched, why = groom_sweep._adapter_fetch(entry)
        self.assertIsNone(fetched)
        self.assertIn("不属于同一 PR", why)

    def test_pr_ident_ignores_platform_alias(self):
        first = {"platform": "gitlab", "repo": "owner/repo", "number": 7,
                 "url": "https://gitlab.com/owner/repo/-/merge_requests/7"}
        second = dict(first, platform="glab")
        self.assertEqual(groom_sweep._pr_ident(first), groom_sweep._pr_ident(second))


class SweepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="groom-sweep-base-")
        cls.addClassCleanup(tmp.cleanup)
        cls.template = init_repo(Path(tmp.name) / "repo")
        git(cls.template, "remote", "add", "origin", "https://github.com/owner/repo.git")
        case_path = write_case(cls.template, CASE_REL, cid="DRAFT-A", title="HCCL timeout",
                               symptoms=("HCCL timeout",), root_cause="link failure",
                               fix="restore link", tags=("hccl",))
        cls.case_sha = canonical_content_sha(
            yaml.safe_load(case_path.read_text(encoding="utf-8"))["cases"][0])
        cls.merge = commit_all(cls.template, "case")
        # 把数百个松散的 Git 对象打包，减少每次复制和清理的文件数。
        git(cls.template, "repack", "-adq")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="groom-sweep-")
        self.addCleanup(tmp.cleanup)
        # 每例复制整个仓库（含 .git），分支、索引、远端和工作区互相独立。
        self.repo = Path(tmp.name) / "repo"
        shutil.copytree(self.template, self.repo)
        self.inbox = self.repo / "postmortems" / "inbox"
        self.sid = "2026-11-01-sweep"
        (self.repo / "traces").mkdir(parents=True, exist_ok=True)
        (self.repo / "traces" / f"{self.sid}.yaml").write_text(
            TRACE_TMPL.format(sid=self.sid), encoding="utf-8")
        draft = write_draft(self.repo, key=KEY, cid="DRAFT-A", title="HCCL timeout",
                            symptoms=("HCCL timeout",), root_cause="link failure",
                            fix="restore link", tags=("hccl",))
        draft.write_text(f"# 来源: traces/{self.sid}.yaml\n" + draft.read_text(encoding="utf-8"),
                         encoding="utf-8")
        self.write_sidecar()

    def write_sidecar(self):
        doc = {
            "assessment_id": AID,
            "content_binding": {"sha256": self.case_sha},
            "draft_category": "interrupt",
            "assessment": {"proposed_novelty": "new_pattern"},
            "human_decision": {"decision": "new_pattern", "assessment_id": AID,
                               "content_sha256": self.case_sha, "by": "owner",
                               "decided_at": "2026-11-01T10:00:00+08:00",
                               "candidate_case": ""},
            "human_decision_valid": True,
            "draft_case_id": "DRAFT-A",
            "provenance": {"compared_against_commit": self.merge},
        }
        path = assessment_path(self.inbox, KEY)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def marker_body(self):
        return (
            "<!-- groom-assessment\n"
            "schema: groom-pr/v2\n"
            f"draft: {KEY}\n"
            "case_id: DRAFT-A\n"
            "submitted_case_id: DRAFT-A\n"
            "category: interrupt\n"
            f"assessed_commit: {self.merge}\n"
            f"assessment_id: {AID}\n"
            f"assessed_content_sha256: {self.case_sha}\n"
            "proposed_novelty: new_pattern\n"
            "candidate_case: \n"
            "human_decision: new_pattern\n"
            f"human_decision_assessment_id: {AID}\n"
            f"human_decision_content_sha256: {self.case_sha}\n"
            "review_required: false\n"
            "-->\n"
        )

    def write_ledger(self, **extra):
        ledger = pr_status.empty_ledger()
        entry = {"platform": "github", "repo": "owner/repo", "number": 7,
                 "url": "https://github.com/owner/repo/pull/7", "state": "merged",
                 "source": "platform", "checked_at": "2026-11-02T00:00:00+08:00",
                 "body": self.marker_body(), "merge_commit": self.merge}
        entry.update(extra)
        ledger["prs"][KEY] = entry
        pr_status.save_ledger(self.repo, ledger)

    def sweep(self, *args):
        return run_py(self.repo, "scripts/groom_sweep.py", "--repo", str(self.repo),
                      "--no-check", "--no-cleanup", *args)

    def commit_with_remote(self, message):
        git(self.repo, "commit", "--allow-empty", "-m", message)
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def trace_state(self):
        doc = yaml.safe_load((self.repo / "traces" / f"{self.sid}.yaml").read_text(encoding="utf-8"))
        return doc["sedimented"]["state"]

    def test_first_registration_does_not_overwrite_a_concurrent_writer(self):
        import _pr_status as pr
        from groom_recheck import save_pr
        original = pr.save_ledger

        def overlap(root, data, expect_sha=None):
            newcomer = pr.empty_ledger()
            newcomer["prs"]["other"] = {"state": "open", "url": "https://github.com/owner/repo/pull/8"}
            original(root, newcomer)
            return original(root, data, expect_sha=expect_sha)

        with mock.patch.object(pr, "save_ledger", side_effect=overlap), self.assertRaises(pr.CasConflict):
            save_pr(self.repo, "https://github.com/owner/repo/pull/7", self.merge,
                    [{"draft": KEY, "submitted_case_id": "DRAFT-A"}], "delta")
        self.assertEqual(list(pr.load_ledger(self.repo)["prs"]), ["other"])

    def test_submission_refuses_unrelated_case_deletion(self):
        from groom_recheck import submission_delta
        (self.repo / CASE_REL).unlink()
        head = commit_all(self.repo)
        with self.assertRaisesRegex(ValueError, "不能删除"):
            submission_delta(self.repo, self.merge, head, [{"draft": KEY, "human_decision": "covered"}])

    def register_local_pr(self, *, with_sources=False):
        path = assessment_path(self.inbox, KEY)
        draft = self.inbox / (KEY + ".case.yaml")
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        if with_sources:
            data = yaml.safe_load(draft.read_bytes())
            data["cases"][0]["source_session"] = self.sid
            draft.write_text(yaml.safe_dump(data), encoding="utf-8")
            source = self.inbox / f"{KEY}.sources.yaml"
            source.write_text("evidence_map:\n  port: {origin: test, claim: down, quote: link down}\n",
                              encoding="utf-8")
            trace = self.repo / "traces" / f"{self.sid}.yaml"
            data = yaml.safe_load(trace.read_bytes())
            data["trace"][0]["evidence"] = {"inline": "user observed link down"}
            trace.write_text(yaml.safe_dump(data), encoding="utf-8")
        doc["draft"] = KEY
        doc["draft_sha256"] = case_fingerprint(yaml.safe_load(draft.read_bytes())["cases"][0])
        case = yaml.safe_load(draft.read_bytes())["cases"][0]
        doc["assessment"] = {"proposed_novelty": "new_pattern",
                             "causal_review": causal_review({"draft": case}),
                             "causal_issues": [], "quote_issues": [], "source_hashes": {}}
        if with_sources:
            from groom_causality import source_hashes, source_texts
            doc["assessment"]["causal_review"] = causal_review({"draft": case}, "map:port", "link down")
            hashes = source_hashes(source_texts(draft, case))
            self.assertEqual(set(hashes), {"trace:1", f"{KEY}.sources.yaml"})
            doc["assessment"]["source_hashes"] = hashes
        doc["provenance"]["compared_against_commit"] = git(self.repo, "rev-parse", "HEAD^").stdout.strip()
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        url = "https://github.com/owner/repo/pull/7"
        cmd = ["scripts/groom_recheck.py", "--draft-key", KEY, "--base", "HEAD^", "--head", self.merge]
        p = run_py(self.repo, *cmd, "--pr-url", url)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        ledger = pr_status.load_ledger(self.repo)
        entry = ledger["prs"][KEY]
        self.assertEqual(entry["groom"]["head"], self.merge)
        self.assertNotIn("body", entry)
        return path, draft, ledger

    def test_review_push_refreshes_existing_pr_only(self):
        _, draft, ledger = self.register_local_pr()
        old = ledger["prs"][KEY]
        base = git(self.repo, "rev-parse", "HEAD^").stdout.strip()
        case = self.repo / CASE_REL
        case.write_bytes(case.read_bytes() + b"\n# reviewed\n")
        head = commit_all(self.repo)
        cmd = ["scripts/groom_recheck.py", "--base", base, "--head", head, "--refresh-pr"]
        p = run_py(self.repo, *cmd, old["url"] + "0")
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(pr_status.load_ledger(self.repo), ledger)
        p = run_py(self.repo, *cmd, old["url"], "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["head"], head)
        current = pr_status.load_ledger(self.repo)
        self.assertNotEqual(current["prs"][KEY]["submission_id"], old["submission_id"])
        self.assertEqual(current["prs"][KEY]["groom"]["head"], head)
        self.assertTrue(draft.exists())
        case.write_bytes(case.read_bytes().replace(b"restore link", b"unrelated fix"))
        commit_all(self.repo)
        p = run_py(self.repo, "scripts/groom_recheck.py", "--base", base, "--refresh-pr", old["url"])
        self.assertNotEqual(p.returncode, 0)
        for step in ("仅对以下草稿", KEY, "groom_record.py", "用户重新批准", "groom_decide.py",
                     "--pr-url", f"--draft-key {KEY}=DRAFT-A"):
            self.assertIn(step, p.stderr)
        self.assertEqual(pr_status.load_ledger(self.repo), current)

    def test_reapproval_cannot_leave_another_draft_on_the_old_head(self):
        from groom_recheck import save_pr
        _, _, ledger = self.register_local_pr()
        entry = ledger["prs"][KEY]
        ledger["prs"]["second"] = dict(entry)
        pr_status.save_ledger(self.repo, ledger)
        with self.assertRaisesRegex(ValueError, "缺少草稿：second"):
            save_pr(self.repo, entry["url"], "b" * 40,
                    [{"draft": KEY, "submitted_case_id": "DRAFT-A"}], "delta")
        self.assertEqual(pr_status.load_ledger(self.repo), ledger)

    def test_hidden_extra_cases_block_brief_registration_and_refresh(self):
        from groom_recheck import submission_delta
        path, draft, ledger = self.register_local_pr()
        doc = yaml.safe_load(path.read_bytes())
        doc["assessment"]["rationale"] = "链路故障"
        doc["promotion_gate"] = {"allowed": True}
        doc["provenance"].update(snapshot_authoritative=True, snapshot_fresh=True)
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        base = git(self.repo, "rev-parse", "HEAD^").stdout.strip()
        case = self.repo / CASE_REL
        first = case.read_text(encoding="utf-8")
        extra = first.replace("DRAFT-A", "EXTRA_index")
        entry = ledger["prs"][KEY]
        for separate in (False, True):
            with self.subTest(separate=separate):
                if separate:
                    case.write_text(first, encoding="utf-8")
                    case.with_name("EXTRA_index.yaml").write_text(extra, encoding="utf-8")
                else:
                    case.write_text(first + extra.split("cases:", 1)[1], encoding="utf-8")
                head = commit_all(self.repo)
                for script, flags in (
                    ("groom_brief", ["--draft-key", KEY]),
                    ("groom_recheck", ["--draft-key", KEY, "--pr-url", entry["url"]]),
                    ("groom_recheck", ["--refresh-pr", entry["url"]]),
                ):
                    p = run_py(self.repo, f"scripts/{script}.py", "--base", base, "--head", head, *flags)
                    self.assertNotEqual(p.returncode, 0)
                    self.assertIn("EXTRA_index", p.stderr + p.stdout)
                self.assertNotEqual(submission_delta(self.repo, base, head, [{"draft": KEY,
                                    "human_decision": "new_pattern"}]), entry["groom"]["delta"])
                self.assertEqual(pr_status.load_ledger(self.repo), ledger)
                self.assertTrue(draft.exists())

    def test_old_ambiguous_assessment_cannot_authorize_new_registration(self):
        from groom_recheck import local_records
        path, _, _ = self.register_local_pr()
        doc = yaml.safe_load(path.read_bytes())
        for proposal in ("ambiguous", None):
            doc["assessment"]["proposed_novelty"] = proposal
            path.write_text(yaml.safe_dump(doc), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "缺少具体推荐"):
                local_records(self.repo, [KEY])

    def test_sweep_recovers_missed_review_push_only_for_confirmed_merge(self):
        _, draft, ledger = self.register_local_pr()
        old = ledger["prs"][KEY]
        old["state"] = "merged"
        pr_status.save_ledger(self.repo, ledger)
        case = self.repo / CASE_REL
        case.write_bytes(case.read_bytes() + b"\n# review update\n")
        git(self.repo, "add", "knowledge")
        git(self.repo, "commit", "--amend", "--no-edit")
        updated = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "update-ref", "refs/remotes/origin/main", updated)
        args = argparse.Namespace(repo=str(self.repo), apply=False, fetch=True, no_check=False,
                                  no_cleanup=False, source="test", json=True)
        evidence = dict(ok=True, url=old["url"], state="merged", head=updated, merge_commit=updated)
        actual_run = groom_sweep._run

        def offline(cmd, *a, **kw):
            if cmd[:2] == ["git", "fetch"]:
                return mock.Mock(returncode=0)
            return actual_run(cmd, *a, **kw)

        def sweep():
            with mock.patch.object(groom_sweep, "_check_all", return_value={"ok": True}), \
                    mock.patch.object(groom_sweep, "_run", side_effect=offline), \
                    mock.patch.object(groom_sweep, "_adapter_fetch", return_value=(evidence, None)):
                return groom_sweep.run(args)["results"][0]

        self.assertEqual(sweep()["status"], "identity-mismatch")
        args.apply = True
        args.submission_id = [old["submission_id"]]
        self.assertEqual(sweep()["status"], "identity-mismatch")
        args.submission_id = []
        evidence["state"] = "closed"
        self.assertEqual(sweep()["status"], "missing-evidence")
        evidence["state"] = "merged"
        original = draft.read_bytes()
        draft.write_bytes(original + b"\n# new evidence\n")
        self.assertIn("补登记失败", sweep()["reason"])
        draft.write_bytes(original)
        evidence["head"] = self.merge
        evidence["merge_commit"] = updated
        # 平台未确认新提交时，旧登记不能通过实际改动核对。
        self.assertEqual(sweep()["status"], "failed")
        self.assertEqual(pr_status.load_ledger(self.repo)["prs"][KEY], old)
        self.assertTrue(draft.exists())
        evidence["head"] = updated
        # 同一份最新提交，实际合入时又改了正文，不能更新登记。
        case.write_bytes(case.read_bytes() + b"\n# changed on merge\n")
        git(self.repo, "add", "knowledge")
        git(self.repo, "commit", "--amend", "--no-edit")
        changed = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "update-ref", "refs/remotes/origin/main", changed)
        evidence["merge_commit"] = changed
        self.assertIn("实际合入", sweep()["reason"])
        self.assertEqual(pr_status.load_ledger(self.repo)["prs"][KEY], old)
        git(self.repo, "update-ref", "refs/remotes/origin/main", updated)
        evidence["merge_commit"] = updated
        result = sweep()
        self.assertEqual(result["status"], "closed", result)
        self.assertNotEqual(result["submission_id"], old["submission_id"])
        entry = pr_status.load_ledger(self.repo)["prs"][KEY]
        self.assertEqual(entry["groom"]["head"], updated)
        self.assertEqual(entry["state"], "merged")
        self.assertFalse(draft.exists())

    def test_pre_causal_registration_only_authorizes_closing_the_same_merged_pr(self):
        from groom_recheck import local_records, submission_id
        path, draft, ledger = self.register_local_pr()
        entry = ledger["prs"][KEY]
        record, = local_records(self.repo, [KEY])
        record.pop("causal_schema")
        record.pop("causal_review")
        old_id = submission_id(entry["url"], self.merge, record)
        doc = yaml.safe_load(path.read_bytes())
        doc["assessment"] = {"proposed_novelty": "new_pattern"}
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "没有有效的提交批准"):
            local_records(self.repo, [KEY])
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.merge)
        args = ["scripts/groom_close_after_merge.py", "--merge", self.merge, "--pr-head", self.merge,
                "--pr-url", entry["url"], "--draft-key", KEY, "--apply", "--json"]
        entry["state"] = "merged"
        pr_status.save_ledger(self.repo, ledger)
        self.assertNotEqual(run_py(self.repo, *args).returncode, 0)
        self.assertTrue(draft.exists())
        entry["submission_id"] = old_id
        pr_status.save_ledger(self.repo, ledger)
        closed = run_py(self.repo, *args)
        self.assertEqual(closed.returncode, 0, closed.stdout + closed.stderr)
        self.assertFalse(draft.exists())

    def test_close_rechecks_isolated_files_and_recovers_from_log_failure(self):
        import groom_close_after_merge as close
        import contextlib
        import io

        path, draft, ledger = self.register_local_pr(with_sources=True)
        entry = ledger["prs"][KEY]
        entry["state"] = "merged"
        pr_status.save_ledger(self.repo, ledger)
        git(self.repo, "update-ref", "refs/remotes/origin/main", self.merge)
        args = ["--repo", str(self.repo), "--merge", self.merge, "--pr-head", self.merge,
                "--pr-url", entry["url"], "--draft-key", KEY, "--apply", "--json"]

        def run_close():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = close.main(args)
            return status, json.loads(out.getvalue())

        original = draft.read_bytes()
        changed = original.replace(b"restore link", b"restart system")
        plan_marker = close.plan_marker

        def change_after_plan(*args):
            plan = plan_marker(*args)
            draft.write_bytes(changed)
            return plan

        with mock.patch.object(close, "plan_marker", side_effect=change_after_plan):
            status, result = run_close()
        self.assertEqual(status, 2, result)
        self.assertEqual(draft.read_bytes(), changed)
        self.assertTrue(path.exists())
        self.assertEqual(self.trace_state(), "submitted")
        self.assertFalse((self.inbox / ".done" / KEY).exists())

        draft.write_bytes(original)
        with mock.patch.object(close, "append_log", side_effect=RuntimeError("log locked")):
            status, result = run_close()
        self.assertEqual(status, 2, result)
        self.assertIn("log locked", result["results"][0]["reason"])
        source = self.inbox / f"{KEY}.sources.yaml"
        self.assertTrue(source.is_file())
        self.assertEqual(draft.read_bytes(), original)
        self.assertTrue(path.exists())
        status, result = run_close()
        self.assertEqual(status, 0, result)
        self.assertFalse(path.exists())
        self.assertFalse(draft.exists())
        self.assertFalse(source.exists())
        self.assertTrue((self.inbox / ".done" / KEY / source.name).is_file())
        self.assertEqual(self.trace_state(), "knowledge")
        self.assertEqual(len((self.inbox / ".groom" / "close-log.jsonl").read_bytes().splitlines()), 1)

    def test_local_pr_checks_version_and_merged_delta_without_body(self):
        path, draft, ledger = self.register_local_pr()
        entry = ledger["prs"][KEY]
        entry["state"] = "merged"
        pr_status.save_ledger(self.repo, ledger)
        args = argparse.Namespace(repo=str(self.repo), apply=True, fetch=False, no_check=True,
                                  no_cleanup=False, source="test", json=True)

        def sweep(head, merge):
            evidence = dict(ok=True, state="merged", head=head, merge_commit=merge, body="普通 PR 正文")
            with mock.patch.object(groom_sweep, "_adapter_fetch", return_value=(evidence, None)):
                return groom_sweep.run(args)["results"][0]

        mismatch = sweep("a" * 40, self.merge)
        self.assertEqual(mismatch["status"], "identity-mismatch")
        self.assertEqual(mismatch["submission_id"], entry["submission_id"])
        self.assertIn("最新提交", mismatch["reason"])
        self.commit_with_remote("unrelated merge")
        other = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(sweep(self.merge, other)["status"], "failed")
        original = draft.read_bytes()
        draft.write_bytes(original + b"\n# new evidence\n")
        self.assertEqual(sweep(self.merge, self.merge)["status"], "failed")
        self.assertTrue(path.exists())
        self.assertEqual(self.trace_state(), "submitted")
        draft.write_bytes(original)
        args.apply = False
        preview = sweep(self.merge, self.merge)
        self.assertEqual(preview["status"], "ready", preview)
        self.assertEqual(preview["submission_id"], entry["submission_id"])
        args.apply = True
        args.submission_id = ["f" * 64]
        self.assertEqual(groom_sweep.run(args)["results"], [])
        self.assertTrue(draft.exists())
        args.submission_id = [preview["submission_id"]]
        args.no_cleanup = True
        result = sweep(self.merge, self.merge)
        self.assertEqual(result["status"], "closed", result)
        self.assertTrue(path.exists())
        # 收尾后另一份评估仍占用快照。清理要能续跑，但不得再次预览或出队。
        base = git(self.repo, "rev-parse", self.merge + "^").stdout.strip()
        other_path = assessment_path(self.inbox, "other")
        other_path.write_text(yaml.safe_dump({"provenance": {"compared_against_commit": base}}),
                              encoding="utf-8")
        snapshot = self.inbox / ".groom" / "snapshots" / ("main-" + base[:12])
        snapshot.mkdir(parents=True)
        args.no_cleanup = False
        result = sweep(self.merge, self.merge)
        self.assertEqual(result["status"], "closed", result)
        self.assertEqual(self.trace_state(), "knowledge")
        self.assertFalse(draft.exists())
        self.assertFalse(path.exists())
        log = self.inbox / ".groom" / "cleanup-log.jsonl"
        before = log.read_bytes()
        self.assertFalse(json.loads(before)["complete"])
        for args.apply in (False, True):
            result = sweep(self.merge, self.merge)
            self.assertEqual(result["status"], "already-done", result)
            self.assertEqual(log.read_bytes(), before)
            self.assertTrue(snapshot.exists())
        other_path.unlink()
        result = sweep(self.merge, self.merge)
        self.assertEqual(result["status"], "already-done", result)
        self.assertFalse(snapshot.exists())
        self.assertTrue(json.loads(log.read_bytes().splitlines()[-1])["complete"])
        self.assertEqual(len((log.parent / "close-log.jsonl").read_bytes().splitlines()), 1)

    def test_delta_rejects_extra_case_and_comment_only_variant(self):
        from groom_recheck import submission_delta
        def delta(commit):
            return submission_delta(self.repo, commit + "^1", commit, [])
        case = self.repo / CASE_REL
        case.write_bytes(case.read_bytes().replace(b"restore link", b"restore network"))
        update = commit_all(self.repo, "variant")
        case.write_bytes(case.read_bytes() + b"\n# comment\n")
        comment = commit_all(self.repo, "only a comment after the same fix")
        self.assertNotEqual(delta(update), delta(comment))
        (case.parent / "EXTRA.yaml").write_bytes(case.read_bytes())
        git(self.repo, "add", "knowledge")
        git(self.repo, "commit", "--amend", "--no-edit")
        self.assertNotEqual(delta(comment), delta("HEAD"))

    def test_covered_requires_matching_quarterly_postmortem(self):
        from groom_recheck import local_records, submission_delta
        path = assessment_path(self.inbox, KEY)
        doc = yaml.safe_load(path.read_bytes())
        draft = yaml.safe_load((self.inbox / (KEY + ".case.yaml")).read_bytes())
        doc.update(draft=KEY, draft_sha256=case_fingerprint(draft["cases"][0]))
        doc["human_decision"].update(decision="covered", candidate_case="DRAFT-A")
        path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        records = local_records(self.repo, [KEY])
        with self.assertRaisesRegex(ValueError, "季度复盘"):
            submission_delta(self.repo, "HEAD^", "HEAD", records)
        pm = self.repo / "postmortems" / "2026-Q4" / (KEY + ".md")
        pm.parent.mkdir(exist_ok=True)
        pm.write_text("source of incident", encoding="utf-8")
        commit_all(self.repo, "archive report")
        self.assertTrue(submission_delta(self.repo, "HEAD^", "HEAD", records))

    def test_sweep_closes_merged_item(self):
        self.write_ledger()
        p = self.sweep("--apply")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.trace_state(), "knowledge")
        self.assertFalse((self.inbox / f"{KEY}.case.yaml").exists())

    def test_sweep_reports_missing_evidence(self):
        self.write_ledger(body="", merge_commit="")
        p = self.sweep("--apply", "--allow-git-only")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("missing-evidence", p.stdout)
        self.assertEqual(self.trace_state(), "submitted")
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_sweep_no_merged_is_noop(self):
        pr_status.save_ledger(self.repo, pr_status.empty_ledger())
        p = self.sweep("--apply")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("无事可做", p.stdout)
        self.assertEqual(self.trace_state(), "submitted")

    def test_dry_run_writes_nothing(self):
        self.write_ledger()
        p = self.sweep()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("ready", p.stdout)
        self.assertEqual(self.trace_state(), "submitted")
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_json_output(self):
        self.write_ledger()
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["merged"], 1)
        self.assertEqual(payload["results"][0]["status"], "closed")


    def test_already_cleaned_pr_is_skipped(self):
        self.write_ledger()
        log = self.inbox / ".groom" / "cleanup-log.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps({"ok": True, "head": self.merge}) + "\n", encoding="utf-8")
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertEqual(payload["results"][0]["status"], "already-done")
        self.assertEqual(self.trace_state(), "submitted")

    def test_fatal_ledger_error_stops(self):
        self.write_ledger()
        args = argparse.Namespace(repo=str(self.repo), apply=True, fetch=False,
                                  no_check=False, no_cleanup=True, source="test", json=True)
        with mock.patch.object(groom_sweep, "_check_all",
                               return_value={"ok": False, "code": "E_LEDGER",
                                             "message": "锁冲突", "checked": []}):
            payload = groom_sweep.run(args)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["results"], [])
        self.assertEqual(payload["error"]["code"], "E_LEDGER")

    def test_same_pr_multiple_drafts_runs_once(self):
        self.write_ledger()
        ledger = pr_status.load_ledger(self.repo)
        ledger["prs"]["draft-b"] = dict(ledger["prs"][KEY])
        pr_status.save_ledger(self.repo, ledger)
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertEqual(payload["merged"], 1)
        self.assertEqual(len(payload["results"]), 1)
        self.assertEqual(set(payload["results"][0]["drafts"]), {KEY, "draft-b"})

    def test_cleanup_with_kept_items_is_not_done(self):
        self.write_ledger()
        log = self.inbox / ".groom" / "cleanup-log.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps({"ok": True, "head": self.merge,
                                   "deleted": {"kept": ["draft-a"]}}) + "\n", encoding="utf-8")
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertNotEqual(payload["results"][0]["status"], "already-done")

    def test_check_all_parses_structured_error(self):
        class Proc:
            returncode = 1
            stdout = json.dumps({"ok": False, "error": {"code": "E_INTERNAL",
                                                        "message": "boom"}})
            stderr = ""
        with mock.patch.object(groom_sweep, "_run", return_value=Proc()):
            check = groom_sweep._check_all(self.repo)
        self.assertFalse(check["ok"])
        self.assertEqual(check["code"], "E_INTERNAL")

    def test_check_all_maps_exit_code_without_json(self):
        class Proc:
            returncode = 2
            stdout = ""
            stderr = "usage"
        with mock.patch.object(groom_sweep, "_run", return_value=Proc()):
            check = groom_sweep._check_all(self.repo)
        self.assertFalse(check["ok"])
        self.assertEqual(check["code"], "E_ARGS")


    def test_sweep_uses_git_to_find_merge_commit(self):
        # squash 形态：显式开启后，才用 git 标题匹配取合入提交。
        self.commit_with_remote("HCCL timeout (#7)")
        self.write_ledger(body="", merge_commit="", base="main")
        p = self.sweep("--apply", "--json", "--allow-git-only")
        payload = json.loads(p.stdout)
        self.assertTrue(payload["ok"], p.stdout + p.stderr)
        self.assertEqual(payload["results"][0]["status"], "closed")
        self.assertEqual(self.trace_state(), "knowledge")

    def test_merged_without_sha_is_report_only(self):
        # 记录已 merged 但缺合入 SHA：默认不自动写，避免拿 fork 的同号提交误删。
        self.commit_with_remote("HCCL timeout (#7)")
        self.write_ledger(body="", merge_commit="", base="main")
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertEqual(payload["results"][0]["status"], "git-suspected")
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_closed_record_with_old_sha_is_skipped(self):
        self.commit_with_remote("HCCL timeout (#7)")
        self.write_ledger(state="closed", merge_commit=self.merge)
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertEqual(payload["results"], [])
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_git_merge_reports_missing_remote_ref(self):
        git(self.repo, "commit", "--allow-empty", "-m", "HCCL timeout (#7)")
        sha, why = groom_sweep._git_merge(
            self.repo, {"number": 7, "repo": "owner/repo", "base": "main"})
        self.assertEqual(sha, "")
        self.assertIn("远端引用缺失", why)

    def test_git_merge_requires_repo_remote_match(self):
        git(self.repo, "remote", "set-url", "origin", "https://github.com/other/repo.git")
        self.commit_with_remote("HCCL timeout (#7)")
        sha, why = groom_sweep._git_merge(self.repo, {"number": 7, "repo": "owner/repo"})
        self.assertEqual(sha, "")
        self.assertIn("不一致", why)


    def test_git_only_closes_open_record(self):
        # 显式开启后，git 能匹配合入提交的 open 记录才允许自动写。
        self.commit_with_remote("HCCL timeout (#7)")
        self.write_ledger(state="open", body="", merge_commit="", base="main")
        p = self.sweep("--apply", "--json", "--allow-git-only")
        payload = json.loads(p.stdout)
        self.assertTrue(payload["ok"], p.stdout + p.stderr)
        self.assertEqual(payload["results"][0]["status"], "closed")
        self.assertEqual(self.trace_state(), "knowledge")

    def test_git_only_is_report_only_by_default(self):
        # 没有平台状态确认时，git 只算疑似合入，默认不自动出队或删评估。
        self.commit_with_remote("HCCL timeout (#7)")
        self.write_ledger(state="open", body="", merge_commit="", base="main")
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertEqual(payload["results"][0]["status"], "git-suspected")
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())


    def test_git_merge_ignores_prefix_number(self):
        # 只提到 #70 的提交不能被当成 PR #7 的合入提交。
        git(self.repo, "commit", "--allow-empty", "-m", "other (#70)")
        sha, _ = groom_sweep._git_merge(self.repo, {"number": 7, "base": "main"})
        self.assertEqual(sha, "")


    def test_git_merge_ignores_body_mention(self):
        # 只在正文提到 (#7)，不能当成 PR #7 的合入证据。
        git(self.repo, "commit", "--allow-empty", "-m", "unrelated",
            "-m", "mentions (#7) in body")
        sha, _ = groom_sweep._git_merge(self.repo, {"number": 7, "base": "main"})
        self.assertEqual(sha, "")

    def test_git_merge_ignores_title_mention(self):
        # 标题中间提到 (#7)，不是 squash 的结尾编号，也不能当成合入证据。
        git(self.repo, "commit", "--allow-empty", "-m", "mention (#7) in title")
        sha, _ = groom_sweep._git_merge(self.repo, {"number": 7, "base": "main"})
        self.assertEqual(sha, "")

    def test_git_merge_ancestor_picks_merge_commit(self):
        git(self.repo, "checkout", "-b", "feature")
        git(self.repo, "commit", "--allow-empty", "-m", "feature work")
        feature = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        # 登记 head 之后又加了一个提交；合入点应是 merge commit，不是这个中间提交。
        git(self.repo, "commit", "--allow-empty", "-m", "more work")
        git(self.repo, "checkout", "main")
        git(self.repo, "merge", "--no-ff", "feature", "-m", "merge feature")
        merge = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "commit", "--allow-empty", "-m", "after merge")
        sha, _ = groom_sweep._git_merge(self.repo, {"head": feature, "base": "main"})
        self.assertEqual(sha, merge)


    def test_evidence_accepts_platform_merged_sha(self):
        entry = {"platform": "github", "repo": "owner/repo", "number": 7,
                 "url": "https://github.com/owner/repo/pull/7", "state": "merged"}
        fetched = {"ok": True, "state": "merged", "merge_commit": "a" * 40}
        with mock.patch.object(groom_sweep, "_adapter_fetch", return_value=(fetched, None)):
            _, merge, _, source = groom_sweep._evidence(self.repo, entry)
        self.assertEqual(source, "platform")
        self.assertEqual(merge, "a" * 40)

    def test_evidence_platform_open_stops(self):
        entry = {"state": "open", "repo": "owner/repo", "number": 7,
                 "url": "https://github.com/owner/repo/pull/7"}
        with mock.patch.object(groom_sweep, "_adapter_fetch",
                               return_value=({"ok": True, "state": "open"}, None)):
            _, merge, why, _ = groom_sweep._evidence(self.repo, entry)
        self.assertEqual(merge, "")
        self.assertIn("平台状态 open", why)

    def test_same_pr_open_blocks_default_write(self):
        self.write_ledger()
        ledger = pr_status.load_ledger(self.repo)
        ledger["prs"]["draft-b"] = dict(ledger["prs"][KEY], state="open", merge_commit="")
        pr_status.save_ledger(self.repo, ledger)
        args = argparse.Namespace(repo=str(self.repo), apply=True, fetch=False,
                                  no_check=False, no_cleanup=True, source="test",
                                  json=True)
        checked = [{"draft": "draft-b", "ok": True, "state": "open"}]
        with mock.patch.object(groom_sweep, "_check_all",
                               return_value={"ok": False, "code": "E_CHECK_PARTIAL",
                                             "message": "有 PR 状态没查到", "checked": checked}):
            payload = groom_sweep.run(args)
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())
        self.assertFalse(any(r.get("status") == "closed" for r in payload["results"]))

    def test_git_merge_uses_full_repo_path(self):
        git(self.repo, "remote", "set-url", "origin",
            "https://gitlab.com/group/subgroup/target-project.git")
        git(self.repo, "commit", "--allow-empty", "-m", "HCCL timeout (#7)")
        sha, why = groom_sweep._git_merge(self.repo, {
            "number": 7, "repo": "group/subgroup/other-project", "platform": "gitlab",
            "url": "https://gitlab.com/group/subgroup/other-project/-/merge_requests/7",
            "base": "main"})
        self.assertEqual(sha, "")
        self.assertIn("不一致", why)

    def test_group_key_uses_link_repo(self):
        self.write_ledger()
        ledger = pr_status.load_ledger(self.repo)
        ledger["prs"]["draft-b"] = dict(ledger["prs"][KEY], state="closed",
                                        repo="another/repo")
        pr_status.save_ledger(self.repo, ledger)
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertEqual(payload["results"][0]["status"], "identity-mismatch")
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_group_rejects_any_draft_identity_mismatch(self):
        self.write_ledger()
        ledger = pr_status.load_ledger(self.repo)
        ledger["prs"]["draft-b"] = dict(ledger["prs"][KEY], number=8)
        pr_status.save_ledger(self.repo, ledger)
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertEqual(payload["results"][0]["status"], "identity-mismatch")
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_identity_rejects_repo_mismatch(self):
        self.write_ledger()
        ledger = pr_status.load_ledger(self.repo)
        ledger["prs"][KEY]["repo"] = "another/repo"
        pr_status.save_ledger(self.repo, ledger)
        p = self.sweep("--apply", "--json")
        payload = json.loads(p.stdout)
        self.assertEqual(payload["results"][0]["status"], "identity-mismatch")
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())

    def test_ledger_sha_does_not_bypass_identity(self):
        entry = {"repo": "owner/repo", "number": 8,
                 "url": "https://github.com/owner/repo/pull/7",
                 "state": "merged", "merge_commit": "a" * 40}
        _, merge, why, _ = groom_sweep._evidence(self.repo, entry)
        self.assertEqual(merge, "")
        self.assertIn("不一致", why)

    def test_git_does_not_bypass_identity(self):
        entry = {"repo": "owner/repo", "number": 8,
                 "url": "https://github.com/owner/repo/pull/7",
                 "state": "merged"}
        with mock.patch.object(groom_sweep, "_git_merge") as git_merge:
            _, merge, why, _ = groom_sweep._evidence(self.repo, entry)
        self.assertEqual(merge, "")
        self.assertIn("不一致", why)
        git_merge.assert_not_called()

    def test_same_pr_url_query_variants_group_together(self):
        self.write_ledger()
        ledger = pr_status.load_ledger(self.repo)
        ledger["prs"][KEY]["url"] = "https://github.com/owner/repo/pull/7?diff_id=2"
        ledger["prs"]["draft-b"] = dict(ledger["prs"][KEY], state="open", merge_commit="")
        ledger["prs"]["draft-b"]["url"] = "https://github.com/owner/repo/pull/7"
        pr_status.save_ledger(self.repo, ledger)
        args = argparse.Namespace(repo=str(self.repo), apply=True, fetch=False,
                                  no_check=False, no_cleanup=True, source="test",
                                  json=True)
        checked = [{"draft": "draft-b", "ok": True, "state": "open"}]
        with mock.patch.object(groom_sweep, "_check_all",
                               return_value={"ok": False, "code": "E_CHECK_PARTIAL",
                                             "message": "有 PR 状态没查到", "checked": checked}):
            payload = groom_sweep.run(args)
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())
        self.assertFalse(any(r.get("status") == "closed" for r in payload["results"]))

    def test_git_merge_uses_fetch_url_not_push_url(self):
        git(self.repo, "remote", "set-url", "origin",
            "https://gitlab.com/group/subgroup/target-project.git")
        git(self.repo, "remote", "set-url", "--push", "origin",
            "https://gitlab.com/group/subgroup/other-project.git")
        git(self.repo, "commit", "--allow-empty", "-m", "HCCL timeout (#7)")
        sha, why = groom_sweep._git_merge(self.repo, {
            "number": 7, "repo": "group/subgroup/other-project", "platform": "gitlab",
            "url": "https://gitlab.com/group/subgroup/other-project/-/merge_requests/7",
            "base": "main"})
        self.assertEqual(sha, "")
        self.assertIn("不一致", why)

    def test_same_pr_open_protects_all_drafts(self):
        self.commit_with_remote("HCCL timeout (#7)")
        self.write_ledger(state="open")
        ledger = pr_status.load_ledger(self.repo)
        ledger["prs"]["draft-b"] = dict(ledger["prs"][KEY], state="unknown")
        pr_status.save_ledger(self.repo, ledger)
        args = argparse.Namespace(repo=str(self.repo), apply=True, fetch=False,
                                  no_check=False, no_cleanup=True, source="test",
                                  json=True, allow_git_only=True)
        checked = [{"draft": KEY, "ok": True, "state": "open"},
                   {"draft": "draft-b", "ok": False, "state": "unknown"}]
        with mock.patch.object(groom_sweep, "_check_all",
                               return_value={"ok": False, "code": "E_CHECK_PARTIAL",
                                             "message": "有 PR 状态没查到", "checked": checked}):
            payload = groom_sweep.run(args)
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())
        self.assertFalse(any(r.get("status") == "closed" for r in payload["results"]))

    def test_git_merge_rejects_same_repo_on_other_host(self):
        git(self.repo, "commit", "--allow-empty", "-m", "HCCL timeout (#7)")
        sha, why = groom_sweep._git_merge(self.repo, {
            "number": 7, "repo": "owner/repo", "platform": "gitlab",
            "url": "https://gitlab.com/owner/repo/-/merge_requests/7",
            "base": "main"})
        self.assertEqual(sha, "")
        self.assertIn("不一致", why)

    def test_check_partial_does_not_override_open(self):
        self.commit_with_remote("HCCL timeout (#7)")
        self.write_ledger(state="open")
        args = argparse.Namespace(repo=str(self.repo), apply=True, fetch=False,
                                  no_check=False, no_cleanup=True, source="test",
                                  json=True, allow_git_only=True)
        checked = [{"draft": KEY, "ok": True, "state": "open"},
                   {"draft": "draft-b", "ok": False, "state": "unknown"}]
        with mock.patch.object(groom_sweep, "_check_all",
                               return_value={"ok": False, "code": "E_CHECK_PARTIAL",
                                             "message": "有 PR 状态没查到", "checked": checked}):
            payload = groom_sweep.run(args)
        self.assertTrue((self.inbox / f"{KEY}.case.yaml").exists())
        self.assertFalse(any(r.get("draft") == KEY and r.get("status") == "closed"
                             for r in payload["results"]))

    def test_git_merge_requires_full_remote_ref(self):
        git(self.repo, "branch", "upstream/release/v1")
        git(self.repo, "commit", "--allow-empty", "-m", "HCCL timeout (#7)")
        sha, why = groom_sweep._git_merge(
            self.repo, {"number": 7, "repo": "owner/repo", "base": "release/v1"})
        self.assertEqual(sha, "")
        self.assertIn("远端引用缺失", why)

    def test_git_merge_requires_remote_ref_for_slash_branch(self):
        git(self.repo, "branch", "release/v1")
        git(self.repo, "commit", "--allow-empty", "-m", "HCCL timeout (#7)")
        sha, why = groom_sweep._git_merge(
            self.repo, {"number": 7, "repo": "owner/repo", "base": "release/v1"})
        self.assertEqual(sha, "")
        self.assertIn("远端引用缺失", why)

    def test_git_merge_uses_matched_remote_for_bare_base(self):
        git(self.repo, "remote", "set-url", "origin", "https://github.com/fork/repo.git")
        git(self.repo, "remote", "add", "upstream", "https://github.com/owner/repo.git")
        self.commit_with_remote("HCCL timeout (#7)")
        upstream_sha = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "update-ref", "refs/remotes/upstream/main", upstream_sha)
        # fork 的本地 main 上再来一个同号提交；用 upstream 时应选前一个。
        git(self.repo, "commit", "--allow-empty", "-m", "fork (#7)")
        sha, why = groom_sweep._git_merge(
            self.repo, {"number": 7, "repo": "owner/repo", "base": "main"})
        self.assertEqual(sha, upstream_sha, why)


if __name__ == "__main__":
    unittest.main()
