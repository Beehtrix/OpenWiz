#!/usr/bin/env python3
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
CHECK = HERE / 'check.py'
FIXTURES = HERE / 'fixtures'

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, re, sys
args = sys.argv[1:]
log = os.environ['FAKE_GH_LOG']
with open(log, 'a') as f:
    f.write(json.dumps(args) + '\n')
s = json.load(open(os.environ['FAKE_GH_SCENARIO']))
if args[:2] != ['api', 'graphql']:
    sys.exit('fake gh: only graphql reads: ' + ' '.join(args))
fields = dict(a.split('=', 1) for a in args[2:] if '=' in a)
query = fields['query']
if 'pullRequest(' in query:
    if s['pr'] is None:
        sys.exit('fake gh: not found')
    pr = dict(s['pr'])
    pages = pr.pop('files')
    after = fields.get('files', '')
    cursors = [None] + [p['pageInfo']['endCursor'] for p in pages]
    i = cursors.index(after or None) if (after or None) in cursors else len(pages)
    pr['files'] = pages[i] if i < len(pages) else {'pageInfo': {'hasNextPage': False, 'endCursor': after}, 'nodes': []}
    if fields.get('comments'):
        pr['comments'] = {'pageInfo': {'hasNextPage': False, 'endCursor': fields['comments']}, 'nodes': []}
    print(json.dumps({'data': {'repository': {'pullRequest': pr}}}))
elif 'issueOrPullRequest(' in query:
    node = s['issues'].get(fields['number'])
    if node is None:
        sys.exit('fake gh: not found')
    print(json.dumps({'data': {'repository': {'issueOrPullRequest': node}}}))
elif 'object(' in query:
    text = s['fleet_md'] if 'fleet_md' in s else open(os.environ['FAKE_GH_FLEET']).read()
    print(json.dumps({'data': {'repository': {'object': {'text': text}}}}))
elif 'node(' in query:
    if s.get('reaction_page_error'):
        sys.exit('fake gh: reaction page error')
    page = s.get('reaction_pages', {}).get(fields.get('id', ''), {}).get(fields.get('after', ''))
    if page is None:
        sys.exit('fake gh: missing reaction page')
    print(json.dumps({'data': {'node': {'reactions': page}}}))
else:
    sys.exit('fake gh: unknown query')
'''


def run(scenario, data=None):
    data = data or json.loads((FIXTURES / f'{scenario}.json').read_text())
    fleet = data.get('fleet')
    fleet = HERE.parents[1] / fleet if fleet else FIXTURES / 'fleet.md'
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / 'scenario.json').write_text(json.dumps(data))
        (tmp / 'gh').write_text(FAKE_GH)
        (tmp / 'gh').chmod(0o755)
        env = dict(os.environ, PATH=f'{tmp}{os.pathsep}{os.environ["PATH"]}',
                   FAKE_GH_SCENARIO=str(tmp / 'scenario.json'),
                   FAKE_GH_FLEET=str(fleet), FAKE_GH_LOG=str(tmp / 'log'))
        r = subprocess.run([sys.executable, '-I', str(CHECK), '--repo', 'example/project', '--pr', '42'],
                           capture_output=True, text=True, env=env, timeout=60)
        calls = [json.loads(l) for l in (tmp / 'log').read_text().splitlines()] if (tmp / 'log').exists() else []
        return r, calls


class Check(unittest.TestCase):
    def verdict(self, scenario, s=None):
        s = s or json.loads((FIXTURES / f'{scenario}.json').read_text())
        r, calls = run(scenario, s)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, s['exit'], out)
        for line in s['out']:
            self.assertIn(line, out)
        for line in s.get('absent', []):
            self.assertNotIn(line, out)
        for call in calls:
            self.assertEqual(call[:2], ['api', 'graphql'], 'every read is GraphQL')
        return out

    def test_a_file_outside_the_owned_paths_fails_naming_file_and_ticket(self):
        self.verdict('outside')

    def test_files_inside_owned_paths_shared_paths_and_globs_pass(self):
        self.verdict('inside')

    def test_record_author_grants_cover_their_paths_and_no_one_elses_do(self):
        self.verdict('grants')

    def test_the_standing_supporting_edit_rule_covers_its_paths_only(self):
        self.verdict('standing')

    def test_this_projects_evidence_rule_admits_only_the_linked_tickets_folder(self):
        self.verdict('standing-project')

    def test_a_pull_request_with_no_linked_ticket_passes_with_a_note(self):
        self.verdict('no-ticket')

    def test_part_of_links_are_checked_and_other_repositories_are_noted(self):
        self.verdict('part-of')

    def test_a_closing_keyword_in_the_body_links_the_ticket(self):
        self.verdict('regex-close')

    def test_two_linked_tickets_own_the_union_of_their_paths(self):
        self.verdict('two-tickets')

    def test_a_linked_issue_without_owned_paths_passes_with_a_note(self):
        self.verdict('spec-only')

    def test_every_page_of_changed_files_is_checked(self):
        self.verdict('pages')

    def test_and_its_tests_admits_the_test_files_beside_x_naming_x(self):
        self.verdict('its-tests')

    def test_and_its_tests_admits_nothing_else(self):
        self.verdict('its-tests-not')

    def test_an_annotation_before_an_exclusion_admits_no_tests(self):
        s = json.loads((FIXTURES / 'its-tests.json').read_text())
        s['issues']['7']['body'] = (
            '## Owned paths\n\n'
            '- `tools/install/harness.py` and its tests (installer) are excluded from this change\n'
            '- `tools/release/test.py` and its tests in `example/project` (shared) are excluded from this change\n'
            '- `tools/install/setup/init.py`, plus its tests (shared: the staging only)\n'
            '- `crates/core/src/widget.rs` and its tests in `example/project` (the runner)\n'
            '- `tools/plain/run.py` and its tests (review notes (CI))\n'
            '- `tools/excluded/run.py` and its tests (notes (CI)) are excluded from this change\n')
        s['pr']['files'][0]['nodes'] = [{'path': p} for p in (
            'crates/core/src/widget_tests.rs', 'tools/install/harness.py', 'tools/install/setup/init.test.mjs',
            'tools/install/test_install.py', 'tools/release/test_release.py', 'tools/plain/test_run.py',
            'tools/excluded/test_run.py')]
        s['exit'], s['absent'] = 1, ['tests of `tools/install/harness.py`', 'tests of `tools/release/test.py`',
                                     'tests of `tools/excluded/run.py`']
        s['out'] = ['owned: crates/core/src/widget_tests.rs (tests of `crates/core/src/widget.rs`)',
                    'owned: tools/install/harness.py (by `tools/install/harness.py`)',
                    'owned: tools/install/setup/init.test.mjs (tests of `tools/install/setup/init.py`)',
                    'owned: tools/plain/test_run.py (tests of `tools/plain/run.py`)',
                    'OUT: tools/install/test_install.py (ticket #7)', 'OUT: tools/release/test_release.py (ticket #7)',
                    'OUT: tools/excluded/test_run.py (ticket #7)', 'owned-paths: 3 file(s) outside']
        self.verdict('annotated-exclusion', s)

    def test_an_unreadable_pull_request_is_an_error_not_a_pass(self):
        self.verdict('unreadable')

    def test_standalone_approval_owned_paths_widening_admits_scoped_paths_only(self):
        s = json.loads((FIXTURES / 'grants.json').read_text())
        s['pr']['files'][0]['nodes'] = [{'path': p} for p in (
            'tools/widget/check.py',
            'contracts/settings.v1.schema.json',
            'crates/cli/src/models.rs',
            'scripts/same.py',
            'scripts/backticked.py',
            'notes/bot-grant.md',
            'outside/excluded.rs',
            'outside/paren.rs',
            'scripts/other_plain.py',
            'scripts/other_tick.py',
            'scripts/mixed.py',
            'outside/stranger.rs',
            'outside/unheaded.rs',
            'outside/quoted.rs',
        )]
        s['pr']['comments']['nodes'] = []
        s['issues']['7']['comments']['nodes'] = [
            {
                'author': {'__typename': 'User', 'login': 'owner-one'},
                'body': (
                    '**Approved on its own by Owner, 2026-11-30:** #7 may widen '
                    '`contracts/settings.v1.schema.json`; `outside/excluded.rs` is not edited.\n\n'
                    'Owned paths: as in the ticket body, plus `contracts/settings.v1.schema.json` '
                    '(shared: top level and `$defs/earlier`, not `outside/paren.rs`), '
                    'with `crates/cli/src/models.rs` widened to the `--context` option\n'
                    'Relies on: as in the ticket body'
                ),
            },
            {
                'author': {'__typename': 'User', 'login': 'owner-one'},
                'body': (
                    '**Approved on its own by Owner, 2026-11-30:** same-repo unbackticked.\n\n'
                    'Owned paths: as in the ticket body, plus `scripts/same.py` in example/project '
                    '(shared: only the three `DOC_HASHES` entries)'
                ),
            },
            {
                'author': {'__typename': 'User', 'login': 'owner-one'},
                'body': (
                    '**Approved on its own by Owner, 2026-11-30:** same-repo backticked.\n\n'
                    'Owned paths: as in the ticket body, plus `scripts/backticked.py` in `example/project`'
                ),
            },
            {
                'author': {'__typename': 'User', 'login': 'owner-one'},
                'body': (
                    '**Approved on its own by Owner, 2026-11-30:** other-repo unbackticked.\n\n'
                    'Owned paths: as in the ticket body, plus `scripts/other_plain.py` in example/other (shared)'
                ),
            },
            {
                'author': {'__typename': 'User', 'login': 'owner-one'},
                'body': (
                    '**Approved on its own by Owner, 2026-11-30:** other-repo backticked.\n\n'
                    'Owned paths: as in the ticket body, plus `scripts/other_tick.py` in `example/other`'
                ),
            },
            {
                'author': {'__typename': 'User', 'login': 'owner-one'},
                'body': (
                    '**Approved on its own by Owner, 2026-11-30:** mixed repos fail closed.\n\n'
                    'Owned paths: as in the ticket body, plus `scripts/mixed.py` in example/project '
                    'and `scripts/other.py` in example/other'
                ),
            },
            {
                'author': {'__typename': 'User', 'login': 'stranger-two'},
                'body': (
                    '**Approved on its own by Owner, 2026-11-30:** untrusted author.\n\n'
                    'Owned paths: as in the ticket body, plus `outside/stranger.rs`'
                ),
            },
            {
                'author': {'__typename': 'User', 'login': 'owner-one'},
                'body': 'Discussion note without approval header.\n\nOwned paths: plus `outside/unheaded.rs`',
            },
            {
                'author': {'__typename': 'User', 'login': 'owner-one'},
                'body': (
                    'Quoting a prior note:\n'
                    '**Approved on its own by Owner, 2026-11-30:** quoted.\n'
                    'Owned paths: plus `outside/quoted.rs`'
                ),
            },
            {
                'author': {'__typename': 'Bot', 'login': 'fleet-app'},
                'body': '**F4 supporting edit granted:** `notes/bot-grant.md`.',
            },
        ]
        s['exit'] = 1
        s['out'] = [
            'owned: tools/widget/check.py',
            'granted: contracts/settings.v1.schema.json',
            'granted: crates/cli/src/models.rs',
            'granted: scripts/same.py',
            'granted: scripts/backticked.py',
            'granted: notes/bot-grant.md',
            'OUT: outside/excluded.rs (ticket #7)',
            'OUT: outside/paren.rs (ticket #7)',
            'OUT: scripts/other_plain.py (ticket #7)',
            'OUT: scripts/other_tick.py (ticket #7)',
            'OUT: scripts/mixed.py (ticket #7)',
            'OUT: outside/stranger.rs (ticket #7)',
            'OUT: outside/unheaded.rs (ticket #7)',
            'OUT: outside/quoted.rs (ticket #7)',
            'owned-paths: 8 file(s) outside',
        ]
        s['absent'] = [
            'granted: outside/excluded.rs',
            'granted: outside/paren.rs',
            'granted: scripts/other_plain.py',
            'granted: scripts/other_tick.py',
            'granted: scripts/mixed.py',
            'granted: outside/stranger.rs',
            'granted: outside/unheaded.rs',
            'granted: outside/quoted.rs',
        ]
        self.verdict('standalone-approval', s)

    def _reaction_scenario(self, fixture, case, fleet_md=None, fleet=None, reaction_pages=None, reaction_page_error=False):
        scenario = {
            'pr': {
                'body': 'Closes #7',
                'baseRefOid': '0' * 40,
                'closingIssuesReferences': {'nodes': [{'number': 7, 'repository': {'nameWithOwner': fixture['repo']}}]},
                'files': [{'pageInfo': {'hasNextPage': False, 'endCursor': None},
                           'nodes': [{'path': p} for p in case['files']]}],
                'comments': {'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': case.get('pr_comments', [])},
            },
            'issues': {
                '7': {
                    '__typename': 'Issue',
                    'body': fixture['ticket_body'],
                    'comments': {'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': case['ticket_comments']},
                }
            },
            'exit': case['exit'],
            'out': [f'granted: {p}' for p in case['admitted']] + [f'OUT: {p} (ticket #7)' for p in case['refused']],
            'absent': [f'granted: {p}' for p in case['refused']],
        }
        if fleet is not None:
            scenario['fleet'] = fleet
        else:
            scenario['fleet_md'] = fixture['fleet_md'] if fleet_md is None else fleet_md
        if reaction_pages is not None:
            scenario['reaction_pages'] = reaction_pages
        if reaction_page_error:
            scenario['reaction_page_error'] = True
        return scenario

    def test_protected_path_reaction_cases_from_fixture(self):
        fixture = json.loads((FIXTURES / 'reactions.json').read_text())
        for case in fixture['cases']:
            with self.subTest(case=case['name'], catches=case['catches']):
                self.verdict(case['name'], self._reaction_scenario(fixture, case))

    def test_paginated_reactions_and_failed_reaction_page_fail_closed(self):
        fixture = json.loads((FIXTURES / 'reactions.json').read_text())
        case = {
            'name': 'paginated',
            'files': ['tools/egress-audit/allowed.json'],
            'ticket_comments': [{
                'id': 'IC_paged_1',
                'createdAt': '2026-12-15T10:00:00Z',
                'lastEditedAt': None,
                'author': {'__typename': 'Bot', 'login': 'fleet-app'},
                'body': '**F4 supporting edit granted:** `tools/egress-audit/allowed.json`.',
                'reactions': {
                    'pageInfo': {'hasNextPage': True, 'endCursor': 'cursor-1'},
                    'nodes': [{'content': 'THUMBS_UP', 'createdAt': '2026-12-15T10:00:30Z',
                               'user': {'__typename': 'User', 'login': 'stranger-two'}}],
                },
            }],
            'pr_comments': [],
            'exit': 0,
            'admitted': ['tools/egress-audit/allowed.json'],
            'refused': [],
        }
        pages = {'IC_paged_1': {'cursor-1': {
            'pageInfo': {'hasNextPage': False, 'endCursor': None},
            'nodes': [{'content': 'THUMBS_UP', 'createdAt': '2026-12-15T10:01:00Z',
                       'user': {'__typename': 'User', 'login': 'owner-one'}}],
        }}}
        self.verdict('paginated-pass', self._reaction_scenario(fixture, case, reaction_pages=pages))
        broken = dict(case, exit=2, admitted=[], refused=[])
        s = self._reaction_scenario(fixture, broken, reaction_pages=pages, reaction_page_error=True)
        s['out'] = ['owned-paths: cannot read reactions']
        self.verdict('paginated-fail-closed', s)

    def test_malformed_protected_paths_or_missing_owner_fails_closed(self):
        fixture = json.loads((FIXTURES / 'reactions.json').read_text())
        valid_case = fixture['cases'][0]
        for label, bad_fleet in (
            ('empty', fixture['fleet_md'].replace('- `tools/egress-audit/allowed.json`\n', '')),
            ('unbackticked', fixture['fleet_md'].replace('- `tools/egress-audit/allowed.json`', '- tools/egress-audit/allowed.json')),
            ('duplicate-section', fixture['fleet_md'] + '\n## Protected paths\n\n- `tools/other.json`\n'),
        ):
            with self.subTest(case=label):
                broken = dict(valid_case, exit=2, admitted=[], refused=[])
                s = self._reaction_scenario(fixture, broken, fleet_md=bad_fleet)
                s['out'] = ['owned-paths:']
                self.verdict(label, s)
        bot_only = fixture['fleet_md'].replace('`fleet-app[bot]`, `owner-one`', '`fleet-app[bot]`')
        refused = dict(valid_case, exit=1, admitted=[], refused=['tools/egress-audit/allowed.json'])
        self.verdict('bot-only-authors', self._reaction_scenario(fixture, refused, fleet_md=bot_only))

    def test_real_fleet_md_protects_egress_allowlist(self):
        fixture = json.loads((FIXTURES / 'reactions.json').read_text())
        base_comment = {
            'id': 'IC_real_1',
            'createdAt': '2026-12-15T10:00:00Z',
            'lastEditedAt': None,
            'author': {'__typename': 'Bot', 'login': 'openwiz'},
            'body': '**F4 supporting edit granted:** `tools/egress-audit/allowed.json`.',
        }
        no_rx = {'name': 'real-no-rx', 'files': ['tools/egress-audit/allowed.json'],
                 'ticket_comments': [dict(base_comment, reactions={'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': []})],
                 'pr_comments': [], 'exit': 1, 'admitted': [], 'refused': ['tools/egress-audit/allowed.json']}
        self.verdict('real-fleet-no-rx', self._reaction_scenario(fixture, no_rx, fleet='docs/agents/fleet.md'))
        with_rx = {'name': 'real-with-rx', 'files': ['tools/egress-audit/allowed.json'],
                   'ticket_comments': [dict(base_comment, reactions={
                       'pageInfo': {'hasNextPage': False, 'endCursor': None},
                       'nodes': [{'content': 'THUMBS_UP', 'createdAt': '2026-12-15T10:01:00Z',
                                  'user': {'__typename': 'User', 'login': 'jparker2006'}}],
                   })],
                   'pr_comments': [], 'exit': 0, 'admitted': ['tools/egress-audit/allowed.json'], 'refused': []}
        self.verdict('real-fleet-with-rx', self._reaction_scenario(fixture, with_rx, fleet='docs/agents/fleet.md'))

    def test_ticket_mode_enforces_protected_path_reactions_and_refuses_bad_flags(self):
        fixture = json.loads((FIXTURES / 'reactions.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            repo = tmp / 'repo'
            repo.mkdir()
            git_env = dict(os.environ, GIT_AUTHOR_NAME='synthetic-user',
                           GIT_AUTHOR_EMAIL='1+synthetic-user@users.noreply.github.com',
                           GIT_COMMITTER_NAME='synthetic-user',
                           GIT_COMMITTER_EMAIL='1+synthetic-user@users.noreply.github.com')
            subprocess.run(['git', 'init', '-q', '-b', 'main', str(repo)], check=True, env=git_env)
            (repo / 'docs/agents').mkdir(parents=True)
            (repo / 'docs/agents/fleet.md').write_text(fixture['fleet_md'])
            (repo / 'tools/egress-audit').mkdir(parents=True)
            (repo / 'tools/egress-audit/allowed.json').write_text('[]\n')
            subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True, env=git_env)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'base'], check=True, env=git_env)
            (repo / 'tools/egress-audit/allowed.json').write_text('[{"changed": true}]\n')
            (tmp / 'gh').write_text(FAKE_GH)
            (tmp / 'gh').chmod(0o755)
            for case_name, expected in (('no_reaction_refused', 1), ('owner_thumbs_up_passes', 0)):
                case = next(c for c in fixture['cases'] if c['name'] == case_name)
                scenario = self._reaction_scenario(fixture, case)
                (tmp / 'scenario.json').write_text(json.dumps(scenario))
                env = dict(os.environ, PATH=f'{tmp}{os.pathsep}{os.environ["PATH"]}',
                           FAKE_GH_SCENARIO=str(tmp / 'scenario.json'),
                           FAKE_GH_FLEET=str(repo / 'docs/agents/fleet.md'),
                           FAKE_GH_LOG=str(tmp / f'log-{case_name}'))
                r = subprocess.run([sys.executable, '-I', str(CHECK), '--repo', 'example/project',
                                    '--ticket', '7', '--base', 'main'],
                                   cwd=str(repo), capture_output=True, text=True, env=env, timeout=60)
                self.assertEqual(r.returncode, expected, r.stdout + r.stderr)
            bad = subprocess.run([sys.executable, '-I', str(CHECK), '--pr', '42', '--ticket', '7'],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(bad.returncode, 2)
            self.assertNotIn('owned-paths: ok', bad.stdout)

    def test_unrelated_comment_reaction_page_error_never_blocks_unprotected_or_unrelated_prs(self):
        fixture = json.loads((FIXTURES / 'reactions.json').read_text())
        broken_discussion = {
            'id': 'IC_unrelated_broken',
            'createdAt': '2026-12-15T09:00:00Z',
            'lastEditedAt': None,
            'author': {'__typename': 'User', 'login': 'stranger-two'},
            'body': 'Unrelated discussion comment with >100 reactions.',
            'reactions': {'pageInfo': {'hasNextPage': True, 'endCursor': 'bad-cursor'}, 'nodes': []},
        }
        unprotected_grant = {
            'id': 'IC_unprot_grant',
            'createdAt': '2026-12-15T10:00:00Z',
            'lastEditedAt': None,
            'author': {'__typename': 'Bot', 'login': 'fleet-app'},
            'body': '**F4 supporting edit granted:** `notes/unprotected.md`.',
            'reactions': {'pageInfo': {'hasNextPage': False, 'endCursor': None}, 'nodes': []},
        }
        pr_case = {'name': 'unrelated-pr-rx-error', 'files': ['notes/unprotected.md'],
                   'ticket_comments': [unprotected_grant], 'pr_comments': [broken_discussion],
                   'exit': 0, 'admitted': ['notes/unprotected.md'], 'refused': []}
        self.verdict('unrelated-pr-rx-error', self._reaction_scenario(fixture, pr_case, reaction_page_error=True))
        ticket_case = {'name': 'unrelated-ticket-rx-error', 'files': ['notes/unprotected.md'],
                       'ticket_comments': [unprotected_grant, broken_discussion], 'pr_comments': [],
                       'exit': 0, 'admitted': ['notes/unprotected.md'], 'refused': []}
        self.verdict('unrelated-ticket-rx-error', self._reaction_scenario(fixture, ticket_case, reaction_page_error=True))
        valid_protected = fixture['cases'][0]['ticket_comments'][0]
        mixed_case = {'name': 'unrelated-broken-alongside-valid-protected',
                      'files': ['tools/egress-audit/allowed.json'],
                      'ticket_comments': [valid_protected, broken_discussion], 'pr_comments': [],
                      'exit': 0, 'admitted': ['tools/egress-audit/allowed.json'], 'refused': []}
        self.verdict('unrelated-broken-alongside-valid-protected',
                     self._reaction_scenario(fixture, mixed_case, reaction_page_error=True))


if __name__ == '__main__':
    unittest.main()
