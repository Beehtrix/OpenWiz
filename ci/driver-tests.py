#!/usr/bin/env python3
import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import subprocess
import sys

DEFAULT_MAX_JOBS = 8
PRIORITY_TESTS = (
    'adapters/local/test_driver.py',
    'adapters/local/test_harnesses.py',
    'adapters/boat/test_driver.py',
    'adapters/codex/test_driver.py',
    'adapters/codespaces/test_driver.py',
    'adapters/cloudroom/test_driver.py',
    'adapters/sprites/test_driver.py',
    'adapters/openhands/test_driver.py',
    'adapters/ona/test_driver.py',
    'adapters/capy/test_driver.py',
    'adapters/local/test_builtin_parity.py',
    'adapters/tembo/test_driver.py',
    'adapters/ssh/test_driver.py',
)
PRIORITY_RANK = {label: index for index, label in enumerate(PRIORITY_TESTS)}
FORBIDDEN_HOOKS = frozenset({'setUpClass', 'tearDownClass', 'setUpModule', 'tearDownModule', 'load_tests'})
DYNAMIC_CALLS = frozenset({'setattr', 'exec', 'eval', 'globals', 'locals', 'vars'})
SAFE_MAIN_KWARGS = frozenset({'verbosity', 'buffer', 'failfast', 'catchbreak', 'warnings', 'tb_locals'})
UNITTEST_OK = re.compile(
    r'^Ran (\d+) tests? in [0-9.]+s\n\nOK'
    r'(?: \((?:skipped=\d+|expected failures=\d+)(?:, (?:skipped=\d+|expected failures=\d+))*\))?$',
    re.M,
)


def submit_order(tests):
    return sorted(tests, key=lambda item: (PRIORITY_RANK.get(item[0], len(PRIORITY_RANK)), item[0]))


def default_jobs():
    return min(DEFAULT_MAX_JOBS, max(4, (os.cpu_count() or 1) * 2))


def positive_int(value):
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError('jobs must be a positive integer') from error
    if number < 1:
        raise argparse.ArgumentTypeError('jobs must be a positive integer')
    return number


def is_testcase_base(base, unittest_aliases, testcase_names):
    if isinstance(base, ast.Name):
        return base.id in testcase_names
    return isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name) and base.value.id in unittest_aliases and base.attr == 'TestCase'


def is_main_guard(node):
    if not isinstance(node, ast.If) or node.orelse or not isinstance(node.test, ast.Compare):
        return False
    test = node.test
    if len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq) or len(test.comparators) != 1:
        return False
    sides = (test.left, test.comparators[0])
    return (any(isinstance(s, ast.Name) and s.id == '__name__' for s in sides)
            and any(isinstance(s, ast.Constant) and s.value == '__main__' for s in sides))


def is_unittest_main_call(stmt, unittest_aliases, main_names):
    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
        return False
    call = stmt.value
    if call.args or any(kw.arg is None or kw.arg not in SAFE_MAIN_KWARGS for kw in call.keywords):
        return False
    fn = call.func
    if isinstance(fn, ast.Name):
        return fn.id in main_names
    return isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id in unittest_aliases and fn.attr == 'main'


def is_safe_pre_main(stmt):
    fn = stmt.value.func if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) else None
    return isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == 'os' and fn.attr == 'chmod'


def assigned_names(target):
    if isinstance(target, ast.Name):
        return (target.id,)
    if isinstance(target, (ast.Tuple, ast.List)):
        parts = [assigned_names(elt) for elt in target.elts]
        return None if any(p is None for p in parts) else tuple(n for p in parts for n in p)
    return None


def is_safe_class_assign(item):
    for target in (item.targets if isinstance(item, ast.Assign) else [item.target]):
        names = assigned_names(target)
        if names is None or any(n.startswith('test') or n in FORBIDDEN_HOOKS for n in names):
            return False
    return not any(isinstance(s, ast.NamedExpr) and (s.target.id.startswith('test') or s.target.id in FORBIDDEN_HOOKS) for s in ast.walk(item))


def has_nested_module_class(node):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if isinstance(child, ast.ClassDef) and not isinstance(node, ast.Module):
                return True
        elif has_nested_module_class(child):
            return True
    return False


def discover_unittest_cases(test_path):
    try:
        tree = ast.parse(test_path.read_text(encoding='utf-8'), filename=str(test_path))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return None
    if not tree.body or not is_main_guard(tree.body[-1]):
        return None
    unittest_aliases, testcase_names, main_names = set(), set(), set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            unittest_aliases.update(a.asname or a.name for a in node.names if a.name == 'unittest')
        elif isinstance(node, ast.ImportFrom) and node.module == 'unittest' and node.level == 0:
            testcase_names.update(a.asname or a.name for a in node.names if a.name == 'TestCase')
            main_names.update(a.asname or a.name for a in node.names if a.name == 'main')
    guard_body = tree.body[-1].body
    if (not guard_body or not is_unittest_main_call(guard_body[-1], unittest_aliases, main_names)
            or not all(is_safe_pre_main(stmt) for stmt in guard_body[:-1]) or has_nested_module_class(tree)):
        return None
    top_classes = {node for node in tree.body if isinstance(node, ast.ClassDef)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in FORBIDDEN_HOOKS:
            return None
        if isinstance(node, ast.ImportFrom) and any(alias.name == '*' for alias in node.names):
            return None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in DYNAMIC_CALLS:
            return None
        if isinstance(node, ast.ClassDef) and node not in top_classes and any(is_testcase_base(b, unittest_aliases, testcase_names) for b in node.bases):
            return None
    cases, seen_classes = [], set()
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        direct_tc = len(node.bases) == 1 and not node.keywords and is_testcase_base(node.bases[0], unittest_aliases, testcase_names)
        if not direct_tc:
            if node.bases or node.keywords or any(isinstance(i, (ast.FunctionDef, ast.AsyncFunctionDef)) and i.name.startswith('test') for i in ast.walk(node)):
                return None
            continue
        if node.decorator_list or node.name in seen_classes:
            return None
        seen_classes.add(node.name)
        seen_methods = set()
        for item in node.body:
            if isinstance(item, ast.FunctionDef) and item.name.startswith('test'):
                if item.name in seen_methods:
                    return None
                seen_methods.add(item.name)
                cases.append(f'{node.name}.{item.name}')
            elif isinstance(item, ast.FunctionDef):
                if any(isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)) and s.name.startswith('test') for s in ast.walk(item)):
                    return None
            elif isinstance(item, ast.Pass) or (isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant) and isinstance(item.value.value, str)):
                continue
            elif not (isinstance(item, (ast.Assign, ast.AnnAssign)) and is_safe_class_assign(item)):
                return None
    for stmt in tree.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if any((ns := assigned_names(t)) and any(n in FORBIDDEN_HOOKS for n in ns) for t in targets):
                return None
            if stmt.value and any(isinstance(s, ast.Name) and s.id in seen_classes for s in ast.walk(stmt.value)):
                return None
    if any(isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del)) and isinstance(n.value, ast.Name) and n.value.id in seen_classes for n in ast.walk(tree)):
        return None
    return cases if len(cases) >= 2 else None


def plan_units(tests, jobs):
    units = []
    for label, test in submit_order(tests):
        cases = discover_unittest_cases(test) if jobs > 1 else None
        if cases:
            count = min(jobs, len(cases))
            for index in range(count):
                units.append((label, test, tuple(cases[index::count])))
        else:
            units.append((label, test, None))
    return units


def run_test(test, root, cases=None):
    try:
        result = subprocess.run(
            [sys.executable, '-I', str(test), *(cases or ())],
            cwd=root,
            capture_output=True,
            text=True,
            errors='replace',
        )
    except OSError as error:
        return 1, '', f'{error}\n'
    if cases is not None and result.returncode == 0:
        match = UNITTEST_OK.search(result.stderr)
        if not match or int(match.group(1)) != len(cases):
            note = f'driver-tests: shard expected {len(cases)} passing tests\n'
            return 1, result.stdout, result.stderr + note
    return result.returncode, result.stdout, result.stderr


def write_block(stream, text):
    if not text:
        return
    stream.write(text)
    if not text.endswith('\n'):
        stream.write('\n')


def main():
    parser = argparse.ArgumentParser(
        description='Run every adapters/<name>/test_*.py in parallel, printing results in name order.'
    )
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1], help='the repository to test')
    parser.add_argument(
        '--jobs', '-j', type=positive_int, default=default_jobs(),
        help=f'maximum concurrent driver test files (default: {default_jobs()})',
    )
    args = parser.parse_args()
    root = args.root.resolve()

    entries = []
    tests = []
    for folder in sorted(p for p in root.glob('adapters/*') if p.is_dir()):
        name = folder.relative_to(root).as_posix()
        if (folder / 'driver').exists() and not (folder / 'test_driver.py').is_file():
            entries.append(('missing', f'{name} has a driver and no test_driver.py', None))
        for test in sorted(p for p in folder.glob('test_*.py') if p.is_file()):
            label = f'{name}/{test.name}'
            entries.append(('test', label, test))
            tests.append((label, test))

    failed = []
    ran = len(tests)
    if tests:
        units = plan_units(tests, args.jobs)
        workers = min(args.jobs, len(units))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures_by_label = {}
            for label, test, cases in units:
                futures_by_label.setdefault(label, []).append(pool.submit(run_test, test, root, cases))
            for kind, label, _ in entries:
                if kind == 'missing':
                    failed.append(label)
                    continue
                print(f'== {label}', flush=True)
                label_failed = False
                for future in futures_by_label[label]:
                    returncode, stdout, stderr = future.result()
                    write_block(sys.stdout, stdout)
                    sys.stdout.flush()
                    write_block(sys.stderr, stderr)
                    sys.stderr.flush()
                    if returncode != 0:
                        label_failed = True
                if label_failed:
                    failed.append(label)
    else:
        for kind, label, _ in entries:
            if kind == 'missing':
                failed.append(label)

    if not failed and not ran:
        failed.append('no driver test found')
    for line in failed:
        print(f'driver-tests: failed: {line}', file=sys.stderr)
    if not failed:
        print(f'driver-tests: ok ({ran} test files)')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
