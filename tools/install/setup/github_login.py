#!/usr/bin/env python3
import argparse
import errno
import fcntl
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import store
import setup

DESCRIPTION = """OpenWiz setup: GitHub browser sign-in and the explicit App skip (#633).

  github_login.py status [--repository OWNER/NAME]
      Reads the signed-in GitHub account through gh and, for the selected
      repository, its push access. Reads only.
  github_login.py sign-in [--repository OWNER/NAME] [--yes]
      Reuses a positively read existing login. Signed out: without --yes,
      prints the effects; with --yes, opens GitHub's own browser sign-in
      (gh auth login --web) once, then reads the account back. A browser
      launch or its callback alone is never a login. No personal token is
      pasted, read or stored.
  github_login.py skip-app [--yes --operation ID]
      The owner's explicit choice to skip OpenWiz's App and act through the
      verified personal login on the selected repository. Without --yes:
      records the proposal and prints its effects, operation id and
      fingerprint. With --yes --operation ID: saves exactly that choice.

The choice goes to owner-only setup state (store.py). An App failure,
revocation or unknown identity never selects the personal login; only
skip-app does. Output is JSON with fixed public codes and the public login
only: never a token or a provider body. Python 3.9+, standard library only.
"""

SCHEMA = 'openwiz.github-login.v1'
SIGN_IN_TIMEOUT = 15 * 60
SIGN_IN = ('auth', 'login', '--hostname', 'github.com', '--web', '--git-protocol', 'https', '--skip-ssh-key')
TOKEN_VARIABLES = ('GH_TOKEN', 'GITHUB_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITHUB_ENTERPRISE_TOKEN')


PENDING = 'github-login-pending.json'
MAX_PENDING_BYTES = 4096


def sign_in_running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return False
    proc = Path(f'/proc/{pid}/cmdline')
    if proc.parent.parent.is_dir() and Path('/proc/self').exists():
        try:
            args = proc.read_bytes().split(b'\0')
        except OSError:
            return False
        words = tuple(a.decode(errors='replace') for a in args if a)
        return len(words) > len(SIGN_IN) and words[-len(SIGN_IN):] == SIGN_IN
    for ps in ('/bin/ps', '/usr/bin/ps'):
        if Path(ps).is_file():
            try:
                shown = subprocess.run([ps, '-o', 'args=', '-p', str(pid)], capture_output=True, text=True,
                                       timeout=10, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.TimeoutExpired):
                return None
            return shown.returncode == 0 and shown.stdout.rstrip('\n').endswith(' '.join(SIGN_IN))
    return None


def _check_private_regular(info, reason, *, exact_mode=False):
    mode_ok = stat.S_IMODE(info.st_mode) == 0o600 if exact_mode else (info.st_mode & 0o077 == 0)
    store.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and mode_ok and info.st_nlink == 1,
                  reason)


def _check_pending_target(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    _check_private_regular(info, 'pending sign-in file is unsafe')


def pending(saved):
    path = saved.dir / PENDING
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):
            raise store.Refused('pending sign-in file is unsafe') from None
        raise
    try:
        info = os.fstat(fd)
        _check_private_regular(info, 'pending sign-in file is unsafe')
        store.require(info.st_size <= MAX_PENDING_BYTES, 'pending sign-in file is too large')
        with os.fdopen(os.dup(fd), 'rb') as handle:
            raw = handle.read(MAX_PENDING_BYTES + 1)
        store.require(len(raw) <= MAX_PENDING_BYTES, 'pending sign-in file is too large')
    finally:
        os.close(fd)
    within_bound = time.time() - info.st_mtime <= SIGN_IN_TIMEOUT + 60
    try:
        record = json.loads(raw.decode('utf-8'), object_pairs_hook=store.unique)
        pid = record['pid']
        store.require(set(record) == {'pid'} and (pid is None or store.positive(pid)), 'invalid pending sign-in')
    except (ValueError, KeyError, TypeError, store.Refused):
        return within_bound
    if pid is None:
        return within_bound
    running = sign_in_running(pid)
    return True if running else (within_bound if running is None else False)


def mark_pending(saved, pid):
    path = saved.dir / PENDING
    _check_pending_target(path)
    if pid is False:
        path.unlink(missing_ok=True)
        return
    temporary = saved.dir / f'.{PENDING}.{secrets.token_hex(8)}.tmp'
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps({'pid': pid}))
            handle.flush()
            os.fsync(handle.fileno())
        _check_pending_target(path)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    directory = os.open(saved.dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def selected_repository(saved, explicit):
    if explicit is not None:
        store.require(store.REPOSITORY.fullmatch(explicit) and explicit.split('/')[1] not in ('.', '..'),
                      'invalid repository')
        return explicit
    project = saved.read()['project']
    return project['repository'] if project else None


def result(code, login, repository=None, **extra):
    value = {'schema': SCHEMA, 'code': code, 'login': login, **extra}
    if repository is not None:
        value['repository'] = setup.read_back(repository)[0]
    return value


def gh_prerequisite():
    program = shutil.which('gh')
    if program is None:
        return None, result(
            'login_gh_missing',
            None,
            next='Install the GitHub CLI from https://cli.github.com, then run `gh auth login`.',
        )
    token_vars = [name for name in TOKEN_VARIABLES if os.environ.get(name)]
    if token_vars:
        names = ', '.join(token_vars)
        noun = 'variables' if len(token_vars) > 1 else 'variable'
        return None, result(
            'login_token_environment',
            None,
            next=(
                f'gh is using the {names} environment {noun}; OpenWiz needs your own saved gh login. '
                f'Run `gh auth login`, then run OpenWiz with {names} unset.'
            ),
        )
    return program, None


def sign_in(args):
    saved = store.Store(args.state_dir)
    repository = selected_repository(saved, args.repository)
    program, blocked = gh_prerequisite()
    if blocked is not None:
        return blocked
    failure, login = setup.account()
    if failure is None:
        return result('login_reused', login, repository)
    if failure != 'identity_signed_out':
        return result(failure, None)
    if not args.yes:
        return result('login_needed', None, effects=[
            "Open GitHub's own browser sign-in through the GitHub CLI (gh auth login --web).",
            'Approve it in your browser with the one-time code gh shows. You paste no token.',
            'gh saves its own login for github.com on this host. OpenWiz stores no token.',
            'Run sign-in again with --yes to start.'])
    lock_path = saved.dir / '.github-login.lock'
    with saved.locked():
        try:
            lock = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        except OSError as error:
            if error.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):
                raise store.Refused('github login lock is unsafe') from None
            raise
    try:
        info = os.fstat(lock)
        _check_private_regular(info, 'github login lock is unsafe', exact_mode=True)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return result('login_in_progress', None)
        named = os.lstat(lock_path)
        store.require((named.st_dev, named.st_ino) == (info.st_dev, info.st_ino), 'github login lock changed')
        if pending(saved):
            return result('login_in_progress', None)
        failure, login = setup.account()
        if failure is None:
            mark_pending(saved, False)
            return result('login_reused', login, repository)
        mark_pending(saved, None)
        child = None
        try:
            child = subprocess.Popen([program, *SIGN_IN], stdin=sys.stdin, stdout=sys.stderr, stderr=sys.stderr)
            mark_pending(saved, child.pid)
            try:
                finished = child.wait(timeout=SIGN_IN_TIMEOUT)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                finished = None
        except OSError:
            finished = None
        finally:
            if child is None or child.poll() is not None:
                mark_pending(saved, False)
        failure, login = setup.account()
        if failure is None:
            return result('login_verified', login, repository)
        return result('login_unconfirmed' if finished == 0 else 'login_cancelled', None)
    finally:
        os.close(lock)


def skip_app(args):
    saved = store.Store(args.state_dir)
    project = saved.read()['project']
    store.require(project is not None, 'no repository is selected; save project settings first')
    repository = project['repository']
    _, blocked = gh_prerequisite()
    store.require(blocked is None, f"{blocked['code']}: {blocked['next']}" if blocked else '')
    code, login = setup.read_back(repository)
    store.require(code == 'identity_verified',
                  f'your personal GitHub login is not verified for {repository} ({code}); sign in, then try again')
    identity = {'selected': 'personal_login', 'app_choice': 'skip', 'acting_login': login,
                'repository': repository}
    request = {'repository': repository, 'acting_login': login, 'app_choice': 'skip'}
    effects = [f"Skip OpenWiz's GitHub App for {repository}: no App is registered, installed or marked verified.",
               f"Act on {repository} as your personal GitHub login {login}; the App stays missing (skipped).",
               "Save this choice in this host's owner-only OpenWiz state. Nothing is sent or created."]

    def current(value):
        return value.get('identity') == identity and (value['project'] or {}).get('repository') == repository
    if not args.yes:
        return saved.propose('connect_app', request, effects, 'Proposed: confirm with --yes --operation.', current)
    store.require(args.operation is not None, '--yes needs --operation from the preview')

    def change(value):
        store.require((value['project'] or {}).get('repository') == repository,
                      'the selected repository changed; preview it again')
        operation = saved.authorized(value, args.operation, 'connect_app', request, current)
        if operation['phase'] == 'applied':
            return dict(operation)
        store.require(operation['phase'] == 'proposed', 'that operation is not awaiting confirmation')
        if value.get('identity') != identity:
            value['identity'] = identity
            value['revision'] += 1
        operation['phase'] = 'applied'
        operation['reason'] = 'Saved. The App stays missing (skipped); run the setup check to verify your login.'
        return dict(operation)
    return saved.update(change)


def status(args):
    saved = store.Store(args.state_dir)
    repository = selected_repository(saved, args.repository)
    _, blocked = gh_prerequisite()
    if blocked is not None:
        return blocked
    failure, login = setup.account()
    return result(failure or 'login_signed_in', login, repository if failure is None else None)


def main():
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('status', 'sign-in', 'skip-app'):
        command = commands.add_parser(name)
        command.add_argument('--state-dir', help='absolute OpenWiz state directory (default: the store\'s)')
    for name in ('status', 'sign-in'):
        commands.choices[name].add_argument('--repository', help='OWNER/NAME (default: the selected project\'s)')
    commands.choices['sign-in'].add_argument('--yes', action='store_true')
    commands.choices['skip-app'].add_argument('--yes', action='store_true')
    commands.choices['skip-app'].add_argument('--operation')
    args = parser.parse_args()
    run = {'status': status, 'sign-in': sign_in, 'skip-app': skip_app}[args.command]
    print(json.dumps(run(args), sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except store.Refused as refusal:
        print(f'openwiz-github-login: refused: {refusal}', file=sys.stderr)
        sys.exit(5)
    except (OSError, ValueError):
        print('openwiz-github-login: refused: setup state or the GitHub read could not be completed safely',
              file=sys.stderr)
        sys.exit(5)
