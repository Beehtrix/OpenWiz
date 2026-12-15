#!/usr/bin/env python3
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import re
import subprocess
import sys
import time
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import model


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


def run(*args):
    p = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'model.py'), *args],
                       capture_output=True, text=True, timeout=120)
    return p.returncode, p.stdout.splitlines(), p.stderr


BREAKS = {
    'no-post-fence': {'P1', 'P4'},
    'older-only-fence': {'P2', 'P4'},
    'edit-stopped': {'P3'},
    'asking-not-claiming': {'P1', 'P2', 'P4'},
    'heartbeat-reopens': {'P5'},
}


def broken(lines):
    return {line.split()[1].rstrip(':') for line in lines if line.startswith('broken ')}


class CurrentRules(unittest.TestCase):
    def test_every_rule_holds_over_every_reachable_state(self):
        code, out, err = run()
        self.assertEqual((code, err), (0, ''), out)
        self.assertEqual(len(out), 1, out)
        self.assertRegex(out[0], r'^ok: atomic writes, current rules: P1 to P5 hold over \d+ states$')


class BrokenVariants(unittest.TestCase):
    def test_each_variant_breaks_the_rule_it_drops(self):
        self.assertEqual(sorted(rule for rule, _ in model.VARIANTS.values()), sorted(model.RULES))
        self.assertEqual(set(BREAKS), set(model.VARIANTS))
        variants = list(model.VARIANTS.items())
        with ThreadPoolExecutor(max_workers=_worker_count(len(variants))) as pool:
            results = list(pool.map(lambda item: run('--variant', item[0]), variants))
        for (variant, (rule, _)), (code, out, err) in zip(variants, results):
            with self.subTest(variant=variant):
                self.assertEqual((code, err), (1, ''), out)
                self.assertIn(rule, BREAKS[variant])
                self.assertEqual(broken(out), BREAKS[variant], out)
                self.assertFalse(any(line.startswith('vacuous') for line in out), out)
                self.assertTrue(any(line.startswith('  1. ') for line in out), out)


class SplitWrites(unittest.TestCase):
    def test_the_pinned_writers_read_then_write_order_loses_the_fence(self):
        code, out, err = run('--writes', 'split')
        self.assertEqual((code, err), (1, ''), out)
        self.assertEqual(broken(out), {'P1', 'P2', 'P3', 'P4', 'P5'}, out)

    def test_the_lost_release_needs_two_overlapping_wakes(self):
        saved = model.RUNS['split']
        try:
            model.RUNS['split'] = (1, 1)
            _, single, _ = model.check(model.Model(None, 'split'))
        finally:
            model.RUNS['split'] = saved
        _, overlapping, _ = model.check(model.Model(None, 'split'))
        self.assertEqual(set(single), {'P1', 'P2', 'P4'})
        self.assertEqual(set(overlapping), {'P1', 'P2', 'P3', 'P4', 'P5'})


class FixedWrites(unittest.TestCase):
    def test_the_fixed_write_order_holds_every_rule(self):
        code, out, err = run('--writes', 'fixed')
        self.assertEqual((code, err), (0, ''), out)
        self.assertEqual(len(out), 1, out)
        self.assertRegex(out[0], r'^ok: fixed writes, current rules: P1 to P5 hold over \d+ states$')

    def test_a_release_lost_under_a_failed_readback_breaks_p3(self):
        class NoRestoreOnFailure(model.Model):
            def readback_edit(self, notes, pending):
                if notes[pending[1]][1] != pending[2]:
                    return notes, None
                return super().readback_edit(notes, pending)
        _, found, _ = model.check(NoRestoreOnFailure(None, 'fixed'))
        self.assertEqual(set(found), {'P3', 'P5'})

    def test_the_fixed_order_without_its_edit_readback_breaks_again(self):
        class NoReadback(model.Model):
            def readback_edit(self, notes, pending):
                return notes, 'kept'
        _, found, _ = model.check(NoReadback(None, 'fixed'))
        self.assertEqual(set(found), {'P1', 'P2', 'P3', 'P4', 'P5'})


class Heartbeat(unittest.TestCase):
    def test_a_heartbeat_that_rewrites_working_reopens_a_done_note(self):
        code, out, err = run('--variant', 'heartbeat-reopens')
        self.assertEqual((code, err), (1, ''), out)
        self.assertEqual(broken(out), {'P5'}, out)
        self.assertIn('heartbeat', '\n'.join(out))

    def test_a_heartbeat_over_a_release_it_never_read_is_put_back(self):
        class NoReadback(model.Model):
            def readback_edit(self, notes, pending):
                return notes, 'kept'
        _, found, _ = model.check(NoReadback(None, 'fixed'))
        self.assertIn('P5', found)
        self.assertTrue(any('heartbeat' in step for step in found['P5']), found['P5'])


class NotVacuous(unittest.TestCase):
    def test_the_current_rules_meet_every_witness(self):
        _, found, seen = model.check(model.Model())
        self.assertEqual(found, {})
        self.assertEqual(seen, set(model.WITNESSES))

    def test_a_model_where_time_never_passes_misses_the_lapse_witness(self):
        class Frozen(model.Model):
            def steps(self, s):
                return (step for step in super().steps(s) if step[0] != 'time passes')
        _, found, seen = model.check(Frozen())
        self.assertEqual(found, {})
        self.assertNotIn('lapsed beside a newer holder', seen)


def _iter_tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_tests(item)
        else:
            yield item


def _run_parallel(heavy=(), verbosity=2):
    if len(sys.argv) > 1 or os.environ.get('OPENWIZ_TEST_SERIAL') == '1':
        unittest.main(verbosity=verbosity)
        return
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules['__main__'])
    tests = list(_iter_tests(suite))
    workers = _worker_count(len(tests))
    if workers <= 1 or len(tests) <= 1:
        unittest.main(verbosity=verbosity)
        return
    rank = {name: i for i, name in enumerate(heavy)}
    ordered = sorted(
        tests,
        key=lambda t: (rank.get(t._testMethodName, len(rank)), f'{type(t).__name__}.{t._testMethodName}'),
    )
    script = os.path.abspath(__file__)
    child_env = dict(os.environ, OPENWIZ_TEST_SERIAL='1')
    ran_re = re.compile(r'^Ran (\d+) tests? in ', re.M)

    def run_one(test_name):
        proc = subprocess.run([sys.executable, '-I', script, test_name],
                              env=child_env, capture_output=True, text=True)
        out = (proc.stdout or '') + (proc.stderr or '')
        m = ran_re.search(out)
        count = int(m.group(1)) if m else 0
        return test_name, proc.returncode, count, out

    started = time.monotonic()
    total_ran = 0
    failed = []
    names = [f'{type(t).__name__}.{t._testMethodName}' for t in ordered]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(run_one, name) for name in names]
        for fut in as_completed(futs):
            name, code, count, out = fut.result()
            total_ran += count
            ok = code == 0 and count == 1
            if not ok:
                failed.append((name, code, count, out))
            if verbosity >= 2:
                sys.stderr.write(f'{name} ... {"ok" if ok else "FAIL"}\n')
            else:
                sys.stderr.write('.' if ok else 'F')
            sys.stderr.flush()
    if verbosity < 2:
        sys.stderr.write('\n')
    for name, code, count, out in failed:
        sys.stderr.write('=' * 70 + f'\nFAIL: {name} (exit={code}, ran={count})\n' + '-' * 70 + f'\n{out}\n')
    elapsed = time.monotonic() - started
    sys.stderr.write('-' * 70 + f'\nRan {total_ran} tests in {elapsed:.3f}s\n\n')
    if not failed and total_ran == len(names):
        sys.stderr.write('OK\n')
        sys.stderr.flush()
        return
    sys.stderr.write(f'FAILED (failures={len(failed)}, ran={total_ran}, expected={len(names)})\n')
    sys.stderr.flush()
    sys.exit(1)


if __name__ == '__main__':
    _run_parallel(
        heavy=(
            'test_the_fixed_write_order_holds_every_rule',
            'test_a_release_lost_under_a_failed_readback_breaks_p3',
            'test_each_variant_breaks_the_rule_it_drops',
            'test_the_lost_release_needs_two_overlapping_wakes',
            'test_the_fixed_order_without_its_edit_readback_breaks_again',
            'test_the_pinned_writers_read_then_write_order_loses_the_fence',
        ),
        verbosity=2,
    )
