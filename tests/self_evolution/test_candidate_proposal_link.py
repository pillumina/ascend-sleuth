"""Candidate origins stay in search storage; proposals bind them to real Git artifacts."""
import copy
import json
from pathlib import Path
import unittest

from tests.self_evolution import test_proposal_git as fixture
from evolve.proposal_engine import bind_candidate_source, proposal_from_record, proposal_candidate
from evolve.store import RSIStore, sha256_text
import rsi_prep as prep
import rsi_observatory as view


class CandidateLinkTest(unittest.TestCase):
    setUp = fixture.GitProposalTest.setUp
    write = fixture.GitProposalTest.write
    finish = fixture.GitProposalTest.finish
    task = fixture.GitProposalTest.task

    def search(self):
        self.text = '优先复用缓存，返回正确值。\n    保留缩进。\n'
        self.experiment_id = 'EX-origin'
        self.run_id = 'EX-origin/gepa'
        self.search_data = {
            'target': 'tooling', 'component': 'tooling.source_fetch',
            'source_revision': self.base_rev,
            'rounds': [{'run_id': self.run_id, 'loop': 'gepa', 'algorithm_version': 'v1'}],
            'candidates': [{'candidate_id': 'c1', 'run_id': self.run_id, 'arm': 'gepa',
                'text_digest': sha256_text(self.text), 'mean_score': 0.75, 'scores': {'S-1': 0.75}}]}
        event = RSIStore(self.base).record_search(self.search_data,
            experiment_id=self.experiment_id, run_id=self.experiment_id + '/search')
        self.source = {'experiment_id': self.experiment_id, 'run_id': self.run_id,
            'candidate_id': 'c1', 'text_digest': sha256_text(self.text), 'search_event_id': event['event_id']}
        self.state = {'arm_results': [
            {'arm': 'gepa', 'run_id': self.run_id, 'candidates': [{'id': 'c1', 'text': self.text}]},
            {'arm': 'other', 'run_id': 'EX-origin/other', 'candidates': [{'id': 'c1', 'text': '另一条原文'}]}]}
        self.state_path = self.write(self.base, 'workspace/prep/EX-origin/state.json',
                                    json.dumps(self.state, ensure_ascii=False))
        return prep._candidate_query(self.source)

    def test_search_to_actual_patch_and_reverse_lookup(self):
        query = self.search()
        candidate = prep.action_candidate_read(self.root, self.base, query)
        self.assertTrue(candidate['ok'], candidate)
        self.assertEqual(candidate['text'], self.text)
        task = prep.action_candidate_proposal(self.root, self.base, query)
        self.assertTrue(task['ok'], task)
        self.assertNotIn(self.text, json.dumps(task['task']))  # pointer, not another candidate store
        record, work = self.finish(task, multi=True)
        self.assertEqual(record['source']['text_digest'], sha256_text(self.text))
        for key, value in self.source.items():
            self.assertEqual(record['source'][key], value)
        self.assertNotIn('candidate', record)
        self.assertNotIn('scores', record)
        derived = proposal_candidate(proposal_from_record(record))
        self.assertEqual(derived['git_patch'], record['artifact']['diff'])
        self.assertIn('tests/test_src_fetch.py', derived['git_patch'])
        original = prep.action_proposal_candidate(self.root, self.base, {'proposalId': record['id']})
        self.assertTrue(original['ok'], original)
        self.assertEqual(original['text'], self.text)
        self.assertEqual(original['algorithm'], {'id': 'gepa', 'version': 'v1'})
        self.assertEqual(original['searchScore'], 0.75)
        self.assertEqual(original['searchScores'], {'S-1': 0.75})
        linked = prep.action_candidate_read(self.root, self.base, query)['linkedProposals']
        self.assertEqual([p['id'] for p in linked], [record['id']])
        rows = RSIStore(self.base).read()
        listing = view.search_row(next(r for r in rows if r['kind'] == 'experiment'), rows)
        self.assertEqual(listing['candidateRows'][0]['linkedProposals'], linked)
        # A fresh reader resolves the same recorded origin after restart.
        self.assertEqual(RSIStore(self.base).get_proposal(record['id']), record)
        exported = prep.action_proposal_export(self.root, self.base, {'proposalId': record['id']})
        self.assertTrue(exported['ok'], exported)
        self.assertEqual(Path(exported['patch']).read_bytes(), derived['git_patch'].encode('utf-8'))
        from argparse import Namespace
        from evolve.cli.experiment import _provenance
        provenance = _provenance(Namespace(root=str(self.root),
            source_experiment_id=self.experiment_id, source_run_id=self.run_id,
            source_candidate_id='c1', source_revision=None, actor=None, purpose=None),
            proposal_from_record(record), self.base)
        self.assertEqual(provenance['source_candidate_id'], 'c1')
        # The source is an optimization hint; validation uses the immutable patch, not hint text.
        self.assertNotIn(self.text, derived['git_patch'])


    def test_reject_replaced_text_and_forged_origin(self):
        query = self.search()
        bad = dict(query, textDigest='0' * 64)
        self.assertFalse(prep.action_candidate_proposal(self.root, self.base, bad)['ok'])
        self.assertFalse(prep.action_candidate_read(self.root, self.base, dict(query, arm='other'))['ok'])
        with self.assertRaises(ValueError):
            bind_candidate_source(RSIStore(self.base), self.source, 'skill', 'diagnose.routing_hints')
        task = prep.action_candidate_proposal(self.root, self.base, query)
        self.state['arm_results'][0]['candidates'][0]['text'] = '被替换的候选'
        self.state_path.write_text(json.dumps(self.state), encoding='utf-8')
        # Real files were edited, but the original candidate was replaced before import.
        self.write(Path(task['task']['workspace']), 'scripts/src_fetch.py', 'def fetch():\n    return 2\n')
        self.write(Path(task['outputPath']).parent, 'proposal.json', json.dumps({
            'summary': 'changed', 'expected': '2', 'risk': 'low', 'rollback': 'restore'}))
        result = prep.action_proposal_import(self.root, self.base, {'taskId': task['taskId']})
        self.assertFalse(result['ok'], result)
        self.assertEqual(result['reason'], 'digest_mismatch')
        self.assertEqual(RSIStore(self.base).read('proposal'), [])

    def test_reverse_lookup_never_substitutes_changed_or_missing_original(self):
        query = self.search()
        record, _ = self.finish(prep.action_candidate_proposal(self.root, self.base, query))
        self.state['arm_results'][0]['candidates'][0]['text'] = 'replaced'
        self.state_path.write_text(json.dumps(self.state), encoding='utf-8')
        result = prep.action_proposal_candidate(self.root, self.base, {'proposalId': record['id']})
        self.assertTrue(result['ok'])
        self.assertIsNone(result['text'])
        self.assertTrue(result['warning'])
        self.assertEqual(result['searchScore'], 0.75)
        self.state_path.unlink()
        missing = prep.action_proposal_candidate(self.root, self.base, {'proposalId': record['id']})
        self.assertIsNone(missing['text'])
        self.assertTrue(missing['warning'])
        self.assertEqual(RSIStore(self.base).get_proposal(record['id']), record)

    def test_ambiguous_search_requires_event_and_hash(self):
        self.search()
        # Imported historical searches can reuse run/candidate ids: pin the event too.
        other = copy.deepcopy(self.search_data)
        other['candidates'][0]['text_digest'] = sha256_text('other original')
        RSIStore(self.base).record_search(other, experiment_id=self.experiment_id, run_id='second-search')
        unpinned = dict(self.source)
        del unpinned['search_event_id']
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            bind_candidate_source(RSIStore(self.base), unpinned)
        pinned = bind_candidate_source(RSIStore(self.base), self.source)
        self.assertEqual(pinned['text_digest'], sha256_text(self.text))
        with self.assertRaisesRegex(ValueError, 'text_digest'):
            bind_candidate_source(RSIStore(self.base), {k: v for k, v in self.source.items() if k != 'text_digest'}, require_digest=True)
        with self.assertRaisesRegex(ValueError, 'must be given together'):
            bind_candidate_source(RSIStore(self.base), {'candidate_id': 'c1'})

    def test_archive_pins_event_before_registering_external_formal_record(self):
        query = self.search()
        record, _ = self.finish(prep.action_candidate_proposal(self.root, self.base, query))
        record = copy.deepcopy(record)
        record['id'] = 'P-import-' + record['id'].rsplit('-', 1)[-1]
        del record['source']['search_event_id']
        proposal = proposal_from_record(record)
        self.archive.append(proposal, root=self.root)
        stored = RSIStore(self.base).get_proposal(proposal.id)
        self.assertEqual(stored['source']['search_event_id'], self.source['search_event_id'])
        self.assertEqual(proposal.to_dict(), stored)

    def test_existing_gepa_state_and_best_only_result_are_read_without_algorithm_changes(self):
        from evolve.loops.gepa import AgentRsiSession
        self.search()
        loop = AgentRsiSession(seed_skill=self.text, samples=['S-1'], run_id=self.run_id)
        loop.candidates[0].id = 'c1'
        # Existing GEPA persistence uses skill, whereas its result uses text.
        state = {'spec': {'arms': [{'name': 'gepa'}]}, 'arm_index': 0, 'loop': loop.to_dict()}
        self.state_path.write_text(json.dumps(state), encoding='utf-8')
        result = prep.action_candidate_read(self.root, self.base, prep._candidate_query(self.source))
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['text'], self.text)
        state = {'arm_results': [{'arm': 'gepa', 'best_id': 'c1', 'best_skill': self.text}]}
        self.state_path.write_text(json.dumps(state), encoding='utf-8')
        self.assertTrue(prep.action_candidate_read(self.root, self.base, prep._candidate_query(self.source))['ok'])

    def test_source_without_candidate_reference_returns_business_error(self):
        for source in ({'kind': 'manual'}, {'kind': 'algorithm'}):
            result = prep.action_proposal_task(self.root, self.base, {
                'name': 'Invalid source', 'requirement': 'Use cache', 'target': 'tooling',
                'component': 'tooling.source_fetch', 'source': source})
            self.assertFalse(result['ok'], result)
            self.assertTrue(result['errors'])

    def test_fork_keeps_search_identity_but_manual_has_no_search_candidate(self):
        query = self.search()
        fork = prep.action_candidate_fork(self.root, self.base, query)
        self.assertTrue(fork['ok'], fork)
        self.assertEqual(fork['draftPatch']['seed']['text'], self.text)
        self.assertEqual(fork['draftPatch']['parentCandidate']['runId'], self.run_id)
        record, _ = self.finish(self.task())
        result = prep.action_proposal_candidate(self.root, self.base, {'proposalId': record['id']})
        self.assertTrue(result['ok'], result)
        self.assertIsNone(result['source'])
        self.assertEqual(record['source']['kind'], 'manual')


if __name__ == '__main__':
    unittest.main()
