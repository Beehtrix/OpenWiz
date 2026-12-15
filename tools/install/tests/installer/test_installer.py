#!/usr/bin/env python3
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.machinery import SourceFileLoader
import shlex
import shutil
import subprocess
import importlib.util
import errno
import io
import json
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
INSTALL = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(INSTALL))
import test_install
import test_pull
import pull

spec = importlib.util.spec_from_loader('install_entry', SourceFileLoader('install_entry', str(INSTALL / 'install')))
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)
TARGET = 'x86_64-unknown-linux-gnu'
NAME = 'openwiz-' + TARGET
ARCHIVE = 'openwiz-0.1.0-' + TARGET + '.tar.gz'


class Host(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    routes = {}
    seen = []
    truncated = set()

    def do_GET(self):
        Host.seen.append(self.path)
        body = Host.routes.get(self.path)
        self.send_response(200 if body is not None else 404)
        if self.path in Host.truncated:
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            self.wfile.write(b'%x\r\n' % len(body) + body[:len(body) // 2])
            self.close_connection = True
            return
        body = body if body is not None else b'Not Found'
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


AGENT_HOMES = ('CODEX_HOME',)


class Installer(test_install.Bundles):
    def setUp(self):
        super().setUp()
        self.server = HTTPServer(('127.0.0.1', 0), Host)
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        base = 'http://127.0.0.1:%d/openwizdev/OpenWiz/releases' % self.server.server_port
        for key, value in (('BASE', base + '/'), ('FEED', base + '.atom')):
            self.addCleanup(setattr, pull, key, getattr(pull, key, None))
            setattr(pull, key, value)
        Host.routes, Host.seen, Host.truncated = {}, [], set()
        self.home = self.base / 'home'
        self.home.mkdir(mode=0o700)
        for key in ('HOME', 'PATH'):
            self.addCleanup(os.environ.__setitem__, key, os.environ[key])
        os.environ['HOME'] = str(self.home)
        for key in AGENT_HOMES:
            if key in os.environ:
                self.addCleanup(os.environ.__setitem__, key, os.environ.pop(key))
        self.root = self.home / '.local/lib/openwiz'

    def run_entry(self, *argv, host=None):
        out = io.StringIO()
        with redirect_stdout(out):
            code = entry.main(list(argv), host=host)
        return code, json.loads(out.getvalue())

    def publish(self, tag, version='0.1.0', source=None):
        kwargs = {'version': version, 'mutate': lambda m: m.update(archive=ARCHIVE)}
        if source is not None:
            kwargs['source'] = source
        manifest, archive, _ = self.bundle(**kwargs)
        raw, data = manifest.read_bytes(), archive.read_bytes()
        prefix = '/openwizdev/OpenWiz/releases/download/' + tag + '/'
        sums = '%s  openwiz-%s-%s.manifest.json\n%s  %s\n' % (test_install.sha(raw), version, TARGET,
                                                             test_install.sha(data), ARCHIVE)
        Host.routes.update({prefix + NAME + '.sha256': test_install.sha(raw).encode() + b'  ' + NAME.encode()
                            + b'.manifest.json\n', prefix + NAME + '.manifest.json': raw,
                            prefix + ARCHIVE: data, prefix + 'SHA256SUMS': sums.encode()})
        return prefix

    def feed(self, *tags):
        Host.routes['/openwizdev/OpenWiz/releases.atom'] = ''.join(
            '<entry><link rel="alternate" type="text/html" href="https://github.com/openwizdev/OpenWiz/releases/tag/%s"/>'
            '</entry>' % tag for tag in tags).encode()

    def assets(self, name='assets', override=None):
        folder = self.base / name
        manifest, archive, _ = self.bundle(version='0.1.0', mutate=lambda m: m.update(archive=ARCHIVE),
                                           override=override)
        folder.mkdir(mode=0o700)
        raw = manifest.read_bytes()
        for name, data in ((NAME + '.sha256', test_install.sha(raw).encode() + b'  ' + NAME.encode() + b'.manifest.json\n'),
                           (NAME + '.manifest.json', raw), (ARCHIVE, archive.read_bytes())):
            (folder / name).write_bytes(data)
            (folder / name).chmod(0o600)
        return folder


class Download(Installer):
    def test_a_404_on_latest_falls_back_to_the_newest_published_tag(self):
        self.publish('v0.0.12', '0.0.12')
        self.publish('v0.1.0')
        self.feed('v0.0.12', 'v0.1.0')
        code, value = self.run_entry('download', '--target', TARGET, '--dir', str(self.base / 'dl'))
        self.assertEqual((code, value['outcome'], value['version']), (0, 'downloaded', '0.1.0'), value)
        self.assertEqual(Host.seen[0], '/openwizdev/OpenWiz/releases/latest/download/' + NAME + '.sha256')
        self.assertEqual(sorted(p.name for p in (self.base / 'dl').iterdir()),
                         sorted([NAME + '.sha256', NAME + '.manifest.json', ARCHIVE]))

    def test_the_refusal_names_the_404_and_its_url(self):
        self.feed()
        code, value = self.run_entry('download', '--target', TARGET, '--dir', str(self.base / 'dl'))
        self.assertEqual(code, 5)
        self.assertIn('release asset 404 at ' + pull.BASE + 'latest/download/' + NAME + '.sha256', value['reason'])
        self.assertIn('no published release tag found at ' + pull.FEED, value['reason'])
        self.assertFalse((self.base / 'dl').exists())

    def test_version_downloads_that_tag_only(self):
        self.publish('v0.1.0')
        for version in ('v0.1.0', '0.1.0'):
            with self.subTest(version=version):
                Host.seen.clear()
                folder = self.base / ('dl-' + version)
                code, value = self.run_entry('download', '--target', TARGET, '--dir', str(folder), '--version', version)
                self.assertEqual((code, value['version']), (0, '0.1.0'), value)
                self.assertTrue(all(p.startswith('/openwizdev/OpenWiz/releases/download/v0.1.0/') for p in Host.seen))
        code, value = self.run_entry('download', '--target', TARGET, '--dir', str(self.base / 'dl-x'), '--version', 'v0.0.12')
        self.assertEqual(code, 5)
        self.assertIn('release asset 404 at ' + pull.BASE + 'download/v0.0.12/' + NAME + '.sha256', value['reason'])
        code, value = self.run_entry('download', '--target', TARGET, '--dir', str(self.base / 'dl-y'), '--version', 'latest')
        self.assertEqual(code, 2)

    def test_a_tag_whose_manifest_names_another_version_is_refused(self):
        self.publish('v0.1.0', '0.0.99')
        code, value = self.run_entry('download', '--target', TARGET, '--dir', str(self.base / 'dl'), '--version', 'v0.1.0')
        self.assertEqual(code, 5)
        self.assertIn('published version does not match its tag', value['reason'])


    def test_every_downloaded_file_is_checked_before_success_on_every_route(self):
        for route in ('latest', 'fallback', 'v0.1.0'):
            argv = ('--version', route) if route == 'v0.1.0' else ()
            for case in ('archive', 'sums', 'no sums', 'truncated'):
                with self.subTest(route=route, case=case):
                    Host.routes.clear()
                    Host.truncated.clear()
                    prefix = self.publish('v0.1.0')
                    self.feed('v0.1.0')
                    if route == 'latest':
                        for name in (NAME + '.sha256', NAME + '.manifest.json'):
                            Host.routes['/openwizdev/OpenWiz/releases/latest/download/' + name] = Host.routes[prefix + name]
                    if case == 'archive':
                        data = Host.routes[prefix + ARCHIVE]
                        Host.routes[prefix + ARCHIVE] = data[:-1] + bytes([data[-1] ^ 1])
                    elif case == 'sums':
                        Host.routes[prefix + 'SHA256SUMS'] = Host.routes[prefix + 'SHA256SUMS'].replace(
                            test_install.sha(Host.routes[prefix + ARCHIVE]).encode(), b'0' * 64)
                    elif case == 'no sums':
                        del Host.routes[prefix + 'SHA256SUMS']
                    else:
                        Host.truncated.add(prefix + ARCHIVE)
                    folder = self.base / ('dl-%s-%s' % (route, case.replace(' ', '-')))
                    code, value = self.run_entry('download', '--target', TARGET, '--dir', str(folder), *argv)
                    self.assertEqual((code, value['outcome']), (5, 'refused'), value)
                    self.assertIn({'archive': 'archive checksum mismatch',
                                   'sums': 'SHA256SUMS does not match ' + ARCHIVE,
                                   'no sums': 'release asset 404 at ' + pull.BASE + 'download/v0.1.0/SHA256SUMS',
                                   'truncated': 'interrupted transfer at ' + pull.BASE + 'download/v0.1.0/' + ARCHIVE
                                   }[case], value['reason'])
                    self.assertFalse(folder.exists())

    def test_invalid_download_dir_is_refused_before_any_network_request(self):
        self.publish('v0.1.0')
        nonempty = self.base / 'nonempty'
        nonempty.mkdir(mode=0o700)
        (nonempty / 'existing.txt').write_text('keep')
        file_path = self.base / 'a-file'
        file_path.write_text('keep')
        loose = self.base / 'loose'
        loose.mkdir(mode=0o755)
        loose.chmod(0o755)
        target_dir = self.base / 'real-empty'
        target_dir.mkdir(mode=0o700)
        symlink = self.base / 'linked-dl'
        symlink.symlink_to(target_dir)
        sym_parent = self.base / 'linked-parent'
        sym_parent.symlink_to(target_dir)
        under_sym_parent = sym_parent / 'dl'
        dotdot = target_dir / '..' / 'escaped-dl'
        unreadable = self.base / 'unreadable'
        unreadable.mkdir(mode=0o700)
        unreadable.chmod(0o000)
        self.addCleanup(unreadable.chmod, 0o700)
        missing_parent = self.base / 'no-such-parent' / 'dl'
        cases = (
            ('relative', 'relative/dl', 'the download folder must be an absolute path'),
            ('nonempty', str(nonempty), 'the download folder must be new or empty'),
            ('file', str(file_path), 'the download folder must be new or empty'),
            ('loose permissions', str(loose), 'path must be private, owned and have the expected type'),
            ('unreadable permissions', str(unreadable), 'path must be private, owned and have the expected type'),
            ('symlink', str(symlink), 'the download folder must be new or empty'),
            ('symlinked parent', str(under_sym_parent), 'symlink or non-directory ancestor'),
            ('dot-dot segment', str(dotdot), 'absolute plain path'),
            ('missing parent', str(missing_parent), 'the download folder parent must exist'),
        )
        for label, folder, expected in cases:
            with self.subTest(case=label):
                Host.seen.clear()
                code, value = self.run_entry('download', '--target', TARGET, '--dir', folder, '--version', 'v0.1.0')
                self.assertEqual((code, value['outcome']), (5, 'refused'), value)
                self.assertIn(expected, value['reason'])
                self.assertNotIn('PermissionError', value['reason'])
                self.assertEqual(Host.seen, [], f'{label}: fetched over network before rejecting --dir')
        self.assertEqual((nonempty / 'existing.txt').read_text(), 'keep')
        self.assertEqual(file_path.read_text(), 'keep')
        self.assertFalse((target_dir / 'dl').exists())
        self.assertFalse((self.base / 'escaped-dl').exists())
        self.assertFalse(missing_parent.parent.exists())


OPTIONAL_ROOM_CLI = {'id': 'room-cli', 'state': 'missing', 'next': 'Optional: CloudRoom is needed only if you'
                     ' pick it as the host; then install the CloudRoom app and sign in, which provides room-cli.'}


class Preflight(Installer):
    def ldd(self, line):
        folder = self.base / ('bin-' + str(self.counter))
        self.counter += 1
        folder.mkdir()
        (folder / 'ldd').write_text('#!/bin/sh\necho "%s"\necho "Copyright (C) synthetic"\n' % line)
        (folder / 'ldd').chmod(0o755)
        os.environ['PATH'] = str(folder) + os.pathsep + '/usr/bin:/bin'

    def glibc(self, host=('Linux', 'x86_64')):
        code, value = self.run_entry('preflight', host=host)
        return code, value, [c for c in value['checks'] if c['id'] == 'glibc']

    def test_linux_refuses_a_glibc_older_than_2_34_and_names_the_version_found(self):
        self.ldd('ldd (Ubuntu GLIBC 2.31-0ubuntu9.16) 2.31')
        code, value, check = self.glibc()
        self.assertEqual((code, value['ready'], check[0]['state']), (5, False, 'refused'))
        self.assertIn('2.34', check[0]['next'])
        self.assertIn('glibc 2.31', check[0]['next'])

    def test_linux_accepts_glibc_2_34_and_later(self):
        for found in ('2.34', '2.36', '2.40'):
            with self.subTest(found=found):
                self.ldd('ldd (Debian GLIBC %s-9) %s' % (found, found))
                code, value, check = self.glibc()
                self.assertEqual(check[0]['state'], 'ok', check)
                self.assertIn('glibc ' + found, check[0]['next'])

    def test_an_unreadable_glibc_is_refused_and_macos_has_no_glibc_check(self):
        self.ldd('musl libc (x86_64)')
        code, value, check = self.glibc()
        self.assertEqual((code, check[0]['state']), (5, 'refused'))
        self.assertIn('could not read', check[0]['next'])
        self.assertEqual(self.glibc(('Darwin', 'arm64'))[2], [])


    def tools(self, *names):
        folder = self.base / ('tools-' + str(self.counter))
        self.counter += 1
        folder.mkdir()
        for tool in names:
            (folder / tool).write_text('#!/bin/sh\nexit 0\n')
            (folder / tool).chmod(0o755)
        os.environ['PATH'] = str(folder)

    def test_missing_awk_stops_before_first_fleet(self):
        self.tools('gh', 'git', 'ldd')
        folder = Path(os.environ['PATH'])
        (folder / 'ldd').write_text('#!/bin/sh\necho "ldd (GNU libc) 2.36"\n')
        code, report = self.run_entry('preflight', host=('Linux', 'x86_64'))
        self.assertEqual((code, report['ready']), (5, False))
        check = next(c for c in report['checks'] if c['id'] == 'awk')
        self.assertEqual(check['state'], 'refused')
        self.assertIn('awk', check['next'])
        self.assertIn('PATH', check['next'])
        self.assertFalse(self.root.exists())

    def test_an_intel_mac_without_room_cli_reads_ready_and_says_where_agents_run(self):
        self.tools('gh', 'git', 'awk')
        code, value = self.run_entry('preflight', host=('Darwin', 'x86_64'))
        self.assertEqual((code, value['ready'], value['target']), (0, True, 'x86_64-apple-darwin'), value)
        target = [c for c in value['checks'] if c['id'] == 'target']
        self.assertEqual(target, [{'id': 'target', 'state': 'ok', 'next': 'Supported. CloudRoom has no Intel Mac'
                                   ' build, so on this Mac, agents run on this computer or on boat.dev.'}], value)
        self.assertEqual([c for c in value['checks'] if c['state'] != 'ok'], [OPTIONAL_ROOM_CLI], value)

    def test_apple_silicon_and_linux_preflight_output_keeps_its_checks_and_calls_room_cli_optional(self):
        python = {'id': 'python', 'state': 'ok', 'next': 'Python %d.%d is enough.' % sys.version_info[:2]}
        disk = {'id': 'disk', 'state': 'ok', 'next': 'Enough free space.'}
        found = [{'id': tool, 'state': 'ok', 'next': 'Found on PATH; setup checks it.'}
                 for tool in ('room-cli', 'gh', 'git')]
        missing = OPTIONAL_ROOM_CLI
        mac = {'id': 'target', 'state': 'ok', 'next': 'Supported.'}
        linux = [mac, disk, {'id': 'glibc', 'state': 'ok', 'next': 'glibc 2.36 is enough.'}]
        linux_arm = [{'id': 'target', 'state': 'ok',
                      'next': 'Supported. CloudRoom has no Linux ARM desktop build; outside a CloudRoom sandbox,'
                      ' agents run on this computer or on boat.dev.'},
                     disk, {'id': 'glibc', 'state': 'ok', 'next': 'glibc 2.36 is enough.'}]
        refused = {'id': 'target', 'state': 'refused',
                   'next': 'OpenWiz installs on macOS (Apple silicon or Intel) and on Linux (x86_64 or aarch64).'}
        cases = ((('Darwin', 'arm64'), ('room-cli', 'gh', 'git'), 0, 'aarch64-apple-darwin',
                  [python, mac, disk] + found, ''),
                 (('Darwin', 'arm64'), ('gh', 'git'), 0, 'aarch64-apple-darwin',
                  [python, mac, disk, missing] + found[1:], ''),
                 (('Linux', 'x86_64'), ('room-cli', 'gh', 'git', 'ldd'), 0, 'x86_64-unknown-linux-gnu',
                  [python] + linux + found, ', running only ldd --version'),
                 (('Linux', 'aarch64'), ('room-cli', 'gh', 'git', 'ldd'), 0, 'aarch64-unknown-linux-gnu',
                  [python] + linux_arm + found, ', running only ldd --version'),
                 (('Linux', 'armv7l'), ('room-cli', 'gh', 'git', 'ldd'), 5, None,
                  [python, refused] + linux[1:] + found, ', running only ldd --version'))
        for host, tools, code, target, checks, ldd in cases:
            with self.subTest(host=host, tools=tools):
                self.tools('awk', *tools)
                if 'ldd' in tools:
                    (Path(os.environ['PATH']) / 'ldd').write_text(
                        '#!/bin/sh\necho "ldd (Debian GLIBC 2.36-9) 2.36"\n')
                self.assertEqual(self.run_entry('preflight', host=host), (code, {
                    'schema': 'openwiz.preflight.v1', 'ready': code == 0, 'target': target, 'checks': checks,
                    'reason': 'Read this machine only' + ldd + '; nothing was installed.'}))


class Repair(Installer):
    def test_install_replaces_a_build_that_fails_verification(self):
        folder = self.assets()
        code, value = self.run_entry('install', '--assets', str(folder), '--target', TARGET, '--root', str(self.root))
        self.assertEqual(code, 0, value)
        damaged = Path(value['build']) / 'runtime/setup/setup.py'
        with damaged.open('ab') as handle:
            handle.write(b'synthetic damage\n')
        (self.root / 'state' / 'owner-settings.json').write_text('synthetic owner settings')
        self.assertEqual(self.run_entry('status', '--root', str(self.root))[0], 5)
        code, value = self.run_entry('install', '--assets', str(folder), '--target', TARGET, '--root', str(self.root))
        self.assertEqual((code, value['outcome'], value['repaired']), (0, 'installed', True), value)
        self.assertEqual(damaged.read_bytes(), b'Synthetic runtime\n')
        self.assertEqual(self.run_entry('status', '--root', str(self.root))[1]['outcome'], 'installed')
        self.assertEqual((self.root / 'state' / 'owner-settings.json').read_text(), 'synthetic owner settings')
        self.assertEqual([p.name for p in (self.root / 'state/service/builds').iterdir()], [value['source']])

    def test_install_repairs_a_missing_or_mispermissioned_selected_build(self):
        folder = self.assets()
        for n, case in enumerate(('missing', 'mode 0755', 'mode 0000', 'interrupted')):
            with self.subTest(case=case):
                root = self.home / ('.local/lib/openwiz-%d' % n)
                argv = ('install', '--assets', str(folder), '--target', TARGET, '--root', str(root))
                build = Path(self.run_entry(*argv)[1]['build'])
                (root / 'state' / 'owner-settings.json').write_text('synthetic owner settings')
                if case == 'missing':
                    shutil.rmtree(build)
                elif case == 'interrupted':
                    build.rename(build.parent / ('.damaged-1-' + build.name))
                else:
                    build.chmod(int(case[-4:], 8))
                code, value = self.run_entry(*argv)
                self.assertEqual((code, value['outcome']), (0, 'installed'), value)
                self.assertEqual(self.run_entry('status', '--root', str(root))[1]['outcome'], 'installed')
                self.assertEqual([p.name for p in build.parent.iterdir()], [build.name])
                self.assertEqual((root / 'state' / 'owner-settings.json').read_text(), 'synthetic owner settings')

    def test_a_retry_after_an_interrupted_repair_keeps_the_source_bound_to_its_manifest(self):
        good = self.assets()
        other = self.assets('other', override={'openwiz': b'#!/bin/sh\nexit 1\n'})
        argv = ('--target', TARGET, '--root', str(self.root))
        build = Path(self.run_entry('install', '--assets', str(good), *argv)[1]['build'])
        original = (build / 'install-manifest.json').read_bytes()
        backup = build.parent / ('.damaged-1-' + build.name)
        build.rename(backup)
        code, value = self.run_entry('install', '--assets', str(other), *argv)
        self.assertEqual(code, 5, value)
        self.assertIn('different manifest', value['reason'])
        self.assertEqual((backup / 'install-manifest.json').read_bytes(), original)
        self.assertFalse(build.exists())
        code, value = self.run_entry('install', '--assets', str(good), *argv)
        self.assertEqual((code, value['outcome']), (0, 'installed'), value)
        self.assertEqual((build / 'install-manifest.json').read_bytes(), original)
        self.assertEqual([p.name for p in build.parent.iterdir()], [build.name])

    def test_status_says_not_installed_on_an_empty_root(self):
        for root in (self.root, self.home):
            with self.subTest(root=root):
                code, value = self.run_entry('status', '--root', str(root))
                self.assertEqual((code, value['outcome']), (1, 'not installed'), value)
                self.assertNotIn('retained', json.dumps(value))


class Path_(Installer):
    def test_install_prints_where_openwiz_is_and_link_previews_then_links_on_yes(self):
        code, value = self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET,
                                     '--root', str(self.root), '--no-link')
        self.assertEqual((code, value['linked']), (0, False), value)
        self.assertEqual(value['openwiz'], str(self.root / 'current/openwiz'))
        self.assertIn('install link --root ' + str(self.root), value['next'])
        link = self.home / '.local/bin/openwiz'
        self.assertFalse(link.parent.exists())
        code, value = self.run_entry('link', '--root', str(self.root))
        self.assertEqual((code, value['outcome'], value['link'], value['to']),
                         (0, 'preview', str(link), str(self.root / 'current/openwiz')), value)
        self.assertFalse(link.exists() or link.is_symlink())
        code, value = self.run_entry('link', '--root', str(self.root), '--yes')
        self.assertEqual((code, value['outcome']), (0, 'linked'), value)
        self.assertEqual(os.readlink(link), str(self.root / 'current/openwiz'))
        self.assertEqual(self.run_entry('link', '--root', str(self.root), '--yes')[1]['outcome'], 'linked')

    def test_install_links_by_default_prints_one_path_line_and_touches_no_shell_profiles(self):
        profiles = ('.bashrc', '.zshrc', '.profile')
        absent_profiles = ('.bash_profile', '.zprofile', '.config/fish/config.fish')
        for name in profiles:
            (self.home / name).write_text('# synthetic ' + name + '\n', encoding='utf-8')
        before = {name: ((self.home / name).read_bytes(), (self.home / name).stat().st_mtime_ns) for name in profiles}
        os.environ['PATH'] = '/usr/bin:/bin'
        assets = self.assets()
        code, value = self.run_entry('install', '--assets', str(assets), '--target', TARGET,
                                     '--root', str(self.root))
        link = self.home / '.local/bin/openwiz'
        expected_cmd = 'export PATH="$HOME/.local/bin:$PATH"'
        self.assertEqual((code, value['outcome'], value['linked'], value['on_path']),
                         (0, 'installed', True, False), value)
        self.assertEqual(value['link'], str(link))
        self.assertEqual(value['path_command'], expected_cmd)
        self.assertIn(expected_cmd, value['next'])
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), str(self.root / 'current/openwiz'))
        found = subprocess.run(['/bin/sh', '-c', value['path_command'] + ' && command -v openwiz'],
                               capture_output=True, text=True,
                               env={'PATH': '/usr/bin:/bin', 'HOME': str(self.home)})
        self.assertEqual((found.returncode, found.stdout.strip()), (0, str(link)), found.stderr)
        for name in profiles:
            self.assertEqual(((self.home / name).read_bytes(), (self.home / name).stat().st_mtime_ns), before[name])
        for name in absent_profiles:
            self.assertFalse(os.path.lexists(self.home / name), name)
        os.environ['PATH'] = f'{link.parent}{os.pathsep}/usr/bin:/bin'
        code, again = self.run_entry('install', '--assets', str(assets),
                                     '--target', TARGET, '--root', str(self.root))
        self.assertEqual((code, again['outcome'], again['linked'], again['on_path']),
                         (0, 'installed', True, True), again)
        self.assertNotIn('path_command', again)
        self.assertIn('Run openwiz from any terminal.', again['next'])

    def test_install_never_replaces_existing_file_or_links_through_unsafe_bin_dir(self):
        link = self.home / '.local/bin/openwiz'
        link.parent.mkdir(parents=True)
        link.write_text('synthetic user program', encoding='utf-8')
        code, value = self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET,
                                     '--root', str(self.root))
        self.assertEqual((code, value['outcome'], value['linked']), (0, 'installed', False), value)
        self.assertEqual(link.read_text(encoding='utf-8'), 'synthetic user program')
        self.assertIn(str(link) + ' already exists', value['next'])

        spaced = self.base / 'spaced home'
        spaced.mkdir(mode=0o700)
        outside = self.base / 'outside-bin'
        outside.mkdir(mode=0o700)
        (spaced / '.local').mkdir(mode=0o700)
        os.symlink(outside, spaced / '.local/bin')
        with patch.dict(os.environ, {'HOME': str(spaced), 'PATH': '/usr/bin:/bin'}):
            code, safe = self.run_entry('install', '--assets', str(self.assets('assets-symlink')),
                                        '--target', TARGET, '--root', str(spaced / '.local/lib/openwiz'))
        self.assertEqual((code, safe['outcome'], safe['linked']), (0, 'installed', False), safe)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertTrue((spaced / '.local/bin').is_symlink())

        clean_spaced = self.base / 'clean spaced home'
        clean_spaced.mkdir(mode=0o700)
        with patch.dict(os.environ, {'HOME': str(clean_spaced), 'PATH': '/usr/bin:/bin'}):
            code, spaced_res = self.run_entry('install', '--assets', str(self.assets('assets-spaced')),
                                              '--target', TARGET, '--root', str(clean_spaced / '.local/lib/openwiz'))
        self.assertEqual((code, spaced_res['outcome'], spaced_res['linked']), (0, 'installed', True), spaced_res)
        found = subprocess.run(['/bin/sh', '-c', spaced_res['path_command'] + ' && command -v openwiz'],
                               capture_output=True, text=True,
                               env={'PATH': '/usr/bin:/bin', 'HOME': str(clean_spaced)})
        self.assertEqual((found.returncode, found.stdout.strip()),
                         (0, str(clean_spaced / '.local/bin/openwiz')), found.stderr)

    def test_shadowed_openwiz_earlier_on_path_reports_not_on_path_and_prepend_line(self):
        earlier = self.base / 'earlier-bin'
        earlier.mkdir(mode=0o700)
        shadow = earlier / 'openwiz'
        shadow.write_text('#!/bin/sh\necho old\n', encoding='utf-8')
        shadow.chmod(0o755)
        bin_dir = self.home / '.local/bin'
        path_value = f'{earlier}{os.pathsep}{bin_dir}{os.pathsep}/usr/bin:/bin'
        os.environ['PATH'] = path_value
        code, value = self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET,
                                     '--root', str(self.root))
        expected_cmd = 'export PATH="$HOME/.local/bin:$PATH"'
        self.assertEqual((code, value['outcome'], value['linked'], value['on_path']),
                         (0, 'installed', True, False), value)
        self.assertEqual(value.get('path_command'), expected_cmd, value)
        self.assertIn(str(shadow), value['next'])
        self.assertIn(expected_cmd, value['next'])
        found = subprocess.run(['/bin/sh', '-c', value['path_command'] + ' && command -v openwiz'],
                               capture_output=True, text=True,
                               env={'PATH': path_value, 'HOME': str(self.home)})
        self.assertEqual((found.returncode, found.stdout.strip()), (0, str(bin_dir / 'openwiz')), found.stderr)

        code, linked = self.run_entry('link', '--root', str(self.root), '--yes')
        self.assertEqual((code, linked['outcome'], linked['on_path'], linked.get('path_command')),
                         (0, 'linked', False, expected_cmd), linked)
        self.assertIn(str(shadow), linked['next'])

        shadow.chmod(0o644)
        code, unshadowed = self.run_entry('link', '--root', str(self.root), '--yes')
        self.assertEqual((code, unshadowed['outcome'], unshadowed['on_path']), (0, 'linked', True), unshadowed)
        self.assertNotIn('path_command', unshadowed)

    def sh_finds_openwiz(self, path_value, cwd=None):
        return subprocess.run(['/bin/sh', '-c', 'command -v openwiz'], cwd=str(cwd or self.base), capture_output=True,
                              env={'PATH': path_value, 'HOME': str(self.home)}).returncode == 0

    def test_link_through_a_relative_path_entry_promises_only_this_folder_and_names_the_bin_dir(self):
        self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET, '--root', str(self.root))
        bin_dir = self.home / '.local/bin'
        sibling = self.base / 'sibling'
        sibling.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        expected_cmd = 'export PATH="$HOME/.local/bin:$PATH"'
        for entry in ('.local/bin', './.local/bin/'):
            with self.subTest(entry=entry):
                path_value = f'{entry}{os.pathsep}/usr/bin:/bin'
                os.environ['PATH'] = path_value
                os.chdir(str(self.home))
                code, value = self.run_entry('link', '--root', str(self.root), '--yes')
                self.assertEqual((code, value['outcome'], value['on_path']), (0, 'linked', True), value)
                self.assertNotIn('any terminal', value['next'])
                self.assertEqual(value['next'], 'openwiz runs by name only from %s, through the relative PATH entry '
                                 '%s; to run it elsewhere, run: %s' % (self.home, entry, expected_cmd))
                self.assertTrue(self.sh_finds_openwiz(path_value, self.home))
                self.assertFalse(self.sh_finds_openwiz(path_value, sibling))
                os.chdir(str(sibling))
                code, value = self.run_entry('link', '--root', str(self.root), '--yes')
                self.assertEqual((code, value['outcome'], value['on_path']), (0, 'linked', False), value)
                self.assertEqual(value['next'], '%s is not on PATH; run: %s' % (bin_dir, expected_cmd))
        path_value = f'.local/bin{os.pathsep}{bin_dir}{os.pathsep}/usr/bin:/bin'
        os.environ['PATH'] = path_value
        os.chdir(str(self.home))
        code, value = self.run_entry('link', '--root', str(self.root), '--yes')
        self.assertEqual((code, value['on_path'], value['next']), (0, True, 'Run openwiz from any terminal.'), value)

    def test_link_on_path_matches_what_the_shell_can_find(self):
        self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET, '--root', str(self.root))
        bin_dir = self.home / '.local/bin'
        bin_dir.mkdir(parents=True, exist_ok=True)
        (bin_dir / 'inner').mkdir()
        elsewhere = self.base / 'elsewhere'
        (elsewhere / 'deep').mkdir(parents=True)
        (self.home / '.local/alias').symlink_to(elsewhere / 'deep')
        (self.home / 'binlink').symlink_to(bin_dir)
        (self.home / 'sub').symlink_to(bin_dir / 'inner')
        for label, extra_path, expected in (
            ('exact', f'{bin_dir}', True),
            ('trailing-slash', f'{bin_dir}/', True),
            ('dot-segment', f'{bin_dir}/.', True),
            ('symlink', f'{self.home}/binlink', True),
            ('parent-after-symlink-physical', f'{self.home}/sub/..', True),
            ('literal-tilde', '~/.local/bin', False),
            ('parent-after-symlink-lexical-only', f'{self.home}/.local/alias/../bin', False),
            ('parent-of-missing-folder', f'{self.home}/.local/missing/../bin', False),
            ('absent', '/usr/bin', False),
        ):
            with self.subTest(label=label):
                path_value = f'{extra_path}{os.pathsep}/usr/bin:/bin'
                os.environ['PATH'] = path_value
                code, value = self.run_entry('link', '--root', str(self.root), '--yes')
                self.assertEqual((code, value['outcome'], value['on_path']), (0, 'linked', expected), value)
                self.assertEqual(self.sh_finds_openwiz(path_value), expected, label)
                self.assertEqual(value['next'], 'Run openwiz from any terminal.' if expected else
                                 '%s is not on PATH; run: export PATH="$HOME/.local/bin:$PATH"' % bin_dir)

    def test_link_preview_reports_on_path_before_the_bin_folder_exists(self):
        self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET,
                       '--root', str(self.root), '--no-link')
        bin_dir = self.home / '.local/bin'
        self.assertFalse(bin_dir.exists())
        for label, extra_path, expected in (
            ('exact', f'{bin_dir}', True),
            ('trailing-slash', f'{bin_dir}/', True),
            ('dot-segment', f'{bin_dir}/./', True),
            ('literal-tilde', '~/.local/bin', False),
            ('parent-segment', f'{bin_dir}/..', False),
            ('absent', '/usr/bin', False),
        ):
            with self.subTest(label=label):
                os.environ['PATH'] = f'{extra_path}{os.pathsep}/usr/bin:/bin'
                code, value = self.run_entry('link', '--root', str(self.root))
                self.assertEqual((code, value['outcome'], value['on_path']), (0, 'preview', expected), value)
                self.assertFalse(bin_dir.exists())

    def test_readme_and_install_guide_match_unlinked_first_run_and_install_link(self):
        readme = (INSTALL.parents[1] / 'README.md').read_text(encoding='utf-8')
        guide = (INSTALL.parents[1] / 'docs/install.md').read_text(encoding='utf-8')
        self.assertIn('~/.local/lib/openwiz/current/openwiz --help', readme)
        self.assertNotIn('\nopenwiz --help\n', readme)
        self.assertIn('tools/install/install link --root <root>', guide)
        self.assertIn('tools/install/install link --root <root> --yes', guide)

    def test_the_printed_link_commands_carry_a_custom_state_root(self):
        state = self.base / 'synthetic state'
        code, value = self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET,
                                     '--root', str(self.root), '--state-root', str(state), '--no-link')
        self.assertEqual(code, 0, value)
        preview = shlex.split(value['next'].split('run ', 1)[1].split(' to preview')[0])
        self.assertEqual(preview, ['install', 'link', '--root', str(self.root), '--state-root', str(state)])
        code, value = self.run_entry(*preview[1:])
        self.assertEqual((code, value['outcome']), (0, 'preview'), value)
        confirm = shlex.split(value['next'].split('Run ', 1)[1].split(' to make it')[0])
        self.assertEqual(confirm, preview + ['--yes'])
        self.assertEqual(self.run_entry(*confirm[1:])[1]['outcome'], 'linked')

    def test_link_never_replaces_the_users_own_openwiz(self):
        self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET,
                       '--root', str(self.root), '--no-link')
        link = self.home / '.local/bin/openwiz'
        link.parent.mkdir(parents=True)
        link.write_text('synthetic user program')
        for argv in ((), ('--yes',)):
            code, value = self.run_entry('link', '--root', str(self.root), *argv)
            self.assertEqual(code, 5)
            self.assertIn(str(link) + ' already exists', value['reason'])
        self.assertEqual(link.read_text(), 'synthetic user program')
        code, value = self.run_entry('link', '--root', str(self.base / 'nothing'), '--yes')
        self.assertEqual(code, 5)
        self.assertIn('no packaged install here', value['reason'])
        self.assertNotIn('FileNotFoundError', value['reason'])

    def test_link_and_skills_refuse_uninstalled_roots_without_leaking_file_not_found(self):
        missing = self.base / 'missing-root'
        empty = self.base / 'empty-root'
        empty.mkdir(mode=0o700)
        for root in (missing, empty):
            for argv in (('link', '--root', str(root)),
                         ('link', '--root', str(root), '--yes'),
                         ('skills', '--root', str(root))):
                with self.subTest(argv=argv):
                    code, value = self.run_entry(*argv)
                    self.assertEqual((code, value['outcome']), (5, 'refused'), value)
                    self.assertIn('no packaged install here', value['reason'])
                    self.assertNotIn('FileNotFoundError', value['reason'])
        broken = self.base / 'broken-root'
        os.symlink(self.base / 'nonexistent-target', broken)
        for cmd in ('link', 'skills'):
            with self.subTest(broken=cmd):
                code, value = self.run_entry(cmd, '--root', str(broken))
                self.assertEqual((code, value['outcome']), (5, 'refused'), value)
                self.assertIn('symlink or non-directory ancestor', value['reason'])
        public_root = self.base / 'public-root'
        public_root.mkdir(mode=0o755)
        public_root.chmod(0o755)
        code, value = self.run_entry('link', '--root', str(public_root))
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertIn('path must be private', value['reason'])

    def test_remove_previews_and_deletes_matching_bin_link_allowing_relink_at_new_root(self):
        self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET, '--root', str(self.root))
        link = self.home / '.local/bin/openwiz'
        code, value = self.run_entry('link', '--root', str(self.root), '--yes')
        self.assertEqual((code, value['outcome']), (0, 'linked'), value)

        code, preview = self.run_entry('remove', '--root', str(self.root))
        self.assertEqual((code, preview['outcome']), (0, 'preview'), preview)
        self.assertIn(str(link), preview['delete'])
        self.assertTrue(link.is_symlink())

        code, removed = self.run_entry('remove', '--root', str(self.root), '--yes')
        self.assertEqual((code, removed['outcome']), (0, 'removed'), removed)
        self.assertIn(str(link), removed['delete'])
        self.assertFalse(os.path.lexists(link))

        second = self.base / 'root-two'
        code, value = self.run_entry('install', '--assets', str(self.assets('assets-two')),
                                     '--target', TARGET, '--root', str(second))
        self.assertEqual((code, value['outcome']), (0, 'installed'), value)
        code, relinked = self.run_entry('link', '--root', str(second), '--yes')
        self.assertEqual((code, relinked['outcome']), (0, 'linked'), relinked)
        self.assertEqual(os.readlink(link), str(second / 'current/openwiz'))

    def test_remove_never_deletes_foreign_file_or_other_root_bin_link(self):
        self.run_entry('install', '--assets', str(self.assets()), '--target', TARGET,
                       '--root', str(self.root), '--no-link')
        link = self.home / '.local/bin/openwiz'
        link.parent.mkdir(parents=True, exist_ok=True)
        other_target = str(self.base / 'other-root/current/openwiz')
        os.symlink(other_target, link)

        code, preview = self.run_entry('remove', '--root', str(self.root))
        self.assertEqual((code, preview['outcome']), (0, 'preview'), preview)
        self.assertNotIn(str(link), preview['delete'])
        code, removed = self.run_entry('remove', '--root', str(self.root), '--yes')
        self.assertEqual((code, removed['outcome']), (0, 'removed'), removed)
        self.assertNotIn(str(link), removed['delete'])
        self.assertEqual(os.readlink(link), other_target)

        os.unlink(link)
        link.write_text('synthetic user program')
        self.run_entry('install', '--assets', str(self.assets('assets-again')),
                       '--target', TARGET, '--root', str(self.root))
        code, removed = self.run_entry('remove', '--root', str(self.root), '--yes')
        self.assertEqual((code, removed['outcome']), (0, 'removed'), removed)
        self.assertNotIn(str(link), removed['delete'])
        self.assertEqual(link.read_text(), 'synthetic user program')

    def linked_remove_fixture(self, name):
        root = self.base / name
        self.assertEqual(self.run_entry('install', '--assets', str(self.assets(name + '-assets')),
                                       '--target', TARGET, '--root', str(root))[0], 0)
        self.assertEqual(self.run_entry('link', '--root', str(root), '--yes')[0], 0)
        return root, self.home / '.local/bin/openwiz'

    def test_remove_preserves_path_entries_replaced_after_selection(self):
        unlink = os.unlink
        for kind in ('file', 'directory', 'other-target', 'same-target', 'missing',
                     'bin-directory', 'bin-symlink', 'local-directory', 'local-symlink'):
            with self.subTest(kind=kind):
                self.home = self.base / ('home-' + kind)
                self.home.mkdir()
                with patch.dict(os.environ, {'HOME': str(self.home)}):
                    root, link = self.linked_remove_fixture(kind)
                    target = str(root / 'current/openwiz')
                    saved = self.base / ('saved-' + kind)
                    entry_path = link
                    if kind.startswith('bin-'):
                        entry_path = link.parent
                    elif kind.startswith('local-'):
                        entry_path = link.parent.parent
                    foreign = self.base / ('foreign-' + kind)
                    if kind == 'local-symlink':
                        (foreign / 'bin').mkdir(parents=True)
                        (foreign / 'bin/openwiz').symlink_to(target)
                    elif kind == 'bin-symlink':
                        foreign.mkdir()
                        (foreign / 'openwiz').symlink_to(target)

                    def replace(path, **kwargs):
                        if path == root / 'current':
                            entry_path.rename(saved)
                            if kind == 'file':
                                link.write_text('user file')
                            elif kind == 'directory':
                                link.mkdir()
                                (link / 'keep').write_text('user data')
                            elif kind in ('same-target', 'other-target'):
                                link.symlink_to(target if kind == 'same-target' else foreign)
                            elif kind.endswith('-symlink'):
                                entry_path.symlink_to(foreign)
                            elif kind.endswith('-directory'):
                                link.parent.mkdir(parents=True)
                                link.symlink_to(target)
                        return unlink(path, **kwargs)

                    with patch.object(os, 'unlink', side_effect=replace):
                        code, result = self.run_entry('remove', '--root', str(root), '--yes')
                    if kind == 'file':
                        self.assertTrue(link.is_file(), 'replacement regular file was deleted')
                        self.assertEqual(link.read_text(), 'user file')
                    elif kind == 'directory':
                        self.assertTrue((link / 'keep').is_file(), 'replacement directory was deleted')
                        self.assertEqual((link / 'keep').read_text(), 'user data')
                    elif kind != 'missing':
                        self.assertTrue(link.is_symlink(), 'replacement symlink was deleted')
                        self.assertEqual(os.readlink(link), str(foreign) if kind == 'other-target' else target)
                    self.assertEqual((code, result['outcome']), (0, 'removed'))
                    self.assertNotIn(str(link), result['delete'])
                    self.assertEqual(result['kept'], [] if kind == 'missing' else [str(link)])

    def test_remove_unlinks_relative_to_the_pinned_bin_directory(self):
        root, link = self.linked_remove_fixture('pinned')
        original_bin = self.base / 'original-bin'
        bin_info = link.parent.stat()
        unlink = os.unlink

        def move_bin(path, **kwargs):
            fd = kwargs.get('dir_fd')
            if path == link or (path == link.name and fd is not None and os.path.samestat(os.fstat(fd), bin_info)):
                link.parent.rename(original_bin)
                link.parent.mkdir()
                link.write_text('replacement tool')
            return unlink(path, **kwargs)

        with patch.object(os, 'unlink', side_effect=move_bin):
            code, result = self.run_entry('remove', '--root', str(root), '--yes')
        self.assertTrue(link.is_file(), 'replacement in the new bin directory was deleted')
        self.assertEqual(link.read_text(), 'replacement tool')
        self.assertFalse(os.path.lexists(original_bin / link.name))
        self.assertEqual((code, result['outcome']), (0, 'removed'))

    def test_remove_reports_path_io_errors_and_retries_without_losing_user_data(self):
        unlink, readlink = os.unlink, os.readlink
        for failure in ('initial-read', 'recheck-read', 'unlink'):
            with self.subTest(failure=failure):
                root, link = self.linked_remove_fixture(failure)
                sibling = link.parent / 'user-tool'
                sibling.write_text('keep this tool')
                bin_info = link.parent.stat()
                deleting = False

                def fail_read(path, **kwargs):
                    if (path in (link, link.name)
                            and (failure == 'initial-read' or (failure == 'recheck-read' and deleting))):
                        raise OSError(errno.EIO, 'test read failure')
                    return readlink(path, **kwargs)

                def fail_unlink(path, **kwargs):
                    nonlocal deleting
                    if path == root / 'current':
                        deleting = True
                    fd = kwargs.get('dir_fd')
                    in_bin = fd is not None and os.path.samestat(os.fstat(fd), bin_info)
                    if failure == 'unlink' and (path == link or (path == link.name and in_bin)):
                        raise OSError(errno.EIO, 'test write failure')
                    return unlink(path, **kwargs)

                with patch.object(os, 'readlink', side_effect=fail_read), patch.object(
                        os, 'unlink', side_effect=fail_unlink):
                    code, result = self.run_entry('remove', '--root', str(root), '--yes')
                self.assertTrue(link.is_symlink(), 'unvalidated PATH link was deleted')
                self.assertEqual(code, 5)
                if failure == 'initial-read':
                    self.assertEqual(result['outcome'], 'refused')
                    self.assertTrue((root / 'current').is_symlink())
                else:
                    self.assertEqual(result['outcome'], 'partial')
                    self.assertNotIn(str(link), result['delete'])
                    self.assertIn(str(root / 'current'), result['delete'])
                    self.assertIn(str(link), result['reason'])
                code, result = self.run_entry('remove', '--root', str(root), '--yes')
                self.assertEqual((code, result['outcome']), (0, 'removed'))
                self.assertFalse(os.path.lexists(link))
                self.assertEqual(sibling.read_text(), 'keep this tool')


class EarlyChannel(Installer):
    def publish_pro(self, assets_root, rc_version, source='1' * 40, tamper_sums=False, manifest_version=None):
        base = manifest_version or rc_version.split('-rc.', 1)[0]
        archive_name = f'openwiz-{base}-{TARGET}.tar.gz'
        manifest, archive, _ = self.bundle(version=base, source=source,
                                           mutate=lambda m: m.update(archive=archive_name))
        raw, data = manifest.read_bytes(), archive.read_bytes()
        tag_dir = assets_root / ('v' + rc_version)
        tag_dir.mkdir(parents=True, exist_ok=True)
        (tag_dir / (NAME + '.sha256')).write_bytes(
            f'{test_install.sha(raw)}  {NAME}.manifest.json\n'.encode())
        (tag_dir / (NAME + '.manifest.json')).write_bytes(raw)
        (tag_dir / f'openwiz-{base}-{TARGET}.manifest.json').write_bytes(raw)
        (tag_dir / archive_name).write_bytes(data)
        sums = (f'{test_install.sha(raw)}  openwiz-{base}-{TARGET}.manifest.json\n'
                f'{"0" * 64 if tamper_sums else test_install.sha(data)}  {archive_name}\n')
        (tag_dir / 'SHA256SUMS').write_bytes(sums.encode())
        return archive_name

    def setup_fake_gh(self, cfg):
        gh_path, cfg_path = test_pull.write_fake_gh(self.base, cfg)
        old_env = os.environ.get('FAKE_PRO_GH')
        os.environ['FAKE_PRO_GH'] = cfg_path
        self.addCleanup(lambda: os.environ.pop('FAKE_PRO_GH', None) if old_env is None
                        else os.environ.__setitem__('FAKE_PRO_GH', old_env))
        os.environ['PATH'] = str(Path(gh_path).parent) + os.pathsep + '/usr/bin:/bin'
        return cfg_path

    def test_early_download_install_status_public_supersede_and_remove(self):
        assets_root = self.base / 'pro-assets'
        archive_rc = self.publish_pro(assets_root, '0.1.2-rc.1', source='a' * 40)
        self.publish('v0.1.0', '0.1.0')
        self.feed('v0.1.0')
        cfg_path = self.setup_fake_gh({
            'logged_in': True, 'status': 200, 'assets': str(assets_root),
            'releases': [{'tag_name': 'v0.1.2-rc.1', 'prerelease': True, 'draft': False}],
        })
        packaged_assets = self.assets('packaged-assets')
        code, value = self.run_entry('install', '--assets', str(packaged_assets), '--target', TARGET,
                                     '--root', str(self.root))
        self.assertEqual((code, value['outcome']), (0, 'installed'), value)
        self.assertEqual(self.run_entry('status', '--root', str(self.root))[1]['channel'], 'packaged')

        dl = self.base / 'dl-early'
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(dl))
        self.assertEqual((code, value['outcome'], value['version'], value['channel'], value['origin']),
                         (0, 'downloaded', '0.1.2-rc.1', 'early', 'early'), value)
        self.assertEqual(sorted(p.name for p in dl.iterdir()),
                         sorted([NAME + '.sha256', NAME + '.manifest.json', archive_rc,
                                 'channel.json', 'early-release.json']))

        code, value = self.run_entry('install', '--assets', str(dl), '--target', TARGET, '--root', str(self.root))
        self.assertEqual((code, value['outcome'], value['version']), (0, 'installed', '0.1.2-rc.1'), value)
        self.assertEqual((self.root / 'channel.json').read_text(),
                         '{"schema":"openwiz.update-channel.v1","channel":"early"}\n')
        code, value = self.run_entry('status', '--root', str(self.root))
        self.assertEqual((code, value['outcome'], value['version'], value['channel']),
                         (0, 'installed', '0.1.2-rc.1', 'early'), value)

        code, value = self.run_entry('install', '--assets', str(packaged_assets), '--target', TARGET,
                                     '--root', str(self.root))
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertIn('explicit migration', value['reason'])

        dl_pinned = self.base / 'dl-early-pinned'
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(dl_pinned),
                                     '--version', 'v0.1.2-rc.1')
        self.assertEqual((code, value['outcome'], value['version']), (0, 'downloaded', '0.1.2-rc.1'), value)

        pub_archive = f'openwiz-0.1.2-{TARGET}.tar.gz'
        manifest, archive, _ = self.bundle(version='0.1.2', source='b' * 40,
                                           mutate=lambda m: m.update(archive=pub_archive))
        raw, data = manifest.read_bytes(), archive.read_bytes()
        prefix = '/openwizdev/OpenWiz/releases/download/v0.1.2/'
        sums = f'{test_install.sha(raw)}  openwiz-0.1.2-{TARGET}.manifest.json\n{test_install.sha(data)}  {pub_archive}\n'
        Host.routes.update({
            prefix + NAME + '.sha256': f'{test_install.sha(raw)}  {NAME}.manifest.json\n'.encode(),
            prefix + NAME + '.manifest.json': raw, prefix + pub_archive: data, prefix + 'SHA256SUMS': sums.encode(),
        })
        self.feed('v0.1.0', 'v0.1.2')
        dl_pub = self.base / 'dl-early-pub'
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(dl_pub))
        self.assertEqual((code, value['version'], value['channel'], value['origin']),
                         (0, '0.1.2', 'early', 'public'), value)
        code, value = self.run_entry('install', '--assets', str(dl_pub), '--target', TARGET, '--root', str(self.root))
        self.assertEqual((code, value['version']), (0, '0.1.2'), value)
        self.assertEqual(self.run_entry('status', '--root', str(self.root))[1]['channel'], 'early')

        code, value = self.run_entry('remove', '--root', str(self.root))
        self.assertEqual((code, value['outcome']), (0, 'preview'), value)
        self.assertIn(str(self.root / 'channel.json'), value['delete'])
        code, value = self.run_entry('remove', '--root', str(self.root), '--yes')
        self.assertEqual((code, value['outcome']), (0, 'removed'), value)
        self.assertFalse(self.root.exists())

        self.publish_pro(assets_root, '0.1.3-rc.1', source='c' * 40, tamper_sums=True)
        Path(cfg_path).write_text(json.dumps({
            'logged_in': True, 'status': 200, 'assets': str(assets_root),
            'releases': [{'tag_name': 'v0.1.3-rc.1', 'prerelease': True, 'draft': False}],
        }))
        bad_dl = self.base / 'dl-bad-early'
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(bad_dl))
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertIn('SHA256SUMS does not match', value['reason'])
        self.assertFalse(bad_dl.exists())

        self.publish_pro(assets_root, '0.1.4-rc.1', source='d' * 40, manifest_version='0.1.3')
        Path(cfg_path).write_text(json.dumps({
            'logged_in': True, 'status': 200, 'assets': str(assets_root),
            'releases': [{'tag_name': 'v0.1.4-rc.1', 'prerelease': True, 'draft': False}],
        }))
        mismatch_dl = self.base / 'dl-mismatch-early'
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(mismatch_dl))
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertIn('published version does not match its tag', value['reason'])
        self.assertFalse(mismatch_dl.exists())

    def test_early_download_refusals_and_default_unchanged(self):
        code, _ = self.run_entry('download', '--target', TARGET, '--dir', str(self.base / 'dl-rc'),
                                 '--version', 'v0.1.2-rc.1')
        self.assertEqual(code, 2)

        empty_bin = self.base / 'empty-bin'
        empty_bin.mkdir()
        os.environ['PATH'] = str(empty_bin)
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(self.base / 'dl-nogh'))
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertIn('gh auth login', value['reason'])

        cfg_path = self.setup_fake_gh({'logged_in': False})
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(self.base / 'dl-out'))
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertIn('gh auth login', value['reason'])

        Path(cfg_path).write_text(json.dumps({'logged_in': True, 'status': 404}))
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(self.base / 'dl-404'))
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertIn('OpenWiz Pro', value['reason'])
        self.assertIn('https://openwiz.dev/pro/', value['reason'])

    def setup_pro(self, *rcs):
        assets_root = self.base / 'pro-assets'
        for rc_version, source in rcs:
            self.publish_pro(assets_root, rc_version, source=source)
        self.publish('v0.1.0', '0.1.0')
        self.feed('v0.1.0')
        cfg_path = self.setup_fake_gh({'logged_in': True, 'status': 200, 'assets': str(assets_root), 'releases': []})
        return assets_root, cfg_path

    def download_pro_rc(self, assets_root, cfg_path, rc_version, folder):
        Path(cfg_path).write_text(json.dumps({
            'logged_in': True, 'status': 200, 'assets': str(assets_root),
            'releases': [{'tag_name': 'v' + rc_version, 'prerelease': True, 'draft': False}],
        }))
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(folder))
        self.assertEqual((code, value['version']), (0, rc_version), value)
        return folder

    def test_packaged_reinstall_preserves_unrelated_early_release_metadata(self):
        pkg_assets = self.assets('pkg-owner')
        self.assertEqual(self.run_entry('install', '--assets', str(pkg_assets), '--target', TARGET,
                                        '--root', str(self.root))[0], 0)
        owner_meta = self.root / 'early-release.json'
        owner_bytes = b'{"schema":"owner.private.v1","note":"keep"}\n'
        owner_meta.write_bytes(owner_bytes)
        owner_meta.chmod(0o600)
        self.assertEqual(self.run_entry('install', '--assets', str(pkg_assets), '--target', TARGET,
                                        '--root', str(self.root))[0], 0)
        self.assertTrue(owner_meta.is_file(), 'packaged reinstall deleted unrelated early-release.json')
        self.assertEqual(owner_meta.read_bytes(), owner_bytes)
        self.assertNotIn(str(owner_meta), self.run_entry('remove', '--root', str(self.root))[1]['delete'])
        assets_root, cfg_path = self.setup_pro(('0.1.2-rc.1', '1' * 40))
        dl1 = self.download_pro_rc(assets_root, cfg_path, '0.1.2-rc.1', self.base / 'dl-own')
        self.assertEqual(self.run_entry('install', '--assets', str(dl1), '--target', TARGET,
                                        '--root', str(self.root))[0], 5)
        self.assertEqual(owner_meta.read_bytes(), owner_bytes)

    def test_rc_upgrade_enospc_and_interrupted_activation_stay_consistent(self):
        assets_root, cfg_path = self.setup_pro(('0.1.2-rc.1', '1' * 40), ('0.1.2-rc.2', '2' * 40))
        dl1 = self.download_pro_rc(assets_root, cfg_path, '0.1.2-rc.1', self.base / 'dl-rc1')
        dl2 = self.download_pro_rc(assets_root, cfg_path, '0.1.2-rc.2', self.base / 'dl-rc2')
        self.assertEqual(self.run_entry('install', '--assets', str(dl1), '--target', TARGET,
                                        '--root', str(self.root))[0], 0)
        real_replace = entry.installer.replace_private
        entry.installer.replace_private = lambda *a, **k: (_ for _ in ()).throw(OSError(errno.ENOSPC, 'no space'))
        try:
            code, value = self.run_entry('install', '--assets', str(dl2), '--target', TARGET, '--root', str(self.root))
        finally:
            entry.installer.replace_private = real_replace
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        code, st = self.run_entry('status', '--root', str(self.root))
        self.assertEqual((code, st.get('version'), st.get('source')), (0, '0.1.2-rc.1', '1' * 40), st)
        raw2 = (assets_root / 'v0.1.2-rc.2' / f'openwiz-0.1.2-{TARGET}.manifest.json').read_bytes()
        staged = pull.stage(TARGET, '0.1.2-rc.2', '2' * 40, test_install.sha(raw2), self.root, self.root / 'state')
        self.assertEqual((staged['version'], staged['activated']), ('0.1.2-rc.2', False))
        (self.root / 'early-release.json').write_bytes(entry.installer.early_release_bytes(
            '0.1.2-rc.1', '1' * 40, next_entry={'version': '0.1.2-rc.2', 'source': '2' * 40}))
        entry.installer.activate_link(self.root / 'state/service/builds' / ('2' * 40), self.root)
        code, st = self.run_entry('status', '--root', str(self.root))
        self.assertEqual((code, st.get('version'), st.get('source')), (0, '0.1.2-rc.2', '2' * 40), st)

    def test_install_refuses_downgrade_under_lock_and_allows_reinstall(self):
        assets_root, cfg_path = self.setup_pro(('0.1.2-rc.1', '1' * 40), ('0.1.3-rc.1', '3' * 40))
        dl1 = self.download_pro_rc(assets_root, cfg_path, '0.1.2-rc.1', self.base / 'dl-rc1')
        dl3 = self.download_pro_rc(assets_root, cfg_path, '0.1.3-rc.1', self.base / 'dl-rc3')
        self.assertEqual(self.run_entry('install', '--assets', str(dl3), '--target', TARGET,
                                        '--root', str(self.root))[0], 0)
        code, value = self.run_entry('install', '--assets', str(dl1), '--target', TARGET, '--root', str(self.root))
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertEqual(self.run_entry('status', '--root', str(self.root))[1]['version'], '0.1.3-rc.1')
        self.assertEqual(self.run_entry('install', '--assets', str(dl3), '--target', TARGET,
                                        '--root', str(self.root))[0], 0)

    def test_packaged_install_allows_installing_older_public_version(self):
        self.publish('v0.1.1', '0.1.1', source='1' * 40)
        self.publish('v0.1.0', '0.1.0', source='0' * 40)
        dl1 = self.base / 'dl-pub-011'
        dl0 = self.base / 'dl-pub-010'
        self.assertEqual(self.run_entry('download', '--target', TARGET, '--dir', str(dl1), '--version', 'v0.1.1')[0], 0)
        self.assertEqual(self.run_entry('download', '--target', TARGET, '--dir', str(dl0), '--version', 'v0.1.0')[0], 0)
        code, value = self.run_entry('install', '--assets', str(dl1), '--target', TARGET, '--root', str(self.root))
        self.assertEqual((code, value['outcome'], value['version']), (0, 'installed', '0.1.1'), value)
        code, value = self.run_entry('install', '--assets', str(dl0), '--target', TARGET, '--root', str(self.root))
        self.assertEqual((code, value['outcome'], value.get('version')), (0, 'installed', '0.1.0'), value)
        code, st = self.run_entry('status', '--root', str(self.root))
        self.assertEqual((code, st['version'], st['channel']), (0, '0.1.0', 'packaged'), st)
        self.assertEqual(self.run_entry('install', '--assets', str(dl1), '--target', TARGET, '--root', str(self.root))[0], 0)
        assets_root, cfg_path = self.setup_pro(('0.1.1-rc.1', 'a' * 40))
        dl_rc = self.download_pro_rc(assets_root, cfg_path, '0.1.1-rc.1', self.base / 'dl-early-older')
        code, value = self.run_entry('install', '--assets', str(dl_rc), '--target', TARGET, '--root', str(self.root))
        self.assertEqual((code, value['outcome']), (5, 'refused'), value)
        self.assertIn('downgrade', value['reason'])
        self.assertEqual(self.run_entry('status', '--root', str(self.root))[1]['version'], '0.1.1')

    def test_early_first_public_install_clears_stale_early_release_metadata(self):
        self.root.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.root.mkdir(mode=0o700)
        stale = self.root / 'early-release.json'
        stale.write_bytes(entry.installer.early_release_bytes('0.1.2-rc.1', '1' * 40))
        stale.chmod(0o600)
        assets_root = self.base / 'pro-empty'
        assets_root.mkdir()
        self.publish('v0.1.2', '0.1.2', source='2' * 40)
        self.feed('v0.1.2')
        self.setup_fake_gh({'logged_in': True, 'status': 200, 'assets': str(assets_root), 'releases': []})
        dl = self.base / 'dl-early-pub-first'
        code, value = self.run_entry('download', '--early', '--target', TARGET, '--dir', str(dl))
        self.assertEqual((code, value['version'], value['origin']), (0, '0.1.2', 'public'), value)
        code, value = self.run_entry('install', '--assets', str(dl), '--target', TARGET, '--root', str(self.root))
        self.assertEqual((code, value['outcome'], value['version']), (0, 'installed', '0.1.2'), value)
        self.assertFalse(stale.exists())
        code, st = self.run_entry('status', '--root', str(self.root))
        self.assertEqual((code, st['outcome'], st['version'], st['channel']), (0, 'installed', '0.1.2', 'early'), st)

    def test_early_install_guide_bootstraps_installer_with_early_flag(self):
        guide = (INSTALL.parents[1] / 'docs/install.md').read_text(encoding='utf-8')
        section = guide.split('**Early builds', 1)[1].split('\n3. ', 1)[0]
        self.assertNotIn('"$openwiz"/tools/install/install download --early', section)
        self.assertIn('git clone', section)
        self.assertIn('openwiz_early=', section)
        self.assertLess(section.index('openwiz_early='), section.index('"$openwiz_early"'))

    def test_install_guide_matches_inplace_repair_and_remove_beside_folders(self):
        assets = self.assets()
        code, installed = self.run_entry('install', '--assets', str(assets), '--target', TARGET,
                                         '--root', str(self.root))
        self.assertEqual((code, installed['outcome'], installed['repaired']), (0, 'installed', False), installed)
        damaged_file = Path(installed['build']) / 'runtime/openwiz-build.txt'
        damaged_file.write_bytes(damaged_file.read_bytes() + b'corrupted\n')
        code, status = self.run_entry('status', '--root', str(self.root))
        self.assertEqual(code, 5, status)
        self.assertIn('installed asset mismatch', status['reason'])
        code, repaired = self.run_entry('install', '--assets', str(assets), '--target', TARGET,
                                        '--root', str(self.root))
        self.assertEqual((code, repaired['outcome'], repaired['repaired']), (0, 'installed', True), repaired)
        code, status = self.run_entry('status', '--root', str(self.root))
        self.assertEqual((code, status['outcome']), (0, 'installed'), status)

        guide = (INSTALL.parents[1] / 'docs/install.md').read_text(encoding='utf-8')
        recovery = guide.split('## If it is interrupted or fails', 1)[1].split('## Remove it', 1)[0]
        self.assertNotIn('installing the same release again refuses the same way', recovery)
        self.assertNotIn('delete only the `<root>/current` link', recovery)
        self.assertIn('"repaired": true', recovery)

        removal = guide.split('## Remove it', 1)[1].split('## OpenWiz 0.1.0', 1)[0]
        self.assertIn('`beside`', removal)
        self.assertIn('`contracts`', removal)
        self.assertIn('`.claude-plugin`', removal)


class CoreSkills(Installer):
    CORE = ('build-ticket', 'grill', 'install', 'launch-fleet', 'review-ticket', 'setup', 'to-spec', 'to-tickets', 'wiz')
    EXTRA = ('huntr', 'wayfind')

    def skill_bundle(self, name, shipped, core_bytes=None):
        files = {f'runtime/skills/{skill}/SKILL.md': f'---\nname: {skill}\n---\nSynthetic {skill}.\n'.encode()
                 for skill in shipped}
        if core_bytes is not None:
            files['runtime/skills/install/core.json'] = core_bytes
        return self.assets(name, override=files)

    def core_json(self, skills):
        return (json.dumps({'schema': 'openwiz.core-skills.v1', 'skills': list(skills)}, indent=2) + '\n').encode()

    def test_install_skills_copies_core_only_adds_extra_and_all_copies_everything(self):
        (self.home / '.claude').mkdir(mode=0o700)
        shipped = sorted(self.CORE + self.EXTRA)
        assets = self.skill_bundle('assets-core', shipped, self.core_json(self.CORE))
        self.assertEqual(self.run_entry('install', '--assets', str(assets), '--target', TARGET,
                                        '--root', str(self.root), '--no-link')[0], 0)
        code, value = self.run_entry('skills', '--root', str(self.root))
        self.assertEqual((code, value['outcome'], value['skills'], value['not_shipped']),
                         (0, 'installed', list(self.CORE), []), value)
        self.assertEqual(sorted(p.name for p in (self.home / '.claude/skills').iterdir()), list(self.CORE))
        self.assertEqual(sorted(p.name for p in (self.root / 'skills').iterdir()), list(self.CORE))
        plugin = json.loads((self.home / '.claude/.claude-plugin/plugin.json').read_text(encoding='utf-8'))
        self.assertEqual(plugin['skills'], ['./skills/' + n for n in self.CORE])

        code, added = self.run_entry('skills', '--root', str(self.root), '--skill', 'huntr')
        want_added = sorted(self.CORE + ('huntr',))
        self.assertEqual((code, added['outcome'], added['skills'], added['not_shipped']),
                         (0, 'installed', want_added, []), added)
        self.assertEqual(sorted(p.name for p in (self.home / '.claude/skills').iterdir()), want_added)

        code, bad = self.run_entry('skills', '--root', str(self.root), '--skill', 'missing-skill')
        self.assertEqual((code, bad['outcome']), (5, 'refused'), bad)
        self.assertEqual(sorted(p.name for p in (self.home / '.claude/skills').iterdir()), want_added)

        code, full = self.run_entry('skills', '--root', str(self.root), '--all')
        self.assertEqual((code, full['outcome'], full['skills'], full['not_shipped']),
                         (0, 'installed', shipped, []), full)
        self.assertEqual(sorted(p.name for p in (self.home / '.claude/skills').iterdir()), shipped)

        self.assertEqual(self.run_entry('skills', '--root', str(self.root), '--all', '--skill', 'huntr')[0], 2)
        self.assertEqual(self.run_entry('skills', '--root', str(self.root), '--skill', '../escape')[0], 2)

    def test_missing_core_skill_reports_not_shipped_and_bad_core_json_fails_closed(self):
        (self.home / '.claude').mkdir(mode=0o700)
        shipped = [n for n in self.CORE if n != 'wiz'] + list(self.EXTRA)
        assets = self.skill_bundle('assets-missing-core', shipped, self.core_json(self.CORE))
        self.assertEqual(self.run_entry('install', '--assets', str(assets), '--target', TARGET,
                                        '--root', str(self.root), '--no-link')[0], 0)
        code, value = self.run_entry('skills', '--root', str(self.root))
        expected = [n for n in self.CORE if n != 'wiz']
        self.assertEqual((code, value['outcome'], value['skills'], value['not_shipped']),
                         (0, 'partial', expected, ['wiz']), value)
        self.assertEqual(sorted(p.name for p in (self.home / '.claude/skills').iterdir()), expected)

        bad_cases = (
            ('not-json', b'{bad\n'),
            ('array', b'["install"]\n'),
            ('wrong-schema', b'{"schema":"openwiz.core-skills.v9","skills":["install"]}\n'),
            ('extra-key', b'{"schema":"openwiz.core-skills.v1","skills":["install"],"extra":1}\n'),
            ('duplicate-key', b'{"schema":"openwiz.core-skills.v1","skills":["install"],"skills":["setup"]}\n'),
            ('empty-list', b'{"schema":"openwiz.core-skills.v1","skills":[]}\n'),
            ('duplicate-skill', b'{"schema":"openwiz.core-skills.v1","skills":["install","install"]}\n'),
            ('bad-name', b'{"schema":"openwiz.core-skills.v1","skills":["../evil"]}\n'),
            ('non-string', b'{"schema":"openwiz.core-skills.v1","skills":[123]}\n'),
            ('all-unshipped', b'{"schema":"openwiz.core-skills.v1","skills":["ghost-skill"]}\n'),
        )
        for label, payload in bad_cases:
            with self.subTest(case=label):
                root = self.base / ('root-' + label)
                home = self.base / ('home-' + label)
                (home / '.claude').mkdir(parents=True, mode=0o700)
                bad_assets = self.skill_bundle('assets-' + label, ('install', 'setup'), payload)
                with patch.dict(os.environ, {'HOME': str(home)}):
                    self.assertEqual(self.run_entry('install', '--assets', str(bad_assets), '--target', TARGET,
                                                    '--root', str(root), '--no-link')[0], 0)
                    code, refused = self.run_entry('skills', '--root', str(root))
                self.assertEqual((code, refused['outcome']), (5, 'refused'), refused)
                self.assertFalse((home / '.claude/skills').exists())
                self.assertFalse((root / 'skills').exists())

        symlink_core = self.base / 'linked-core.json'
        real_core = self.base / 'real-core.json'
        real_core.write_bytes(self.core_json(('install',)))
        real_core.chmod(0o600)
        os.symlink(real_core, symlink_core)
        with self.assertRaises(entry.installer.Refused):
            entry.harness.read_core_skills(symlink_core)

        legacy_root = self.base / 'root-legacy'
        legacy_home = self.base / 'home-legacy'
        (legacy_home / '.claude').mkdir(parents=True, mode=0o700)
        legacy_assets = self.skill_bundle('assets-legacy', ('grill', 'huntr', 'setup'), core_bytes=None)
        with patch.dict(os.environ, {'HOME': str(legacy_home)}):
            self.assertEqual(self.run_entry('install', '--assets', str(legacy_assets), '--target', TARGET,
                                            '--root', str(legacy_root), '--no-link')[0], 0)
            code, legacy = self.run_entry('skills', '--root', str(legacy_root))
        self.assertEqual((code, legacy['outcome'], legacy['skills'], legacy['not_shipped']),
                         (0, 'installed', ['grill', 'huntr', 'launch-fleet', 'setup', 'to-tickets'], []), legacy)

    def test_successive_optional_skill_additions_preserve_both_plugin_manifests(self):
        (self.home / '.claude/skills/mine').mkdir(parents=True, mode=0o700)
        (self.home / '.claude/skills/mine/SKILL.md').write_text('owner skill\n', encoding='utf-8')
        shipped = sorted(self.CORE + self.EXTRA)
        assets = self.skill_bundle('assets-r1', shipped, self.core_json(self.CORE))
        self.assertEqual(self.run_entry('install', '--assets', str(assets), '--target', TARGET,
                                        '--root', str(self.root), '--no-link')[0], 0)
        (self.root / 'skills/mine').mkdir(parents=True, mode=0o700)
        (self.root / 'skills/mine/SKILL.md').write_text('owner canonical\n', encoding='utf-8')
        self.assertEqual(self.run_entry('skills', '--root', str(self.root), '--skill', 'huntr')[0], 0)
        self.assertEqual(self.run_entry('skills', '--root', str(self.root), '--skill', 'wayfind')[0], 0)
        expected = ['./skills/' + n for n in shipped]
        for manifest_path in (self.home / '.claude/.claude-plugin/plugin.json',
                              self.root / '.claude-plugin/plugin.json'):
            with self.subTest(manifest=str(manifest_path)):
                plugin = json.loads(manifest_path.read_text(encoding='utf-8'))
                self.assertEqual(plugin['skills'], expected)
                self.assertNotIn('./skills/mine', plugin['skills'])

    def test_empty_selection_returns_not_shipped_in_refused_skills_result(self):
        (self.home / '.claude').mkdir(mode=0o700)
        assets = self.skill_bundle('assets-r2', ('install', 'setup'), self.core_json(('ghost-b', 'ghost-a')))
        self.assertEqual(self.run_entry('install', '--assets', str(assets), '--target', TARGET,
                                        '--root', str(self.root), '--no-link')[0], 0)
        code, value = self.run_entry('skills', '--root', str(self.root))
        self.assertEqual((code, value.get('schema'), value.get('outcome'), value.get('skills'),
                          value.get('not_shipped')),
                         (5, 'openwiz.skills-install.v1', 'refused', [], ['ghost-a', 'ghost-b']), value)
        self.assertFalse((self.home / '.claude/skills').exists())
        self.assertFalse((self.root / 'skills').exists())

    def test_all_and_skill_still_refuse_malformed_core_json_at_cli(self):
        (self.home / '.claude').mkdir(mode=0o700)
        assets = self.skill_bundle('assets-r3', ('install', 'setup'), b'{bad\n')
        self.assertEqual(self.run_entry('install', '--assets', str(assets), '--target', TARGET,
                                        '--root', str(self.root), '--no-link')[0], 0)
        for flag in (('--all',), ('--skill', 'setup')):
            with self.subTest(flag=flag):
                code, value = self.run_entry('skills', '--root', str(self.root), *flag)
                self.assertEqual((code, value['outcome']), (5, 'refused'), value)
                self.assertFalse((self.home / '.claude/skills').exists())
                self.assertFalse((self.root / 'skills').exists())


if __name__ == '__main__':
    unittest.main()
