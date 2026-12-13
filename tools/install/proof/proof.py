#!/usr/bin/env python3
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

CALL_SECONDS = 60
TOTAL_SECONDS = 600
DEFAULT_LIMIT = 1000
MAX_LIMIT = 100000
PUSH = {'ADMIN', 'MAINTAIN', 'WRITE'}
MARKER = '<!-- openwiz:status v1 -->'
REPO = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}')
VERDICT = re.compile(r'VERDICT: APPROVE at ([0-9a-f]{40})')
AUTHORS_ROW = re.compile(r'^\|\s*Record authors\s*\|(.*)\|\s*$', re.M)
LOGIN = re.compile(r'`([A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:\[bot\])?)`')
STARTED, STRONG = 1, 5
DESCRIPTION = ('Read back your own fleet merges from GitHub and print a card you can check. One read-only '
               'gh api graphql query of a repository you can push to; a full and a redacted card '
               '(contracts/proof.v1.md), saved owner-only under <state>/setup/proof/. Nothing is sent. '
               'Exit 0 cards printed, 1 read failed or not your repository, 2 bad arguments.')

REASONS = {
    'limit': 'the --limit was reached',
    'page': 'a later page could not be read',
    'budget': 'the time budget was spent',
    'pr-comments': 'a pull request has more comments than one read',
    'tickets': 'a pull request closes more tickets than one read',
    'ticket-comments': 'a ticket has more comments than one read',
    'authors': 'no record authors in docs/agents/fleet.md',
}
# The redacted card holds no path, so its reasons are path-free.
REDACTED_REASONS = dict(REASONS, authors='no record authors in the fleet settings')
# The status note's shape, as the agent status contract's reader takes it: each key once, these keys only.
NOTE_KEYS = ('agent', 'state', 'harness', 'model', 'skills', 'step', 'time', 'pr', 'preview')
NOTE_REQUIRED = NOTE_KEYS[:7]
NOTE_LONGEST = {'harness': 60, 'model': 60}
NOTE_STATE = re.compile(r'(working|asking|done|stopped)( \(([^()]{1,100})\))?')
NOTE_SKILL = r'[a-z0-9]+(?:-[a-z0-9]+)*@[0-9]+\.[0-9]+\.[0-9]+'
NOTE_SKILLS = re.compile(rf'{NOTE_SKILL}(?:, {NOTE_SKILL})*')
NOTE_TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z')
NOTE_PR = re.compile(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*')
NOTE_PREVIEW = re.compile(r'https://(?![^/:]*\.(?:local|internal|lan|localhost)(?:[:/]|$))'
                          r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}(?::[0-9]{1,5})?(?:/[^\s"<>?#@\\]*)?')
CONTROL = re.compile(r'[\x00-\x1f\x7f]')

QUERY = '''query($owner: String!, $name: String!, $cursor: String, $settings: Boolean!) {
  repository(owner: $owner, name: $name) {
    viewerPermission
    settings: object(expression: "HEAD:docs/agents/fleet.md") @include(if: $settings) { ... on Blob { text } }
    pullRequests(states: MERGED, first: 25, after: $cursor, orderBy: {field: CREATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title mergedAt headRefOid
        comments(last: 100) { totalCount nodes { author { login } body createdAt } }
        closingIssuesReferences(first: 10) {
          totalCount
          nodes {
            number
            parent { number }
            comments(first: 100) { totalCount nodes { author { login } body createdAt } }
          }
        }
      }
    }
  }
}'''


class Stop(Exception):
    pass


class Cut(Exception):
    pass


def parse_args(argv):
    parser = argparse.ArgumentParser(prog='proof.py', description=DESCRIPTION,
                                     epilog='Run: OPENWIZ_STATE_DIR=<state> python3 -I -B proof.py --repo '
                                            '<owner>/<repo> --state-dir <state>')
    parser.add_argument('--repo', required=True, help='<owner>/<repo>, a repository you can push to')
    parser.add_argument('--state-dir', help='absolute OpenWiz state directory (default: OPENWIZ_STATE_DIR)')
    parser.add_argument('--limit', default=str(DEFAULT_LIMIT),
                        help=f'read only the oldest N merged pull requests (default {DEFAULT_LIMIT})')
    args = parser.parse_args(argv)
    if not REPO.fullmatch(args.repo):
        parser.error('--repo must be <owner>/<repo>')
    if not re.fullmatch(r'[1-9][0-9]{0,5}', args.limit) or int(args.limit) > MAX_LIMIT:
        parser.error(f'--limit must be a whole number from 1 to {MAX_LIMIT}')
    args.limit = int(args.limit)
    state = args.state_dir or os.environ.get('OPENWIZ_STATE_DIR', '')
    if not state or not Path(state).is_absolute() or '..' in Path(state).parts:
        parser.error('give an absolute --state-dir or OPENWIZ_STATE_DIR')
    args.state = Path(state)
    return args


def read_page(gh, owner, name, cursor, deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise Stop(REASONS['budget'])
    command = ['gh', 'api', 'graphql', '-f', f'query={QUERY}', '-f', f'owner={owner}', '-f', f'name={name}',
               '-F', f'settings={"false" if cursor else "true"}']
    if cursor:
        command += ['-f', f'cursor={cursor}']
    command[0] = gh
    env = dict(os.environ, GH_PROMPT_DISABLED='1', GH_NO_UPDATE_NOTIFIER='1', NO_COLOR='1')
    try:
        run = subprocess.run(command, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
                             timeout=min(CALL_SECONDS, left))
    except subprocess.TimeoutExpired:
        raise Stop('gh timed out') from None
    if run.returncode != 0:
        last = (run.stderr.strip().splitlines() or ['no message'])[-1][:200]
        raise Stop(f'gh exited {run.returncode}: {last}')
    try:
        body = json.loads(run.stdout)
        repository = body['data']['repository']
    except (ValueError, KeyError, TypeError):
        raise Stop('gh printed no readable answer') from None
    if body.get('errors'):
        raise Stop('GitHub answered with errors')
    return repository


def record_authors(settings):
    text = settings.get('text') if isinstance(settings, dict) else None
    if not isinstance(text, str):
        return set()
    section = text.split('\n## GitHub identity', 1)
    if len(section) < 2:
        return set()
    body = section[1].split('\n## ', 1)[0]
    row = AUTHORS_ROW.search(body)
    return {login.lower() for login in LOGIN.findall(row.group(1))} if row else set()


def obj(value):
    return value if isinstance(value, dict) else {}


def items(value):
    return value if isinstance(value, list) else []


def by(nodes, authors):
    for node in items(nodes):
        login = obj(obj(node).get('author')).get('login')
        if isinstance(login, str) and login.lower() in authors and isinstance(node.get('body'), str):
            yield node


def note_fields(body):
    """A status note's fields, or None when the contract's reader would show it as unknown."""
    lines = body.replace('\r\n', '\n').split('\n')
    if lines[0] != MARKER:
        return None
    fields = {}
    for line in lines[1:]:
        key, sep, value = line.partition(': ')
        if not sep or key in fields or key not in NOTE_KEYS:
            return None
        if not value or CONTROL.search(value) or len(value) > NOTE_LONGEST.get(key, 300):
            return None
        fields[key] = value
    if any(key not in fields for key in NOTE_REQUIRED):
        return None
    state = NOTE_STATE.fullmatch(fields['state'])
    if fields['agent'] not in ('builder', 'reviewer', 'fleet') or not state or (
            state.group(2) and not fields['state'].startswith('stopped')):
        return None
    if not NOTE_SKILLS.fullmatch(fields['skills']) or not NOTE_TIME.fullmatch(fields['time']):
        return None
    if 'pr' in fields and not NOTE_PR.fullmatch(fields['pr']):
        return None
    if 'preview' in fields and not NOTE_PREVIEW.fullmatch(fields['preview']):
        return None
    return fields


def builder_note(body):
    fields = note_fields(body)
    return fields is not None and fields['agent'] == 'builder'


def by_merge(stamp, merged):
    at = when(stamp)
    return at is not None and merged is not None and at <= merged


def cut(connection):
    connection = obj(connection)
    total = connection.get('totalCount')
    return isinstance(total, int) and total > len(items(connection.get('nodes')))


def judge(pr, authors):
    """(start, review, ticket, start exact, review exact) for a fleet merge, None otherwise; Cut when unknown.

    Evidence counts only when it was there by the merge. The earliest review is exact only when every
    comment was read (the read keeps the last 100), and the earliest start only when every ticket, and
    every comment of a ticket without a note, was read."""
    head = pr.get('headRefOid') or ''
    merged = when(pr.get('mergedAt'))
    comments = obj(pr.get('comments'))
    approvals = [c['createdAt'] for c in by(comments.get('nodes'), authors)
                 if (m := VERDICT.fullmatch(c['body'].split('\n', 1)[0].strip())) and m.group(1) == head
                 and by_merge(c.get('createdAt'), merged)]
    if not approvals and cut(comments):
        raise Cut('pr-comments')
    issues = obj(pr.get('closingIssuesReferences'))
    found, unread = None, False
    for issue in items(issues.get('nodes')):
        if not obj(issue).get('parent'):
            continue
        notes = obj(issue.get('comments'))
        starts = [c['createdAt'] for c in by(notes.get('nodes'), authors)
                  if builder_note(c['body']) and by_merge(c.get('createdAt'), merged)]
        if starts:
            if found is None or min(starts) < found[0]:
                found = (min(starts), issue.get('number'))
        elif cut(notes):
            unread = True
    if found is None and cut(issues):
        raise Cut('tickets')
    if found is None and unread:
        raise Cut('ticket-comments')
    if not approvals or found is None:
        return None
    return found[0], min(approvals), found[1], not (unread or cut(issues)), not cut(comments)


def collect(gh, repo, limit):
    owner, name = repo.split('/')
    deadline = time.monotonic() + TOTAL_SECONDS
    seen, merges, reasons = set(), [], []
    authors, cursor, first = set(), None, True
    while True:
        try:
            repository = read_page(gh, owner, name, cursor, deadline)
        except Stop as stop:
            if first:
                raise
            reasons.append('budget' if str(stop) == REASONS['budget'] else 'page')
            break
        pulls = repository.get('pullRequests') if isinstance(repository, dict) else None
        readable = isinstance(pulls, dict) and isinstance(pulls.get('nodes'), list) and isinstance(
            pulls.get('pageInfo'), dict)
        if first:
            if not isinstance(repository, dict):
                raise Stop(f'cannot read {repo}')
            if repository.get('viewerPermission') not in PUSH:
                raise Stop(f'the signed-in login cannot push to {repo}; counted nothing')
            if not readable:
                raise Stop(f'cannot read the merged pull requests of {repo}')
            authors = record_authors(repository.get('settings'))
            if not authors:
                reasons.append('authors')
            first = False
        elif not readable:
            reasons.append('page')
            break
        for pr in pulls['nodes']:
            if not isinstance(pr, dict) or pr.get('number') in seen:
                continue
            if len(seen) >= limit:
                reasons.append('limit')
                break
            seen.add(pr.get('number'))
            if not authors:
                continue
            try:
                result = judge(pr, authors)
            except Cut as unknown:
                reasons.append(unknown.args[0])
                continue
            if result:
                merges.append({'number': pr['number'], 'merged': pr['mergedAt'], 'start': result[0],
                               'review': result[1], 'ticket': result[2], 'start exact': result[3],
                               'review exact': result[4], 'merged exact': True})
        page = pulls['pageInfo']
        if 'limit' in reasons or not page.get('hasNextPage'):
            break
        if len(seen) >= limit:
            reasons.append('limit')
            break
        cursor = page.get('endCursor')
        if not isinstance(cursor, str) or not cursor:
            reasons.append('page')
            break
    return merges, len(seen), list(dict.fromkeys(reasons))


def install_time(state):
    folder = state / 'setup'
    try:
        times = [p.lstat().st_mtime for p in folder.iterdir() if p.name != 'proof' and stat.S_ISREG(p.lstat().st_mode)]
    except OSError:
        return None
    return datetime.fromtimestamp(min(times), timezone.utc) if times else None


def when(text):
    try:
        return datetime.strptime(text, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def days(start, end):
    return str(int((end - start).total_seconds() // 86400)) if start and end and end >= start else 'unknown'


def strength(count):
    return 'strong' if count >= STRONG else 'started' if count >= STARTED else 'none'


def tally(count, reasons, words):
    why = f' ({"; ".join(words[key] for key in reasons)})' if reasons else ''
    if not reasons:
        return str(count), strength(count)
    if count:
        return f'at least {count}{why}', f'at least {strength(count)}'
    return f'unknown{why}', 'unknown'


def cards(repo, state, merges, read, reasons):
    """The full and redacted cards. A first event is exact only when the whole read was complete (an unread or
    undecided pull request could hold an earlier one) and every counted merge's own value is exact; otherwise
    the earliest one read is an upper bound, printed `at or before`, and its days are unknown."""
    total, level = tally(len(merges), reasons, REASONS)
    shown, _ = tally(len(merges), reasons, REDACTED_REASONS)
    status = f'{"incomplete" if reasons else "complete"} ({read} merged pull requests read)'
    install = install_time(state)
    first = {key: min(merges, key=lambda m: (m[key], m['number'])) if merges else None
             for key in ('start', 'review', 'merged')}
    exact = {key: not reasons and all(m[f'{key} exact'] for m in merges) for key in first}

    def line(key, label):
        if not merges:
            return 'unknown'
        bound = '' if exact[key] else 'at or before '
        return f'{bound}{first[key][key]} ({label}{first[key]["ticket" if key == "start" else "number"]})'
    full = [f'OpenWiz proof v1: {repo}',
            f'install: {install.strftime("%Y-%m-%d") if install else "unknown"}',
            f'first start: {line("start", "ticket #")}', f'first review: {line("review", "#")}',
            f'first merge: {line("merged", "#")}', f'fleet merges: {total}', f'read: {status}',
            f'strength: {level}',
            f'check it: gh pr view {first["merged"]["number"]} --repo {repo}' if merges
            else f'check it: gh pr list --repo {repo} --state merged']
    merged = when(first['merged']['merged']) if merges and exact['merged'] else None
    start = when(first['start']['start']) if merges and exact['start'] else None
    redacted = ['OpenWiz proof v1 (redacted)', f'fleet merges: {shown}',
                f'read: {"incomplete" if reasons else "complete"}', f'strength: {level}',
                f'days from install to first merge: {days(install, merged)}',
                f'days from first start to first merge: {days(start, merged)}']
    return '\n'.join(full) + '\n', '\n'.join(redacted) + '\n'


def owner_folder(state):
    folder = state / 'setup' / 'proof'
    for path in (state, state / 'setup', folder):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise Stop(f'{path} must be a real folder')
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if stat.S_IMODE(folder.lstat().st_mode) != 0o700:
        folder.chmod(0o700)
    return folder


def save(folder, files):
    """Publish every card or none: each is staged, the saved ones are kept as hard links, and a failed rename
    puts back the cards already replaced, so a failure leaves the previous set as it was."""
    staged, kept, done = [], {}, []
    try:
        for name, text in files.items():
            temporary = folder / f'.{name}.{os.getpid()}.tmp'
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            staged.append((temporary, folder / name))
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
        for _, final in staged:
            try:
                regular = stat.S_ISREG(final.lstat().st_mode)
            except FileNotFoundError:
                continue
            if regular:
                backup = folder / f'.{final.name}.{os.getpid()}.old'
                os.link(final, backup, follow_symlinks=False)
                kept[final] = backup
        try:
            for temporary, final in staged:
                os.replace(temporary, final)
                done.append(final)
        except OSError:
            for final in reversed(done):
                if final in kept:
                    os.replace(kept.pop(final), final)
                else:
                    final.unlink()
            raise
    finally:
        for path in [temporary for temporary, _ in staged] + list(kept.values()):
            if os.path.lexists(path):
                path.unlink()


def main(argv=None):
    try:
        args = parse_args(argv)
    except SystemExit as exit_:
        return 0 if exit_.code == 0 else 2
    gh = shutil.which('gh')
    try:
        if gh is None:
            raise Stop('gh is not installed or not on PATH')
        merges, read, reasons = collect(gh, args.repo, args.limit)
        full, redacted = cards(args.repo, args.state, merges, read, reasons)
        folder = owner_folder(args.state)
        save(folder, {'card.txt': full, 'redacted.txt': redacted})
    except Stop as stop:
        print(f'proof: read failed or not saved: {stop}. Any saved cards were kept.', file=sys.stderr)
        return 1
    except OSError as error:
        print(f'proof: could not save the cards ({error.strerror}). Any saved cards were kept.', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('proof: interrupted. Any saved cards were kept.', file=sys.stderr)
        return 1
    print(full)
    print(redacted, end='')
    print(f'\nSaved owner-only in {folder}.', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
