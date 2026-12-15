#!/usr/bin/env python3
import contextlib
import errno
import gzip
import io
import json
import os
import shutil
import stat
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hot_components
import install

SCHEMA = 'openwiz.hot-update.v1'
MARK = b'openwiz.skill-copy.v1\n' + b'1' * 40 + b'\n'
PAYLOADS = {
    'skills': lambda v: {'SKILL.md': (0o600, f'grill {v}\n'), 'scripts/run.sh': (0o700, f'echo {v}\n')},
    'driver': lambda v: {'driver': (0o700, f'#!/bin/sh\necho {v}\n'), 'schema.json': (0o600, '{}\n'),
                         'README.md': (0o600, f'acme {v}\n')},
    'market-item': lambda v: {'listing.json': (0o600, json.dumps({'id': 'demo', 'version': v}) + '\n')},
}
IDS = {'skills': 'grill', 'driver': 'acme', 'market-item': 'demo'}


class HotComponents(unittest.TestCase):
    def setUp(self):
        top = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(top))
        self.root, self.home = top / 'root', top / 'home'
        for folder in (self.root, self.root / 'state', self.home / '.claude', self.home / '.codex'):
            folder.mkdir(mode=0o700, parents=True)
            folder.chmod(0o700)
        install.write(self.root / 'install.lock', b'')
        self.settings = self.root / 'state/settings.json'
        install.write(self.settings, b'{"updates": "ask"}\n')
        self.places = {
            'skills': [self.home / '.claude/skills/grill', self.home / '.codex/skills/grill',
                       self.root / 'skills/grill'],
            'driver': [self.root / 'drivers/acme'], 'market-item': [self.root / 'market/demo']}
        self.config = {self.root / 'drivers/acme/approval.json': b'{"version": "0.1.0"}\n',
                       self.root / 'drivers/acme/approval-source': b'verified\n'}
        self.config.update({place / '.openwiz-skill': MARK for place in self.places['skills']})
        for kind, places in self.places.items():
            for place in places:
                self.lay(place, PAYLOADS[kind]('0.1.0'))
        for path, data in self.config.items():
            install.write(path, data)

    def lay(self, place, files):
        for rel, (mode, text) in files.items():
            (place / rel).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            install.write(place / rel, text.encode(), mode)

    def payload(self, kind, version, digest=None, files=None):
        if files is None:
            files = dict(sorted(PAYLOADS[kind](version).items()))
        stream = io.BytesIO()
        with gzip.GzipFile(filename='', mode='wb', fileobj=stream, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode='w', format=tarfile.USTAR_FORMAT) as bundle:
                for rel, (mode, text) in files.items():
                    info = tarfile.TarInfo(rel)
                    info.size, info.mode = len(text.encode()), mode
                    bundle.addfile(info, io.BytesIO(text.encode()))
        folder = Path(tempfile.mkdtemp(dir=self.root.parent))
        archive, manifest = folder / 'payload.tar.gz', folder / 'component.json'
        archive.write_bytes(stream.getvalue())
        manifest.write_text(json.dumps(dict(schema=SCHEMA, record='component-manifest', kind=kind, id=IDS[kind],
                                            version=version,
                                            sha256=digest or install.sha(stream.getvalue()))))
        return dict(manifest=manifest, archive=archive)

    def run_action(self, action, kind, version=None, **payload):
        if version:
            payload = self.payload(kind, version, **payload)
        return hot_components.run(action, kind, IDS[kind], self.root, home=self.home, **payload)

    def row(self, kind):
        record = json.loads((self.root / 'state/installed-set.json').read_text())
        return next(r for r in record['components'] if (r['kind'], r['id']) == (kind, IDS[kind]))

    def snapshot(self):
        return {path: path.read_bytes() for path in sorted(self.root.rglob('*')) + sorted(self.home.rglob('*'))
                if path.is_file()}

    def assert_on(self, kind, version):
        for place in self.places[kind]:
            for rel, (mode, text) in PAYLOADS[kind](version).items():
                self.assertEqual((place / rel).read_text(), text, place / rel)
                self.assertEqual((place / rel).stat().st_mode & 0o777, mode, place / rel)

    def test_each_kind_swaps_with_one_rename_per_copy_and_records_last_good(self):
        for kind, places in self.places.items():
            with self.subTest(kind=kind):
                self.assertEqual(self.run_action('adopt', kind, '0.1.0').get('outcome'), 'adopted')
                renames = []
                real_rename = os.rename
                with patch.object(hot_components, 'exchange', wraps=hot_components.exchange) as exchange, \
                        patch('os.rename', side_effect=lambda a, b: renames.append(Path(b)) or real_rename(a, b)):
                    result = self.run_action('swap', kind, '0.1.1')
                self.assertEqual(result.get('outcome'), 'swapped')
                self.assertEqual(sorted(result['switched']), sorted(map(str, places)))
                self.assertEqual(sorted(Path(call.args[1]) for call in exchange.call_args_list), sorted(places))
                self.assertFalse(set(renames) & set(places))
                self.assert_on(kind, '0.1.1')
                self.assertEqual(self.row(kind), dict(kind=kind, id=IDS[kind], current='0.1.1',
                                                      last_good='0.1.0', history=[]))
                for version in ('0.1.0', '0.1.1'):
                    self.assertTrue(hot_components.store(self.root / 'state', kind, IDS[kind], version).is_dir())
                self.assertEqual(sorted(p.name for p in places[0].parent.iterdir()), [IDS[kind]])

    def test_a_component_changed_by_hand_is_skipped_and_reported(self):
        for kind, edit in (('skills', lambda: (self.places['skills'][1] / 'SKILL.md').write_text('mine\n')),
                           ('driver', lambda: (self.root / 'drivers/acme/README.md').unlink()),
                           ('market-item', lambda: (self.root / 'market/demo/listing.json').chmod(0o700))):
            with self.subTest(kind=kind):
                self.run_action('adopt', kind, '0.1.0')
                edit()
                before = self.snapshot()
                result = self.run_action('swap', kind, '0.1.1')
                self.assertEqual(result.get('outcome'), 'skipped')
                self.assertTrue(result['skipped'] and all('changed by hand' in s['reason'] for s in result['skipped']))
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.row(kind)['current'], '0.1.0')

    def test_settings_and_driver_configuration_stay_byte_for_byte(self):
        settings = self.settings.read_bytes()
        for kind in self.places:
            self.run_action('adopt', kind, '0.1.0')
            self.run_action('swap', kind, '0.1.1')
        self.assertEqual(self.settings.read_bytes(), settings)
        for path, data in self.config.items():
            self.assertEqual(path.read_bytes(), data, path)

    def test_a_bad_checksum_changes_nothing(self):
        self.run_action('adopt', 'driver', '0.1.0')
        before = self.snapshot()
        with self.assertRaises(install.Refused):
            self.run_action('swap', 'driver', '0.1.1', digest='0' * 64)
        self.assertEqual(self.snapshot(), before)

    def test_back_restores_last_good_and_an_unconfirmed_version_blocks_the_next_swap(self):
        self.run_action('adopt', 'skills', '0.1.0')
        self.run_action('swap', 'skills', '0.1.1')
        with self.assertRaisesRegex(install.Refused, 'health confirmation'):
            self.run_action('swap', 'skills', '0.1.2')
        self.assertEqual(self.run_action('back', 'skills').get('outcome'), 'swapped')
        self.assert_on('skills', '0.1.0')
        self.assertEqual((self.row('skills')['current'], self.row('skills')['last_good']), ('0.1.0', '0.1.0'))
        for path, data in self.config.items():
            self.assertEqual(path.read_bytes(), data, path)

    def test_a_folder_in_the_way_or_a_link_inside_is_refused(self):
        self.run_action('adopt', 'driver', '0.1.0')
        (self.root / 'drivers/.openwiz-stage-acme').mkdir(mode=0o700)
        with self.assertRaisesRegex(install.Refused, 'in the way'):
            self.run_action('swap', 'driver', '0.1.1')
        (self.root / 'drivers/.openwiz-stage-acme').rmdir()
        (self.root / 'drivers/acme/notes').symlink_to(self.settings)
        before = self.snapshot()
        with self.assertRaisesRegex(install.Refused, 'holds a link'):
            self.run_action('swap', 'driver', '0.1.1')
        self.assertEqual(self.snapshot(), before)

    def test_an_unrecorded_component_or_a_clashing_file_is_refused(self):
        before = self.snapshot()
        with self.assertRaisesRegex(install.Refused, 'not recorded'):
            self.run_action('swap', 'market-item', '0.1.1')
        install.write(self.root / 'market/demo/README.md', b'mine\n')
        self.run_action('adopt', 'market-item', '0.1.0')
        item = PAYLOADS['market-item']
        with patch.dict(PAYLOADS, {'market-item': lambda v: dict(item(v), **{'README.md': (0o600, 'shipped\n')})}):
            with self.assertRaisesRegex(install.Refused, 'your own file'):
                self.run_action('swap', 'market-item', '0.1.1')
        self.assertEqual((self.root / 'market/demo/README.md').read_bytes(), b'mine\n')
        self.assertEqual({p: d for p, d in self.snapshot().items() if 'state' not in p.parts and 'README' not in p.name},
                         {p: d for p, d in before.items() if 'state' not in p.parts and 'README' not in p.name})


    def test_back_retries_after_exchange_failure(self):
        for kind, stop_at, error in (('driver', 1, OSError(errno.EACCES, 'exchange denied')),
                                     ('market-item', 1, OSError(errno.EACCES, 'exchange denied')),
                                     ('skills', 2, KeyboardInterrupt())):
            with self.subTest(kind=kind):
                self.run_action('adopt', kind, '0.1.0')
                self.run_action('swap', kind, '0.1.1')
                real_exchange = hot_components.exchange
                switched = []

                def interrupted(stage, live):
                    if len(switched) + 1 == stop_at:
                        raise error
                    real_exchange(stage, live)
                    switched.append(live)

                with patch.object(hot_components, 'exchange', side_effect=interrupted):
                    with self.assertRaises(type(error)):
                        self.run_action('back', kind)
                self.assertEqual(len(switched), stop_at - 1)
                self.assertEqual(self.row(kind)['current'], '0.1.1',
                                 'the installed set must retain the candidate until the fallback is live')
                retry = self.run_action('back', kind)
                self.assertEqual(retry['outcome'], 'swapped')
                self.assertEqual(len(retry['switched']), len(self.places[kind]) - len(switched))
                self.assert_on(kind, '0.1.0')
                self.assertEqual(self.row(kind)['current'], '0.1.0')

    def test_back_retries_after_installed_set_write_failure(self):
        self.run_action('adopt', 'skills', '0.1.0')
        self.run_action('swap', 'skills', '0.1.1')
        with patch.object(hot_components.hot_swap, 'write_set', side_effect=OSError(errno.EIO, 'write failed')):
            with self.assertRaises(OSError):
                self.run_action('back', 'skills')
        self.assert_on('skills', '0.1.0')
        self.assertEqual(self.row('skills')['current'], '0.1.1')
        self.assertEqual(self.run_action('back', 'skills')['switched'], [])
        self.assertEqual(self.row('skills')['current'], '0.1.0')

    def test_nested_store_and_live_directories_are_owner_only(self):
        kind = 'market-item'
        place, = self.places[kind]
        item = PAYLOADS[kind]

        def nested(version):
            return {**item(version), 'assets/nested/info.txt': (0o600, version)}

        self.lay(place, {'assets/nested/info.txt': (0o600, '0.1.0')})
        self.lay(place, {'notes/personal/todo.txt': (0o600, 'mine')})
        mask = os.umask(0o022)
        try:
            with patch.dict(PAYLOADS, {kind: nested}):
                self.run_action('adopt', kind, '0.1.0')
                self.run_action('swap', kind, '0.1.1')
        finally:
            os.umask(mask)
        state = self.root / 'state'
        for version in ('0.1.0', '0.1.1'):
            stored = hot_components.store(state, kind, IDS[kind], version)
            for rel in ('.', 'assets', 'assets/nested'):
                with self.subTest(store=version, directory=rel):
                    self.assertEqual(stat.S_IMODE((stored / rel).stat().st_mode), 0o700)
        for rel in ('.', 'assets', 'assets/nested', 'notes', 'notes/personal'):
            with self.subTest(live=rel):
                self.assertEqual(stat.S_IMODE((place / rel).stat().st_mode), 0o700)
        self.assertEqual((place / 'notes/personal/todo.txt').read_text(), 'mine')

    def test_skill_candidates_are_validated_before_adoption(self):
        for rel in ('.claude', '.claude/skills', '.claude/skills/grill', '.codex', 'canonical', 'relative'):
            with self.subTest(path=rel):
                options = {}
                if rel == 'relative':
                    options['codex_home'] = 'relative-codex'
                else:
                    candidate = self.root / 'skills' if rel == 'canonical' else self.home / rel
                    outside = self.root.parent / 'outside'
                    candidate.rename(outside)
                    candidate.symlink_to(outside, target_is_directory=True)
                    if rel == '.codex':
                        options['codex_home'] = candidate
                try:
                    with self.assertRaisesRegex(install.Refused, 'absolute plain path|symlink or non-directory'):
                        hot_components.run('adopt', 'skills', 'grill', self.root, home=self.home,
                                           **options, **self.payload('skills', '0.1.0'))
                finally:
                    if rel != 'relative':
                        candidate.unlink()
                        outside.rename(candidate)
                    record = self.root / 'state/installed-set.json'
                    if record.exists():
                        record.unlink()

    def test_explicit_state_root_validates_ancestors(self):
        actual = self.root / 'state'
        alias = self.root.parent / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        for state in (alias / 'state', Path(os.path.relpath(actual))):
            with self.subTest(absolute=state.is_absolute()):
                try:
                    with self.assertRaisesRegex(install.Refused, 'absolute plain path|symlink or non-directory'):
                        hot_components.run('adopt', 'driver', 'acme', self.root, home=self.home,
                                           state_root=state, **self.payload('driver', '0.1.0'))
                    self.assertFalse((actual / 'installed-set.json').exists())
                finally:
                    if (actual / 'installed-set.json').exists():
                        (actual / 'installed-set.json').unlink()

    def test_payload_rejects_file_directory_overlaps_in_either_order(self):
        kind = 'market-item'
        entries = [('notes', (0o600, 'one')), ('notes/a.txt', (0o600, 'two'))]
        for ordered in (entries, entries[::-1]):
            with self.subTest(first=ordered[0][0]):
                payload = self.payload(kind, '0.1.1', files=dict(ordered))
                with self.assertRaisesRegex(install.Refused, 'overlapping payload member'):
                    hot_components.read_payload(kind, IDS[kind], **payload)

    def test_carried_file_directory_overlaps_are_refused_and_retryable(self):
        kind = 'market-item'
        place, = self.places[kind]
        staging = place.parent / '.openwiz-stage-demo'
        self.run_action('adopt', kind, '0.1.0')
        for version, owner, shipped in (('0.1.1', 'notes/a.txt', 'notes'), ('0.1.2', 'notes', 'notes/a.txt')):
            with self.subTest(owner=owner):
                self.lay(place, {owner: (0o600, 'mine')})
                try:
                    payload = {**PAYLOADS[kind](version), shipped: (0o600, 'new')}
                    try:
                        with self.assertRaisesRegex(install.Refused, 'your own file'):
                            self.run_action('swap', kind, version, files=payload)
                    except OSError as error:
                        self.fail(f'{type(error).__name__} left staging present: {staging.exists()}')
                    self.assertFalse(staging.exists())
                    self.assertEqual((place / owner).read_text(), 'mine')
                finally:
                    (place / owner).unlink()
                    if '/' in owner:
                        (place / owner).parent.rmdir()
                    if staging.exists():
                        shutil.rmtree(staging)
        self.assertEqual(self.run_action('swap', kind, '0.1.3')['outcome'], 'swapped')

    def test_failed_staging_cleans_up_for_a_retry(self):
        kind = 'skills'
        self.run_action('adopt', kind, '0.1.0')
        real_write = install.write
        real_read = hot_components.hot_swap.read_regular_bytes
        places = self.places[kind]
        stage = places[1].parent / '.openwiz-stage-grill'

        def fail_write(path, data, mode=0o600):
            if path == stage / 'scripts/run.sh':
                raise OSError(errno.EIO, 'staging write failed')
            return real_write(path, data, mode)

        def fail_read(path, *args, **kwargs):
            if stage.is_dir() and Path(path).name == 'run.sh':
                raise KeyboardInterrupt()
            return real_read(path, *args, **kwargs)

        for action, version, fault, error in (
                ('swap', '0.1.1', patch.object(install, 'write', side_effect=fail_write), OSError),
                ('back', None, patch.object(hot_components.hot_swap, 'read_regular_bytes', fail_read), KeyboardInterrupt)):
            with self.subTest(action=action):
                payload = self.payload(kind, version) if version else {}
                try:
                    with fault, self.assertRaises(error):
                        self.run_action(action, kind, **payload)
                    self.assertEqual([i for i, p in enumerate(places) if (p.parent / stage.name).exists()], [])
                finally:
                    if stage.exists():
                        shutil.rmtree(stage)
                    self.assertEqual(self.run_action(action, kind, **payload)['outcome'], 'swapped')

    def test_adopt_rejects_unsupported_tar_types_before_extraction(self):
        kind = 'market-item'
        payload = self.payload(kind, '0.1.0')
        before = self.snapshot()
        for member_type in (tarfile.GNUTYPE_SPARSE, tarfile.CONTTYPE):
            with self.subTest(member_type=member_type):
                member = tarfile.TarInfo('listing.json')
                member.type, member.mode = member_type, 0o600
                with patch.object(tarfile.TarFile, '__iter__', return_value=iter([member])), \
                        patch.object(tarfile.TarFile, 'extractfile', return_value=io.BytesIO()) as extract:
                    with self.assertRaisesRegex(install.Refused, 'unsafe payload member'):
                        self.run_action('adopt', kind, **payload)
                    extract.assert_not_called()
                self.assertEqual(self.snapshot(), before)

    def test_swap_checks_remaining_logical_bytes_before_extraction(self):
        kind, version = 'market-item', '0.1.1'
        self.run_action('adopt', kind, '0.1.0')
        files = PAYLOADS[kind](version)
        files['extra.txt'] = (0o600, 'new')
        payload = self.payload(kind, version, files=files)
        before = self.snapshot()
        exact_size = len(files['listing.json'][1].encode()) + 3
        with patch.object(hot_components, 'MAX_LOGICAL_BYTES', exact_size - 1, create=True), \
                patch.object(tarfile.TarFile, 'extractfile', autospec=True,
                             side_effect=tarfile.TarFile.extractfile) as extract:
            with self.assertRaisesRegex(install.Refused, 'logical byte limit'):
                self.run_action('swap', kind, **payload)
            self.assertEqual([call.args[1].name for call in extract.call_args_list], ['listing.json'])
        self.assertEqual(self.snapshot(), before)
        with patch.object(hot_components, 'MAX_LOGICAL_BYTES', exact_size, create=True):
            self.assertEqual(self.run_action('swap', kind, **payload)['outcome'], 'swapped')
        self.assert_on(kind, version)
        self.assertEqual((self.places[kind][0] / 'extra.txt').read_bytes(), b'new')
        self.assertEqual(self.row(kind)['last_good'], '0.1.0')

    def test_short_member_read_leaves_installed_data_for_retry(self):
        kind = 'driver'
        self.run_action('adopt', kind, '0.1.0')
        payload = self.payload(kind, '0.1.1')
        before = self.snapshot()
        extractfile = tarfile.TarFile.extractfile

        def short_read(bundle, member):
            if member.name == 'schema.json':
                return io.BytesIO(b'{')
            return extractfile(bundle, member)

        with patch.object(tarfile.TarFile, 'extractfile', short_read):
            with self.assertRaisesRegex(install.Refused, 'incomplete payload member'):
                self.run_action('swap', kind, **payload)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.run_action('swap', kind, **payload)['outcome'], 'swapped')
        self.assert_on(kind, '0.1.1')
        self.assertEqual(self.row(kind)['last_good'], '0.1.0')
        for path, data in self.config.items():
            self.assertEqual(path.read_bytes(), data, path)
        retained = hot_components.store(self.root / 'state', kind, IDS[kind], '0.1.0')
        self.assertEqual(
            {path: data for path, data in self.snapshot().items() if retained in path.parents},
            {path: data for path, data in before.items() if retained in path.parents},
        )
        self.assertEqual(self.settings.read_bytes(), before[self.settings])

    def test_payload_rejects_oversized_archive_decompressed_bytes_members_and_symlinks(self):
        kind = 'market-item'
        small = self.payload(kind, '0.1.1')
        with patch.object(hot_components, 'MAX_ARCHIVE_BYTES', 16):
            with self.assertRaisesRegex(install.Refused, 'archive exceeds byte limit'):
                hot_components.read_payload(kind, IDS[kind], **small)

        expanded = self.payload(kind, '0.1.2', files={'big.txt': (0o600, 'a' * 16384)})
        self.assertLess(expanded['archive'].stat().st_size, 1024)
        with patch.object(hot_components, 'MAX_PAYLOAD_BYTES', 4096):
            with self.assertRaisesRegex(install.Refused, 'payload exceeds byte limit'):
                hot_components.read_payload(kind, IDS[kind], **expanded)

        many = self.payload(kind, '0.1.3', files={f'f{i}.txt': (0o600, 'x') for i in range(4)})
        with patch.object(hot_components, 'MAX_PAYLOAD_MEMBERS', 3):
            with self.assertRaisesRegex(install.Refused, 'too many payload members'):
                hot_components.read_payload(kind, IDS[kind], **many)

        linked = small['archive'].parent / 'link.tar.gz'
        linked.symlink_to(small['archive'])
        with self.assertRaisesRegex(install.Refused, 'regular file'):
            hot_components.read_payload(kind, IDS[kind], small['manifest'], linked)

        corrupt_dir = Path(tempfile.mkdtemp(dir=self.root.parent))
        corrupt = corrupt_dir / 'bad.tar.gz'
        corrupt.write_bytes(b'not-gzip-data')
        bad_manifest = corrupt_dir / 'component.json'
        bad_manifest.write_text(json.dumps(dict(
            schema=SCHEMA, record='component-manifest', kind=kind, id=IDS[kind],
            version='0.1.4', sha256=install.sha(b'not-gzip-data'))))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(hot_components.main([
                'adopt', '--kind', kind, '--id', IDS[kind], '--root', str(self.root),
                '--manifest', str(bad_manifest), '--archive', str(corrupt)]), 1)

    def test_refuses_symlink_oversized_manifest_and_unsafe_digest_or_origin(self):
        kind = 'market-item'
        small = self.payload(kind, '0.1.1')
        linked_manifest = small['manifest'].parent / 'link-manifest.json'
        linked_manifest.symlink_to(small['manifest'])
        with self.assertRaisesRegex(install.Refused, 'regular file'):
            hot_components.read_payload(kind, IDS[kind], linked_manifest, small['archive'])

        with patch.object(hot_components.hot_swap, 'MAX_JSON_BYTES', 16):
            with self.assertRaisesRegex(install.Refused, 'exceeds byte limit'):
                hot_components.read_payload(kind, IDS[kind], small['manifest'], small['archive'])

        self.run_action('adopt', kind, '0.1.0')
        stored = hot_components.store(self.root / 'state', kind, IDS[kind], '0.1.0')
        digest_file = stored / hot_components.DIGEST
        digest_copy = self.root.parent / 'digest-copy'
        digest_copy.write_text(digest_file.read_text())
        digest_file.unlink()
        digest_file.symlink_to(digest_copy)
        with self.assertRaises(install.Refused):
            hot_components.keep(self.root / 'state', kind, IDS[kind], '0.1.0', digest_copy.read_text(), {})
        digest_file.unlink()
        install.write(digest_file, digest_copy.read_bytes(), 0o600)
        digest_file.chmod(0o644)
        with self.assertRaises(install.Refused):
            hot_components.keep(self.root / 'state', kind, IDS[kind], '0.1.0', digest_copy.read_text(), {})

        source_dir = self.root.parent / 'stage-source'
        source_dir.mkdir(mode=0o700)
        outside = self.root.parent / 'outside.txt'
        outside.write_text('secret')
        (source_dir / 'listing.json').symlink_to(outside)
        place = self.places[kind][0]
        shipped = hot_components.tree(place)
        with self.assertRaisesRegex(install.Refused, 'regular file'):
            hot_components.stage(place, source_dir, shipped, {'listing.json': (0o600, '0' * 64)})

    def test_payload_stays_deterministic_across_clock_ticks(self):
        ticks = iter([1_700_000_000.0, 1_700_000_001.0, 1_700_000_002.0])
        with patch('gzip.time.time', side_effect=lambda: next(ticks, 1_700_000_003.0)):
            first = self.payload('driver', '0.1.1')
            second = self.payload('driver', '0.1.1')
            self.assertEqual(first['archive'].read_bytes(), second['archive'].read_bytes())
            self.test_a_folder_in_the_way_or_a_link_inside_is_refused()


if __name__ == '__main__':
    unittest.main()
