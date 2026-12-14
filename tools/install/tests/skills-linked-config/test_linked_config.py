#!/usr/bin/env python3
import concurrent.futures
import fcntl
import importlib.util
import io
import itertools
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
INSTALL = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('test_install', INSTALL / 'test_install.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
sys.path.insert(0, str(INSTALL / 'tests' / 'installer'))
from test_installer import Download, Path_, Preflight, Repair, entry
from test_root_safety import Remove, RootSafety
per_agent = importlib.util.spec_from_file_location('test_skills', INSTALL / 'tests/skills-per-agent/test_skills.py')
skills = importlib.util.module_from_spec(per_agent)
per_agent.loader.exec_module(skills)


class LinkedConfig(base.HarnessSkills):
    def linked_config(self, opencode):
        dotfiles = self.base / 'dotfiles'
        (dotfiles / ('opencode' if opencode else 'other')).mkdir(parents=True)
        os.symlink(dotfiles, self.home / '.config')
        (self.home / '.claude').mkdir()
        return dotfiles

    def test_an_absent_harness_under_a_linked_config_blocks_nothing(self):
        dotfiles = self.linked_config(opencode=False)
        code, result = self.skills()
        self.assertEqual((code, result.get('outcome')), (0, 'installed'), result)
        rows = {r['id']: r for r in result['harnesses']}
        self.assertEqual(rows['opencode']['state'], 'absent')
        self.assertEqual(rows['claude-code']['state'], 'installed')
        self.assertEqual(base.skill_files(self.home / '.claude/skills'),
                         base.skill_files(self.root / 'current/runtime/skills'))
        self.assertEqual(base.snapshot(dotfiles), {'other': 'dir'})

    @unittest.skipIf(os.getuid() == 0, 'root ignores search permission')
    def test_a_linked_config_without_search_permission_is_refused_on_its_own_row(self):
        dotfiles = self.linked_config(opencode=True)
        dotfiles.chmod(0o600)
        self.addCleanup(dotfiles.chmod, 0o700)
        code, result = self.skills()
        self.assertEqual((code, result.get('schema'), result.get('outcome')),
                         (0, 'openwiz.skills-install.v1', 'partial'), result)
        self.assertEqual(base.skill_files(self.home / '.claude/skills'),
                         base.skill_files(self.root / 'current/runtime/skills'))
        rows = {r['id']: r for r in result['harnesses']}
        self.assertEqual({h: r['state'] for h, r in rows.items()},
                         {'claude-code': 'installed', 'codex': 'absent', 'cursor': 'absent',
                          'opencode': 'refused', 'grok': 'absent'})
        self.assertIn(str(self.home / '.config'), rows['opencode']['next'])
        self.assertIn('chmod u+rx', rows['opencode']['next'])
        self.assertIn('run this again', rows['opencode']['next'])
        dotfiles.chmod(0o700)
        self.assertEqual(base.snapshot(dotfiles), {'opencode': 'dir'})

    def test_a_config_file_in_place_of_the_folder_means_opencode_is_absent(self):
        (self.home / '.config').write_bytes(b'Synthetic dotfile.\n')
        (self.home / '.claude').mkdir()
        code, result = self.skills()
        self.assertEqual((code, result.get('outcome')), (0, 'installed'), result)
        self.assertEqual({r['id']: r['state'] for r in result['harnesses']}['opencode'], 'absent')
        self.assertEqual((self.home / '.config').read_bytes(), b'Synthetic dotfile.\n')

    def test_a_present_harness_behind_a_linked_config_is_refused_on_its_own_row(self):
        dotfiles = self.linked_config(opencode=True)
        before = base.snapshot(dotfiles)
        code, result = self.skills()
        self.assertEqual((code, result.get('outcome')), (0, 'partial'), result)
        self.assertEqual(base.snapshot(dotfiles), before)
        self.assertEqual(base.skill_files(self.home / '.claude/skills'),
                         base.skill_files(self.root / 'current/runtime/skills'))
        rows = {r['id']: r for r in result['harnesses']}
        self.assertEqual({h: r['state'] for h, r in rows.items()},
                         {'claude-code': 'installed', 'codex': 'absent', 'cursor': 'absent',
                          'opencode': 'refused', 'grok': 'absent'})
        self.assertIn(str(self.home / '.config'), rows['opencode']['next'])
        self.assertIn('link', rows['opencode']['next'])
        self.assertIn('run this again', rows['opencode']['next'])

    @unittest.skipIf(os.getuid() == 0, 'root ignores write permission')
    def test_a_read_only_backup_still_counts_the_promoted_skill_and_the_rest_install(self):
        (self.home / '.claude').mkdir()
        self.assertEqual(self.skills()[0], 0)
        folder, old = self.home / '.claude/skills', self.home / '.claude/skills/.openwiz-old-grill'
        for name in ('launch-fleet', 'setup'):
            base.shutil.rmtree(folder / name)
        (folder / 'grill').chmod(0o500)
        self.addCleanup(lambda: old.exists() and old.chmod(0o700))
        code, result = self.skills()
        self.assertEqual((code, result.get('outcome')), (0, 'installed'), result)
        row = {r['id']: r for r in result['harnesses']}['claude-code']
        self.assertEqual(row['state'], 'installed', row)
        self.assertEqual(base.skill_files(folder, skip=('.openwiz-old-grill',)),
                         base.skill_files(self.root / 'current/runtime/skills'))
        self.assertIn(str(old), row['next'])
        self.assertIn('run this again', row['next'])
        code, result = self.skills()
        row = {r['id']: r for r in result['harnesses']}['claude-code']
        self.assertEqual((code, row['state']), (0, 'partial'), result)
        self.assertIn(str(old), row['next'])

    @unittest.skipIf(os.getuid() == 0, 'root ignores write permission')
    def test_a_read_only_canonical_backup_is_cleanup_advice_and_the_install_is_whole(self):
        (self.home / '.claude').mkdir()
        self.assertEqual(self.skills()[0], 0)
        canonical, old = self.root / 'skills', self.root / 'skills/.openwiz-old-grill'
        (canonical / 'grill').chmod(0o500)
        self.addCleanup(lambda: old.exists() and old.chmod(0o700))
        code, result = self.skills()
        self.assertEqual((code, result.get('outcome')), (0, 'installed'), result)
        self.assertEqual({r['id']: r['state'] for r in result['harnesses']}['claude-code'], 'installed')
        self.assertEqual(base.skill_files(canonical, skip=('.openwiz-old-grill',)),
                         base.skill_files(self.root / 'current/runtime/skills'))
        self.assertNotIn('canonical_refused', result)
        self.assertIn(str(old), result.get('canonical_cleanup', ''))
        self.assertIn('run this again', result['canonical_cleanup'])


class LockedRemove(Remove):
    def test_remove_on_a_root_without_its_lock_holds_one_against_a_new_install(self):
        self.installed()
        (self.root / 'install.lock').unlink()
        seen, real = [], entry.remove_unlocked

        def probe(*args):
            with open(self.root / 'install.lock', 'a+b') as other:
                try:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen.append('free')
                except BlockingIOError:
                    seen.append('held')
            return real(*args)
        code, value = self.run_entry('remove', '--root', str(self.root))
        self.assertEqual((code, value['outcome']), (0, 'preview'), value)
        self.assertFalse(os.path.lexists(self.root / 'install.lock'))
        with mock.patch.object(entry, 'remove_unlocked', probe):
            code, value = self.run_entry('remove', '--root', str(self.root), '--yes')
        self.assertEqual((code, value['outcome'], seen), (0, 'removed', ['held']), value)
        self.assertIn(str(self.root / 'install.lock'), value['delete'])
        self.assertFalse(self.root.exists())

    def test_an_install_that_wins_the_lock_remove_made_keeps_it_and_a_retry_is_refused(self):
        state, _ = self.installed()
        (self.root / 'install.lock').unlink()
        holder = []

        def install_first(fd, flags):
            holder.append(open(self.root / 'install.lock', 'a+b'))
            fcntl.flock(holder[0], fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fcntl.flock(fd, flags)
        race = mock.Mock(wraps=fcntl, flock=install_first, LOCK_EX=fcntl.LOCK_EX, LOCK_NB=fcntl.LOCK_NB)
        with mock.patch.object(entry, 'fcntl', race):
            code, value = self.run_entry('remove', '--root', str(self.root), '--yes')
        self.addCleanup(holder[0].close)
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertTrue(os.path.lexists(self.root / 'install.lock'))
        self.assertTrue(os.path.samestat(os.stat(self.root / 'install.lock'), os.fstat(holder[0].fileno())))
        code, value = self.run_entry('remove', '--root', str(self.root), '--yes')
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertTrue((state / 'service/config.json').exists())

    def test_remove_refuses_a_lock_that_is_not_a_private_file(self):
        self.installed()
        (self.root / 'install.lock').chmod(0o644)
        code, value = self.run_entry('remove', '--root', str(self.root), '--yes')
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertIn(str(self.root / 'install.lock'), value['reason'])
        self.assertTrue((self.root / 'current').is_symlink())


    def test_a_preview_whose_lock_vanishes_before_it_opens_stays_read_only(self):
        self.installed()
        lock, real_open, seen = self.root / 'install.lock', os.open, []

        def vanish(path, *args, **kwargs):
            if Path(path) == lock and os.path.lexists(lock):
                os.unlink(lock)
            return real_open(path, *args, **kwargs)

        def probe(*args):
            seen.append(os.path.lexists(lock))
            return real(*args)
        real = entry.remove_unlocked
        with mock.patch.object(entry.os, 'open', vanish), mock.patch.object(entry, 'remove_unlocked', probe):
            code, value = self.run_entry('remove', '--root', str(self.root))
        self.assertEqual((code, value['outcome'], seen), (0, 'preview', [False]), value)
        self.assertFalse(os.path.lexists(lock))
        self.assertTrue((self.root / 'current').is_symlink())


class ParallelRunner(unittest.TestCase):
    def test_parallel_runner_executes_and_fails_closed(self):
        runner = globals().get('run_parallel')
        self.assertIsNotNone(runner, 'run_parallel must be defined')

        class Passing(unittest.TestCase):
            def test_one(self): self.assertEqual(1 + 1, 2)
            def test_two(self): self.assertTrue(True)

        class Broken(unittest.TestCase):
            def test_subtest_fail(self):
                with self.subTest('planted'): self.fail('planted subtest failure')
            def test_boom(self): raise RuntimeError('planted boom')

        for workers in (2, 1):
            buf = io.StringIO()
            self.assertEqual(runner(unittest.defaultTestLoader.loadTestsFromTestCase(Passing), workers=workers, stream=buf), 0)
            self.assertIn('Ran 2 tests in', buf.getvalue())
            self.assertTrue(buf.getvalue().rstrip().endswith('OK'))
        bad = io.StringIO()
        self.assertEqual(runner(unittest.defaultTestLoader.loadTestsFromTestCase(Broken), workers=2, stream=bad), 1)
        self.assertIn('planted subtest failure', bad.getvalue())
        self.assertIn('planted boom', bad.getvalue())
        self.assertIn('FAILED (', bad.getvalue())
        if sys.platform == 'linux':
            probe = (
                'import importlib.util, io, os, sys, unittest\n'
                'spec = importlib.util.spec_from_file_location("mod", sys.argv[1])\n'
                'mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)\n'
                'class Crash(unittest.TestCase):\n'
                '    def test_a(self): os._exit(2)\n'
                '    def test_b(self): self.assertTrue(True)\n'
                'buf = io.StringIO()\n'
                'rc = mod.run_parallel(unittest.defaultTestLoader.loadTestsFromTestCase(Crash), workers=2, stream=buf)\n'
                'assert rc == 1 and "FAILED (" in buf.getvalue(), (rc, buf.getvalue())\n'
            )
            p = subprocess.run([sys.executable, '-I', '-c', probe, os.path.abspath(__file__)],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


def load_tests(loader, tests, pattern):
    suite = loader.loadTestsFromNames(sorted(name for name in LinkedConfig.__dict__ if name.startswith('test_')),
                                      LinkedConfig)
    suite.addTests(loader.loadTestsFromTestCase(case)
                   for case in (Download, Path_, Preflight, Repair, RootSafety, LockedRemove,
                                skills.Report, skills.PerSkill, skills.Truthful, skills.Isolation, ParallelRunner))
    return suite


_PARALLEL_RUNS, _PARALLEL_SEQ = {}, itertools.count(1)


def _iter_tests(suite):
    for item in suite:
        yield from (_iter_tests(item) if isinstance(item, unittest.TestSuite) else (item,))


def _worker_count(task_count, workers=None):
    raw = workers if workers is not None else os.environ.get('OPENWIZ_TEST_WORKERS')
    if raw:
        return max(1, min(int(raw), task_count))
    detected = os.cpu_count() or 1
    try:
        quota, period = Path('/sys/fs/cgroup/cpu.max').read_text(encoding='utf-8').split()[:2]
        if quota != 'max' and int(period) > 0:
            detected = min(detected, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return max(1, min(detected, 8, task_count))


def _run_one_test(run_id, test_id):
    cls, method = _PARALLEL_RUNS[run_id][test_id]
    res = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(unittest.TestSuite([cls(method)]))
    return (test_id, res.testsRun, res.wasSuccessful(), [(str(t), r) for t, r in res.skipped],
            [(str(t), tb) for t, tb in res.failures], [(str(t), tb) for t, tb in res.errors],
            [str(t) for t in res.unexpectedSuccesses])


def run_parallel(target, *, verbosity=2, workers=None, stream=None):
    out = stream if stream is not None else sys.stderr
    suite = target if isinstance(target, unittest.TestSuite) else unittest.defaultTestLoader.loadTestsFromModule(target)
    cases = {t.id(): (type(t), t._testMethodName) for t in sorted(_iter_tests(suite), key=lambda x: x.id())}
    ids = list(cases)
    if not ids:
        out.write('Ran 0 tests in 0.000s\n\nOK\n')
        return 0
    count = _worker_count(len(ids), workers)
    if (count <= 1 or sys.platform != 'linux' or 'fork' not in multiprocessing.get_all_start_methods()
            or threading.active_count() != 1 or multiprocessing.current_process().daemon):
        res = unittest.TextTestRunner(stream=out, verbosity=verbosity).run(suite)
        return 0 if res.wasSuccessful() and res.testsRun == len(ids) else 1
    started, total_run, completed, all_ok = time.monotonic(), 0, set(), True
    all_failures, all_errors, all_skipped, all_unexpected = [], [], [], []
    run_id = next(_PARALLEL_SEQ)
    _PARALLEL_RUNS[run_id] = cases
    try:
        with concurrent.futures.ProcessPoolExecutor(max_workers=count, mp_context=multiprocessing.get_context('fork')) as pool:
            futures = {pool.submit(_run_one_test, run_id, tid): tid for tid in ids}
            for fut in concurrent.futures.as_completed(futures):
                tid = futures[fut]
                try:
                    got_id, ran, ok, skipped, failures, errors, unexpected = fut.result()
                except Exception as exc:
                    all_ok = False; all_errors.append((tid, f'{type(exc).__name__}: {exc}\n')); continue
                completed.add(got_id); total_run += ran; all_ok = all_ok and ok
                all_failures.extend(failures); all_errors.extend(errors)
                all_skipped.extend(skipped); all_unexpected.extend(unexpected)
                out.write('.' if ok and not skipped else ('s' if ok else ('E' if errors else 'F'))); out.flush()
    finally:
        _PARALLEL_RUNS.pop(run_id, None)
    out.write('\n')
    for label, bucket in (('ERROR', all_errors), ('FAIL', all_failures)):
        for name, tb in bucket:
            out.write('=' * 70 + f'\n{label}: {name}\n' + '-' * 70 + f'\n{tb}\n')
    for name in all_unexpected:
        out.write(f'UNEXPECTED SUCCESS: {name}\n')
    out.write('-' * 70 + f'\nRan {total_run} tests in {time.monotonic() - started:.3f}s\n\n')
    if (all_ok and len(completed) == len(ids) and total_run == len(ids)
            and not all_failures and not all_errors and not all_unexpected):
        out.write(f'OK (skipped={len(all_skipped)})\n' if all_skipped else 'OK\n'); return 0
    parts = ([f'failures={len(all_failures)}'] if all_failures else []) + \
            ([f'errors={len(all_errors)}'] if all_errors else []) + \
            ([f'unexpected successes={len(all_unexpected)}'] if all_unexpected else []) + \
            ([f'completed={len(completed)}/{len(ids)}'] if len(completed) != len(ids) or total_run != len(ids) else [])
    out.write(f"FAILED ({', '.join(parts)})\n"); return 1


if __name__ == '__main__':
    if len(sys.argv) == 1:
        sys.exit(run_parallel(sys.modules[__name__]))
    unittest.main()
