"""真实 Session 完成后自动生成结果和候选读取，不手拼候选记录。"""
import copy
import json
import subprocess
import sys
from pathlib import Path
import unittest
from unittest import mock
from tests.self_evolution import test_workspace_package_lifecycle as fixtures
from evolve.workspace import package, package_lifecycle as lifecycle
from evolve.workspace.execution import execute
from evolve.workspace.changes import build_view, node_detail, diff_view


class ExecutionTest(fixtures.PackageLifecycleTest):
    test_full_lifecycle = None
    test_tampered_seed_is_inconsistent = None
    test_crlf_only_migration_preserves_original = None

    def test_handwritten_done_resume_is_not_execution(self):
        from evolve.experiment_session import init_session
        built = package.build_package(self.ws, self.draft)
        run = lifecycle.rerun_plan(self.ws, built['id'])
        directory = Path(run['packagePath'])
        state = init_session(str(directory / 'experiment.yaml'), run_id=run['runId'], root=str(self.ws.root)).to_dict()
        state.update(phase='done', arm_index=len(state['spec']['arms']))
        (directory / 'state.json').write_text(json.dumps(state), encoding='utf-8')
        (directory / 'actions.json').write_text('[]', encoding='utf-8')
        with self.assertRaises(Exception) as error:
            execute(self.ws, run_id=run['runId'])
        self.assertEqual(error.exception.code, 'E_EXECUTION_EVIDENCE')

    def test_sequential_result_compares_original_frozen_seed(self):
        import yaml
        for sid in ('L-1', 'L-2'):
            path = self.ws.sample_store().path_for(sid)
            sample = yaml.safe_load(path.read_text(encoding='utf-8'))
            sample['input']['functional'] = {'schema': 'rsi-functional-count-v1', 'requiredGeneration': 3}
            path.write_text(yaml.safe_dump(sample), encoding='utf-8')
        draft = copy.deepcopy(self.draft)
        draft['composition'] = 'sequential'
        draft['arms'] = [{'name': name, 'loop': 'gepa', 'params': {'population': 4},
                          'budget': {'target_runs': 20}} for name in ('A', 'B')]
        built = package.build_package(self.ws, draft)
        self.assertTrue(built['ready'], built['blocking'])
        completed = execute(self.ws, built['id'])
        arms = completed['result']['arms']
        self.assertEqual(arms[1]['loop_state']['candidates'][0]['skill'], arms[0]['best_skill'])
        payload = json.loads(Path(completed['runPath'], 'results.json').read_text(encoding='utf-8'))
        self.assertEqual(payload['experiment']['baseline']['score'], 0)
        self.assertEqual(payload['experiment']['candidate']['score'], 1)

    def test_complete_run_tree_and_rerun(self):
        for sid, threshold in [('L-1', 3), ('L-2', 7)]:
            p = self.ws.sample_store().path_for(sid)
            import yaml
            data = yaml.safe_load(p.read_text(encoding='utf-8'))
            data['input']['functional'] = {'schema': 'rsi-functional-count-v1', 'requiredGeneration': threshold}
            p.write_text(yaml.safe_dump(data), encoding='utf-8')
        draft = copy.deepcopy(self.draft)
        draft['evalRole'] = 'dev'
        draft['samples']['dev'] = []
        for sid, threshold in [('I-1', 3), ('I-2', 7)]:
            self.ws.sample_store().new(id=sid, object_type='diagnosis', source='review-independent/' + sid, purpose='evaluation', input={'title': sid, 'phenomenon': 'functional', 'functional': {'schema': 'rsi-functional-count-v1', 'requiredGeneration': threshold}}, expected={'resolution': 'functional'})
            draft['samples']['dev'].append(sid)
        draft['arms'] = [{'name': name, 'loop': 'gepa', 'params': {'population': pop},
                          'budget': {'target_runs': 40}} for name, pop in [('A', 4), ('B', 8)]]
        built = package.build_package(self.ws, draft)
        self.assertTrue(built['ready'], built['blocking'])
        command = [sys.executable, str(self.ws.root / 'scripts/rsi_workspace.py'), 'run',
                   '--package', built['id'], '--driver', 'functional', '--json',
                   '--root', str(self.ws.root), '--base', str(self.ws.base)]
        completed = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        first = json.loads(completed.stdout)
        self.assertIn(str(self.ws.base), built['agentTask'])
        self.assertTrue(first['result']['done'])
        self.assertEqual([len(a['loop_state']['candidates']) for a in first['result']['arms']], [4, 8])
        view = build_view(self.ws, first['experimentId'])
        native = [n for r in view['runs'] for n in r['nodes'] if n['nativeKind'] == 'gepa_candidate']
        self.assertEqual(len(native), 12)
        self.assertEqual(len({n['nodeId'] for n in native}), 12)
        node = next(n for n in native if n['arm'] == 'B' and n['nativeId'] == 'c2')
        detail = node_detail(self.ws, node['nodeId'], first['experimentId'])
        self.assertEqual(detail['parent']['nativeId'], 'c1')
        self.assertIn('RSI-FUNCTIONAL-STEP', json.dumps(diff_view(self.ws, node['nodeId'], against='parent', experiment_id=first['experimentId'])))
        second = execute(self.ws, built['id'])
        self.assertNotEqual(first['runId'], second['runId'])
        self.assertNotEqual(first['experimentId'], second['experimentId'])
        self.assertEqual(lifecycle.inspect_package(self.ws, built['id'])['integrity']['status'], 'reproducible')
        payload = json.loads(Path(first['runPath'], 'results.json').read_text(encoding='utf-8'))
        self.assertTrue(package.record_result(self.ws, payload, origin='execution', package_id=built['id'])['reused'])
        repeated = execute(self.ws, run_id=first['runId'])
        self.assertTrue(repeated['reused'])
        self.assertEqual(repeated['experimentId'], first['experimentId'])
        import yaml
        from evolve.workspace.execution import verify_run
        from evolve.workspace.integrity import file_sha
        meta_path = Path(first['runPath'], 'run.yaml')
        original_meta = yaml.safe_load(meta_path.read_text(encoding='utf-8'))
        result_path = Path(first['runPath'], 'results.json')
        for field, value in [('algorithm', 'fake'), ('target_component', 'skills/ask/SKILL.md'),
                             ('budget', {'fake': {'tokens': 99999}})]:
            fake = copy.deepcopy(payload)
            fake['experiment'][field] = value
            result_path.write_text(json.dumps(fake), encoding='utf-8')
            meta = copy.deepcopy(original_meta)
            meta['resultDigest'] = package._record_digest(fake)
            meta['evidence']['results.json'] = file_sha(result_path)
            meta_path.write_text(yaml.safe_dump(meta), encoding='utf-8')
            with self.assertRaises(Exception) as error:
                verify_run(self.ws, first['runId'], built['id'], built['manifest']['digest'], fake)
            self.assertEqual(error.exception.code, 'E_EXECUTION_EVIDENCE')
        result_path.write_text(json.dumps(payload), encoding='utf-8')
        original_meta['evidence']['results.json'] = file_sha(result_path)
        meta_path.write_text(yaml.safe_dump(original_meta), encoding='utf-8')
        state_path = Path(first['runPath'], 'state.json')
        state = json.loads(state_path.read_text(encoding='utf-8'))
        state['arm_results'][0]['best_skill'] = 'handwritten replacement'
        state_path.write_text(json.dumps(state), encoding='utf-8')
        with self.assertRaises(Exception) as error:
            execute(self.ws, run_id=first['runId'])
        self.assertEqual(error.exception.code, 'E_EXECUTION_EVIDENCE')
