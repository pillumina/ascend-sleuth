"""执行包完整性回归；所有生成数据在临时目录中。"""
import copy
import hashlib
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
import yaml

from tests.self_evolution import test_workspace_package_lifecycle as fixtures
from evolve.workspace import package, package_lifecycle as lifecycle


class IntegrityTest(fixtures.PackageLifecycleTest):
    # 仅复用准备材料，不继承旧的生命周期断言。
    test_full_lifecycle = None
    test_tampered_seed_is_inconsistent = None
    test_crlf_only_migration_preserves_original = None

    def test_arms_identity_and_concurrent_reuse(self):
        draft = copy.deepcopy(self.draft)
        draft['arms'] = [{'name': 'A', 'loop': 'gepa', 'params': {'population': 4}}]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: package.build_package(self.ws, draft), range(4)))
        self.assertEqual(len({x['id'] for x in results}), 1)
        draft['arms'][0]['params']['population'] = 8
        changed = package.build_package(self.ws, draft)
        self.assertNotEqual(changed['id'], results[0]['id'])
        self.assertEqual(changed['manifest']['experimentSpec']['arms'][0]['params']['population'], 8)

    def test_executable_tamper_rejected(self):
        built = package.build_package(self.ws, self.draft)
        Path(built['path'], 'experiment.yaml').write_text('id: changed', encoding='utf-8')
        self.assertEqual(lifecycle.inspect_package(self.ws, built['id'])['integrity']['status'], 'inconsistent')
        with self.assertRaises(Exception):
            lifecycle.rerun_plan(self.ws, built['id'])
        with self.assertRaises(Exception):
            package.verify_package(self.ws, built['id'])

    def test_restore_uses_frozen_content_and_diff(self):
        built = package.build_package(self.ws, self.draft)
        frozen = Path(built['path'], 'seed/candidate.md').read_text(encoding='utf-8')
        restored = lifecycle.restore_draft(self.ws, built['id'])['draft']
        self.assertEqual(restored['seed']['kind'], 'inline')
        self.assertEqual(restored['seed']['text'], frozen)
        diff = lifecycle.derive_draft(self.ws, built['id'], {'override.params.population': 8})['draftDiff']
        self.assertEqual(diff[0]['after'], 8)
        self.assertTrue(diff[0]['changed'])

    def test_no_unexecuted_record(self):
        built = package.build_package(self.ws, self.draft)
        with self.assertRaises(Exception) as error:
            package.record_result(self.ws, {'runId': 'never'}, origin='execution', package_id=built['id'])
        self.assertEqual(error.exception.code, 'E_EXECUTION_EVIDENCE')

    def test_unlisted_and_missing_seed_do_not_restore_live_source(self):
        built = package.build_package(self.ws, self.draft)
        extra = Path(built['path'], 'seed/candidate.aaa')
        extra.write_text('injected', encoding='utf-8')
        with self.assertRaises(Exception):
            lifecycle.restore_draft(self.ws, built['id'])
        extra.unlink()
        extra = Path(built['path'], 'seed/package.yaml')
        extra.write_text('nested manifest injection', encoding='utf-8')
        with self.assertRaises(Exception):
            lifecycle.restore_draft(self.ws, built['id'])
        extra.unlink()
        Path(built['path'], 'seed/candidate.md').unlink()
        with self.assertRaises(Exception):
            lifecycle.restore_draft(self.ws, built['id'])

    def test_entry_dependencies_are_bound(self):
        from evolve.workspace.integrity import dependencies
        files = dependencies(self.ws.root)
        for name in ('scripts/evolve.py', 'scripts/rsi_workspace.py', 'scripts/_cli.py', 'scripts/_fs.py'):
            self.assertIn(name, files)

    def test_derived_shared_seed_and_explicit_samples(self):
        built = package.build_package(self.ws, self.draft)
        derived = lifecycle.build_derived(self.ws, built['id'], {'override.seed': 8})
        spec = derived['manifest']['experimentSpec']
        self.assertTrue(derived['ready'], derived['blocking'])
        self.assertEqual(spec['seed'], 8)
        self.assertTrue(all(a['params']['seed'] == 8 for a in spec['arms'] if 'seed' in a['params']))
        self.assertNotIn('seed', next(a['params'] for a in spec['arms'] if a['loop'] == 'baseline'))
        with self.assertRaises(Exception) as error:
            lifecycle.build_derived(self.ws, built['id'], {'samples.eval': []})
        self.assertEqual(error.exception.code, 'E_ARGS')

    def test_zip_manifest_id_cannot_escape(self):
        import zipfile
        from evolve.workspace.integrity import digest
        built = package.build_package(self.ws, self.draft)
        raw = copy.deepcopy(built['manifest'])
        raw['id'] = '../../escape'
        raw['digest'] = digest({k: v for k, v in raw.items() if k != 'digest'})
        body = yaml.safe_dump(raw).encode()
        archive = Path(self.temp.name, 'bad.zip')
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('package.yaml', body)
            z.writestr('export.yaml', yaml.safe_dump({'files': [{'path': 'package.yaml', 'sha256': hashlib.sha256(body).hexdigest()}]}))
        with self.assertRaises(Exception):
            lifecycle.import_package(self.ws, str(archive))
        self.assertEqual(list(self.ws.base.glob('escape*')), [])

    def test_zip_case_alias_rejected_before_extraction(self):
        import zipfile
        archive = Path(self.temp.name, 'alias.zip')
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('package.yaml', 'a')
            z.writestr('PACKAGE.yaml', 'b')
        with self.assertRaises(Exception) as error:
            lifecycle.import_package(self.ws, str(archive))
        self.assertEqual(error.exception.code, 'E_EXPORT')

    def test_atomic_replace_retries_transient_reader(self):
        from unittest import mock
        from evolve.workspace.context import write_text_atomic
        path = Path(self.temp.name, 'record.json')
        replace = Path.replace
        calls = []
        def flaky(source, destination):
            calls.append(source)
            if len(calls) == 1:
                raise PermissionError('reader holds Windows handle')
            return replace(source, destination)
        with mock.patch.object(Path, 'replace', flaky):
            write_text_atomic(path, 'complete')
        self.assertEqual(path.read_text(encoding='utf-8'), 'complete')
        self.assertEqual(len(calls), 2)
        self.assertEqual(list(path.parent.glob('record.json.*.tmp')), [])

    def test_staging_and_alias_directories_cannot_be_run(self):
        import shutil
        built = package.build_package(self.ws, self.draft)
        parent = Path(built['path']).parent
        for alias in ('.import-test', '.build-test', 'valid-alias'):
            shutil.copytree(built['path'], parent / alias)
            with self.assertRaises(Exception):
                lifecycle.rerun_plan(self.ws, alias)
            with self.assertRaises(Exception):
                package.verify_package(self.ws, alias)
        listed = lifecycle.scan_packages(self.ws)['packages']
        self.assertFalse(any(p['packageId'].startswith('.') for p in listed))
        self.assertEqual(next(p for p in listed if p['packageId'] == 'valid-alias')['integrity']['status'], 'inconsistent')

    def test_maximum_draft_id_remains_readable_restorable_and_exportable(self):
        draft = copy.deepcopy(self.draft)
        draft['id'] = 'a' * 81
        built = package.build_package(self.ws, draft)
        self.assertEqual(len(built['id']), 90)
        self.assertEqual(lifecycle.inspect_package(self.ws, built['id'])['integrity']['status'], 'reproducible')
        self.assertIn(built['id'], [p['packageId'] for p in lifecycle.scan_packages(self.ws)['packages']])
        restored = lifecycle.restore_draft(self.ws, built['id'])['draft']
        self.assertTrue(package.NAME_RE.fullmatch(restored['id']))
        self.assertTrue(package.build_package(self.ws, restored)['ready'])
        self.assertEqual(lifecycle.rerun_plan(self.ws, built['id'])['parentPackageId'], built['id'])
        archive = Path(self.temp.name, 'long.zip')
        lifecycle.export_package(self.ws, built['id'], str(archive))
        imported = lifecycle.import_package(self.ws, str(archive))
        self.assertEqual(imported['integrity']['status'], 'reproducible')

    def test_bounded_migration_id_preserves_each_parent(self):
        import re
        from unittest import mock
        from evolve.workspace import package_migrate
        parents = []
        for prefix in ('first', 'other'):
            draft = copy.deepcopy(self.draft)
            draft['id'] = prefix + 'a' * 28
            built = package.build_package(self.ws, draft)
            seed = Path(built['path'], 'seed/candidate.md')
            seed.write_bytes(seed.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
            parents.append(built['id'])
        # Exercise the real fallback with a smaller component limit, keeping
        # temporary absolute paths portable on Windows without long-path setup.
        with mock.patch.object(package, 'PACKAGE_ID_RE', re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,49}$')):
            migrated = [package_migrate.migrate(self.ws, parent, apply=True) for parent in parents]
            self.assertEqual(len({item['packageId'] for item in migrated}), 2)
            for parent, item in zip(parents, migrated):
                self.assertTrue(item['applied'])
                self.assertEqual(item['parentPackageId'], parent)
                self.assertEqual(lifecycle.inspect_package(self.ws, item['packageId'])['provenance']['parentPackageId'], parent)
                self.assertEqual(item['integrity']['status'], 'reproducible')
