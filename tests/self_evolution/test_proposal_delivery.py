"""Git patch/branch/conflict tests are real; only GitHub and transport are isolated."""
import json
from pathlib import Path
import sys
import unittest
import yaml
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from evolve import proposal_delivery as delivery
from evolve.candidate import git, commit_rev, CandidateError
from evolve.proposal_engine import proposal_from_record
from evolve.store import RSIStore
import _pr_status as prs
from tests.self_evolution import test_proposal_git as git_fixture


class DeliveryTest(unittest.TestCase):
    def test_batch_preview_rejects_duplicate_fixed_patch(self):
        with self.assertRaisesRegex(delivery.DeliveryError, "重复补丁"):
            delivery.preview_batch(self.root, [self.proposal, self.proposal],
                                   commit_rev(self.root, "HEAD"))

    def test_batch_preview_combines_independent_fixed_versions(self):
        task = self.helper.task()
        work = Path(task["task"]["workspace"])
        self.helper.write(work, "tests/test_src_fetch.py",
                          "import unittest\nfrom scripts.src_fetch import fetch\n"
                          "\nclass TestFetch(unittest.TestCase):\n"
                          "    def test_fetch(self):\n        self.assertEqual(fetch(), 1)\n")
        self.helper.write(Path(task["outputPath"]).parent, "proposal.json",
                          json.dumps({"summary": "Cover source fetch", "expected": "test coverage",
                                      "risk": "low", "rollback": "remove test"}))
        imported = git_fixture.prep.action_proposal_import(self.root, self.base,
                                                             {"taskId": task["taskId"]})
        self.assertTrue(imported["ok"], imported)
        record = RSIStore(self.base).get_proposal(imported["proposalId"])
        second = proposal_from_record(record)
        preview = delivery.preview_batch(self.root, [self.proposal, second],
                                         commit_rev(self.root, "HEAD"))
        self.assertTrue(preview["ok"])
        self.assertEqual(len(preview["items"]), 2)
        self.assertIn("scripts/src_fetch.py", preview["combinedDiff"])
        self.assertIn("tests/test_src_fetch.py", preview["combinedDiff"])
        samples = []
        for number in range(4):
            path = self.root.parent / f"S-{2000 + number}.yaml"
            path.write_text(yaml.safe_dump({"id": f"S-{2000 + number}",
                "source": f"github/x/{number}", "input": {"title": f"S-{number}"},
                "expected": {"resolution": "ok"}}), encoding="utf-8")
            samples.append(str(path))
        judge = self.root.parent / "batch-judge.json"
        judge.write_text(json.dumps({"baseline": {str(2000 + i): 0 for i in range(4)},
            "candidate": {str(2000 + i): 1 for i in range(4)},
            "meta": {"agent": "test", "calibration": {"passed": True}}}), encoding="utf-8")
        command = [sys.executable, "-c",
            "import os,pathlib;"
            "pathlib.Path(os.environ['SLEUTH_TRACE']).write_text("
            "'session_id: '+os.environ['SLEUTH_SHORT_ID']+'\\ntrace: []\\n');"
            "pathlib.Path(os.environ['SLEUTH_OUT']).write_text('ok')"]
        from tests.self_evolution.test_flow import _policy
        validation = delivery.validate_batch(self.root, [self.proposal, second],
            commit_rev(self.root, "HEAD"), samples, self.root.parent / "batch-pilot",
            _policy(), command, judge)
        self.assertTrue(validation["ok"])
        self.assertEqual(validation["record"]["manifest"]["tree"], preview["manifest"]["tree"])
        self.assertTrue((self.root.parent / "batch-pilot" / "batch-validation.json").is_file())
        prepared = delivery.prepare_batch_delivery(self.root, self.base,
            [self.proposal, second], self.root.parent / "batch-pilot" / "batch-validation.json",
            {"targetRepo": "team/project", "sourceRemote": "fork"})
        self.assertTrue(prepared["ok"])
        payload = {"confirmed": True, "planId": prepared["plan"]["id"],
                   "confirmation": prepared["confirmation"]}
        created = delivery.create_batch_delivery(self.root, self.base,
                                                   [self.proposal, second], payload)
        self.assertTrue(created["ok"])
        self.assertEqual(len(created["deliveries"]), 2)
        self.assertEqual(created["deliveries"][0]["url"], created["deliveries"][1]["url"])
        for proposal in (self.proposal, second):
            tracked = delivery.tracked_deliveries(self.root, self.base, proposal.id)
            self.assertTrue(any(row.get("url") == created["url"] for row in tracked))
        self.assertEqual(delivery.create_batch_delivery(self.root, self.base,
            [self.proposal, second], payload)["url"], created["url"])

    def test_batch_preview_reports_overlapping_patch_conflict(self):
        record, _ = self.helper.finish(self.helper.task(), value=3)
        second = proposal_from_record(record)
        with self.assertRaisesRegex(delivery.DeliveryError, "组合补丁冲突"):
            delivery.preview_batch(self.root, [self.proposal, second],
                                   commit_rev(self.root, "HEAD"))

    def setUp(self):
        helper = git_fixture.GitProposalTest()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        self.helper = helper
        self.root, self.base = helper.root, helper.base
        helper.write(self.root, ".git/info/exclude", "postmortems/inbox/\n")
        record, self.work = helper.finish(helper.task())
        self.proposal = proposal_from_record(record)
        self.record = record
        git(self.root, "branch", "-M", "main")
        self.bare = self.root.parent / "remote.git"
        git(self.root, "init", "--bare", "-q", str(self.bare))
        git(self.root, "push", "-q", str(self.bare), "main:main")
        git(self.root, "remote", "add", "fork", "https://github.com/team/project.git")
        self.prs, self.commands = [], []
        self.push_failure = False
        self.permission = True
        self.logged_in = True
        self.pushes = 0
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(delivery, "gh", side_effect=self.github).start()
        mock.patch.object(prs, "exec_check", side_effect=lambda adapter, record: adapter["module"].details(
            json.loads(self.github(self.root, "pr", "view", str(record["number"]))))).start()
        mock.patch.object(delivery, "git", side_effect=self.transport).start()

    def transport(self, root, *args, **kwargs):
        args = list(args)
        if args[0] == "fetch":
            args[2] = str(self.bare)
        if args[0] == "push":
            self.pushes += 1
            if self.push_failure:
                raise CandidateError("isolated push rejected")
            args[1] = str(self.bare)
        return git(root, *args, **kwargs)

    def github(self, root, *args):
        self.commands.append(args)
        if args[:2] == ("auth", "status"):
            if not self.logged_in:
                raise delivery.DeliveryError("GitHub 未登录")
            return ""
        if args[0] == "api":
            return json.dumps({"full_name": "team/project", "permissions": {"push": self.permission, "pull": True}})
        if args[:2] == ("pr", "list"):
            branch = args[args.index("--head") + 1].split(":", 1)[1]
            return json.dumps([p for p in self.prs if p["headRefName"] == branch])
        if args[:2] == ("pr", "create"):
            branch = args[args.index("--head") + 1].split(":", 1)[1]
            pr = {"number": 1, "url": "https://github.com/team/project/pull/1", "state": "OPEN",
                  "headRefOid": commit_rev(self.root, "refs/heads/" + branch), "headRefName": branch,
                  "baseRefOid": commit_rev(self.root, "refs/heads/main"), "isDraft": "--draft" in args}
            self.prs.append(pr)
            return pr["url"]
        if args[:2] == ("pr", "edit"):
            return ""
        if args[:2] == ("pr", "view"):
            number = int(str(args[2]).rstrip("/").rsplit("/", 1)[-1])
            return json.dumps(next(p for p in self.prs if p["number"] == number))
        raise AssertionError(args)

    def preview(self, **values):
        return delivery.prepare(self.root, self.base, self.proposal, values)

    def confirm(self, preview):
        return delivery.create(self.root, self.base, self.proposal, {
            "confirmed": True, "planId": preview["plan"]["id"], "confirmation": preview["confirmation"]})

    def advance(self, conflict=False):
        if conflict:
            self.helper.write(self.root, "scripts/src_fetch.py", "# cache\ndef fetch():\n    return 999\n")
        else:
            self.helper.write(self.root, "README.md", "main 后续演进\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "advance main")
        git(self.root, "push", "-q", str(self.bare), "main:main")

    def test_defaults_target_upstream_and_keep_source(self):
        self.assertEqual(delivery.defaults(self.root)["targetRepo"], "team/project")
        git(self.root, "remote", "add", "origin", "https://github.com/upstream/project.git")
        values = delivery.defaults(self.root)
        self.assertEqual(values["sourceRemote"], "fork")
        self.assertEqual(values["sourceRepo"], "team/project")
        self.assertEqual(values["targetRepo"], "upstream/project")

    def test_agent_pr_task_uses_local_tracking_and_custom_repository_without_github(self):
        git(self.root, "config", "branch.main.remote", "fork")
        git(self.root, "config", "branch.main.merge", "refs/heads/release")
        git(self.root, "remote", "add", "company", "git@gitlab.example.com:team/project.git")
        reference = {"id": self.proposal.id, "base_rev": self.proposal.artifact["base_rev"],
                     "patch_sha256": self.proposal.artifact["sha256"]}
        RSIStore(self.base).append("experiment", {"proposal_ref": reference, "proof": "matching"}, proposal_id=self.proposal.id)
        RSIStore(self.base).append("experiment", {"proposal_ref": dict(reference, base_rev="different"), "proof": "old"}, proposal_id=self.proposal.id)
        with mock.patch.object(delivery, "gh", side_effect=AssertionError("不应调用平台")), \
                mock.patch.object(delivery, "_fetch_target", side_effect=AssertionError("不应联网")):
            values = delivery.agent_defaults(self.root)
            self.assertEqual(values["targetRepo"], "https://github.com/team/project.git")
            self.assertEqual(values["targetBranch"], "release")
            result = delivery.prepare_agent_task(self.root, self.base, self.proposal, {
                "targetRepo": "company", "targetBranch": "feature/base", "sourceRemote": "fork"})
        self.assertEqual(result["request"]["targetRepo"], "git@gitlab.example.com:team/project.git")
        self.assertEqual(result["request"]["targetBranch"], "feature/base")
        self.assertEqual(Path(result["request"]["patchPath"]).read_bytes(), self.proposal.artifact["diff"].encode("utf-8"))
        self.assertIn("自动撰写 PR 标题和正文", result["instruction"])
        self.assertIn("不默认改投 upstream", result["instruction"])
        experiments = json.loads(Path(result["request"]["experimentsPath"]).read_text(encoding="utf-8"))
        self.assertEqual([row["data"]["proof"] for row in experiments], ["matching"])
        self.assertIn("旧验证结论也不适用于新基线", result["instruction"])
        self.assertEqual(self.pushes, 0)
        self.assertFalse(self.prs)

    def test_agent_defaults_leaves_ambiguous_target_unselected(self):
        git(self.root, "remote", "add", "other", "ssh://git@example.com/team/other.git")
        values = delivery.agent_defaults(self.root)
        self.assertEqual(values["targetRepo"], "")
        self.assertEqual(values["targetBranch"], "")
        with self.assertRaises(delivery.DeliveryError):
            delivery.prepare_agent_task(self.root, self.base, self.proposal, {})

    def test_agent_defaults_lists_all_remote_urls_and_cached_branches(self):
        git(self.root, "remote", "add", "origin", "https://github.com/upstream/project.git")
        git(self.root, "remote", "add", "company", "https://git.company.example/team/project.git")
        git(self.root, "update-ref", "refs/remotes/company/main", "HEAD")
        git(self.root, "remote", "add", "company/team", "git@git.example.com:team/project.git")
        git(self.root, "config", "--add", "remote.company/team.url", "https://mirror.example.com/team/project.git")
        git(self.root, "config", "--add", "remote.company/team.pushurl", "ssh://git@push.example.com/team/project.git")
        git(self.root, "config", "--add", "remote.company/team.pushurl", "ssh://git@backup.example.com/team/project.git")
        git(self.root, "update-ref", "refs/remotes/company/team/release", "HEAD")
        git(self.root, "symbolic-ref", "refs/remotes/company/team/HEAD", "refs/remotes/company/team/release")
        with mock.patch.object(delivery, "gh", side_effect=AssertionError("不应联网")):
            values = delivery.agent_defaults(self.root)
        self.assertEqual(set(values["remotes"]), {"fork", "origin", "company", "company/team"})
        rows = {row["name"]: row for row in values["remoteOptions"]}
        self.assertEqual(set(rows), set(values["remotes"]))
        self.assertEqual(len(rows["company/team"]["fetchUrls"]), 2)
        self.assertEqual(len(rows["company/team"]["pushUrls"]), 2)
        self.assertEqual(rows["company/team"]["defaultBranch"], "release")
        self.assertEqual(rows["company/team"]["branches"], ["release"])
        self.assertEqual(rows["company"]["branches"], ["main"])

    def test_agent_task_exposes_capability_and_redacts_embedded_credentials(self):
        git(self.root, "remote", "add", "company",
            "https://user:secret-token@git.company.example/team/project.git")
        with mock.patch.object(delivery, "gh", side_effect=AssertionError("不应联网")):
            values = delivery.agent_defaults(self.root)
            self.assertNotIn("secret-token", json.dumps(values))
            self.assertNotIn("secret-token", values["remotes"]["company"])
            self.assertEqual(values["capabilities"]["company"]["platform"], "")
            self.assertFalse(values["capabilities"]["company"]["native_delivery_supported"])
            self.assertTrue(values["capabilities"]["company"]["agent_delivery_supported"])
            result = delivery.prepare_agent_task(self.root, self.base, self.proposal, {
                "targetRepo": "company", "targetBranch": "main", "sourceRemote": "fork"})
        self.assertNotIn("secret-token", json.dumps(result))
        self.assertEqual(result["request"]["targetRemote"], "company")
        self.assertEqual(result["request"]["targetRepo"], "https://***@git.company.example/team/project.git")
        self.assertEqual(result["request"]["platform"], "")
        self.assertFalse(result["request"]["capability"]["native_delivery_supported"])
        self.assertTrue(result["request"]["capability"]["agent_delivery_supported"])
        self.assertIn("状态自动查询", result["instruction"])
        self.assertIn("原生自动交付", result["instruction"])

    def test_custom_repository_url_with_credentials_is_rejected(self):
        import rsi_prep as prep
        with self.assertRaisesRegex(delivery.DeliveryError, "凭据"):
            delivery.prepare_agent_task(self.root, self.base, self.proposal, {
                "targetRepo": "https://user:secret@forge.example/team/project.git",
                "targetBranch": "main", "sourceRemote": "fork"})
        with mock.patch.object(delivery, "prepare", side_effect=AssertionError("不应进入原生预览")), \
                mock.patch.object(delivery, "gh", side_effect=AssertionError("不应调用 gh")):
            result = prep.ACTIONS["proposal-pr-preview"](self.root, self.base, {
                "proposalId": self.proposal.id,
                "targetRepo": "https://user:secret@github.com/team/project.git"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "credentials_in_url")

    def test_non_native_preview_and_create_degrade_to_agent_before_github(self):
        import rsi_prep as prep
        git(self.root, "remote", "add", "company",
            "git@gitlab.example.com:team/project.git")
        payload = {"proposalId": self.proposal.id, "targetRepo": "company",
                   "targetBranch": "main"}
        with mock.patch.object(delivery, "prepare", side_effect=AssertionError("不应进入原生预览")), \
                mock.patch.object(delivery, "create", side_effect=AssertionError("不应进入原生创建")), \
                mock.patch.object(delivery, "gh", side_effect=AssertionError("不应调用 gh")):
            for action in ("proposal-pr-preview", "proposal-pr-create"):
                result = prep.ACTIONS[action](self.root, self.base, dict(payload))
                self.assertFalse(result["ok"], result)
                self.assertEqual(result["reason"], "agent_delivery_required")
                self.assertEqual(result["agentAction"], "proposal-pr-agent-task")
                self.assertFalse(result["capability"]["native_delivery_supported"])
                self.assertTrue(result["capability"]["agent_delivery_supported"])
                self.assertIn("Agent", result["errors"][0])
        with self.assertRaisesRegex(delivery.DeliveryError, "Agent"):
            delivery.prepare(self.root, self.base, self.proposal, dict(payload))
        self.assertEqual(self.pushes, 0)
        self.assertFalse(self.prs)

    def test_legacy_create_with_non_native_plan_target_degrades_before_github(self):
        import rsi_prep as prep
        identifier = "a" * 32
        directory = self.base / "workspace/deliveries" / self.proposal.id
        directory.mkdir(parents=True, exist_ok=True)
        (directory / (identifier + ".json")).write_text(json.dumps({
            "id": identifier, "proposalId": self.proposal.id,
            "targetRepo": "https://gitlab.example.com/team/project.git",
            "targetBranch": "main"}), encoding="utf-8")
        with mock.patch.object(delivery, "create", side_effect=AssertionError("不应进入原生创建")), \
                mock.patch.object(delivery, "gh", side_effect=AssertionError("不应调用 gh")):
            result = prep.ACTIONS["proposal-pr-create"](self.root, self.base, {
                "proposalId": self.proposal.id, "planId": identifier, "confirmed": True})
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "agent_delivery_required")
        self.assertEqual(self.pushes, 0)

    def test_main_refs_include_all_configured_remotes_without_adapter_gate(self):
        git(self.root, "remote", "add", "company",
            "https://gitlab.example.com/team/project.git")
        refs = delivery.main_refs(self.root, self.base)
        by_id = {ref["id"]: ref for ref in refs}
        self.assertIn("remote:company", by_id)
        self.assertEqual(by_id["remote:company"]["remote"], "company")
        head = commit_rev(self.root, "refs/heads/main")
        refreshed = delivery.refresh_main(self.root, self.base, "remote:company")
        selected = next(ref for ref in refreshed if ref["id"] == "remote:company")
        self.assertEqual(selected["sha"], head)
        self.assertEqual(commit_rev(self.root, "refs/heads/main"), head)

    def test_adaptation_task_pins_latest_target_not_local_head(self):
        import rsi_prep as prep
        preview = self.preview()
        original = json.dumps(self.record, sort_keys=True)
        self.advance(conflict=True)
        latest = commit_rev(self.root, "HEAD")
        git(self.root, "checkout", "--detach", self.proposal.artifact["base_rev"])
        local_head = commit_rev(self.root, "HEAD")
        task = prep.action_proposal_task(self.root, self.base, {
            "derive": True, "proposalId": self.proposal.id,
            "deliveryPlanId": preview["plan"]["id"], "deliveryConfirmation": preview["confirmation"],
        })
        self.assertTrue(task["ok"], task)
        self.assertEqual(task["task"]["base_rev"], latest)
        self.assertNotEqual(latest, local_head)
        self.assertEqual(commit_rev(Path(task["task"]["workspace"]), "HEAD"), latest)
        self.assertTrue(task["task"]["adaptation"]["conflicts"])
        self.assertIn("导入后需要重新验证", task["instruction"])
        self.assertEqual(json.dumps(self.record, sort_keys=True), original)
        self.assertEqual(commit_rev(self.root, "HEAD"), local_head)
        self.assertEqual(self.pushes, 0)
        self.assertFalse(self.prs)
        changed, work = self.helper.finish(task)
        self.assertNotEqual(changed["id"], self.proposal.id)
        self.assertEqual(changed["artifact"]["base_rev"], latest)
        self.assertEqual(changed["parent"], self.proposal.id)

    def test_adaptation_rejects_changed_preview_confirmation(self):
        import rsi_prep as prep
        preview = self.preview()
        result = prep.action_proposal_task(self.root, self.base, {
            "derive": True, "proposalId": self.proposal.id,
            "deliveryPlanId": preview["plan"]["id"], "deliveryConfirmation": "wrong",
        })
        self.assertFalse(result["ok"])
        self.assertEqual(self.pushes, 0)

    def test_comparisons_are_readonly_and_separate_main_evolution(self):
        original = json.dumps(self.record, sort_keys=True)
        unchanged = delivery.compare(self.root, self.proposal, "refs/heads/main")
        self.assertTrue(unchanged["validationApplicable"])
        self.assertTrue(unchanged["application"]["applies"])
        self.advance()
        before = git(self.root, "status", "--porcelain")
        head = commit_rev(self.root, "HEAD")
        changed = delivery.compare(self.root, self.proposal, "refs/heads/main")
        self.assertFalse(changed["validationApplicable"])
        self.assertTrue(changed["application"]["applies"])
        self.assertIn("README.md", changed["mainDiff"])
        self.assertNotIn("README.md", changed["ownDiff"])
        self.assertIn("README.md", changed["diff"])
        self.assertEqual(git(self.root, "status", "--porcelain"), before)
        self.assertEqual(commit_rev(self.root, "HEAD"), head)
        self.assertEqual(json.dumps(RSIStore(self.base).get_proposal(self.proposal.id), sort_keys=True), original)
        self.advance(conflict=True)
        conflict = delivery.compare(self.root, self.proposal, "refs/heads/main")
        self.assertFalse(conflict["application"]["applies"])
        self.assertEqual(conflict["application"]["conflicts"][0]["file"], "scripts/src_fetch.py")
        self.assertTrue(conflict["application"]["conflicts"][0]["reason"])

    def test_manual_refresh_does_not_move_local_main(self):
        head = commit_rev(self.root, "refs/heads/main")
        refs = delivery.refresh_main(self.root, self.base, "remote-main")
        local = next(r for r in refs if r["id"] == "local-main")
        remote = next(r for r in refs if r["id"] == "remote-main")
        self.assertEqual(local["sha"], head)
        self.assertEqual(remote["sha"], head)
        self.assertTrue(remote["fetchedAt"])
        self.assertEqual(commit_rev(self.root, "refs/heads/main"), head)

    def test_unverified_draft_confirm_push_link_and_no_duplicate(self):
        head = commit_rev(self.root, "HEAD")
        preview = self.preview()
        self.assertEqual(self.prs, [])
        with self.assertRaisesRegex(delivery.DeliveryError, "确认"):
            delivery.create(self.root, self.base, self.proposal, {"planId": preview["plan"]["id"]})
        self.assertEqual(self.pushes, 0)
        self.assertIn("尚未实验验证", preview["plan"]["body"])
        created = self.confirm(preview)
        self.assertTrue(self.prs[0]["isDraft"])
        result = created["delivery"]
        self.assertEqual(result["proposal_ref"]["patch_sha256"], self.record["artifact"]["sha256"])
        self.assertEqual(result["base_sha"], head)
        self.assertEqual(commit_rev(self.root, "HEAD"), head)
        self.assertEqual(git(self.root, "status", "--porcelain"), b"")
        pushes = self.pushes
        self.assertTrue(self.confirm(preview)["existing"])
        self.assertEqual(self.pushes, pushes)
        self.assertEqual(len(self.prs), 1)
        self.assertTrue(delivery.prepare(self.root, self.base, self.proposal, {})["existing"])
        self.assertEqual(len(RSIStore(self.base).read("proposal")), 1)

    def test_changed_base_is_explicitly_unvalidated_and_confirmation_expires(self):
        old = self.preview()
        self.advance()
        with self.assertRaisesRegex(delivery.DeliveryError, "重新预览"):
            self.confirm(old)
        self.assertEqual(self.pushes, 0)
        fresh = self.preview(draft=False)
        self.assertFalse(fresh["plan"]["validationApplicable"])
        self.assertIn("尚未重新验证", fresh["plan"]["body"])
        result = self.confirm(fresh)
        self.assertFalse(result["delivery"]["validation_applicable"])
        self.assertFalse(self.prs[0]["isDraft"])

    def test_auth_permission_push_failures_and_retry(self):
        preview = self.preview()
        self.logged_in = False
        with self.assertRaisesRegex(delivery.DeliveryError, "未登录"):
            self.confirm(preview)
        self.logged_in = True
        self.permission = False
        with self.assertRaisesRegex(delivery.DeliveryError, "权限"):
            self.confirm(preview)
        self.permission = True
        self.push_failure = True
        with self.assertRaisesRegex(CandidateError, "push rejected"):
            self.confirm(preview)
        self.assertEqual(self.prs, [])
        self.push_failure = False
        self.assertTrue(self.confirm(preview)["ok"])
        self.assertEqual(len(self.prs), 1)

    def test_crash_after_github_create_is_recovered_across_previews(self):
        preview = self.preview()
        with mock.patch.object(delivery, "open_store") as store:
            store.return_value.read.side_effect = lambda kind=None: RSIStore(self.base).read(kind)
            store.return_value.append.side_effect = OSError("simulated crash before record")
            with self.assertRaisesRegex(OSError, "simulated crash"):
                self.confirm(preview)
        self.assertEqual(len(self.prs), 1)
        # A fresh preview must find the server PR, even though no delivery event exists.
        recovered = self.preview()
        self.assertEqual(recovered["existing"]["number"], 1)
        deliveries = [r for r in RSIStore(self.base).read("archive") if r["data"].get("delivery")]
        self.assertEqual(deliveries[-1]["data"]["delivery"]["number"], 1)
        self.assertEqual(len(self.prs), 1)

    def test_pr_base_race_never_reuses_old_validation(self):
        RSIStore(self.base).append("experiment", {"proposal_ref": {"id": self.proposal.id, "base_rev": self.proposal.artifact["base_rev"], "patch_sha256": self.proposal.artifact["sha256"]}, "conclusion": {"decision": "accept"}}, proposal_id=self.proposal.id)
        preview = self.preview()
        original = self.github
        def raced(root, *args):
            if args[:2] == ("pr", "create"):
                self.advance()
            return original(root, *args)
        with mock.patch.object(delivery, "gh", side_effect=raced):
            result = self.confirm(preview)
        self.assertNotEqual(result["delivery"]["base_sha"], preview["plan"]["targetSha"])
        self.assertFalse(result["delivery"]["validation_applicable"])
        self.assertTrue(result["warning"])

    def test_multiple_push_addresses_are_rejected_before_preview(self):
        git(self.root, "remote", "set-url", "--add", "--push", "fork", "https://github.com/team/project.git")
        git(self.root, "remote", "set-url", "--add", "--push", "fork", "https://github.com/team/unconfirmed.git")
        with self.assertRaisesRegex(delivery.DeliveryError, "只有一个"):
            self.preview()
        self.assertEqual(self.pushes, 0)

    def test_retry_rejects_same_tree_with_unrelated_parent_history(self):
        preview = self.preview()
        self.push_failure = True
        with self.assertRaises(CandidateError):
            self.confirm(preview)
        work = self.base / "workspace/deliveries" / self.proposal.id / (preview["plan"]["id"] + "-worktree")
        tree = git(work, "rev-parse", "HEAD^{tree}").decode().strip()
        orphan = git(work, "commit-tree", tree, "-m", "unrelated history").decode().strip()
        git(work, "reset", "--hard", orphan)
        self.push_failure = False
        with self.assertRaisesRegex(delivery.DeliveryError, "不基于"):
            self.confirm(preview)
        self.assertEqual(self.prs, [])

    def test_existing_pr_exposes_original_and_actual_base(self):
        self.advance()
        preview = self.preview()
        self.assertFalse(preview["plan"]["validationApplicable"])
        self.confirm(preview)
        existing = self.preview()["existing"]
        self.assertEqual(existing["base_sha"], preview["plan"]["targetSha"])
        self.assertEqual(existing["prepared_base_sha"], preview["plan"]["targetSha"])
        self.assertEqual(existing["proposal_ref"]["base_rev"], self.proposal.artifact["base_rev"])
        self.assertNotEqual(existing["base_sha"], existing["proposal_ref"]["base_rev"])

    def test_existing_pr_head_changes_invalidate_validation(self):
        RSIStore(self.base).append("experiment", {"proposal_ref": {"id": self.proposal.id, "base_rev": self.proposal.artifact["base_rev"], "patch_sha256": self.proposal.artifact["sha256"]}, "conclusion": {"decision": "accept"}}, proposal_id=self.proposal.id)
        result = self.confirm(self.preview())
        self.assertTrue(result["delivery"]["validation_applicable"])
        self.prs[0]["headRefOid"] = "1" * 40
        existing = self.preview()["existing"]
        self.assertIsNone(existing["match"])
        self.assertIsNone(existing["validation_applicable"])
        self.assertTrue(existing["artifact_error"])

    def test_conflicting_patch_never_pushes(self):
        self.advance(conflict=True)
        preview = self.preview()
        self.assertFalse(preview["application"]["applies"])
        with self.assertRaisesRegex(delivery.DeliveryError, "冲突"):
            self.confirm(preview)
        self.assertEqual(self.pushes, 0)
        self.assertEqual(self.prs, [])


if __name__ == "__main__":
    unittest.main()
