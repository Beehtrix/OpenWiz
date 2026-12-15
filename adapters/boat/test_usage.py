#!/usr/bin/env python3
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
DRIVER = os.path.join(HERE, 'driver')
FAKE_BIN = os.path.join(HERE, 'fixtures', 'bin')
USAGE_CHECK = os.path.join(ROOT, 'kernel', 'driver-kit', 'usage_check.py')
SCHEMA_PATH = os.path.join(ROOT, 'contracts', 'usage.v1.schema.json')
VALIDATOR_PATH = os.path.join(ROOT, 'contracts', 'fixtures', 'settings', 'test_fixtures.py')

with open(SCHEMA_PATH, encoding='utf-8') as _f:
    SCHEMA = json.load(_f)
ERRORS = runpy.run_path(VALIDATOR_PATH)['errors']
TOKEN = 'gh' + 'p_' + 'Synthetic0Usage0Test' * 2 + '00'
QUICK_USAGE = '''import importlib.machinery, importlib.util, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_loader('boat', importlib.machinery.SourceFileLoader('boat', %r))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.USAGE_WAIT = 0.2
mod.main()
'''


def snapshot(folder):
    if not os.path.isdir(folder):
        return {}
    found = {}
    for name in sorted(os.listdir(folder)):
        full = os.path.join(folder, name)
        with open(full, 'rb') as f:
            found[name] = f.read()
    return found


class BoatUsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name
        self.state_dir = os.path.join(self.folder, 'driver-state')
        self.boat_state = os.path.join(self.folder, 'boat-state.json')
        self.env = {
            'PATH': FAKE_BIN + os.pathsep + os.environ['PATH'],
            'OPENWIZ_BOAT_STATE': self.state_dir,
            'FAKE_BOAT_STATE': self.boat_state,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_usage(self, body=None, raw_body=None, driver=None, **extra):
        payload = raw_body if raw_body is not None else json.dumps(
            {'accounts': [{'label': 'demo', 'harness': 'claude'}]} if body is None else body
        )
        env = dict(self.env, **extra)
        proc = subprocess.run(
            [sys.executable, '-I', driver or DRIVER, 'usage'],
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

    def calls(self, path):
        if not os.path.exists(path):
            return []
        with open(path, encoding='utf-8') as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_plan_lane_from_limits(self):
        calls = os.path.join(self.folder, 'calls.jsonl')
        requests = [
            {'accounts': [{'label': 'demo', 'harness': 'claude'}]},
            {'accounts': []},
            {'accounts': [{'label': 'work', 'harness': 'claude',
                           'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/.claude-work'}}]},
        ]
        for req in requests:
            code, stdout, stderr = self.run_usage(req, FAKE_BOAT_ARGS=calls)
            self.assertEqual((code, stderr), (0, ''))
            out = self.assert_valid_response(stdout)
            self.assertEqual(out['schema'], 'openwiz.usage.v1')
            self.assertEqual(len(out['lanes']), 1)
            lane = out['lanes'][0]
            self.assertEqual(lane['lane'], 'boat:plan:personal')
            self.assertEqual(lane['label'], 'personal')
            self.assertEqual(lane['driver'], 'boat')
            self.assertEqual(lane['source'], 'boat limits')
            self.assertEqual(lane['status'], 'signed-in')
            self.assertEqual(lane['left'], {'amount': 5400, 'unit': 'seconds'})
            self.assertEqual(lane['windows'], [
                {'label': 'Plan period', 'used_percent': 25, 'resets_at': '2030-02-01T00:00:00Z'}
            ])
            self.assertNotIn('message', lane)
            self.assertNotIn('reason', lane)
            self.assertNotIn('work', stdout)
            self.assertNotIn('.claude-work', stdout)
        self.assertEqual(self.calls(calls), [['limits', '--org', 'personal', '--json']] * 3)

    def test_near_exhaustion_never_reports_100_percent(self):
        cases = [
            ('seconds_below_full',
             {'subscriptionQuotaSeconds': 2000016, 'subscriptionRemainingSeconds': 60,
              'subscriptionCurrentPeriodEnd': '2030-02-01T00:00:00.000Z'},
             60, 99.99),
            ('hours_below_full',
             {'planIncluded': {'vmHours': 555.56, 'vmHoursRemaining': 1 / 60,
                               'periodEnd': '2030-02-01T00:00:00.000Z'}},
             60, 99.99),
            ('sub_second_hours_positive',
             {'planIncluded': {'vmHours': 555.56, 'vmHoursRemaining': 0.0001,
                               'periodEnd': '2030-02-01T00:00:00.000Z'}},
             1, 99.99),
            ('hours_exact_zero',
             {'planIncluded': {'vmHours': 4.0, 'vmHoursRemaining': 0.0,
                               'periodEnd': '2030-02-01T00:00:00.000Z'}},
             0, 100),
        ]
        for name, body, left_s, pct in cases:
            with self.subTest(case=name):
                code, stdout, stderr = self.run_usage(FAKE_BOAT_LIMITS='raw:' + json.dumps(body))
                self.assertEqual((code, stderr), (0, ''))
                lane = self.assert_valid_response(stdout)['lanes'][0]
                self.assertEqual(lane['status'], 'signed-in')
                self.assertEqual(lane['left'], {'amount': left_s, 'unit': 'seconds'})
                self.assertEqual(lane['windows'][0]['used_percent'], pct)

    def test_wallet_binding_rejects_org_wallets_and_ignores_active_org_switch(self):
        calls = os.path.join(self.folder, 'wallet-calls.jsonl')
        for org_name, expected_rem in (('org-alpha', 1200000), ('org-beta', 800000)):
            direct = subprocess.run(
                [os.path.join(FAKE_BIN, 'boat'), 'limits', '--json'],
                capture_output=True, text=True,
                env=dict(self.env, FAKE_BOAT_ACTIVE_ORG=org_name), timeout=30,
            )
            self.assertEqual(direct.returncode, 0)
            self.assertEqual(json.loads(direct.stdout)['subscriptionRemainingSeconds'], expected_rem)
        for env_key in ('BOAT_ORG', 'FAKE_BOAT_ACTIVE_ORG'):
            for org_name in ('org-alpha', 'org-beta'):
                with self.subTest(switch=env_key + ':' + org_name):
                    code, stdout, stderr = self.run_usage(FAKE_BOAT_ARGS=calls, **{env_key: org_name})
                    self.assertEqual((code, stderr), (0, ''))
                    lane = self.assert_valid_response(stdout)['lanes'][0]
                    self.assertEqual((lane['lane'], lane['status']), ('boat:plan:personal', 'signed-in'))
                    self.assertEqual(lane['left'], {'amount': 5400, 'unit': 'seconds'})
                    self.assertNotIn('team_syn_', stdout + stderr)
        with self.subTest(calls='personal_flag'):
            self.assertEqual(self.calls(calls), [['limits', '--org', 'personal', '--json']] * 4)

        org_payloads = [
            ('wallet_alpha', {'teamId': 'team_syn_alpha', 'subscriptionQuotaSeconds': 2000000,
                              'subscriptionRemainingSeconds': 1200000, 'subscriptionCurrentPeriodEnd': '2030-02-01T00:00:00Z'}),
            ('wallet_beta', {'teamId': 'team_syn_beta', 'subscriptionQuotaSeconds': 2000000,
                             'subscriptionRemainingSeconds': 800000, 'subscriptionCurrentPeriodEnd': '2030-02-01T00:00:00Z'}),
            ('team_role_only', {'teamRole': 'member', 'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': 5400}),
            ('seat_plan', {'hasSeatPlan': True, 'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': 5400}),
            ('empty_team_id', {'teamId': '', 'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': 5400}),
        ]
        for name, body in org_payloads:
            with self.subTest(rejected=name):
                code, stdout, stderr = self.run_usage(FAKE_BOAT_LIMITS='raw:' + json.dumps(body))
                self.assertEqual((code, stderr), (0, ''))
                lane = self.assert_valid_response(stdout)['lanes'][0]
                self.assertEqual((lane['lane'], lane['status'], lane.get('reason')),
                                 ('boat:plan:personal', 'unavailable', 'probe-failed'))
                self.assertNotIn('left', lane)
                self.assertNotIn('team_syn_', stdout + stderr)

    def test_plan_included_fallback_and_real_zero_reading(self):
        plan_only = json.dumps({
            'accountStatus': 'active',
            'planIncluded': {
                'vmHours': 4.0,
                'vmHoursRemaining': 1.0,
                'periodEnd': '2030-03-15T12:30:45+02:00',
            },
        })
        code, stdout, stderr = self.run_usage(FAKE_BOAT_LIMITS='raw:' + plan_only)
        self.assertEqual((code, stderr), (0, ''))
        lane = self.assert_valid_response(stdout)['lanes'][0]
        self.assertEqual(lane['status'], 'signed-in')
        self.assertEqual(lane['left'], {'amount': 3600, 'unit': 'seconds'})
        self.assertEqual(lane['windows'], [
            {'label': 'Plan period', 'used_percent': 75, 'resets_at': '2030-03-15T10:30:45Z'}
        ])

        pretty_zero = json.dumps({
            'accountStatus': 'active',
            'subscriptionQuotaSeconds': 7200,
            'subscriptionRemainingSeconds': 0,
            'subscriptionCurrentPeriodEnd': None,
        }, indent=2)
        code, stdout, stderr = self.run_usage(FAKE_BOAT_LIMITS='raw:' + pretty_zero)
        self.assertEqual((code, stderr), (0, ''))
        lane = self.assert_valid_response(stdout)['lanes'][0]
        self.assertEqual(lane['status'], 'signed-in')
        self.assertEqual(lane['left'], {'amount': 0, 'unit': 'seconds'})
        self.assertEqual(lane['windows'], [
            {'label': 'Plan period', 'used_percent': 100, 'resets_at': None}
        ])

    def test_signed_out_and_never_prints_identifiers_or_diagnostics(self):
        markers = [
            'org_syn_private_99',
            'acct_syn_private_88',
            'syn-user' + '@' + 'example.invalid',
        ]
        with_ids = json.dumps({
            'accountStatus': 'active',
            'sandboxPlanKey': markers[0],
            'accountId': markers[1],
            'email': markers[2],
            'subscriptionQuotaSeconds': 7200,
            'subscriptionRemainingSeconds': 5400,
            'subscriptionCurrentPeriodEnd': '2030-02-01T00:00:00.000Z',
        })
        code, stdout, stderr = self.run_usage(FAKE_BOAT_LIMITS='raw:' + with_ids)
        self.assertEqual((code, stderr), (0, ''))
        lane = self.assert_valid_response(stdout)['lanes'][0]
        self.assertEqual(lane['lane'], 'boat:plan:personal')
        self.assertEqual(lane['status'], 'signed-in')
        for marker in markers:
            self.assertNotIn(marker, stdout + stderr)

        leak_marker = 'syn_session_secret_42'
        signed_out_cases = [
            ('json', {'FAKE_BOAT_LEAK': 'limits:json', 'FAKE_MARKER': leak_marker}),
            ('stderr', {'FAKE_BOAT_LEAK': 'limits:stderr', 'FAKE_MARKER': leak_marker}),
            ('http401', {'FAKE_BOAT_LIMITS': 'http401'}),
            ('pretty_401', {'FAKE_BOAT_LIMITS': 'raw:' + json.dumps(
                {'ok': False, 'status': 401, 'code': 'unauthorized', 'message': 'Synthetic ' + leak_marker}, indent=2
            )}),
        ]
        for name, extra in signed_out_cases:
            with self.subTest(case=name):
                code, stdout, stderr = self.run_usage(**extra)
                self.assertEqual((code, stderr), (0, ''))
                lane = self.assert_valid_response(stdout)['lanes'][0]
                self.assertEqual(lane['lane'], 'boat:plan:personal')
                self.assertEqual(lane['status'], 'signed-out')
                self.assertEqual(lane['windows'], [])
                self.assertNotIn('left', lane)
                self.assertNotIn('reason', lane)
                self.assertNotIn('message', lane)
                self.assertNotIn(leak_marker, stdout + stderr)

    def test_unreadable_limits_are_unavailable_never_zero(self):
        leak_marker = 'syn_unknown_code_73'
        two_objects = (
            json.dumps({'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': 5400})
            + '\n'
            + json.dumps({'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': 1800})
            + '\n'
        )
        cases = [
            ('command_fail', {'FAKE_BOAT_FAIL': 'limits'}),
            ('unknown_code', {'FAKE_BOAT_LEAK': 'limits:code', 'FAKE_MARKER': leak_marker}),
            ('missing_boat', {'PATH': ''}),
            ('empty_stdout', {'FAKE_BOAT_LIMITS': 'raw:'}),
            ('truncated_json', {'FAKE_BOAT_LIMITS': 'raw:{"subscriptionQuotaSeconds": 7200'}),
            ('duplicate_keys', {'FAKE_BOAT_LIMITS': 'raw:{"subscriptionQuotaSeconds": 7200, "subscriptionQuotaSeconds": 3600, "subscriptionRemainingSeconds": 5400}'}),
            ('ambiguous_objects', {'FAKE_BOAT_LIMITS': 'raw:' + two_objects}),
            ('non_finite', {'FAKE_BOAT_LIMITS': 'raw:{"subscriptionQuotaSeconds": 7200, "subscriptionRemainingSeconds": NaN}'}),
            ('missing_plan', {'FAKE_BOAT_LIMITS': 'raw:' + json.dumps({'accountStatus': 'active', 'planIncluded': None})}),
            ('negative_remaining', {'FAKE_BOAT_LIMITS': 'raw:' + json.dumps({'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': -1})}),
            ('remaining_above_quota', {'FAKE_BOAT_LIMITS': 'raw:' + json.dumps({'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': 7201})}),
            ('bool_quota', {'FAKE_BOAT_LIMITS': 'raw:' + json.dumps({'subscriptionQuotaSeconds': True, 'subscriptionRemainingSeconds': False})}),
            ('bad_period_end', {'FAKE_BOAT_LIMITS': 'raw:' + json.dumps({'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': 5400, 'subscriptionCurrentPeriodEnd': '2030-02-30T00:00:00Z'})}),
            ('conflicting_period_end', {'FAKE_BOAT_LIMITS': 'raw:' + json.dumps({'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': 5400, 'subscriptionCurrentPeriodEnd': '2030-02-01T00:00:00Z', 'planIncluded': {'vmHours': 2.0, 'vmHoursRemaining': 1.5, 'periodEnd': '2030-03-01T00:00:00Z'}})}),
            ('bad_plan_included_type', {'FAKE_BOAT_LIMITS': 'raw:' + json.dumps({'subscriptionQuotaSeconds': 7200, 'subscriptionRemainingSeconds': 5400, 'planIncluded': 'broken'})}),
        ]
        for name, extra in cases:
            with self.subTest(case=name):
                code, stdout, stderr = self.run_usage(**extra)
                self.assertEqual((code, stderr), (0, ''))
                lane = self.assert_valid_response(stdout)['lanes'][0]
                self.assertEqual(lane['lane'], 'boat:plan:personal')
                self.assertEqual(lane['status'], 'unavailable')
                self.assertEqual(lane['reason'], 'probe-failed')
                self.assertEqual(lane['message'], 'probe failed')
                self.assertEqual(lane['windows'], [])
                self.assertNotIn('left', lane)
                self.assertNotIn(leak_marker, stdout + stderr)

        quick = os.path.join(self.folder, 'quick-driver')
        with open(quick, 'w', encoding='utf-8') as f:
            f.write(QUICK_USAGE % DRIVER)
        hold = os.path.join(self.folder, 'limits.hold')
        open(hold, 'w').close()
        try:
            code, stdout, stderr = self.run_usage(driver=quick, FAKE_LIMITS_HOLD=hold)
        finally:
            if os.path.exists(hold):
                os.remove(hold)
        self.assertEqual((code, stderr), (0, ''))
        lane = self.assert_valid_response(stdout)['lanes'][0]
        self.assertEqual(lane['status'], 'unavailable')
        self.assertEqual(lane['reason'], 'probe-failed')
        self.assertEqual(lane['message'], 'probe failed')
        self.assertNotIn('left', lane)

    def test_failed_read_and_safe_retry_keep_existing_state_without_starting_a_box(self):
        os.makedirs(self.state_dir, mode=0o700, exist_ok=True)
        saved_run = {'run': 'run-111111111111', 'sandbox': 'bx_fake0001', 'stopped': False, 'turns': []}
        with open(os.path.join(self.state_dir, 'run-111111111111.json'), 'w', encoding='utf-8') as f:
            json.dump(saved_run, f)
        with open(os.path.join(self.state_dir, 'run-111111111111.lock'), 'w', encoding='utf-8') as f:
            f.write('locked')
        initial_sandboxes = {
            'bx_fake0001': {'name': 'openwiz-run-111111111111', 'state': 'stopped', 'conversations': {}, 'interrupts': 0}
        }
        with open(self.boat_state, 'w', encoding='utf-8') as f:
            json.dump({'sandboxes': initial_sandboxes}, f)
        before_state = snapshot(self.state_dir)
        calls = os.path.join(self.folder, 'retry-calls.jsonl')

        code, stdout, stderr = self.run_usage(FAKE_BOAT_ARGS=calls, FAKE_BOAT_LIMITS='raw:{"subscriptionQuotaSeconds": 7200')
        self.assertEqual((code, stderr), (0, ''))
        lane = self.assert_valid_response(stdout)['lanes'][0]
        self.assertEqual((lane['status'], lane['reason']), ('unavailable', 'probe-failed'))
        self.assertEqual(snapshot(self.state_dir), before_state)

        code, stdout, stderr = self.run_usage(FAKE_BOAT_ARGS=calls, FAKE_BOAT_FAIL='limits')
        self.assertEqual((code, stderr), (0, ''))
        lane = self.assert_valid_response(stdout)['lanes'][0]
        self.assertEqual((lane['status'], lane['reason']), ('unavailable', 'probe-failed'))
        self.assertEqual(snapshot(self.state_dir), before_state)

        code, stdout, stderr = self.run_usage(FAKE_BOAT_ARGS=calls)
        self.assertEqual((code, stderr), (0, ''))
        lane = self.assert_valid_response(stdout)['lanes'][0]
        self.assertEqual(lane['status'], 'signed-in')
        self.assertEqual(lane['left'], {'amount': 5400, 'unit': 'seconds'})
        self.assertEqual(snapshot(self.state_dir), before_state)
        with open(self.boat_state, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['sandboxes'], initial_sandboxes)
        self.assertEqual(self.calls(calls), [['limits', '--org', 'personal', '--json']] * 3)

    def test_refuses_invalid_or_credential_stdin_without_calling_boat(self):
        calls = os.path.join(self.folder, 'refused-calls.jsonl')
        bad_inputs = [
            ('not_json', 'not json'),
            ('unknown_field', json.dumps({'accounts': [], 'extra': 1})),
            ('duplicate_key', '{"accounts": [], "accounts": []}'),
            ('duplicate_account', json.dumps({'accounts': [
                {'label': 'demo', 'harness': 'claude'},
                {'label': 'demo', 'harness': 'claude'},
            ]})),
            ('credential_label', json.dumps({'accounts': [{'label': TOKEN, 'harness': 'claude'}]})),
            ('credential_folder', json.dumps({'accounts': [
                {'label': 'demo', 'harness': 'claude',
                 'profile': {'variable': 'CLAUDE_CONFIG_DIR', 'folder': '~/' + TOKEN}}
            ]})),
        ]
        for name, raw in bad_inputs:
            with self.subTest(case=name):
                code, stdout, stderr = self.run_usage(raw_body=raw, FAKE_BOAT_ARGS=calls)
                self.assertEqual((code, stderr), (1, ''))
                err = json.loads(stdout)
                self.assertEqual(set(err), {'error', 'next'})
                self.assertNotEqual(err['error'], 'unknown command')
                if name.startswith('credential_'):
                    self.assertIn('credential', err['error'])
                self.assertNotIn(TOKEN, stdout + stderr)
        self.assertEqual(self.calls(calls), [])

    def test_usage_check_passes(self):
        proc = subprocess.run(
            [sys.executable, '-I', USAGE_CHECK, '--driver', DRIVER],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout.strip(), 'usage: pass')


if __name__ == '__main__':
    unittest.main()
