#!/usr/bin/env python3
from contextlib import redirect_stderr, redirect_stdout
import gzip
import hashlib
import importlib.util
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import socket
import stat
import sys
import tarfile
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FIXTURES = ROOT / 'contracts' / 'fixtures' / 'driver-package'
MARKET = '1111111111111111111111111111111111111111'
KIT = 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
REPO = 'example-publisher/example-driver'
spec = importlib.util.spec_from_file_location('driver_fetch', HERE / 'fetch.py')
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)


class ReadmeTests(unittest.TestCase):
    def test_unsafe_confirmation_fields_are_refused(self):
        controls = [chr(code) for code in (*range(32), *range(127, 160)) if code != 10]
        template = 'Driver: synthetic-host\nLogin: {}\nAbilities: {}\n'
        for field in ('Login', 'Abilities'):
            for character in controls:
                with self.subTest(field=field, code=ord(character)):
                    value = 'text' + character + 'more'
                    login, abilities = (value, 'start') if field == 'Login' else ('local', value)
                    self.assertIsNone(fetch.readme_of(template.format(login, abilities).encode(), 'synthetic-host'))
        for login in ('', '   '):
            with self.subTest(login=login):
                self.assertIsNone(fetch.readme_of(template.format(login, 'start').encode(), 'synthetic-host'))

    def test_plain_utf8_readme_accepts_crlf(self):
        readme = 'Driver: synthetic-host\r\nLogin: Café\r\nAbilities: start, stop\r\n'.encode()
        self.assertEqual(fetch.readme_of(readme, 'synthetic-host'), ('Café', ['start', 'stop'], 'start, stop'))

    def test_unicode_formatting_controls_and_line_separators_are_refused(self):
        dangerous = [
            '\u202a', '\u202b', '\u202c', '\u202d', '\u202e',
            '\u2066', '\u2067', '\u2068', '\u2069',
            '\u200b', '\u200c', '\u200d', '\u200e', '\u200f',
            '\u061c', '\u00ad', '\u2060', '\ufeff',
            '\u2028', '\u2029', '\U000e0041',
        ]
        template = 'Driver: synthetic-host\nLogin: {}\nAbilities: {}\n'
        for field in ('Login', 'Abilities'):
            for character in dangerous:
                with self.subTest(field=field, code=hex(ord(character))):
                    value = 'safe' + character + 'text'
                    login, abilities = (value, 'start') if field == 'Login' else ('local', value)
                    self.assertIsNone(fetch.readme_of(template.format(login, abilities).encode(), 'synthetic-host'))

    def test_oversized_readme_and_fields_are_refused(self):
        long_login = ('Driver: synthetic-host\nLogin: ' + 'a' * 250 + '\nAbilities: start\n').encode()
        self.assertIsNone(fetch.readme_of(long_login, 'synthetic-host'))
        long_abilities = ('Driver: synthetic-host\nLogin: local\nAbilities: ' + ', '.join(['a'] * 90) + '\n').encode()
        self.assertIsNone(fetch.readme_of(long_abilities, 'synthetic-host'))
        many_abilities = ('Driver: synthetic-host\nLogin: local\nAbilities: ' + ', '.join('a%d' % i for i in range(40)) + '\n').encode()
        self.assertIsNone(fetch.readme_of(many_abilities, 'synthetic-host'))
        many_lines = ('Driver: synthetic-host\nLogin: local\nAbilities: start\n' + '\n' * 600).encode()
        self.assertIsNone(fetch.readme_of(many_lines, 'synthetic-host'))
        huge_readme = ('Driver: synthetic-host\nLogin: local\nAbilities: start\n' + 'x' * (70 * 1024)).encode()
        self.assertIsNone(fetch.readme_of(huge_readme, 'synthetic-host'))

    def test_show_sanitizes_and_bounds_confirmation_text(self):
        checked = {
            'name': 'synthetic-host', 'publisher': 'example-publisher', 'version': '1.2.3',
            'repository': REPO, 'sha256': 'a' * 64, 'receipt_date': '2030-01-02',
            'kind': 'verified', 'key_host': None,
            'login': 'local\u202e\x1b[31m\u2028\ninjected ' + 'L' * 400,
            'abilities': 'start\u2066\u200b\u2029, ' + 'A' * 400,
        }
        with redirect_stderr(StringIO()) as err:
            fetch.show(checked, False)
        text = err.getvalue()
        for bad in ('\u202e', '\x1b', '\u2028', '\u2066', '\u200b', '\u2029'):
            self.assertNotIn(bad, text)
        lines = text.splitlines()
        login_lines = [line for line in lines if line.startswith('Login: ')]
        ability_lines = [line for line in lines if line.startswith('Abilities: ')]
        self.assertEqual(len(login_lines), 1)
        self.assertEqual(len(ability_lines), 1)
        self.assertLessEqual(len(login_lines[0]), len('Login: ') + 200)
        self.assertLessEqual(len(ability_lines[0]), len('Abilities: ') + 200)
        self.assertFalse(any(line.startswith('injected') for line in lines))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def receipt(package):
    lines = [
        '# listing: ' + package['driver'], '# host: local',
        '# driver: %s@%s' % (package['repository'], package['commit']),
        '# kit: openwizdev/OpenWiz@%s' % KIT,
        '# harness: synthetic', '# model: synthetic',
        '# date: 2030-01-02', '# run by: example-publisher',
        'pass version: synthetic',
        'pass start: the run posted builder status note <note>',
        'pass wake: the run edited builder status note <note>',
        'pass stop: synthetic',
        'pass token: no login or token passed through the driver',
        'Result: 5 of 5 pass']
    return ''.join(line + '\n' for line in lines).encode()


def listing(package, status, publisher='example-publisher', key_host=None):
    body = {
        'name': 'Synthetic host',
        'summary': 'A synthetic driver pinned to one release of its own repository.',
        'tags': ['driver'], 'url': 'https://example.com/synthetic-host',
        'plugs_into': 'OpenWiz driver v1', 'publisher': publisher,
        'stage': 'available', 'status': status, 'package': package}
    if key_host is not None:
        body['key_host'] = key_host
    if status == 'verified':
        body['proof'] = {'receipt': 'receipts/%s/2030-01-02-%s.txt' % (
            package['driver'], package['commit'][:12])}
    return json.dumps(body).encode()


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_GET(self):
        host = (self.headers.get('Host') or '').split(':')[0].lower()
        self.server.seen.append((host, self.path))
        item = self.server.routes.get((host, self.path))
        if isinstance(item, str):
            body = b''
            self.send_response(302)
            self.send_header('Location', item)
        elif item is None:
            body = b'no'
            self.send_response(404)
        else:
            body = item
            self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class FetchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        real = socket.create_connection

        def guarded(address, *args, **kwargs):
            host = address[0] if isinstance(address, tuple) else address
            if host != '127.0.0.1':
                raise AssertionError('network ' + str(address))
            return real(address, *args, **kwargs)

        socket.create_connection = guarded
        cls.addClassCleanup(setattr, socket, 'create_connection', real)

    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.routes, self.server.seen = {}, []
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        self.loopback = '127.0.0.1:%d' % self.server.server_port
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / 'install'
        self.root.mkdir(mode=0o700)
        self.build = self.root.with_name('build')
        self.build.mkdir(mode=0o700)
        self.build.chmod(0o700)
        runtime = self.build / 'runtime'
        runtime.mkdir(mode=0o700)
        runtime.chmod(0o700)
        assets = []
        for rel in fetch.KIT_FILES:
            target = runtime / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            for parent in target.parents:
                if parent == self.build:
                    break
                parent.chmod(0o700)
            data = (b'openwiz.package.v1\n0.2.0\n' + b'c' * 40 + b'\nx86_64-unknown-linux-gnu\n'
                    if rel == 'openwiz-build.txt' else (ROOT / rel).read_bytes())
            target.write_bytes(data)
            target.chmod(0o600)
            assets.append({'path': 'runtime/' + rel, 'bytes': len(data), 'mode': '0600',
                           'sha256': sha(data)})
        manifest_file = self.build / 'install-manifest.json'
        manifest_file.write_text(json.dumps({
            'schema': 'openwiz.install.v1', 'version': '0.2.0', 'source': 'c' * 40,
            'target': 'x86_64-unknown-linux-gnu', 'setup_api': 1,
            'archive': 'openwiz.tar.gz', 'archive_bytes': 1, 'archive_sha256': 'd' * 64,
            'assets': assets}))
        manifest_file.chmod(0o600)
        spy = patch.object(fetch, 'spawn', wraps=fetch.spawn)
        self.calls = spy.start().call_args_list
        self.addCleanup(spy.stop)

    def route(self, host, path, body):
        self.server.routes[(host, path)] = body

    def publish(self, package, folder, status='verified', publisher='example-publisher', redirect=False,
                key_host=None):
        archive = (folder / 'driver.tar.gz').read_bytes()
        manifest = (folder / 'manifest.json').read_bytes()
        sums = (folder / 'SHA256SUMS').read_bytes()
        base = '/%s/releases/download/v%s/' % (package['repository'], package['version'])
        archive_path = base + 'driver.tar.gz'
        if redirect:
            self.route('github.com', archive_path, 'https://release-assets.githubusercontent.com/assets/driver.tar.gz')
            self.route('release-assets.githubusercontent.com', '/assets/driver.tar.gz', archive)
        else:
            self.route('github.com', archive_path, archive)
        self.route('github.com', base + 'manifest.json', manifest)
        self.route('github.com', base + 'SHA256SUMS', sums)
        ref = '/repos/%s/git/ref/tags/v%s' % (package['repository'], package['version'])
        self.route('api.github.com', ref, json.dumps({
            'ref': 'refs/tags/v' + package['version'],
            'object': {'type': 'commit', 'sha': package['commit']}}).encode())
        market_path = '/repos/openwizdev/WizMarket/contents/listings?ref=' + MARKET
        self.route_market_main(MARKET)
        rows = json.loads(self.server.routes.get(('api.github.com', market_path), b'[]'))
        filename = package['driver'] + '.json'
        for name in (filename, 'plain.json'):
            if {'name': name, 'type': 'file'} not in rows:
                rows.append({'name': name, 'type': 'file'})
        self.route('api.github.com', market_path, json.dumps(rows).encode())
        self.route('raw.githubusercontent.com', '/openwizdev/WizMarket/%s/listings/%s' % (MARKET, filename),
                   listing(package, status, publisher, key_host))
        self.route('raw.githubusercontent.com',
                   '/openwizdev/WizMarket/%s/listings/plain.json' % MARKET,
                   b'{"name":"Plain","summary":"A synthetic listing with no package.","tags":["skill"],'
                   b'"url":"https://example.com/plain","plugs_into":"OpenWiz","publisher":"example-publisher",'
                   b'"stage":"available","status":"listed"}')
        if status == 'verified':
            path = '/openwizdev/WizMarket/%s/receipts/%s/2030-01-02-%s.txt' % (
                MARKET, package['driver'], package['commit'][:12])
            self.route('raw.githubusercontent.com', path, receipt(package))

    def command(self, *args):
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            code = fetch.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def add(self, name='synthetic-host', answer=None):
        stdin = StringIO((answer + '\n') if answer is not None else '')
        args = ['add', name, '--root', str(self.root), '--build', str(self.build),
                '--market-commit', MARKET, '--loopback', self.loopback]
        with patch('sys.stdin', stdin), patch.object(stdin, 'isatty', return_value=answer is not None):
            return self.command(*args)

    def update(self, *args, answers=None):
        stdin = StringIO(answers or '')
        with patch('sys.stdin', stdin), patch.object(stdin, 'isatty', return_value=answers is not None):
            return self.command('update', '--root', str(self.root), '--build', str(self.build),
                                '--market-commit', MARKET, '--loopback', self.loopback, *args)

    def package(self, case='good'):
        return json.loads((FIXTURES / case / 'package.json').read_text())

    def release(self, name, version, commit, readme=None, driver_bytes=None):
        folder = Path(self.tmp.name) / (name + '-' + version)
        folder.mkdir(exist_ok=True)
        manifest = json.loads((FIXTURES / 'good' / 'manifest.json').read_text())
        manifest.update(driver=name, version=version)
        with tarfile.open(FIXTURES / 'good' / 'driver.tar.gz', 'r:gz') as fixture:
            with tarfile.open(folder / 'driver.tar.gz', 'w:gz', format=tarfile.USTAR_FORMAT,
                              compresslevel=1) as archive:
                for entry in manifest['files']:
                    member = fixture.getmember(entry['path'])
                    data = fixture.extractfile(member).read().replace(b'synthetic-host', name.encode())
                    if member.name == 'README.md' and readme is not None:
                        data = readme
                    if member.name == 'driver' and driver_bytes is not None:
                        data = driver_bytes
                    entry['sha256'] = sha(data)
                    member.size = len(data)
                    archive.addfile(member, BytesIO(data))
        raw = json.dumps(manifest).encode()
        (folder / 'manifest.json').write_bytes(raw)
        archive_sha = sha((folder / 'driver.tar.gz').read_bytes())
        (folder / 'SHA256SUMS').write_text('%s  driver.tar.gz\n%s  manifest.json\n' % (archive_sha, sha(raw)))
        repository = REPO if name == 'synthetic-host' else 'example-publisher/' + name
        package = dict(self.package(), driver=name, version=version, commit=commit,
                       repository=repository, sha256=archive_sha,
                       asset_url='https://github.com/%s/releases/download/v%s/driver.tar.gz' % (repository, version))
        return package, folder

    def pin(self, package):
        pins = {'contract': 'openwiz.driver-package.v1', 'pins': [{
            'package': package, 'publisher': 'example-publisher',
            'evidence': {'bundled_version': '0.1.1'}}]}
        raw = json.dumps(pins).encode()
        path = self.build / 'runtime' / 'pins.json'
        path.write_bytes(raw)
        path.chmod(0o600)
        self.set_manifest_asset('runtime/pins.json', raw, '0600')
        return path

    def assert_refused(self, result, phrase):
        code, out, err = result
        self.assertEqual(code, 1, out)
        body = json.loads(out)
        self.assertEqual(set(body), {'error', 'next'})
        for value in body.values():
            self.assertTrue(1 <= len(value) <= 300)
            self.assertNotIn('\n', value)
        self.assertIn(phrase, out + err)
        return err

    def assert_ok(self, result):
        code, out, err = result
        self.assertEqual(code, 0, out)
        return json.loads(out), err

    def test_a_good_package_installs_only_after_yes(self):
        package = self.package()
        self.publish(package, FIXTURES / 'good', redirect=True)
        err = self.assert_refused(self.add(), 'after the confirmation')
        for detail in ('example-publisher', '1.2.3', '2030-01-02', 'no login (fixture only)', 'start, wake, stop'):
            self.assertIn(detail, err)
        self.assertEqual(self.calls, [])
        self.assertEqual(list(self.root.iterdir()), [])
        self.assert_ok(self.add(answer='yes'))
        driver = self.root / 'drivers/synthetic-host/driver'
        manifest = json.loads((FIXTURES / 'good/manifest.json').read_text())
        self.assertEqual(sha(driver.read_bytes()), manifest['files'][0]['sha256'])
        self.assertEqual(stat.S_IMODE(driver.stat().st_mode), 0o700)
        approval = json.loads((driver.parent / 'approval.json').read_text())
        expected = {key: package[key] for key in ('repository', 'version', 'sha256')}
        self.assertEqual(approval, dict(expected, publisher='example-publisher'))
        for rel in fetch.KIT_FILES:
            kit_file = driver.parent / '..' / '..' / rel
            self.assertEqual(kit_file.read_bytes(), (self.build / 'runtime' / rel).read_bytes())
            self.assertEqual(stat.S_IMODE(kit_file.stat().st_mode), 0o600)
        result, _ = self.assert_ok(self.command('list', '--root', str(self.root)))
        self.assertEqual(result['drivers'], [dict(approval, name='synthetic-host')])
        self.assertIn('release-assets.githubusercontent.com', [host for host, _ in self.server.seen])

    def test_each_broken_fixture_is_refused_and_not_run(self):
        cases = json.loads((FIXTURES / 'cases.json').read_text())
        for case, reason in cases.items():
            if reason is None:
                continue
            with self.subTest(case=case):
                self.server.seen.clear()
                self.publish(self.package(case), FIXTURES / case)
                self.assert_refused(self.add(answer='yes'), fetch.REASONS[reason][0])
                self.assertEqual(self.calls, [])
                self.assertEqual(list(self.root.iterdir()), [])
                if case == 'off-repository':
                    self.assertFalse(any('driver.tar.gz' in path for _, path in self.server.seen))

    def test_a_listed_driver_needs_its_own_yes(self):
        self.publish(self.package(), FIXTURES / 'good', status='listed')
        self.assert_refused(self.add(answer='yes'), 'has not passed the kit')
        self.assertEqual(self.add(answer='install-unverified')[0], 0)
        self.assertEqual(len(self.calls), 1)

    def test_invalid_readme_is_refused_before_add_or_update(self):
        readme = b'Driver: synthetic-host\nLogin: local\x7f\nAbilities: start, wake, stop\n'
        package, folder = self.release('synthetic-host', '1.3.0', 'd' * 40, readme=readme)
        self.publish(package, folder, status='listed')
        with self.subTest(command='add'):
            self.assertEqual(self.assert_refused(self.add(), 'README'), '')
            self.assertEqual(self.calls, [])
            self.assertEqual(list(self.root.iterdir()), [])
        self.publish(self.package(), FIXTURES / 'good')
        self.assert_ok(self.add(answer='yes'))
        driver = self.root / 'drivers/synthetic-host/driver'
        original = driver.read_bytes(), (driver.parent / 'approval.json').read_bytes()
        self.publish(package, folder, status='listed')
        with self.subTest(command='update'):
            self.assertEqual(self.assert_refused(self.update(), 'README'), '')
            self.assertEqual(len(self.calls), 1)
            self.assertEqual((driver.read_bytes(), (driver.parent / 'approval.json').read_bytes()), original)

    def test_update_moves_the_same_publisher_and_asks_otherwise(self):
        self.publish(self.package(), FIXTURES / 'good')
        self.assertEqual(self.add(answer='yes')[0], 0)
        moved, folder = self.release('synthetic-host', '1.3.0', 'd' * 40)
        self.publish(moved, folder)
        result, err = self.assert_ok(self.update())
        self.assertIn('moved from 1.2.3 to 1.3.0, same publisher example-publisher', err)
        result, _ = self.assert_ok(self.update())
        self.assertEqual(result['unchanged'], [{'name': 'synthetic-host', 'version': '1.3.0'}])
        changed, folder = self.release('synthetic-host', '1.4.0', 'e' * 40)
        self.publish(changed, folder, publisher='other-publisher')
        err = self.assert_refused(self.update(), 'own yes')
        self.assertIn('other-publisher', err)
        result, _ = self.assert_ok(self.update(answers='yes\n'))
        self.assertEqual(result['updated'][0]['publisher'], 'other-publisher')

    def test_build_and_installed_kit_mismatches_are_refused(self):
        self.publish(self.package(), FIXTURES / 'good')
        rel = 'kernel/driver-kit/hosts.json'
        source = self.build / 'runtime' / rel
        original = source.read_bytes()
        source.write_bytes(b'{}')
        self.assert_refused(self.add(answer='yes'), 'does not match the install manifest')
        self.assertEqual(self.calls, [])
        self.assertEqual(list(self.root.iterdir()), [])
        source.write_bytes(original)
        self.assertEqual(self.add(answer='yes')[0], 0)
        installed = self.root / rel
        installed.write_bytes(b'{}')
        self.assert_refused(self.add(answer='yes'), 'installed kit')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(installed.read_bytes(), b'{}')

    def test_update_uses_core_and_pins_before_wizmarket(self):
        package = self.package()
        self.publish(package, FIXTURES / 'good')
        self.pin(package)
        self.assertEqual(self.add()[0], 0)
        self.assertFalse(any('/listings' in path for _, path in self.server.seen))
        moved, folder = self.release('synthetic-host', '1.3.0', 'd' * 40)
        self.publish(moved, folder)
        self.server.seen.clear()
        result, _ = self.assert_ok(self.update())
        self.assertEqual(result['unchanged'], [{'name': 'synthetic-host', 'version': '1.2.3'}])
        self.assertEqual(self.server.seen, [])
        pin = self.pin(moved)
        core = self.build / 'runtime/adapters/synthetic-host/driver'
        core.parent.mkdir(parents=True)
        core.parent.parent.chmod(0o700)
        core.parent.chmod(0o700)
        core_bytes = b'#!/bin/sh\n'
        core.write_bytes(core_bytes)
        core.chmod(0o700)
        self.set_manifest_asset('runtime/adapters/synthetic-host/driver', core_bytes, '0700')
        self.assert_refused(self.add(answer='yes'), 'core driver')
        self.assertEqual(json.loads(self.update()[1])['updated'], [])
        self.assertEqual(self.server.seen, [])
        core.unlink()
        self.remove_manifest_asset('runtime/adapters/synthetic-host/driver')
        result, err = self.assert_ok(self.update())
        self.assertEqual(result['updated'][0]['version'], '1.3.0')
        self.assertNotIn('same publisher', err)
        self.assertFalse(any('/listings' in path for _, path in self.server.seen))
        pin.unlink()
        self.remove_manifest_asset('runtime/pins.json')
        newer, folder = self.release('synthetic-host', '1.4.0', 'e' * 40)
        self.publish(newer, folder)
        self.assert_refused(self.update(), 'own yes')

    def test_losing_verification_needs_its_own_yes_for_the_same_release(self):
        package = self.package()
        self.publish(package, FIXTURES / 'good')
        self.assertEqual(self.add(answer='yes')[0], 0)
        self.publish(package, FIXTURES / 'good', status='listed')
        for answers in (None, 'yes\n'):
            self.assert_refused(self.update(answers=answers), 'has not passed the kit')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.update(answers='install-unverified\n')[0], 0)
        result, err = self.assert_ok(self.update())
        self.assertEqual(result['unchanged'], [{'name': 'synthetic-host', 'version': '1.2.3'}])
        self.assertNotIn('has not passed the kit', err)

    def test_each_changed_driver_needs_a_separate_answer(self):
        second, folder = self.release('synthetic-other', '2.0.0', 'e' * 40)
        for package, source in ((self.package(), FIXTURES / 'good'), (second, folder)):
            self.publish(package, source)
            self.assertEqual(self.add(package['driver'], answer='yes')[0], 0)
            self.publish(package, source, status='listed', publisher='other-publisher')
        self.assert_refused(self.update('--answer', 'install-unverified'), 'not understood')
        result, err = self.assert_ok(self.update(answers='install-unverified\nno\n'))
        for detail in ('Name: synthetic-host', 'Name: synthetic-other', second['sha256']):
            self.assertIn(detail, err)
        self.assertEqual([item['name'] for item in result['updated']], ['synthetic-host'])
        self.assertEqual(result['unchanged'], [{'name': 'synthetic-other', 'version': '2.0.0'}])
        _, out, _ = self.command('list', '--root', str(self.root))
        self.assertEqual([item['publisher'] for item in json.loads(out)['drivers']],
                         ['other-publisher', 'example-publisher'])
        self.assertEqual(len(self.calls), 3)

    def test_off_github_redirect_failed_receipt_and_missing_root_are_refused(self):
        self.publish(self.package(), FIXTURES / 'good')
        self.assert_refused(self.command('list', '--root', str(self.root / 'missing')), 'private directory')
        self.root.rmdir()
        self.assert_refused(self.add(answer='yes'), 'private directory')
        self.root.mkdir(mode=0o700)
        self.route('github.com', '/%s/releases/download/v1.2.3/driver.tar.gz' % REPO,
                   'https://evil.example/driver.tar.gz')
        self.assert_refused(self.add(answer='yes'), 'off GitHub')
        self.assertNotIn('evil.example', [host for host, _ in self.server.seen])
        path = '/openwizdev/WizMarket/%s/receipts/synthetic-host/2030-01-02-%s.txt' % (
            MARKET, self.package()['commit'][:12])
        self.route('raw.githubusercontent.com', path, receipt(self.package()).replace(b'pass start:', b'fail start:'))
        self.assert_refused(self.add(answer='yes'), 'receipt')
        self.assertEqual(self.calls, [])
        self.assertEqual(list(self.root.iterdir()), [])

    def key_host(self, **change):
        return dict(json.loads((FIXTURES / 'key_host.json').read_text()), **change)

    def saved(self, name='synthetic-host'):
        folder = self.root / 'drivers' / name
        return {path.name: path.read_bytes() for path in sorted(folder.iterdir())}

    def test_the_yes_shows_the_key_host_and_saves_it_for_the_key_helper(self):
        # comment-ok: catches: a key host installed unseen, or saved in a shape the key helper ignores.
        entry = self.key_host()
        self.publish(self.package(), FIXTURES / 'good', key_host=entry)
        err = self.assert_refused(self.add(), 'after the confirmation')
        for line in ('Key host: https://api.example.invalid',
                     'Key names: variable SYNTHETIC_HOST_KEY, keychain entry synthetic-host'):
            self.assertIn(line, err)
        self.assertEqual((self.calls, list(self.root.iterdir())), ([], []))
        self.assert_ok(self.add(answer='yes'))
        folder = self.root / 'drivers/synthetic-host'
        record = folder / 'key-host.json'
        self.assertEqual(stat.S_IMODE(record.stat().st_mode), 0o600)
        approval = json.loads((folder / 'approval.json').read_text())
        self.assertEqual(json.loads(record.read_text()), {'approval': approval, 'key_host': entry})
        spec = importlib.util.spec_from_file_location('installed_hostkey', self.root / 'kernel/driver-kit/hostkey.py')
        hostkey = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hostkey)
        kernel = hostkey.registry(str(self.root / 'kernel/driver-kit/hosts.json'))
        found, faults = hostkey.installed_hosts(kernel, str(self.root / 'drivers'))
        self.assertEqual((found, faults), ({'synthetic-host': dict(entry, header='authorization-bearer')}, {}))

    def test_a_key_host_another_host_uses_is_refused_at_the_yes(self):
        # comment-ok: catches: a listing reusing another host's variable, keychain entry or name.
        other, folder = self.release('synthetic-other', '2.0.0', 'e' * 40)
        self.publish(other, folder, key_host=self.key_host(variable='OTHER_HOST_KEY', keychain='synthetic-shared'))
        self.assert_ok(self.add('synthetic-other', answer='yes'))
        kept = self.saved('synthetic-other')
        capy, capy_folder = self.release('capy', '1.0.0', 'f' * 40)
        cases = (('variable', self.package(), FIXTURES / 'good', self.key_host(variable='CONDUCTOR_API_KEY')),
                 ('keychain', self.package(), FIXTURES / 'good', self.key_host(keychain='synthetic-shared')),
                 ('name', capy, capy_folder, self.key_host()))
        for clash, package, source, entry in cases:
            with self.subTest(clash=clash):
                self.publish(package, source, key_host=entry)
                self.assert_refused(self.add(package['driver'], answer='yes'), 'already used by another host')
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(sorted(p.name for p in (self.root / 'drivers').iterdir()), ['synthetic-other'])
        self.assertEqual(self.saved('synthetic-other'), kept)

    def test_a_malformed_key_host_is_refused(self):
        # comment-ok: catches: a key host with a port, an extra field or a bad name being installed.
        for entry in (self.key_host(origin='https://api.example.invalid:8443'), self.key_host(variable='lower'),
                      dict(self.key_host(), header='authorization-bearer'), 'https://api.example.invalid'):
            with self.subTest(entry=entry):
                self.publish(self.package(), FIXTURES / 'good', key_host=entry)
                self.assert_refused(self.add(answer='yes'), 'key host block is malformed')
                self.assertEqual((self.calls, list(self.root.iterdir())), ([], []))

    def test_a_changed_key_host_needs_its_own_yes_on_update(self):
        # comment-ok: catches: an automatic same-publisher move silently pointing the key at a new address or key names.
        self.publish(self.package(), FIXTURES / 'good', key_host=self.key_host())
        self.assert_ok(self.add(answer='yes'))
        before = self.saved()
        moved, folder = self.release('synthetic-host', '1.3.0', 'd' * 40)
        self.publish(moved, folder, key_host=self.key_host(origin='https://api.moved.invalid'))
        err = self.assert_refused(self.update(), 'own yes')
        self.assertIn('Key host: https://api.moved.invalid', err)
        self.assertEqual(self.saved(), before)
        self.assert_ok(self.update(answers='yes\n'))
        record = json.loads((self.root / 'drivers/synthetic-host/key-host.json').read_text())
        self.assertEqual(record['key_host']['origin'], 'https://api.moved.invalid')
        self.publish(self.package(), FIXTURES / 'good')
        self.assert_ok(self.update(answers='yes\n'))
        self.assertNotIn('key-host.json', self.saved())

    def test_a_failed_read_or_write_keeps_the_installed_drivers_and_a_retry_succeeds(self):
        # comment-ok: catches: a clash check skipping an unreadable record, or a half-written install.
        other, folder = self.release('synthetic-other', '2.0.0', 'e' * 40)
        self.publish(other, folder, key_host=self.key_host(variable='OTHER_HOST_KEY', keychain='synthetic-shared'))
        self.assert_ok(self.add('synthetic-other', answer='yes'))
        record = self.root / 'drivers/synthetic-other/key-host.json'
        good = record.read_bytes()
        record.write_bytes(b'{"approval":')
        self.publish(self.package(), FIXTURES / 'good', key_host=self.key_host())
        self.assert_refused(self.add(answer='yes'), 'saved key host for synthetic-other')
        self.assertFalse((self.root / 'drivers/synthetic-host').exists())
        self.assert_ok(self.add('synthetic-other', answer='yes'))
        self.assertEqual(record.read_bytes(), good)
        real = fetch.write_file

        def failing(path, data, mode):
            if path.name == 'key-host.json':
                raise OSError('synthetic full disk')
            return real(path, data, mode)

        with patch.object(fetch, 'write_file', failing):
            self.assert_refused(self.add(answer='yes'), 'could not be written')
        self.assertEqual(sorted(p.name for p in (self.root / 'drivers').iterdir()), ['synthetic-other'])
        self.assertEqual(record.read_bytes(), good)
        self.assert_ok(self.add(answer='yes'))
        self.assertIn('key-host.json', self.saved())


    def helper_hosts(self):
        spec = importlib.util.spec_from_file_location('installed_hostkey', self.root / 'kernel/driver-kit/hostkey.py')
        hostkey = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hostkey)
        kernel = hostkey.registry(str(self.root / 'kernel/driver-kit/hosts.json'))
        found, faults = hostkey.installed_hosts(kernel, str(self.root / 'drivers'))
        return sorted(found), sorted(faults)

    def test_update_refuses_a_saved_key_host_the_key_helper_refuses_until_re_added(self):
        self.publish(self.package(), FIXTURES / 'good', key_host=self.key_host())
        self.assert_ok(self.add(answer='yes'))
        folder = self.root / 'drivers/synthetic-host'
        record, approval = folder / 'key-host.json', folder / 'approval.json'
        good = json.loads(record.read_text())

        def older(path):
            path.write_text(json.dumps(dict(good, approval=dict(good['approval'], version='1.0.0'))))

        def extra(path):
            path.write_text(json.dumps(dict(good, approval=dict(good['approval'], login='x'))))

        cases = (('older approval', record, older), ('extra approval field', record, extra),
                 ('shared record', record, lambda path: path.chmod(0o644)),
                 ('shared approval', approval, lambda path: path.chmod(0o644)))
        for case, path, damage in cases:
            with self.subTest(case=case):
                damage(path)
                self.assertNotEqual(self.helper_hosts(), (['synthetic-host'], []))
                self.assert_refused(self.update(), 'saved key host for synthetic-host')
                self.assert_refused(self.update(), 'add that driver again')
                self.assert_ok(self.add(answer='yes'))
                self.assertEqual(self.helper_hosts(), (['synthetic-host'], []))
                result, _ = self.assert_ok(self.update())
                self.assertEqual(result['unchanged'], [{'name': 'synthetic-host', 'version': '1.2.3'}])

    def test_a_pin_keeps_the_approved_key_host_for_the_key_helper(self):
        entry = self.key_host()
        self.publish(self.package(), FIXTURES / 'good', key_host=entry)
        self.assert_ok(self.add(answer='yes'))
        record = self.root / 'drivers/synthetic-host/key-host.json'
        self.pin(self.package())
        result, _ = self.assert_ok(self.update())
        self.assertEqual([item['version'] for item in result['updated']], ['1.2.3'])
        self.assertEqual(self.helper_hosts(), (['synthetic-host'], []))
        self.assertEqual(json.loads(record.read_text())['key_host'], entry)
        result, _ = self.assert_ok(self.update())
        self.assertEqual(result, {'updated': [], 'unchanged': [{'name': 'synthetic-host', 'version': '1.2.3'}]})
        moved, folder = self.release('synthetic-host', '1.3.0', 'd' * 40)
        self.publish(moved, folder, key_host=entry)
        self.pin(moved)
        result, _ = self.assert_ok(self.update())
        self.assertEqual([item['version'] for item in result['updated']], ['1.3.0'])
        approval = json.loads((self.root / 'drivers/synthetic-host/approval.json').read_text())
        self.assertEqual(json.loads(record.read_text()), {'approval': approval, 'key_host': entry})
        self.assertEqual(self.helper_hosts(), (['synthetic-host'], []))
        self.assert_ok(self.add())
        self.assertEqual(json.loads(record.read_text())['key_host'], entry)
        self.assertEqual(self.helper_hosts(), (['synthetic-host'], []))
        record.chmod(0o644)
        kept = self.saved()
        self.assert_refused(self.add(), "remove that driver's folder")
        self.assertEqual(self.saved(), kept)
        record.chmod(0o600)
        self.assert_ok(self.add())
        self.assertEqual(self.helper_hosts(), (['synthetic-host'], []))

    def test_list_and_update_refuse_unsafe_approval_files(self):
        self.publish(self.package(), FIXTURES / 'good')
        self.assert_ok(self.add(answer='yes'))
        folder = self.root / 'drivers/synthetic-host'
        approval = folder / 'approval.json'
        good = approval.read_bytes()

        approval.chmod(0o644)
        self.assert_refused(self.command('list', '--root', str(self.root)), 'saved approval for synthetic-host')
        self.assert_refused(self.update(), 'saved approval for synthetic-host')
        approval.chmod(0o600)

        alias = folder / 'approval-hardlink.json'
        alias.hardlink_to(approval)
        try:
            self.assert_refused(self.command('list', '--root', str(self.root)), 'saved approval for synthetic-host')
        finally:
            alias.unlink()

        target = Path(self.tmp.name) / 'other-approval.json'
        target.write_bytes(good)
        target.chmod(0o600)
        approval.unlink()
        approval.symlink_to(target)
        self.assert_refused(self.command('list', '--root', str(self.root)), 'saved approval for synthetic-host')
        approval.unlink()
        approval.write_bytes(good)
        approval.chmod(0o600)

        trust = folder / fetch.TRUST_FILE
        trust_good = trust.read_bytes()
        trust_target = Path(self.tmp.name) / 'other-trust'
        trust_target.write_bytes(trust_good)
        trust_target.chmod(0o600)
        trust.unlink()
        trust.symlink_to(trust_target)
        self.assertIsNone(fetch.approval_source(self.root, 'synthetic-host'))
        trust.unlink()
        trust.write_bytes(trust_good)
        trust.chmod(0o600)
        self.assertEqual(fetch.approval_source(self.root, 'synthetic-host'), 'verified')

    def test_staging_uses_isolated_private_temp_home_and_cleans_up(self):
        log_path = Path(self.tmp.name) / 'stage-homes.jsonl'
        script = (
            '#!/usr/bin/env python3\n'
            'import json, os, stat, sys\n'
            'home = os.environ.get("HOME", "")\n'
            'meta = os.lstat(home)\n'
            'with open(%r, "a") as out:\n'
            '    out.write(json.dumps({"home": home, "mode": stat.S_IMODE(meta.st_mode), '
            '"uid": meta.st_uid, "dir": stat.S_ISDIR(meta.st_mode)}) + "\\n")\n'
            'with open(os.path.join(home, "probe"), "w") as probe:\n'
            '    probe.write("ok")\n'
            'if os.path.exists(%r):\n'
            '    sys.exit(2)\n'
            'print(json.dumps({"driver": "synthetic-host", "records": ["openwiz:records v1"], '
            '"can": ["start", "wake", "stop"]}))\n'
        ) % (str(log_path), str(Path(self.tmp.name) / 'fail-stage'))
        package, folder = self.release('synthetic-host', '1.5.0', 'a' * 40, driver_bytes=script.encode())
        self.publish(package, folder)
        self.assert_ok(self.add(answer='yes'))
        self.assert_ok(self.add(answer='yes'))
        (Path(self.tmp.name) / 'fail-stage').write_text('fail')
        self.assert_refused(self.add(answer='yes'), 'driver version answer failed')
        records = [json.loads(line) for line in log_path.read_text().splitlines()]
        self.assertEqual(len(records), 3)
        shared = {Path('/tmp').resolve(), Path(tempfile.gettempdir()).resolve()}
        homes = []
        for record in records:
            home = Path(record['home'])
            self.assertNotEqual(record['home'], '/tmp')
            self.assertNotIn(home.resolve(strict=False), shared)
            self.assertTrue(record['dir'])
            self.assertEqual(record['mode'], 0o700)
            self.assertEqual(record['uid'], os.getuid())
            self.assertFalse(home.exists())
            homes.append(record['home'])
        self.assertEqual(len(set(homes)), 3)

    def test_archive_verification_caps_uncompressed_size_and_rejects_bombs(self):
        bomb_size = getattr(fetch, 'UNCOMPRESSED_LIMIT', 32 * 1024 * 1024) + 4096
        raw_bomb = gzip.compress(b'\x00' * bomb_size, compresslevel=1)
        self.assertLess(len(raw_bomb), fetch.LIMIT)
        with self.assertRaises(fetch.Malformed):
            fetch.archive_members(raw_bomb)
        with self.assertRaises(fetch.Malformed):
            fetch.archive_members(raw_bomb[:20])
        package, folder = self.release('synthetic-host', '1.6.0', 'f' * 40, driver_bytes=b'\x00' * bomb_size)
        self.assertLess((folder / 'driver.tar.gz').stat().st_size, fetch.LIMIT)
        self.publish(package, folder)
        self.assert_refused(self.add(answer='yes'), fetch.REASONS['malformed-archive'][0])
        self.assertEqual(self.calls, [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_staging_caps_version_output_and_refuses_flood(self):
        script = (
            '#!/usr/bin/env python3\n'
            'import sys\n'
            'sys.stderr.write("e" * (256 * 1024))\n'
            'sys.stdout.write(" " * (256 * 1024))\n'
            'sys.stdout.write(\'{"driver":"synthetic-host","records":["openwiz:records v1"],"can":["start","wake","stop"]}\')\n'
        ).encode()
        package, folder = self.release('synthetic-host', '1.7.0', 'c' * 40, driver_bytes=script)
        self.publish(package, folder)
        self.assert_refused(self.add(answer='yes'), 'driver version answer')
        self.assertEqual(list(self.root.iterdir()), [])

    def test_bidi_and_oversized_readme_are_refused_before_confirmation(self):
        cases = (
            ('bidi', 'Driver: synthetic-host\nLogin: safe\u202etext\nAbilities: start, wake, stop\n'.encode()),
            ('oversized-login', ('Driver: synthetic-host\nLogin: ' + 'x' * 250 + '\nAbilities: start, wake, stop\n').encode()),
        )
        for index, (label, readme) in enumerate(cases):
            with self.subTest(case=label):
                package, folder = self.release('synthetic-host', '1.8.%d' % index, ('%d' % index) * 40, readme=readme)
                self.publish(package, folder, status='listed')
                self.assertEqual(self.assert_refused(self.add(), 'README'), '')
                self.assertEqual(self.calls, [])
                self.assertEqual(list(self.root.iterdir()), [])

    def set_manifest_asset(self, rel, data, mode='0600'):
        manifest_path = self.build / 'install-manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['assets'] = [item for item in manifest['assets'] if item.get('path') != rel]
        manifest['assets'].append({'path': rel, 'bytes': len(data), 'mode': mode, 'sha256': sha(data)})
        manifest_path.write_text(json.dumps(manifest))
        manifest_path.chmod(0o600)

    def remove_manifest_asset(self, rel):
        manifest_path = self.build / 'install-manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['assets'] = [item for item in manifest['assets'] if item.get('path') != rel]
        manifest_path.write_text(json.dumps(manifest))
        manifest_path.chmod(0o600)

    def route_market_main(self, main_sha=MARKET):
        self.route('api.github.com', '/repos/openwizdev/WizMarket/git/ref/heads/main', json.dumps({
            'ref': 'refs/heads/main',
            'object': {'type': 'commit', 'sha': main_sha}}).encode())

    def route_market_compare(self, main_sha, commit, status, ahead_by=0, behind_by=0,
                             base_sha=None, merge_base_sha=None):
        self.route('api.github.com', '/repos/openwizdev/WizMarket/compare/%s...%s' % (main_sha, commit), json.dumps({
            'status': status,
            'ahead_by': ahead_by,
            'behind_by': behind_by,
            'base_commit': {'sha': main_sha if base_sha is None else base_sha},
            'merge_base_commit': {'sha': commit if merge_base_sha is None else merge_base_sha}}).encode())

    def add_with_tty(self, name='synthetic-host', response='', isatty=True, market_commit=MARKET, build=None, extra=()):
        seen_before_read = []
        out_buf = StringIO()
        err_buf = StringIO()

        class GuardedInput:
            def __init__(self, text, tty):
                self._buf = StringIO(text)
                self._tty = tty

            def isatty(self):
                return self._tty

            def readline(self):
                seen_before_read.append(err_buf.getvalue())
                return self._buf.readline()

        stdin = GuardedInput(response, isatty)
        args = ['add', name, '--root', str(self.root), '--build', str(self.build if build is None else build),
                '--market-commit', market_commit, '--loopback', self.loopback, *extra]
        with patch('sys.stdin', stdin), redirect_stdout(out_buf), redirect_stderr(err_buf):
            code = fetch.main(args)
        return (code, out_buf.getvalue(), err_buf.getvalue()), seen_before_read

    def test_add_refuses_non_interactive_unbound_consent_and_shows_warning_before_prompt(self):
        package = self.package()
        self.publish(package, FIXTURES / 'good', status='listed')
        self.route_market_main(MARKET)

        for flag_answer in ('yes', 'install-unverified'):
            with self.subTest(cli_answer=flag_answer):
                res, _ = self.add_with_tty(extra=('--answer', flag_answer), isatty=False)
                self.assert_refused(res, 'not understood')
                self.assertEqual(self.calls, [])
                self.assertEqual(list(self.root.iterdir()), [])

        with self.subTest(case='non_tty_piped_listed'):
            res, prompts = self.add_with_tty(response='install-unverified\n', isatty=False)
            err = self.assert_refused(res, 'has not passed the kit')
            self.assertIn('Warning: synthetic-host has not passed the kit.', err)
            self.assertIn('Repository: ' + REPO, err)
            self.assertIn('SHA-256: ' + package['sha256'], err)
            self.assertEqual(prompts, [])
            self.assertEqual(self.calls, [])
            self.assertEqual(list(self.root.iterdir()), [])

        for wrong in ('yes\n', 'no\n', ''):
            with self.subTest(tty_listed_wrong=wrong):
                res, prompts = self.add_with_tty(response=wrong, isatty=True)
                self.assert_refused(res, 'has not passed the kit')
                self.assertEqual(len(prompts), 1)
                self.assertIn('Warning: synthetic-host has not passed the kit.', prompts[0])
                self.assertIn('SHA-256: ' + package['sha256'], prompts[0])
                self.assertEqual(self.calls, [])
                self.assertEqual(list(self.root.iterdir()), [])

        with self.subTest(case='tty_listed_explicit_after_warning'):
            res, prompts = self.add_with_tty(response='install-unverified\n', isatty=True)
            self.assert_ok(res)
            self.assertEqual(len(prompts), 1)
            for detail in ('Warning: synthetic-host has not passed the kit.',
                           'Name: synthetic-host', 'Publisher: example-publisher',
                           'Repository: ' + REPO, 'SHA-256: ' + package['sha256'],
                           'Type install-unverified'):
                self.assertIn(detail, prompts[0])
            self.assertEqual(len(self.calls), 1)

        self.publish(package, FIXTURES / 'good', status='verified')
        with self.subTest(case='non_tty_piped_verified'):
            res, prompts = self.add_with_tty(response='yes\n', isatty=False)
            self.assert_refused(res, 'after the confirmation')
            self.assertEqual(prompts, [])

        with self.subTest(case='tty_verified_declined'):
            res, prompts = self.add_with_tty(response='no\n', isatty=True)
            self.assert_refused(res, 'after the confirmation')
            self.assertEqual(len(prompts), 1)
            self.assertIn('Repository: ' + REPO, prompts[0])
            self.assertIn('SHA-256: ' + package['sha256'], prompts[0])

    def test_pin_manifest_evidence_and_no_key_host_carryover_across_source_changes(self):
        package = self.package()
        self.publish(package, FIXTURES / 'good', key_host=self.key_host())
        self.route_market_main(MARKET)

        pin_path = self.build / 'runtime' / 'pins.json'
        good_pin = {'contract': 'openwiz.driver-package.v1', 'pins': [{
            'package': package, 'publisher': 'example-publisher',
            'evidence': {'bundled_version': '0.1.1'}}]}

        with self.subTest(case='unmanifested_pin_refused'):
            pin_path.write_text(json.dumps(good_pin))
            pin_path.chmod(0o600)
            self.assert_refused(self.add_with_tty()[0], 'install manifest')
            self.assertEqual(self.calls, [])
            pin_path.unlink()

        with self.subTest(case='tampered_pin_refused'):
            raw = json.dumps(good_pin).encode()
            pin_path.write_bytes(raw)
            pin_path.chmod(0o600)
            self.set_manifest_asset('runtime/pins.json', raw, '0600')
            pin_path.write_bytes(raw + b' ')
            self.assert_refused(self.add_with_tty()[0], 'install manifest')
            pin_path.unlink()
            self.assert_refused(self.add_with_tty()[0], 'missing')
            self.remove_manifest_asset('runtime/pins.json')

        bad_entries = (
            ('missing_evidence', {'package': package, 'publisher': 'example-publisher'}),
            ('extra_field', {'package': package, 'publisher': 'example-publisher',
                             'evidence': {'bundled_version': '0.1.1'}, 'extra': True}),
            ('empty_evidence', {'package': package, 'publisher': 'example-publisher', 'evidence': {}}),
            ('bad_bundled_version', {'package': package, 'publisher': 'example-publisher',
                                     'evidence': {'bundled_version': '0.2.0'}}),
            ('bad_receipt_url', {'package': package, 'publisher': 'example-publisher',
                                 'evidence': {'receipt': 'https://evil.example/r.txt'}}),
        )
        for label, entry in bad_entries:
            with self.subTest(bad_pin=label):
                raw = json.dumps({'contract': 'openwiz.driver-package.v1', 'pins': [entry]}).encode()
                pin_path.write_bytes(raw)
                pin_path.chmod(0o600)
                self.set_manifest_asset('runtime/pins.json', raw, '0600')
                self.assert_refused(self.add_with_tty()[0], 'pin')
                pin_path.unlink()
                self.remove_manifest_asset('runtime/pins.json')

        receipt_url = 'https://github.com/openwizdev/WizMarket/blob/%s/receipts/synthetic-host/2030-01-02-%s.txt' % (
            MARKET, package['commit'][:12])
        receipt_pin = {'contract': 'openwiz.driver-package.v1', 'pins': [{
            'package': package, 'publisher': 'example-publisher',
            'evidence': {'receipt': receipt_url}}]}
        raw_receipt_pin = json.dumps(receipt_pin).encode()
        pin_path.write_bytes(raw_receipt_pin)
        pin_path.chmod(0o600)
        self.set_manifest_asset('runtime/pins.json', raw_receipt_pin, '0600')
        with self.subTest(case='receipt_pin_requires_verified_listing_and_valid_receipt'):
            fork_commit = '2222222222222222222222222222222222222222'
            self.route_market_compare(MARKET, fork_commit, 'diverged', 1, 1, MARKET, '3' * 40)
            fork_url = 'https://github.com/openwizdev/WizMarket/blob/%s/receipts/synthetic-host/2030-01-02-%s.txt' % (
                fork_commit, package['commit'][:12])
            fork_pin = json.dumps({'contract': 'openwiz.driver-package.v1', 'pins': [{
                'package': package, 'publisher': 'example-publisher',
                'evidence': {'receipt': fork_url}}]}).encode()
            pin_path.write_bytes(fork_pin)
            pin_path.chmod(0o600)
            self.set_manifest_asset('runtime/pins.json', fork_pin, '0600')
            self.assert_refused(self.add_with_tty()[0], 'WizMarket main')
            pin_path.write_bytes(raw_receipt_pin)
            pin_path.chmod(0o600)
            self.set_manifest_asset('runtime/pins.json', raw_receipt_pin, '0600')
            self.publish(package, FIXTURES / 'good', status='listed')
            self.assert_refused(self.add_with_tty()[0], 'receipt')
            self.publish(package, FIXTURES / 'good', status='verified', key_host=self.key_host())
            self.assert_ok(self.add_with_tty()[0])
        pin_path.unlink()
        self.remove_manifest_asset('runtime/pins.json')

        self.assert_ok(self.add_with_tty(response='yes\n', isatty=True)[0])
        self.assertEqual(self.helper_hosts(), (['synthetic-host'], []))

        moved, moved_folder = self.release('synthetic-host', '1.3.0', 'd' * 40)
        self.publish(moved, moved_folder)
        other_pub_pin = {'contract': 'openwiz.driver-package.v1', 'pins': [{
            'package': moved, 'publisher': 'other-publisher',
            'evidence': {'bundled_version': '0.1.1'}}]}
        raw = json.dumps(other_pub_pin).encode()
        pin_path.write_bytes(raw)
        pin_path.chmod(0o600)
        self.set_manifest_asset('runtime/pins.json', raw, '0600')
        with self.subTest(case='update_pin_publisher_change_drops_key_host'):
            result, _ = self.assert_ok(self.update())
            self.assertEqual([item['publisher'] for item in result['updated']], ['other-publisher'])
            self.assertNotIn('key-host.json', self.saved())
            self.assertEqual(self.helper_hosts(), ([], []))
        pin_path.unlink()
        self.remove_manifest_asset('runtime/pins.json')

        self.publish(package, FIXTURES / 'good', key_host=self.key_host())
        self.assert_ok(self.add_with_tty(response='yes\n', isatty=True)[0])
        self.assertEqual(self.helper_hosts(), (['synthetic-host'], []))
        other_repo_pkg = dict(moved, repository='example-publisher/other-driver',
                              asset_url='https://github.com/example-publisher/other-driver/releases/download/v1.3.0/driver.tar.gz')
        self.publish(other_repo_pkg, moved_folder)
        other_repo_pin = {'contract': 'openwiz.driver-package.v1', 'pins': [{
            'package': other_repo_pkg, 'publisher': 'example-publisher',
            'evidence': {'bundled_version': '0.1.1'}}]}
        raw = json.dumps(other_repo_pin).encode()
        pin_path.write_bytes(raw)
        pin_path.chmod(0o600)
        self.set_manifest_asset('runtime/pins.json', raw, '0600')
        with self.subTest(case='add_pin_repository_change_drops_key_host'):
            self.assert_ok(self.add_with_tty()[0])
            self.assertNotIn('key-host.json', self.saved())
            self.assertEqual(self.helper_hosts(), ([], []))
        pin_path.unlink()
        self.remove_manifest_asset('runtime/pins.json')

        self.publish(package, FIXTURES / 'good', key_host=self.key_host())
        self.assert_ok(self.add_with_tty(response='yes\n', isatty=True)[0])
        self.assertEqual(self.helper_hosts(), (['synthetic-host'], []))
        pin_path.write_bytes(raw)
        pin_path.chmod(0o600)
        self.set_manifest_asset('runtime/pins.json', raw, '0600')
        with self.subTest(case='update_pin_repository_change_drops_key_host'):
            result, _ = self.assert_ok(self.update())
            self.assertEqual([item['repository'] for item in result['updated']], ['example-publisher/other-driver'])
            self.assertNotIn('key-host.json', self.saved())
            self.assertEqual(self.helper_hosts(), ([], []))

    def test_build_and_core_driver_paths_refuse_symlinks_relative_and_foreign_owners(self):
        package = self.package()
        self.publish(package, FIXTURES / 'good')
        self.route_market_main(MARKET)

        link_build = self.build.with_name('build-link')
        link_build.symlink_to(self.build)
        with self.subTest(case='symlink_build'):
            self.assert_refused(self.add_with_tty(response='yes\n', build=link_build)[0], 'link')

        parent_link = self.build.parent.with_name(self.build.parent.name + '-link')
        if not parent_link.exists():
            parent_link.symlink_to(self.build.parent)
            self.addCleanup(parent_link.unlink)
        with self.subTest(case='ancestor_symlink_build'):
            self.assert_refused(self.add_with_tty(response='yes\n', build=parent_link / 'build')[0], 'link')

        with self.subTest(case='dotdot_build'):
            dotdot = self.build / '..' / 'build'
            self.assert_refused(self.add_with_tty(response='yes\n', build=dotdot)[0], 'absolute path')

        with self.subTest(case='relative_build'):
            self.assert_refused(self.add_with_tty(response='yes\n', build=Path('relative-build'))[0], 'absolute path')

        with self.subTest(case='non_private_build_dir'):
            self.build.chmod(0o755)
            try:
                self.assert_refused(self.add_with_tty(response='yes\n')[0], 'private directory')
            finally:
                self.build.chmod(0o700)

        with self.subTest(case='non_private_manifest'):
            manifest_path = self.build / 'install-manifest.json'
            manifest_path.chmod(0o644)
            try:
                self.assert_refused(self.add_with_tty(response='yes\n')[0], 'private regular file')
            finally:
                manifest_path.chmod(0o600)

        with self.subTest(case='foreign_owned_build_dir'):
            real_lstat = Path.lstat

            def foreign_lstat(path_self, *args, **kwargs):
                st = real_lstat(path_self, *args, **kwargs)
                if path_self == self.build:
                    return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink,
                                           os.getuid() + 1, st.st_gid, st.st_size,
                                           st.st_atime, st.st_mtime, st.st_ctime))
                return st

            with patch.object(Path, 'lstat', foreign_lstat):
                self.assert_refused(self.add_with_tty(response='yes\n')[0], 'private directory')

        with self.subTest(case='symlink_core_adapters_dir'):
            target = self.root.with_name('fake-adapters')
            target.mkdir(mode=0o700)
            adapters = self.build / 'runtime' / 'adapters'
            adapters.symlink_to(target)
            try:
                self.assert_refused(self.add_with_tty(response='yes\n')[0], 'private directory')
            finally:
                adapters.unlink()

        with self.subTest(case='symlink_and_unmanifested_core_driver_file'):
            adapters = self.build / 'runtime' / 'adapters'
            adapters.mkdir(mode=0o700)
            folder = adapters / 'synthetic-host'
            folder.mkdir(mode=0o700)
            external = self.root.with_name('external-driver')
            external.write_text('#!/bin/sh\n')
            external.chmod(0o700)
            driver = folder / 'driver'
            driver.symlink_to(external)
            try:
                self.assert_refused(self.add_with_tty(response='yes\n')[0], 'private regular file')
                driver.unlink()
                driver.write_bytes(b'#!/bin/sh\n')
                driver.chmod(0o755)
                self.assert_refused(self.add_with_tty(response='yes\n')[0], 'private regular file')
                driver.chmod(0o700)
                self.assert_refused(self.add_with_tty(response='yes\n')[0], 'install manifest')
            finally:
                if driver.exists() or driver.is_symlink():
                    driver.unlink()
                folder.rmdir()
                adapters.rmdir()

    def test_market_listing_verifies_commit_belongs_to_wizmarket_main(self):
        package = self.package()
        fork_commit = '2222222222222222222222222222222222222222'
        ancestor_commit = '3333333333333333333333333333333333333333'
        self.publish(package, FIXTURES / 'good')
        self.route_market_main(MARKET)

        for commit in (fork_commit, ancestor_commit):
            self.route('api.github.com', '/repos/openwizdev/WizMarket/contents/listings?ref=' + commit,
                       json.dumps([{'name': 'synthetic-host.json', 'type': 'file'}]).encode())
            self.route('raw.githubusercontent.com',
                       '/openwizdev/WizMarket/%s/listings/synthetic-host.json' % commit,
                       listing(package, 'verified'))
            self.route('raw.githubusercontent.com',
                       '/openwizdev/WizMarket/%s/receipts/synthetic-host/2030-01-02-%s.txt' % (
                           commit, package['commit'][:12]),
                       receipt(package))

        for case, status, ahead, behind, base, merge_base in (
            ('diverged', 'diverged', 1, 2, MARKET, ancestor_commit),
            ('ahead', 'ahead', 1, 0, MARKET, MARKET),
            ('wrong_merge_base', 'behind', 0, 2, MARKET, ancestor_commit),
            ('wrong_base', 'behind', 0, 2, ancestor_commit, fork_commit),
        ):
            with self.subTest(rejected=case):
                self.server.seen.clear()
                self.route_market_compare(MARKET, fork_commit, status, ahead, behind, base, merge_base)
                self.assert_refused(self.add_with_tty(response='yes\n', market_commit=fork_commit)[0], 'WizMarket main')
                self.assertFalse(any('/listings' in path for _, path in self.server.seen))
                self.assertEqual(self.calls, [])

        with self.subTest(case='ancestor_on_main_allowed'):
            self.route_market_compare(MARKET, ancestor_commit, 'behind', 0, 4, MARKET, ancestor_commit)
            self.assert_ok(self.add_with_tty(response='yes\n', market_commit=ancestor_commit)[0])

    def test_non_string_tags_and_unreadable_build_subdir_refuse_cleanly(self):
        package = self.package()
        self.publish(package, FIXTURES / 'good')
        self.route_market_main(MARKET)

        bad_tags_listing = json.loads(listing(package, 'verified').decode())
        bad_tags_listing['tags'] = [{'bad': 1}]
        raw_bad_listing = json.dumps(bad_tags_listing).encode()
        self.route('raw.githubusercontent.com',
                   '/openwizdev/WizMarket/%s/listings/synthetic-host.json' % MARKET,
                   raw_bad_listing)
        with self.subTest(case='market_listing_non_string_tags'):
            self.assert_refused(self.add_with_tty(response='yes\n')[0], 'not a driver')

        receipt_url = 'https://github.com/openwizdev/WizMarket/blob/%s/receipts/synthetic-host/2030-01-02-%s.txt' % (
            MARKET, package['commit'][:12])
        pin_raw = json.dumps({'contract': 'openwiz.driver-package.v1', 'pins': [{
            'package': package, 'publisher': 'example-publisher',
            'evidence': {'receipt': receipt_url}}]}).encode()
        pin_path = self.build / 'runtime' / 'pins.json'
        pin_path.write_bytes(pin_raw)
        pin_path.chmod(0o600)
        self.set_manifest_asset('runtime/pins.json', pin_raw, '0600')
        try:
            with self.subTest(case='pin_receipt_non_string_tags'):
                self.assert_refused(self.add_with_tty()[0], 'receipt')
        finally:
            pin_path.unlink()
            self.remove_manifest_asset('runtime/pins.json')

        adapters = self.build / 'runtime' / 'adapters'
        adapters.mkdir(mode=0o700)
        adapters.chmod(0o000)
        try:
            with self.subTest(case='unreadable_adapters_dir'):
                self.assert_refused(self.add_with_tty(response='yes\n')[0], 'private directory')
        finally:
            adapters.chmod(0o700)
            adapters.rmdir()

if __name__ == '__main__':
    unittest.main()
