#!/usr/bin/env python3
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
JOURNEY = HERE / 'journey.py'
FIXTURES = HERE / 'fixtures'
BENCH_DOC = HERE.parent.parent / 'docs' / 'bench.md'
REPO = 'example/openwiz-bench-20261128t100000z'
MARK = 'synthetic-private-marker'


def load_journey():
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(HERE))
    try:
        import journey
    finally:
        sys.path.remove(str(HERE))
    return journey


def edit_rules(run_dir, change):
    calls = json.loads((run_dir / 'calls.json').read_text())
    calls['rules'] = change(calls['rules'])
    (run_dir / 'calls.json').write_text(json.dumps(calls))


def rule(rules, *argv):
    return next(r for r in rules if r['argv'][:len(argv)] == list(argv))


class Journey(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.bench = self.tmp / 'bench.md'

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_fixture(self, name, *extra, change=None):
        run_dir = self.tmp / name
        shutil.copytree(FIXTURES / name, run_dir)
        if change:
            edit_rules(run_dir, change)
        if (run_dir / 'bench.md').exists():
            shutil.copy(run_dir / 'bench.md', self.bench)
        r = subprocess.run([sys.executable, '-I', str(JOURNEY), '--dry-run', str(run_dir),
                            '--owner', 'example', '--agent', 'fake-agent --print',
                            '--wizsite', '/wizsite', '--bench-file', str(self.bench), *extra],
                           capture_output=True, text=True, timeout=60)
        ran = [json.loads(line) for line in (run_dir / 'ran.jsonl').read_text().splitlines()] \
            if (run_dir / 'ran.jsonl').exists() else []
        return r, ran, run_dir

    def rows(self):
        return [line for line in self.bench.read_text().splitlines() if line.startswith('| Real-user |')]

    def test_one_command_prints_the_time_and_the_checker_result_and_lands_the_row(self):
        r, ran, run_dir = self.run_fixture('merged')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, (run_dir / 'expected.txt').read_text())
        self.assertEqual(self.rows(), ['| Real-user | none | 23:30 | 5/5 pages agree | 2026-11-28 |'])
        self.assertTrue(self.bench.read_text().startswith('# Bench\n'))
        self.assertNotIn('dummy-token', r.stdout + r.stderr)

    def test_the_journey_runs_in_order_and_ends_by_deleting_the_repository(self):
        _, ran, _ = self.run_fixture('merged')
        argv = [c['argv'] for c in ran]
        self.assertEqual([a[:3] for a in argv[:2]], [['gh', 'repo', 'create'], ['gh', 'repo', 'clone']])
        self.assertEqual(argv[0][3:], [REPO, '--public', '--add-readme'])
        self.assertEqual(argv[2][:2], ['fake-agent', '--print'])
        self.assertIn('Install OpenWiz from github.com/openwizdev/OpenWiz', argv[2][-1])
        self.assertIn(REPO, argv[2][-1])
        self.assertIn(['node', '/wizsite/scripts/live-check.mjs', '--repo', REPO, '--prod', '--json'], argv)
        self.assertEqual(argv[-1], ['gh', 'repo', 'delete', REPO, '--yes'])
        checker = next(c for c in ran if c['argv'][0] == 'node')
        self.assertEqual(checker['env'], ['GH_TOKEN'])

    def test_a_refused_delete_archives_and_a_failed_page_fails_the_run(self):
        r, ran, run_dir = self.run_fixture('archived')
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout, (run_dir / 'expected.txt').read_text())
        self.assertEqual([c['argv'][:3] for c in ran[-2:]],
                         [['gh', 'repo', 'delete'], ['gh', 'repo', 'archive']])

    def test_the_row_replaces_only_its_own_line_and_carries_now_into_before(self):
        self.run_fixture('archived')
        text = self.bench.read_text()
        self.assertEqual(self.rows(), ['| Real-user | 23:30 | 85:05 | 4/5 pages agree | 2026-11-28 |'])
        self.assertIn('| Bench | Before | Now | Pages | Run |', text)
        self.bench.write_text(text + '| Other | 1 | 2 | - | 2026-11-01 |\n')
        self.run_fixture('merged', '--timeout', '3600')
        self.assertEqual(self.rows(), ['| Real-user | 85:05 | 23:30 | 5/5 pages agree | 2026-11-28 |'])
        self.assertIn('| Other | 1 | 2 | - | 2026-11-01 |', self.bench.read_text())

    def test_no_merge_within_the_timeout_still_checks_and_removes_the_repository(self):
        r, ran, run_dir = self.run_fixture('unmerged', '--timeout', '1800', '--poll', '600')
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout, (run_dir / 'expected.txt').read_text())
        self.assertEqual(ran[-1]['argv'], ['gh', 'repo', 'delete', REPO, '--yes'])

    def test_a_failure_mid_journey_still_removes_the_repository(self):
        run_dir = self.tmp / 'broken'
        shutil.copytree(FIXTURES / 'merged', self.tmp / 'broken')
        calls = json.loads((run_dir / 'calls.json').read_text())
        calls['rules'] = [r for r in calls['rules'] if r['argv'][0] != 'node']
        (run_dir / 'calls.json').write_text(json.dumps(calls))
        r = subprocess.run([sys.executable, '-I', str(JOURNEY), '--dry-run', str(run_dir),
                            '--owner', 'example', '--agent', 'fake-agent', '--wizsite', '/wizsite',
                            '--bench-file', str(self.bench)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertIn('no fixture answer for: node', r.stderr)
        self.assertIn('Repository removed: deleted', r.stdout)
        self.assertFalse(self.bench.exists())

    def test_a_failed_create_touches_nothing_else(self):
        run_dir = self.tmp / 'nocreate'
        shutil.copytree(FIXTURES / 'merged', run_dir)
        calls = json.loads((run_dir / 'calls.json').read_text())
        calls['rules'][0].update(code=1, stdout='', stderr='name already exists\n')
        (run_dir / 'calls.json').write_text(json.dumps(calls))
        r = subprocess.run([sys.executable, '-I', str(JOURNEY), '--dry-run', str(run_dir),
                            '--owner', 'example', '--agent', 'fake-agent', '--wizsite', '/wizsite',
                            '--bench-file', str(self.bench)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr, 'journey: could not create the repository, exit 1\n')
        ran = (run_dir / 'ran.jsonl').read_text().splitlines()
        self.assertEqual(len(ran), 1)
        self.assertFalse(self.bench.exists())

    def test_an_unparsable_agent_command_creates_nothing(self):
        r, ran, _ = self.run_fixture_with_agent('merged', "claude -p '")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn('journey: --agent is not a command', r.stderr)
        self.assertEqual(ran, [])
        self.assertFalse(self.bench.exists())

    def run_fixture_with_agent(self, name, agent):
        run_dir = self.tmp / name
        shutil.copytree(FIXTURES / name, run_dir)
        r = subprocess.run([sys.executable, '-I', str(JOURNEY), '--dry-run', str(run_dir),
                            '--owner', 'example', '--agent', agent, '--wizsite', '/wizsite',
                            '--bench-file', str(self.bench)], capture_output=True, text=True, timeout=60)
        ran = (run_dir / 'ran.jsonl').read_text().splitlines() if (run_dir / 'ran.jsonl').exists() else []
        return r, ran, run_dir


class FixedTextNeverChildOutput(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.bench = self.tmp / 'bench.md'

    def tearDown(self):
        shutil.rmtree(self.tmp)

    run_fixture = Journey.run_fixture

    def assert_no_marker(self, r):
        self.assertNotIn(MARK, r.stdout + r.stderr)
        self.assertNotIn(MARK, self.bench.read_text() if self.bench.is_file() else '')

    def test_a_failed_agent_prints_its_exit_code_not_its_stderr(self):
        def change(rules):
            rule(rules, 'fake-agent').update(code=3, stderr=f'{MARK}/.token\n')
            return rules
        r, _, _ = self.run_fixture('merged', change=change)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('Time to first merged PR: none (the agent exited 3)\n', r.stdout)
        self.assert_no_marker(r)

    def test_page_details_and_unknown_page_names_are_not_echoed(self):
        def change(rules):
            node = rule(rules, 'node')
            result = json.loads(node['stdout'])
            result['pages'][0]['detail'] = f'{MARK} detail'
            result['pages'].append({'page': f'{MARK} page', 'pass': True, 'detail': 'agrees'})
            node['stdout'] = json.dumps(result)
            return rules
        r, _, _ = self.run_fixture('merged', change=change)
        self.assertIn('  PASS You\n', r.stdout)
        self.assertIn('  PASS another page\n', r.stdout)
        self.assert_no_marker(r)

    def test_github_stderr_is_not_echoed_on_a_refused_delete_or_archive(self):
        def change(rules):
            rule(rules, 'gh', 'repo', 'delete')['stderr'] = f'{MARK} delete\n'
            rule(rules, 'gh', 'repo', 'archive').update(code=1, stderr=f'{MARK} archive\n')
            return rules
        r, _, _ = self.run_fixture('archived', change=change)
        self.assertIn('Repository removed: NO, still public (delete exited 1; archive exited 1)\n', r.stdout)
        self.assert_no_marker(r)

    def test_a_failed_create_or_user_read_is_fixed_text(self):
        for argv in (('gh', 'repo', 'create'), ('gh', 'api', 'user')):
            with self.subTest(argv=argv):
                run_dir = self.tmp / ('-'.join(argv))
                shutil.copytree(FIXTURES / 'merged', run_dir)
                edit_rules(run_dir, lambda rules: [{'argv': list(argv), 'code': 4, 'stderr': MARK},
                                                    {'argv': ['gh', 'api', 'user'], 'stdout': 'example\n'}] + rules)
                r = subprocess.run([sys.executable, '-I', str(JOURNEY), '--dry-run', str(run_dir),
                                    '--agent', 'fake-agent', '--wizsite', '/wizsite',
                                    '--bench-file', str(self.bench)], capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 1)
                self.assertIn('exit 4', r.stderr)
                self.assert_no_marker(r)


class OneDeadlineForOnboardingAndMergeReads(unittest.TestCase):
    setUp = FixedTextNeverChildOutput.setUp
    tearDown = FixedTextNeverChildOutput.tearDown
    run_fixture = Journey.run_fixture
    rows = Journey.rows

    def test_an_onboarding_longer_than_the_timeout_is_no_merge(self):
        def change(rules):
            rule(rules, 'fake-agent')['advance'] = 1500
            return [r for r in rules if not r.get('once')]
        r, ran, _ = self.run_fixture('merged', '--timeout', '60', change=change)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('Time to first merged PR: none (the agent did not finish within 1:00)\n', r.stdout)
        self.assertEqual(self.rows(), ['| Real-user | none | no merge | 5/5 pages agree | 2026-11-28 |'])
        self.assertNotIn(['gh', 'pr', 'list'], [c['argv'][:3] for c in ran])
        self.assertEqual(ran[-1]['argv'], ['gh', 'repo', 'delete', REPO, '--yes'])

    def test_a_merge_after_the_deadline_does_not_count(self):
        r, _, _ = self.run_fixture('merged', '--timeout', '1300',
                                   change=lambda rules: [r for r in rules if not r.get('once')])
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('Time to first merged PR: none (no fleet pull request merged within 21:40)\n', r.stdout)
        self.assertEqual(self.rows(), ['| Real-user | none | no merge | 5/5 pages agree | 2026-11-28 |'])


class AFailedReadIsARecordedOutcome(unittest.TestCase):
    setUp = FixedTextNeverChildOutput.setUp
    tearDown = FixedTextNeverChildOutput.tearDown
    run_fixture = Journey.run_fixture
    rows = Journey.rows

    def seed(self):
        shutil.copy(FIXTURES / 'archived' / 'bench.md', self.bench)

    def test_a_failed_merge_read_records_unknown_and_still_checks(self):
        self.seed()
        def change(rules):
            for r in rules:
                if r['argv'][:3] == ['gh', 'pr', 'list']:
                    r.update(code=1, stdout='', stderr=MARK)
            return rules
        r, ran, _ = self.run_fixture('merged', change=change)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('Time to first merged PR: unknown (could not list pull requests, exit 1)\n', r.stdout)
        self.assertIn('node', [c['argv'][0] for c in ran])
        self.assertEqual(ran[-1]['argv'], ['gh', 'repo', 'delete', REPO, '--yes'])
        self.assertEqual(self.rows(), ['| Real-user | 23:30 | unknown | 5/5 pages agree | 2026-11-28 |'])

    def test_a_failed_clone_records_no_merge_and_still_checks(self):
        self.seed()
        def change(rules):
            rule(rules, 'gh', 'repo', 'clone').update(code=1, stderr=MARK)
            return rules
        r, ran, _ = self.run_fixture('merged', change=change)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('Time to first merged PR: none (could not clone the repository, exit 1)\n', r.stdout)
        self.assertNotIn('fake-agent', [c['argv'][0] for c in ran])
        self.assertIn('node', [c['argv'][0] for c in ran])
        self.assertEqual(self.rows(), ['| Real-user | 23:30 | no merge | 5/5 pages agree | 2026-11-28 |'])

    def test_a_failed_token_read_records_no_checker_result(self):
        def change(rules):
            rule(rules, 'gh', 'auth', 'token').update(code=1, stdout='', stderr=MARK)
            return rules
        r, ran, _ = self.run_fixture('merged', change=change)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('Checker: FAIL, no result (no GitHub token for the checker, exit 1)\n', r.stdout)
        self.assertNotIn('node', [c['argv'][0] for c in ran])
        self.assertEqual(self.rows(), ['| Real-user | none | 23:30 | no checker result | 2026-11-28 |'])


class ADryRunNeverWritesTheLiveBench(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        (self.tmp / 'bench' / 'real-user').mkdir(parents=True)
        shutil.copy(JOURNEY, self.tmp / 'bench' / 'real-user' / 'journey.py')
        (self.tmp / 'docs').mkdir()
        self.live = self.tmp / 'docs' / 'bench.md'
        shutil.copy(FIXTURES / 'archived' / 'bench.md', self.live)
        self.run_dir = self.tmp / 'replay'
        shutil.copytree(FIXTURES / 'merged', self.run_dir)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def replay(self, *extra):
        return subprocess.run([sys.executable, '-I', str(self.tmp / 'bench' / 'real-user' / 'journey.py'),
                               '--dry-run', str(self.run_dir), '--owner', 'example', '--agent', 'fake-agent',
                               '--wizsite', '/wizsite', *extra], capture_output=True, text=True, timeout=60)

    def test_a_dry_run_needs_its_own_bench_file(self):
        before = self.live.read_text()
        for extra in ((), ('--bench-file', str(self.live)),
                      ('--bench-file', str(self.tmp / 'docs' / '..' / 'docs' / 'bench.md'))):
            with self.subTest(extra=extra):
                r = self.replay(*extra)
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertIn('journey: a dry run needs its own --bench-file', r.stderr)
                self.assertEqual(self.live.read_text(), before)
                self.assertFalse((self.run_dir / 'ran.jsonl').exists())

    def test_a_dry_run_writes_the_scratch_file_it_is_given(self):
        scratch = self.tmp / 'scratch.md'
        r = self.replay('--bench-file', str(scratch))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('| Real-user | none | 23:30 |', scratch.read_text())
        self.assertEqual(self.live.read_text(), (FIXTURES / 'archived' / 'bench.md').read_text())


class AFailedWriteKeepsTheOldFile(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.bench = self.tmp / 'bench.md'
        shutil.copy(FIXTURES / 'archived' / 'bench.md', self.bench)
        self.journey = load_journey()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_a_failed_replace_keeps_the_old_file_and_a_retry_writes_it(self):
        before = self.bench.read_text()
        real = os.replace
        def broken(src, dst):
            raise OSError(28, 'No space left on device')
        self.journey.os.replace = broken
        try:
            with self.assertRaises(OSError):
                self.journey.write_row(self.bench, '20:00', '5/5 pages agree', '2026-11-29')
        finally:
            self.journey.os.replace = real
        self.assertEqual(self.bench.read_text(), before)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ['bench.md'])
        self.journey.write_row(self.bench, '20:00', '5/5 pages agree', '2026-11-29')
        self.assertEqual([l for l in self.bench.read_text().splitlines() if l.startswith('| Real-user |')],
                         ['| Real-user | 23:30 | 20:00 | 5/5 pages agree | 2026-11-29 |'])

    def test_an_unreadable_bench_file_fails_the_run_and_still_removes_the_repository(self):
        run_dir = self.tmp / 'run'
        shutil.copytree(FIXTURES / 'merged', run_dir)
        blocked = self.tmp / 'blocked'
        blocked.mkdir()
        r = subprocess.run([sys.executable, '-I', str(JOURNEY), '--dry-run', str(run_dir), '--owner', 'example',
                            '--agent', 'fake-agent', '--wizsite', '/wizsite', '--bench-file', str(blocked)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('Repository removed: deleted\n', r.stdout)
        self.assertEqual(r.stderr, 'journey: could not write the row to the bench file\n')
        self.assertTrue(blocked.is_dir())


FAKE_GH = '''#!/bin/sh
echo "$*" >> "$FAKE_GH_LOG"
case "$1 $2" in
  "repo clone") mkdir -p "$4" ;;
  "pr list") echo '[]' ;;
  "auth token") echo dummy-token ;;
esac
exit 0
'''


class Live(unittest.TestCase):
    def test_a_missing_program_is_a_failed_step_not_a_crash(self):
        journey = load_journey()
        code, out, err = journey.LiveRunner().run([f'/{MARK}/openwiz-bench-no-such-program-x9'])
        self.assertEqual((code, out), (127, ''))
        self.assertNotIn(MARK, err)

    def test_a_stalled_agent_is_stopped_at_the_deadline_and_the_repository_removed(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / 'bin').mkdir()
        (tmp / 'bin' / 'gh').write_text(FAKE_GH)
        (tmp / 'bin' / 'gh').chmod(0o755)
        log = tmp / 'gh.log'
        env = dict(os.environ, PATH=f'{tmp / "bin"}{os.pathsep}{os.environ["PATH"]}',
                   FAKE_GH_LOG=str(log))
        env.pop('GH_TOKEN', None)
        try:
            r = subprocess.run([sys.executable, '-I', str(JOURNEY), '--owner', 'example',
                                '--agent', "sh -c 'sleep 120 & sleep 120'", '--wizsite', str(tmp / 'nowizsite'),
                                '--bench-file', str(tmp / 'bench.md'), '--timeout', '1', '--poll', '1'],
                               env=env, capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            self.fail('the bench was still running 30 seconds after a 1-second deadline')
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('Time to first merged PR: none (the agent did not finish within 0:01)\n', r.stdout)
        self.assertIn('Repository removed: deleted\n', r.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(calls[-1].split()[:2], ['repo', 'delete'])
        self.assertIn('| Real-user | none | no merge |', (tmp / 'bench.md').read_text())

class Doc(unittest.TestCase):
    def test_docs_bench_has_exactly_one_real_user_row(self):
        lines = BENCH_DOC.read_text().splitlines()
        self.assertIn('| Bench | Before | Now | Pages | Run |', lines)
        self.assertEqual(len([line for line in lines if line.startswith('| Real-user |')]), 1)


if __name__ == '__main__':
    unittest.main()
