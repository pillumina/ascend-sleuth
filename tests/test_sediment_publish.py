"""周任务只在临时仓库构造提交。gh、fetch 和 push 不接触网络。"""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests.groom_fixtures import ROOT, commit_all, git, init_repo, write_case, write_json

sys.path.insert(0, str(ROOT / "scripts"))
import groom_common as groom  # noqa: E402
import sediment_publish as pub  # noqa: E402


class WeeklyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = init_repo(Path(tmp.name))
        self.url = "https://github.com/org/kb.git"
        git(root, "remote", "add", "team", self.url)
        self.settings = dict(remote="team", base="main", platform="github", url=self.url, source="user")
        write_json(root / ".local/settings.json", {"target": self.settings})
        self.target = dict(pub.local_target(root), login="alice", userId=1, repoId=12)
        self.inbox = groom.shared_inbox(root)
        self.config = self.inbox / ".groom/autoclose-config.json"
        self.grant = dict(id="123", provider="mock", model="demo", target=self.target)
        write_json(self.config, {"enabled": True, "weekly": self.grant})
        (root / "triage-tree.yaml").write_text(
            "natures:\n- id: interrupt\n  symptoms: [[测试]]\nworkload_types: [{id: training}]\n",
            encoding="utf-8")
        self.ns = "training/sample/interrupt"
        old = f"knowledge/{self.ns}/OLD.yaml"
        write_case(root, old, "OLD")
        write_json(root / "knowledge/_index.yaml",
                   {"namespaces": {"sample": {"interrupt": [{"id": "OLD", "file": old}]}}})
        (root / "scripts/sediment_auto.py").write_text(
            "import sys\nassert '--ready' in sys.argv\nprint(open('ready.json',encoding='utf-8').read())\n",
            encoding="utf-8")
        self.base = commit_all(root)
        self.items = []
        self.calls = []
        self.pr = None
        self.revoke_after_push = False
        self.token = "fixture"
        self.account = "alice"
        original_run = pub.run

        def offline(cwd, *args, **kw):
            if args[0] == "gh":
                if args[1] == "auth":
                    return self.token
                if args[1:3] == ("pr", "create"):
                    self.calls.append("create")
                    self.assertEqual(args[args.index("--head") + 1], self.branch)
                    self.body = kw["data"]
                    self.assertEqual(kw["env"]["GH_TOKEN"], self.token)
                    self.labels = args
                    self.pr = dict(number=2, html_url="https://github.com/org/kb/pull/2",
                                   head=dict(repo=dict(id=12), ref=self.branch, sha=self.head),
                                   base=dict(repo=dict(id=12), ref="main"), user=dict(id=1))
                    return self.pr["html_url"]
                endpoint = args[-1]
                if endpoint == "user":
                    return json.dumps(dict(login=self.account, id=1))
                if endpoint == "repos/org/kb":
                    return json.dumps(dict(full_name="org/kb", id=12, permissions=dict(push=True)))
                if "/pulls?" in endpoint:
                    self.assertIn("state=all", endpoint)
                    return json.dumps([self.pr] if self.pr else [])
                if "/git/ref/heads/" in endpoint:
                    sha = self.base if endpoint.endswith("main") else self.head
                    return json.dumps({"object": {"sha": sha}})
                self.fail(args)
            if args[0] == "git":
                if "fetch" in args:
                    return git(root, "update-ref", "refs/remotes/team/main", self.base).stdout
                if "ls-remote" in args:
                    return getattr(self, "existing", "")
                if "push" in args:
                    self.calls.append("push")
                    self.head, ref = args[-1].split(":")
                    self.assertEqual(args[-2], self.url)
                    self.assertIn(f"--force-with-lease={ref}:", args)
                    self.branch = ref.removeprefix("refs/heads/")
                    self.assertEqual(self.branch, "kb/alice/sediment-" + self.head[:16])
                    self.existing = f"{self.head}\t{ref}"
                    self.assertNotEqual(Path(cwd), root)
                    self.assertEqual(original_run(cwd, "git", "rev-parse", self.head + "^",
                                                  env=kw["env"]), self.base)
                    if self.revoke_after_push:
                        write_json(self.config, {"enabled": False})
                    return ""
            return original_run(cwd, *args, **kw)

        mock = patch.object(pub, "run", side_effect=offline)
        mock.start()
        self.addCleanup(mock.stop)

    def draft(self, cid, action="new_pattern", **kwargs):
        key = "draft-" + cid
        sid = "sid-" + cid
        self.items.append(dict(draft_key=key, session_id=sid, fingerprint="fp-" + cid))
        write_json(self.root / "ready.json", dict(items=self.items))
        write_json(self.root / "traces" / f"{sid}.yaml", dict(session_id=sid, status="resolved"))
        path = write_case(self.inbox, key + ".case.yaml", cid, **kwargs)
        path.write_text("# 建议命名空间：" + self.ns + "/\n" + path.read_text(encoding="utf-8")
                        + "    source_session: " + sid + "\n", encoding="utf-8")
        draft = groom.Draft.from_case_file(path)
        case = groom.draft_cases(draft)[0]
        groom.write_assessment(self.inbox, key, dict(
            assessment_id="a-" + cid, draft=key, draft_case_id=cid, draft_category="interrupt",
            review_state="ready", draft_sha256=groom.case_fingerprint(case),
            source_sha256=groom.source_fingerprint(draft),
            content_binding=dict(sha256=groom.canonical_content_sha(case)),
            assessment=dict(proposed_novelty=action, disposition="ready", confidence="high",
                            candidate_case=cid if action == "variant" else None,
                            rationale="实验已确认", basis=dict(independent_cause="新依据", distinguish="核验")),
            provenance=dict(compared_against_commit=self.base, target_ref="refs/remotes/team/main",
                            binding_ok=True, snapshot_authoritative=True)))
        return path

    def publish(self):
        return pub.publish(self.root, self.grant["id"])

    def test_dirty_workspace_and_retry_after_creation(self):
        self.draft("ONE")
        self.draft("TWO")
        self.draft("LOCAL", action="postmortem_only")
        self.draft("LEAK", title="Bearer private")
        (self.root / "other.txt").write_text("private", encoding="utf-8")
        git(self.root, "add", "other.txt")
        index = git(self.root, "write-tree").stdout
        with patch.object(pub, "register", side_effect=pub.Blocked("中断")):
            with self.assertRaisesRegex(pub.Blocked, "中断"):
                self.publish()
        self.assertEqual(self.calls, ["push", "create"])
        self.assertNotIn("private", self.body)
        self.assertNotIn("LOCAL", self.body)
        self.assertIn("ONE", self.body)
        self.assertIn("TWO", self.body)
        self.assertIn("核验", self.body)
        self.assertEqual(git(self.root, "write-tree").stdout, index)
        self.assertEqual(git(self.root, "rev-parse", "HEAD").stdout.strip(), self.base)
        self.assertEqual(git(self.root, "diff", "--name-only", self.base, self.head).stdout.splitlines(),
                         [f"knowledge/{self.ns}/{key}.yaml" for key in ["ONE", "TWO"]])
        self.assertEqual(git(self.root, "diff", "--check", self.base, self.head).stdout, "")
        # 补录时若已重评，不能把旧 PR 登记在新的评估下面。
        original = groom.load_assessment(self.inbox, "draft-ONE")
        groom.write_assessment(self.inbox, "draft-ONE", dict(original, assessment_id="changed"))
        with self.assertRaisesRegex(pub.Blocked, "评估或提交记录已改变"):
            self.publish()
        self.assertFalse(pub.prs.load_ledger(self.root)["prs"])
        groom.write_assessment(self.inbox, "draft-ONE", original)
        self.assertEqual(self.publish()["url"], self.pr["html_url"])
        self.assertEqual(self.publish()["summary"], "本周已提交")
        self.assertEqual(self.calls, ["push", "create"])
        entries = pub.prs.load_ledger(self.root)["prs"]
        self.assertEqual(set(entries), {"draft-ONE", "draft-TWO"})
        for key in entries:
            submission = groom.load_assessment(self.inbox, key)["submission"]
            self.assertEqual(entries[key]["submission_id"], submission["submission_id"])
            self.assertEqual(entries[key]["head"], self.head)

    def test_update_retry_after_push_and_high_risk_label(self):
        self.draft("OLD", action="variant", sig="changed")
        with patch.object(pub.GitHub, "create", side_effect=pub.Blocked("中断")):
            with self.assertRaisesRegex(pub.Blocked, "中断"):
                self.publish()
        self.publish()
        self.assertEqual(self.calls, ["push", "create"])
        self.assertIn("kb/high-risk", self.labels)
        self.assertIn("## 双签", self.body)

    def test_different_trace_waits_for_review_of_same_case(self):
        self.draft("OLD", action="variant", sig="changed")
        groom.write_assessment(self.inbox, "other", {"submission": {"submitted_case_id": "OLD"}})
        ledger = {"prs": {"other": {"state": "open"}}}
        with patch.object(pub.prs, "load_ledger", return_value=ledger):
            self.assertIn("在审", self.publish()["summary"])
            self.assertFalse(self.calls)
        self.assertEqual(pub.pending_case_ids(self.inbox, {"other": {"state": "closed"}}), set())

    def test_no_increment(self):
        self.draft("OLD", action="variant")
        self.assertIn("没有", self.publish()["summary"])
        self.assertFalse(self.calls)

    def test_revoke_before_push(self):
        self.draft("ONE")
        original = pub.review

        def revoke(*args):
            result = original(*args)
            write_json(self.config, {"enabled": True, "firstRunConfirmed": True})
            return result

        with patch.object(pub, "review", side_effect=revoke):
            with self.assertRaisesRegex(pub.Blocked, "授权"):
                self.publish()
        self.assertFalse(self.calls)
        with self.assertRaisesRegex(pub.Blocked, "未开启"):
            self.publish()

    def test_revoke_before_pr(self):
        self.draft("ONE")
        self.revoke_after_push = True
        with self.assertRaisesRegex(pub.Blocked, "授权"):
            self.publish()
        self.assertEqual(self.calls, ["push"])
        self.assertFalse(pub.prs.load_ledger(self.root)["prs"])

    def test_reject_private_material(self):
        for text in ["Bearer x", "192.168.0.1", "10.1.1.1", "password=x", "secret: abc",
                     "https://a:b@example.invalid", "traces/a.yaml", "sk-abcd"]:
            with self.subTest(text=text), self.assertRaises(pub.Blocked):
                pub.sanitized(text)

    def test_ready_fingerprint_changed(self):
        self.draft("ONE")
        original = pub.review

        def changed(*args):
            result = original(*args)
            self.items[0]["fingerprint"] = "new-facts"
            write_json(self.root / "ready.json", dict(items=self.items))
            return result

        with patch.object(pub, "review", side_effect=changed):
            with self.assertRaisesRegex(pub.Blocked, "草稿已改变"):
                self.publish()
        self.assertEqual(self.calls, [])

    def test_no_foreign_accounts_targets_or_existing_branches(self):
        self.draft("ONE")
        self.account = "bob"
        with self.assertRaises(pub.Blocked):
            self.publish()
        self.account = "alice"
        git(self.root, "remote", "set-url", "--push", "team", "https://example.invalid/other")
        with self.assertRaises(pub.Blocked):
            self.publish()
        git(self.root, "remote", "set-url", "--push", "team", self.url)
        self.existing = "other-commit"
        with self.assertRaisesRegex(pub.Blocked, "其他提交"):
            self.publish()
        self.assertFalse(self.calls)

    def test_source_and_evidence(self):
        self.draft("ONE")
        write_json(self.root / "traces/sid-ONE.yaml", {"status": "in_progress"})
        with self.assertRaises(pub.Blocked):
            self.publish()
        self.items[0]["session_id"] = "other"
        write_json(self.root / "ready.json", dict(items=self.items))
        with self.assertRaises(pub.Blocked):
            self.publish()
        self.assertFalse(self.calls)
