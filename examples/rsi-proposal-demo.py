#!/usr/bin/env python3
"""Run a real Git-backed cache proposal in an isolated demo repository.

python examples/rsi-proposal-demo.py --output <new-directory>
No remote is configured and no PR is created.
"""
import argparse
import json
from pathlib import Path
import platform
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from evolve.candidate import git
from evolve.store import RSIStore
import rsi_prep as prep

BASE = "calls = 0\ndef fetch(key):\n    global calls\n    calls += 1\n    return 'data:' + key\n"
CACHED = "from functools import lru_cache\n" + BASE.replace("def fetch(key):", "@lru_cache(maxsize=8)\ndef fetch(key):")
RUNNER = r'''import json, os
from pathlib import Path
import scripts.src_fetch as fetcher
value = fetcher.fetch('same')
assert fetcher.fetch('same') == value == 'data:same'
score = int(fetcher.calls == 1)
sid, arm = os.environ['SLEUTH_SHORT_ID'], os.environ['SLEUTH_ARM']
Path(os.environ['SLEUTH_TRACE']).write_text(json.dumps({
    'session_id': sid, 'model': 'python-standard-library', 'trace': [],
    'actual_loader_calls': fetcher.calls}), encoding='utf-8')
Path(os.environ['SLEUTH_OUT']).write_text(str(fetcher.calls), encoding='utf-8')
judge = Path(os.environ['SLEUTH_OUTPUT']) / 'judge.json'
data = json.loads(judge.read_text(encoding='utf-8')) if judge.exists() else {
    'baseline': {}, 'candidate': {}, 'meta': {'agent': 'actual-cache-execution', 'calibration': {'passed': True}}}
data[arm][sid] = score
judge.write_text(json.dumps(data), encoding='utf-8')
'''


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode('utf-8'))
    return path


def run(output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    repo = output / 'repo'
    repo.mkdir()
    git(repo, 'init', '-q')
    git(repo, 'config', 'user.name', 'Proposal demo')
    git(repo, 'config', 'user.email', 'demo@example.invalid')
    git(repo, 'config', 'core.autocrlf', 'false')
    write(repo, '.gitignore', '__pycache__/\n.s2-replay/\n')
    write(repo, 'scripts/src_fetch.py', BASE)
    write(repo, 'eval/holdout.yaml', 'entries: []\n')
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'baseline cache implementation')
    base = repo / '.s2-replay/evolve'
    task = prep.action_proposal_task(repo, base, {
        'name': 'Reuse identical source fetches', 'requirement': 'Cache identical keys; loader should run once',
        'target': 'tooling', 'component': 'tooling.source_fetch'})
    if not task['ok']:
        raise RuntimeError(task)
    work = Path(task['task']['workspace'])
    write(work, 'scripts/src_fetch.py', CACHED)
    write(work, 'tests/test_src_fetch.py', "import unittest\nfrom scripts import src_fetch as m\nclass CacheTest(unittest.TestCase):\n    def test_reuse(self):\n        self.assertEqual(m.fetch('same'), m.fetch('same'))\n        self.assertEqual(m.calls, 1)\n")
    write(Path(task['outputPath']).parent, 'proposal.json', json.dumps({
        'summary': 'Reuse source data for repeated identical keys',
        'expected': 'Loader calls: 2 to 1 for two identical fetches',
        'risk': 'Data may become stale; the demo only caches immutable keys',
        'rollback': 'Restore the pinned baseline', 'evidence': ['Repeated-key reproduction']}))
    imported = prep.action_proposal_import(repo, base, {'taskId': task['taskId']})
    if not imported['ok']:
        raise RuntimeError(imported)
    proposal_id = imported['proposalId']
    ids = []
    for n in range(4):
        sample_id = 'S-' + str(1000 + n)
        ids.append(sample_id)
        write(base, 'samples/' + sample_id + '.yaml', json.dumps({
            'id': sample_id, 'status': 'active', 'object_type': 'diagnosis', 'origin': 'field',
            'purpose': 'evaluation', 'source': 'local/cache-demo/' + str(n),
            'provenance': {'sanitized': True, 'extraction': 'manual', 'trigger': 'manual_case', 'confidence': 'maintainer-reviewed'},
            'input': {'title': 'Repeated immutable key'}, 'expected': {'resolution': 'One loader call'}}))
    write(repo, 'demo-policy.yaml', 'samples:\n  field_eval: 4\n')
    package = prep.action_validation_package(repo, base, {
        'proposalId': proposal_id, 'samples': ids,
        'runner': json.dumps([sys.executable, '-c', RUNNER]),
        'policy': str(repo / 'demo-policy.yaml'), 'id': 'cache-check',
        'model': 'Python ' + platform.python_version(), 'environment': platform.platform(),
        'acceptance': 'At most one loader call for a repeated immutable key', 'repetitions': 2})
    if not package['ok']:
        raise RuntimeError(package)
    # Each generated command uses its own output; runner writes one judge per repeat.
    for command in package['command'].splitlines():
        shell = ['pwsh', '-NoProfile', '-Command', command] if sys.platform.startswith('win') else ['sh', '-c', command]
        subprocess.run(shell, cwd=ROOT, check=True)
    exported = prep.action_proposal_export(repo, base, {'proposalId': proposal_id})
    if not exported['ok']:
        raise RuntimeError(exported)
    result = {'repo': str(repo), 'base': str(base), 'proposalId': proposal_id,
              'experiments': len(RSIStore(base).read('experiment')), 'delivery': exported}
    write(output, 'result.json', json.dumps(result, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    run(parser.parse_args().output)
