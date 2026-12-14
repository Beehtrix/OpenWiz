#!/usr/bin/env python3
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOL = HERE / 'proof.py'
REPO = 'example-owner/site'
BOT = 'fleet-bot'
FLEET_MD = ('# Fleet\n\n## GitHub identity\n\n| Setting | Value |\n| --- | --- |\n'
            '| Record authors | `fleet-bot`, `example-owner` |\n')
NOTE = ('<!-- openwiz:status v1 -->\nagent: builder\nstate: done\nharness: Claude Code\nmodel: Opus 5.5 Medium\n'
        'skills: build-ticket@0.3.0\nstep: opened the pull request\ntime: 2030-01-01T08:00:00Z\n'
        'pr: https://github.com/example-owner/site/pull/101')
TITLES = ('Add the pantry export', 'Refuse a full disk', 'Show the recipe count', 'Fix a typo by hand')


def sha(n):
    return f'{n:040x}'


def comment(login, body, at):
    return {'author': {'login': login}, 'body': body, 'createdAt': at, 'lastEditedAt': None}


def fleet_pr(number, day, **change):
    ticket = number - 50
    head = sha(number)
    pr = {
        'number': number, 'title': TITLES[number - 101], 'mergedAt': f'2030-01-{day:02d}T12:00:00Z',
        'headRefOid': head,
        'comments': {'totalCount': 1, 'nodes': [
            comment(BOT, f'VERDICT: APPROVE at {head}\n\nFull review.', f'2030-01-{day:02d}T11:00:00Z')]},
        'closingIssuesReferences': {'totalCount': 1, 'nodes': [{
            'number': ticket, 'parent': {'number': 40},
            'comments': {'totalCount': 1, 'nodes': [
                comment(BOT, NOTE, f'2030-01-{day:02d}T09:00:00Z')]}}]},
    }
    for key, value in change.items():
        pr[key] = value
    return pr


def hand_made():
    return {'number': 104, 'title': TITLES[3], 'mergedAt': '2030-01-09T12:00:00Z', 'headRefOid': sha(104),
            'comments': {'totalCount': 0, 'nodes': []},
            'closingIssuesReferences': {'totalCount': 0, 'nodes': []}}


def page(nodes, permission='ADMIN', more=False, cursor=None, fleet_md=FLEET_MD):
    repository = {'viewerPermission': permission,
                  'pullRequests': {'pageInfo': {'hasNextPage': more, 'endCursor': cursor}, 'nodes': nodes}}
    repository['settings'] = None if fleet_md is None else {'text': fleet_md}
    return {'data': {'repository': repository}}


FAKE_GH = r'''
import json, os, sys, time
here = os.environ['FAKE_GH_DIR']
with open(os.path.join(here, 'log.jsonl'), 'a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\n')
cursor = next((a.split('=', 1)[1] for a in sys.argv if a.startswith('cursor=')), '')
name = 'page-' + (cursor or 'first')
if os.path.exists(os.path.join(here, name + '.sleep')):
    time.sleep(5)
if os.path.exists(os.path.join(here, name + '.fail')):
    sys.stderr.write('HTTP 502: synthetic failure\n')
    sys.exit(1)
with open(os.path.join(here, name + '.json')) as f:
    sys.stdout.write(f.read())
'''


class Proof(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='proof-test-'))
        self.fake = self.tmp / 'fake'
        self.fake.mkdir()
        gh = self.fake / 'gh'
        gh.write_text(f'#!{sys.executable}\n{FAKE_GH}', encoding='utf-8')
        gh.chmod(0o755)
        self.state = self.tmp / 'state'
        (self.state / 'setup').mkdir(parents=True)
        os.utime(self._touch(self.state / 'setup' / 'setup.json'), (1893456000, 1893456000))

    def tearDown(self):
        subprocess.run(['rm', '-rf', str(self.tmp)], check=False)

    def _touch(self, path):
        path.write_text('{}', encoding='utf-8')
        return path

    def pages(self, *pages):
        for index, body in enumerate(pages):
            name = 'first' if index == 0 else f'c{index}'
            (self.fake / f'page-{name}.json').write_text(json.dumps(body), encoding='utf-8')

    def run_tool(self, *args, repo=REPO):
        env = dict(os.environ, PATH=f'{self.fake}:/usr/bin:/bin', FAKE_GH_DIR=str(self.fake))
        env.pop('OPENWIZ_STATE_DIR', None)
        command = [sys.executable, '-I', '-B', str(TOOL), '--repo', repo, '--state-dir', str(self.state), *args]
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)

    def calls(self):
        log = self.fake / 'log.jsonl'
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def cards(self):
        folder = self.state / 'setup' / 'proof'
        return (folder / 'card.txt').read_text(), (folder / 'redacted.txt').read_text()

    def standard(self):
        self.pages(page([fleet_pr(101, 3), fleet_pr(102, 5)], more=True, cursor='c1'),
                   page([fleet_pr(103, 7), hand_made()]))

    def test_three_fleet_merges_and_one_hand_made(self):
        self.standard()
        run = self.run_tool()
        self.assertEqual(run.returncode, 0, run.stderr)
        full, redacted = self.cards()
        self.assertIn(full, run.stdout)
        self.assertIn(redacted, run.stdout)
        for line in ('fleet merges: 3', 'read: complete (4 merged pull requests read)',
                     'install: 2030-01-01', 'first start: 2030-01-03T09:00:00Z (ticket #51)',
                     'first review: 2030-01-03T11:00:00Z (#101)', 'first merge: 2030-01-03T12:00:00Z (#101)',
                     'strength: started', f'check it: gh pr view 101 --repo {REPO}'):
            self.assertIn(line + '\n', full)
        self.assertNotIn('#104', full)
        self.assertIn('fleet merges: 3\n', redacted)
        self.assertIn('days from install to first merge: 2\n', redacted)

    def test_only_one_read_only_graphql_request_shape(self):
        self.standard()
        self.assertEqual(self.run_tool().returncode, 0)
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        queries = set()
        for argv in calls:
            self.assertEqual(argv[:2], ['api', 'graphql'])
            queries.add(next(a for a in argv if a.startswith('query=')))
        self.assertEqual(len(queries), 1)
        query = queries.pop()
        self.assertNotIn('mutation', query)
        self.assertIn('pullRequests(states: MERGED, first: 25, after: $cursor, '
                      'orderBy: {field: CREATED_AT, direction: ASC})', query)
        self.assertIn('cursor=c1', calls[1])
        self.assertIn(f'owner={REPO.split("/")[0]}', calls[0])

    def test_each_of_the_four_rules_is_required(self):
        head = sha(103)
        misses = {
            'no spec parent': {'closingIssuesReferences': {'totalCount': 1, 'nodes': [{
                'number': 53, 'parent': None, 'comments': {'totalCount': 1, 'nodes': [
                    comment(BOT, NOTE, '2030-01-07T09:00:00Z')]}}]}},
            'note by someone else': {'closingIssuesReferences': {'totalCount': 1, 'nodes': [{
                'number': 53, 'parent': {'number': 40}, 'comments': {'totalCount': 1, 'nodes': [
                    comment('passer-by', NOTE, '2030-01-07T09:00:00Z')]}}]}},
            'reviewer note only': {'closingIssuesReferences': {'totalCount': 1, 'nodes': [{
                'number': 53, 'parent': {'number': 40}, 'comments': {'totalCount': 1, 'nodes': [
                    comment(BOT, NOTE.replace('builder', 'reviewer'), '2030-01-07T09:00:00Z')]}}]}},
            'verdict by someone else': {'comments': {'totalCount': 1, 'nodes': [
                comment('passer-by', f'VERDICT: APPROVE at {head}', '2030-01-07T11:00:00Z')]}},
            'verdict changes': {'comments': {'totalCount': 1, 'nodes': [
                comment(BOT, f'VERDICT: CHANGES at {head}', '2030-01-07T11:00:00Z')]}},
            'verdict at an older head': {'headRefOid': sha(999)},
            'verdict at a short head': {'comments': {'totalCount': 1, 'nodes': [
                comment(BOT, f'VERDICT: APPROVE at {head[:12]}', '2030-01-07T11:00:00Z')]}},
        }
        for name, change in misses.items():
            with self.subTest(name):
                self.pages(page([fleet_pr(101, 3), fleet_pr(102, 5), fleet_pr(103, 7, **change)]))
                run = self.run_tool()
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn('fleet merges: 2\n', self.cards()[0])

    def test_duplicates_count_once(self):
        twice = fleet_pr(101, 3)
        twice['comments']['nodes'] *= 2
        twice['closingIssuesReferences']['nodes'] *= 2
        twice['comments']['nodes'] += [{'author': None}, {'author': {'login': BOT}, 'body': 'VERDICT: APPROVE at x'}]
        self.pages(page([twice, fleet_pr(102, 5)], more=True, cursor='c1'), page([fleet_pr(101, 3)]))
        run = self.run_tool()
        self.assertIn('fleet merges: 2\n', run.stdout)
        self.assertIn('read: complete (2 merged pull requests read)', run.stdout)

    def test_not_the_users_repository_counts_nothing(self):
        for permission in ('READ', 'TRIAGE', None):
            with self.subTest(permission):
                self.pages(page([fleet_pr(101, 3)], permission=permission))
                run = self.run_tool()
                self.assertEqual(run.returncode, 1)
                self.assertIn('cannot push', run.stderr)
                self.assertNotIn('fleet merges', run.stdout)
                self.assertFalse((self.state / 'setup' / 'proof').exists())
        self.pages({'data': {'repository': None}})
        self.assertEqual(self.run_tool().returncode, 1)

    def test_incomplete_read_is_never_zero(self):
        cases = {
            'later page failed': ([page([fleet_pr(101, 3), fleet_pr(102, 5)], more=True, cursor='c1')],
                                  'page-c1.fail', 'at least 2', 'a later page could not be read'),
            'none counted yet': ([page([hand_made()], more=True, cursor='c1')], 'page-c1.fail',
                                 'unknown', 'a later page could not be read'),
            'comments cut': ([page([fleet_pr(101, 3, comments={'totalCount': 101, 'nodes': []})])], None,
                             'unknown', 'a pull request has more comments than one read'),
            'tickets cut': ([page([fleet_pr(101, 3, closingIssuesReferences={'totalCount': 11, 'nodes': []})])],
                            None, 'unknown', 'a pull request closes more tickets than one read'),
            'no record authors': ([page([fleet_pr(101, 3)], fleet_md=None)], None, 'unknown',
                                  'no record authors in docs/agents/fleet.md'),
        }
        for name, (pages, fail, count, reason) in cases.items():
            with self.subTest(name):
                for old in self.fake.glob('page-*'):
                    old.unlink()
                self.pages(*pages)
                if fail:
                    (self.fake / fail).touch()
                run = self.run_tool()
                self.assertEqual(run.returncode, 0, run.stderr)
                full, redacted = self.cards()
                self.assertIn(f'fleet merges: {count} ({reason})\n', full)
                shown = reason.replace('docs/agents/fleet.md', 'the fleet settings')
                self.assertIn(f'fleet merges: {count} ({shown})\n', redacted)
                for card in (full, redacted):
                    self.assertNotRegex(card, r'fleet merges: 0\b')
                    self.assertIn('read: incomplete', card)

    def test_complete_read_of_no_fleet_merges_prints_zero(self):
        self.pages(page([hand_made()]))
        run = self.run_tool()
        self.assertEqual(run.returncode, 0)
        self.assertIn('fleet merges: 0\n', run.stdout)
        self.assertIn('strength: none\n', run.stdout)
        self.pages(page([]))
        self.assertIn('fleet merges: 0\n', self.run_tool().stdout)

    def test_limit_reads_only_the_oldest(self):
        self.standard()
        run = self.run_tool('--limit', '1')
        self.assertEqual(run.returncode, 0)
        self.assertEqual(len(self.calls()), 1)
        self.assertIn('fleet merges: at least 1 (the --limit was reached)\n', run.stdout)
        self.assertIn('read: incomplete (1 merged pull requests read)', run.stdout)

    def test_redacted_card_holds_nothing_identifying(self):
        self.standard()
        self.run_tool()
        redacted = self.cards()[1]
        forbidden = [REPO, 'example-owner', 'site', BOT, *TITLES, '/', str(self.state), '#', 'gh ']
        forbidden += [str(n) for n in (40, 51, 52, 53, 101, 102, 103, 104)]
        for word in forbidden:
            self.assertNotIn(word, redacted)
        allowed = {'OpenWiz proof v1 (redacted)', 'fleet merges', 'read', 'strength',
                   'days from install to first merge', 'days from first start to first merge'}
        for line in redacted.splitlines():
            key, _, value = line.partition(': ')
            self.assertIn(key, allowed)
            self.assertRegex(value, r'^([0-9]+|at least [0-9]+|unknown|complete|incomplete|none|started|strong'
                             r'|at least started|at least strong)?( \([a-z -]+\))?$')

    def test_cards_are_owner_only_and_nothing_is_sent(self):
        self.standard()
        self.run_tool()
        folder = self.state / 'setup' / 'proof'
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        for name in ('card.txt', 'redacted.txt'):
            self.assertEqual(stat.S_IMODE((folder / name).stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['card.txt', 'redacted.txt'])
        source = TOOL.read_text()
        for word in ('urllib', 'http.client', 'import socket', 'import requests', "'gh', 'pr'", "'gh', 'issue'"):
            self.assertNotIn(word, source)
        self.assertEqual(source.count("['gh', 'api', 'graphql'"), 1)

    def test_failed_read_keeps_existing_cards_and_other_files(self):
        self.standard()
        self.assertEqual(self.run_tool().returncode, 0)
        folder = self.state / 'setup' / 'proof'
        before = self.cards()
        (folder / 'notes.txt').write_text('mine', encoding='utf-8')
        folder.chmod(0o755)
        (self.fake / 'page-first.fail').touch()
        run = self.run_tool()
        self.assertEqual(run.returncode, 1)
        self.assertIn('read failed', run.stderr)
        self.assertIn('kept', run.stderr)
        self.assertEqual(self.cards(), before)
        (self.fake / 'page-first.fail').unlink()
        self.pages(page([fleet_pr(101, 3)]))
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertIn('fleet merges: 1\n', self.cards()[0])
        self.assertEqual((folder / 'notes.txt').read_text(), 'mine')
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertEqual([p.name for p in folder.iterdir() if p.name.startswith('.')], [])

    def test_install_guide_runs_the_proof_from_a_clone_that_has_it(self):
        guide = (HERE.parents[2] / 'docs' / 'install.md').read_text(encoding='utf-8')
        section = guide.split('\n## Check your first merge\n', 1)[1].split('\n## ', 1)[0]
        blocks = re.findall(r'```sh[^\n]*\n(.*?)```', section, re.S)
        self.assertEqual(len(blocks), 1)
        self.assertNotRegex(blocks[0], r'\$openwiz\b')
        lines = blocks[0].strip().splitlines()
        self.assertIn('git clone --depth 1 https://github.com/openwizdev/OpenWiz "$openwiz_proof"', lines)
        self.assertIn('python3 -I -B "$openwiz_proof"/tools/install/proof/proof.py --repo <owner>/<repo> '
                      '--state-dir <state>', lines[-1])
        git = self.fake / 'git'
        git.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$FAKE_GH_DIR/git.args"\n', encoding='utf-8')
        git.chmod(0o755)
        env = {'PATH': f'{self.fake}:/usr/bin:/bin', 'FAKE_GH_DIR': str(self.fake), 'TMPDIR': str(self.tmp),
               'HOME': str(self.tmp)}
        run = subprocess.run(['sh', '-c', '\n'.join(lines[:-1])], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        destination = (self.fake / 'git.args').read_text().split('\n')[-2]
        self.assertTrue(destination)
        self.assertTrue(Path(destination).resolve().is_relative_to(self.tmp.resolve()))
        self.assertEqual(stat.S_IMODE(Path(destination).stat().st_mode), 0o700)

    def test_first_events_the_read_cannot_establish_are_qualified(self):
        visible = fleet_pr(101, 3)
        visible['comments']['totalCount'] = 150
        self.pages(page([visible]))
        run = self.run_tool()
        self.assertEqual(run.returncode, 0, run.stderr)
        full, redacted = self.cards()
        self.assertIn('read: complete (1 merged pull requests read)\n', full)
        self.assertIn('first review: at or before 2030-01-03T11:00:00Z (#101)\n', full)
        self.assertIn('first merge: 2030-01-03T12:00:00Z (#101)\n', full)
        self.assertIn('first start: 2030-01-03T09:00:00Z (ticket #51)\n', full)
        tickets = fleet_pr(101, 3)
        tickets['closingIssuesReferences']['totalCount'] = 12
        self.pages(page([tickets]))
        self.assertEqual(self.run_tool().returncode, 0)
        full, redacted = self.cards()
        self.assertIn('first start: at or before 2030-01-03T09:00:00Z (ticket #51)\n', full)
        self.assertIn('days from first start to first merge: unknown\n', redacted)
        self.assertIn('days from install to first merge: 2\n', redacted)
        self.standard()
        run = self.run_tool('--limit', '1')
        full, redacted = self.cards()
        for key, value in (('start', '2030-01-03T09:00:00Z (ticket #51)'), ('review', '2030-01-03T11:00:00Z (#101)'),
                           ('merge', '2030-01-03T12:00:00Z (#101)')):
            self.assertIn(f'first {key}: at or before {value}\n', full)
        self.assertIn('days from install to first merge: unknown\n', redacted)
        self.assertIn('days from first start to first merge: unknown\n', redacted)
        self.standard()
        self.run_tool()
        self.assertNotIn('at or before', self.cards()[0])

    def test_evidence_posted_after_the_merge_does_not_count(self):
        head = sha(103)
        late = {
            'verdict after merge': {'comments': {'totalCount': 1, 'nodes': [
                comment(BOT, f'VERDICT: APPROVE at {head}', '2030-01-08T12:00:00Z')]}},
            'verdict one second after merge': {'comments': {'totalCount': 1, 'nodes': [
                comment(BOT, f'VERDICT: APPROVE at {head}', '2030-01-07T12:00:01Z')]}},
            'builder note after merge': {'closingIssuesReferences': {'totalCount': 1, 'nodes': [{
                'number': 53, 'parent': {'number': 40}, 'comments': {'totalCount': 1, 'nodes': [
                    comment(BOT, NOTE, '2030-01-08T09:00:00Z')]}}]}},
            'verdict without a time': {'comments': {'totalCount': 1, 'nodes': [
                {'author': {'login': BOT}, 'body': f'VERDICT: APPROVE at {head}'}]}},
            'verdict edited after merge': {'comments': {'totalCount': 1, 'nodes': [dict(
                comment(BOT, f'VERDICT: APPROVE at {head}', '2030-01-07T11:00:00Z'), lastEditedAt='2030-01-08T10:00:00Z')]}},
            'verdict without an edit time': {'comments': {'totalCount': 1, 'nodes': [
                {'author': {'login': BOT}, 'body': f'VERDICT: APPROVE at {head}', 'createdAt': '2030-01-07T11:00:00Z'}]}},
            'builder note edited after merge': {'closingIssuesReferences': {'totalCount': 1, 'nodes': [{
                'number': 53, 'parent': {'number': 40}, 'comments': {'totalCount': 1, 'nodes': [
                    dict(comment(BOT, NOTE, '2030-01-07T09:00:00Z'), lastEditedAt='2030-01-08T09:00:00Z')]}}]}},
        }
        for name, change in late.items():
            with self.subTest(name):
                self.pages(page([fleet_pr(101, 3), fleet_pr(102, 5), fleet_pr(103, 7, **change)]))
                run = self.run_tool()
                self.assertEqual(run.returncode, 0, run.stderr)
                full = self.cards()[0]
                self.assertIn('fleet merges: 2\n', full)
                self.assertNotIn('2030-01-08', full)
        on_time = {'comments': {'totalCount': 1, 'nodes': [
            comment(BOT, f'VERDICT: APPROVE at {head}', '2030-01-07T12:00:00Z')]}}
        self.pages(page([fleet_pr(101, 3), fleet_pr(102, 5), fleet_pr(103, 7, **on_time)]))
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertIn('fleet merges: 3\n', self.cards()[0])
        edited = {'comments': {'totalCount': 1, 'nodes': [dict(
            comment(BOT, f'VERDICT: APPROVE at {sha(101)}', '2030-01-03T11:00:00Z'), lastEditedAt='2030-01-03T11:30:00Z')]}}
        self.pages(page([fleet_pr(101, 3, **edited)]))
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertIn('first review: at or before 2030-01-03T11:30:00Z (#101)\n', self.cards()[0])

    def test_redacted_card_is_path_free_on_incomplete_reads(self):
        self.pages(page([fleet_pr(101, 3)], fleet_md=None))
        run = self.run_tool()
        self.assertEqual(run.returncode, 0, run.stderr)
        full, redacted = self.cards()
        self.assertIn('fleet merges: unknown (no record authors in docs/agents/fleet.md)\n', full)
        self.assertIn('fleet merges: unknown (no record authors in the fleet settings)\n', redacted)
        self.assertNotIn('/', redacted)
        self.assertNotIn('.md', redacted)
        self.assertIn(redacted, run.stdout)

    def test_unavailable_later_page_is_an_incomplete_read(self):
        later = {
            'null repository': {'data': {'repository': None}},
            'no pull requests object': {'data': {'repository': {'viewerPermission': 'ADMIN', 'pullRequests': None}}},
            'pull requests not an object': {'data': {'repository': {'viewerPermission': 'ADMIN', 'pullRequests': []}}},
            'nodes not a list': {'data': {'repository': {'viewerPermission': 'ADMIN', 'pullRequests': {
                'pageInfo': {'hasNextPage': False}, 'nodes': {'number': 1}}}}},
        }
        for name, body in later.items():
            with self.subTest(name):
                self.pages(page([fleet_pr(101, 3), fleet_pr(102, 5)], more=True, cursor='c1'), body)
                run = self.run_tool()
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertNotIn('Traceback', run.stderr)
                full, redacted = self.cards()
                self.assertIn('fleet merges: at least 2 (a later page could not be read)\n', full)
                self.assertIn('read: incomplete', redacted)
        self.pages({'data': {'repository': {'viewerPermission': 'ADMIN', 'pullRequests': None}}})
        run = self.run_tool()
        self.assertEqual(run.returncode, 1)
        self.assertNotIn('Traceback', run.stderr)

    def test_only_a_fully_formed_builder_note_counts(self):
        bad = {
            'marker and agent only': '<!-- openwiz:status v1 -->\nagent: builder',
            'missing time': NOTE.replace('time: 2030-01-01T08:00:00Z\n', ''),
            'duplicate agent': NOTE.replace('agent: builder', 'agent: builder\nagent: builder'),
            'unknown key': NOTE + '\ncolour: blue',
            'bad state': NOTE.replace('state: done', 'state: finished'),
            'bad time': NOTE.replace('2030-01-01T08:00:00Z', 'yesterday'),
            'bad skills': NOTE.replace('build-ticket@0.3.0', 'build-ticket'),
            'version 2 marker': NOTE.replace('status v1', 'status v2'),
        }
        for name, body in bad.items():
            with self.subTest(name):
                change = {'closingIssuesReferences': {'totalCount': 1, 'nodes': [{
                    'number': 53, 'parent': {'number': 40}, 'comments': {'totalCount': 1, 'nodes': [
                        comment(BOT, body, '2030-01-07T09:00:00Z')]}}]}}
                self.pages(page([fleet_pr(101, 3), fleet_pr(102, 5), fleet_pr(103, 7, **change)]))
                run = self.run_tool()
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn('fleet merges: 2\n', self.cards()[0])
        crlf = {'closingIssuesReferences': {'totalCount': 1, 'nodes': [{
            'number': 53, 'parent': {'number': 40}, 'comments': {'totalCount': 1, 'nodes': [
                comment(BOT, NOTE.replace('\n', '\r\n'), '2030-01-07T09:00:00Z')]}}]}}
        self.pages(page([fleet_pr(101, 3), fleet_pr(102, 5), fleet_pr(103, 7, **crlf)]))
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertIn('fleet merges: 3\n', self.cards()[0])

    def test_a_note_counts_exactly_when_the_pinned_status_reader_accepts_it(self):
        spec = importlib.util.spec_from_file_location(
            'pinned_status', HERE.parents[2] / '.wizskills' / 'skills' / 'launch-fleet' / 'scripts' / 'status.py')
        status = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(status)
        for step in ('opened the pull request', '> quoted example', 'said "done"', 'said \u201cdone\u201d',
                     'edited /tmp/notes', 'kept token=abc123', 'resumed thr_syn', 'read file:notes'):
            with self.subTest(step):
                body = NOTE.replace('step: opened the pull request', f'step: {step}')
                change = {'closingIssuesReferences': {'totalCount': 1, 'nodes': [{
                    'number': 53, 'parent': {'number': 40}, 'comments': {'totalCount': 1, 'nodes': [
                        comment(BOT, body, '2030-01-07T09:00:00Z')]}}]}}
                self.pages(page([fleet_pr(103, 7, **change)]))
                self.assertEqual(self.run_tool().returncode, 0)
                self.assertEqual('fleet merges: 1\n' in self.cards()[0], status.parse(body) is not None)
        self.assertIsNone(status.parse(NOTE.replace('step: opened', 'step: > opened')))

    def test_a_failed_second_write_keeps_the_saved_pair(self):
        self.standard()
        self.assertEqual(self.run_tool().returncode, 0)
        folder = self.state / 'setup' / 'proof'
        before = self.cards()
        (folder / 'notes.txt').write_text('mine', encoding='utf-8')
        self.pages(page([fleet_pr(101, 3)]))
        (folder / 'redacted.txt').unlink()
        (folder / 'redacted.txt').mkdir()
        (folder / 'redacted.txt' / 'blocker').write_text('x', encoding='utf-8')
        run = self.run_tool()
        self.assertEqual(run.returncode, 1)
        self.assertIn('could not save the cards', run.stderr)
        self.assertIn('kept', run.stderr)
        self.assertEqual((folder / 'card.txt').read_text(), before[0])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['card.txt', 'notes.txt', 'redacted.txt'])
        (folder / 'redacted.txt' / 'blocker').unlink()
        (folder / 'redacted.txt').rmdir()
        self.standard()
        self.assertEqual(self.run_tool().returncode, 0)
        before = self.cards()
        self.pages(page([fleet_pr(101, 3)]))
        spec = importlib.util.spec_from_file_location('proof_under_test', TOOL)
        proof = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(proof)
        real, renames = os.replace, []
        def flaky(source, target):
            renames.append(Path(target).name)
            if Path(target).name == 'redacted.txt' and Path(source).name.endswith('.tmp'):
                raise OSError(28, 'No space left on device')
            return real(source, target)
        err = io.StringIO()
        with mock.patch.object(proof.os, 'replace', flaky), \
                mock.patch.dict(os.environ, {'PATH': f'{self.fake}:/usr/bin:/bin', 'FAKE_GH_DIR': str(self.fake)}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = proof.main(['--repo', REPO, '--state-dir', str(self.state)])
        self.assertEqual(code, 1)
        self.assertIn('card.txt', renames)
        self.assertIn('No space left on device', err.getvalue())
        self.assertEqual(self.cards(), before)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['card.txt', 'notes.txt', 'redacted.txt'])
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertIn('fleet merges: 1\n', self.cards()[0])
        self.assertIn('fleet merges: 1\n', self.cards()[1])
        self.assertEqual((folder / 'notes.txt').read_text(), 'mine')

    def test_an_interrupted_refresh_keeps_the_saved_pair(self):
        folder = self.state / 'setup' / 'proof'
        spec = importlib.util.spec_from_file_location('proof_under_test', TOOL)
        proof = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(proof)
        real = os.replace
        def before_second(source, target):
            if Path(target).name == 'redacted.txt' and Path(source).name.endswith('.tmp'):
                raise KeyboardInterrupt
            return real(source, target)
        def after_first(source, target):
            real(source, target)
            if Path(target).name == 'card.txt' and Path(source).name.endswith('.tmp'):
                raise KeyboardInterrupt
        def during_rollback(source, target):
            if Path(source).name.endswith('.old'):
                raise KeyboardInterrupt
            return before_second(source, target)
        for name, fake in (('before second rename', before_second), ('after first rename', after_first),
                           ('again during rollback', during_rollback)):
            with self.subTest(name):
                self.standard()
                self.assertEqual(self.run_tool().returncode, 0)
                before = self.cards()
                (folder / 'notes.txt').write_text('mine', encoding='utf-8')
                self.pages(page([fleet_pr(101, 3)]))
                err = io.StringIO()
                with mock.patch.object(proof.os, 'replace', fake), \
                        mock.patch.dict(os.environ, {'PATH': f'{self.fake}:/usr/bin:/bin',
                                                     'FAKE_GH_DIR': str(self.fake)}), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    code = proof.main(['--repo', REPO, '--state-dir', str(self.state)])
                self.assertEqual(code, 1)
                self.assertIn('interrupted', err.getvalue())
                texts = [p.read_text() for p in folder.iterdir()]
                if fake is during_rollback:
                    self.assertIn(before[0], texts)
                    self.assertIn(before[1], texts)
                    for stray in folder.glob('.*.old'):
                        stray.unlink()
                else:
                    self.assertEqual(self.cards(), before)
                self.assertEqual((folder / 'notes.txt').read_text(), 'mine')
                self.assertEqual(self.run_tool().returncode, 0)
                self.assertIn('fleet merges: 1\n', self.cards()[0])
                self.assertIn('fleet merges: 1\n', self.cards()[1])
                self.assertEqual(sorted(p.name for p in folder.iterdir()), ['card.txt', 'notes.txt', 'redacted.txt'])

    def test_an_interrupt_after_the_pair_is_published_reports_it_saved(self):
        folder = self.state / 'setup' / 'proof'
        spec = importlib.util.spec_from_file_location('proof_under_test', TOOL)
        proof = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(proof)
        real_unlink, real_replace = Path.unlink, os.replace
        def interrupt_after(suffix, error):
            def unlink(path, *args, **kwargs):
                real_unlink(path, *args, **kwargs)
                if path.name.startswith('.card.txt.') and path.name.endswith(suffix):
                    raise error
            return unlink
        def no_space(source, target):
            if Path(target).name == 'redacted.txt' and Path(source).name.endswith('.tmp'):
                raise OSError(28, 'No space left on device')
            return real_replace(source, target)
        cases = (('interrupt after the backup cleanup', interrupt_after('.old', KeyboardInterrupt()),
                  real_replace, True),
                 ('failed backup cleanup', interrupt_after('.old', OSError(5, 'Input/output error')),
                  real_replace, True),
                 ('interrupt during a failed save', interrupt_after('.tmp', KeyboardInterrupt()), no_space, False))
        for name, unlink, replace, published in cases:
            with self.subTest(name):
                for stray in folder.glob('.*'):
                    stray.unlink()
                self.standard()
                self.assertEqual(self.run_tool().returncode, 0)
                before = self.cards()
                (folder / 'notes.txt').write_text('mine', encoding='utf-8')
                self.pages(page([fleet_pr(101, 3)]))
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(Path, 'unlink', unlink), mock.patch.object(proof.os, 'replace', replace), \
                        mock.patch.dict(os.environ, {'PATH': f'{self.fake}:/usr/bin:/bin',
                                                     'FAKE_GH_DIR': str(self.fake)}), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = proof.main(['--repo', REPO, '--state-dir', str(self.state)])
                self.assertEqual((folder / 'notes.txt').read_text(), 'mine')
                if published:
                    self.assertEqual(code, 0)
                    self.assertIn(f'Saved owner-only in {folder}.', err.getvalue())
                    self.assertNotIn('kept', err.getvalue())
                    self.assertIn('fleet merges: 1\n', out.getvalue())
                    self.assertIn('fleet merges: 1\n', self.cards()[0])
                    self.assertIn('fleet merges: 1\n', self.cards()[1])
                    leftovers = [p.read_text() for p in folder.glob('.*.old')]
                    self.assertIn(before[1], leftovers)
                    for stray in folder.glob('.*.old'):
                        self.assertIn(stray.name, err.getvalue())
                else:
                    self.assertEqual(code, 1)
                    self.assertIn('kept', err.getvalue())
                    self.assertEqual(self.cards(), before)
                    self.assertEqual(out.getvalue(), '')
                self.assertEqual(self.run_tool().returncode, 0)
                self.assertIn('fleet merges: 1\n', self.cards()[0])

    def test_symlinked_proof_folder_is_refused(self):
        self.standard()
        elsewhere = self.tmp / 'elsewhere'
        elsewhere.mkdir()
        (self.state / 'setup' / 'proof').symlink_to(elsewhere)
        run = self.run_tool()
        self.assertEqual(run.returncode, 1)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_bad_arguments_exit_2_before_any_request(self):
        for args in (['--repo', '-x/site'], ['--repo', 'example-owner'], ['--repo', 'a/b/c'],
                     ['--repo', 'example-owner/site; rm -rf /'], ['--limit', '0'], ['--limit', 'many']):
            with self.subTest(args):
                env = dict(os.environ, PATH=f'{self.fake}:/usr/bin:/bin', FAKE_GH_DIR=str(self.fake))
                base = {'--repo': REPO, '--state-dir': str(self.state)}
                base.update(dict(zip(args[::2], args[1::2])))
                command = [sys.executable, '-I', '-B', str(TOOL), *sum(map(list, base.items()), [])]
                run = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 2, run.stderr)
        env = dict(os.environ, PATH=f'{self.fake}:/usr/bin:/bin', FAKE_GH_DIR=str(self.fake))
        env.pop('OPENWIZ_STATE_DIR', None)
        for state in ([], ['--state-dir', 'relative/state']):
            run = subprocess.run([sys.executable, '-I', '-B', str(TOOL), '--repo', REPO, *state], env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_state_dir_from_the_environment(self):
        self.standard()
        env = dict(os.environ, PATH=f'{self.fake}:/usr/bin:/bin', FAKE_GH_DIR=str(self.fake),
                   OPENWIZ_STATE_DIR=str(self.state))
        run = subprocess.run([sys.executable, '-I', '-B', str(TOOL), '--repo', REPO], env=env,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue((self.state / 'setup' / 'proof' / 'card.txt').exists())

    def test_missing_gh_and_timeouts(self):
        env = dict(os.environ, PATH='/nonexistent', FAKE_GH_DIR=str(self.fake))
        run = subprocess.run([sys.executable, '-I', '-B', str(TOOL), '--repo', REPO, '--state-dir',
                              str(self.state)], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 1)
        self.assertIn('gh', run.stderr)
        spec = importlib.util.spec_from_file_location('proof_under_test', TOOL)
        proof = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(proof)
        self.pages(page([fleet_pr(101, 3)], more=True, cursor='c1'), page([fleet_pr(102, 5)]))
        (self.fake / 'page-c1.sleep').touch()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(proof, 'CALL_SECONDS', 1), \
                mock.patch.dict(os.environ, {'PATH': f'{self.fake}:/usr/bin:/bin', 'FAKE_GH_DIR': str(self.fake)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = proof.main(['--repo', REPO, '--state-dir', str(self.state)])
        self.assertEqual(code, 0)
        self.assertIn('fleet merges: at least 1 (a later page could not be read)', out.getvalue())
        (self.fake / 'page-first.sleep').touch()
        with mock.patch.object(proof, 'CALL_SECONDS', 1), \
                mock.patch.dict(os.environ, {'PATH': f'{self.fake}:/usr/bin:/bin', 'FAKE_GH_DIR': str(self.fake)}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(proof.main(['--repo', REPO, '--state-dir', str(self.state)]), 1)
        self.assertRegex(err.getvalue(), re.compile('timed out'))


    def test_app_authored_records_count_as_a_fleet_merge(self):
        self.pages(page([app_pr(101, 3)], fleet_md=APP_MD))
        run = self.run_tool()
        self.assertEqual(run.returncode, 0, run.stderr)
        full, redacted = self.cards()
        for line in ('fleet merges: 1', 'read: complete (1 merged pull requests read)',
                     'first start: 2030-01-03T09:00:00Z (ticket #51)', 'first review: 2030-01-03T11:00:00Z (#101)',
                     'strength: started'):
            self.assertIn(line + '\n', full)
        self.assertIn('fleet merges: 1\n', redacted)
        self.assertNotIn('fleet-app', run.stdout + run.stderr)
        calls = self.calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:2], ['api', 'graphql'])
        query = next(a for a in calls[0] if a.startswith('query='))
        self.assertNotIn('mutation', query)
        self.assertEqual([chosen.split() for chosen in re.findall(r'author \{([^{}]*)\}', query)],
                         [['__typename', 'login']] * 2)

    def test_only_a_verified_bot_gets_the_bot_form(self):
        def actor(kind, login):
            return {'login': login} if kind is None else {'__typename': kind, 'login': login}
        owner = actor('User', 'example-owner')
        cases = {
            'a user with the bare login approves': (actor('User', 'fleet-app'), APP, 2),
            'a user with the bare login writes the note': (APP, actor('User', 'fleet-app'), 2),
            'an untyped bare login': (actor(None, 'fleet-app'), APP, 2),
            'a mannequin with the bare login': (actor('Mannequin', 'fleet-app'), APP, 2),
            'a user with the suffixed login': (actor('User', 'fleet-app[bot]'), APP, 2),
            'an untyped suffixed login': (APP, actor(None, 'fleet-app[bot]'), 2),
            'a type that is not a plain string': (actor({'Bot': None}, 'fleet-app'), APP, 2),
            'a lower-case type': (actor('bot', 'fleet-app'), APP, 2),
            'another app': (actor('Bot', 'other-app'), APP, 2),
            'an app with no login': (actor('Bot', None), APP, 2),
            'an app with an empty login': (APP, actor('Bot', ''), 2),
            'an app named like the owner': (APP, actor('Bot', 'example-owner'), 2),
            'the app in another case': (actor('Bot', 'Fleet-App'), actor('Bot', 'FLEET-APP'), 3),
            'the app already suffixed': (actor('Bot', 'fleet-app[bot]'), actor('Bot', 'Fleet-App[bot]'), 3),
            'the typed owner': (owner, owner, 3),
            'the app approves and the owner writes the note': (APP, owner, 3),
        }
        for name, (approver, noter, count) in cases.items():
            with self.subTest(name):
                self.pages(page([app_pr(101, 3), app_pr(102, 5), app_pr(103, 7, approver, noter)], fleet_md=APP_MD))
                run = self.run_tool()
                self.assertEqual(run.returncode, 0, run.stderr)
                full = self.cards()[0]
                self.assertIn(f'fleet merges: {count}\n', full)
                self.assertIn('read: complete (3 merged pull requests read)\n', full)

    def test_a_look_alike_user_never_stands_in_for_the_app(self):
        look_alike = {'__typename': 'User', 'login': 'fleet-app'}
        folder = self.state / 'setup' / 'proof'
        self.pages(page([app_pr(101, 3), app_pr(102, 5)], fleet_md=APP_MD))
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertIn('fleet merges: 2\n', self.cards()[0])
        (folder / 'notes.txt').write_text('mine', encoding='utf-8')
        both = app_pr(103, 7)
        verdicts, notes = both['comments'], both['closingIssuesReferences']['nodes'][0]['comments']
        verdicts['nodes'].insert(0, dict(verdicts['nodes'][0], author=look_alike, createdAt='2030-01-07T10:00:00Z'))
        notes['nodes'].insert(0, dict(notes['nodes'][0], author=look_alike, createdAt='2030-01-07T08:00:00Z'))
        verdicts['totalCount'] = notes['totalCount'] = 2
        self.pages(page([both], fleet_md=APP_MD))
        run = self.run_tool()
        self.assertEqual(run.returncode, 0, run.stderr)
        saved = self.cards()
        self.assertIn(saved[0], run.stdout)
        for line in ('fleet merges: 1', 'first start: 2030-01-07T09:00:00Z (ticket #53)',
                     'first review: 2030-01-07T11:00:00Z (#103)'):
            self.assertIn(line + '\n', saved[0])
        self.assertIn('fleet merges: 1\n', saved[1])
        (self.fake / 'page-first.fail').touch()
        run = self.run_tool()
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout, '')
        self.assertIn('Any saved cards were kept.', run.stderr)
        self.assertEqual(self.cards(), saved)
        (self.fake / 'page-first.fail').unlink()
        for kept, reason in ((1, 'a pull request has more comments than one read'),
                             (0, 'a ticket has more comments than one read')):
            with self.subTest(reason):
                unread = app_pr(103, 7)
                cut = (unread['closingIssuesReferences']['nodes'][0]['comments'], unread['comments'])[kept]
                cut['nodes'][0]['author'] = look_alike
                cut['totalCount'] = 101
                self.pages(page([unread], fleet_md=APP_MD))
                run = self.run_tool()
                self.assertEqual(run.returncode, 0, run.stderr)
                for card in self.cards():
                    self.assertIn(f'fleet merges: unknown ({reason})\n', card)
                    self.assertIn('read: incomplete', card)
        self.pages(page([app_pr(103, 7)], fleet_md=APP_MD))
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertIn('fleet merges: 1\n', self.cards()[0])
        self.assertEqual((folder / 'notes.txt').read_text(), 'mine')
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['card.txt', 'notes.txt', 'redacted.txt'])


APP = {'__typename': 'Bot', 'login': 'fleet-app'}
APP_MD = FLEET_MD.replace('`fleet-bot`', '`fleet-app[bot]`')


def app_pr(number, day, approver=APP, noter=APP):
    pr = fleet_pr(number, day)
    pr['comments']['nodes'][0]['author'] = approver
    pr['closingIssuesReferences']['nodes'][0]['comments']['nodes'][0]['author'] = noter
    return pr


if __name__ == '__main__':
    unittest.main()
