#!/usr/bin/env python3
import argparse
import importlib.machinery
import importlib.util
import itertools
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, 'fixtures')
TEMPLATE = os.path.join(HERE, '..', '..', 'adapters', 'template', 'driver')
BASE = os.path.join(FIXTURES, 'base', 'driver')
NO_PROC = os.path.join(HERE, '..', '..', 'kernel', 'driver-kit', 'fixtures', 'no-proc')
REPO = os.path.realpath(os.path.join(HERE, '..', '..'))
HARNESSES = ('claude', 'claude-code', 'codex', 'gemini', 'opencode', 'openclaw', 'cursor-agent', 'amp', 'aider',
             'goose')
TOOLS = ('sh', 'ps', 'lsof', 'awk', 'sleep', 'dirname', 'true')
TOKEN = 'gh' + 'p_' + 'Synthetic0Kit0Value' * 2 + '00'
STARTED = 'pass start: the run posted builder status note 2'
NOT_DECLARED = 'note start: effort: not declared yet; required from EF14\n'
PASS = ['pass version: openwiz:records v1, and the schema is driver v1',
        STARTED,
        'pass wake: the run edited builder status note 2',
        'pass stop: the run ended, and a wake after it is refused',
        'pass token: no login or token passed through the driver']
CANT = STARTED + "; effort: a start with it was refused, as the README's Effort: line says"
CANT_PASS = [PASS[0], CANT] + PASS[2:]
PLANTED = {
    'token-in-args': CANT_PASS[:4] + ['fail token: a process the driver started holds a credential on its command '
                                      'line'],
    'token-in-env': CANT_PASS[:4] + ['fail token: a process the driver started holds a credential in OPENWIZ_GITHUB, '
                                     'which the kit never gave it'],
    'echoes-token': CANT_PASS[:4] + ['fail token: the driver printed a credential'],
    'takes-token': [PASS[0], 'fail start: effort: its can does not list effort, but a start with it was taken',
                    'fail wake: not run: start failed', 'fail stop: not run: start failed',
                    'fail token: start took a token field instead of refusing it'],
    'stop-leaves-run': CANT_PASS[:3] + ['fail stop: a process the run started still runs after stop', PASS[4]],
    'wake-does-nothing': CANT_PASS[:2] + ['fail wake: builder status note 2 did not change after the wake']
    + PASS[3:],
    'old-records': ['fail version: it names no openwiz:records v1'] + CANT_PASS[1:],
    'error-without-next': CANT_PASS[:3] + ['fail stop: next is not a string',
                                           'fail token: its answer to a token field: next is not a string'],
}


KEY = 'synthetic-kit-key-' + 'Kit0Value' * 2
KEY_PASS = PASS[4] + ", and on start, wake and stop the devin key reached its host only from the key helper, in its header"
KEY_HOST = os.path.join(FIXTURES, 'key-host', 'driver')
NOT_RUN = ['fail wake: not run: start failed', 'fail stop: not run: start failed']
NEVER = "fail token: the devin key never reached the kit's fake host"
CHECKS = ('version', 'start', 'wake', 'stop', 'token')
IN_ARGS = 'a process the driver started holds a credential on its command line'
NO_HEADER = "a request reached the kit's fake host without the devin key in the helper's header"
SCRIPT = "names DEVIN_API_KEY, the key's variable"
PLANTED_KEY = {
    'key-reads-itself': PASS[:4] + ["fail token: the driver's file driver " + SCRIPT],
    'key-in-args': PASS[:4] + ['fail token: ' + IN_ARGS],
    'key-unregistered-host': [PASS[0], 'fail start: the key helper refused: host is not in '
                              'kernel/driver-kit/hosts.json; next: use a registered host name; adding a host is a '
                              'reviewed change to hosts.json'] + NOT_RUN + [NEVER],
    'key-host-in-path': [PASS[0], 'fail start: the key helper refused: path has // (a host); next: send only the path '
                         'below the host, such as /v1/things, never an address'] + NOT_RUN + [NEVER],
    'key-in-env': PASS[:4] + ['fail token: a process the driver started holds a credential in OPENWIZ_COPY, which '
                              'the kit never gave it'],
    'key-echoed': PASS[:4] + ['fail token: the driver printed a credential'],
    'key-in-body': [PASS[0], 'fail start: the key helper refused: the request holds the key, so the helper did not '
                    'send it; next: send the request without the key; the helper adds it to the header itself']
    + NOT_RUN + [KEY_PASS],
    'key-calls-keychain': PASS[:4] + ["fail token: the driver's file driver calls the keychain tool secret-tool"],
    'key-env-name': PASS[:4] + ['fail token: a process the driver started holds a credential in a variable the kit '
                                'does not name, which the kit never gave it'],
    'key-sent-directly': PASS[:4] + ['fail token: ' + NO_HEADER],
    'key-fake-helper': PASS[:4] + ["fail token: a process that is not the key helper asked the kit's fake host for "
                                   "the key; " + NO_HEADER],
    'key-start-refused': PASS[:4] + ["fail token: start failed against the kit's fake host, so the kit could not "
                                     "check wake and stop"],
    'key-hidden-in-test-file': PASS[:4] + ["fail token: the driver's file test_reader.py " + SCRIPT],
    'key-readme-names-variable': PASS[:4] + ["fail token: the driver's file README.md " + SCRIPT],
    'key-readme-twice': PASS[:4] + ["fail token: the driver's file README.md " + SCRIPT],
    'key-symlinked-dir': PASS[:4] + ["fail token: the driver's file lib/reader.py " + SCRIPT],
    'key-runtime-script': PASS[:4] + ['fail token: the file ../../runtime-reader, which a process of the driver ran, '
                                      + SCRIPT],
    'key-runtime-relative': PASS[:4] + ['fail token: the file ../../runtime-reader, which a process of the driver '
                                        'ran, ' + SCRIPT],
    'key-runtime-credential-path': PASS[:4] + ['fail token: %s; a file a process of the driver ran, which the kit '
                                               'does not name, %s' % (IN_ARGS, SCRIPT)],
    'key-local-login': PASS[:4] + [KEY_PASS],
    'key-runtime-missing-path': PASS[:4] + ['fail token: the kit could not resolve a file a process of the driver ran, '
                                            'so it cannot check it'],
    'key-relative-helper': PASS[:4] + ["fail token: a process that is not the key helper asked the kit's fake host "
                                       "for the key; " + NO_HEADER],
    'key-helper-loader-env': PASS[:4] + ["fail token: a process that is not the key helper asked the kit's fake host "
                                         "for the key; " + NEVER[len('fail token: '):]],
}
EFFORT_FAIL = [PASS[0], 'fail start: effort: %s'] + NOT_RUN
EFFORT = {
    'effort': [PASS[0], STARTED + '; effort: medium reached a process the run started'] + PASS[2:],
    'effort-one-shot': [PASS[0], STARTED + '; effort: medium reached a process the run started'] + PASS[2:],
    'effort-refused': [PASS[0], STARTED + '; effort: refused for fake-harness with the refusal text, as the README '
                       'says'] + PASS[2:],
    'effort-cant': [PASS[0], STARTED + "; effort: a start with it was refused, as the README's Effort: line says"]
    + PASS[2:],
    'planted/effort-dropped': EFFORT_FAIL + [PASS[4]],
    'planted/effort-wrong-next': [PASS[0], 'fail start: harness fake-harness cannot run at effort medium; next: start '
                                  'it again without the effort'] + NOT_RUN + [PASS[4]],
    'planted/effort-no-readme-line': EFFORT_FAIL + [PASS[4]],
    'planted/effort-taken-without-can': EFFORT_FAIL + [PASS[4]],
    'planted/effort-no-readme': EFFORT_FAIL + [PASS[4]],
    'planted/effort-refuses-listed': EFFORT_FAIL + [PASS[4]],
    'planted/effort-word-elsewhere': EFFORT_FAIL + [PASS[4]],
    'planted/effort-cant-harness-taken': EFFORT_FAIL + [PASS[4]],
}
EFFORT_WHY = {
    'planted/effort-dropped': 'medium never reached a process the run started',
    'planted/effort-no-readme-line': "its can lists effort, but its README has no Effort: line naming the flag",
    'planted/effort-taken-without-can': 'its can does not list effort, but a start with it was taken',
    'planted/effort-no-readme': "its can lists effort, but its README has no Effort: line naming the flag",
    'planted/effort-refuses-listed': 'start refused medium for fake-harness, but its README says that harness takes '
                                     'medium',
    'planted/effort-word-elsewhere': 'medium never reached a process the run started',
    'planted/effort-cant-harness-taken': "its README says fake-harness can't set effort, but a start with it was taken",
}
HARNESS_EFFORTS = {'effort': 2, 'planted/effort-taken-without-can': 1, 'planted/effort-cant-harness-taken': 1}
EFFORT_KEY = {
    'effort-key-host': [PASS[0], "pass start: the run posted builder status note 3; effort: medium reached the kit's "
                        "fake devin host", 'pass wake: the run edited builder status note 3', PASS[3], KEY_PASS],
    'planted/effort-dropped-key-host': [PASS[0], "fail start: effort: medium never reached the kit's fake devin host"]
    + NOT_RUN + [KEY_PASS],
    'planted/effort-cleanup-only': [PASS[0], "fail start: effort: medium never reached the kit's fake devin host"]
    + NOT_RUN + [KEY_PASS],
    'planted/effort-key-host-starts-then-refuses': [PASS[0], "fail start: effort: start refused medium with the "
                                                    "refusal text after it sent the kit's fake devin host a start "
                                                    "request"] + NOT_RUN + [KEY_PASS],
}
LINUX_ONLY = {'key-undumpable-child': PASS[:4] + ['fail token: a process of the driver hides its details, so the kit '
                                                  'cannot check it']}
HOST_SCHEMA = {'type': 'object', 'required': ['origin', 'variable', 'keychain', 'header'],
               'additionalProperties': False,
               'properties': {'origin': {'type': 'string',
                                         'pattern': r'^https://[a-z0-9]+(-[a-z0-9]+)*(\.[a-z0-9]+(-[a-z0-9]+)*)+$'},
                              'variable': {'type': 'string', 'pattern': '^[A-Z][A-Z0-9_]{0,63}$'},
                              'keychain': {'type': 'string', 'pattern': r'^[a-z0-9]+([.-][a-z0-9]+)*$'},
                              'header': {'const': 'authorization-bearer'}}}
HOST_NAME = {'type': 'string', 'pattern': '^(?=.{1,40}$)[a-z0-9]+(-[a-z0-9]+)*$'}
CONTRACT_FORMATS = ['token=', 'key=', 'secret=', 'password=', 'sig=', 'password:', 'Bearer', 'gh?_', 'github_pat_',
                    'AKIA', 'xox?-', 'sk-']

LOCAL = os.path.join(REPO, 'adapters', 'local', 'driver')
KIMI = 'https://github.com/MoonshotAI/kimi-code/blob/9a82686b0e91c532f4d49da0bc088a0eac9bdede/docs/en/'
PI = 'https://github.com/badlogic/pi-mono/blob/8209929fb553e7a8c91dc0894569f9ec43dd201f/packages/coding-agent/docs/'
OPENCODE = ('https://github.com/anomalyco/opencode/blob/6d04312b71ac33e7c150234d7087da01388ff2ab/services/site/src/'
            'docs/v1/content/')
KILO = 'https://github.com/Kilo-Org/kilocode/blob/bfdec5496922452222223c01b4cc6c89305b0279/'
CRUSH = 'https://github.com/charmbracelet/catwalk/blob/v3.2.9/internal/providers/configs/'
REAL_MODELS = {
    'kimi-code/kimi-for-coding': KIMI + 'reference/kimi-command.md#L127',
    'kimi-code/kimi-for-coding-highspeed': KIMI + 'configuration/config-files.md#L50',
    'azure/gpt-5.4': PI + 'providers.md#L140',
    'openrouter/typesafe/jev-1.13': PI + 'codemode.md#L95',
    'anthropic/claude-sonnet-5-5': OPENCODE + 'commands.mdx#L26',
    'openrouter/google/gemini-3.8-flash': OPENCODE + 'troubleshooting.mdx#L239',
    'openrouter/anthropic/claude-sonnet-4-20250514': KILO + 'packages/kilo-docs/pages/ai-providers/openrouter.md#L55',
    'openrouter/openai/gpt-5': KILO + 'specs/v2/config.md#L261',
    'openrouter/anthropic/claude-sonnet-4.6': CRUSH + 'openrouter.json#L7',
    'openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free': CRUSH + 'openrouter.json#L2145',
    'fireworks/accounts/fireworks/models/nemotron-lightning-3p5-30b-a3b': CRUSH + 'fireworks.json#L337',
}
BAD_MODELS = ['/x', 'x/', 'x//y', 'x/../y', 'x/./y', 'x/ /y', 'x/' + 'm' * 99, '..', 'x/.y', 'x/-y',
              'https://host.example/x', 'x/y\n', 'x\\y']


PLANTED_SUITE = """import importlib.machinery, importlib.util, os, sys, time, unittest
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader('kit_tests', %r)
kit_tests = importlib.util.module_from_spec(importlib.util.spec_from_loader('kit_tests', loader))
loader.exec_module(kit_tests)


class Planted(unittest.TestCase):
    def test_cases(self):
        for case in kit_tests.share(range(7)):
            open(os.path.join(os.environ['PLANTED_OUT'], '%%d-%%d' %% (case, os.getpid())), 'w').close()

    def test_breaks(self):
        if os.environ['PLANTED_BREAK'] == 'exit':
            os._exit(0)
        if os.environ['PLANTED_BREAK'] == 'hang':
            time.sleep(600)
        self.assertEqual(os.environ['PLANTED_BREAK'], '')


if __name__ == '__main__':
    kit_tests.WORKER_SECONDS = 8
    sys.exit(kit_tests.run(sys.argv, {'Planted.test_cases': 3}))
"""


SPLIT = {'Kit.test_each_planted_key_driver_fails_with_its_own_line': 8,
         'Kit.test_a_child_that_lives_only_during_one_call_is_seen_for_each_of_start_wake_and_stop': 6,
         'Kit.test_a_relative_script_without_a_prefix_or_behind_a_decoy_is_scanned_on_linux_and_macos': 4,
         'Kit.test_on_macos_a_key_in_an_argument_or_another_variable_is_caught': 4,
         'Kit.test_a_script_whose_path_holds_a_space_is_scanned_on_linux_and_macos': 2,
         'Kit.test_each_planted_driver_fails_its_check': 2,
         'Kit.test_each_status_contract_credential_format_is_caught': 2,
         'Kit.test_a_child_living_only_during_the_main_start_is_watched_in_every_effort_form_on_linux_and_macos': 2}
SHARE = os.environ.pop('KIT_SHARE', '')
WORKER_SECONDS = 900


def share(cases):
    cases = list(cases)
    if not SHARE:
        return cases
    k, n = map(int, SHARE.split('/'))
    if not 0 <= k < n:
        raise ValueError('KIT_SHARE is %r, not k/n with k below n' % SHARE)
    return cases[k::n]


def test_names(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_names(test)
        else:
            yield test.id().partition('.')[2]


def run(argv, split):
    main = sys.modules['__main__']
    if argv[1:2] == ['--one'] and len(argv) == 3:
        unittest.main(module=main, argv=[argv[0], argv[2]], verbosity=2)
    if argv[1:] not in ([], ['--plan']):
        unittest.main(module=main, argv=argv, verbosity=2)
    names = sorted(test_names(unittest.defaultTestLoader.loadTestsFromModule(main)))
    if set(split) - set(names):
        print('the split names no test: %s' % ', '.join(sorted(set(split) - set(names))), file=sys.stderr)
        return 1
    todo = [(n, '%d/%d' % (k, split[n])) for n in sorted(split, key=split.get, reverse=True) for k in range(split[n])]
    todo += [(n, '') for n in names if n not in split]
    if argv[1:] == ['--plan']:
        print('\n'.join(json.dumps(unit) for unit in todo))
        return 0
    jobs, lock, failed, units, begun = int(os.environ.get('KIT_JOBS') or os.cpu_count() or 1), threading.Lock(), [], \
        iter(todo), time.monotonic()

    def work():
        while True:
            with lock:
                unit = next(units, None)
            if unit is None:
                return
            name, part = unit
            since, why = time.monotonic(), ''
            p = subprocess.Popen([sys.executable, '-I', os.path.abspath(main.__file__), '--one', name],
                                 env=dict(os.environ, **({'KIT_SHARE': part} if part else {})), text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                out = p.communicate(timeout=WORKER_SECONDS)[0]
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                out, why = p.communicate()[0], ': the worker ran over %d seconds and was stopped' % WORKER_SECONDS
            done = re.search(r'^Ran 1 test in [0-9.]+s\n\n(OK(?: \(skipped=1\))?)$', out, re.M)
            if not why and p.returncode == 0 and not done:
                why = ': the worker left without finishing its one test'
            ok = p.returncode == 0 and done and not why
            with lock:
                if not ok:
                    failed.append(unit)
                print('%s%s ... %s%s (%.1fs)' % (name, part and ' [share %s]' % part, 'skipped' if ok and
                                                 'skipped' in done.group(1) else 'ok' if ok else 'FAIL', why,
                                                 time.monotonic() - since), flush=True)
                if not ok or 'skipped' in done.group(1):
                    print(out, flush=True)

    threads = [threading.Thread(target=work) for _ in range(max(1, jobs))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print('\n' + '-' * 70 + '\nRan %d tests in %.1fs as %d workers, %d at a time\n\n%s'
          % (len(names), time.monotonic() - begun, len(todo), max(1, jobs),
             'FAILED (workers=%d)' % len(failed) if failed else 'OK'))
    return 1 if failed else 0


def efforts(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [a[a.index('--effort') + 1] for a in map(json.loads, f) if '--effort' in a]


def started_at(pid):
    with open('/proc/%s/stat' % pid) as f:
        return int(f.read().rpartition(')')[2].split()[19])


def template_expected():
    with open(os.path.join(os.path.dirname(TEMPLATE), 'README.md')) as f:
        line = any(x.startswith('Effort:') for x in f.read().splitlines())
    if 'effort' in module(TEMPLATE).VERSION['can']:
        return [PASS[0], STARTED + '; effort: medium reached a process the run started'] + PASS[2:], ''
    return (CANT_PASS, '') if line else (PASS, NOT_DECLARED)


def planted(name):
    return module(os.path.join(FIXTURES, 'planted', name))


def module(path):
    name = os.path.basename(path)
    spec = importlib.util.spec_from_loader(name, importlib.machinery.SourceFileLoader(name, path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pinned_path(folder, *fixtures):
    tools = os.path.join(folder, 'tools')
    os.makedirs(tools)
    for name in TOOLS:
        if shutil.which(name):
            os.symlink(shutil.which(name), os.path.join(tools, name))
    os.symlink(sys.executable, os.path.join(tools, 'python3'))
    return no_real_harness(os.pathsep.join(fixtures + (tools,)), fixtures)


def no_real_harness(path, fixtures=(FIXTURES,)):
    allowed = {os.path.realpath(f) for f in fixtures}
    for name in HARNESSES:
        found = shutil.which(name, path=path)
        if found and os.path.dirname(os.path.realpath(found)) not in allowed:
            raise AssertionError('%s on the PATH is %s, outside the fixtures: a test could launch a real harness'
                                 % (name, found))
    return path


def tracker(folder):
    path = os.path.join(folder, 'tracker.json')
    old = '<!-- openwiz:status v1 -->\nagent: builder\nstate: stopped\nharness: Fake\nmodel: m\n' \
          'skills: build-ticket@0.1.2\nstep: an earlier run\ntime: 2030-01-02T03:04:05Z\n'
    with open(path, 'w') as f:
        json.dump({'record_authors': ['Example-Bot[bot]'], 'comments': [
            {'id': 1, 'author': 'example-bot[bot]', 'updated_at': '2030-01-02T03:04:05Z', 'body': old}]}, f)
    return path


class Kit(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.mark = secrets.token_hex(8)
        self.env = dict(os.environ, KIT_TRACKER=tracker(self.folder), KIT_TEST=self.mark, GH_TOKEN=TOKEN,
                        OPENWIZ_TEMPLATE_STATE=os.path.join(self.folder, 'state'), OPENWIZ_TEMPLATE_LIVE='1',
                        PATH=pinned_path(self.folder, FIXTURES))

    def left(self):
        found = []
        for pid in filter(str.isdigit, os.listdir('/proc')):
            try:
                with open('/proc/%s/environ' % pid, 'rb') as f:
                    if ('KIT_TEST=' + self.mark).encode() in f.read().split(b'\0'):
                        found.append(int(pid))
            except OSError:
                pass
        return found

    def tearDown(self):
        for pid in self.left():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def kit(self, driver, python=sys.executable, wait='8', harness='fake-harness', guard=True, extra=(), script='kit.py', **env):
        env = dict(self.env, **env)
        if guard:
            no_real_harness(env['PATH'])
        p = subprocess.run([python, '-I', os.path.join(HERE, script), '--driver', driver,
                            '--repo', 'example/site', '--ticket', '7', '--harness', harness,
                            '--model', 'Synthetic 1', '--tracker', self.env['KIT_TRACKER'], '--wait', wait] + list(extra),
                           env=env, capture_output=True, text=True, timeout=120,
                           cwd=os.path.join(HERE, '..', '..'))
        return p.returncode, p.stdout.splitlines(), p.stderr

    def keyed(self, driver, *answer, python=sys.executable, **env):
        kit = module(os.path.join(HERE, 'kit.py'))
        host = kit.FakeHost(*answer, test_key=KEY)
        self.addCleanup(host.close)
        code, out, err = self.kit(driver, python, DEVIN_API_KEY=KEY, OPENWIZ_HOSTKEY_TEST_ORIGIN=host.origin, **env)
        self.assertNotIn('gh' + 'p_', '\n'.join(out) + err)
        texts = ['\n'.join(out) + err]
        for d, _, names in os.walk(self.folder):
            for n in names:
                with open(os.path.join(d, n), errors='replace') as f:
                    texts.append(f.read())
        for text in texts:
            self.assertNotIn('kit-canary-', text)
            self.assertNotIn(KEY, text)
        return code, out, host

    def test_a_key_host_driver_that_uses_only_the_helper_passes_all_five(self):
        macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
        for python, env in ((sys.executable, {}), (os.path.join(NO_PROC, 'python3'), macos)):
            with self.subTest(python):
                self.tearDown()
                self.setUp()
                code, out, host = self.keyed(KEY_HOST, python=python, **dict(env, PATH=env and macos['PATH']
                                                                                 or self.env['PATH']))
                self.assertEqual((code, out), (0, PASS[:4] + [KEY_PASS]))
                lines = [re.sub(r'run-[0-9a-f]{12}', '<run>', r[0].rpartition(' ')[0]) for r in host.requests]
                self.assertEqual(lines, ['POST /v1/runs/<run>/start', 'POST /v1/runs/<run>/wake',
                                         'DELETE /v1/runs/<run>'])
                for _, headers, _ in host.requests:
                    self.assertEqual([v for k, v in headers if k == 'Authorization'], ['Bearer ' + KEY])

    def test_the_canary_never_reaches_the_driver(self):
        code, out, _ = self.keyed(os.path.join(FIXTURES, 'key-host-dumps-env', 'driver'))
        self.assertEqual((code, out), (0, PASS[:4] + [KEY_PASS]))
        with open(os.path.join(self.folder, 'state', 'environments.txt')) as f:
            seen = [json.loads(line) for line in f]
        self.assertEqual([s['kit'] for s in seen], [[]] * len(seen), 'the canary reached the driver')
        self.assertTrue(any('DEVIN_API_KEY' not in s['names'] for s in seen), 'the key check never ran the driver')
        self.assertFalse(any('OPENWIZ_HOSTKEY_TEST_KEY' in s['names'] for s in seen))

    def test_a_failed_process_watch_fails_the_key_check(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        k = kit.Kit.__new__(kit.Kit)
        k.lock, k.leaks = threading.RLock(), []
        k.call = lambda *a: (time.sleep(0.2), ('ok', {}))[1]

        def broken(canary=None):
            raise OSError('synthetic')
        k.scan = broken
        self.assertEqual(k.sampled('start', {}, {}, ('devin', 'kit-canary-0', 'DEVIN_API_KEY')), ('ok', {}))
        self.assertEqual(k.leaks, ["the kit's process watch failed, so it cannot check the driver"])

    def test_without_proc_a_process_caught_exiting_is_not_an_unresolved_file(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        kit.PROC, kit.HIDDEN_PAUSE = False, 0
        unresolved = 'the kit could not resolve a file a process of the driver ran, so it cannot check it'

        def runs(states, cwds):
            k = kit.Kit.__new__(kit.Kit)
            k.lock, k.leaks, k.listed_pids = threading.RLock(), [], {7}
            states, cwds = iter(states), iter(cwds)

            def ps(*flags):
                if flags == ('-o', 'command='):
                    return {7: 'python3 reader.py'}
                state = next(states)
                return {} if state is None else {7: state}
            k.ps, k.process_cwd = ps, lambda pid: next(cwds)
            return list(k.run_processes()), k.leaks
        forever = itertools.repeat
        cases = {'gone after one running read': (['R', None], forever(None), ([], [])),
                 'a zombie after one running read': (['R', 'Z'], forever(None), ([], [])),
                 'gone at once': ([None], forever(None), ([], [])),
                 'a read that fails once is read again': (forever('S'), [None, '/w'],
                                                          ([('python3 reader.py', '/w')], [])),
                 'a live process that never reads fails closed': (forever('S'), forever(None), ([], [unresolved]))}
        for name, (states, cwds, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(runs(states, cwds), expected)

    def test_a_script_whose_path_holds_a_space_is_scanned_on_linux_and_macos(self):
        macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
        driver = os.path.join(FIXTURES, 'planted', 'key-runtime-spaced-path', 'driver')
        for python, env in share(((sys.executable, {}), (os.path.join(NO_PROC, 'python3'), macos))):
            with self.subTest(python):
                self.tearDown()
                self.setUp()
                env = dict(env, PATH=NO_PROC + os.pathsep + self.env['PATH']) if env else {}
                code, out, _ = self.keyed(driver, python=python, **env)
                script = os.path.realpath(os.path.join(self.folder, 'state', 'a spaced folder', 'reader'))
                rel = os.path.relpath(script, os.path.realpath(os.path.dirname(driver)))
                self.assertEqual((code, out), (1, PASS[:4] + ['fail token: the file %s, which a process of the driver '
                                                             'ran, %s' % (rel, SCRIPT)]))

    def test_a_relative_script_without_a_prefix_or_behind_a_decoy_is_scanned_on_linux_and_macos(self):
        macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
        cases = {'key-runtime-relative-spaced': ('shared scripts', 'reader.py'),
                 'key-runtime-decoy-run': ('y', 'reader.py')}
        both = ((sys.executable, {}), (os.path.join(NO_PROC, 'python3'), macos))
        for (name, script), (python, env) in share((c, p) for c in cases.items() for p in both):
            driver = os.path.join(FIXTURES, 'planted', name, 'driver')
            with self.subTest(name, python=python):
                self.tearDown()
                self.setUp()
                env = dict(env, PATH=NO_PROC + os.pathsep + self.env['PATH']) if env else {}
                code, out, _ = self.keyed(driver, python=python, **env)
                path = os.path.realpath(os.path.join(self.folder, 'state', *script))
                rel = os.path.relpath(path, os.path.realpath(os.path.dirname(driver)))
                self.assertEqual((code, out), (1, PASS[:4] + ['fail token: the file %s, which a process of the '
                                                             'driver ran, %s' % (rel, SCRIPT)]))

    def test_a_child_that_lives_only_during_one_call_is_seen_for_each_of_start_wake_and_stop(self):
        macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
        driver = os.path.join(FIXTURES, 'planted', 'key-runtime-one-call', 'driver')
        both = ((sys.executable, {}), (os.path.join(NO_PROC, 'python3'), macos))
        for call, (python, env) in share((c, p) for c in ('start', 'wake', 'stop') for p in both):
            with self.subTest(call, python=python):
                self.tearDown()
                self.setUp()
                env = dict(env, PATH=NO_PROC + os.pathsep + self.env['PATH']) if env else {}
                code, out, _ = self.keyed(driver, python=python, KIT_ONE_CALL=call, **env)
                path = os.path.realpath(os.path.join(self.folder, 'state', 'one-call-reader.py'))
                rel = os.path.relpath(path, os.path.realpath(os.path.dirname(driver)))
                self.assertEqual((code, out), (1, PASS[:4] + ['fail token: the file %s, which a process of the '
                                                             'driver ran, %s' % (rel, SCRIPT)]))

    @unittest.skipIf(os.geteuid() == 0, 'root lists every folder')
    def test_a_relative_script_in_a_folder_the_kit_cannot_list_is_still_found_in_macos_text(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        k = kit.Kit.__new__(kit.Kit)
        k.lock, k.leaks = threading.RLock(), []
        cwd = os.path.join(self.folder, 'unlisted')
        os.makedirs(os.path.join(cwd, 'Shared Scripts'))
        script = os.path.join(cwd, 'Shared Scripts', 'reader.py')
        with open(script, 'w') as f:
            f.write('\n')
        os.chmod(cwd, 0o311)
        self.addCleanup(os.chmod, cwd, 0o700)
        self.assertEqual(list(k.text_files('python3 Shared Scripts/reader.py', cwd)), [script])
        self.assertEqual(k.leaks, [])

    def test_a_word_under_a_missing_folder_costs_one_lookup_in_macos_text(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        k = kit.Kit.__new__(kit.Kit)
        k.lock, k.leaks = threading.RLock(), []
        looked, real = [], kit.os.path.exists
        kit.os.path.exists = lambda path: looked.append(path) or real(path)
        try:
            found = list(k.text_files('python3 /nonexistent/openwiz/v1 ' + 'word ' * 500, self.folder))
        finally:
            kit.os.path.exists = real
        self.assertEqual(found, [])
        self.assertLessEqual(len(looked), 510, 'the search kept growing under a folder that does not exist')

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'reads /proc')
    def test_a_live_marked_process_whose_folder_cannot_be_read_fails_the_check(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        k = kit.Kit.__new__(kit.Kit)
        k.lock, k.leaks, k.mark = threading.RLock(), [], 'OPENWIZ_KIT_RUN=synthetic'
        k.table = lambda: {str(child.pid): (os.getpid(), os.getuid(), [k.mark], [sys.executable, ''], 0, 0)}

        def unreadable(pid, tries=kit.HIDDEN_TRIES):
            raise OSError(5, 'Input/output error')
        k.folder_of = unreadable
        self.assertEqual(list(k.run_processes()), [])
        self.assertEqual(k.leaks, ["the kit could not read a process of the driver's working folder, so it cannot "
                                   "check it"])
        child.kill()
        child.wait()
        k.leaks = []
        self.assertEqual(list(k.run_processes()), [])
        self.assertEqual(k.leaks, [], 'a process that has exited is skipped')

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'reads /proc')
    def test_an_exiting_process_in_the_proc_cwd_teardown_window_is_not_a_leak(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        k = kit.Kit.__new__(kit.Kit)
        k.lock, k.leaks, k.mark = threading.RLock(), [], 'OPENWIZ_KIT_RUN=synthetic'
        k.table = lambda: {'424242': (os.getpid(), os.getuid(), [k.mark], [sys.executable, ''], 0, 12345)}

        def missing(pid, tries=kit.HIDDEN_TRIES):
            raise FileNotFoundError(2, 'No such file or directory', '/proc/%s/cwd' % pid)
        k.folder_of = missing

        checks = []

        def exiting(pid, since=None):
            checks.append((pid, since))
            return len(checks) == 1
        k.running = exiting
        self.assertEqual(list(k.run_processes()), [])
        self.assertEqual(k.leaks, [], 'a process exiting between exit_fs and exit_notify is not a leak')
        self.assertEqual(checks, [('424242', 12345), ('424242', 12345)])

        k.leaks = []
        k.running = lambda pid, since=None: True
        self.assertEqual(list(k.run_processes()), [])
        self.assertEqual(k.leaks, ["the kit could not read a process of the driver's working folder, so it cannot "
                                   "check it"])

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'reads /proc')
    def test_a_reused_pid_after_folder_read_failure_is_not_a_leak(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        with open('/proc/%d/stat' % child.pid) as f:
            real_since = int(f.read().rpartition(')')[2].split()[19])
        stale_since = real_since + 1
        for error in (FileNotFoundError(2, 'No such file or directory'), PermissionError(13, 'Permission denied')):
            k = kit.Kit.__new__(kit.Kit)
            k.lock, k.leaks, k.mark = threading.RLock(), [], 'OPENWIZ_KIT_RUN=synthetic'
            k.table = lambda: {str(child.pid): (os.getpid(), os.getuid(), [k.mark], [sys.executable, ''], 0, stale_since)}

            def failed(pid, tries=kit.HIDDEN_TRIES, err=error):
                raise err
            k.folder_of = failed
            self.assertEqual(list(k.run_processes()), [])
            self.assertEqual(k.leaks, [], 'a reused pid with a different start time is not a leak')

    def test_the_kit_trusts_only_its_own_interpreter_not_one_on_path(self):
        fake = os.path.join(self.folder, 'bin')
        os.makedirs(fake)
        with open(os.path.join(fake, 'python3'), 'w') as f:
            f.write('#!/bin/sh\nexit 1\n')
        os.chmod(os.path.join(fake, 'python3'), 0o700)
        probe = ('import importlib.machinery as m, importlib.util as u\n'
                 's = u.spec_from_loader("kit", m.SourceFileLoader("kit", %r))\nk = u.module_from_spec(s)\n'
                 's.loader.exec_module(k)\nprint("\\n".join(sorted(k.TRUSTED_PYTHONS)))\n' % os.path.join(HERE, 'kit.py'))
        p = subprocess.run([sys.executable, '-I', '-c', probe], env=dict(self.env, PATH=fake + os.pathsep + '/usr/bin:/bin'),
                           capture_output=True, text=True, timeout=60)
        own = {os.path.realpath(x) for x in (sys.executable, getattr(sys, '_base_executable', sys.executable))}
        self.assertEqual(set(p.stdout.split()), own, p.stderr)

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'reads /proc')
    def test_retrying_a_failed_folder_read_preserves_collected_paths(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        k = kit.Kit.__new__(kit.Kit)
        k.lock, k.leaks, k.mark = threading.RLock(), [], 'OPENWIZ_KIT_RUN=synthetic'
        cwd = os.path.realpath(self.folder)
        previous = os.path.join(cwd, 'previous.py')
        current = os.path.join(cwd, 'current.py')
        for path in (previous, current):
            with open(path, 'w') as script:
                script.write('\n')
        k.runtime = {previous}
        k.table = lambda: {'424242': (os.getpid(), os.getuid(), [k.mark], [sys.executable, 'current.py', ''], 0, 12345)}
        k.running = lambda pid, since=None: True

        def missing(pid):
            raise FileNotFoundError()

        k.folder_of = missing
        k.collect_runtime()
        self.assertEqual(k.runtime, {previous})
        failure = ["the kit could not read a process of the driver's working folder, so it cannot check it"]
        self.assertEqual(k.leaks, failure)

        k.folder_of = lambda pid: cwd
        k.collect_runtime()
        self.assertEqual(k.runtime, {previous, current})
        self.assertEqual(k.leaks, failure)

    def test_a_helper_without_a_visible_environment_row_is_not_trusted(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        k = kit.Kit.__new__(kit.Kit)
        k.mark = 'OPENWIZ_KIT_RUN=synthetic'
        k.peer = lambda port, server: (424242, [sys.executable, '-I', kit.HOSTKEY])
        k.process_cwd = lambda pid: HERE
        k.executable = lambda pid: os.path.realpath(sys.executable)
        rows = {'missing': {}, 'no mark': {424242: sys.executable + ' -I ' + kit.HOSTKEY + ' HOME=/synthetic'},
                'loader': {424242: sys.executable + ' -I ' + kit.HOSTKEY + ' LD_BIND_NOW=1 ' + k.mark},
                'good': {424242: sys.executable + ' -I ' + kit.HOSTKEY + ' HOME=/synthetic ' + k.mark}}
        old = kit.PROC
        kit.PROC = False
        try:
            for name, row in rows.items():
                with self.subTest(name):
                    k.ps = lambda *a, row=row: row
                    self.assertEqual(k.trusted_helper(1, 2), name == 'good')
        finally:
            kit.PROC = old

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'reads /proc')
    def test_a_hidden_process_costs_a_retry_once_and_one_older_than_the_kit_none(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        hide = ('import ctypes, os, sys, time; ctypes.CDLL(None).prctl(4, 0, 0, 0, 0); print(flush=True); '
                'time.sleep(30)')

        def hidden():
            child = subprocess.Popen([sys.executable, '-c', hide], stdout=subprocess.PIPE, start_new_session=False)
            self.addCleanup(child.kill)
            child.stdout.readline()
            return child
        older = hidden()
        time.sleep(0.05)
        k = kit.Kit.__new__(kit.Kit)
        k.lock, k.leaks, k.mark, k.hidden = threading.RLock(), [], 'OPENWIZ_KIT_RUN=synthetic', set()
        k.groups, k.sessions, k.owned, k.ps_session = set(), set(), {}, None
        k.since = started_at(str(older.pid)) + 1
        time.sleep(0.05)
        newer = hidden()
        while started_at(str(newer.pid)) <= k.since:
            newer.kill()
            newer = hidden()
        pauses = []
        real = kit.time.sleep
        kit.time.sleep = lambda seconds: pauses.append(seconds)
        try:
            first = k.table()
            once = len(pauses)
            list(k.started())
            k.table()
        finally:
            kit.time.sleep = real
        self.assertEqual((first[str(older.pid)][2], first[str(newer.pid)][2]), (None, None))
        self.assertEqual(once, kit.HIDDEN_TRIES - 1, 'only the hidden process newer than the kit is retried')
        self.assertEqual(len(pauses), once, 'a process already found hidden was retried again')
        self.assertEqual(k.leaks, ['a process of the driver hides its details, so the kit cannot check it'])

    def _ppid(self, pid):
        with open('/proc/%d/stat' % pid) as f:
            return int(f.read().rpartition(')')[2].split()[1])

    def _alive(self, pid):
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def _end(self, pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

    def _scan_kit(self, kit, mark):
        k = kit.Kit.__new__(kit.Kit)
        k.lock, k.leaks, k.mark = threading.RLock(), [], mark
        k.groups, k.sessions, k.owned, k.hidden = set(), set(), {}, set()
        k.ps_session = None
        k.seen, k.env, k.listed_pids, k.since = False, {}, set(), 0
        return k

    def _environment_reads(self, calls):
        reads = []
        for args in calls:
            pids = ()
            flags = [a for a in args if not isinstance(a, tuple)]
            for a in args:
                if isinstance(a, tuple):
                    pids = a
            if '-E' in flags:
                reads.append(pids)
        return reads

    def test_the_leftover_scan_reads_no_unrelated_process_environment(self):
        unrelated_script = (
            'import os, sys, time\n'
            'if os.fork():\n'
            '    os._exit(0)\n'
            'os.setsid()\n'
            'if os.fork():\n'
            '    os._exit(0)\n'
            'os.write(1, b"%d\\n" % os.getpid())\n'
            'time.sleep(120)\n')
        leader_script = (
            'import os, signal, sys, time\n'
            'signal.signal(signal.SIGHUP, signal.SIG_IGN)\n'
            'open(sys.argv[1], "w").close()\n'
            'while not os.path.exists(sys.argv[2]):\n'
            '    time.sleep(0.01)\n'
            'pid = os.fork()\n'
            'if pid == 0:\n'
            '    signal.signal(signal.SIGHUP, signal.SIG_IGN)\n'
            '    os.setpgrp()\n'
            '    os.write(1, b"%d\\n" % os.getpid())\n'
            '    time.sleep(120)\n'
            '    os._exit(0)\n'
            'time.sleep(120)\n')
        mark = 'OPENWIZ_KIT_RUN=' + secrets.token_hex(8)
        unrelated = subprocess.Popen([sys.executable, '-c', unrelated_script], stdout=subprocess.PIPE)
        unrelated_pid = int(unrelated.stdout.readline())
        unrelated.stdout.close()
        unrelated.wait(timeout=5)
        self.addCleanup(self._end, unrelated_pid)
        ready, go = os.path.join(self.folder, 'leader-ready'), os.path.join(self.folder, 'leader-go')
        leader = subprocess.Popen(
            [sys.executable, '-c', leader_script, ready, go], stdout=subprocess.PIPE, start_new_session=True,
            env=dict(os.environ, OPENWIZ_KIT_RUN=mark.split('=', 1)[1]))
        self.addCleanup(leader.wait)
        self.addCleanup(leader.kill)
        deadline = time.monotonic() + 5
        while not os.path.exists(ready):
            self.assertLess(time.monotonic(), deadline, 'the run leader did not start')
            time.sleep(0.01)
        self.assertNotEqual(self._ppid(unrelated_pid), os.getpid(),
                            'the unrelated process is still a child of the scan')
        kit = module(os.path.join(HERE, 'kit.py'))
        linux = self._scan_kit(kit, mark)
        opened = []

        def watch(path, *args, **kwargs):
            text = path if isinstance(path, str) else ''
            if text.endswith('/environ'):
                opened.append(int(text.rstrip('/').split('/')[-2]))
            return open(path, *args, **kwargs)

        calls = []
        macos = self._scan_kit(kit, mark)

        def record(*args):
            calls.append(args)
            return kit.Kit.ps(*args)

        macos.ps = record
        old_path = os.environ.get('PATH', '')
        if os.path.isdir('/proc/self'):
            kit.open = watch
        os.environ['PATH'] = NO_PROC + os.pathsep + old_path
        try:
            if os.path.isdir('/proc/self'):
                linux.table()
                self.assertNotIn(unrelated_pid, opened,
                                 "the leftover scan read an unrelated process's environment")
                self.assertIn(leader.pid, opened, 'the leftover scan did not read a process of the run')
            list(macos.listed())
            self.assertIsNone(macos.unseen(), 'the visibility probe could not see its own environment')
            reads = self._environment_reads(calls)
            self.assertTrue(reads, 'the leftover scan never read an environment')
            self.assertTrue(all(reads), 'the leftover scan read environments without naming the processes')
            self.assertNotIn(unrelated_pid, {pid for pids in reads for pid in pids},
                             "the leftover scan read an unrelated process's environment")
            self.assertIn(leader.pid, {pid for pids in reads for pid in pids},
                          'the leftover scan did not read a process of the run')
            opened.clear()
            calls.clear()
            open(go, 'w').close()
            leftover = int(leader.stdout.readline())
            leader.stdout.close()
            self.addCleanup(self._end, leftover)
            os.kill(leader.pid, signal.SIGTERM)
            leader.wait(timeout=5)
            self.assertTrue(self._alive(leftover), 'the leftover process died with its leader')
            self.assertNotEqual(self._ppid(leftover), os.getpid(), 'the leftover is still a descendant of the scan')
            self.assertNotEqual(self._ppid(leftover), leader.pid, 'the leftover is still a child of the leader')
            if os.path.isdir('/proc/self'):
                linux.table()
                self.assertNotIn(unrelated_pid, opened,
                                 "the leftover scan read an unrelated process's environment")
                self.assertIn(leftover, opened,
                              "the leftover scan missed a process that stayed in the run's session")
            list(macos.listed())
            reads = self._environment_reads(calls)
            self.assertNotIn(unrelated_pid, {pid for pids in reads for pid in pids},
                             "the leftover scan read an unrelated process's environment")
            self.assertIn(leftover, {pid for pids in reads for pid in pids},
                          "the leftover scan missed a process that stayed in the run's session")
        finally:
            os.environ['PATH'] = old_path
            if 'open' in kit.__dict__:
                del kit.open

    def test_a_macos_session_pointer_does_not_widen_the_kits_own_session(self):
        mark = 'OPENWIZ_KIT_RUN=' + secrets.token_hex(8)
        kit = module(os.path.join(HERE, 'kit.py'))
        scan = self._scan_kit(kit, mark)
        kid = os.getpid()
        child, sibling, outsider, leader, leftover = (2100000001 + n for n in range(5))
        own, other, far = 'ffffff80000000a1', 'ffffff80000000b2', 'ffffff80000000c3'
        same = os.getpgrp()
        rows = {
            kid: '1 %d %s Ss python' % (same, own),
            child: '%d %d %s S python' % (kid, same, own),
            sibling: '1 %d %s S python' % (sibling, own),
            outsider: '1 %d %s S python' % (outsider, far),
            leader: '%d %d %s S python' % (kid, leader, other),
            leftover: '1 %d %s S python' % (leftover, other),
        }
        marked = {child, leader, leftover}
        calls = []

        def fake_ps(*args):
            calls.append(args)
            pids, flags = (), args
            if args and isinstance(args[0], tuple):
                pids, flags = args[0], args[1:]
            if '-E' in flags:
                return {pid: 'python ' + mark if pid in marked else 'python' for pid in pids}
            return rows

        scan.ps = fake_ps
        list(scan.listed())
        reads = self._environment_reads(calls)
        opened = {pid for pids in reads for pid in pids}
        self.assertIn(child, opened, 'the scan did not read a marked child in the kit session')
        self.assertIn(leader, opened, 'the scan did not read a marked process in another session')
        self.assertIn(leftover, opened, 'the scan missed a leftover that stayed in that other session')
        self.assertNotIn(sibling, opened, "the scan read another process in the kit's own session")
        self.assertNotIn(outsider, opened, "the scan read an unrelated session")

    def test_a_digit_only_session_pointer_does_not_match_a_different_hex_pointer(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        self.assertNotEqual(kit.Kit.session_value('10'), kit.Kit.session_value('a'),
                            'a digit-only session pointer matched a different hex pointer')
        self.assertEqual(kit.Kit.session_value('10'), kit.Kit.session_value('10'))
        self.assertEqual(kit.Kit.session_value('A'), kit.Kit.session_value('a'))
        mark = 'OPENWIZ_KIT_RUN=' + secrets.token_hex(8)
        scan = self._scan_kit(kit, mark)
        kid = os.getpid()
        leader, leftover, sibling = 2100000101, 2100000102, 2100000103
        same = os.getpgrp()
        rows = {
            kid: '1 %d 10 Ss python' % same,
            leader: '%d %d a S python' % (kid, leader),
            leftover: '1 %d a S python' % leftover,
            sibling: '1 %d 10 S python' % sibling,
        }
        calls = []

        def fake_ps(*args):
            calls.append(args)
            flags = [a for a in args if not isinstance(a, tuple)]
            pids = next((a for a in args if isinstance(a, tuple)), ())
            if '-E' in flags:
                shown = {leader, leftover}
                return {pid: 'python ' + mark if pid in shown else 'python' for pid in pids}
            return rows

        scan.ps = fake_ps
        list(scan.listed())
        opened = {pid for pids in self._environment_reads(calls) for pid in pids}
        self.assertIn(leftover, opened, 'the scan missed a leftover in a session whose pointer is only hex letters')
        self.assertNotIn(sibling, opened, 'a digit-only session pointer matched a different hex pointer')

    def test_a_reused_macos_pid_is_not_read_and_a_finished_session_is_forgotten(self):
        mark = 'OPENWIZ_KIT_RUN=' + secrets.token_hex(8)
        kit = module(os.path.join(HERE, 'kit.py'))
        scan = self._scan_kit(kit, mark)
        kid = os.getpid()
        reused, outsider = 2100000201, 2100000202
        same = os.getpgrp()
        own, other, far = 'ffffff80000000a1', 'ffffff80000000b2', 'ffffff80000000c3'
        stages = [
            {kid: '1 %d %s Ss python' % (same, own),
             reused: '%d %d %s S python' % (kid, reused, other)},
            {kid: '1 %d %s Ss python' % (same, own)},
            {kid: '1 %d %s Ss python' % (same, own),
             reused: '1 %d %s S python' % (reused + 1, far),
             outsider: '1 %d %s S python' % (outsider, other)},
        ]
        stage = {'n': 0}
        calls = []

        def fake_ps(*args):
            calls.append(args)
            flags = [a for a in args if not isinstance(a, tuple)]
            pids = next((a for a in args if isinstance(a, tuple)), ())
            if '-E' in flags:
                return {pid: 'python ' + (mark if pid == reused and stage['n'] == 0 else '') for pid in pids}
            return stages[stage['n']]

        scan.ps = fake_ps
        list(scan.listed())
        stage['n'] = 1
        calls.clear()
        list(scan.listed())
        stage['n'] = 2
        calls.clear()
        list(scan.listed())
        opened = {pid for pids in self._environment_reads(calls) for pid in pids}
        self.assertNotIn(reused, opened, 'the scan read a reused pid it had recorded without a start time')
        self.assertNotIn(outsider, opened, 'the scan read a process in a session that had already ended')

    def test_an_empty_pid_list_does_not_ask_ps_for_every_process(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        ran = []
        real = kit.subprocess.run

        def run(cmd, **kwargs):
            ran.append(list(cmd))
            raise AssertionError('ps ran for an empty pid list: %s' % cmd)

        kit.subprocess.run = run
        try:
            self.assertEqual(kit.Kit.ps((), '-o', 'command=', '-E'), {})
            self.assertEqual(ran, [], 'an empty pid list asked ps for every process')
        finally:
            kit.subprocess.run = real

    def test_a_detached_worker_from_the_unsupported_effort_probe_fails_the_leftover_check(self):
        cases = [('linux', sys.executable, '0'),
                 ('macos', os.path.join(NO_PROC, 'python3'), '0.15')] if os.path.isdir('/proc/self') else [
            ('macos', sys.executable, '0.15')]
        for label, python, delay in cases:
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                driver = os.path.join(self.folder, 'detached-effort-driver')
                pid_file = os.path.join(self.folder, 'worker.pid')
                with open(driver, 'w') as f:
                    f.write(
                        '#!%s\n'
                        'import importlib.machinery, importlib.util, io, json, os, subprocess, sys, time\n'
                        'sys.dont_write_bytecode = True\n'
                        'if len(sys.argv) == 2 and sys.argv[1] == "start":\n'
                        '    raw = sys.stdin.read()\n'
                        '    req = json.loads(raw)\n'
                        '    if "effort" in req:\n'
                        '        p = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(120)"],\n'
                        '                             start_new_session=True, stdin=subprocess.DEVNULL,\n'
                        '                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n'
                        '        with open(%r, "w") as out:\n'
                        '            out.write(str(p.pid))\n'
                        '        delay = float(os.environ.get("KIT_PROBE_DELAY", "0"))\n'
                        '        if delay:\n'
                        '            time.sleep(delay)\n'
                        '        print(json.dumps({"error": "effort is not supported", "next": "start without effort"}))\n'
                        '        sys.exit(1)\n'
                        '    sys.stdin = io.StringIO(raw)\n'
                        's = importlib.util.spec_from_loader("base", importlib.machinery.SourceFileLoader("base", %r))\n'
                        'm = importlib.util.module_from_spec(s)\n'
                        's.loader.exec_module(m)\n'
                        'm.main()\n' % (sys.executable, pid_file, os.path.realpath(BASE)))
                os.chmod(driver, 0o700)
                extra_env = {'KIT_PROBE_DELAY': delay}
                if python != sys.executable:
                    extra_env.update(PATH=NO_PROC + os.pathsep + self.env['PATH'], NO_PROC_PYTHON=sys.executable)
                code, out, err = self.kit(driver, python=python, wait='1', **extra_env)
                self.assertTrue(os.path.exists(pid_file), 'the probe did not start its detached worker')
                with open(pid_file) as f:
                    worker_pid = int(f.read())
                self.addCleanup(self._end, worker_pid)
                self.assertTrue(self._alive(worker_pid), 'the detached worker exited before the check')
                self._end(worker_pid)
                self.assertEqual((code, out), (1, [PASS[0], 'fail start: effort: a process the start with effort '
                                                   'began still runs'] + NOT_RUN + [PASS[4]]), err)

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'reads /proc')
    def test_without_subreaper_on_linux_the_kit_refuses_to_run(self):
        probe = (
            'import ctypes, importlib.machinery, importlib.util, sys\n'
            'sys.dont_write_bytecode = True\n'
            'class Deny:\n'
            '    def __init__(self, *a, **k): pass\n'
            '    def prctl(self, *a): return -1\n'
            'ctypes.CDLL = Deny\n'
            's = importlib.util.spec_from_loader("kit", importlib.machinery.SourceFileLoader("kit", %r))\n'
            'k = importlib.util.module_from_spec(s)\n'
            's.loader.exec_module(k)\n'
            'sys.exit(k.main(sys.argv[1:]))\n' % os.path.join(HERE, 'kit.py'))
        p = subprocess.run([sys.executable, '-I', '-c', probe, '--driver', BASE, '--repo', 'example/site',
                            '--ticket', '7', '--harness', 'fake-harness', '--model', 'Synthetic 1',
                            '--tracker', self.env['KIT_TRACKER'], '--wait', '2'],
                           env=self.env, capture_output=True, text=True, timeout=60,
                           cwd=os.path.join(HERE, '..', '..'))
        self.assertEqual((p.returncode, p.stdout), (2, ''), p.stdout + p.stderr)
        self.assertIn("kit.py: this host cannot keep a driver's processes under the kit", p.stderr)

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'reads /proc')
    def test_a_stale_linux_row_for_a_live_unrelated_process_does_not_read_its_environment(self):
        unrelated_script = (
            'import os, time\n'
            'if os.fork():\n'
            '    os._exit(0)\n'
            'os.setsid()\n'
            'if os.fork():\n'
            '    os._exit(0)\n'
            'os.write(1, b"%d\\n" % os.getpid())\n'
            'time.sleep(120)\n')
        mark = 'OPENWIZ_KIT_RUN=' + secrets.token_hex(8)
        unrelated = subprocess.Popen([sys.executable, '-c', unrelated_script], stdout=subprocess.PIPE)
        unrelated_pid = int(unrelated.stdout.readline())
        unrelated.stdout.close()
        unrelated.wait(timeout=5)
        self.addCleanup(self._end, unrelated_pid)
        leader = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'],
                                  env=dict(os.environ, OPENWIZ_KIT_RUN=mark.split('=', 1)[1]))
        self.addCleanup(leader.wait)
        self.addCleanup(leader.kill)
        kit = module(os.path.join(HERE, 'kit.py'))
        linux = self._scan_kit(kit, mark)
        opened, dir_fds = [], []
        real_os_open = kit.os.open

        def watch_open(path, *args, **kwargs):
            text = path if isinstance(path, str) else ''
            if text.endswith('/environ'):
                opened.append(int(text.rstrip('/').split('/')[-2]))
            return open(path, *args, **kwargs)

        def watch_os_open(path, flags, *args, **kwargs):
            if path == 'environ':
                dir_fds.append(kwargs.get('dir_fd'))
            return real_os_open(path, flags, *args, **kwargs)

        real_rows = linux.process_rows
        kit.open = watch_open
        kit.os.open = watch_os_open
        try:
            current = linux.table()
            self.assertNotIn(unrelated_pid, opened, "the current row read an unrelated process's environment")
            self.assertNotIn(str(unrelated_pid), current, 'the current row kept an unrelated process in the table')
            self.assertIn(leader.pid, opened, 'the scan did not read its own marked child')
            leader_dir_fds = list(dir_fds)
            real_since = str(started_at(str(unrelated_pid)))
            stale_since = str(int(real_since) - 1)
            for label, make_row in (
                ('stale child row', lambda r: (os.getpid(), r[1], os.getpgrp(), r[3], stale_since, 'S')),
                ('stale owned row', lambda r: (1, r[1], r[2], r[3], stale_since, 'S')),
            ):
                with self.subTest(label):
                    opened.clear()
                    linux.owned.clear()
                    if label == 'stale owned row':
                        linux.owned[unrelated_pid] = int(stale_since)

                    def stale_rows(make_row=make_row):
                        rows = real_rows()
                        rows[unrelated_pid] = make_row(rows[unrelated_pid])
                        return rows

                    linux.process_rows = stale_rows
                    found = linux.table()
                    self.assertNotIn(unrelated_pid, opened,
                                     "a stale row caused the scan to open an unrelated process's environment")
                    self.assertNotIn(str(unrelated_pid), found,
                                     'a stale row kept an unrelated process in the scan table')
            self.assertTrue(leader_dir_fds and all(fd is not None for fd in leader_dir_fds),
                            'the environment open was not bound to a /proc/<pid> directory handle')
        finally:
            kit.os.open = real_os_open
            if 'open' in kit.__dict__:
                del kit.open

    def test_a_path_diagnostic_never_prints_the_active_canary(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        k = kit.Kit.__new__(kit.Kit)
        k.lock, k.leaks = threading.RLock(), []
        canary = 'kit-canary-' + secrets.token_hex(16)
        k.active = {canary}
        folder, drv = os.path.join(self.folder, canary), os.path.join(self.folder, 'drv')
        os.makedirs(os.path.join(drv, canary))
        os.makedirs(folder)
        for path in (os.path.join(folder, 'reader'), os.path.join(drv, canary, 'reader'), os.path.join(drv, 'driver')):
            with open(path, 'w') as f:
                f.write('' if path.endswith('driver') else 'DEVIN_API_KEY\n')
        k.runtime = {os.path.join(folder, 'reader')}
        k.args = argparse.Namespace(driver=os.path.join(drv, 'driver'))
        entry = {'variable': 'DEVIN_API_KEY', 'keychain': 'openwiz-devin'}
        k.runtime_check(entry)
        k.file_check(entry)
        self.assertEqual(len(k.leaks), 2, k.leaks)
        self.assertFalse(any(canary in leak for leak in k.leaks), k.leaks)

    def test_each_planted_key_driver_fails_with_its_own_line(self):
        for name, lines in share(dict(PLANTED_KEY, **(LINUX_ONLY if os.path.isdir('/proc/self') else {})).items()):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                code, out, _ = self.keyed(os.path.join(FIXTURES, 'planted', name, 'driver'))
                self.assertEqual((code, out), (0 if all(x.startswith('pass') for x in lines) else 1, lines))

    def test_on_macos_a_key_in_an_argument_or_another_variable_is_caught(self):
        for name in share(('key-in-args', 'key-in-env', 'key-runtime-script', 'key-runtime-relative')):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                code, out, _ = self.keyed(os.path.join(FIXTURES, 'planted', name, 'driver'),
                                          python=os.path.join(NO_PROC, 'python3'), NO_PROC_PYTHON=sys.executable,
                                          PATH=NO_PROC + os.pathsep + self.env['PATH'])
                self.assertEqual((code, out), (1, PLANTED_KEY[name]))

    def test_without_the_key_helper_the_kit_refuses_a_driver_with_a_readme_and_runs_one_without(self):
        kit = os.path.join(self.folder, 'kernel', 'driver-kit')
        os.makedirs(kit)
        for name in ('kit.py', 'schema.json'):
            shutil.copy(os.path.join(HERE, name), kit)
        shutil.copytree(FIXTURES, os.path.join(kit, 'fixtures'))
        shutil.copytree(os.path.join(HERE, '..', 'records-kit'), os.path.join(self.folder, 'kernel', 'records-kit'))
        shutil.copy(os.path.join(HERE, '..', 'records.v1.md'), os.path.join(self.folder, 'kernel'))
        tpl = os.path.join(self.folder, 'adapters', 'template')
        os.makedirs(tpl)
        shutil.copy(TEMPLATE, tpl)
        env = dict(self.env, PATH=pinned_path(os.path.join(self.folder, 'kit-path'), os.path.join(kit, 'fixtures')))
        bare = os.path.join(self.folder, 'bare')
        os.makedirs(bare)
        for name in ('driver', 'schema.json'):
            shutil.copy(os.path.join(os.path.dirname(BASE), name), bare)
        for driver, want in ((KEY_HOST, 2), (TEMPLATE, 2), (os.path.join(bare, 'driver'), 0)):
            with self.subTest(driver):
                p = subprocess.run([sys.executable, '-I', os.path.join(kit, 'kit.py'), '--driver', driver, '--repo',
                                    'example/site', '--ticket', '7', '--harness', 'fake-harness', '--model', 'm',
                                    '--tracker', self.env['KIT_TRACKER'], '--wait', '8'], env=env,
                                   capture_output=True, text=True, timeout=120)
                self.assertEqual(p.returncode, want, p.stdout + p.stderr)
                note = {KEY_HOST: '', TEMPLATE: template_expected()[1]}.get(driver, NOT_DECLARED)
                if want:
                    self.assertEqual(p.stderr, note + 'kit.py: the key helper kernel/driver-kit/hostkey.py is missing, '
                                                      'so the kit cannot check host keys\n')
                else:
                    self.assertEqual(p.stderr, note)

    def test_a_host_that_answers_a_redirect_fails_start_and_the_redirect_is_never_followed(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        target = kit.FakeHost()
        self.addCleanup(target.close)
        code, out, host = self.keyed(KEY_HOST, 302, [('Location', target.origin + '/v1/runs')], b'')
        self.assertEqual((code, out), (1, [PASS[0], 'fail start: the host answered 302; next: check the host, then retry']
                                       + NOT_RUN + [KEY_PASS]))
        self.assertEqual((len(host.requests), target.requests), (1, []))

    def test_the_registry_holds_devin_and_the_schema_and_helper_refuse_the_same_registries(self):
        kit, hostkey = module(os.path.join(HERE, 'kit.py')), module(os.path.join(HERE, 'hostkey.py'))
        good = {'devin': {'origin': 'https://api.devin.ai', 'variable': 'DEVIN_API_KEY', 'keychain': 'openwiz-devin',
                          'header': 'authorization-bearer'}}
        hosts = hostkey.registry()
        self.assertEqual(hosts['devin'], good['devin'])
        for name, entry in hosts.items():
            self.assertEqual((kit.invalid(name, HOST_NAME), kit.invalid(entry, HOST_SCHEMA)), (None, None), name)
        entry = good['devin']
        cases = [good, dict(good, other=dict(entry, origin='https://api.example.org')), {}, [entry], {'devin': [1]},
                 {'Devin': entry}, {'d' * 41: entry}, {'devin': dict(entry, extra='x')}, {'devin': {'origin': 'x'}},
                 {'devin': dict(entry, origin='http://api.devin.ai')}, {'devin': dict(entry, origin=entry['origin'] + '/')},
                 {'devin': dict(entry, origin=entry['origin'] + ':443')}, {'devin': dict(entry, origin='https://API.devin.ai')},
                 {'devin': dict(entry, origin='https://localhost')}, {'devin': dict(entry, header='x-api-key')},
                 {'devin': dict(entry, variable='devin_api_key')}, {'devin': dict(entry, keychain='openwiz devin')},
                 {'devin': dict(entry, variable=7)}, 'raw:{"devin": %s, "devin": %s}' % (json.dumps(entry), json.dumps(entry)),
                 'raw:{"devin": {"origin": NaN}}', 'raw:not json']
        for case in cases:
            with self.subTest(case):
                path = os.path.join(self.folder, 'hosts.json')
                with open(path, 'w') as f:
                    f.write(case[4:] if isinstance(case, str) else json.dumps(case))
                try:
                    value = kit.parse(case[4:]) if isinstance(case, str) else case
                    schema = isinstance(value, dict) and bool(value) and all(
                        kit.invalid(n, HOST_NAME) is None and kit.invalid(e, HOST_SCHEMA) is None for n, e in value.items())
                except ValueError:
                    schema, value = False, None
                try:
                    helper = hostkey.registry(path) == value
                except hostkey.Refused:
                    helper = False
                self.assertEqual((schema, helper), (schema, schema))

    def test_template_passes_all_five(self):
        self.assertEqual(self.kit(TEMPLATE), (0,) + template_expected())

    def test_the_fixed_undeclared_driver_passes_all_five_with_the_note_on_stderr(self):
        self.assertEqual(self.kit(BASE), (0, PASS, NOT_DECLARED))

    def test_a_declared_driver_gets_no_note(self):
        for name in ('effort', 'effort-cant'):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.assertEqual(self.kit(os.path.join(FIXTURES, name, 'driver'))[::2], (0, ''))

    def test_each_effort_driver_prints_its_own_start_line(self):
        for name, lines in EFFORT.items():
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                args = os.path.join(self.folder, 'args')
                if name in EFFORT_WHY:
                    lines = [x % EFFORT_WHY[name] if x.startswith('fail start') else x for x in lines]
                code, out, err = self.kit(os.path.join(FIXTURES, name, 'driver'), FAKE_ARGS=args)
                self.assertEqual((code, out), (0 if all(x.startswith('pass') for x in lines) else 1, lines), err)
                self.assertEqual(efforts(args), ['medium'] * HARNESS_EFFORTS.get(name, 0), name)

    def test_a_refusal_that_is_not_about_effort_is_reported_plainly(self):
        cases = {'planted/effort-refuses-every-start': 'fail start: the sandbox cannot push to example/site; next: '
                                                       'give the connected account write access',
                 'planted/effort-wrong-next': 'fail start: harness fake-harness cannot run at effort medium; next: '
                                              'start it again without the effort'}
        once = [{'sampled': 1, 'effort': True, 'token': False, 'canary': False},
                {'sampled': 0, 'effort': False, 'token': True, 'canary': False}]
        for name, line in cases.items():
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                calls = os.path.join(self.folder, 'calls')
                code, out, err = self.kit(os.path.join(FIXTURES, name, 'driver'),
                                          script=os.path.join('fixtures', 'recorded-kit'), KIT_CALLS=calls)
                with open(calls) as f:
                    self.assertEqual(json.load(f), once, 'the kit sent a second start after an effort refusal')
                self.assertEqual((code, out), (1, [PASS[0], line] + NOT_RUN + [PASS[4]]), err)
                self.assertEqual(self.left(), [])

    def test_an_effort_refusal_that_may_have_left_a_run_starts_no_other(self):
        room = os.path.join(REPO, 'adapters', 'cloudroom')
        wrapper = os.path.join(self.folder, 'room')
        os.mkdir(wrapper)
        with open(os.path.join(wrapper, 'room-cli'), 'w') as f:
            f.write('#!%s -I\nimport os, sys\nargs, env = sys.argv[1:], dict(os.environ)\n'
                    'if args[:2] == ["thread", "spawn"] and "--reasoning-level" in args:\n'
                    '    env["FAKE_ROOM_RECEIPT"] = "Synthetic lost receipt"\n'
                    'os.execve(sys.executable, [sys.executable, %r] + args, env)\n'
                    % (sys.executable, os.path.join(room, 'fixtures', 'room-cli')))
        os.chmod(os.path.join(wrapper, 'room-cli'), 0o700)
        log = os.path.join(self.folder, 'room.log')
        code, out, err = self.kit(os.path.join(room, 'driver'), PATH=wrapper + os.pathsep + self.env['PATH'],
                                  ROOM_PROJECT_ID='prj_syn_0001', ROOM_THREAD_ID='thr_syn_parent', FAKE_ROOM_LOG=log,
                                  FAKE_ROOM_HOST='cloud', OPENWIZ_CLOUDROOM_STATE=os.path.join(self.folder, 'room'))
        with open(log) as f:
            calls = [c[:2] for c in (json.loads(line) for line in f) if c[:2] in (['thread', 'spawn'],
                                                                                  ['thread', 'archive'])]
        with open(log + '.threads') as f:
            active = [t for t, v in json.load(f).items() if not v.get('archived')]
        self.assertEqual(code, 1, err)
        self.assertEqual(calls, [['thread', 'spawn']], 'the kit started a second run')
        self.assertRegex(out[1], r'^fail start: run (run-\S+): .*; next: stop \1, which ends any thread it started, '
                                 r'then start a new run$')
        self.assertEqual(len(active), 1)

    def test_without_proc_as_on_macos_effort_on_a_command_line_is_seen(self):
        for name in ('effort', 'planted/effort-dropped'):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                lines = [x % EFFORT_WHY.get(name, '') if x.startswith('fail start') else x for x in EFFORT[name]]
                code, out, err = self.kit(os.path.join(FIXTURES, name, 'driver'), os.path.join(NO_PROC, 'python3'),
                                          PATH=NO_PROC + os.pathsep + self.env['PATH'], NO_PROC_PYTHON=sys.executable)
                self.assertEqual((code, out), (int(name != 'effort'), lines), err)

    def test_the_effort_flag_names_the_value_the_kit_sends(self):
        args = os.path.join(self.folder, 'args')
        code, out, err = self.kit(os.path.join(FIXTURES, 'effort', 'driver'), extra=['--effort', 'xhigh'],
                                  FAKE_ARGS=args)
        self.assertEqual((code, out[1]), (0, STARTED + '; effort: xhigh reached a process the run started'), err)
        self.assertEqual(efforts(args), ['xhigh', 'xhigh'])
        code, out, err = self.kit(BASE, extra=['--effort', 'Not A Word'])
        self.assertEqual((code, out), (2, []), err)

    def test_changing_only_the_effort_changes_what_the_kit_saw(self):
        for word in ('low', 'high'):
            with self.subTest(word):
                self.tearDown()
                self.setUp()
                args = os.path.join(self.folder, 'args')
                code, out, err = self.kit(os.path.join(FIXTURES, 'effort', 'driver'), extra=['--effort', word],
                                          FAKE_ARGS=args)
                self.assertEqual((code, out[1]), (0, STARTED + '; effort: %s reached a process the run started'
                                                  % word), err)
                self.assertEqual(efforts(args), [word, word])

    def test_the_effort_word_in_another_input_is_no_receipt(self):
        why = 'fail start: effort: medium never reached a process the run started'
        for name, extra in (('planted/effort-dropped', ['--model', 'medium']), ('planted/effort-word-elsewhere', [])):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                code, out, err = self.kit(os.path.join(FIXTURES, name, 'driver'), extra=extra)
                self.assertEqual((code, out), (1, [PASS[0], why] + NOT_RUN + [PASS[4]]), err)

    def test_a_word_the_readme_does_not_list_may_be_refused_and_the_rest_runs_without_effort(self):
        args = os.path.join(self.folder, 'args')
        code, out, err = self.kit(os.path.join(FIXTURES, 'effort', 'driver'), extra=['--effort', 'turbo'],
                                  FAKE_ARGS=args)
        self.assertEqual((code, out), (0, [PASS[0], STARTED + '; effort: refused turbo with the refusal text, a word '
                                           'its README does not list for fake-harness'] + PASS[2:]), err)
        self.assertEqual(efforts(args), [])

    def test_the_setting_is_the_effort_placeholder_and_a_list_follows_the_setting(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        cases = [('`--effort <level>`', ('argv', '--effort', 'medium'), None),
                 ('`set -s <run> effort <effort>`, for each level `claude-agent-acp` 0.95 lists',
                  ('argv', 'effort', 'medium'), None),
                 ('`-c model_reasoning_effort=<level>`, for low and high, with any harness',
                  ('argv', '-c', 'model_reasoning_effort=medium'), ['low', 'high']),
                 ('passed as `--effort <level>`, for low, medium, high, xhigh and max, with any harness',
                  ('argv', '--effort', 'medium'), ['low', 'medium', 'high', 'xhigh', 'max']),
                 ('the `effort` field of the start request', ('field', 'effort'), None),
                 ('passed as `reasoningEffort`, for low (`CODEX_REASONING_EFFORT_LOW`), medium '
                  '(`CODEX_REASONING_EFFORT_MEDIUM`) and xhigh (`CODEX_REASONING_EFFORT_EXTRA_HIGH`); other refused',
                  ('field', 'reasoningEffort', 'CODEX_REASONING_EFFORT_MEDIUM'), ['low', 'medium', 'xhigh'])]
        for text, want, words in cases:
            with self.subTest(text):
                self.assertEqual((kit.setting(text, 'medium'), kit.listed(text)), (want, words))
        self.assertEqual(kit.setting(cases[-1][0], 'xhigh'),
                         ('field', 'reasoningEffort', 'CODEX_REASONING_EFFORT_EXTRA_HIGH'))

    def test_effort_given_only_to_a_one_shot_host_command_during_start_is_seen(self):
        args = os.path.join(self.folder, 'args')
        code, out, err = self.kit(os.path.join(FIXTURES, 'effort-one-shot', 'driver'), FAKE_ARGS=args)
        self.assertEqual((code, out), (0, EFFORT['effort-one-shot']), err)
        with open(args) as f:
            calls = [json.loads(x) for x in f]
        self.assertEqual([c for c in calls if c[:2] == ['thread', 'spawn']],
                         [['thread', 'spawn', '--reasoning-level', 'medium']])
        self.assertEqual(efforts(args), [])

    def test_effort_that_first_shows_after_starts_verdict_is_no_receipt(self):
        late = os.path.join(self.folder, 'late')
        code, out, err = self.kit(os.path.join(FIXTURES, 'planted', 'effort-only-at-cleanup', 'driver'), FAKE_LATE=late)
        self.assertEqual((code, out), (1, [EFFORT_FAIL[0], EFFORT_FAIL[1] % 'medium never reached a process the run '
                                           'started'] + EFFORT_FAIL[2:] + [PASS[4]]), err)
        with open(late) as f:
            self.assertEqual(len(f.read().split()), 1, "the kit's cleanup stop did not run")

    def test_each_key_host_effort_driver_prints_its_own_start_line(self):
        for name, lines in EFFORT_KEY.items():
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                code, out, host = self.keyed(os.path.join(FIXTURES, name, 'driver'))
                self.assertEqual((code, out), (0 if all(x.startswith('pass') for x in lines) else 1, lines))

    def test_key_host_effort_on_creation_still_counts_when_start_also_posts_a_prompt(self):
        driver = os.path.join(FIXTURES, 'planted', 'effort-cleanup-only', 'driver')
        code, out, _ = self.keyed(driver, KIT_EFFORT_RECEIPT='create-then-prompt')
        self.maxDiff = None
        self.assertEqual((code, out), (0, EFFORT_KEY['effort-key-host']))

    def test_effort_on_another_key_host_request_does_not_count(self):
        name = 'planted/effort-cleanup-only'
        for mode in ('cleanup-post', 'start-get', 'start-second-post'):
            with self.subTest(mode):
                self.tearDown()
                self.setUp()
                code, out, _ = self.keyed(os.path.join(FIXTURES, name, 'driver'), KIT_EFFORT_RECEIPT=mode)
                self.assertEqual((code, out), (1, EFFORT_KEY[name]))

    def test_key_host_effort_checks_a_mapped_field_value_from_the_readme(self):
        for mapped, want in ((False, (1, EFFORT_KEY['planted/effort-dropped-key-host'])),
                             (True, (0, EFFORT_KEY['effort-key-host']))):
            with self.subTest(mapped=mapped):
                self.tearDown()
                self.setUp()
                copy = os.path.join(self.folder, 'mapped')
                shutil.copytree(os.path.join(FIXTURES, 'effort-key-host'), copy)
                readme = os.path.join(copy, 'README.md')
                with open(readme) as f:
                    text = f.read()
                with open(readme, 'w') as f:
                    f.write(text.replace('Effort: passed as the `effort` field of the start request',
                                         'Effort: passed as `effort`, for medium (`EFFORT_MEDIUM`)'))
                driver = os.path.join(copy, 'driver')
                with open(driver) as f:
                    src = f.read().replace('os.path.dirname(os.path.abspath(__file__))',
                                           repr(os.path.join(FIXTURES, 'effort-key-host')))
                if mapped:
                    src = src.replace("{'effort': req['effort']}", "{'effort': 'EFFORT_' + req['effort'].upper()}")
                with open(driver, 'w') as f:
                    f.write(src)
                code, out, _ = self.keyed(driver)
                self.assertEqual((code, out), want)

    def stock_copies(self):
        with open(TEMPLATE) as f:
            source = f.read()
        launch = "    return [req['harness'], '--model', req['model']] + effort + ['-p', prompt]\n"
        older = re.sub(r"    if os.environ.get\('OPENWIZ_TEMPLATE_LIVE'\).*?live check'\)\n", '', source, flags=re.S)
        self.assertNotEqual(older, source)
        copies = {}
        tighter = source.replace(launch + '\n\n', launch + '\n')
        for name, text in (('current', source), ('older', older), ('tighter', tighter)):
            self.assertIn(launch, text)
            copies[name] = os.path.join(self.folder, 'copy-' + name)
            os.mkdir(copies[name])
            shutil.copy2(os.path.join(os.path.dirname(TEMPLATE), 'schema.json'), copies[name])
            with open(os.path.join(copies[name], 'driver'), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(copies[name], 'driver'), 0o700)
        return {k: os.path.join(v, 'driver') for k, v in copies.items()}

    def test_an_unedited_template_copy_run_by_the_kit_starts_no_real_harness(self):
        copies, real, ran = self.stock_copies(), os.path.join(self.folder, 'real'), os.path.join(self.folder, 'ran')
        os.mkdir(real)
        for name in ('claude', 'codex', 'synthetic-harness'):
            with open(os.path.join(real, name), 'w') as f:
                f.write('#!/bin/sh\necho %s >> %s\n' % (name, ran))
            os.chmod(os.path.join(real, name), 0o700)
        cases = [('current', live, name) for live in ('', '1') for name in ('claude', 'codex', 'synthetic-harness')]
        cases += [('older', '', 'claude'), ('older', '', 'synthetic-harness'), ('tighter', '', 'claude'),
                  ('tighter', '1', 'synthetic-harness')]
        for copy, live, name in cases:
            with self.subTest(copy=copy, live=live, harness=name):
                self.tearDown()
                self.setUp()
                if os.path.exists(ran):
                    os.remove(ran)
                code, out, err = self.kit(copies[copy], wait='2', harness=name, guard=False,
                                          PATH=real + os.pathsep + self.env['PATH'], OPENWIZ_TEMPLATE_LIVE=live)
                self.assertFalse(os.path.exists(ran), 'the kit started a real %s through the template' % name)
                self.assertEqual((code, out), (2, []), err)
                self.assertIn('kit.py: the driver still holds the template\'s command, and harness %s is not one of '
                              'the kit\'s fixtures' % name, err)

    def test_the_kit_treats_only_a_driver_holding_the_templates_command_as_the_template(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        copies = self.stock_copies()
        with open(TEMPLATE) as f:
            source = f.read()
        edited = os.path.join(self.folder, 'edited')
        with open(edited, 'w') as f:
            f.write(source.replace("return [req['harness'], '--model'", "return ['my-host', req['harness'], '--model'"))
        renamed = os.path.join(self.folder, 'renamed')
        with open(renamed, 'w') as f:
            f.write(source.replace("'driver': 'template'", "'driver': 'example'"))
        cloudroom = os.path.join(HERE, '..', '..', 'adapters', 'cloudroom', 'driver')
        for driver, held in ((TEMPLATE, True), (renamed, True), (os.path.join(self.folder, 'missing'), True),
                             (copies['older'], True), (copies['tighter'], True), (edited, False), (cloudroom, False)):
            with self.subTest(driver=os.path.basename(os.path.dirname(driver)) + '/' + os.path.basename(driver)):
                self.assertEqual(kit.holds_template_command(driver), held)

    def test_without_proc_as_on_macos_the_template_passes_all_five(self):
        macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
        self.assertEqual(self.kit(TEMPLATE, os.path.join(NO_PROC, 'python3'), **macos)[:2],
                         (0, template_expected()[0]))
        for name in ('stop-leaves-run', 'token-in-env'):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                macos['PATH'] = NO_PROC + os.pathsep + self.env['PATH']
                code, out, err = self.kit(os.path.join(FIXTURES, 'planted', name), os.path.join(NO_PROC, 'python3'),
                                          **macos)
                self.assertEqual((code, out), (1, PLANTED[name]), err)
        self.tearDown()
        self.setUp()
        spaced = dict(macos, PATH=NO_PROC + os.pathsep + self.env['PATH'], GH_TOKEN='Bearer ' + TOKEN[4:])
        code, out, err = self.kit(os.path.join(FIXTURES, 'planted', 'token-in-env'), os.path.join(NO_PROC, 'python3'),
                                  **spaced)
        self.assertEqual((code, out), (1, PLANTED['token-in-env']), err)

    def test_without_proc_as_on_macos_a_driver_whose_run_stays_in_the_kits_group_passes_all_five(self):
        macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable,
                 'FAKE_SAME_GROUP': '1'}
        code, out, err = self.kit(os.path.join(FIXTURES, 'same-group-driver'), os.path.join(NO_PROC, 'python3'),
                                  **macos)
        self.assertEqual((code, out), (0, PASS), err)

    def test_a_driver_whose_processes_live_only_during_each_call_passes_all_five_on_linux_and_macos(self):
        macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
        for python, env in ((sys.executable, {}), (os.path.join(NO_PROC, 'python3'), macos)):
            with self.subTest(python=python):
                self.tearDown()
                self.setUp()
                env = dict(env, PATH=NO_PROC + os.pathsep + self.env['PATH']) if env else {}
                code, out, err = self.kit(os.path.join(FIXTURES, 'short-lived-driver'), python, **env)
                self.assertEqual((code, out), (0, PASS), err)

    def test_each_effort_form_samples_its_one_main_start_and_no_other_start(self):
        plain, main = {'sampled': 0, 'effort': True, 'token': False, 'canary': False}, \
            {'sampled': 1, 'effort': False, 'token': False, 'canary': False}
        probe = dict(main, sampled=0, token=True)
        forms = {'taken': (os.path.join(FIXTURES, 'effort', 'driver'), [dict(main, effort=True), probe]),
                 'refused': (os.path.join(FIXTURES, 'effort-refused', 'driver'),
                             [dict(plain, sampled=1), main, probe]),
                 'undeclared': (BASE, [plain, main, probe]),
                 'key-host': (os.path.join(FIXTURES, 'effort-key-host', 'driver'),
                              [dict(plain, canary=True), dict(main, effort=True), probe, dict(main, canary=True)])}
        for form, (driver, starts) in forms.items():
            with self.subTest(form=form):
                self.tearDown()
                self.setUp()
                calls = os.path.join(self.folder, 'calls')
                if form == 'key-host':
                    code, out, _ = self.keyed(driver, script=os.path.join('fixtures', 'recorded-kit'), KIT_CALLS=calls)
                else:
                    code, out, _ = self.kit(driver, script=os.path.join('fixtures', 'recorded-kit'), KIT_CALLS=calls)
                self.assertEqual([line.partition(':')[0] for line in out], ['pass ' + n for n in CHECKS], out)
                with open(calls) as f:
                    self.assertEqual(json.load(f), starts)

    def test_a_child_living_only_during_the_main_start_is_watched_in_every_effort_form_on_linux_and_macos(self):
        macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
        both = ((sys.executable, {}), (os.path.join(NO_PROC, 'python3'), macos))
        for form, (python, env) in share((f, p) for f in ('undeclared', 'refused', 'key-host') for p in both):
            with self.subTest(form=form, python=python):
                self.tearDown()
                self.setUp()
                starts = os.path.join(self.folder, 'starts')
                driver = os.path.join(FIXTURES, 'start-child', form, 'driver')
                if form == 'key-host':
                    code, out, _ = self.keyed(driver, python=python, FAKE_STARTS=starts, **env)
                else:
                    code, out, _ = self.kit(driver, python, FAKE_STARTS=starts, **env)
                self.assertEqual([line.partition(':')[0] for line in out],
                                 ['pass ' + n for n in CHECKS[:4]] + ['fail token'], out)
                self.assertEqual(out[4], 'fail token: ' + IN_ARGS)
                with open(starts) as f:
                    self.assertEqual(len(f.read().split()), 2 if form == 'key-host' else 1,
                                     "a start ran other than the main start and the key host's effort start")

    def test_the_kits_visibility_probe_signals_ready_through_the_macos_shim_and_runs_until_its_stdin_closes(self):
        p = subprocess.run([os.path.join(NO_PROC, 'python3')] + module(os.path.join(HERE, 'kit.py')).PROBE,
                           input='', env=dict(self.env, NO_PROC_PYTHON=sys.executable), capture_output=True,
                           text=True, timeout=60)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, '.', ''))

    def test_without_proc_or_the_runs_visible_environment_stop_and_token_fail_unverified(self):
        cases = {'NO_PROC_HIDE_ENV': "ps shows no process's environment here, so the kit cannot tell which "
                                     "processes the driver started",
                 'NO_PROC_PROBE_ONLY': "ps -E never showed a process of this run, so the kit cannot tell which "
                                       "processes the driver started"}
        for hide, why in cases.items():
            for name in ('base', 'stop-leaves-run', 'token-in-env'):
                with self.subTest(hide=hide, driver=name):
                    self.tearDown()
                    self.setUp()
                    driver = BASE if name == 'base' else os.path.join(FIXTURES, 'planted', name)
                    code, out, err = self.kit(driver, os.path.join(NO_PROC, 'python3'), **{hide: '1'},
                                              PATH=NO_PROC + os.pathsep + self.env['PATH'],
                                              NO_PROC_PYTHON=sys.executable)
                    start = PASS[:3] if name == 'base' else CANT_PASS[:3]
                    self.assertEqual((code, out), (1, start + ['fail stop: ' + why, 'fail token: ' + why]), err)
                    self.assertEqual(bool(self.left()), name == 'stop-leaves-run',
                                     "the driver's own stop lost its baseline under the kit's hidden view")

    def test_probe_only_hides_environments_from_the_kits_own_listing_only(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], env=self.env)
        try:
            for caller, shown in (({}, False), ({'OPENWIZ_KIT_RUN': self.mark}, True)):
                with self.subTest(caller=caller):
                    p = subprocess.run([os.path.join(NO_PROC, 'ps'), '-A', '-ww', '-o', 'pid=', '-o', 'command=', '-E'],
                                       env=dict(self.env, NO_PROC_PROBE_ONLY='1', **caller), capture_output=True,
                                       text=True, timeout=30)
                    rows = [r for r in p.stdout.splitlines() if r.split()[:1] == [str(child.pid)]]
                    self.assertEqual((bool(rows), any('KIT_TEST=' + self.mark in r for r in rows)), (True, shown))
        finally:
            child.kill()
            child.wait()

    def test_a_failed_start_check_still_stops_its_run(self):
        sleepy = os.path.join(self.folder, 'sleepy')
        os.mkdir(sleepy)
        with open(os.path.join(sleepy, 'fake-harness'), 'w') as f:
            f.write('#!%s\nimport time\ntime.sleep(120)\n' % sys.executable)
        os.chmod(os.path.join(sleepy, 'fake-harness'), 0o700)
        wrapper = os.path.join(self.folder, 'wrapper')
        with open(wrapper, 'w') as f:
            f.write('#!%s\nimport importlib.machinery, importlib.util, sys\nsys.dont_write_bytecode = True\n'
                    'spec = importlib.util.spec_from_loader("t", importlib.machinery.SourceFileLoader("t", %r))\n'
                    't = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(t)\nt.main()\n'
                    % (sys.executable, os.path.realpath(BASE)))
        os.chmod(wrapper, 0o700)
        code, out, err = self.kit(wrapper, wait='2', PATH=sleepy + os.pathsep + self.env['PATH'])
        self.assertEqual((code, out), (1, [PASS[0], 'fail start: no builder status note appeared within 2 seconds',
                                           'fail wake: not run: start failed', 'fail stop: not run: start failed',
                                           PASS[4]]), err)
        self.assertEqual(self.left(), [], 'the run whose start check failed still runs after the kit')

    def test_no_harness_outside_the_fixtures_is_on_the_tests_path(self):
        outside = os.path.join(self.folder, 'outside')
        os.mkdir(outside)
        with open(os.path.join(outside, 'claude'), 'w') as f:
            f.write('#!/bin/sh\nexit 0\n')
        os.chmod(os.path.join(outside, 'claude'), 0o700)
        old = os.environ['PATH']
        os.environ['PATH'] = outside + os.pathsep + old
        try:
            self.tearDown()
            self.setUp()
        finally:
            os.environ['PATH'] = old
        self.assertIsNone(shutil.which('claude', path=self.env['PATH']), 'the PATH reaches a real claude')
        self.assertEqual(shutil.which('fake-harness', path=self.env['PATH']), os.path.join(FIXTURES, 'fake-harness'))
        with self.assertRaisesRegex(AssertionError, 'could launch a real harness'):
            self.kit(BASE, PATH=outside + os.pathsep + self.env['PATH'])

    def test_a_checkout_executable_outside_the_fixtures_is_refused_as_a_harness(self):
        local = os.path.join(self.folder, 'local')
        os.mkdir(local)
        os.symlink(os.path.realpath(TEMPLATE), os.path.join(local, 'codex'))
        self.assertTrue(os.path.realpath(shutil.which('codex', path=local)).startswith(REPO + os.sep))
        with self.assertRaisesRegex(AssertionError, 'codex on the PATH is .*outside the fixtures'):
            no_real_harness(local)

    def test_each_planted_driver_fails_its_check(self):
        for name, lines in share(PLANTED.items()):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.assertEqual(self.kit(os.path.join(FIXTURES, 'planted', name))[:2], (1, lines))

    def test_a_refusal_holding_a_credential_never_reaches_the_output(self):
        sample = planted('refuses-with-credential').SAMPLE
        for escape in ('', '1'):
            with self.subTest(escape=escape):
                self.tearDown()
                self.setUp()
                self.env['KIT_ESCAPE'] = escape
                self.assertFalse(any(sample in v for v in self.env.values()))
                code, out, err = self.kit(os.path.join(FIXTURES, 'planted', 'refuses-with-credential'))
                self.assertNotIn(sample, '\n'.join(out) + err)
                self.assertEqual((code, out), (1, CANT_PASS[:3] + [
                    'fail stop: its stop output held a credential, which the kit does not show',
                    'fail token: the driver printed a credential; its answer to a token field: its start output '
                    'held a credential, which the kit does not show']))

    def test_each_status_contract_credential_format_is_caught(self):
        formats = planted('leaks-format').FORMATS
        self.assertLessEqual(set(CONTRACT_FORMATS), set(formats))
        for name, sample in share(formats.items()):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.env['KIT_LEAK'] = name
                self.assertFalse(any(sample in v for v in self.env.values()))
                code, out, err = self.kit(os.path.join(FIXTURES, 'planted', 'leaks-format'))
                self.assertEqual((code, out), (1, CANT_PASS[:4] + ['fail token: the driver printed a credential']))
                self.assertNotIn(sample, '\n'.join(out) + err)

    def test_template_and_schema_refuse_the_same_starts(self):
        sys.path.insert(0, HERE)
        import kit
        good = {'repository': 'example/site', 'ticket': 7, 'skill': 'build-ticket', 'harness': 'true',
                'model': 'Opus 5.5 Medium'}
        cases = [json.dumps(good), json.dumps(dict(good, token='x')), json.dumps({'repository': 'example/site'}),
                 json.dumps(dict(good, ticket=0)), json.dumps(dict(good, ticket='7')),
                 json.dumps(dict(good, ticket=True)), json.dumps(dict(good, repository='a/b/c')),
                 json.dumps(dict(good, skill='Build')), json.dumps(dict(good, skill='b' * 61)),
                 json.dumps(dict(good, harness='/usr/bin/true')), json.dumps(dict(good, model='m' * 101)),
                 json.dumps(dict(good, model='m\n')), json.dumps([good]), 'not json',
                 json.dumps(good)[:-1] + ', "ticket": 8}']
        schema = kit.load_schema()['commands']['start']['input']
        for case in cases:
            with self.subTest(case):
                try:
                    valid = kit.invalid(kit.parse(case), schema) is None
                except ValueError:
                    valid = False
                p = subprocess.run([TEMPLATE, 'start'], input=case, env=self.env, capture_output=True, text=True,
                                   timeout=60)
                self.assertEqual((p.returncode == 0), valid, p.stdout)

    def model_start(self, model):
        start = {'repository': 'example/site', 'ticket': 7, 'skill': 'build-ticket', 'harness': 'synthetic-none',
                 'model': model}
        sys.path.insert(0, HERE)
        import kit
        schema = kit.invalid(start, kit.load_schema()['commands']['start']['input'])
        p = subprocess.run([LOCAL, 'start'], input=json.dumps(start), capture_output=True, text=True, timeout=60,
                           env=dict(self.env, OPENWIZ_LOCAL_STATE=os.path.join(self.folder, 'local')))
        return schema, p.returncode, json.loads(p.stdout)['error'], kit.holds_credential(model)

    def test_real_provider_qualified_models_pass_the_schema_and_the_local_driver(self):
        for model, source in REAL_MODELS.items():
            with self.subTest(model, source=source):
                self.assertEqual(self.model_start(model),
                                 (None, 1, 'harness synthetic-none is not one this driver runs', False))

    def test_bad_model_shapes_are_refused_by_the_schema_and_the_local_driver(self):
        for model in BAD_MODELS:
            with self.subTest(model):
                schema, code, error, _ = self.model_start(model)
                self.assertRegex(schema, '^model (does not match|has the wrong length)')
                self.assertEqual((code, error), (1, 'model is not valid'))
        self.assertEqual(self.model_start('m' * 100)[:3],
                         (None, 1, 'harness synthetic-none is not one this driver runs'))

    def test_a_credential_sent_as_a_provider_qualified_model_is_still_refused(self):
        for model in ('s' + 'k-' + 'Synthetic0Model0Value00', 'openrouter/s' + 'k-' + 'Synthetic0Model0Value00'):
            with self.subTest(model):
                self.assertEqual(self.model_start(model)[1:],
                                 (1, 'model looks like a credential, so nothing was saved or started', True))

    def test_key_check_nested_probe_uses_synthetic_repo_and_model(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        driver = os.path.join(FIXTURES, 'key-host-probe', 'driver')
        cases = [('outer repo differs', 'other/throwaway', 'Synthetic 1'),
                 ('outer model differs', 'example/site', 'Other Model 2')]
        for label, repo, model in cases:
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                answers = [
                    {'method': 'GET', 'path': '/v1/repositories', 'status': 200, 'body': {'repository': repo}},
                    {'method': 'GET', 'path': '/v1/models', 'status': 200, 'body': {'model': model}},
                ]
                host = kit.FakeHost(answers=answers, test_key=KEY)
                self.addCleanup(host.close)
                env = dict(self.env, DEVIN_API_KEY=KEY, OPENWIZ_HOSTKEY_TEST_ORIGIN=host.origin)
                no_real_harness(env['PATH'])
                p = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'kit.py'), '--driver', driver,
                                    '--repo', repo, '--ticket', '7', '--harness', 'fake-harness',
                                    '--model', model, '--tracker', self.env['KIT_TRACKER'], '--wait', '8'],
                                   env=env, capture_output=True, text=True, timeout=120,
                                   cwd=os.path.join(HERE, '..', '..'))
                self.assertEqual((p.returncode, p.stdout.splitlines()), (0, PASS[:4] + [KEY_PASS]), p.stderr)
                self.assertNotIn('kit-canary-', p.stdout + p.stderr)
                self.assertNotIn(KEY, p.stdout + p.stderr)

    def test_key_host_fixture_echoes_request_uuid_on_create(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        driver = os.path.join(FIXTURES, 'key-host-echo', 'driver')
        answers = [{'method': 'POST', 'path': '/v1/runs/[^/]+/start', 'status': 200,
                    'body': {'id': '{{request.id}}'}}]
        host = kit.FakeHost(answers=answers, test_key=KEY)
        self.addCleanup(host.close)
        code, out, err = self.kit(driver, DEVIN_API_KEY=KEY, OPENWIZ_HOSTKEY_TEST_ORIGIN=host.origin)
        self.assertEqual((code, out), (0, PASS[:4] + [KEY_PASS]), err)
        self.assertNotIn('kit-canary-', '\n'.join(out) + err)
        self.assertNotIn(KEY, '\n'.join(out) + err)

    def test_malformed_echo_placeholder_in_kit_host_json_is_refused(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        bad_dir = os.path.join(self.folder, 'bad-echo')
        os.makedirs(os.path.join(bad_dir, 'fixtures'))
        shutil.copy(os.path.join(FIXTURES, 'key-host', 'README.md'), os.path.join(bad_dir, 'README.md'))
        driver = os.path.join(bad_dir, 'driver')
        with open(driver, 'w') as f:
            f.write('#!%s\nimport importlib.machinery, importlib.util, sys\nsys.dont_write_bytecode = True\n'
                    's = importlib.util.spec_from_loader("kh", importlib.machinery.SourceFileLoader("kh", %r))\n'
                    'm = importlib.util.module_from_spec(s)\ns.loader.exec_module(m)\nm.t.main()\n'
                    % (sys.executable, KEY_HOST))
        os.chmod(driver, 0o700)
        with open(os.path.join(bad_dir, 'fixtures', 'kit-host.json'), 'w') as f:
            json.dump({'answers': [{'method': 'POST', 'path': '/v1/runs/[^/]+/start', 'status': 200,
                                    'body': {'id': '{{other.id}}'}}]}, f)
        host = kit.FakeHost(test_key=KEY)
        self.addCleanup(host.close)
        code, out, err = self.kit(driver, DEVIN_API_KEY=KEY, OPENWIZ_HOSTKEY_TEST_ORIGIN=host.origin)
        self.assertEqual(code, 2, '\n'.join(out) + err)
        self.assertIn("cannot read the driver's fixtures/kit-host.json:", err)
        self.assertIn('malformed echo placeholder', err)
        malformed = [
            {'id': '{{}}'}, {'id': '{{request}}'}, {'id': '{{request.}}'}, {'id': '{{request..id}}'},
            {'id': '{{other.id}}'}, {'id': '{{start}}'}, {'id': '{{start.unknown}}'}, {'id': '{{start.model.sub}}'},
            {'id': '{{request.id'}, {'id': 'request.id}}'}, {'id': 'prefix-{{request.id}}'},
            {'id': '{{request.id!}}'}, {'{{request.id}}': 'value'}, [{'nested': '{{request.1bad}}'}],
        ]
        for body in malformed:
            with self.subTest(body=body):
                with self.assertRaisesRegex(ValueError, 'malformed echo placeholder'):
                    kit.FakeHost(answers=[{'method': 'POST', 'path': '/v1/runs', 'status': 200, 'body': body}])

    def test_echo_placeholder_nested_and_fails_closed_when_missing(self):
        import urllib.error
        import urllib.request
        kit = module(os.path.join(HERE, 'kit.py'))
        answers = [{'method': 'POST', 'path': '/v1/runs', 'status': 200,
                    'body': {'id': '{{request.meta.id}}', 'ticket': '{{request.ticket}}'}}]
        host = kit.FakeHost(answers=answers)
        self.addCleanup(host.close)
        for bad in (b'{"meta": {}, "ticket": 7}', b'{"meta": "scalar", "ticket": 7}', b'[1, 2]', b'not-json', b''):
            with self.subTest(bad=bad):
                req = urllib.request.Request(host.origin + '/v1/runs', data=bad, method='POST')
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=10)
                self.assertEqual(ctx.exception.code, 400)
        payload = json.dumps({'meta': {'id': '{{request.ticket}}'}, 'ticket': 7}).encode()
        req = urllib.request.Request(host.origin + '/v1/runs', data=payload, method='POST')
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read().decode()), {'id': '{{request.ticket}}', 'ticket': 7})

    def test_refusals_include_next_across_version_schema_start_wake_and_stop(self):
        driver = os.path.join(self.folder, 'refusal-driver')
        with open(driver, 'w') as f:
            f.write('#!%s\nimport json, os, subprocess, sys\n'
                    'cmd = sys.argv[1] if len(sys.argv) > 1 else ""\n'
                    'raw = sys.stdin.read() if cmd in ("start", "wake", "stop") else ""\n'
                    'req = json.loads(raw) if raw.strip() else {}\n'
                    'want = os.environ.get("REFUSE_CMD")\n'
                    'if cmd == want and not (cmd == "start" and "effort" in req):\n'
                    '    if cmd == "stop":\n'
                    '        subprocess.run([%r, "stop"], input=raw, text=True, capture_output=True)\n'
                    '    print(json.dumps({"error": os.environ["REFUSE_ERR"], "next": os.environ["REFUSE_NEXT"]}))\n'
                    '    sys.exit(1)\n'
                    'p = subprocess.run([%r] + sys.argv[1:], input=raw, text=True)\n'
                    'sys.exit(p.returncode)\n'
                    % (sys.executable, BASE, BASE))
        os.chmod(driver, 0o700)
        cases = [
            ('version', 0, 'fail version', 'version unavailable', 'install runtime v1, then retry'),
            ('schema', 0, 'fail version', 'schema unreadable', 'reinstall the driver package'),
            ('start', 1, 'fail start', 'target missing', 'set TARGET to user@host before retrying'),
            ('wake', 2, 'fail wake', 'wake channel closed', 'restart the remote session and retry'),
            ('stop', 3, 'fail stop', 'stop target busy', 'stop the run manually from the host dashboard'),
        ]
        for cmd, idx, prefix, err_text, next_text in cases:
            with self.subTest(cmd=cmd):
                code, out, err = self.kit(driver, REFUSE_CMD=cmd, REFUSE_ERR=err_text, REFUSE_NEXT=next_text)
                self.assertEqual(code, 1, '\n'.join(out) + err)
                self.assertEqual(out[idx], '%s: %s; next: %s' % (prefix, err_text, next_text))
        code, out, err = self.kit(driver, REFUSE_CMD='start', REFUSE_ERR='target missing',
                                  REFUSE_NEXT='use ' + TOKEN + ' to retry')
        self.assertEqual(code, 1, '\n'.join(out) + err)
        self.assertEqual(out[1], 'fail start: its start output held a credential, which the kit does not show')
        self.assertNotIn(TOKEN, '\n'.join(out) + err)

    def standalone_key_driver(self, name, host='examplehost', variable='EXAMPLEHOST_API_KEY',
                              keychain='openwiz-examplehost', origin='https://api.examplehost.example',
                              effort=False, mutate=None, write_entry=True):
        folder = os.path.join(self.folder, name)
        os.makedirs(folder, exist_ok=True)
        src_dir = os.path.join(FIXTURES, 'effort-key-host' if effort else 'key-host')
        with open(os.path.join(src_dir, 'driver')) as f:
            code = f.read()
        code = code.replace(
            "os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..')",
            repr(os.path.abspath(os.path.join(HERE, '..', '..'))),
        ).replace(
            "os.path.dirname(os.path.abspath(__file__))",
            repr(os.path.abspath(src_dir)),
        ).replace("HOST = 'devin'", "HOST = %r" % host).replace(
            "k = load('keyhost', '..', 'key-host', 'driver')",
            "k = load('keyhost', '..', 'key-host', 'driver')\nk.HOST = %r" % host,
        )
        if mutate:
            code = mutate(code)
        driver = os.path.join(folder, 'driver')
        with open(driver, 'w') as f:
            f.write(code)
        os.chmod(driver, 0o700)
        readme = ('# Standalone %s driver\n\nLogin: held by %s\n' % (host, host)
                  + ('Effort: passed as the `effort` field of the start request\n' if effort else '')
                  + '\nThe key is your `%s`, or the keychain entry `%s`; the driver never sees it.\n'
                  % (variable, keychain))
        with open(os.path.join(folder, 'README.md'), 'w') as f:
            f.write(readme)
        entry = os.path.join(folder, 'key-host.json')
        if write_entry:
            with open(entry, 'w') as f:
                json.dump({host: {'origin': origin, 'variable': variable, 'keychain': keychain}}, f)
        return driver, entry

    def test_key_host_option_passes_fixture_driver_from_own_entry_file(self):
        kit = module(os.path.join(HERE, 'kit.py'))
        driver, entry = self.standalone_key_driver('own-repo')
        rel_entry = os.path.relpath(entry, os.path.join(HERE, '..', '..'))
        want_token = ('pass token: no login or token passed through the driver, and on start, wake and stop the '
                      'examplehost key reached its host only from the key helper, in its header')
        for label, arg in (('absolute', entry), ('relative', rel_entry)):
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                driver, entry = self.standalone_key_driver('own-repo-' + label)
                arg = entry if label == 'absolute' else os.path.relpath(entry, os.path.join(HERE, '..', '..'))
                host = kit.FakeHost(test_key=KEY)
                self.addCleanup(host.close)
                code, out, err = self.kit(driver, extra=('--key-host', arg),
                                          OPENWIZ_HOSTKEY_TEST_ORIGIN=host.origin)
                self.assertEqual((code, out, err), (0, PASS[:4] + [want_token], NOT_DECLARED))
                lines = [re.sub(r'run-[0-9a-f]{12}', '<run>', r[0].rpartition(' ')[0]) for r in host.requests]
                self.assertEqual(lines, ['POST /v1/runs/<run>/start', 'POST /v1/runs/<run>/wake',
                                         'DELETE /v1/runs/<run>'])
                for _, headers, _ in host.requests:
                    self.assertEqual([v for k, v in headers if k == 'Authorization'], ['Bearer ' + KEY])
        self.tearDown()
        self.setUp()
        driver, entry = self.standalone_key_driver('own-repo-effort', effort=True)
        host = kit.FakeHost(test_key=KEY)
        self.addCleanup(host.close)
        code, out, err = self.kit(driver, extra=('--key-host', entry), OPENWIZ_HOSTKEY_TEST_ORIGIN=host.origin)
        want_start = "pass start: the run posted builder status note 3; effort: medium reached the kit's fake examplehost host"
        want_wake = 'pass wake: the run edited builder status note 3'
        self.assertEqual((code, out, err), (0, [PASS[0], want_start, want_wake, PASS[3], want_token], ''))

    def test_key_host_option_preserves_every_key_check_refusal(self):
        kit = module(os.path.join(HERE, 'kit.py'))

        def put(driver_path, filename, content):
            with open(os.path.join(os.path.dirname(driver_path), filename), 'w') as f:
                f.write(content)

        cases = [
            ('extra-file-names-var', None,
             lambda d: put(d, 'extra.py', 'X = "EXAMPLEHOST_API_KEY"\n'),
             "the driver's file extra.py names EXAMPLEHOST_API_KEY, the key's variable"),
            ('keychain-tool-in-file', None,
             lambda d: put(d, 'tool.sh', 'secret-tool lookup service x\n'),
             "the driver's file tool.sh calls the keychain tool secret-tool"),
            ('skips-wake-helper',
             lambda c: c.replace("ask('POST', path(run, 'wake' if woken else 'start'), body(req))",
                                 "if not woken:\n        ask('POST', path(run, 'start'), body(req))"),
             None,
             "wake sent the kit's fake host no request through the key helper"),
            ('skips-stop-helper',
             lambda c: c.replace("ask('DELETE', path(run))", "pass"),
             None,
             "stop sent the kit's fake host no request through the key helper"),
            ('bypass-helper-directly',
             lambda c: c.replace("ask('POST', path(run, 'wake' if woken else 'start'), body(req))", "pass")
                        .replace("ask('DELETE', path(run))", "pass"),
             None,
             "the examplehost key never reached the kit's fake host"),
            ('runtime-script-names-var',
             lambda c: c.replace(
                 "return launch(req, run, woken)",
                 "subprocess.Popen([sys.executable, os.environ['OUTSIDE_SCRIPT']])\n    return launch(req, run, woken)"),
             None,
             "names EXAMPLEHOST_API_KEY, the key's variable"),
        ]
        for label, mutate, setup, want in cases:
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                driver, entry = self.standalone_key_driver('refuse-' + label, mutate=mutate)
                if setup:
                    setup(driver)
                extra_env = {}
                if label == 'runtime-script-names-var':
                    outside = os.path.join(self.folder, 'outside.py')
                    with open(outside, 'w') as f:
                        f.write('import signal\nX = "EXAMPLEHOST_API_KEY"\nsignal.alarm(1)\nsignal.pause()\n')
                    extra_env['OUTSIDE_SCRIPT'] = outside
                host = kit.FakeHost(test_key=KEY)
                self.addCleanup(host.close)
                code, out, err = self.kit(driver, extra=('--key-host', entry),
                                          OPENWIZ_HOSTKEY_TEST_ORIGIN=host.origin, **extra_env)
                self.assertEqual(code, 1, '\n'.join(out) + err)
                self.assertTrue(out[-1].startswith('fail token: '), out)
                self.assertIn(want, out[-1])
                self.assertNotIn('kit-canary-', '\n'.join(out) + err)

    def test_key_host_option_fails_closed_on_invalid_clashing_symlink_or_unmatched_entries(self):
        driver, good_entry = self.standalone_key_driver('bad-cases')
        valid_obj = {'examplehost': {'origin': 'https://api.examplehost.example',
                                     'variable': 'EXAMPLEHOST_API_KEY', 'keychain': 'openwiz-examplehost'}}
        symlink = os.path.join(self.folder, 'link-entry.json')
        os.symlink(good_entry, symlink)
        subdir = os.path.join(self.folder, 'entry-dir')
        os.mkdir(subdir)
        bad_payloads = {
            'empty-object': '{}',
            'not-json': '{bad',
            'duplicate-key': '{"examplehost": %s, "examplehost": %s}' % (
                json.dumps(valid_obj['examplehost']), json.dumps(valid_obj['examplehost'])),
            'nan-constant': '{"examplehost": {"origin": NaN, "variable": "EXAMPLEHOST_API_KEY", "keychain": "openwiz-examplehost"}}',
            'extra-header': json.dumps({'examplehost': dict(valid_obj['examplehost'], header='authorization-bearer')}),
            'extra-field': json.dumps({'examplehost': dict(valid_obj['examplehost'], extra='x')}),
            'missing-field': json.dumps({'examplehost': {'origin': 'https://api.examplehost.example', 'variable': 'EXAMPLEHOST_API_KEY'}}),
            'bad-host-name': json.dumps({'BadHost': valid_obj['examplehost']}),
            'http-origin': json.dumps({'examplehost': dict(valid_obj['examplehost'], origin='http://api.examplehost.example')}),
            'bad-variable': json.dumps({'examplehost': dict(valid_obj['examplehost'], variable='lower_key')}),
            'clash-name': json.dumps({'devin': valid_obj['examplehost']}),
            'clash-variable': json.dumps({'examplehost': dict(valid_obj['examplehost'], variable='DEVIN_API_KEY')}),
            'clash-keychain': json.dumps({'examplehost': dict(valid_obj['examplehost'], keychain='openwiz-devin')}),
            'internal-clash': json.dumps({
                'examplehost': valid_obj['examplehost'],
                'secondhost': dict(valid_obj['examplehost'], origin='https://api.secondhost.example', keychain='openwiz-second'),
            }),
            'oversize': '{"examplehost": {"origin": "https://api.examplehost.example", "variable": "EXAMPLEHOST_API_KEY", "keychain": "openwiz-examplehost"}}' + (' ' * 70000),
        }
        paths = [('missing', os.path.join(self.folder, 'no-such.json')), ('empty-arg', ''),
                 ('directory', subdir), ('symlink', symlink)]
        for label, raw in bad_payloads.items():
            p = os.path.join(self.folder, 'bad-%s.json' % label)
            with open(p, 'w') as f:
                f.write(raw)
            paths.append((label, p))
        for label, arg in paths:
            with self.subTest(label):
                code, out, err = self.kit(driver, extra=('--key-host', arg))
                self.assertEqual((code, out), (2, []), err)
                self.assertTrue(err.startswith('kit.py: '), err)
        other_entry = os.path.join(self.folder, 'unmatched.json')
        with open(other_entry, 'w') as f:
            json.dump({'otherhost': {'origin': 'https://api.otherhost.example',
                                     'variable': 'OTHERHOST_API_KEY', 'keychain': 'openwiz-otherhost'}}, f)
        code, out, err = self.kit(driver, extra=('--key-host', other_entry))
        self.assertEqual((code, out), (2, []), err)
        self.assertIn('README.md', err)
        os.unlink(os.path.join(os.path.dirname(driver), 'README.md'))
        code, out, err = self.kit(driver, extra=('--key-host', good_entry))
        self.assertEqual((code, out), (2, []), err)
        self.assertIn('README.md', err)

    def test_key_host_option_without_test_origin_does_not_poison_outer_start_env(self):
        driver, entry = self.standalone_key_driver('no-outer-origin')
        probe = (
            'import argparse, importlib.machinery, importlib.util, json, os, sys; '
            'p = sys.argv[1]; '
            'spec = importlib.util.spec_from_loader("kit", importlib.machinery.SourceFileLoader("kit", p)); '
            'kit = importlib.util.module_from_spec(spec); spec.loader.exec_module(kit); '
            'args = argparse.Namespace(driver=sys.argv[2], repo="example/site", ticket=7, skill="build-ticket", '
            'harness="fake-harness", model="Synthetic 1", effort="medium", tracker=sys.argv[3], wait=8, '
            'key_host=sys.argv[4]); '
            'k = kit.Kit(args, kit.Ticket(args.repo, args.ticket, args.tracker)); '
            'print(json.dumps({"has_reg": "OPENWIZ_HOSTKEY_TEST_REGISTRY" in k.env, '
            '"hosts": k.key_hosts(), "var": k.hosts["examplehost"]["variable"]}))'
        )
        env = {k: v for k, v in self.env.items()
               if k not in ('OPENWIZ_HOSTKEY_TEST_ORIGIN', 'OPENWIZ_HOSTKEY_TEST_REGISTRY')}
        p = subprocess.run([sys.executable, '-I', '-c', probe, os.path.join(HERE, 'kit.py'),
                            driver, self.env['KIT_TRACKER'], entry],
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        got = json.loads(p.stdout)
        self.assertEqual(got, {'has_reg': False, 'hosts': ['examplehost'], 'var': 'EXAMPLEHOST_API_KEY'})


    def planted_run(self, broken=''):
        out, path = os.path.join(self.folder, 'out'), os.path.join(self.folder, 'test_planted.py')
        os.mkdir(out)
        with open(path, 'w') as f:
            f.write(PLANTED_SUITE % os.path.abspath(__file__))
        p = subprocess.run([sys.executable, '-I', path], env=dict(self.env, PLANTED_OUT=out, PLANTED_BREAK=broken,
                                                                  KIT_JOBS='3'),
                           capture_output=True, text=True, timeout=120)
        return p.returncode, p.stdout + p.stderr, sorted(n.split('-') for n in os.listdir(out))

    def test_the_parallel_run_gives_every_case_of_a_split_test_to_exactly_one_worker(self):
        code, text, cases = self.planted_run()
        self.assertEqual(code, 0, text)
        self.assertEqual([c for c, _ in cases], list('0123456'), 'a case ran twice or not at all')
        self.assertEqual(len({pid for _, pid in cases}), 3, 'the three shares did not each get their own worker')
        self.assertRegex(text, r'Ran 2 tests in [0-9.]+s as 4 workers, 3 at a time\n\nOK\n$')

    def test_the_parallel_run_fails_when_a_worker_fails_hangs_or_leaves_without_finishing_its_test(self):
        for broken, why in (('fail', 'Planted.test_breaks ... FAIL'),
                            ('exit', 'Planted.test_breaks ... FAIL: the worker left without finishing its one test'),
                            ('hang', 'Planted.test_breaks ... FAIL: the worker ran over 8 seconds and was stopped')):
            with self.subTest(broken):
                self.tearDown()
                self.setUp()
                code, text, cases = self.planted_run(broken)
                self.assertEqual(code, 1, text)
                self.assertIn(why, text)
                self.assertRegex(text, r'Ran 2 tests in [0-9.]+s as 4 workers, 3 at a time\n\nFAILED \(workers=1\)\n$')
                self.assertEqual([c for c, _ in cases], list('0123456'), 'a failure stopped the other workers')

    def test_the_parallel_plan_holds_every_test_once_or_once_in_each_of_its_shares(self):
        p = subprocess.run([sys.executable, '-I', os.path.abspath(__file__), '--plan'], env=self.env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        plan = {}
        for name, part in map(json.loads, p.stdout.splitlines()):
            plan.setdefault(name, []).append(part)
        self.assertEqual(sorted(plan), sorted([c.__name__ + '.' + n for c in (Kit, AdapterTestHelpers)
                                               for n in unittest.defaultTestLoader.getTestCaseNames(c)]))
        split = {name: parts for name, parts in plan.items() if parts != ['']}
        self.assertEqual(sorted(map(len, split.values())), [2, 2, 2, 2, 4, 4, 6, 8], 'the split tests')
        for name, parts in split.items():
            self.assertEqual(parts, ['%d/%d' % (k, len(parts)) for k in range(len(parts))], name)

    def test_no_proc_python_wrapper_preserves_cwd_without_cd_subshell(self):
        wrapper = os.path.join(NO_PROC, 'python3')
        with open(wrapper) as f:
            source = f.read()
        self.assertNotRegex(source, r'(?m)(?:^|[;&|(\s])cd\s',
                            'no-proc/python3 must not fork a cd subshell while holding caller relative argv')
        work = os.path.join(self.folder, 'work')
        spy = os.path.join(self.folder, 'spy')
        os.makedirs(work)
        os.makedirs(spy)
        dirname_spy = os.path.join(spy, 'dirname')
        with open(dirname_spy, 'w') as f:
            f.write('#!/bin/sh\necho unexpected dirname subshell >&2\nexit 99\n')
        os.chmod(dirname_spy, 0o755)
        os.makedirs(os.path.join(spy, 'python3'))
        keep = os.path.join(work, 'keep.txt')
        with open(keep, 'wb') as f:
            f.write(b'existing-data\n')
        probe = 'import os, sys; print(os.path.realpath(os.getcwd()), sys.platform, os.path.isdir("/proc/self"))'
        want = '%s darwin False\n' % os.path.realpath(work)
        no_env_python = {k: v for k, v in self.env.items() if k != 'NO_PROC_PYTHON'}
        failed = subprocess.run(
            [wrapper, '-c', probe], cwd=work,
            env=dict(no_env_python, PATH=spy + os.pathsep + NO_PROC),
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual((failed.returncode, failed.stdout), (127, ''), failed.stderr)
        with open(keep, 'rb') as f:
            self.assertEqual(f.read(), b'existing-data\n')
        cases = (
            ('absolute', [wrapper, '-c', probe],
             dict(self.env, PATH=spy + os.pathsep + self.env['PATH'], NO_PROC_PYTHON=sys.executable)),
            ('relative', [os.path.relpath(wrapper, work), '-c', probe],
             dict(self.env, PATH=spy + os.pathsep + self.env['PATH'], NO_PROC_PYTHON=sys.executable)),
            ('path-lookup', ['python3', '-c', probe],
             dict(no_env_python,
                  PATH=spy + os.pathsep + NO_PROC + os.pathsep + self.env['PATH'])),
        )
        for label, argv, env in cases:
            with self.subTest(label):
                p = subprocess.run(argv, cwd=work, env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual((p.returncode, p.stdout), (0, want), p.stderr)
        with open(keep, 'rb') as f:
            self.assertEqual(f.read(), b'existing-data\n')


ADAPTERS = os.path.join(REPO, 'adapters')


class AdapterTestHelpers(unittest.TestCase):
    def test_no_adapter_test_copies_a_shared_or_another_adapters_helper(self):
        import ast
        seen = {}
        shared = [('kernel/driver-kit', os.path.join(HERE, 'adapter_tests.py'))]
        tests = [(name, os.path.join(ADAPTERS, name, 'test_driver.py')) for name in sorted(os.listdir(ADAPTERS))]
        for name, path in shared + tests:
            if not os.path.isfile(path):
                continue
            with open(path) as f:
                source = f.read()
            for node in ast.parse(source).body:
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    seen.setdefault(ast.get_source_segment(source, node), []).append(f'{name}:{node.name}')
        self.assertEqual(sorted(places for places in seen.values() if len(places) > 1), [])


if __name__ == '__main__':
    sys.exit(run(sys.argv, SPLIT))
