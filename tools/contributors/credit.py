#!/usr/bin/env python3
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True

SCHEMA = 'openwiz.contributions.v1'
REPO_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+$')
LOGIN_RE = re.compile(r'^(?=.{1,39}$)[A-Za-z0-9]+(-[A-Za-z0-9]+)*$')
UTC_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$')
BRANCH_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$')
THANKS_RE = re.compile(r'^[^\r\n]*\S, with thanks to @(?=[A-Za-z0-9-]{1,39}\.)[A-Za-z0-9]+(-[A-Za-z0-9]+)*\.$')
ROW_RE = re.compile(
    r'^\| @([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*) \| '
    r'\[([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+)#([1-9][0-9]*)\]\(https://github\.com/\2/pull/\3\) \| '
    r'\[([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+)#([1-9][0-9]*)\]\(https://github\.com/\4/pull/\5\) \|$'
)
META_RE = re.compile(
    r'^<!-- openwiz:credit ([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*) '
    r'first=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z) '
    r'latest=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z) -->$'
)
KINDS = frozenset(('added', 'changed', 'fixed', 'removed', 'security'))
HEADER_LINE = '| Contributor | First merged contribution | Latest merged contribution |'
SEP_LINE = '| --- | --- | --- |'
NEEDED = frozenset((
    'schema', 'kind', 'pull_request', 'login', 'merged', 'merged_at',
    'repository_in_public_scope', 'author_is_record_author', 'head_is_fleet_branch',
    'credit_ticket', 'changelog_kind', 'summary',
))
DEFAULT_PREAMBLE = (
    '# Contributors\n\nHuman contributors whose pull requests merged into public OpenWiz repositories '
    'are credited below under [the contributions contract](contracts/contributions.v1.md). '
    'Each login links to its first and latest merged contributions.\n\n'
)


class UsageError(ValueError):
    pass


class CreditError(RuntimeError):
    pass


def unique_pairs(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise UsageError('duplicate JSON key')
    return out


def parse_utc(value, err_cls, label):
    if not isinstance(value, str) or not UTC_RE.fullmatch(value):
        raise err_cls(f'invalid {label} timestamp')
    try:
        datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError as err:
        raise err_cls(f'invalid {label} calendar date') from err
    return value


def same_pr(a, b):
    return a['repository'].casefold() == b['repository'].casefold() and a['number'] == b['number']


def order_key(merged_at, pr):
    return (merged_at, pr['repository'].casefold(), pr['number'])


def validate_record(raw_text):
    try:
        rec = json.loads(raw_text, object_pairs_hook=unique_pairs)
    except (ValueError, RecursionError) as err:
        raise UsageError('invalid JSON input') from err
    if not isinstance(rec, dict) or rec.keys() != NEEDED:
        raise UsageError('invalid record fields')
    pr = rec['pull_request']
    if (rec['schema'] != SCHEMA or rec['kind'] != 'merge_credit'
            or not isinstance(pr, dict) or pr.keys() != {'repository', 'number'}
            or not isinstance(pr['repository'], str) or not REPO_RE.fullmatch(pr['repository'])
            or type(pr['number']) is not int or pr['number'] < 1
            or not isinstance(rec['login'], str) or not LOGIN_RE.fullmatch(rec['login'])
            or rec['merged'] is not True or rec['repository_in_public_scope'] is not True
            or rec['author_is_record_author'] is not False or rec['head_is_fleet_branch'] is not False
            or type(rec['credit_ticket']) is not int or rec['credit_ticket'] < 1
            or rec['changelog_kind'] not in KINDS):
        raise UsageError('record failed contribution credit eligibility rules')
    parse_utc(rec['merged_at'], UsageError, 'merged_at')
    summary = rec['summary']
    if (not isinstance(summary, str) or not summary.strip() or summary != summary.strip()
            or summary.splitlines() != [summary] or any(ord(c) < 32 or ord(c) == 127 for c in summary)
            or summary.startswith(('#', '- ', '* ', '>'))):
        raise UsageError('invalid summary sentence')
    base = summary[:-1].rstrip() if summary.endswith('.') else summary
    thanks_line = f"{base}, with thanks to @{rec['login']}."
    if not THANKS_RE.fullmatch(thanks_line):
        raise UsageError('thanks line failed contract format')
    return rec, thanks_line


def render_row(row):
    f, l = row['first'], row['latest']
    return (f"| @{row['login']} | [{f['repository']}#{f['number']}](https://github.com/{f['repository']}/pull/{f['number']}) "
            f"| [{l['repository']}#{l['number']}](https://github.com/{l['repository']}/pull/{l['number']}) |")


def render_meta(row):
    return f"<!-- openwiz:credit {row['login']} first={row['first_at']} latest={row['latest_at']} -->"


def parse_contributors(text):
    lines = text.splitlines()
    if HEADER_LINE not in lines:
        raise CreditError('CONTRIBUTORS.md is missing its table header')
    idx = lines.index(HEADER_LINE)
    if idx + 1 >= len(lines) or lines[idx + 1] != SEP_LINE:
        raise CreditError('CONTRIBUTORS.md is missing its table separator')
    preamble = '\n'.join(lines[:idx]) + ('\n' if idx else '')
    rows, by_login, meta_seen, in_meta = [], {}, set(), False
    for line in lines[idx + 2:]:
        if not line.strip():
            if rows:
                in_meta = True
            continue
        m = META_RE.fullmatch(line)
        if m:
            in_meta = True
            key = m.group(1).casefold()
            row = by_login.get(key)
            if row is None or key in meta_seen or not LOGIN_RE.fullmatch(m.group(1)):
                raise CreditError('CONTRIBUTORS.md has an orphan, duplicate, or invalid credit metadata line')
            first_at = parse_utc(m.group(2), CreditError, 'first merged_at')
            latest_at = parse_utc(m.group(3), CreditError, 'latest merged_at')
            if order_key(first_at, row['first']) > order_key(latest_at, row['latest']):
                raise CreditError('CONTRIBUTORS.md has inverted first and latest merge times')
            if same_pr(row['first'], row['latest']) and first_at != latest_at:
                raise CreditError('CONTRIBUTORS.md has mismatched merge times for a single pull request')
            meta_seen.add(key)
            row['first_at'], row['latest_at'] = first_at, latest_at
            continue
        if in_meta:
            raise CreditError('CONTRIBUTORS.md has unexpected content after contributor table')
        m = ROW_RE.fullmatch(line)
        if not m or not LOGIN_RE.fullmatch(m.group(1)) or m.group(1).casefold() in by_login:
            raise CreditError('CONTRIBUTORS.md has a malformed or duplicate contributor row')
        row = {
            'login': m.group(1),
            'first': {'repository': m.group(2), 'number': int(m.group(3))},
            'latest': {'repository': m.group(4), 'number': int(m.group(5))},
            'first_at': None,
            'latest_at': None,
        }
        by_login[m.group(1).casefold()] = row
        rows.append(row)
    return preamble, rows


def update_contributors(existing_text, login, pr, merged_at):
    preamble, rows = (DEFAULT_PREAMBLE, []) if existing_text is None else parse_contributors(existing_text)
    target = next((r for r in rows if r['login'].casefold() == login.casefold()), None)
    if target is not None:
        if target['first_at'] is None or target['latest_at'] is None:
            raise CreditError('existing contributor row is missing merge timestamps')
        if same_pr(pr, target['first']) and merged_at != target['first_at']:
            raise CreditError('conflicting merged_at for existing first pull request')
        if same_pr(pr, target['latest']) and merged_at != target['latest_at']:
            raise CreditError('conflicting merged_at for existing latest pull request')
        in_key = order_key(merged_at, pr)
        if in_key < order_key(target['first_at'], target['first']):
            target['first'], target['first_at'] = dict(pr), merged_at
        if in_key > order_key(target['latest_at'], target['latest']):
            target['latest'], target['latest_at'], target['login'] = dict(pr), merged_at, login
        elif same_pr(pr, target['latest']):
            target['login'] = login
    else:
        target = {'login': login, 'first': dict(pr), 'latest': dict(pr), 'first_at': merged_at, 'latest_at': merged_at}
        rows.append(target)
    lines = [HEADER_LINE, SEP_LINE] + [render_row(r) for r in rows]
    meta = [render_meta(r) for r in rows if r['first_at'] is not None]
    if meta:
        lines.extend(['', *meta])
    return preamble + '\n'.join(lines) + '\n', target


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix='.credit-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except OSError as err:
        Path(tmp_name).unlink(missing_ok=True)
        raise CreditError(f'could not write {path.name}') from err


def local_git(repo, *args):
    try:
        proc = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as err:
        raise CreditError('local git command failed') from err
    if proc.returncode != 0:
        raise CreditError(f'git {args[0]} failed')
    return proc.stdout.strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Credit a merged contribution.')
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--input', type=Path)
    parser.add_argument('--branch')
    parser.add_argument('--commit', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    try:
        args = parser.parse_args(argv)
        raw = args.input.read_text(encoding='utf-8') if args.input else sys.stdin.read()
        rec, thanks_line = validate_record(raw)
        branch = args.branch or f"credit/{rec['credit_ticket']}-{rec['login'].lower()}"
        if not BRANCH_RE.fullmatch(branch):
            raise UsageError('invalid credit branch name')
    except (SystemExit, OSError, UnicodeError, UsageError) as err:
        if isinstance(err, SystemExit):
            return 2 if err.code else 0
        print(f'credit: {err}', file=sys.stderr)
        return 2

    repo = args.repo.resolve()
    contributors_path, change_rel = repo / 'CONTRIBUTORS.md', f"changes/{rec['credit_ticket']}.md"
    change_path, change_text = repo / change_rel, f"kind: {rec['changelog_kind']}\n\n{thanks_line}\n"
    try:
        existing_contrib = contributors_path.read_text(encoding='utf-8') if contributors_path.exists() else None
        new_contrib, row = update_contributors(existing_contrib, rec['login'], rec['pull_request'], rec['merged_at'])
        if change_path.exists() and change_path.read_text(encoding='utf-8') != change_text:
            raise CreditError(f'{change_rel} already exists with different content')
        if args.commit and not args.dry_run:
            if local_git(repo, 'rev-parse', '--is-inside-work-tree') != 'true' or local_git(repo, 'status', '--porcelain'):
                raise CreditError('target is not a clean git work tree')
        commit_sha = None
        if not args.dry_run:
            if args.commit and local_git(repo, 'rev-parse', '--abbrev-ref', 'HEAD') != branch:
                local_git(repo, 'checkout', '-b', branch)
            atomic_write(change_path, change_text)
            atomic_write(contributors_path, new_contrib)
            if args.commit:
                local_git(repo, 'add', '--', 'CONTRIBUTORS.md', change_rel)
                local_git(repo, 'commit', '-m', f"Credit @{rec['login']} for {rec['pull_request']['repository']}#{rec['pull_request']['number']}")
                commit_sha = local_git(repo, 'rev-parse', 'HEAD')
    except (OSError, UnicodeError, CreditError) as err:
        print(f'credit: {err}', file=sys.stderr)
        return 1

    pr = rec['pull_request']
    result = {
        'schema': SCHEMA,
        'contributor_row': {'schema': SCHEMA, 'kind': 'contributor_row', 'login': row['login'], 'first': row['first'], 'latest': row['latest']},
        'changelog_thanks': {'schema': SCHEMA, 'kind': 'changelog_thanks', 'line': thanks_line},
        'credit_ticket': rec['credit_ticket'],
        'files': ['CONTRIBUTORS.md', change_rel],
        'dry_run': args.dry_run,
        'commit': commit_sha,
        'pull_request_draft': {
            'branch': branch,
            'title': f"Credit @{rec['login']} for {pr['repository']}#{pr['number']}",
            'body': f"Closes #{rec['credit_ticket']}\n\nCredits @{rec['login']} for merged contribution [{pr['repository']}#{pr['number']}](https://github.com/{pr['repository']}/pull/{pr['number']}) in CONTRIBUTORS.md and {change_rel}.\n",
            'closes': f"#{rec['credit_ticket']}",
            'review_required': True,
            'merged': False,
        },
    }
    sys.stdout.write(json.dumps(result, ensure_ascii=True) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
