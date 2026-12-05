"""真实 Session 完成后自动生成结果和候选读取，不手拼候选记录。"""
import copy
import json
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
        first = execute(self.ws, built['id'])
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
