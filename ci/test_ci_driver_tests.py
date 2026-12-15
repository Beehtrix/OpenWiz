#!/usr/bin/env python3
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / 'ci/driver-tests.py'
PASS = 'import sys\nfrom pathlib import Path\nprint("ran", Path(__file__).name, sys.flags.isolated, flush=True)\n'
FAIL = PASS + 'sys.exit(3)\n'
KILLED = PASS + 'import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n'


class DriverTests(unittest.TestCase):
    def run_on(self, files):
        with tempfile.TemporaryDirectory(prefix='openwiz-driver-tests-') as temporary:
            root = Path(temporary)
            for path, text in files.items():
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_text(text)
            return subprocess.run([sys.executable, '-I', str(RUNNER), '--root', str(root)],
                                  capture_output=True, text=True, timeout=60)

    def test_every_folders_tests_run_once_in_name_order(self):
        result = self.run_on({'adapters/zed/driver': '', 'adapters/zed/test_driver.py': PASS,
                              'adapters/abc/driver': '', 'adapters/abc/test_driver.py': PASS,
                              'adapters/abc/test_rows.py': PASS, 'adapters/abc/helper.py': FAIL,
                              'adapters/abc/fixtures/test_fake.py': FAIL,
                              'adapters/note/README.md': 'no driver yet', 'adapters/test_stray.py': FAIL})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            '== adapters/abc/test_driver.py', 'ran test_driver.py 1', '== adapters/abc/test_rows.py',
            'ran test_rows.py 1', '== adapters/zed/test_driver.py', 'ran test_driver.py 1',
            'driver-tests: ok (3 test files)'])

    def test_a_failing_test_fails_the_run_and_the_rest_still_run(self):
        for text in (FAIL, KILLED):
            for first, last in ((text, PASS), (PASS, text)):
                result = self.run_on({'adapters/abc/driver': '', 'adapters/abc/test_driver.py': first,
                                      'adapters/zed/driver': '', 'adapters/zed/test_driver.py': last})
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout.count('ran test_driver.py 1\n'), 2)
                name = 'abc' if first == text else 'zed'
                self.assertEqual(result.stderr, f'driver-tests: failed: adapters/{name}/test_driver.py\n')

    def test_a_driver_folder_without_test_driver_fails_and_is_named(self):
        for extra in ({}, {'adapters/bare/test_other.py': PASS}, {'adapters/bare/test_driver.py/x': ''}):
            result = self.run_on({'adapters/bare/driver': '', 'adapters/abc/driver': '',
                                  'adapters/abc/test_driver.py': PASS, **extra})
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stderr, 'driver-tests: failed: adapters/bare has a driver and no test_driver.py\n')
            self.assertEqual(result.stdout.count('ran test_driver.py 1\n'), 1)

    def test_nothing_to_run_fails(self):
        for files in ({}, {'adapters/note/README.md': ''}):
            result = self.run_on(files)
            self.assertEqual((result.returncode, result.stderr), (1, 'driver-tests: failed: no driver test found\n'))

    def test_known_slow_suites_submit_first_while_output_stays_in_name_order(self):
        with tempfile.TemporaryDirectory(prefix='openwiz-driver-order-') as temporary:
            root = Path(temporary)
            order = root / 'order.log'
            recorder = (
                'from pathlib import Path\n'
                f'with Path({str(order)!r}).open("a") as f:\n'
                '    f.write(Path(__file__).parent.name + "/" + Path(__file__).name + "\\n")\n'
                'print("ran", Path(__file__).parent.name, Path(__file__).name, flush=True)\n'
            )
            for path in (
                'adapters/aaa/driver', 'adapters/aaa/test_driver.py',
                'adapters/boat/driver', 'adapters/boat/test_driver.py',
                'adapters/local/driver', 'adapters/local/test_driver.py',
                'adapters/local/test_harnesses.py',
            ):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text('' if path.endswith('/driver') else recorder)
            result = subprocess.run(
                [sys.executable, '-I', str(RUNNER), '--root', str(root), '--jobs', '1'],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(order.read_text().splitlines(), [
                'local/test_driver.py',
                'local/test_harnesses.py',
                'boat/test_driver.py',
                'aaa/test_driver.py',
            ])
            self.assertEqual([line for line in result.stdout.splitlines() if line.startswith('== ')], [
                '== adapters/aaa/test_driver.py',
                '== adapters/boat/test_driver.py',
                '== adapters/local/test_driver.py',
                '== adapters/local/test_harnesses.py',
            ])

    def test_eligible_unittest_suite_shards_across_workers_and_covers_every_case(self):
        with tempfile.TemporaryDirectory(prefix='openwiz-driver-shards-') as temporary:
            root = Path(temporary)
            calls = root / 'calls.log'
            suite = (
                'import json, sys, unittest\n'
                'from pathlib import Path\n'
                f'Path({str(calls)!r}).open("a").write(json.dumps(sys.argv[1:]) + "\\n")\n'
                'class Sample(unittest.TestCase):\n'
                '    def test_a(self): self.assertTrue(True)\n'
                '    def test_b(self): self.assertTrue(True)\n'
                '    def test_c(self): self.assertTrue(True)\n'
                '    def test_d(self): self.assertTrue(True)\n'
                'if __name__ == "__main__":\n'
                '    unittest.main(verbosity=2)\n'
            )
            (root / 'adapters/slow').mkdir(parents=True)
            (root / 'adapters/slow/driver').write_text('')
            (root / 'adapters/slow/test_driver.py').write_text(suite)

            result = subprocess.run(
                [sys.executable, '-I', str(RUNNER), '--root', str(root), '--jobs', '2'],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            invocations = [line for line in calls.read_text().splitlines() if line]
            self.assertEqual(len(invocations), 2, invocations)
            seen = [name for row in invocations for name in json.loads(row)]
            self.assertEqual(sorted(seen), ['Sample.test_a', 'Sample.test_b', 'Sample.test_c', 'Sample.test_d'])
            self.assertEqual(result.stdout.count('== adapters/slow/test_driver.py'), 1)
            self.assertIn('driver-tests: ok (1 test files)', result.stdout)

            calls.unlink()
            single = subprocess.run(
                [sys.executable, '-I', str(RUNNER), '--root', str(root), '--jobs', '1'],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(single.returncode, 0, single.stdout + single.stderr)
            self.assertEqual(calls.read_text().splitlines(), ['[]'])

    def test_sharded_suite_fails_closed_on_test_failure_and_silent_early_exit(self):
        failing = (
            'import unittest\n'
            'class Bad(unittest.TestCase):\n'
            '    def test_ok(self): print("ran ok shard", flush=True)\n'
            '    def test_bad(self): self.fail("boom")\n'
            'if __name__ == "__main__":\n'
            '    unittest.main()\n'
        )
        early = (
            'import os, unittest\n'
            'class Early(unittest.TestCase):\n'
            '    def test_ok(self): self.assertTrue(True)\n'
            '    def test_exit_zero(self): os._exit(0)\n'
            'if __name__ == "__main__":\n'
            '    unittest.main()\n'
        )
        for name, body in (('bad', failing), ('early', early)):
            with self.subTest(name=name):
                result = self.run_on({f'adapters/{name}/driver': '', f'adapters/{name}/test_driver.py': body})
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(f'driver-tests: failed: adapters/{name}/test_driver.py', result.stderr)

    def test_non_shardable_unittest_suites_run_whole_file(self):
        with tempfile.TemporaryDirectory(prefix='openwiz-driver-whole-') as temporary:
            root = Path(temporary)
            calls = root / 'calls.log'
            header = (
                'import json, sys, unittest\n'
                'from pathlib import Path\n'
                f'Path({str(calls)!r}).open("a").write(Path(__file__).parent.name + ":" + json.dumps(sys.argv[1:]) + "\\n")\n'
            )
            cases = {
                'cls_setup': header + (
                    'class C(unittest.TestCase):\n'
                    '    @classmethod\n'
                    '    def setUpClass(cls): pass\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): pass\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
                'custom_argv': header + (
                    'class C(unittest.TestCase):\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): pass\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main(argv=[sys.argv[0]])\n'
                ),
                'inherited': header + (
                    'class Base(unittest.TestCase):\n'
                    '    def test_a(self): pass\n'
                    'class Sub(Base):\n'
                    '    def test_b(self): pass\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
                'inherited_no_own_tests': header + (
                    'class Base(unittest.TestCase):\n'
                    '    mode = "plain"\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): self.assertIn(self.mode, ("plain", "variant"))\n'
                    'class Variant(Base):\n'
                    '    mode = "variant"\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
                'imported_base': header + (
                    'sys.path.insert(0, str(Path(__file__).parent))\n'
                    'from shared_base import SharedBase\n'
                    'class Local(unittest.TestCase):\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): pass\n'
                    'class Variant(SharedBase):\n'
                    '    mode = "variant"\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
                'bound_test_attr': header + (
                    'def helper(self): pass\n'
                    'class C(unittest.TestCase):\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): pass\n'
                    '    test_c = helper\n'
                    '    test_d: object = helper\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
                'class_attr_assign': header + (
                    'def helper(self): pass\n'
                    'class C(unittest.TestCase):\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): pass\n'
                    'C.test_extra = helper\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
                'class_alias': header + (
                    'class C(unittest.TestCase):\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): pass\n'
                    'Alias = C\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
                'conditional_subclass': header + (
                    'class Base(unittest.TestCase):\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): pass\n'
                    'if True:\n'
                    '    class Variant(Base):\n'
                    '        mode = "variant"\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
                'metaclass_kw': header + (
                    'class C(unittest.TestCase, metaclass=type):\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): pass\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
                'star_import': header + (
                    'sys.path.insert(0, str(Path(__file__).parent))\n'
                    'from shared_base import *\n'
                    'class Local(unittest.TestCase):\n'
                    '    def test_a(self): pass\n'
                    '    def test_b(self): pass\n'
                    'if __name__ == "__main__":\n'
                    '    unittest.main()\n'
                ),
            }
            for name, body in cases.items():
                (root / 'adapters' / name).mkdir(parents=True)
                (root / 'adapters' / name / 'driver').write_text('')
                (root / 'adapters' / name / 'test_driver.py').write_text(body)
            for name in ('imported_base', 'star_import'):
                (root / 'adapters' / name / 'shared_base.py').write_text(
                    'import unittest\n'
                    'class SharedBase(unittest.TestCase):\n'
                    '    def test_shared(self): pass\n'
                )
            result = subprocess.run(
                [sys.executable, '-I', str(RUNNER), '--root', str(root), '--jobs', '4'],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(sorted(calls.read_text().splitlines()), [
                'bound_test_attr:[]', 'class_alias:[]', 'class_attr_assign:[]',
                'cls_setup:[]', 'conditional_subclass:[]', 'custom_argv:[]',
                'imported_base:[]', 'inherited:[]', 'inherited_no_own_tests:[]',
                'metaclass_kw:[]', 'star_import:[]',
            ])

    def test_inherited_variant_and_bound_test_failures_are_not_dropped(self):
        failing_cases = {
            'variant': (
                'import unittest\n'
                'class Base(unittest.TestCase):\n'
                '    mode = "plain"\n'
                '    def test_a(self): self.assertTrue(True)\n'
                '    def test_b(self): self.assertEqual(self.mode, "plain")\n'
                'class Variant(Base):\n'
                '    mode = "variant"\n'
                'if __name__ == "__main__":\n'
                '    unittest.main()\n'
            ),
            'bound_assign': (
                'import unittest\n'
                'def fail_bound(self): self.fail("bound boom")\n'
                'class C(unittest.TestCase):\n'
                '    def test_a(self): self.assertTrue(True)\n'
                '    def test_b(self): self.assertTrue(True)\n'
                '    test_c = fail_bound\n'
                'if __name__ == "__main__":\n'
                '    unittest.main()\n'
            ),
            'attr_assign': (
                'import unittest\n'
                'def fail_attr(self): self.fail("attr boom")\n'
                'class C(unittest.TestCase):\n'
                '    def test_a(self): self.assertTrue(True)\n'
                '    def test_b(self): self.assertTrue(True)\n'
                'C.test_extra = fail_attr\n'
                'if __name__ == "__main__":\n'
                '    unittest.main()\n'
            ),
        }
        for name, body in failing_cases.items():
            with self.subTest(name=name):
                result = self.run_on({f'adapters/{name}/driver': '', f'adapters/{name}/test_driver.py': body})
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(f'driver-tests: failed: adapters/{name}/test_driver.py', result.stderr)


if __name__ == '__main__':
    unittest.main()
