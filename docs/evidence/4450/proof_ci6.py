#!/usr/bin/env python3
import ast
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
EXPECTED_COUNTS = {
    'kernel/live-rig/test_heads.py': 18,
    'kernel/live-rig/test_rig.py': 20,
    'kernel/live-rig/test_receipt.py': 45,
    'tools/install/tests/init/test_init.py': 23,
    'tools/install/tests/skills-linked-config/test_linked_config.py': 53,
    'tools/install/test_install.py': 18,
    'tools/install/tests/installed-contracts/test_installed_contracts.py': 6,
}
HTTP_FILES = (
    'tools/install/tests/installer/test_installer.py',
    'tools/install/tests/public-release-security/baseline/test_baseline.py',
    'tools/install/tests/public-release-security/test_candidate.py',
    'tools/install/access/test_access.py',
    'tools/install/drivers/test_fetch.py',
    'tools/install/tests/journey/test_journey.py',
)
PARALLEL_FILES = (
    'kernel/live-rig/test_heads.py',
    'kernel/live-rig/test_rig.py',
    'kernel/live-rig/test_receipt.py',
    'tools/install/test_install.py',
    'tools/install/tests/installed-contracts/test_installed_contracts.py',
)


def load_mod(rel_path):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location('probe_' + path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ProofCI6(unittest.TestCase):
    def test_live_rig_gh_wrappers_sync_tracker_and_hold_deterministically(self):
        cases = (
            ('kernel/live-rig/test_rig.py', 'Rig', {'RIG_GH_REPO': 'example/repo', 'RIG_GH_TICKET': '7', 'RIG_GH_LOGIN': 'example-login'}),
            ('kernel/live-rig/test_heads.py', 'Heads', {'HEADS_KIT_REPO': 'example/repo', 'HEADS_KIT_TICKET': '7', 'HEADS_GH_LOGIN': 'example-login'}),
        )
        for rel, cls_name, extra in cases:
            with self.subTest(suite=rel):
                mod = load_mod(rel)
                cls = getattr(mod, cls_name)
                self.assertTrue(hasattr(cls, 'write_gh_wrapper'), f'{rel} lacks write_gh_wrapper')
                with tempfile.TemporaryDirectory(prefix='openwiz-ci6-gh-') as tmp:
                    base = Path(tmp)
                    gh_path = cls.write_gh_wrapper(str(base))
                    tracker, state_dir = base / 'tracker.json', base / 'state'
                    state_dir.mkdir()
                    note1 = {'id': 1, 'author': 'example-bot[bot]', 'updated_at': '2030-01-02T03:04:05Z', 'body': 'one'}
                    note2 = {'id': 2, 'author': 'example-bot[bot]', 'updated_at': '2030-01-02T03:04:06Z', 'body': 'two'}
                    tracker.write_text(json.dumps({'record_authors': ['example-bot[bot]'], 'comments': [note1]}))
                    old_ns = tracker.stat().st_mtime_ns - 500_000_000
                    os.utime(tracker, ns=(old_ns, old_ns))
                    (state_dir / 'run-aabbccddeeff.json').write_text(json.dumps({'stopped': False, 'turns': [{'supervisor': 1}]}))

                    def writer():
                        time.sleep(0.05)
                        p = base / 'tracker.tmp'
                        p.write_text(json.dumps({'record_authors': ['example-bot[bot]'], 'comments': [note1, note2]}))
                        os.replace(p, tracker)

                    t = threading.Thread(target=writer)
                    t.start()
                    env = dict(os.environ, KIT_TRACKER=str(tracker), OPENWIZ_TEMPLATE_STATE=str(state_dir),
                               RIG_GH_LOG=str(base / 'gh.log'), HEADS_GH_LOG=str(base / 'gh.log'),
                               HEADS_GH_STATE=str(base), **extra)
                    proc = subprocess.run([sys.executable, '-I', gh_path, 'api', 'graphql', '-f', 'query=comments',
                                           '-f', 'owner=example', '-f', 'name=repo', '-F', 'number=7'],
                                          env=env, capture_output=True, text=True, timeout=30)
                    t.join(timeout=5)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    nodes = json.loads(proc.stdout)['data']['repository']['issue']['comments']['nodes']
                    self.assertEqual([n['databaseId'] for n in nodes], [1, 2])

    def test_installer_http_servers_pass_fast_poll_interval(self):
        for rel in HTTP_FILES:
            with self.subTest(file=rel):
                tree = ast.parse((ROOT / rel).read_text(encoding='utf-8'))
                calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and any(
                    kw.arg == 'target' and isinstance(kw.value, ast.Attribute) and kw.value.attr == 'serve_forever'
                    for kw in n.keywords)]
                self.assertTrue(calls, rel)
                for call in calls:
                    kw_node = next((kw.value for kw in call.keywords if kw.arg == 'kwargs'), None)
                    self.assertIsInstance(kw_node, ast.Dict, rel)
                    pairs = {ast.literal_eval(k): ast.literal_eval(v) for k, v in zip(kw_node.keys, kw_node.values)}
                    self.assertLessEqual(pairs.get('poll_interval', 1.0), 0.05, rel)

    def test_init_suite_uses_in_process_runner_and_keeps_cli_subprocess_check(self):
        source = (ROOT / 'tools/install/tests/init/test_init.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        init_cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Init')
        init_fn = next(n for n in init_cls.body if isinstance(n, ast.FunctionDef) and n.name == 'init')
        self.assertIn('via_subprocess', [a.arg for a in init_fn.args.args + init_fn.args.kwonlyargs])
        self.assertTrue('via_subprocess=True' in source, 'missing CLI subprocess check')

    def test_parallel_suites_use_bounded_executors_and_preserve_exact_test_counts(self):
        for rel in PARALLEL_FILES:
            with self.subTest(parallel=rel):
                self.assertTrue('ThreadPoolExecutor' in (ROOT / rel).read_text(encoding='utf-8'), rel)
        loader = unittest.defaultTestLoader
        for rel, expected in EXPECTED_COUNTS.items():
            with self.subTest(counts=rel):
                mod = load_mod(rel)
                suite = loader.loadTestsFromModule(mod)
                if hasattr(mod, 'load_tests'):
                    suite = mod.load_tests(loader, suite, None)
                self.assertEqual(suite.countTestCases(), expected)


if __name__ == '__main__':
    unittest.main(verbosity=2)
