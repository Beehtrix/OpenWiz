#!/usr/bin/env python3
from concurrent.futures import ThreadPoolExecutor
import fcntl
import importlib.machinery
import importlib.util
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
import types
import unittest

sys.dont_write_bytecode = True


def _available_cpus():
    detected = os.cpu_count() or 1
    try:
        quota, period = open('/sys/fs/cgroup/cpu.max').read().split()[:2]
        if quota != 'max' and int(period) > 0:
            detected = min(detected, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return detected


def _worker_count(task_count, cap=4):
    raw = os.environ.get('OPENWIZ_TEST_WORKERS')
    if raw:
        try:
            return max(1, min(int(raw), task_count))
        except ValueError:
            pass
    return max(1, min(_available_cpus(), cap, task_count))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'kernel', 'driver-kit'))
from adapter_tests import alive, read
sys.path.pop(0)
DRIVER = os.path.join(HERE, 'driver')
KIT = os.path.join(HERE, '..', '..', 'kernel', 'driver-kit')
sys.path.insert(0, KIT)
import kit
NO_PROC = os.path.join(HERE, '..', '..', 'kernel', 'driver-kit', 'fixtures', 'no-proc')
LISTED_ROWS = 'agy amp auggie copilot gemini goose junie kilo kimi oz pi qwen'.split()

TOKEN = 'gh' + 'p_' + 'Synthetic0Local0Value' * 2 + '00'
OPAQUE = 'opaque-fixture-value-7Kq2Zr9w'
NO_LSOF = ('driver: lsof could not run or failed, so the driver could not check which processes hold this '
           "run's output file open; it ended only the turns' process groups and the processes their "
           'supervisors recorded')
PASS = ['pass version: openwiz:records v1, and the schema is driver v1',
        'pass start: the run posted builder status note 1; effort: medium reached a process the run started',
        'pass wake: the run edited builder status note 1',
        'pass stop: the run ended, and a wake after it is refused',
        'pass token: no login or token passed through the driver']
BREAKS_AFTER_SPAWN = '''import importlib.machinery, importlib.util, os, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_loader('local', importlib.machinery.SourceFileLoader('local', %r))
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
launch = t.launch
def broken(*args):
    turn = launch(*args)
    if os.environ['BREAK'] == 'write':
        os.mkdir(os.path.join(t.STATE, args[1] + '.json.new'))
    else:
        os.chmod(t.STATE, 0o500)
    return turn
t.launch = broken
t.main()
'''
FAKE_CGROUP = '''import importlib.machinery, importlib.util, os, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_loader('local', importlib.machinery.SourceFileLoader('local', %r))
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
t.PROC_CGROUP = os.path.join(os.environ['FAKE_CGROUP'], 'proc')
t.CGROUP = os.path.join(os.environ['FAKE_CGROUP'], 'sys')
t.main()
'''
CPU = ('OMP_NUM_THREADS', 'PYTHON_CPU_COUNT', 'CARGO_BUILD_JOBS')


TIMED_DRIVER = '''import fcntl, importlib.machinery, importlib.util, json, os, sys, time
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_loader('local', importlib.machinery.SourceFileLoader('local', %r))
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
t.SELF = os.path.abspath(__file__)
t.limit_now = lambda: float(os.environ['FAKE_NOW'])
t.limit_jitter = lambda: float(os.environ.get('FAKE_JITTER', '5'))
def fake_sleep(seconds, run):
    with open(os.environ['FAKE_WAITS'], 'a') as f:
        f.write('%%.1f\\n' %% seconds)
    hold = os.environ.get('FAKE_HOLD_WAIT')
    while hold and os.path.exists(hold):
        if t.limit_stop_requested(run):
            return False
        time.sleep(0.05)
    return not t.limit_stop_requested(run)
t.limit_sleep = fake_sleep
if os.environ.get('FAKE_RESUME_LOCK'):
    popen = t.subprocess.Popen
    def check_resume_lock(*args, **kwargs):
        if args[0][1:2] == ['-p'] and args[0][2].startswith('You were woken'):
            run = os.environ['OPENWIZ_RUN']
            with open(os.path.join(t.STATE, run + '.lock'), 'rb') as lock_file:
                try:
                    fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = False
                except BlockingIOError:
                    locked = True
                info = t.read_limit_state(run) or {}
                with open(os.environ['FAKE_RESUME_LOCK'], 'w') as f:
                    json.dump([locked, info.get('waiting')], f)
        return popen(*args, **kwargs)
    t.subprocess.Popen = check_resume_lock
t.main()
'''

SLOW_FIRST_SAVE = '''import importlib.machinery, importlib.util, os, sys, time
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_loader('local', importlib.machinery.SourceFileLoader('local', %r))
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
saved = t.saved
def slow(run, state=None):
    if state is not None and state['workspace'] is None and not state['stopped']:
        time.sleep(float(os.environ['SLOW_SAVE']))
    return saved(run, state)
t.saved = slow
t.main()
'''
FULL = 'this host is full: start on the next host, or wait for a free place'
BAD_CAP = {'error': 'OPENWIZ_LOCAL_MAX is not a whole number from 1 to 1000; nothing was started',
           'next': 'set OPENWIZ_LOCAL_MAX to a whole number from 1 to 1000, or unset it for no cap, then start again'}


HANDS_OFF_AS_IT_EXITS = """#!%s
import os, subprocess, time
time.sleep(0.7)
worker = subprocess.Popen(['sleep', '120'], start_new_session=True, stdin=subprocess.DEVNULL)
with open(%r, 'w') as f:
    f.write('%%d %%d' %% (os.getpid(), worker.pid))
"""

class Local(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.bin = os.path.join(self.folder, 'bin')
        os.mkdir(self.bin)
        for name, fake in (('claude', 'fake-harness'), ('codex', 'fake-harness'), ('gh', 'gh')):
            os.symlink(os.path.join(HERE, 'fixtures', fake), os.path.join(self.bin, name))
        repos = os.path.join(self.folder, 'repos')
        for repo, row in (('site', '| Harness permission mode | `acceptEdits` |'), ('blog', '| Harness | x |'),
                          ('refuser', '| Harness permission mode | `refuse` |'),
                          ('expired', '| Harness permission mode | `expired` |'),
                          ('broken', '| Harness permission mode | `fail` |'), ('quick', '| Harness permission mode | `quick` |'),
                          ('raiser', '| Harness permission mode | `bypassPermissions` |'),
                          ('unapproved', '| Harness permission mode | `acceptEdits` |')):
            os.makedirs(os.path.join(repos, 'example', repo, 'docs', 'agents'))
            with open(os.path.join(repos, 'example', repo, 'docs', 'agents', 'fleet.md'), 'w') as f:
                f.write('# Fleet\n\n| Setting | Value |\n| --- | --- |\n%s\n' % row)
        self.tracker = os.path.join(self.folder, 'tracker.json')
        with open(self.tracker, 'w') as f:
            json.dump({'record_authors': ['Example-Bot[bot]'], 'comments': []}, f)
        self.mark = secrets.token_hex(8)
        self.log = os.path.join(self.folder, 'turns')
        self.env = dict({k: v for k, v in os.environ.items() if k not in CPU + ('BASH_ENV', 'CLAUDE_ENV_FILE')},
                        KIT_TRACKER=self.tracker, LOCAL_TEST=self.mark, GH_TOKEN=TOKEN, FAKE_TURNS=self.log,
                        FAKE_ARGS=os.path.join(self.folder, 'argv'),
                        FAKE_REPOS=repos, OPENWIZ_LOCAL_SETTLE='2',
                        OPENWIZ_LOCAL_STATE=os.path.join(self.folder, 'state'),
                        PATH=self.bin + os.pathsep + os.environ.get('PATH', ''))
        self.env.pop('CLAUDE_CODE_EFFORT_LEVEL', None)
        self.approve(self.env['OPENWIZ_LOCAL_STATE'])

    def approve(self, state):
        os.makedirs(state, mode=0o700, exist_ok=True)
        modes = {'site': 'acceptEdits', 'blog': 'acceptEdits', 'refuser': 'refuse', 'expired': 'expired',
                 'broken': 'fail', 'quick': 'quick', 'raiser': 'acceptEdits', 'missing': 'acceptEdits'}
        path = os.path.join(state, 'approvals.json')
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f:
            json.dump({'example/' + repo: {'claude': mode, 'codex': mode} for repo, mode in modes.items()}, f)
        return path

    def tearDown(self):
        for root, dirs, _ in os.walk(self.folder):
            for d in dirs:
                os.chmod(os.path.join(root, d), 0o700)
        for pid in self.marked('LOCAL_TEST=' + self.mark) + [child for _, child, *_ in self.logged()]:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        shutil.rmtree(self.folder, ignore_errors=True)

    def marked(self, entry):
        found = []
        for pid in filter(str.isdigit, os.listdir('/proc')):
            try:
                with open('/proc/%s/environ' % pid, 'rb') as f:
                    if entry.encode() in f.read().split(b'\0'):
                        found.append(int(pid))
            except OSError:
                pass
        return found

    def logged(self):
        try:
            with open(self.log) as f:
                return [(int(a), int(b), c, d, e) for a, b, c, d, e in (line.split() for line in f)]
        except FileNotFoundError:
            return []

    def wrapper(self):
        path = os.path.join(self.folder, 'breaks-after-spawn')
        with open(path, 'w') as f:
            f.write('#!%s\n' % sys.executable + BREAKS_AFTER_SPAWN % DRIVER)
        os.chmod(path, 0o700)
        return path

    def driver(self, cmd, request=None, env=None, program=DRIVER):
        p = subprocess.run([program, cmd], input='' if request is None else json.dumps(request),
                           env=env or self.env, capture_output=True, text=True, timeout=60)
        return p.returncode, json.loads(p.stdout)

    def start(self, harness='claude', env=None, program=DRIVER, repository='example/site', effort=None):
        request = {'repository': repository, 'ticket': 7, 'skill': 'build-ticket', 'harness': harness,
                   'model': 'synthetic-1'}
        return self.driver('start', request if effort is None else dict(request, effort=effort), env, program)

    def first_turn(self, **env):
        code, out = self.start(env=dict(self.env, **env))
        self.assertEqual(code, 0, out)
        self.until(lambda: len(self.logged()) == 1)
        return out, self.logged()[0][0], self.logged()[0][1]

    def no_new_turn(self, count):
        time.sleep(0.5)
        self.assertEqual(len(self.logged()), count, 'a turn was started')

    def test_stop_ends_a_worker_with_a_clean_environment(self):
        out, turn, child = self.first_turn(FAKE_CLEAN='1')
        self.until(lambda: not alive(turn))
        self.assertTrue(alive(child))
        self.assertEqual(self.driver('stop', out), (0, dict(out, stopped=True)))
        self.assertFalse(alive(child), 'a worker without the mark still runs after stop')

    def test_stop_ends_the_run_when_it_cannot_save(self):
        open(os.path.join(self.folder, 'hold'), 'w').close()
        out, turn, child = self.first_turn(FAKE_HOLD=os.path.join(self.folder, 'hold'))
        os.mkdir(os.path.join(self.folder, 'state', out['run'] + '.json.new'))
        code, err = self.driver('stop', out)
        self.assertEqual(code, 1, err)
        self.assertNotIn('retry', json.dumps(err))
        self.assertEqual((alive(turn), alive(child), self.marked('OPENWIZ_RUN=' + out['run'])), (False, False, []))
        self.assertEqual(self.driver('wake', out)[0], 1)
        self.no_new_turn(1)

    def test_wake_checks_its_save_before_and_after_spawn(self):
        out, turn, _ = self.first_turn()
        self.until(lambda: not alive(turn))
        blocked = os.path.join(self.folder, 'state', out['run'] + '.json.new')
        os.mkdir(blocked)
        code, err = self.driver('wake', out)
        self.assertEqual(code, 1, err)
        self.no_new_turn(1)
        self.assertIn('nothing was started', err['error'])
        self.assertNotIn('retry', json.dumps(err))
        os.rmdir(blocked)
        before = set(self.marked('OPENWIZ_RUN=' + out['run']))
        code, err = self.driver('wake', out, dict(self.env, BREAK='write'), self.wrapper())
        self.assertEqual(code, 1, err)
        self.assertIn('unknown', err['error'])
        self.assertNotIn('retry', json.dumps(err))
        self.assertLessEqual(set(self.marked('OPENWIZ_RUN=' + out['run'])), before, 'the unsaved turn still runs')

    def test_start_with_nowhere_to_save_starts_nothing(self):
        blocker = os.path.join(self.folder, 'a-file')
        open(blocker, 'w').close()
        code, err = self.start(env=dict(self.env, OPENWIZ_LOCAL_STATE=os.path.join(blocker, 'state')))
        self.assertEqual(code, 1, err)
        self.assertNotIn('retry', json.dumps(err))
        self.no_new_turn(0)

    def test_start_record_is_not_wakeable_before_it_is_confirmed(self):
        for mode in ('write', 'readonly'):
            with self.subTest(mode=mode):
                if mode == 'readonly' and os.geteuid() == 0:
                    self.skipTest('root ignores a read-only folder')
                state = os.path.join(self.folder, 'state-' + mode)
                self.approve(state)
                env = dict(self.env, BREAK=mode, OPENWIZ_LOCAL_STATE=state)
                code, err = self.start(env=env, program=self.wrapper())
                self.assertEqual(code, 1, err)
                self.assertIn('unknown', err['error'])
                self.assertNotIn('retry', json.dumps(err))
                self.until(lambda: not any(alive(t) or alive(c) for t, c, *_ in self.logged()))
                os.chmod(state, 0o700)
                if mode == 'write':
                    os.rmdir(os.path.join(state, re.search(r'run-[0-9a-f]{12}', err['error']).group() + '.json.new'))
                count = len(self.logged())
                code, _ = self.driver('wake', {'run': re.search(r'run-[0-9a-f]{12}', err['error']).group()},
                                      dict(self.env, OPENWIZ_LOCAL_STATE=state))
                self.assertEqual(code, 1)
                self.no_new_turn(count)

    def test_kit_passes_all_five_with_each_harness(self):
        cases = (('claude', 'medium'), ('codex', 'medium'), ('claude', 'ultra'), ('codex', 'minimal'))

        def run_case(pair):
            harness, effort = pair
            case = Local('test_kit_passes_all_five_with_each_harness')
            case.setUp()
            try:
                p = subprocess.run([sys.executable, '-I', os.path.join(KIT, 'kit.py'), '--driver', DRIVER,
                                    '--repo', 'example/site', '--ticket', '7', '--harness', harness,
                                    '--model', 'synthetic-1', '--tracker', case.tracker, '--wait', '15',
                                    '--effort', effort], env=case.env, capture_output=True, text=True, timeout=180)
                return harness, effort, p.returncode, p.stdout.splitlines(), p.stderr
            finally:
                case.tearDown()

        with ThreadPoolExecutor(max_workers=_worker_count(len(cases))) as pool:
            results = list(pool.map(run_case, cases))
        for harness, effort, code, out, err in results:
            with self.subTest(harness=harness, effort=effort):
                said = PASS if effort == 'medium' else [PASS[0], PASS[1].replace(
                    'medium reached a process the run started',
                    'refused %s with the refusal text, a word its README does not list for %s' % (effort, harness))
                ] + PASS[2:]
                self.assertEqual((code, out), (0, said), err)

    def test_kit_passes_all_five_with_each_listed_row_reading_this_readme(self):
        loader = importlib.machinery.SourceFileLoader('harness_rows', os.path.join(HERE, 'test_harnesses.py'))
        runner = importlib.util.module_from_spec(importlib.util.spec_from_loader('harness_rows', loader))
        loader.exec_module(runner)

        class ThisReadme(runner.ThrowawayMachine):
            def stage_effort(self):
                os.symlink(os.path.join(HERE, 'README.md'), os.path.join(os.path.dirname(self.driver_path), 'README.md'))

        def run_row(name):
            folder, row = runner.check_row(runner.ROWS, name)
            names = set(row['env']) | {k for s in row['effort'].values() if isinstance(s, dict) for k in s['env']} \
                if isinstance(row['effort'], dict) else set(row['env'])
            with ThisReadme(runner.ROWS, name, row['program'], runner.check_folder(folder, row),
                            next(iter(row['modes'])), sorted(names)) as machine:
                return name, machine.kit(), runner.passes(name, row)

        with ThreadPoolExecutor(max_workers=_worker_count(len(LISTED_ROWS))) as pool:
            results = list(pool.map(run_row, LISTED_ROWS))
        for name, actual, expected in results:
            with self.subTest(name):
                self.assertEqual(actual, expected)

    def test_several_runs_at_once_stop_only_their_own(self):
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(self.start())) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual([code for code, _ in answers], [0, 0, 0], answers)
        runs = [a['run'] for _, a in answers]
        self.assertEqual(len(set(runs)), 3)
        end = time.monotonic() + 15
        while not all(self.marked('OPENWIZ_RUN=' + r) for r in runs) and time.monotonic() < end:
            time.sleep(0.1)
        self.assertTrue(all(self.marked('OPENWIZ_RUN=' + r) for r in runs))
        self.assertEqual(self.driver('stop', {'run': runs[0]}), (0, {'run': runs[0], 'stopped': True}))
        self.assertEqual(self.marked('OPENWIZ_RUN=' + runs[0]), [])
        self.assertTrue(all(self.marked('OPENWIZ_RUN=' + r) for r in runs[1:]))
        self.assertEqual(self.driver('wake', {'run': runs[1]}), (0, {'run': runs[1], 'woke': True}))
        self.assertEqual(self.driver('wake', {'run': runs[0]})[0], 1)

    def until(self, ready):
        end = time.monotonic() + 15
        while not ready() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(ready())

    def test_wake_while_a_turn_runs_starts_no_second_turn(self):
        hold = os.path.join(self.folder, 'hold')
        open(hold, 'w').close()
        out, turn, _ = self.first_turn(FAKE_HOLD=hold)
        self.assertEqual(self.driver('wake', out), (0, dict(out, woke=True)))
        self.no_new_turn(1)
        os.remove(hold)
        self.until(lambda: not alive(turn))
        self.assertEqual(self.driver('wake', out), (0, dict(out, woke=True)))
        self.until(lambda: [t[2] for t in self.logged()] == ['first', 'woken'])

    def test_each_run_works_in_its_own_clone_of_its_repository(self):
        first, _, _ = self.first_turn()
        second = self.start()[1]
        self.until(lambda: len(self.logged()) == 2)
        folders = [t[3] for t in self.logged()]
        self.assertNotEqual(folders[0], folders[1])
        for folder in folders:
            self.assertNotEqual(os.path.realpath(folder), os.path.realpath(os.getcwd()))
            with open(os.path.join(folder, 'docs', 'agents', 'fleet.md')) as f:
                self.assertIn('`acceptEdits`', f.read())
        self.until(lambda: not any(alive(t[0]) for t in self.logged()))
        self.assertEqual(self.driver('wake', first)[0], 0)
        self.until(lambda: len(self.logged()) == 3)
        self.assertEqual(self.logged()[2][3], folders[0])
        self.assertTrue(second['run'])

    def test_permission_mode_is_the_repositorys_own_or_start_refuses(self):
        for harness in ('claude', 'codex'):
            with self.subTest(harness):
                self.assertEqual(self.start(harness)[0], 0)
                self.until(lambda: len(self.logged()) and self.logged()[-1][4] == 'acceptEdits')
        count = len(self.logged())
        code, err = self.start(repository='example/blog')
        self.assertEqual(code, 1, err)
        self.assertIsNone(kit.invalid(err, kit.load_schema()['error']), err)
        self.assertIn('Harness permission mode', err['next'])
        self.no_new_turn(count)

    def test_permission_mode_needs_this_machines_approval(self):
        approvals = os.path.join(self.env['OPENWIZ_LOCAL_STATE'], 'approvals.json')
        for repo, says in (('raiser', 'does not match'), ('unapproved', 'no permission mode is approved')):
            with self.subTest(repo):
                code, err = self.start(repository='example/' + repo)
                self.assertEqual(code, 1, err)
                self.assertIsNone(kit.invalid(err, kit.load_schema()['error']), err)
                self.assertIn(says, err['error'])
                self.assertIn(approvals, err['next'])
        os.chmod(approvals, 0o666)
        code, err = self.start()
        self.assertEqual(code, 1, err)
        self.assertIn('others can change', err['error'])
        self.no_new_turn(0)
        os.chmod(approvals, 0o600)
        self.assertEqual(self.start()[0], 0)
        self.until(lambda: [t[4] for t in self.logged()] == ['acceptEdits'])

    def test_a_first_turn_that_ends_at_once_fails_start_with_its_reason(self):
        for repo, says in (('refuser', 'refused'), ('expired', 'not signed in'), ('broken', 'exit 3'),
                           ('missing', 'could not clone')):
            with self.subTest(repo):
                code, err = self.start(repository='example/' + repo)
                self.assertEqual(code, 1, err)
                self.assertIsNone(kit.invalid(err, kit.load_schema()['error']), err)
                self.assertIn(says, err['error'])
                self.assertNotIn(OPAQUE, json.dumps(err))
                run = re.search(r'run-[0-9a-f]{12}', err['error']).group()
                log = os.path.join(self.env['OPENWIZ_LOCAL_STATE'], run + '.log')
                self.assertIn(log, err['next'])
                with open(log) as f:
                    self.assertIn(OPAQUE, f.read())
                self.assertEqual(os.stat(log).st_mode & 0o777, 0o600)
                self.assertEqual(self.marked('OPENWIZ_RUN=' + run), [])
                self.assertEqual(self.driver('wake', {'run': run})[0], 1)
        code, out = self.start(repository='example/quick')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.driver('wake', out), (0, dict(out, woke=True)))

    def test_a_quick_clean_first_turn_starts(self):
        talker = os.path.join(self.folder, 'talker')
        os.mkdir(talker)
        with open(os.path.join(talker, 'claude'), 'w') as f:
            f.write('#!%s\nimport os\nprint(os.environ["TALK"])\n' % sys.executable)
        os.chmod(os.path.join(talker, 'claude'), 0o700)
        request = {'repository': 'example/quick', 'ticket': 7, 'skill': 'build-ticket', 'harness': 'claude',
                   'model': 'synthetic-1'}
        talks = dict(self.env, PATH=talker + os.pathsep + self.env['PATH'])
        for case, env in [('relative state', dict(self.env, OPENWIZ_LOCAL_STATE='state'))] + [
                (said, dict(talks, TALK=said)) for said in (
                    'Updated the permission documentation and the login guide.',
                    'Added tests for unauthorized requests.',
                    'Summary: unauthorized requests now get a 401, and a denied upload was refused.',
                    'Checked that the session token is invalid after logout, and that the request was denied.')]:
            with self.subTest(case):
                p = subprocess.run([DRIVER, 'start'], input=json.dumps(request), env=env, cwd=self.folder,
                                   capture_output=True, text=True, timeout=60)
                self.assertEqual(p.returncode, 0, p.stdout)
                self.assertEqual(self.driver('wake', json.loads(p.stdout))[0], 0)
        for said, says in (('Error: 401 Unauthorized', 'not signed in'), ('Unauthorized', 'not signed in'),
                           ('Not logged in \u00b7 Please run /login', 'not signed in'),
                           ('API Error: OAuth token has expired.', 'not signed in'),
                           ('Error: permission to use Write was denied.', 'refused a tool')):
            with self.subTest(said):
                code, err = self.start(env=dict(talks, TALK=said), repository='example/quick')
                self.assertEqual(code, 1, err)
                self.assertIn(says + ' (exit 0)', err['error'])

    def test_a_credential_shaped_start_field_is_refused_before_anything_starts(self):
        calls, logging = os.path.join(self.folder, 'calls'), os.path.join(self.folder, 'logging-bin')
        os.mkdir(logging)
        for name in ('claude', 'codex', 'gh'):
            with open(os.path.join(logging, name), 'w') as f:
                f.write('#!/bin/sh\nprintf \'%%s\\n\' "$*" >> %s\nexec %s "$@"\n' % (calls, os.path.join(self.bin, name)))
            os.chmod(os.path.join(logging, name), 0o700)
        env = dict(self.env, PATH=logging + os.pathsep + self.env['PATH'])
        request = {'repository': 'example/site', 'ticket': 7, 'skill': 'build-ticket', 'harness': 'claude',
                   'model': 'synthetic-1'}
        for field, value in (('model', 'sk-' + 'Synthetic0Marker' * 2), ('model', 'token: synthetic0marker'),
                             ('model', 'AKIA' + 'SYNTHETIC0MARK00'), ('repository', TOKEN + '/site'),
                             ('skill', 'sk-synthetic0marker0value00'), ('harness', 'sk-synthetic0marker0value00')):
            with self.subTest(field=field, value=value):
                code, out = self.driver('start', dict(request, **{field: value}), env)
                self.assertEqual(code, 1, out)
                self.assertIn(field, out['error'])
                self.assertIn('credential', out['error'])
                self.assertNotIn(value, json.dumps(out))
                self.assertFalse(os.path.exists(calls), 'a harness or gh ran')
                state = self.env['OPENWIZ_LOCAL_STATE']
                self.assertEqual(sorted(os.listdir(state)), ['approvals.json'])
        self.assertEqual(self.logged(), [])

    def test_missing_or_unknown_harness_is_an_error_with_next(self):
        python = os.path.join(self.folder, 'python')
        os.mkdir(python)
        os.symlink(sys.executable, os.path.join(python, 'python3'))
        bare = dict(self.env, PATH=python)
        schema = kit.load_schema()['error']
        for harness, env, says in (('claude', bare, 'install claude'), ('codex', bare, 'install codex'),
                                   ('fake-harness', self.env, 'claude, codex')):
            with self.subTest(harness):
                code, out = self.start(harness, env)
                self.assertEqual(code, 1)
                self.assertIsNone(kit.invalid(out, schema), out)
                self.assertIn(says, out['next'])
        self.assertEqual([f for f in os.listdir(self.env['OPENWIZ_LOCAL_STATE']) if f.startswith('run-')], [])


    def harness_handing_off_as_it_exits(self, name):
        folder, pids = os.path.join(self.folder, 'hands-off'), os.path.join(self.folder, 'handed-off')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), 'w') as f:
            f.write(HANDS_OFF_AS_IT_EXITS % (sys.executable, pids))
        os.chmod(os.path.join(folder, name), 0o700)
        return folder, pids

    def handed_off(self, pids):
        written = lambda: os.path.exists(pids) and len(read(pids).split()) == 2
        self.until(written)
        self.assertTrue(written(), 'the turn never handed off')
        with open(pids) as f:
            turn, worker = map(int, f.read().split())
        self.until(lambda: not alive(turn))
        self.assertFalse(alive(turn), 'the turn did not exit')
        time.sleep(1)
        self.assertTrue(alive(worker))
        return worker

    def test_without_proc_as_on_macos_stop_ends_a_worker_handed_off_as_the_turn_exits(self):
        folder, pids = self.harness_handing_off_as_it_exits('claude')
        macos = {'PATH': folder + os.pathsep + NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
        code, out = self.start(env=dict(self.env, **macos))
        self.assertEqual(code, 0, out)
        worker = self.handed_off(pids)
        self.assertEqual(self.driver('stop', out, dict(self.env, **macos)), (0, dict(out, stopped=True)))
        self.assertFalse(alive(worker), 'a worker the turn handed off as it exited still runs after stop')

    def test_without_proc_as_on_macos_stop_says_when_lsof_cannot_check_the_output_file(self):
        for broken in (False, True):
            with self.subTest(lsof_fails=broken):
                self.tearDown()
                self.setUp()
                macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
                out, _, _ = self.first_turn(**macos)
                stop = dict(self.env, **macos)
                if broken:
                    folder = os.path.join(self.folder, 'broken-lsof')
                    os.mkdir(folder)
                    with open(os.path.join(folder, 'lsof'), 'w') as f:
                        f.write('#!/bin/sh\necho "lsof: synthetic failure %s" >&2\nexit 1\n' % OPAQUE)
                    os.chmod(os.path.join(folder, 'lsof'), 0o700)
                    stop['PATH'] = folder + os.pathsep + stop['PATH']
                p = subprocess.run([DRIVER, 'stop'], input=json.dumps(out), env=stop, capture_output=True, text=True,
                                   timeout=60)
                self.assertEqual((p.returncode, json.loads(p.stdout)), (0, dict(out, stopped=True)))
                self.assertEqual('could not check' in p.stderr, broken, p.stderr)
                self.assertNotIn(OPAQUE, p.stderr)

    def test_without_proc_as_on_macos_stop_warns_when_lsof_failed_in_a_supervisor_that_has_exited(self):
        for lingers in (False, True):
            with self.subTest(turn_lingers_after_handing_off=lingers):
                self.tearDown()
                self.setUp()
                folder, pids = self.harness_handing_off_as_it_exits('claude')
                if lingers:
                    with open(os.path.join(folder, 'claude'), 'a') as f:
                        f.write('time.sleep(1)\n')
                broken = os.path.join(self.folder, 'broken-lsof')
                os.mkdir(broken)
                with open(os.path.join(broken, 'lsof'), 'w') as f:
                    f.write('#!/bin/sh\necho "lsof: synthetic failure %s" >&2\nexit 1\n' % OPAQUE)
                os.chmod(os.path.join(broken, 'lsof'), 0o700)
                macos = dict(self.env, PATH=os.pathsep.join((broken, folder, NO_PROC, self.env['PATH'])),
                             NO_PROC_PYTHON=sys.executable)
                code, out = self.start(env=macos)
                self.assertEqual(code, 0, out)
                worker_the_supervisor_may_keep = self.handed_off(pids)
                with open(os.path.join(self.env['OPENWIZ_LOCAL_STATE'], out['run'] + '.json')) as f:
                    supervisor = json.load(f)['turns'][0]['supervisor']
                os.kill(worker_the_supervisor_may_keep, signal.SIGKILL)
                self.until(lambda: not alive(worker_the_supervisor_may_keep))
                self.until(lambda: not alive(supervisor))
                p = subprocess.run([DRIVER, 'stop'], input=json.dumps(out), env=macos, capture_output=True, text=True,
                                   timeout=60)
                self.assertEqual((p.returncode, json.loads(p.stdout)), (0, dict(out, stopped=True)))
                self.assertEqual([l for l in p.stderr.splitlines() if 'could not check' in l], [NO_LSOF], p.stderr)
                self.assertNotIn(OPAQUE, p.stderr)

    def asked_ps_for_environments(self, calls):
        with open(calls) as f:
            asked = f.read().splitlines()
        self.assertTrue(any(' -A ' in ' %s ' % c for c in asked), 'the driver never listed processes through ps')
        return [c for c in asked if '-E' in c.split() or 'e' in c.split()]

    def logging_ps(self, calls):
        folder = os.path.join(self.folder, 'logging-ps')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'ps'), 'w') as f:
            f.write('#!/bin/sh\nprintf \'%%s\\n\' "$*" >> %s\nexec %s "$@"\n' % (calls, os.path.join(NO_PROC, 'ps')))
        os.chmod(os.path.join(folder, 'ps'), 0o700)
        return folder

    def test_without_proc_as_on_macos_the_kit_passes_and_stop_ends_each_grandchild(self):
        macos = {'PATH': NO_PROC + os.pathsep + self.env['PATH'], 'NO_PROC_PYTHON': sys.executable}
        for worker in ({}, {'FAKE_CLEAN': '1', 'FAKE_SAME_GROUP': '1'}):
            with self.subTest(**worker):
                self.tearDown()
                self.setUp()
                calls = os.path.join(self.folder, 'ps-calls')
                macos['PATH'] = self.logging_ps(calls) + os.pathsep + NO_PROC + os.pathsep + self.env['PATH']
                out, turn, child = self.first_turn(**macos, **worker)
                self.until(lambda: not alive(turn))
                self.assertTrue(alive(child))
                self.assertEqual(self.driver('stop', out, dict(self.env, **macos)), (0, dict(out, stopped=True)))
                self.assertFalse(alive(child), 'a grandchild of the harness still runs after stop')
                self.assertEqual(self.asked_ps_for_environments(calls), [], 'the driver asked ps for process environments')

        self.tearDown()
        self.setUp()
        macos['PATH'] = NO_PROC + os.pathsep + self.env['PATH']
        p = subprocess.run([os.path.join(NO_PROC, 'python3'), '-I', os.path.join(KIT, 'kit.py'), '--driver', DRIVER,
                            '--repo', 'example/site', '--ticket', '7', '--harness', 'claude',
                            '--model', 'synthetic-1', '--tracker', self.tracker, '--wait', '15'],
                           env=dict(self.env, **macos), capture_output=True, text=True, timeout=180)
        self.assertEqual((p.returncode, p.stdout.splitlines()), (0, PASS), p.stderr)

    def repository_with(self, name, rows, modes):
        folder = os.path.join(self.env['FAKE_REPOS'], 'example', name, 'docs', 'agents')
        os.makedirs(folder)
        with open(os.path.join(folder, 'fleet.md'), 'w') as f:
            f.write('# Fleet\n\n| Setting | Value |\n| --- | --- |\n%s\n' % '\n'.join(rows))
        path = os.path.join(self.env['OPENWIZ_LOCAL_STATE'], 'approvals.json')
        approvals = json.loads(read(path))
        approvals['example/' + name] = modes
        with open(os.open(path, os.O_WRONLY | os.O_TRUNC), 'w') as f:
            json.dump(approvals, f)
        return 'example/' + name

    def refused(self, harness, repository):
        code, err = self.start(harness, repository=repository)
        self.assertEqual(code, 1, err)
        self.assertIsNone(kit.invalid(err, kit.load_schema()['error']), err)
        return err

    def test_per_harness_rows_start_each_harness_with_its_own_mode(self):
        repository = self.repository_with('pair', ['| Harness permission mode (claude) | `acceptEdits` |',
                                                   '| Harness permission mode (codex) | `workspace-write` |'],
                                          {'claude': 'acceptEdits', 'codex': 'workspace-write'})
        for harness, mode in (('claude', 'acceptEdits'), ('codex', 'workspace-write')):
            with self.subTest(harness):
                code, out = self.start(harness, repository=repository)
                self.assertEqual(code, 0, out)
                self.until(lambda: len(self.logged()) and self.logged()[-1][4] == mode)
        self.assertEqual([t[4] for t in self.logged()], ['acceptEdits', 'workspace-write'])

    def test_a_missing_or_mismatched_per_harness_row_refuses_naming_the_harness(self):
        half = self.repository_with('half', ['| Harness permission mode (claude) | `acceptEdits` |'],
                                    {'claude': 'acceptEdits', 'codex': 'workspace-write'})
        wider = self.repository_with('wider', ['| Harness permission mode (claude) | `acceptEdits` |',
                                               '| Harness permission mode (codex) | `danger-full-access` |'],
                                     {'claude': 'acceptEdits', 'codex': 'workspace-write'})
        twice = self.repository_with('twice', ['| Harness permission mode (codex) | `workspace-write` |',
                                               '| Harness permission mode (codex) | `workspace-write` |'],
                                     {'codex': 'workspace-write'})
        for repository, says in ((half, 'no harness permission mode for codex'),
                                 (twice, 'no harness permission mode for codex'),
                                 (wider, 'Harness permission mode (codex) row')):
            with self.subTest(repository):
                err = self.refused('codex', repository)
                self.assertIn(says, err['error'])
                self.assertIn('codex', err['next'])
        self.assertIn('`| Harness permission mode (codex) | `<mode>` |`', self.refused('codex', half)['next'])
        self.assertIn('does not match the mode approved on this machine for codex', self.refused('codex', wider)['error'])
        self.no_new_turn(0)

    def test_a_single_row_and_a_per_harness_row_for_the_same_harness_refuse(self):
        both = self.repository_with('both', ['| Harness permission mode | `acceptEdits` |',
                                             '| Harness permission mode (claude) | `acceptEdits` |'],
                                    {'claude': 'acceptEdits'})
        err = self.refused('claude', both)
        self.assertIn('both the single Harness permission mode row and a Harness permission mode (claude) row',
                      err['error'])
        self.assertIn('keep one of them', err['next'])
        self.no_new_turn(0)

    def test_a_single_row_file_refuses_with_todays_exact_words(self):
        approvals = os.path.join(self.env['OPENWIZ_LOCAL_STATE'], 'approvals.json')
        self.assertEqual(self.refused('codex', 'example/blog'), {
            'error': 'example/blog has no single harness permission mode saved in docs/agents/fleet.md; nothing was '
                     'started',
            'next': 'choose the mode codex may run in and save it there as the row `| Harness permission mode | '
                    '`<mode>` |`, then start again'})
        self.assertEqual(self.refused('claude', 'example/raiser'), {
            'error': 'the Harness permission mode row in example/raiser does not match the mode approved on this '
                     'machine; nothing was started',
            'next': 'save the one mode you approve in both its docs/agents/fleet.md and %s, then start again'
                    % approvals})
        self.no_new_turn(0)

    def test_padded_row_labels_count_as_the_same_row(self):
        padded = self.repository_with('padded', ['| Harness permission mode | `acceptEdits` |',
                                                 '| Harness permission mode (claude)  | `acceptEdits` |'],
                                      {'claude': 'acceptEdits'})
        spaced = self.repository_with('spaced', ['|  Harness  permission mode  | `acceptEdits` |',
                                                 '| Harness permission mode (claude) | `acceptEdits` |'],
                                      {'claude': 'acceptEdits'})
        twice = self.repository_with('twice-padded', ['| Harness permission mode (codex) | `workspace-write` |',
                                                      '| Harness permission mode (codex)  | `workspace-write` |'],
                                     {'codex': 'workspace-write'})
        for harness, repository, says in (('claude', padded, 'saves both'), ('claude', spaced, 'saves both'),
                                          ('codex', twice, 'no harness permission mode for codex')):
            with self.subTest(repository):
                self.assertIn(says, self.refused(harness, repository)['error'])
        self.no_new_turn(0)
        aligned = self.repository_with('aligned', ['|  Harness permission mode (claude)   | `acceptEdits`     |',
                                                   '| Harness  permission mode (codex)    | `workspace-write` |'],
                                       {'claude': 'acceptEdits', 'codex': 'workspace-write'})
        for harness, mode in (('claude', 'acceptEdits'), ('codex', 'workspace-write')):
            with self.subTest(harness):
                self.assertEqual(self.start(harness, repository=aligned)[0], 0)
                self.until(lambda: len(self.logged()) and self.logged()[-1][4] == mode)
        self.assertEqual([t[4] for t in self.logged()], ['acceptEdits', 'workspace-write'])
    def argv_seen(self):
        try:
            with open(self.env['FAKE_ARGS']) as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []

    def test_version_lists_effort(self):
        code, out = self.driver('version')
        self.assertEqual(code, 0, out)
        self.assertIn('effort', out['can'])
        self.assertIsNone(kit.invalid(out, kit.load_schema()['commands']['version']['output']), out)

    def test_each_built_in_gets_the_effort_flag_at_start_and_at_wake(self):
        expected = {'claude': lambda argv: argv[-2:] == ['--effort', 'medium'],
                    'codex': lambda argv: argv[:3] == ['exec', '-c', 'model_reasoning_effort=medium']}
        for harness, flagged in expected.items():
            with self.subTest(harness):
                self.tearDown()
                self.setUp()
                env = dict(self.env, CLAUDE_CODE_EFFORT_LEVEL='low')
                code, out = self.start(harness, env, effort='medium')
                self.assertEqual(code, 0, out)
                self.until(lambda: len(self.logged()) == 1 and not alive(self.logged()[0][0]))
                self.assertEqual(self.driver('wake', out, env), (0, dict(out, woke=True)))
                self.until(lambda: len(self.argv_seen()) == 2)
                seen = self.argv_seen()
                self.assertEqual([r['woken'] for r in seen], [False, True])
                for record in seen:
                    self.assertTrue(flagged(record['argv']), record['argv'])
                    self.assertEqual(record['effort'], 'medium')
                if harness == 'claude':
                    self.assertEqual([r['CLAUDE_CODE_EFFORT_LEVEL'] for r in seen], ['medium', 'medium'],
                                     'an exported CLAUDE_CODE_EFFORT_LEVEL outranks --effort, so it must match')

    def test_a_start_without_effort_adds_no_effort_flag_or_setting(self):
        for harness in ('claude', 'codex'):
            with self.subTest(harness):
                self.assertEqual(self.start(harness, repository='example/quick')[0], 0)
        seen = self.argv_seen()
        self.assertEqual(len(seen), 2)
        for record in seen:
            self.assertIsNone(record['effort'], record['argv'])
            self.assertIsNone(record['CLAUDE_CODE_EFFORT_LEVEL'])

    def documented(self, help_file, listed):
        with open(os.path.join(HERE, 'fixtures', 'help', help_file)) as f:
            found = re.search(listed, f.read())
        self.assertIsNotNone(found, '%s does not hold the CLI\'s own effort lines' % help_file)
        return re.split(r',\s*(?:or\s+)?', found.group(1))

    def test_every_level_each_cli_documents_reaches_it(self):
        claude = self.documented('claude.txt', r'--effort <level> .*\n +\((.*?)\)')
        codex = self.documented('codex-exec.txt', r'model_reasoning_effort: .*?such as (.*?)\. ')
        self.assertEqual((claude, codex), (['low', 'medium', 'high', 'xhigh', 'max'],
                                           ['low', 'medium', 'high', 'xhigh', 'max', 'ultra']))
        passed = [('claude', level) for level in claude] + [('codex', l) for l in codex]
        for harness, level in passed:
            with self.subTest(harness=harness, level=level):
                code, out = self.start(harness, repository='example/quick', effort=level)
                self.assertEqual(code, 0, out)
                self.assertEqual((self.argv_seen()[-1]['cli'], self.argv_seen()[-1]['effort']), (harness, level))
        self.assertEqual(len(self.argv_seen()), len(passed))

    def test_an_effort_the_driver_cant_set_is_refused_before_anything_runs(self):
        calls, logging = os.path.join(self.folder, 'calls'), os.path.join(self.folder, 'logging-bin')
        os.mkdir(logging)
        for name in ('claude', 'codex', 'gh'):
            with open(os.path.join(logging, name), 'w') as f:
                f.write('#!/bin/sh\nprintf \'%%s\\n\' "$*" >> %s\nexec %s "$@"\n' % (calls, os.path.join(self.bin, name)))
            os.chmod(os.path.join(logging, name), 0o700)
        env = dict(self.env, PATH=logging + os.pathsep + self.env['PATH'])
        schema = kit.load_schema()['error']
        for harness, effort in (('claude', 'ultracode'), ('claude', 'minimal'), ('claude', 'ultra'),
                                ('codex', 'minimal'), ('codex', 'none'), ('codex', 'ultracode'),
                                ('fake-harness', 'medium'), ('no-such-cli', 'high')):
            with self.subTest(harness=harness, effort=effort):
                code, out = self.start(harness, env, effort=effort)
                self.assertEqual(code, 1, out)
                self.assertIsNone(kit.invalid(out, schema), out)
                self.assertEqual(out['next'], "this host can't set effort: remove the effort for this harness in "
                                              "your Models table or Roster to run it at the host's default")
                self.assertIn(harness, out['error'])
                self.assertIn(effort, out['error'])
                self.assertFalse(os.path.exists(calls), 'a harness or gh ran')
                self.assertEqual(sorted(os.listdir(self.env['OPENWIZ_LOCAL_STATE'])), ['approvals.json'])
        self.assertEqual((self.logged(), self.argv_seen()), ([], []))

    def test_readme_has_the_effort_line_and_table_under_its_login_line(self):
        lines = read(os.path.join(HERE, 'README.md')).splitlines()
        login = lines.index('Login: stays on your machine')
        self.assertTrue(lines[login + 1].startswith('Effort: passed as '), lines[login + 1])
        line, rows = kit.Kit.effort_readme(types.SimpleNamespace(args=types.SimpleNamespace(driver=DRIVER)))
        self.assertEqual(line, lines[login + 1])
        self.assertIn('`CLAUDE_CODE_EFFORT_LEVEL`', rows['claude'])
        for harness, levels, flag in (('claude', ['low', 'medium', 'high', 'xhigh', 'max'], '--effort'),
                                      ('codex', ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'], '-c')):
            self.assertEqual(kit.listed(rows[harness]), levels, rows[harness])
            for level in levels:
                value = level if harness == 'claude' else 'model_reasoning_effort=' + level
                self.assertEqual(kit.setting(rows[harness], level), ('argv', flag, value))
        for name in LISTED_ROWS:
            with self.subTest(name):
                effort = json.loads(read(os.path.join(HERE, 'harnesses', name, 'row.json')))['effort']
                if isinstance(effort, str):
                    self.assertTrue(rows[name].startswith("can't"), rows[name])
                    continue
                self.assertEqual(kit.listed(rows[name]), list(effort), rows[name])
                for level, args in effort.items():
                    self.assertEqual(list(kit.setting(rows[name], level)[1:]), args)
        self.assertIn('harness-row.md', ' '.join(rows.values()))


    def probed(self, harness='claude', env=None, program=DRIVER):
        probe = os.path.join(self.folder, 'probe-%s.json' % secrets.token_hex(4))
        env = dict(env or self.env, FAKE_PROBE=probe)
        code, out = self.start(harness, env, program)
        self.assertEqual(code, 0, out)
        self.until(lambda: os.path.exists(probe) and os.path.getsize(probe))
        self.assertEqual(self.driver('stop', out, env)[0], 0)
        with open(probe) as f:
            return json.load(f)

    def cgroup(self, proc, files):
        folder = tempfile.mkdtemp(dir=self.folder)
        with open(os.path.join(folder, 'proc'), 'w') as f:
            f.write(proc)
        for path, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(folder, 'sys', path)), exist_ok=True)
            with open(os.path.join(folder, 'sys', path), 'w') as f:
                f.write(text)
        program = os.path.join(self.folder, 'fake-cgroup')
        with open(program, 'w') as f:
            f.write('#!/usr/bin/env python3\n' + FAKE_CGROUP % DRIVER)
        os.chmod(program, 0o700)
        return dict(self.env, FAKE_CGROUP=folder), program

    def oom_score_adj(self, level):
        try:
            with open('/proc/self/oom_score_adj', 'w') as f:
                f.write(level)
        except OSError:
            return False
        return True

    def test_on_linux_a_turns_shells_go_first_under_memory_pressure_and_the_harness_keeps_its_default(self):
        default = read('/proc/self/oom_score_adj').strip()
        if int(default) >= 500:
            self.addCleanup(self.oom_score_adj, default)
            if self.oom_score_adj('0'):
                default = '0'
        if int(default) >= 500 and not os.environ.get('CI'):
            self.skipTest('this host starts processes at oom_score_adj 500 or more and the test cannot go lower')
        self.assertLess(int(default), 500, 'this host starts processes at 500 or more and the test cannot go lower')
        owner = os.path.join(self.folder, 'owner-bash-env')
        with open(owner, 'w') as f:
            f.write('export FAKE_OWNER_MARK=owner-kept\n')
        for harness in ('claude', 'codex'):
            with self.subTest(harness):
                probe = self.probed(harness, dict(self.env, BASH_ENV=owner))
                self.assertEqual(probe['harness'], default, "the harness's own oom_score_adj changed")
                self.assertEqual(probe['bash'], '500', "a turn's shell does not go first")
                self.assertEqual(probe['owner'], 'owner-kept', "the owner's BASH_ENV was lost")
                self.assertEqual(probe['claude'], '500' if harness == 'claude' else None)
                helper = probe['BASH_ENV']
                self.assertTrue(helper.startswith(self.env['OPENWIZ_LOCAL_STATE'] + os.sep), helper)
                self.assertEqual(os.stat(helper).st_mode & 0o777, 0o600)

    def test_a_cpu_quota_sizes_the_turns_workers_and_an_owner_set_value_wins(self):
        for name, proc, files in (
                ('v2', '0::/agents/run\n', {'agents/run/cpu.max': '200000 100000\n'}),
                ('v2 parent', '0::/agents/run\n', {'agents/cpu.max': '150000 100000\n',
                                                     'agents/run/cpu.max': 'max 100000\n'}),
                ('v1', '4:cpu,cpuacct:/agents\n1:name=systemd:/agents\n',
                 {'cpu,cpuacct/agents/cpu.cfs_quota_us': '200000\n', 'cpu,cpuacct/agents/cpu.cfs_period_us': '100000\n'})):
            with self.subTest(name):
                env, program = self.cgroup(proc, files)
                self.assertEqual({k: self.probed(env=env, program=program)[k] for k in CPU}, dict.fromkeys(CPU, '2'))
        env, program = self.cgroup('0::/agents\n', {'agents/cpu.max': '200000 100000\n'})
        probe = self.probed(env=dict(env, OMP_NUM_THREADS='7'), program=program)
        self.assertEqual({k: probe[k] for k in CPU}, {'OMP_NUM_THREADS': '7', 'PYTHON_CPU_COUNT': '2',
                                                       'CARGO_BUILD_JOBS': '2'})

    def test_automatic_resume_protects_the_harness_from_its_shells(self):
        if sys.platform != 'linux':
            self.skipTest('Linux process environment')
        env, _, _ = self.limit_env([
            {'exit': 1, 'post_note': True, 'line': 'Claude AI usage limit reached. Try again in 5 minutes'},
            {'exit': 0},
        ])
        probe = os.path.join(self.folder, 'resume-probe.json')
        env['FAKE_PROBE'] = probe
        program = self.timed_driver()
        code, run = self.start('claude', env=env, program=program)
        self.assertEqual(code, 0, run)
        self.until(lambda: len(self.logged()) == 2)
        self.assertEqual(self.logged()[-1][2], 'woken')
        result = json.loads(read(probe))
        default = read('/proc/self/oom_score_adj').strip()
        shell_score = str(max(500, int(default)))
        self.assertEqual(result['harness'], default)
        self.assertEqual(result['BASH_ENV'], os.path.join(env['OPENWIZ_LOCAL_STATE'], run['run'] + '.bash-env'))
        self.assertEqual(result['bash'], shell_score)
        self.assertEqual(result['claude'], shell_score)
        self.assertEqual(self.driver('stop', run, env, program)[0], 0)

    def test_with_no_cpu_quota_or_without_proc_as_on_macos_the_turn_environment_is_unchanged(self):
        for name, proc, files in (('max', '0::/agents\n', {'agents/cpu.max': 'max 100000\n'}),
                                  ('none', '0::/agents\n', {}),
                                  ('v1 unlimited', '4:cpu,cpuacct:/a\n', {'cpu,cpuacct/a/cpu.cfs_quota_us': '-1\n',
                                                                         'cpu,cpuacct/a/cpu.cfs_period_us': '100000\n'})):
            with self.subTest(name):
                env, program = self.cgroup(proc, files)
                probe = self.probed(env=env, program=program)
                self.assertEqual({k: probe[k] for k in CPU}, dict.fromkeys(CPU))
        env, program = self.cgroup('0::/agents\n', {'agents/cpu.max': '200000 100000\n'})
        macos = dict(env, PATH=NO_PROC + os.pathsep + self.env['PATH'], NO_PROC_PYTHON=sys.executable)
        probe = self.probed(env=macos, program=program)
        self.assertEqual({k: probe[k] for k in CPU + ('BASH_ENV', 'CLAUDE_ENV_FILE')}, dict.fromkeys(CPU + ('BASH_ENV', 'CLAUDE_ENV_FILE')))
        with open('/proc/self/oom_score_adj') as f:
            self.assertEqual(probe['bash'], f.read().strip())

    def timed_driver(self):
        path = os.path.join(self.folder, 'timed-driver')
        with open(path, 'w') as f:
            f.write('#!%s\n' % sys.executable + TIMED_DRIVER % DRIVER)
        os.chmod(path, 0o700)
        return path

    def limit_env(self, steps, now=1795460000, hold_wait=None, jitter='5'):
        queue = os.path.join(self.folder, 'limit-queue.json')
        waits = os.path.join(self.folder, 'waits')
        models = os.path.join(self.folder, 'models')
        with open(queue, 'w') as f:
            json.dump(steps, f)
        env = dict(self.env, FAKE_LIMIT_QUEUE=queue, FAKE_NOW=str(now), FAKE_WAITS=waits,
                   FAKE_MODELS=models, FAKE_JITTER=jitter)
        if hold_wait:
            env['FAKE_HOLD_WAIT'] = hold_wait
        return env, waits, models

    def test_usage_limit_waits_and_resumes_once_on_same_model(self):
        reset_iso = '2026-11-23T18:55:20Z'
        env, waits, models = self.limit_env([
            {'exit': 1, 'post_note': True,
             'line': 'Claude AI usage limit reached. Resets at %s (%s)' % (reset_iso, OPAQUE)},
            {'exit': 0},
        ])
        lock_probe = os.path.join(self.folder, 'resume-lock')
        env['FAKE_RESUME_LOCK'] = lock_probe
        prog = self.timed_driver()
        code, out = self.start('claude', env=env, program=prog)
        self.assertEqual(code, 0, out)
        self.until(lambda: len(self.logged()) == 2)
        self.assertEqual(json.loads(read(lock_probe)), [True, True])
        self.until(lambda: 'woke and read the ticket again' in read(self.tracker))
        comments = json.loads(read(self.tracker))['comments']
        self.assertEqual(len(comments), 1, 'status note was duplicated instead of edited')
        self.assertIn('model: synthetic-1', comments[0]['body'])
        self.assertEqual(read(models).splitlines(), ['claude synthetic-1 first', 'claude synthetic-1 woken'])
        self.assertEqual(read(waits).splitlines(), ['140.0'])
        self.assertEqual(self.driver('stop', out, env, prog), (0, dict(out, stopped=True)))

        self.tearDown()
        self.setUp()
        env, waits, models = self.limit_env([
            {'exit': 1, 'post_note': True, 'line': 'Claude AI usage limit reached. Resets at %s' % reset_iso},
            {'exit': 1, 'line': 'Claude AI usage limit reached. Resets at %s' % reset_iso},
            {'exit': 0},
        ])
        prog = self.timed_driver()
        code, out = self.start('codex', env=env, program=prog)
        self.assertEqual(code, 0, out)
        self.until(lambda: len(self.logged()) == 2)
        with open(os.path.join(env['OPENWIZ_LOCAL_STATE'], out['run'] + '.json')) as f:
            sup = json.load(f)['turns'][0]['supervisor']
        self.until(lambda: not alive(sup))
        self.assertEqual(len(self.logged()), 2)
        self.assertEqual(read(models).splitlines(), ['codex synthetic-1 first', 'codex synthetic-1 woken'])
        self.assertEqual(read(waits).splitlines(), ['140.0'])

    def test_wake_during_limit_wait_refuses_with_reset_time_and_stop_ends_wait(self):
        reset_iso = '2026-11-23T18:55:20Z'
        hold = os.path.join(self.folder, 'hold-wait')
        open(hold, 'w').close()
        env, waits, _ = self.limit_env([
            {'exit': 1, 'post_note': True,
             'line': 'You have hit your usage limit. Try again at %s (%s)' % (reset_iso, OPAQUE)},
            {'exit': 0},
        ], hold_wait=hold)
        prog = self.timed_driver()
        code, out = self.start('codex', env=env, program=prog)
        self.assertEqual(code, 0, out)
        self.until(lambda: os.path.exists(waits) and len(read(waits).splitlines()) == 1)
        wcode, err = self.driver('wake', out, env, prog)
        self.assertEqual(wcode, 1, err)
        self.assertIsNone(kit.invalid(err, kit.load_schema()['error']), err)
        self.assertIn('usage limit', err['error'])
        self.assertIn(reset_iso, err['error'])
        self.assertIn('resumes on its own', err['next'])
        self.assertNotIn(OPAQUE, json.dumps(err))
        self.assertEqual(len(self.logged()), 1)
        state_path = os.path.join(env['OPENWIZ_LOCAL_STATE'], out['run'] + '.json')
        state = json.loads(read(state_path))
        with open(state_path, 'w') as f:
            json.dump(dict(state, row={'session': {'pattern': '^session: (.+)$'}}, session=None), f)
        self.assertEqual(self.driver('wake', out, env, prog), (wcode, err))
        self.assertEqual(self.driver('stop', out, env, prog), (0, dict(out, stopped=True)))
        self.no_new_turn(1)

    def test_overload_without_reset_time_backs_off_60_120_then_stops(self):
        env, waits, models = self.limit_env([
            {'exit': 1, 'post_note': True, 'line': 'time: 2026-11-23T18:52:00Z\nAPI Error: 529 Overloaded (overloaded_error)'},
            {'exit': 1, 'line': 'API Error: 529 Overloaded (overloaded_error)'},
            {'exit': 1, 'line': 'API Error: 529 Overloaded (overloaded_error)'},
            {'exit': 0},
        ])
        prog = self.timed_driver()
        code, out = self.start('claude', env=env, program=prog)
        self.assertEqual(code, 0, out)
        self.until(lambda: len(self.logged()) == 3)
        with open(os.path.join(env['OPENWIZ_LOCAL_STATE'], out['run'] + '.json')) as f:
            sup = json.load(f)['turns'][0]['supervisor']
        self.until(lambda: not alive(sup))
        self.assertEqual(read(waits).splitlines(), ['60.0', '120.0'])
        self.assertEqual(read(models).splitlines(), [
            'claude synthetic-1 first', 'claude synthetic-1 woken', 'claude synthetic-1 woken'])

    def test_limit_beyond_six_hours_does_not_wait_and_first_turn_reports_limit(self):
        far_iso = '2026-12-02T17:00:00Z'
        env, waits, _ = self.limit_env([
            {'exit': 1, 'post_note': True,
             'line': 'Claude AI usage limit reached. Resets Dec 2, 5pm UTC'},
            {'exit': 0},
        ])
        prog = self.timed_driver()
        code, out = self.start('claude', env=env, program=prog)
        self.assertEqual(code, 0, out)
        with open(os.path.join(env['OPENWIZ_LOCAL_STATE'], out['run'] + '.json')) as f:
            sup = json.load(f)['turns'][0]['supervisor']
        self.until(lambda: not alive(sup))
        self.assertFalse(os.path.exists(waits), 'supervisor waited for a reset more than 6 hours away')
        self.assertEqual(len(self.logged()), 1)
        wcode, err = self.driver('wake', out, env, prog)
        self.assertEqual(wcode, 1, err)
        self.assertIsNone(kit.invalid(err, kit.load_schema()['error']), err)
        self.assertIn(far_iso, err['error'])
        self.assertIn(far_iso, err['next'])
        self.assertNotIn(OPAQUE, json.dumps(err))

        start_env, _, _ = self.limit_env([
            {'exit': 1, 'immediate': True, 'line': 'Usage limit reached. Resets at 2026-12-02T17:00:00Z'},
        ])
        code, err = self.start('claude', env=start_env, program=prog)
        self.assertEqual(code, 1, err)
        self.assertIn('2026-12-02T17:00:00Z', err['error'])
        self.assertEqual(err['next'], 'reset is more than 6 hours away; start again after 2026-12-02T17:00:00Z')

        near_iso = '2026-11-23T18:55:20Z'
        env2, _, _ = self.limit_env([
            {'exit': 1, 'immediate': True,
             'line': 'Claude AI usage limit reached. Resets at %s (%s)' % (near_iso, OPAQUE)},
        ])
        code, err = self.start('claude', env=env2, program=prog)
        self.assertEqual(code, 1, err)
        self.assertIsNone(kit.invalid(err, kit.load_schema()['error']), err)
        self.assertIn('usage limit', err['error'])
        self.assertIn(near_iso, err['error'])
        self.assertNotIn(OPAQUE, json.dumps(err))

        code, err = self.start('claude', repository='example/broken')
        self.assertEqual(code, 1, err)
        self.assertIn('the harness failed (exit 3)', err['error'])

    def test_row_limit_pattern_and_reset_time_formats(self):
        import importlib.machinery, importlib.util
        spec = importlib.util.spec_from_loader('local', importlib.machinery.SourceFileLoader('local', DRIVER))
        drv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(drv)
        now = 1795460000.0
        self.assertTrue(hasattr(drv, 'detect_limit'), 'driver has no detect_limit')
        for text, expected_kind, expected_reset in (
            ('Claude AI usage limit reached|1795460120', 'limit', 1795460120.0),
            ('Rate limit exceeded. Try again in 2 minutes.', 'limit', now + 120.0),
            ('Rate limit exceeded. Try again in 2m30s.', 'limit', now + 150.0),
            ('You hit your usage limit; resets at 6:55pm UTC', 'limit', 1795460100.0),
            ('API Error: 529 Overloaded', 'overload', None),
            ('API Error: 529 Overloaded\n{"time":"2026-12-02T17:00:00Z"}', 'overload', None),
            ('2026-11-23T18:53:19Z ERROR: 529 overloaded_error', 'overload', None),
            ('{"time":"2026-12-02T17:00:00Z","msg":"API Error: 529 Overloaded"}', 'overload', None),
            ('{"ts":"2026-11-23T18:53:19Z","level":"error","msg":"HTTP 429 Too Many Requests"}', 'limit', None),
            ('2026-11-23T18:53:19Z WARN: Rate limit exceeded. Retry after 2026-11-23T19:00:00Z', 'limit', now + 400.0),
            ('Usage limit reached. Wait until 2026-11-23T19:00:00Z', 'limit', now + 400.0),
            ('Rate limit exceeded. Try again after 2 minutes.', 'limit', now + 120.0),
            ("You've hit your limit · resets Dec 2 at 5pm UTC", 'limit', 1796230800.0),
            ('API Error: 529 Overloaded\nRetry at 2026-11-23T19:00:00Z', 'overload', now + 400.0),
            ('API Error: 529 Overloaded. Retry at 2026-11-23T20:00:00+0100', 'overload', now + 400.0),
            ('Usage limit reached. Resets Dec 2, 5pm UTC', 'limit', 1796230800.0),
            ('Usage limit reached. Resets at 7pm (America/New_York)', 'limit', 1795478400.0),
            ('Usage limit reached. Resets at 7pm (Unknown/Zone)', 'limit', None),
            ('A test for the rate limit failed', None, None),
            ('Usage limit documentation is missing', None, None),
            ('Ordinary syntax error on line 4', None, None),
        ):
            with self.subTest(text=text):
                info = drv.detect_limit(text.splitlines(), now=now)
                if expected_kind is None:
                    self.assertIsNone(info)
                else:
                    self.assertIsNotNone(info)
                    self.assertEqual(info['kind'], expected_kind)
                    self.assertEqual(info['reset_at'], expected_reset)
        row = {'harness': 'custom', 'program': 'custom', 'start': ['run', '{prompt}', '{model}', '{mode}'],
               'wake': ['run', '{prompt}', '{mode}', '{session}'], 'session': {'pattern': 's=(.*)'},
               'modes': {'auto': []}, 'env': {}, 'effort': 'none: fixture', 'login': 'fixture', 'daemon': 'none',
               'limit': r'quota\s+exhausted'}
        self.assertEqual(drv.check_row(dict(row), 'custom')['limit'], r'quota\s+exhausted')
        info = drv.detect_limit(['quota exhausted; try again in 5 minutes'], row=row, now=now)
        self.assertEqual((info['kind'], info['reset_at']), ('limit', now + 300.0))
        with self.assertRaises(drv.Broken):
            drv.check_row(dict(row, limit='.*'), 'custom')
    def capped(self, cap, name=None):
        env = dict(self.env, OPENWIZ_LOCAL_MAX=cap, OPENWIZ_LOCAL_SETTLE='0.3')
        if name:
            env['FAKE_HOLD'] = os.path.join(self.folder, name)
            open(env['FAKE_HOLD'], 'w').close()
        return env

    def full(self, running, cap):
        return 1, {'error': 'local is full: %d of %d agents are running' % (running, cap), 'next': FULL}

    def records(self):
        state, kept = self.env['OPENWIZ_LOCAL_STATE'], {}
        for name in sorted(os.listdir(state)):
            if name.endswith(('.json', '.new')):
                with open(os.path.join(state, name), 'rb') as f:
                    kept[name] = f.read()
        return kept

    def clones(self):
        work = os.path.join(self.env['OPENWIZ_LOCAL_STATE'], 'work')
        return sorted(os.listdir(work)) if os.path.isdir(work) else []

    def test_at_the_cap_a_start_answers_full_and_a_free_place_takes_the_next(self):
        uncapped = self.capped('2', 'hold-a')
        del uncapped['OPENWIZ_LOCAL_MAX']
        code, a = self.start(env=uncapped)
        self.assertEqual(code, 0, a)
        self.assertNotIn('driver.lock', os.listdir(self.env['OPENWIZ_LOCAL_STATE']))
        code, b = self.start(env=self.capped('2', 'hold-b'))
        self.assertEqual(code, 0, b)
        self.until(lambda: len(self.logged()) == 2)
        before, clones = self.records(), self.clones()
        self.assertEqual(self.start(env=self.capped('2')), self.full(2, 2))
        self.no_new_turn(2)
        self.assertEqual((self.records(), self.clones()), (before, clones))
        self.assertEqual(sorted(before), sorted(['approvals.json', a['run'] + '.json', b['run'] + '.json']))
        os.remove(os.path.join(self.folder, 'hold-a'))
        self.until(lambda: not alive(self.logged()[0][0]))
        code, c = self.start(env=self.capped('2', 'hold-c'))
        self.assertEqual(code, 0, c)
        self.until(lambda: len(self.logged()) == 3)
        self.assertEqual(self.driver('wake', a, self.capped('2', 'hold-a')), (0, dict(a, woke=True)))
        self.until(lambda: [t[2] for t in self.logged()] == ['first', 'first', 'first', 'woken'])
        self.assertEqual(self.start(env=self.capped('2')), self.full(3, 2))
        for run, running in ((b, 2), (c, 1)):
            self.assertEqual(self.driver('stop', run, self.capped('2')), (0, dict(run, stopped=True)))
            if running == 2:
                self.assertEqual(self.start(env=self.capped('2')), self.full(2, 2))
        self.no_new_turn(4)
        code, d = self.start(env=self.capped('2', 'hold-d'))
        self.assertEqual(code, 0, d)
        self.assertEqual(self.start(env=self.capped('2')), self.full(2, 2))
        self.assertEqual(len(self.clones()), 4)

    def slow(self):
        path = os.path.join(self.folder, 'slow-first-save')
        with open(path, 'w') as f:
            f.write('#!%s\n' % sys.executable + SLOW_FIRST_SAVE % DRIVER)
        os.chmod(path, 0o700)
        return path

    def test_two_starts_at_once_with_one_place_left_take_it_once(self):
        code, first = self.start(env=self.capped('2', 'hold'))
        self.assertEqual(code, 0, first)
        answers, env, slow = [], dict(self.capped('2', 'hold'), SLOW_SAVE='1.5'), self.slow()
        threads = [threading.Thread(target=lambda: answers.append(self.start(env=env, program=slow))) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(code for code, _ in answers), [0, 1], answers)
        self.assertIn(self.full(2, 2), answers)
        self.until(lambda: len(self.logged()) == 2)
        self.no_new_turn(2)
        self.assertEqual(len(self.clones()), 2)

    def starting(self, program, env):
        p = subprocess.Popen([program, 'start'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, env=env)
        p.stdin.write(json.dumps({'repository': 'example/site', 'ticket': 7, 'skill': 'build-ticket',
                                  'harness': 'claude', 'model': 'synthetic-1'}))
        p.stdin.close()
        return p

    def lock_held(self):
        lock = os.path.join(self.env['OPENWIZ_LOCAL_STATE'], 'driver.lock')
        if not os.path.exists(lock):
            return False
        fd = os.open(lock, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True
        finally:
            os.close(fd)

    def test_the_drivers_lock_is_free_again_while_a_start_watches_its_first_turn(self):
        p = self.starting(DRIVER, dict(self.capped('1', 'hold'), OPENWIZ_LOCAL_SETTLE='6'))
        self.until(lambda: len(self.logged()) == 1)
        self.assertEqual((p.poll(), self.lock_held()), (None, False))
        self.assertEqual(self.start(env=self.capped('1')), self.full(1, 1))
        self.assertEqual(p.wait(), 0)

    def test_a_start_killed_while_it_holds_the_drivers_lock_frees_the_place_and_saves_nothing(self):
        p = self.starting(self.slow(), dict(self.capped('1'), SLOW_SAVE='60'))
        self.until(self.lock_held)
        p.kill()
        p.wait()
        self.assertEqual(sorted(self.records()), ['approvals.json'])
        code, run = self.start(env=self.capped('1', 'hold'))
        self.assertEqual(code, 0, run)
        self.assertEqual(self.start(env=self.capped('1')), self.full(1, 1))
        self.assertEqual(len(self.logged()), 1)

    def test_a_bad_cap_refuses_a_start_before_anything_is_saved_and_never_a_wake_or_stop(self):
        state = self.env['OPENWIZ_LOCAL_STATE']
        for cap in ('0', '1001', '-1', '2.0', '02', '+2', ' 2', '2\n', 'two', '', '٢'):
            with self.subTest(cap=cap):
                self.assertEqual(self.start(env=self.capped(cap)), (1, BAD_CAP))
                self.assertEqual(os.listdir(state), ['approvals.json'])
        self.no_new_turn(0)
        self.assertIn('refused a tool', self.start(env=self.capped('1'), repository='example/refuser')[1]['error'])
        for cap in ('1', '1000'):
            code, run = self.start(env=self.capped(cap, 'hold'))
            self.assertEqual(code, 0, run)
        self.assertEqual(self.start(env=self.capped('1')), self.full(2, 1))
        self.assertEqual(self.driver('wake', run, self.capped('two')), (0, dict(run, woke=True)))
        self.assertEqual(self.driver('stop', run, self.capped('two')), (0, dict(run, stopped=True)))
        self.assertEqual(self.driver('version', env=self.capped('two'))[0], 0)

    def test_a_run_record_the_count_cannot_read_refuses_the_start_and_a_retry_keeps_every_record(self):
        state = self.env['OPENWIZ_LOCAL_STATE']
        code, kept = self.start(env=self.capped('2', 'hold'))
        self.assertEqual(code, 0, kept)
        for name in ('run-0123456789ab.json.new', 'run-0123456789ab.json.bak', 'notes.json', 'run-short.json'):
            with open(os.path.join(state, name), 'w') as f:
                f.write('{"turns": [')
        code, second = self.start(env=self.capped('3', 'hold'))
        self.assertEqual(code, 0, second)
        self.assertEqual(self.start(env=self.capped('2')), self.full(2, 2))
        for case, body in (('cut short', '{"request": {}, "turns": ['), ('not a record', '[]'), ('no turns', '{"stopped": false}'),
                           ('stopped is no yes or no', '{"stopped": "no", "turns": []}'),
                           ('a turn of another shape', '{"stopped": false, "turns": [{"pid": "1"}]}')):
            with self.subTest(case):
                with open(os.path.join(state, 'run-0123456789ab.json'), 'w') as f:
                    f.write(body)
                before, clones = self.records(), self.clones()
                code, err = self.start(env=self.capped('3'))
                self.assertEqual((code, err['error']), (1, 'the driver cannot count the agents running here: it cannot tell '
                                                     'from run-0123456789ab.json in its state folder whether that run '
                                                     'is running; nothing was started'))
                self.assertNotEqual(err['next'], FULL)
                self.assertEqual((self.records(), self.clones()), (before, clones))
        self.no_new_turn(2)
        with open(os.path.join(state, 'run-0123456789ab.json'), 'w') as f:
            json.dump({'stopped': False, 'turns': []}, f)
        before = self.records()
        code, third = self.start(env=self.capped('3', 'hold'))
        self.assertEqual(code, 0, third)
        after = self.records()
        self.assertEqual({name: after[name] for name in before}, before)
        self.assertEqual(sorted(set(after) - set(before)), [third['run'] + '.json'])
        self.assertEqual(self.start(env=self.capped('3')), self.full(3, 3))
        self.assertEqual(self.driver('wake', kept, self.capped('3')), (0, dict(kept, woke=True)))

    def test_readme_has_the_cap_line_under_its_effort_table_and_says_what_counts_as_running(self):
        lines = read(os.path.join(HERE, 'README.md')).splitlines()
        end = [i for i, line in enumerate(lines) if line.startswith('Effort: ')][0] + 2
        self.assertTrue(lines[end].startswith('| Harness | Effort '), lines[end])
        while lines[end].startswith('|'):
            end += 1
        self.assertEqual(lines[end:end + 3], ['', 'Cap: `OPENWIZ_LOCAL_MAX` agents running at once (unset: no cap)', ''])
        self.assertEqual(len([line for line in lines if line.startswith('- **Cap:** ')]), 1)


PROMPT_TEXT = re.compile(r'Build the ticket|You were woken')
PRESENCE_TEXT = re.compile(r'orchestrated by|run card|run-card|presence|append-system-prompt|system-prompt', re.I)
PROMPT_BUILDERS = {
    'boat': '0fb295872ef6235c718ee2cc993a84aeb0effaf6b78ab14fdd71bde8ffe7cb75',
    'capy': 'b7a7ce2718fcb63ec668bc29d990e04933e62fb25930052f35555f66fbde3ef2',
    'cloudroom': '860e2d2759781ec1f3022be53d46443c8fb2f5ab1d6c339357b7cce2850fdc03',
    'codespaces': '80fed928f78826590731adaa23e6c5e7e392e243daecda78d13f26047aff533e',
    'conductor': '0625d0c16a26e15c78fa43bb1111c8ae1ffd743673d675b63dc24af17681185a',
    'cursor': 'f7e375615e48595ebaf33bbbc2c3d382f8b7e269b31ea5ffd70366a3d7e20008',
    'devin': '2ce2417bde5c35b744026cacaf321d4fae82bf45ea5cc46b332e8b712f46bbd9',
    'factory': '15dd277af2a742167e68aceae2cd7a1bc6d5711ab0279fde6771ef879917200b',
    'hermes': '3e8a12aaa358cbfea8ead6a724c1865d53c783b6886cb1c762893dfd66a4d126',
    'local': '3c8646bd38f083d28145e120c594fb42b8645d6265f336ed4e5468d8dcdd4129',
    'ona': '79946e85ce8bb212ed8f5ca8144b18de22e0044803c7d28eb14a43db8c28613c',
    'openclaw': 'fc53964c57b5fbaac45146471211b6b872a1977d06e71336c24fed4946efc730',
    'openhands': '2770af164580407f740ec52df43e0164514a43097991defe30b5ef04dd0ea513',
    'pane': '2701bfdeb81aadbcf39d2ee1210b1cea49c803e64dc2348345deacee2c7fd179',
    'sprites': '273f6b82a8ee100b50184066142cecade278ecc8bd5624f5363b906ef24bca86',
    'ssh': '60b3e099b1576af77a1dc5c701cfb30cd662c66295c8f6eb39f6c69c8a5de617',
    'tembo': '622f3bcd5c554a19831462d554e575c449565ff7612679e5b13b87599417316b',
    'template': '42d1e99d86d911a8df15a2cb9ec3785f7dff8f8916c18cd62374dfb23690c863',
    'warp-oz': '2ce2417bde5c35b744026cacaf321d4fae82bf45ea5cc46b332e8b712f46bbd9',
}


def prompt_builders(text):
    import ast
    found = {}

    def walk(node, inside):
        for child in ast.iter_child_nodes(node):
            here = child if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else inside
            if isinstance(child, ast.Constant) and isinstance(child.value, str) and PROMPT_TEXT.search(child.value):
                found[inside.name if inside else '<module>'] = (ast.get_source_segment(text, inside) if inside
                                                                else child.value)
            walk(child, here)
    walk(ast.parse(text), None)
    return found


def prompt_pin(text):
    import hashlib
    return hashlib.sha256('\n'.join('%s\n%s' % pair for pair in sorted(prompt_builders(text).items()))
                          .encode('utf-8')).hexdigest()


class PromptPin(unittest.TestCase):
    REPIN = ('a prompt changed: check that no presence, branding or reporting text entered it '
             '(contracts/presence.v1.md, rule P1), then move this pin in the same pull request')

    def local(self):
        spec = importlib.util.spec_from_loader('local', importlib.machinery.SourceFileLoader('local', DRIVER))
        drv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(drv)
        return drv

    def test_the_local_driver_s_two_prompt_strings_are_pinned_byte_for_byte(self):
        req = {'repository': 'synthetic-owner/synthetic-repo', 'ticket': 7, 'skill': 'build-ticket',
               'harness': 'claude', 'model': 'synthetic-model'}
        drv = self.local()
        self.assertEqual(drv.prompt(req, False), 'Build the ticket: synthetic-owner/synthetic-repo#7, with the '
                         'build-ticket skill. Keep one status note there.', self.REPIN)
        self.assertEqual(drv.prompt(req, True), 'You were woken: take up synthetic-owner/synthetic-repo#7 again, '
                         'with the build-ticket skill. Edit your own status note there; post no second one.',
                         self.REPIN)
        for extra in ({'effort': 'high'}, {'OPENWIZ_RUN_CARD': 'on'}, {'presence': 'OpenWiz 0.1.3'}):
            self.assertEqual(drv.prompt(dict(req, **extra), False), drv.prompt(req, False))
            self.assertEqual(drv.prompt(dict(req, **extra), True), drv.prompt(req, True))

    def test_every_shipped_driver_s_prompt_builder_is_pinned_and_carries_no_presence_text(self):
        adapters = os.path.join(HERE, '..')
        seen = {}
        for name in sorted(os.listdir(adapters)):
            path = os.path.join(adapters, name, 'driver')
            if os.path.isfile(path):
                text = read(path)
                if PROMPT_TEXT.search(text):
                    seen[name] = prompt_pin(text)
                    for where, source in prompt_builders(text).items():
                        self.assertIsNone(PRESENCE_TEXT.search(source), '%s: %s' % (name, where))
        self.assertEqual(seen, PROMPT_BUILDERS, self.REPIN)

    def test_a_one_byte_change_to_a_prompt_fails_the_pin(self):
        text = read(DRIVER)
        self.assertEqual(prompt_pin(text), PROMPT_BUILDERS['local'])
        for old, new in (('Keep one status note there.', 'Keep one status note there. '),
                         ('Build the ticket: %s', 'OpenWiz run: build the ticket: %s'),
                         ('post no second one.', 'post no second one,')):
            self.assertEqual(text.count(old), 1, old)
            self.assertNotEqual(prompt_pin(text.replace(old, new)), PROMPT_BUILDERS['local'], old)


if __name__ == '__main__':
    unittest.main(verbosity=2)
