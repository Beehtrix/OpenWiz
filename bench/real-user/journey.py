#!/usr/bin/env python3
USAGE = '''The real-user journey bench: a fresh public repository to a first merged PR.

Exit 0: a fleet pull request merged, every page agreed with GitHub and the
repository was removed. Exit 1: any of those did not happen. Exit 2: bad input:
an unparsable --agent or a dry run without its own --bench-file (both refused
before anything is created), or a bad fixture.

Every line it prints is fixed text: a step's name and exit code, never a child
program's own output, which can hold paths, tokens or session content.'''

import argparse
import datetime
import json
import os
import pathlib
import shlex
import signal
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
LIVE_BENCH = ROOT / 'docs' / 'bench.md'
INSTALL_LINE = 'Install OpenWiz from github.com/openwizdev/OpenWiz'
HEADER = '# Bench\n\n| Bench | Before | Now | Pages | Run |\n| --- | --- | --- | --- | --- |\n'
ROW = '| Real-user |'
LIVE_CHECK_PAGES = ('You', 'Specs', 'Agents', 'Canvas', 'Models')
TIMED_OUT = 124


class Fail(Exception):
    pass


class FixtureError(Exception):
    pass


def iso(t):
    return t.strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_time(s):
    return datetime.datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc)


def clock_text(seconds):
    seconds = int(seconds)
    return f'{seconds // 60}:{seconds % 60:02d}'


class LiveRunner:
    def now(self):
        return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)

    def sleep(self, seconds):
        time.sleep(seconds)

    def run(self, argv, cwd=None, env=None, timeout=None):
        full = dict(os.environ, **(env or {}))
        try:
            child = subprocess.Popen(argv, cwd=cwd, env=full, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, start_new_session=True)
        except FileNotFoundError:
            return 127, '', ''
        except OSError:
            return 126, '', ''
        try:
            out, err = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                child.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            return TIMED_OUT, '', ''
        return child.returncode, out, err


class FixtureReplay:
    def __init__(self, folder):
        self.folder = pathlib.Path(folder)
        try:
            data = json.loads((self.folder / 'calls.json').read_text())
            self.t = parse_time(data['start'])
            self.rules = list(data['rules'])
        except (OSError, ValueError, KeyError) as e:
            raise FixtureError(f'unreadable fixture {self.folder / "calls.json"}: {e}')
        (self.folder / 'ran.jsonl').write_text('')

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += datetime.timedelta(seconds=seconds)

    def run(self, argv, cwd=None, env=None, timeout=None):
        with open(self.folder / 'ran.jsonl', 'a') as log:
            log.write(json.dumps({'argv': argv, 'env': sorted(env or {})}) + '\n')
        for rule in self.rules:
            if argv[:len(rule['argv'])] == rule['argv']:
                if rule.get('once'):
                    self.rules.remove(rule)
                advance = rule.get('advance', 0)
                if timeout is not None and advance > timeout:
                    self.sleep(timeout)
                    return TIMED_OUT, '', ''
                self.sleep(advance)
                return rule.get('code', 0), rule.get('stdout', ''), rule.get('stderr', '')
        raise FixtureError('no fixture answer for: ' + ' '.join(argv))


def prompt(repo):
    return (f'{INSTALL_LINE}\n\n'
            f'Then onboard the repository {repo} (already cloned here) to a first small fleet: '
            'one spec with one small ticket, approved, built, reviewed and merged by the fleet. '
            'This is a throwaway bench repository: take the default answer to every question.')


def left(runner, deadline):
    return max(0, int((deadline - runner.now()).total_seconds()))


def first_merge(runner, repo, deadline, poll):
    prefix = f'https://github.com/{repo}/issues/'
    while True:
        code, out, _ = runner.run(['gh', 'pr', 'list', '--repo', repo, '--state', 'merged',
                                   '--json', 'number,url,mergedAt,closingIssuesReferences'],
                                  timeout=max(1, left(runner, deadline)))
        if code:
            raise Fail(f'could not list pull requests, exit {code}')
        try:
            fleet = sorted((parse_time(p['mergedAt']), int(p['number'])) for p in json.loads(out or '[]')
                           if any((i.get('url') or '').startswith(prefix) for i in p.get('closingIssuesReferences') or []))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Fail('could not read the pull request list')
        fleet = [p for p in fleet if p[0] <= deadline]
        if fleet:
            return fleet[0]
        wait = left(runner, deadline)
        if not wait:
            return None
        runner.sleep(min(poll, wait))


def check_pages(runner, repo, wizsite):
    token = os.environ.get('GH_TOKEN')
    if not token:
        code, out, _ = runner.run(['gh', 'auth', 'token'])
        if code or not out.strip():
            return {'ok': False, 'pages': None, 'note': f'no GitHub token for the checker, exit {code}'}
        token = out.strip()
    script = os.path.join(os.path.abspath(wizsite), 'scripts', 'live-check.mjs')
    code, out, _ = runner.run(['node', script, '--repo', repo, '--prod', '--json'], env={'GH_TOKEN': token})
    try:
        result = json.loads(out)
        pages = [(p['pass'] is True, p['page'] if p['page'] in LIVE_CHECK_PAGES else 'another page')
                 for p in result['pages']]
    except (ValueError, KeyError, TypeError):
        return {'ok': False, 'pages': None, 'note': f'the checker gave no result, exit {code}'}
    return {'ok': result.get('ok') is True and code == 0 and bool(pages) and all(p[0] for p in pages),
            'pages': pages}


def remove(runner, repo):
    code, _, _ = runner.run(['gh', 'repo', 'delete', repo, '--yes'])
    if not code:
        return True, 'deleted'
    code2, _, _ = runner.run(['gh', 'repo', 'archive', repo, '--yes'])
    if not code2:
        return True, f'archived (delete exited {code})'
    return False, f'NO, still public (delete exited {code}; archive exited {code2})'


def write_row(path, now_text, pages_text, day):
    path = pathlib.Path(path)
    text = path.read_text() if path.exists() else HEADER
    lines = text.splitlines(keepends=True)
    at = next((i for i, line in enumerate(lines) if line.startswith(ROW)), None)
    before = 'none' if at is None else lines[at].split('|')[3].strip()
    row = f'{ROW} {before} | {now_text} | {pages_text} | {day} |'
    if at is None:
        if text and not text.endswith('\n'):
            text += '\n'
        text += row + '\n'
    else:
        lines[at] = row + '\n'
        text = ''.join(lines)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(prefix='.bench-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    return row


def journey(runner, args, out):
    start = runner.now()
    owner = args.owner
    if not owner:
        code, login, _ = runner.run(['gh', 'api', 'user', '--jq', '.login'])
        if code or not login.strip():
            raise Fail(f'could not read the signed-in GitHub user, exit {code}')
        owner = login.strip()
    repo = f'{owner}/openwiz-bench-{start.strftime("%Y%m%dt%H%M%Sz")}'
    code, _, _ = runner.run(['gh', 'repo', 'create', repo, '--public', '--add-readme'])
    if code:
        raise Fail(f'could not create the repository, exit {code}')
    out(f'Repository: {repo} (public, throwaway)')
    try:
        with tempfile.TemporaryDirectory(prefix='openwiz-bench-') as work:
            took, now_text, measured = measure(runner, args, repo, os.path.join(work, 'repo'))
        out(f'Time to first merged PR: {measured}')
        checked = check_pages(runner, repo, args.wizsite)
        if checked['pages'] is None:
            out(f'Checker: FAIL, no result ({checked["note"]})')
            pages_text = 'no checker result'
        else:
            agree = sum(p[0] for p in checked['pages'])
            pages_text = f'{agree}/{len(checked["pages"])} pages agree'
            out(f'Checker: {"PASS" if checked["ok"] else "FAIL"}, {pages_text} with GitHub')
            for ok, page in checked['pages']:
                out(f'  {"PASS" if ok else "FAIL"} {page}')
    finally:
        removed = remove(runner, repo)
        out(f'Repository removed: {removed[1]}')
    try:
        row = write_row(args.bench_file, now_text, pages_text, runner.now().strftime('%Y-%m-%d'))
    except (OSError, UnicodeError):
        raise Fail('could not write the row to the bench file')
    out('Row: ' + row)
    return took is not None and checked['ok'] and removed[0]


def measure(runner, args, repo, clone):
    code, _, _ = runner.run(['gh', 'repo', 'clone', repo, clone])
    if code:
        return None, 'no merge', f'none (could not clone the repository, exit {code})'
    started = runner.now()
    deadline = started + datetime.timedelta(seconds=args.timeout)
    code, _, _ = runner.run(args.agent_argv + [prompt(repo)], cwd=clone, timeout=args.timeout)
    if code == TIMED_OUT and not left(runner, deadline):
        return None, 'no merge', f'none (the agent did not finish within {clock_text(args.timeout)})'
    if code:
        return None, 'no merge', f'none (the agent exited {code})'
    try:
        merged = first_merge(runner, repo, deadline, args.poll)
    except Fail as e:
        return None, 'unknown', f'unknown ({e})'
    if not merged:
        return None, 'no merge', f'none (no fleet pull request merged within {clock_text(args.timeout)})'
    at, number = merged
    took = clock_text((at - started).total_seconds())
    return took, took, f'{took} (pull request #{number}, merged {iso(at)})'


def is_live_bench(path):
    path = pathlib.Path(path)
    if path.resolve() == LIVE_BENCH.resolve():
        return True
    try:
        return path.exists() and LIVE_BENCH.exists() and os.path.samefile(path, LIVE_BENCH)
    except OSError:
        return True


def main(argv=None):
    p = argparse.ArgumentParser(description=USAGE, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--agent', required=True, help='the coding agent command; the install prompt is its last argument')
    p.add_argument('--owner', help='the GitHub account for the throwaway repository (default: the signed-in user)')
    p.add_argument('--wizsite', default=str(ROOT.parent / 'WizSite'), help='a WizSite checkout with scripts/live-check.mjs')
    p.add_argument('--bench-file', help='the bench document (default: docs/bench.md; a dry run must name another file)')
    p.add_argument('--timeout', type=int, default=4 * 3600, help='seconds from the agent\'s start to the first merge; the agent is stopped at it')
    p.add_argument('--poll', type=int, default=60, help='seconds between merge checks')
    p.add_argument('--dry-run', metavar='FIXTURE_DIR', help='answer every command from FIXTURE_DIR/calls.json')
    args = p.parse_args(argv)
    try:
        args.agent_argv, why = shlex.split(args.agent), 'empty'
    except ValueError as e:
        args.agent_argv, why = [], str(e)
    if not args.agent_argv:
        print(f'journey: --agent is not a command: {why}', file=sys.stderr)
        return 2
    if args.dry_run and (not args.bench_file or is_live_bench(args.bench_file)):
        print('journey: a dry run needs its own --bench-file, never the live docs/bench.md', file=sys.stderr)
        return 2
    args.bench_file = args.bench_file or str(LIVE_BENCH)

    def out(line):
        print(line, flush=True)

    try:
        runner = FixtureReplay(args.dry_run) if args.dry_run else LiveRunner()
        return 0 if journey(runner, args, out) else 1
    except Fail as e:
        print(f'journey: {e}', file=sys.stderr)
        return 1
    except FixtureError as e:
        print(f'journey: {e}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
