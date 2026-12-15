#!/usr/bin/env python3
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CREDIT = HERE / 'credit.py'
ROOT_CONTRIBUTORS = ROOT / 'CONTRIBUTORS.md'
SCHEMA_PATH = ROOT / 'contracts' / 'contributions.v1.schema.json'
REPO = 'sample-lantern/patchwork'
HEADER_LINE = '| Contributor | First merged contribution | Latest merged contribution |'


def sample_record(**overrides):
    rec = {
        'schema': 'openwiz.contributions.v1',
        'kind': 'merge_credit',
        'pull_request': {'repository': REPO, 'number': 17},
        'login': 'sample-stitcher',
        'merged': True,
        'merged_at': '2030-01-02T12:00:00Z',
        'repository_in_public_scope': True,
        'author_is_record_author': False,
        'head_is_fleet_branch': False,
        'credit_ticket': 501,
        'changelog_kind': 'added',
        'summary': 'Show the stitch count.',
    }
    rec.update(overrides)
    return rec


def run_git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(
        GIT_AUTHOR_NAME='sample-bot',
        GIT_AUTHOR_EMAIL='sample-bot@users.noreply.github.com',
        GIT_COMMITTER_NAME='sample-bot',
        GIT_COMMITTER_EMAIL='sample-bot@users.noreply.github.com',
        GIT_TERMINAL_PROMPT='0',
    )
    return subprocess.run(
        ['git', '-C', str(repo), *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    ).stdout.strip()


class CreditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        run_git(self.repo, 'init', '-q', '-b', 'main')
        (self.repo / 'README.md').write_text('# Sample\n', encoding='utf-8')
        (self.repo / 'changes').mkdir()
        (self.repo / 'changes' / '100.md').write_text('kind: added\n\nExisting entry.\n', encoding='utf-8')
        (self.repo / 'CONTRIBUTORS.md').write_text(
            '# Contributors\n\n'
            f'{HEADER_LINE}\n'
            '| --- | --- | --- |\n'
            f'| @sample-weaver | [{REPO}#9](https://github.com/{REPO}/pull/9) '
            f'| [{REPO}#9](https://github.com/{REPO}/pull/9) |\n',
            encoding='utf-8',
        )
        run_git(self.repo, 'add', '.')
        run_git(self.repo, 'commit', '-q', '-m', 'Initial synthetic repo')
        self.schema = json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_credit(self, payload, *extra_args, repo=None):
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        cmd = [sys.executable, '-I', str(CREDIT), '--repo', str(repo or self.repo), *extra_args]
        proc = subprocess.run(cmd, input=raw, capture_output=True, text=True, timeout=30)
        parsed = json.loads(proc.stdout) if proc.stdout.strip() else None
        return proc, parsed

    def test_first_merge_writes_one_row_and_thanks_line_and_prepares_unmerged_pr(self):
        # comment-ok: catches: wrong CONTRIBUTORS row, wrong thanks line, missing Closes #<ticket>, or any merge attempt.
        proc, out = self.run_credit(sample_record(), '--commit')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out['contributor_row'], {
            'schema': 'openwiz.contributions.v1',
            'kind': 'contributor_row',
            'login': 'sample-stitcher',
            'first': {'repository': REPO, 'number': 17},
            'latest': {'repository': REPO, 'number': 17},
        })
        thanks_re = self.schema['$defs']['changelog_thanks']['properties']['line']['pattern']
        self.assertEqual(out['changelog_thanks'], {
            'schema': 'openwiz.contributions.v1',
            'kind': 'changelog_thanks',
            'line': 'Show the stitch count, with thanks to @sample-stitcher.',
        })
        self.assertRegex(out['changelog_thanks']['line'], thanks_re)
        self.assertEqual(out['credit_ticket'], 501)
        self.assertEqual(out['files'], ['CONTRIBUTORS.md', 'changes/501.md'])
        self.assertEqual(out['pull_request_draft']['closes'], '#501')
        self.assertTrue(out['pull_request_draft']['body'].startswith('Closes #501\n'))
        self.assertTrue(out['pull_request_draft']['review_required'])
        self.assertFalse(out['pull_request_draft']['merged'])

        contributors = (self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8')
        expected_row = (
            f'| @sample-stitcher | [{REPO}#17](https://github.com/{REPO}/pull/17) '
            f'| [{REPO}#17](https://github.com/{REPO}/pull/17) |'
        )
        self.assertIn('| @sample-weaver |', contributors)
        self.assertEqual(contributors.count('@sample-stitcher'), 1)
        self.assertIn(expected_row, contributors)

        change_text = (self.repo / 'changes' / '501.md').read_text(encoding='utf-8')
        self.assertEqual(change_text, 'kind: added\n\nShow the stitch count, with thanks to @sample-stitcher.\n')
        self.assertEqual((self.repo / 'changes' / '100.md').read_text(encoding='utf-8'),
                         'kind: added\n\nExisting entry.\n')

        branch = run_git(self.repo, 'rev-parse', '--abbrev-ref', 'HEAD')
        self.assertEqual(branch, 'credit/501-sample-stitcher')
        self.assertEqual(out['commit'], run_git(self.repo, 'rev-parse', 'HEAD'))
        self.assertEqual(run_git(self.repo, 'rev-parse', 'main'),
                         run_git(self.repo, 'rev-parse', 'HEAD~1'))
        changed = run_git(self.repo, 'diff-tree', '--no-commit-id', '--name-only', '-r', 'HEAD').splitlines()
        self.assertEqual(sorted(changed), ['CONTRIBUTORS.md', 'changes/501.md'])

    def test_second_merge_same_login_case_insensitive_updates_latest_without_duplicate(self):
        # comment-ok: catches: duplicate contributor row, overwriting first PR, or case-sensitive login mismatch.
        proc1, _ = self.run_credit(sample_record())
        self.assertEqual(proc1.returncode, 0, proc1.stderr)
        second = sample_record(
            pull_request={'repository': REPO, 'number': 42},
            login='Sample-Stitcher',
            merged_at='2030-01-04T08:00:00Z',
            credit_ticket=502,
            changelog_kind='fixed',
            summary='Keep the loom aligned',
        )
        proc2, out2 = self.run_credit(second)
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        self.assertEqual(out2['contributor_row']['first'], {'repository': REPO, 'number': 17})
        self.assertEqual(out2['contributor_row']['latest'], {'repository': REPO, 'number': 42})
        contributors = (self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8')
        rows = [ln for ln in contributors.splitlines() if ln.startswith('| @')]
        self.assertEqual(len(rows), 2)
        self.assertIn('@sample-weaver', rows[0])
        self.assertEqual(
            rows[1],
            f'| @Sample-Stitcher | [{REPO}#17](https://github.com/{REPO}/pull/17) '
            f'| [{REPO}#42](https://github.com/{REPO}/pull/42) |',
        )
        self.assertEqual(
            (self.repo / 'changes' / '502.md').read_text(encoding='utf-8'),
            'kind: fixed\n\nKeep the loom aligned, with thanks to @Sample-Stitcher.\n',
        )

    def test_dry_run_and_safe_retry_preserve_existing_files_and_refuse_conflicts(self):
        # comment-ok: catches: dry-run mutating files, unsafe retry clobbering data, or overwriting another ticket's changelog.
        before_contrib = (self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8')
        proc_dry, out_dry = self.run_credit(sample_record(), '--dry-run')
        self.assertEqual(proc_dry.returncode, 0, proc_dry.stderr)
        self.assertTrue(out_dry['dry_run'])
        self.assertIsNone(out_dry['commit'])
        self.assertEqual((self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8'), before_contrib)
        self.assertFalse((self.repo / 'changes' / '501.md').exists())

        proc1, _ = self.run_credit(sample_record())
        self.assertEqual(proc1.returncode, 0, proc1.stderr)
        after_first = (self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8')
        proc_retry, _ = self.run_credit(sample_record())
        self.assertEqual(proc_retry.returncode, 0, proc_retry.stderr)
        self.assertEqual((self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8'), after_first)

        conflict_rec = sample_record(credit_ticket=100)
        proc_conf, out_conf = self.run_credit(conflict_rec)
        self.assertEqual(proc_conf.returncode, 1)
        self.assertIsNone(out_conf)
        self.assertEqual((self.repo / 'changes' / '100.md').read_text(encoding='utf-8'),
                         'kind: added\n\nExisting entry.\n')
        self.assertEqual((self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8'), after_first)

        (self.repo / 'dirty.txt').write_text('untracked\n', encoding='utf-8')
        proc_dirty, out_dirty = self.run_credit(sample_record(credit_ticket=503), '--commit')
        self.assertEqual(proc_dirty.returncode, 1)
        self.assertIsNone(out_dirty)
        self.assertFalse((self.repo / 'changes' / '503.md').exists())
        (self.repo / 'dirty.txt').unlink()

    def test_malformed_or_ambiguous_inputs_and_corrupt_contributors_fail_closed(self):
        # comment-ok: catches: accepting duplicate keys, unmerged/record-author/fleet PRs, duplicate rows, or truncated CONTRIBUTORS.md.
        for label, bad in [
            ('duplicate-key', '{"schema":"openwiz.contributions.v1","schema":"openwiz.contributions.v1"}'),
            ('unmerged', sample_record(merged=False)),
            ('record-author', sample_record(author_is_record_author=True)),
            ('fleet-branch', sample_record(head_is_fleet_branch=True)),
            ('private-scope', sample_record(repository_in_public_scope=False)),
            ('bad-login', sample_record(login='-bad-login')),
            ('bad-date', sample_record(merged_at='2030-02-30T00:00:00Z')),
            ('bad-kind', sample_record(changelog_kind='improved')),
        ]:
            with self.subTest(invalid=label):
                proc, out = self.run_credit(bad)
                self.assertEqual(proc.returncode, 2)
                self.assertIsNone(out)

        dup_text = (
            '# Contributors\n\n'
            f'{HEADER_LINE}\n'
            '| --- | --- | --- |\n'
            f'| @sample-weaver | [{REPO}#9](https://github.com/{REPO}/pull/9) | [{REPO}#9](https://github.com/{REPO}/pull/9) |\n'
            f'| @Sample-Weaver | [{REPO}#10](https://github.com/{REPO}/pull/10) | [{REPO}#10](https://github.com/{REPO}/pull/10) |\n'
        )
        (self.repo / 'CONTRIBUTORS.md').write_text(dup_text, encoding='utf-8')
        proc_dup, out_dup = self.run_credit(sample_record())
        self.assertEqual(proc_dup.returncode, 1)
        self.assertIsNone(out_dup)
        self.assertEqual((self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8'), dup_text)
        self.assertFalse((self.repo / 'changes' / '501.md').exists())

        (self.repo / 'CONTRIBUTORS.md').write_text('# Contributors\n\n| @broken |\n', encoding='utf-8')
        proc_trunc, out_trunc = self.run_credit(sample_record())
        self.assertEqual(proc_trunc.returncode, 1)
        self.assertIsNone(out_trunc)
        self.assertFalse((self.repo / 'changes' / '501.md').exists())

    def test_root_contributors_exists_and_tool_has_no_merge_or_network_path(self):
        # comment-ok: catches: missing root CONTRIBUTORS.md header or credit.py adding any merge or network egress call.
        self.assertTrue(ROOT_CONTRIBUTORS.is_file(), 'root CONTRIBUTORS.md is missing')
        root_text = ROOT_CONTRIBUTORS.read_text(encoding='utf-8')
        self.assertIn(HEADER_LINE, root_text)
        self.assertIn('| --- | --- | --- |', root_text)
        source = CREDIT.read_text(encoding='utf-8')
        for forbidden in ('"gh"', "'gh'", '"push"', "'push'", '"merge"', "'merge'", 'urllib', 'http.client', 'socket', 'curl'):
            self.assertNotIn(forbidden, source)

    def test_out_of_order_older_credit_sets_first_and_keeps_latest(self):
        # comment-ok: catches: older credit arriving after newer credit overwriting latest instead of updating first.
        newer = sample_record(
            pull_request={'repository': REPO, 'number': 42}, login='Sample-Stitcher',
            merged_at='2030-01-04T08:00:00Z', credit_ticket=502, changelog_kind='fixed', summary='Keep the loom aligned.',
        )
        proc1, _ = self.run_credit(newer)
        self.assertEqual(proc1.returncode, 0, proc1.stderr)
        proc2, out2 = self.run_credit(sample_record())
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        self.assertEqual(out2['contributor_row'], {
            'schema': 'openwiz.contributions.v1', 'kind': 'contributor_row', 'login': 'Sample-Stitcher',
            'first': {'repository': REPO, 'number': 17}, 'latest': {'repository': REPO, 'number': 42},
        })
        rows = [ln for ln in (self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8').splitlines() if ln.startswith('| @')]
        self.assertEqual(
            rows[1],
            f'| @Sample-Stitcher | [{REPO}#17](https://github.com/{REPO}/pull/17) '
            f'| [{REPO}#42](https://github.com/{REPO}/pull/42) |',
        )

    def test_retrying_earliest_credit_keeps_latest_and_does_not_regress(self):
        # comment-ok: catches: reapplying an earlier credit after a later merge moving latest backward.
        self.assertEqual(self.run_credit(sample_record())[0].returncode, 0)
        self.assertEqual(self.run_credit(sample_record(
            pull_request={'repository': REPO, 'number': 42}, merged_at='2030-01-04T08:00:00Z', credit_ticket=502,
        ))[0].returncode, 0)
        before_retry = (self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8')
        proc3, out3 = self.run_credit(sample_record())
        self.assertEqual(proc3.returncode, 0, proc3.stderr)
        self.assertEqual(out3['contributor_row']['first'], {'repository': REPO, 'number': 17})
        self.assertEqual(out3['contributor_row']['latest'], {'repository': REPO, 'number': 42})
        self.assertEqual((self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8'), before_retry)

    def test_intermediate_credit_keeps_first_and_latest_and_writes_thanks(self):
        # comment-ok: catches: an intermediate-time credit overwriting first or latest in CONTRIBUTORS.md.
        self.assertEqual(self.run_credit(sample_record())[0].returncode, 0)
        self.assertEqual(self.run_credit(sample_record(
            pull_request={'repository': REPO, 'number': 42}, merged_at='2030-01-04T08:00:00Z', credit_ticket=502,
        ))[0].returncode, 0)
        before_mid = (self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8')
        proc_mid, out_mid = self.run_credit(sample_record(
            pull_request={'repository': REPO, 'number': 25}, merged_at='2030-01-03T10:00:00Z',
            credit_ticket=503, summary='Balance the shuttle.',
        ))
        self.assertEqual(proc_mid.returncode, 0, proc_mid.stderr)
        self.assertEqual(out_mid['contributor_row']['first'], {'repository': REPO, 'number': 17})
        self.assertEqual(out_mid['contributor_row']['latest'], {'repository': REPO, 'number': 42})
        self.assertEqual((self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8'), before_mid)
        self.assertEqual(
            (self.repo / 'changes' / '503.md').read_text(encoding='utf-8'),
            'kind: added\n\nBalance the shuttle, with thanks to @sample-stitcher.\n',
        )

    def test_same_second_credits_order_deterministically_by_pr(self):
        # comment-ok: catches: same-second merges producing arrival-order-dependent first and latest columns.
        ts = '2030-01-05T09:00:00Z'
        for login, order, tickets in (('sample-dyer', (18, 17), (504, 505)), ('sample-spinner', (17, 18), (506, 507))):
            with self.subTest(login=login, order=order):
                for num, ticket in zip(order, tickets):
                    proc, out = self.run_credit(sample_record(
                        login=login, pull_request={'repository': REPO, 'number': num}, merged_at=ts, credit_ticket=ticket,
                    ))
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(out['contributor_row']['first'], {'repository': REPO, 'number': 17})
                self.assertEqual(out['contributor_row']['latest'], {'repository': REPO, 'number': 18})

    def test_conflicting_missing_corrupt_times_and_failed_read_partial_retry(self):
        # comment-ok: catches: conflicting PR timestamps, untimestamped row updates, corrupt metadata, unreadable UTF-8 crashes, or unsafe partial-write retries.
        self.assertEqual(self.run_credit(sample_record())[0].returncode, 0)
        self.assertEqual(self.run_credit(sample_record(
            pull_request={'repository': REPO, 'number': 42}, merged_at='2030-01-04T08:00:00Z', credit_ticket=502,
        ))[0].returncode, 0)
        snap = (self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8')
        for label, rec in (
            ('conflict-first-time', sample_record(merged_at='2030-01-02T13:00:00Z', credit_ticket=508)),
            ('conflict-latest-time', sample_record(pull_request={'repository': REPO, 'number': 42}, merged_at='2030-01-05T08:00:00Z', credit_ticket=509)),
            ('missing-row-times', sample_record(login='sample-weaver', pull_request={'repository': REPO, 'number': 12}, credit_ticket=510)),
        ):
            with self.subTest(case=label):
                proc, out = self.run_credit(rec)
                self.assertEqual(proc.returncode, 1)
                self.assertIsNone(out)
                self.assertEqual((self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8'), snap)
                self.assertFalse((self.repo / 'changes' / f"{rec['credit_ticket']}.md").exists())

        base_table = (
            f'# Contributors\n\n{HEADER_LINE}\n| --- | --- | --- |\n'
            f'| @sample-stitcher | [{REPO}#17](https://github.com/{REPO}/pull/17) '
            f'| [{REPO}#42](https://github.com/{REPO}/pull/42) |\n\n'
        )
        for label, meta in (
            ('inverted-times', '<!-- openwiz:credit sample-stitcher first=2030-01-04T08:00:00Z latest=2030-01-02T12:00:00Z -->\n'),
            ('malformed-meta', '<!-- openwiz:credit sample-stitcher broken -->\n'),
            ('orphan-meta', '<!-- openwiz:credit sample-ghost first=2030-01-02T12:00:00Z latest=2030-01-02T12:00:00Z -->\n'),
        ):
            with self.subTest(corrupt=label):
                (self.repo / 'CONTRIBUTORS.md').write_text(base_table + meta, encoding='utf-8')
                proc, out = self.run_credit(sample_record(credit_ticket=511))
                self.assertEqual(proc.returncode, 1)
                self.assertIsNone(out)
                self.assertFalse((self.repo / 'changes' / '511.md').exists())

        with self.subTest(case='failed-read-invalid-utf8'):
            (self.repo / 'CONTRIBUTORS.md').write_bytes(b'\xff\xfe')
            proc, out = self.run_credit(sample_record(credit_ticket=512))
            self.assertEqual(proc.returncode, 1)
            self.assertIsNone(out)
            self.assertIn('credit:', proc.stderr)
            self.assertNotIn('Traceback', proc.stderr)
            self.assertEqual((self.repo / 'CONTRIBUTORS.md').read_bytes(), b'\xff\xfe')
            self.assertFalse((self.repo / 'changes' / '512.md').exists())

        with self.subTest(case='partial-write-safe-retry'):
            (self.repo / 'CONTRIBUTORS.md').write_text(snap, encoding='utf-8')
            partial_rec = sample_record(
                pull_request={'repository': REPO, 'number': 55}, merged_at='2030-01-06T11:00:00Z',
                credit_ticket=513, summary='Keep the shuttle steady.',
            )
            (self.repo / 'changes' / '513.md').write_text(
                'kind: added\n\nKeep the shuttle steady, with thanks to @sample-stitcher.\n', encoding='utf-8',
            )
            proc, out = self.run_credit(partial_rec)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(out['contributor_row']['first'], {'repository': REPO, 'number': 17})
            self.assertEqual(out['contributor_row']['latest'], {'repository': REPO, 'number': 55})
            self.assertIn('| @sample-weaver |', (self.repo / 'CONTRIBUTORS.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
