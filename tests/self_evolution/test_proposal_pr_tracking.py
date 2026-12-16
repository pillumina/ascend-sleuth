"""Shared PR tracking: real Git artifacts/versions, isolated platform responses."""
import copy
import subprocess
from pathlib import Path
import unittest
from unittest import mock

from tests.self_evolution import test_proposal_delivery as fixture
from evolve import proposal_delivery as delivery
from evolve.candidate import git, commit_rev
from evolve.store import RSIStore
import _pr_status as prs
import rsi_prep as prep


class PRTrackingTest(unittest.TestCase):
    def test_refresh_unknown_host_and_bad_link_does_not_abort_known_pr(self):
        self.create()
        store = RSIStore(self.base)
        private = "https://git.company.example/team/sub/project/-/merge_requests/7"
        for url in (private, "not-a-pr-link"):
            store.append("archive", {"delivery": {"url": url}}, proposal_id=self.proposal.id)
        result = prep.action_proposal_prs(self.root, self.base, {"proposalId": self.proposal.id, "refresh": True})
        self.assertTrue(result["ok"], result)
        by_url = {item["url"]: item for item in result["deliveries"]}
        self.assertEqual(by_url[self.f.prs[0]["url"]]["state"], "open")
        self.assertEqual(by_url[private]["last_error"]["code"], "E_NO_ADAPTER")
        self.assertEqual(by_url[private]["state"], "unknown")
        self.assertEqual(by_url["not-a-pr-link"]["last_error"]["code"], "E_REGISTRATION")
        self.assertTrue(result["warning"])
        self.assertEqual(RSIStore(self.base).get_proposal(self.proposal.id), self.initial_proposal)

    def setUp(self):
        self.f = fixture.DeliveryTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root, self.base = self.f.root, self.f.base
        self.proposal = self.f.proposal
        self.initial_proposal = copy.deepcopy(RSIStore(self.base).get_proposal(self.proposal.id))

    def create(self, validated=False):
        if validated:
            RSIStore(self.base).append('experiment', {'proposal_ref': {
                'id': self.proposal.id, 'base_rev': self.proposal.artifact['base_rev'],
                'patch_sha256': self.proposal.artifact['sha256']}, 'conclusion': {'decision': 'reject'}},
                proposal_id=self.proposal.id)
        result = self.f.confirm(self.f.preview())
        self.key = result['delivery']['pr_key']
        self.f.prs[0].update(title='缓存修改', baseRefName='main', reviewDecision='APPROVED',
            statusCheckRollup=[{'conclusion': 'SUCCESS', 'status': 'COMPLETED'}], mergeable='MERGEABLE')
        return result

    def refresh(self, **values):
        result = prep.action_proposal_prs(self.root, self.base, dict(proposalId=self.proposal.id, refresh=True, **values))
        self.assertTrue(result['ok'], result)
        return result['deliveries'][-1]

    def test_create_registers_shared_ledger_and_keeps_live_state_out_of_proposal_archive(self):
        result = self.create()
        ledger = prs.load_ledger(self.root)
        self.assertEqual(ledger['prs'], {})
        self.assertEqual(len(ledger['tracked_prs']), 1)
        self.assertEqual(ledger['tracked_prs'][self.key]['references'], [
            {'kind': 'proposal', 'id': self.proposal.id, 'store': str(self.base.resolve())}])
        self.assertNotIn('state', result['delivery'])
        self.assertEqual(RSIStore(self.base).get_proposal(self.proposal.id), self.initial_proposal)
        item = self.refresh(prKey=self.key)
        self.assertEqual(item['title'], '缓存修改')
        self.assertEqual(item['state'], 'open')
        self.assertEqual(item['review'], 'APPROVED')
        self.assertEqual(item['ci'], 'success')
        self.assertFalse(item['conflict'])
        self.assertTrue(item['match'])
        self.assertFalse(item['validation_applicable'])  # CI success does not create an experiment.

    def test_manual_association_preserves_multiple_deliveries_and_reverse_references_after_restart(self):
        self.create()
        second = dict(self.f.prs[0], number=2, url='https://github.com/team/project/pull/2', title='第二次交付')
        self.f.prs.append(second)
        linked = prep.action_proposal_delivery(self.root, self.base, {'proposalId': self.proposal.id, 'url': second['url']})
        self.assertTrue(linked['ok'], linked)
        self.assertEqual(len(prs.load_ledger(self.root)['tracked_prs']), 2)
        history = delivery.tracked_deliveries(self.root, self.base, self.proposal.id)
        self.assertEqual({p['number'] for p in history}, {1, 2})
        self.assertEqual(len(RSIStore(self.base).read('archive')), 2)
        self.assertEqual(history[1]['references'][0]['id'], self.proposal.id)
        alias = prep.action_proposal_delivery(self.root, self.base, {'proposalId': self.proposal.id, 'url': 'http://github.com/TEAM/PROJECT/pull/2?tab=files'})
        self.assertTrue(alias['ok'], alias)
        history = delivery.tracked_deliveries(self.root, self.base, self.proposal.id)
        self.assertEqual(len(history), 2)
        # Fresh readers get the same associations, without an in-memory registry.
        self.assertEqual(prep.action_proposal_prs(self.root, self.base, {'proposalId': self.proposal.id})['deliveries'], history)

    def test_open_merged_closed_are_platform_observations_and_ci_does_not_validate(self):
        self.create()
        for platform, state in [('OPEN', 'open'), ('MERGED', 'merged'), ('CLOSED', 'closed')]:
            self.f.prs[0]['state'] = platform
            item = self.refresh(prKey=self.key)
            self.assertEqual(item['state'], state)
            self.assertFalse(item['validation_applicable'])
        self.assertEqual(commit_rev(self.root, 'HEAD'), self.proposal.artifact['base_rev'])

    def test_changed_head_checks_real_git_content_and_baseline_does_not_change(self):
        self.create(validated=True)
        unchanged = self.refresh(prKey=self.key)
        self.assertTrue(unchanged['validation_applicable'])  # Existing reject conclusion remains applicable.
        head = self.f.prs[0]['headRefOid']
        work = self.root.parent / 'changed-pr'
        git(self.root, 'worktree', 'add', '--detach', str(work), head)
        git(work, 'commit', '--allow-empty', '-qm', 'metadata-only head change')
        self.f.prs[0]['headRefOid'] = commit_rev(work, 'HEAD')
        self.assertTrue(self.refresh(prKey=self.key)['validation_applicable'])
        self.f.helper.write(work, 'scripts/src_fetch.py', '# cache\ndef fetch():\n    return 9\n')
        git(work, 'commit', '-qam', 'alter delivered code')
        self.f.prs[0]['headRefOid'] = commit_rev(work, 'HEAD')
        changed = self.refresh(prKey=self.key)
        self.assertFalse(changed['match'])
        self.assertFalse(changed['validation_applicable'])
        self.assertEqual(RSIStore(self.base).get_proposal(self.proposal.id), self.initial_proposal)

    def test_main_advances_while_pr_artifact_is_unchanged(self):
        self.create(validated=True)
        self.assertTrue(self.refresh(prKey=self.key)['validation_applicable'])
        self.f.advance()
        self.f.prs[0]['baseRefOid'] = commit_rev(self.root, 'HEAD')
        before = git(self.root, 'status', '--porcelain')
        item = self.refresh(prKey=self.key)
        self.assertTrue(item['match'])
        self.assertFalse(item['validation_applicable'])
        self.assertNotEqual(item['base_sha'], item['proposal_ref']['base_rev'])
        self.assertEqual(git(self.root, 'status', '--porcelain'), before)

    def test_network_and_permission_failures_keep_confirmed_state_and_success_time(self):
        self.create(validated=True)
        successful = self.refresh(prKey=self.key)
        for message in ['network unavailable', 'HTTP 403: permission denied']:
            with mock.patch.object(prs, 'exec_check', return_value={
                    'state': 'unknown', 'error': {'code': 'E_FETCH', 'message': message}}):
                item = self.refresh(prKey=self.key)
            self.assertEqual(item['state'], 'open')
            self.assertEqual(item['last_success_at'], successful['last_success_at'])
            self.assertEqual(item['last_error']['message'], message)
            self.assertIsNone(item['match'])
            self.assertIsNone(item['validation_applicable'])
        self.assertIsNone(self.refresh(prKey=self.key)['last_error'])

    def test_batch_deduplicates_shared_pr_for_kb_and_two_proposal_versions(self):
        self.create()
        record, _ = self.f.helper.finish(self.f.helper.task(self.proposal.id), value=3)
        associated = prep.action_proposal_delivery(self.root, self.base, {
            'proposalId': record['id'], 'url': self.f.prs[0]['url']})
        self.assertTrue(associated['ok'], associated)
        ledger = prs.load_ledger(self.root)
        ledger['prs']['existing-kb-draft'] = {k: ledger['tracked_prs'][self.key][k]
            for k in ['platform', 'repo', 'number', 'url', 'state']}
        ledger['prs']['existing-kb-draft']['url'] = 'http://github.com/TEAM/PROJECT/pull/1?ignored=1'
        prs.save_ledger(self.root, ledger)
        adapter = prs.find_adapter(prs.load_adapters(), 'github')
        with mock.patch.object(prs, 'exec_check', return_value=adapter['module'].details(self.f.prs[0])) as query:
            result = prs.refresh_records(self.root)
        self.assertTrue(result['ok'], result)
        self.assertEqual(query.call_count, 1)
        self.assertEqual(set(result['ledger']['prs']), {'existing-kb-draft'})
        self.assertEqual(len(result['ledger']['tracked_prs'][self.key]['references']), 2)
        assessments = result['ledger']['tracked_prs'][self.key]['assessments']
        self.assertTrue(assessments[str(self.base.resolve()) + '#' + self.proposal.id]['match'])
        self.assertFalse(assessments[str(self.base.resolve()) + '#' + record['id']]['match'])

    def test_missing_platform_version_is_unknown_not_previous_confirmation(self):
        self.create(validated=True)
        self.assertTrue(self.refresh(prKey=self.key)['match'])
        with mock.patch.object(prs, 'exec_check', return_value={'state': 'open'}):
            item = self.refresh(prKey=self.key)
        self.assertIsNone(item['match'])
        self.assertIsNone(item['validation_applicable'])
        self.assertTrue(item['artifact_error'])
        self.assertIsNone(item['draft'])
        self.assertIsNone(item['ci'])

    def test_actual_merge_keeps_artifact_match_and_changes_only_validation_base(self):
        self.create(validated=True)
        self.assertTrue(self.refresh(prKey=self.key)['match'])
        head = self.f.prs[0]['headRefOid']
        self.f.advance()
        git(self.root, 'merge', '--no-ff', '-m', 'merge delivered PR', head)
        self.f.prs[0].update(state='MERGED', baseRefOid=commit_rev(self.root, 'HEAD'))
        item = self.refresh(prKey=self.key)
        self.assertEqual(item['state'], 'merged')
        self.assertTrue(item['match'])
        self.assertFalse(item['validation_applicable'])
        self.assertEqual(item['head_sha'], head)

    def test_target_returning_to_original_base_does_not_validate_extra_head_contents(self):
        self.f.advance()
        # The experiment applies only to the fixed original tree, not the later README change.
        self.create(validated=True)
        self.f.prs[0]['baseRefOid'] = self.proposal.artifact['base_rev']
        item = self.refresh(prKey=self.key)
        self.assertFalse(item['match'])
        self.assertFalse(item['validation_applicable'])

    def test_git_timeout_keeps_platform_result_and_records_unknown_comparison(self):
        self.create()
        original_git = delivery.git
        def timed_out(root, *args, **kwargs):
            if args[0] == 'merge-base':
                raise subprocess.TimeoutExpired('git merge-base', 1)
            return original_git(root, *args, **kwargs)
        with mock.patch.object(delivery, 'git', side_effect=timed_out):
            item = self.refresh(prKey=self.key)
        self.assertEqual(item['state'], 'open')
        self.assertIsNone(item['match'])
        self.assertTrue(item['artifact_error'])

    def test_unavailable_commit_does_not_reuse_old_validation(self):
        self.create(validated=True)
        self.f.prs[0]['headRefOid'] = 'f' * 40
        item = self.refresh(prKey=self.key)
        self.assertIsNone(item['match'])
        self.assertIsNone(item['validation_applicable'])
        self.assertTrue(item['artifact_error'])

    def test_missing_commits_without_unique_local_remote_do_not_fabricate_url(self):
        self.create()
        git(self.root, 'remote', 'remove', 'fork')
        self.f.prs[0]['headRefOid'] = 'f' * 40
        item = self.refresh(prKey=self.key)
        self.assertEqual(item['state'], 'open')
        self.assertIsNone(item['match'])
        self.assertIsNone(item['validation_applicable'])
        self.assertIn('唯一匹配', item['artifact_error'])

    def test_tracking_source_uses_explicit_or_unique_remote_without_path_guessing(self):
        git(self.root, 'remote', 'add', 'company',
            'ssh://git@gitlab.example.com:2222/team/sub/project.git')
        entry = {'url': 'https://gitlab.example.com/team/sub/project/-/merge_requests/7',
                 'repo': 'team/sub/project'}
        self.assertEqual(delivery._tracking_source(self.root, entry), 'company')
        self.assertEqual(delivery._tracking_source(self.root, dict(entry, remote='fork')), 'fork')
        git(self.root, 'remote', 'add', 'company-https',
            'https://gitlab.example.com/team/sub/project.git')
        self.assertEqual(delivery._tracking_source(self.root, entry), '')
        self.assertEqual(delivery._tracking_source(self.root, {
            'url': 'https://gitlab.example.com/team/sub/project/-/merge_requests/7',
            'repo': 'team/other'}), '')


if __name__ == '__main__':
    unittest.main()
