#!/usr/bin/env python3
from datetime import datetime, timezone
import json
import os
import runpy
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
DRIVER = os.path.join(HERE, 'driver')
FAKE_USAGE = os.path.join(HERE, 'fixtures', 'usage')
USAGE_CHECK = os.path.join(ROOT, 'kernel', 'driver-kit', 'usage_check.py')
SCHEMA_PATH = os.path.join(ROOT, 'contracts', 'usage.v1.schema.json')
VALIDATOR_PATH = os.path.join(ROOT, 'contracts', 'fixtures', 'settings', 'test_fixtures.py')

with open(SCHEMA_PATH, encoding='utf-8') as _f:
    SCHEMA = json.load(_f)
ERRORS = runpy.run_path(VALIDATOR_PATH)['errors']
TOKEN = 'gh' + 'p_' + 'Synthetic0Usage0Test' * 2 + '00'
FIXED_NOW = int(datetime(2030, 1, 10, 12, 0, 0, tzinfo=timezone.utc).timestamp())

WRAPPED_DRIVER = '''import importlib.machinery, importlib.util, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_loader('local_driver', importlib.machinery.SourceFileLoader('local_driver', %r))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
%s
mod.main()
'''


def snapshot(folder):
    if not os.path.isdir(folder):
        return {}
    found = {}
    for name in sorted(os.listdir(folder)):
        full = os.path.join(folder, name)
        if os.path.isfile(full):
            with open(full, 'rb') as f:
                found[name] = f.read()
    return found


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f'/proc/{pid}/stat', encoding='utf-8', errors='replace') as f:
            return f.read().rpartition(')')[2].split()[0] != 'Z'
    except OSError:
        return True


class LocalUsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name
        self.home = os.path.join(self.folder, 'home')
        os.makedirs(self.home, mode=0o700)
        self.state_dir = os.path.join(self.folder, 'state')
        self.log = os.path.join(self.folder, 'claude-calls.jsonl')
        self.env = {
            'PATH': FAKE_USAGE + os.pathsep + os.environ['PATH'],
            'HOME': self.home,
            'OPENWIZ_LOCAL_STATE': self.state_dir,
            'FAKE_CLAUDE_LOG': self.log,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def wrapped(self, patch):
        path = os.path.join(self.folder, 'wrapped-driver')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(WRAPPED_DRIVER % (DRIVER, patch))
        return path

    def run_usage(self, body=None, raw_body=None, driver=None, args=('usage',), **extra):
        payload = raw_body if raw_body is not None else json.dumps(
            {'accounts': [{'label': 'demo', 'harness': 'claude'}]} if body is None else body
        )
        env = dict(self.env, **extra)
        proc = subprocess.run(
            [sys.executable, '-I', driver or DRIVER, *args],
            input=payload,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def assert_valid_response(self, stdout):
        out = json.loads(stdout)
        self.assertEqual(ERRORS(out, SCHEMA['$defs']['response'], SCHEMA), [], out)
        return out

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding='utf-8') as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_two_claude_accounts_with_distinct_config_dirs_and_schema(self):
        fixed = self.wrapped(f'mod.usage_now = lambda: {FIXED_NOW}')
        profiles = json.dumps({
            '.claude-work': 'fixture:claude-work.txt',
            '.claude-personal': 'fixture:claude-personal.txt',
        })
        body = {
            'accounts': [
                {'label': 'work', 'harness': 'claude',
                 'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/.claude-work'}},
                {'label': 'personal', 'harness': 'claude',
                 'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/.claude-personal'}},
            ]
        }
        code, stdout, stderr = self.run_usage(body=body, driver=fixed, FAKE_CLAUDE_PROFILES=profiles)
        self.assertEqual((code, stderr), (0, ''))
        out = self.assert_valid_response(stdout)
        self.assertEqual(len(out['lanes']), 2)

        work, personal = out['lanes']
        self.assertEqual(work, {
            'lane': 'local:claude:work',
            'label': 'work',
            'driver': 'local',
            'source': 'claude /usage',
            'status': 'signed-in',
            'windows': [
                {'label': 'Session', 'used_percent': 25, 'resets_at': '2030-01-10T15:00:00Z'},
                {'label': 'Weekly', 'used_percent': 61.5, 'resets_at': '2030-01-13T00:00:00Z'},
                {'label': 'Weekly (Sonnet)', 'used_percent': 0, 'resets_at': '2030-01-13T00:00:00Z'},
            ],
            'checked_at': '2030-01-10T12:00:00Z',
        })
        self.assertEqual(personal, {
            'lane': 'local:claude:personal',
            'label': 'personal',
            'driver': 'local',
            'source': 'claude /usage',
            'status': 'signed-in',
            'windows': [
                {'label': 'Session', 'used_percent': 0, 'resets_at': '2030-01-11T03:20:00Z'},
                {'label': 'Weekly', 'used_percent': 12, 'resets_at': '2030-11-28T01:00:00Z'},
                {'label': 'Weekly (Opus)', 'used_percent': 8, 'resets_at': None},
                {'label': 'Weekly (Fable)', 'used_percent': 4, 'resets_at': '2030-01-10T14:30:00Z'},
            ],
            'checked_at': '2030-01-10T12:00:00Z',
        })
        seen = self.calls()
        self.assertEqual(len(seen), 2)
        self.assertEqual([c['argv'] for c in seen], [['-p', '/usage'], ['-p', '/usage']])
        self.assertEqual([c['config_dir'] for c in seen],
                         [os.path.join(self.home, '.claude-work'), os.path.join(self.home, '.claude-personal')])

    def test_signed_out_other_harnesses_and_empty_accounts(self):
        for mode in ('signed-out', 'signed-out-zero'):
            with self.subTest(mode=mode):
                code, stdout, stderr = self.run_usage(FAKE_CLAUDE_MODE=mode)
                self.assertEqual((code, stderr), (0, ''))
                lane = self.assert_valid_response(stdout)['lanes'][0]
                self.assertEqual(lane['lane'], 'local:claude:demo')
                self.assertEqual(lane['source'], 'claude /usage')
                self.assertEqual(lane['status'], 'signed-out')
                self.assertEqual(lane['windows'], [])
                self.assertNotIn('reason', lane)
                self.assertNotIn('message', lane)

        if os.path.exists(self.log):
            os.remove(self.log)
        code, stdout, stderr = self.run_usage(body={'accounts': [
            {'label': 'work', 'harness': 'cursor'},
            {'label': 'row', 'harness': 'amp'},
        ]})
        self.assertEqual((code, stderr), (0, ''))
        out = self.assert_valid_response(stdout)
        self.assertEqual([(l['lane'], l['status'], l['reason'], l['message'], l['windows']) for l in out['lanes']], [
            ('local:cursor:work', 'unavailable', 'no-meter', 'this harness has no meter command', []),
            ('local:amp:row', 'unavailable', 'no-meter', 'this harness has no meter command', []),
        ])
        self.assertEqual(self.calls(), [])

        code, stdout, stderr = self.run_usage(body={'accounts': []})
        self.assertEqual((code, stderr), (0, ''))
        self.assertEqual(self.assert_valid_response(stdout), {'schema': 'openwiz.usage.v1', 'lanes': []})
        self.assertEqual(self.calls(), [])

    def test_unparseable_nonzero_and_malformed_outputs_fail_closed_never_zero(self):
        cases = [
            ('garbled', {'FAKE_CLAUDE_MODE': 'raw:no usage meters here\n'}),
            ('empty', {'FAKE_CLAUDE_MODE': 'raw:'}),
            ('missing_percent', {'FAKE_CLAUDE_MODE': 'raw:Current session\nResets 2030-01-10T15:00:00Z\n'}),
            ('over_hundred', {'FAKE_CLAUDE_MODE': 'raw:Current session\n101% used\nResets 2030-01-10T15:00:00Z\n'}),
            ('negative_percent', {'FAKE_CLAUDE_MODE': 'raw:Current session\n-5% used\nResets 2030-01-10T15:00:00Z\n'}),
            ('duplicate_window', {'FAKE_CLAUDE_MODE': 'raw:Current session\n10% used\n\nCurrent session\n20% used\n'}),
            ('bad_reset', {'FAKE_CLAUDE_MODE': 'raw:Current session\n10% used\nResets someday (Mars/Olympus)\n'}),
            ('bad_model_label', {'FAKE_CLAUDE_MODE': 'raw:Current week (' + 'acct' + '_12345)\n10% used\n'}),
            ('nonzero_with_output', {'FAKE_CLAUDE_MODE': 'raw-fail:Current session\n10% used\nResets 2030-01-10T15:00:00Z\n'}),
            ('stderr_error', {'FAKE_CLAUDE_MODE': 'stderr-fail:unexpected crash\n'}),
            ('flood', {'FAKE_CLAUDE_MODE': 'flood'}),
            ('missing_binary', {'PATH': ''}),
        ]
        for name, extra in cases:
            with self.subTest(case=name):
                code, stdout, stderr = self.run_usage(**extra)
                self.assertEqual((code, stderr), (0, ''))
                lane = self.assert_valid_response(stdout)['lanes'][0]
                self.assertEqual(lane['status'], 'unavailable')
                self.assertEqual(lane['reason'], 'probe-failed')
                self.assertEqual(lane['message'], 'probe failed')
                self.assertEqual(lane['windows'], [])
                self.assertNotIn('error', lane)

    def test_timeout_kills_process_group_and_total_budget_caps_multi_account(self):
        quick = self.wrapped('mod.USAGE_WAIT = 0.2\nmod.USAGE_TOTAL_WAIT = 0.35')
        pid_file = os.path.join(self.folder, 'child.pids')
        body = {'accounts': [
            {'label': 'first', 'harness': 'claude',
             'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/.claude-a'}},
            {'label': 'second', 'harness': 'claude',
             'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/.claude-b'}},
            {'label': 'third', 'harness': 'claude',
             'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/.claude-c'}},
        ]}
        code, stdout, stderr = self.run_usage(
            body=body, driver=quick, FAKE_CLAUDE_MODE='hang', FAKE_CHILD_PID=pid_file)
        self.assertEqual((code, stderr), (0, ''))
        out = self.assert_valid_response(stdout)
        self.assertEqual(len(out['lanes']), 3)
        for lane in out['lanes']:
            self.assertEqual((lane['status'], lane['reason'], lane['windows']), ('unavailable', 'probe-failed', []))
        self.assertLess(len(self.calls()), 3)
        with open(pid_file, encoding='utf-8') as f:
            pids = [int(line) for line in f if line.strip()]
        self.assertGreaterEqual(len(pids), 1)
        deadline = time.monotonic() + 2
        while any(pid_alive(p) for p in pids) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual([p for p in pids if pid_alive(p)], [])

    def test_ambiguous_config_dir_and_bad_profile_fail_closed_without_touching_state(self):
        os.makedirs(self.state_dir, mode=0o700, exist_ok=True)
        with open(os.path.join(self.state_dir, 'approvals.json'), 'w', encoding='utf-8') as f:
            json.dump({'example/site': {'claude': 'acceptEdits'}}, f)
        os.chmod(os.path.join(self.state_dir, 'approvals.json'), 0o600)
        with open(os.path.join(self.state_dir, 'run-0123456789ab.json'), 'w', encoding='utf-8') as f:
            json.dump({'run': 'run-0123456789ab', 'stopped': True, 'turns': []}, f)
        before = snapshot(self.state_dir)

        ambiguous = {'accounts': [
            {'label': 'one', 'harness': 'claude',
             'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/.claude-shared'}},
            {'label': 'two', 'harness': 'claude',
             'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/.claude-shared'}},
            {'label': 'wrongvar', 'harness': 'claude',
             'profile': {'variable': 'CODEX_HOME', 'folder': '~/.codex-alt'}},
        ]}
        code, stdout, stderr = self.run_usage(body=ambiguous)
        self.assertEqual((code, stderr), (0, ''))
        out = self.assert_valid_response(stdout)
        self.assertEqual([(l['lane'], l['status'], l['reason']) for l in out['lanes']], [
            ('local:claude:one', 'unavailable', 'probe-failed'),
            ('local:claude:two', 'unavailable', 'probe-failed'),
            ('local:claude:wrongvar', 'unavailable', 'probe-failed'),
        ])
        self.assertEqual(self.calls(), [])
        self.assertEqual(snapshot(self.state_dir), before)

        code, stdout, stderr = self.run_usage(FAKE_CLAUDE_MODE='stderr-fail:boom\n')
        self.assertEqual((code, stderr), (0, ''))
        self.assertEqual(self.assert_valid_response(stdout)['lanes'][0]['status'], 'unavailable')
        self.assertEqual(snapshot(self.state_dir), before)

        code, stdout, stderr = self.run_usage()
        self.assertEqual((code, stderr), (0, ''))
        self.assertEqual(self.assert_valid_response(stdout)['lanes'][0]['status'], 'signed-in')
        self.assertEqual(snapshot(self.state_dir), before)

    def test_privacy_no_credentials_or_raw_diagnostics_leak(self):
        for mode, expected_status in (('valid-with-leak', 'signed-in'), ('signed-out-leak', 'signed-out')):
            with self.subTest(mode=mode):
                code, stdout, stderr = self.run_usage(FAKE_CLAUDE_MODE=mode, FAKE_LEAK_MARKER=TOKEN)
                self.assertEqual((code, stderr), (0, ''))
                lane = self.assert_valid_response(stdout)['lanes'][0]
                self.assertEqual(lane['status'], expected_status)
                for secret in (TOKEN, 'user' + '@' + 'example.invalid', 'acct' + '_fake_99', 'org' + '_fake_42'):
                    self.assertNotIn(secret, stdout + stderr)

    def test_invalid_stdin_duplicate_keys_and_credentials_refused_without_running_claude(self):
        bad_inputs = [
            ('not_json', 'not-json'),
            ('duplicate_top_key', '{"accounts": [], "accounts": []}'),
            ('extra_top_key', json.dumps({'accounts': [], 'token': TOKEN})),
            ('missing_accounts', '{}'),
            ('accounts_not_list', json.dumps({'accounts': {}})),
            ('extra_account_key', json.dumps({'accounts': [{'label': 'a', 'harness': 'claude', 'token': TOKEN}]})),
            ('duplicate_lane', json.dumps({'accounts': [
                {'label': 'a', 'harness': 'claude'}, {'label': 'a', 'harness': 'claude'}]})),
            ('email_label', json.dumps({'accounts': [{'label': 'a' + '@' + 'example.invalid', 'harness': 'claude'}]})),
            ('credential_label', json.dumps({'accounts': [{'label': TOKEN[:30], 'harness': 'claude'}]})),
            ('bad_profile_var', json.dumps({'accounts': [
                {'label': 'a', 'harness': 'claude', 'profile': {'variable': 'OPENWIZ_SECRET', 'folder': '~/.claude'}}]})),
            ('profile_traversal', json.dumps({'accounts': [
                {'label': 'a', 'harness': 'claude', 'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/../etc'}}]})),
            ('profile_absolute', json.dumps({'accounts': [
                {'label': 'a', 'harness': 'claude', 'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '/tmp/x'}}]})),
        ]
        for name, raw in bad_inputs:
            with self.subTest(case=name):
                code, stdout, stderr = self.run_usage(raw_body=raw)
                self.assertEqual((code, stderr), (1, ''))
                err = json.loads(stdout)
                self.assertEqual(set(err), {'error', 'next'})
                self.assertNotEqual(err['error'], 'unknown command')
                self.assertTrue(1 <= len(err['error']) <= 300 and '\n' not in err['error'])
                self.assertTrue(1 <= len(err['next']) <= 300 and '\n' not in err['next'])
                self.assertNotIn(TOKEN, stdout + stderr)
        code, stdout, stderr = self.run_usage(args=('usage', '--extra'))
        self.assertEqual((code, stderr), (1, ''))
        self.assertEqual(set(json.loads(stdout)), {'error', 'next'})
        self.assertEqual(self.calls(), [])

    def test_usage_check_passes_on_fake_claude(self):
        env = dict(os.environ, PATH=FAKE_USAGE + os.pathsep + os.environ['PATH'], HOME=self.home,
                   OPENWIZ_LOCAL_STATE=self.state_dir)
        proc = subprocess.run(
            [sys.executable, '-I', USAGE_CHECK, '--driver', DRIVER],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, 'usage: pass\n')
        self.assertEqual(proc.stderr, '')


if __name__ == '__main__':
    unittest.main()
