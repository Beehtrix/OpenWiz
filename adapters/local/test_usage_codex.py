#!/usr/bin/env python3
import base64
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
FAKE_CODEX = os.path.join(HERE, 'fixtures', 'usage-codex')
FAKE_CLAUDE = os.path.join(HERE, 'fixtures', 'usage')
SCHEMA_PATH = os.path.join(ROOT, 'contracts', 'usage.v1.schema.json')
USAGE_CHECK = os.path.join(ROOT, 'kernel', 'driver-kit', 'usage_check.py')
with open(SCHEMA_PATH, encoding='utf-8') as _f:
    SCHEMA = json.load(_f)
ERRORS = runpy.run_path(os.path.join(ROOT, 'contracts', 'fixtures', 'settings', 'test_fixtures.py'))['errors']
TOKEN = 'gh' + 'p_' + 'Synthetic0Usage0Codex' * 2 + '00'
CODEX = {'accounts': [{'label': 'main', 'harness': 'codex'}]}
READ_ONLY = ['initialize', 'initialized', 'account/rateLimits/read']


def synthetic_jwt(exp):
    part = base64.urlsafe_b64encode(json.dumps({'exp': exp}).encode()).decode().rstrip('=')
    return 'eyJhbGciOiJub25lIn0.' + part + '.synthetic'


class CodexUsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, 'home')
        os.makedirs(self.home)
        self.state = os.path.join(self.tmp.name, 'state')
        self.log = os.path.join(self.tmp.name, 'codex.jsonl')
        self.codex_home = os.path.join(self.home, '.codex')
        self.write_auth(self.codex_home, 18)
        self.env = {'PATH': os.pathsep.join((FAKE_CODEX, FAKE_CLAUDE, os.path.dirname(sys.executable))),
                    'HOME': self.home, 'OPENWIZ_LOCAL_STATE': self.state, 'FAKE_CODEX_LOG': self.log}

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def write_auth(folder, used):
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'auth.json'), 'w', encoding='utf-8') as f:
            json.dump({'fake_used': used}, f)
        os.chmod(os.path.join(folder, 'auth.json'), 0o600)

    @staticmethod
    def snapshot(root):
        seen = {}
        for base, dirs, files in os.walk(root):
            for name in dirs + files:
                path = os.path.join(base, name)
                st = os.lstat(path)
                data = None
                if os.path.isfile(path) and not os.path.islink(path):
                    with open(path, 'rb') as f:
                        data = f.read()
                seen[os.path.relpath(path, root)] = (st.st_mode, st.st_mtime_ns, data)
        return seen

    def starts(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding='utf-8') as f:
            return [r for r in (json.loads(line) for line in f if line.strip()) if 'start' in r]

    def run_usage(self, body=CODEX, timeout=30, **extra):
        proc = subprocess.run([sys.executable, '-I', DRIVER, 'usage'], input=json.dumps(body), capture_output=True,
                              text=True, env=dict(self.env, **extra), timeout=timeout)
        self.assertEqual((proc.returncode, proc.stderr), (0, ''))
        out = json.loads(proc.stdout)
        self.assertEqual(ERRORS(out, SCHEMA['$defs']['response'], SCHEMA), [], out)
        return out, proc.stdout

    def methods(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding='utf-8') as f:
            rows = [json.loads(line) for line in f if line.strip()]
        self.assertEqual([r for r in rows if 'forbidden' in r or 'argv' in r], [], 'the fake saw a write method')
        return [r['method'] for r in rows if 'method' in r]

    def test_signed_in_lane_comes_from_rate_limits_read_only(self):
        out, raw = self.run_usage()
        self.assertEqual(out['lanes'], [{
            'lane': 'local:codex:main', 'label': 'main', 'driver': 'local', 'source': 'codex app-server',
            'status': 'signed-in', 'checked_at': out['lanes'][0]['checked_at'],
            'windows': [{'label': '5h', 'used_percent': 18, 'resets_at': '2030-01-10T21:00:00Z'},
                        {'label': 'Weekly', 'used_percent': 42, 'resets_at': '2030-01-13T00:00:00Z'}],
        }])
        self.assertEqual(self.methods(), READ_ONLY)
        for private in ('acct' + '_fake_77', 'credit-', 'example.invalid', 'mch_synthetic', 'synthetic/.codex'):
            self.assertNotIn(private, raw)

    def test_fake_fails_on_any_write_method(self):
        msgs = [{'id': 1, 'method': 'initialize', 'params': {'clientInfo': {'name': 't', 'version': '0'}}},
                {'id': 2, 'method': 'account/rateLimitResetCredit/consume', 'params': {}}]
        proc = subprocess.run([os.path.join(FAKE_CODEX, 'codex'), 'app-server'], capture_output=True, text=True,
                              input=''.join(json.dumps(m) + '\n' for m in msgs), env=self.env, timeout=10)
        self.assertEqual(proc.returncode, 3)
        with self.assertRaises(AssertionError):
            self.methods()

    def test_signed_out_is_signed_out_with_no_message(self):
        os.remove(os.path.join(self.codex_home, 'auth.json'))
        out, _ = self.run_usage(FAKE_CODEX_MODE='signed-out')
        lane = out['lanes'][0]
        self.assertEqual((lane['status'], lane['windows']), ('signed-out', []))
        self.assertNotIn('message', lane)
        self.assertNotIn('reason', lane)
        self.assertEqual(self.methods(), READ_ONLY)

    def test_unmappable_answers_are_probe_failed_never_zero(self):
        for mode in ('garbage', 'exit', 'no-windows', 'over-100', 'odd-window', 'same-window', 'api-key'):
            with self.subTest(mode=mode):
                out, raw = self.run_usage(FAKE_CODEX_MODE=mode, FAKE_LEAK_MARKER=TOKEN)
                lane = out['lanes'][0]
                self.assertEqual((lane['status'], lane['reason'], lane['message'], lane['windows']),
                                 ('unavailable', 'probe-failed', 'probe failed', []))
                self.assertNotIn(TOKEN, raw)
        os.remove(self.log)
        no_codex = dict(self.env, PATH=os.pathsep.join((FAKE_CLAUDE, os.path.dirname(sys.executable))))
        proc = subprocess.run([sys.executable, '-I', DRIVER, 'usage'], input=json.dumps(CODEX), capture_output=True,
                              text=True, env=no_codex, timeout=30)
        self.assertEqual(json.loads(proc.stdout)['lanes'][0]['reason'], 'probe-failed')
        self.assertEqual(self.methods(), [])

    def test_partial_and_null_reset_windows(self):
        out, _ = self.run_usage(FAKE_CODEX_MODE='primary-only')
        self.assertEqual([w['label'] for w in out['lanes'][0]['windows']], ['5h'])
        out, _ = self.run_usage(FAKE_CODEX_MODE='no-reset')
        self.assertEqual(out['lanes'][0]['windows'][1], {'label': 'Weekly', 'used_percent': 42, 'resets_at': None})

    def test_hang_is_bounded_and_leaves_no_process(self):
        started = time.monotonic()
        out, _ = self.run_usage(FAKE_CODEX_MODE='hang', timeout=60)
        self.assertLess(time.monotonic() - started, 40)
        self.assertEqual(out['lanes'][0]['reason'], 'probe-failed')
        ps = subprocess.run(['ps', '-eo', 'args'], capture_output=True, text=True).stdout
        self.assertNotIn(os.path.join(FAKE_CODEX, 'codex'), ps)

    def test_claude_rows_and_state_are_unchanged_beside_codex(self):
        os.makedirs(self.state)
        state_file = os.path.join(self.state, 'run-0123456789ab.json')
        original = '{"run": "run-0123456789ab", "stopped": true, "turns": []}'
        with open(state_file, 'w', encoding='utf-8') as f:
            f.write(original)
        fail_out, _ = self.run_usage(FAKE_CODEX_MODE='exit')
        self.assertEqual(fail_out['lanes'][0]['reason'], 'probe-failed')
        with open(state_file, encoding='utf-8') as f:
            self.assertEqual((os.listdir(self.state), f.read()), (['run-0123456789ab.json'], original))
        out, _ = self.run_usage({'accounts': [{'label': 'demo', 'harness': 'claude'},
                                              {'label': 'main', 'harness': 'codex'},
                                              {'label': 'row', 'harness': 'amp'}]})
        self.assertEqual([(l['lane'], l['status']) for l in out['lanes']], [
            ('local:claude:demo', 'signed-in'), ('local:codex:main', 'signed-in'), ('local:amp:row', 'unavailable')])
        with open(state_file, encoding='utf-8') as f:
            self.assertEqual((os.listdir(self.state), f.read()), (['run-0123456789ab.json'], original))

    def test_each_profile_reads_its_own_codex_home(self):
        self.write_auth(self.codex_home, 10)
        self.write_auth(os.path.join(self.home, '.codex-alt'), 80)
        out, _ = self.run_usage({'accounts': [
            {'label': 'main', 'harness': 'codex'},
            {'label': 'alt', 'harness': 'codex', 'profile': {'variable': 'CODEX_HOME', 'folder': '~/.codex-alt'}}]})
        self.assertEqual([(l['lane'], l['status'], [w['used_percent'] for w in l['windows']]) for l in out['lanes']],
                         [('local:codex:main', 'signed-in', [10, 42]), ('local:codex:alt', 'signed-in', [80, 42])])
        self.assertEqual(len(self.starts()), 2)

    def test_profile_that_cannot_be_selected_is_probe_failed_and_never_runs(self):
        for accounts in (
                [{'label': 'main', 'harness': 'codex',
                  'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/.codex-alt'}}],
                [{'label': 'main', 'harness': 'codex'},
                 {'label': 'same', 'harness': 'codex', 'profile': {'variable': 'CODEX_HOME', 'folder': '~/.codex'}}]):
            with self.subTest(accounts=accounts):
                before = self.snapshot(self.home)
                out, _ = self.run_usage({'accounts': accounts})
                self.assertEqual([(l['status'], l.get('reason')) for l in out['lanes']],
                                 [('unavailable', 'probe-failed')] * len(accounts))
                self.assertEqual(self.starts(), [])
                self.assertEqual(self.snapshot(self.home), before)

    def test_malformed_window_duration_fails_only_the_codex_lane(self):
        for mode in ('list-window', 'object-window', 'string-window'):
            with self.subTest(mode=mode):
                out, _ = self.run_usage({'accounts': [{'label': 'main', 'harness': 'codex'},
                                                      {'label': 'row', 'harness': 'amp'}]}, FAKE_CODEX_MODE=mode)
                self.assertEqual([(l['lane'], l['status'], l['reason']) for l in out['lanes']], [
                    ('local:codex:main', 'unavailable', 'probe-failed'), ('local:amp:row', 'unavailable', 'no-meter')])

    def test_probe_never_writes_the_codex_home_and_a_retry_keeps_it(self):
        with open(os.path.join(self.codex_home, 'installation_id'), 'w', encoding='utf-8') as f:
            f.write('existing-id\n')
        before = self.snapshot(self.home)
        for mode in ('exit', 'garbage', 'signed-out', ''):
            with self.subTest(mode=mode):
                out, _ = self.run_usage(FAKE_CODEX_MODE=mode)
                self.assertEqual(out['lanes'][0]['status'], 'signed-in' if mode == '' else 'unavailable')
                self.assertEqual(self.snapshot(self.home), before)
        homes = [r['home'] for r in self.starts()]
        self.assertEqual(len(homes), 4)
        for home in homes:
            self.assertNotEqual(os.path.realpath(home), os.path.realpath(self.codex_home))
            self.assertFalse(os.path.exists(home))

    def test_signed_out_home_and_keyring_store(self):
        os.remove(os.path.join(self.codex_home, 'auth.json'))
        out, _ = self.run_usage()
        self.assertEqual((out['lanes'][0]['status'], out['lanes'][0]['windows']), ('signed-out', []))
        os.remove(self.log)
        with open(os.path.join(self.codex_home, 'config.toml'), 'w', encoding='utf-8') as f:
            f.write('model = "synthetic"\ncli_auth_credentials_store = "keyring"\n')
        out, _ = self.run_usage()
        self.assertEqual((out['lanes'][0]['status'], out['lanes'][0].get('reason')), ('unavailable', 'probe-failed'))
        self.assertEqual(self.starts(), [])

    def assert_probe_failed_without_start(self, out, count=1):
        self.assertEqual([(l['status'], l.get('reason')) for l in out['lanes']],
                         [('unavailable', 'probe-failed')] * count)
        self.assertEqual(self.starts(), [])

    def test_r1_probe_never_writes_the_configured_sqlite_home(self):
        sqlite_home = os.path.join(self.tmp.name, 'sqlite')
        os.makedirs(sqlite_home)
        for mode in ('', 'signed-out'):
            with self.subTest(mode=mode):
                self.run_usage(FAKE_CODEX_MODE=mode, CODEX_SQLITE_HOME=sqlite_home, CODEX_LOG_DIR=sqlite_home)
                self.assertEqual(os.listdir(sqlite_home), [])
        self.assertEqual([r['codex_env'] for r in self.starts()], [['CODEX_HOME'], ['CODEX_HOME']])

    def test_r2_login_due_for_refresh_never_reaches_codex_and_keeps_auth(self):
        cases = {'expired': {'tokens': {'access_token': synthetic_jwt(int(time.time()) - 60)}},
                 'due-in-a-minute': {'tokens': {'access_token': synthetic_jwt(int(time.time()) + 60)}},
                 'no-exp': {'tokens': {'access_token': 'not-a-jwt'}, 'last_refresh': '2020-01-01T00:00:00Z'}}
        for name, auth in cases.items():
            with self.subTest(case=name):
                with open(os.path.join(self.codex_home, 'auth.json'), 'w', encoding='utf-8') as f:
                    json.dump(dict(auth, fake_used=18), f)
                before = self.snapshot(self.home)
                out, _ = self.run_usage()
                self.assert_probe_failed_without_start(out)
                self.assertEqual(self.snapshot(self.home), before)

    def test_r2_a_refresh_inside_the_probe_never_replaces_the_account_auth(self):
        with open(os.path.join(self.codex_home, 'auth.json'), 'w', encoding='utf-8') as f:
            json.dump({'fake_used': 18, 'tokens': {'access_token': synthetic_jwt(int(time.time()) + 86400)}}, f)
        before = self.snapshot(self.home)
        out, _ = self.run_usage(FAKE_CODEX_MODE='refresh')
        self.assertEqual(out['lanes'][0]['status'], 'signed-in')
        with open(self.log, encoding='utf-8') as f:
            self.assertEqual(sum('refreshed' in json.loads(line) for line in f), 1)
        self.assertEqual(self.snapshot(self.home), before)

    def test_r3_an_alias_of_one_codex_home_is_one_home(self):
        os.symlink(self.codex_home, os.path.join(self.home, '.codex-link'))
        outside = os.path.join(self.tmp.name, 'outside')
        self.write_auth(outside, 60)
        os.symlink(outside, os.path.join(self.home, '.codex-out'))
        link = {'label': 'link', 'harness': 'codex', 'profile': {'variable': 'CODEX_HOME', 'folder': '~/.codex-link'}}
        same = {'label': 'same', 'harness': 'codex', 'profile': {'variable': 'CODEX_HOME', 'folder': '~/.codex'}}
        out_row = {'label': 'out', 'harness': 'codex', 'profile': {'variable': 'CODEX_HOME', 'folder': '~/.codex-out'}}
        for accounts, extra in (([{'label': 'main', 'harness': 'codex'}, link], {}),
                                ([{'label': 'main', 'harness': 'codex'}, same],
                                 {'CODEX_HOME': os.path.join(self.home, '.codex-link')}),
                                ([out_row], {})):
            with self.subTest(accounts=accounts, extra=extra):
                out, _ = self.run_usage({'accounts': accounts}, **extra)
                self.assert_probe_failed_without_start(out, len(accounts))

    def test_r4_a_keyring_store_in_any_toml_spelling_fails_closed(self):
        os.remove(os.path.join(self.codex_home, 'auth.json'))
        q3 = '"' * 3
        for config in ('"cli_auth_credentials_store" = "keyring"\n',
                       "'cli_auth_credentials_store' = 'keyring'\n",
                       'cli_auth_credentials_store = ' + q3 + 'keyring' + q3 + '\n',
                       'cli_auth_credentials_store = "auto"\n',
                       'cli_auth_credentials_store = "file\n',
                       'model = "synthetic"\n[profiles.alt]\ncli_auth_credentials_store = "keyring"\n'):
            with self.subTest(config=config):
                with open(os.path.join(self.codex_home, 'config.toml'), 'w', encoding='utf-8') as f:
                    f.write(config)
                out, _ = self.run_usage()
                self.assert_probe_failed_without_start(out)
        with open(os.path.join(self.codex_home, 'config.toml'), 'w', encoding='utf-8') as f:
            f.write('"cli_auth_credentials_store" = "file"\n')
        out, _ = self.run_usage()
        self.assertEqual(out['lanes'][0]['status'], 'signed-out')

    def test_r5_an_auth_file_codex_cannot_use_is_probe_failed_never_signed_out(self):
        for body in (b'{not json', b'[]', b'\xff\xfe'):
            with self.subTest(body=body):
                with open(os.path.join(self.codex_home, 'auth.json'), 'wb') as f:
                    f.write(body)
                out, _ = self.run_usage()
                self.assertEqual((out['lanes'][0]['status'], out['lanes'][0].get('reason')),
                                 ('unavailable', 'probe-failed'))
        self.write_auth(self.codex_home, 18)
        out, _ = self.run_usage(FAKE_CODEX_MODE='signed-out')
        self.assertEqual((out['lanes'][0]['status'], out['lanes'][0].get('reason')), ('unavailable', 'probe-failed'))

    def test_usage_check_passes_on_the_fakes(self):
        proc = subprocess.run([sys.executable, '-I', USAGE_CHECK, '--driver', DRIVER], capture_output=True,
                              text=True, env=self.env, timeout=120)
        self.assertIn('usage: pass', proc.stdout, proc.stdout + proc.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
