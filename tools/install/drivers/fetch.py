#!/usr/bin/env python3
import argparse
from contextlib import ExitStack, contextmanager
import datetime
import fcntl
import gzip
import hashlib
import http.client
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import shutil
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unicodedata
import urllib.parse
import zlib

sys.dont_write_bytecode = True

DESCRIPTION = """Install a driver that is not in the kernel.

add NAME --root ROOT --build BUILD --market-commit SHA
list --root ROOT
update --root ROOT --build BUILD --market-commit SHA
"""

KIT_FILES = (
    'kernel/driver-kit/kit.py',
    'kernel/driver-kit/schema.json',
    'kernel/records-kit/check.py',
    'kernel/driver-kit/hostkey.py',
    'kernel/driver-kit/hosts.json',
    'wizskills.lock',
    'openwiz-build.txt',
)
APPROVAL_FIELDS = ('repository', 'publisher', 'version', 'sha256')
KEY_HOST = {
    'origin': re.compile(r'https://[a-z0-9]+(?:-[a-z0-9]+)*(?:\.[a-z0-9]+(?:-[a-z0-9]+)*)+'),
    'variable': re.compile(r'[A-Z][A-Z0-9_]{0,63}'),
    'keychain': re.compile(r'[a-z0-9]+(?:[.-][a-z0-9]+)*'),
}
KEY_HOST_FILE = 'key-host.json'
KEY_HOST_LIMIT = 1 << 16
KERNEL_HOSTS = 'kernel/driver-kit/hosts.json'
TRUST_FILE = 'approval-source'
ASSET_HOSTS = frozenset({
    'github.com',
    'release-assets.githubusercontent.com',
    'objects.githubusercontent.com',
})
CDN_HOSTS = frozenset({
    'release-assets.githubusercontent.com',
    'objects.githubusercontent.com',
})
READ_HOSTS = ASSET_HOSTS | {'api.github.com', 'raw.githubusercontent.com'}
REQUIRED = {'driver': '0700', 'schema.json': '0600', 'README.md': '0600'}
PRIORITY = (
    'malformed-archive', 'unsafe-path', 'member-type', 'duplicate-member',
    'extra-file', 'missing-file', 'member-mode', 'member-sha256',
    'driver-name', 'release-identity', 'kit-schema', 'readme',
)
INTEGRITY_REFUSAL = 'fetch integrity refused: Driver fetcher: driver.tar.gz'
REASONS = {
    'archive-sha256': (
        'the archive does not match the pinned checksum',
        'do not use this release; pick a package whose checksum matches the asset'),
    'checksums': (
        'the checksums file does not match the release assets',
        'do not use this release; its SHA256SUMS does not match the assets'),
    'malformed-archive': (
        'the archive is not a valid driver package',
        'do not use this release; it must be a gzip USTAR of the three files'),
    'unsafe-path': (
        'the archive contains an unsafe path',
        'do not use this release; members must be the three root file names'),
    'member-type': (
        'the archive contains a member that is not a regular file',
        'do not use this release; every member must be a regular file'),
    'duplicate-member': (
        'the archive repeats a file',
        'do not use this release; each file must appear once'),
    'extra-file': (
        'the archive has a file the manifest does not name',
        'do not use this release; it must contain only driver, schema.json and README.md'),
    'missing-file': (
        'the archive is missing a file the manifest names',
        'do not use this release; it must contain driver, schema.json and README.md'),
    'member-mode': (
        'a file in the archive has the wrong mode',
        'do not use this release; driver must be mode 0700 and the data files 0600'),
    'member-sha256': (
        'a file in the archive does not match the manifest hash',
        'do not use this release; its files were changed after the manifest'),
    'driver-name': (
        'the driver name does not match the host you picked',
        'pick the host name this package declares; nothing was installed'),
    'release-identity': (
        'the manifest does not match the pinned release',
        'do not use this release; its version and kit commit must match the pin'),
    'kit-schema': (
        "schema.json does not match this build's driver kit",
        "run openwiz update, or install a driver release made with this build's kit"),
    'readme': (
        'the README has invalid driver, login or abilities declarations',
        'do not use this release; its README must declare the driver, login and abilities in plain text'),
    'asset-repository': (
        "the asset URL is not this repository's release",
        "do not use this listing; its asset must be the repository's own driver.tar.gz"),
}
DRIVER = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
VERSION = re.compile(r'^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$')
COMMIT = re.compile(r'^[0-9a-f]{40}$')
SHA = re.compile(r'^[0-9a-f]{64}$')
PUBLISHER = re.compile(r'^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$')
REPOSITORY = re.compile(r'^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*/[A-Za-z0-9_-][A-Za-z0-9_.-]*$')
ASSET_URL = re.compile(
    r'^https://github\.com/[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*/'
    r'[A-Za-z0-9_-][A-Za-z0-9_.-]*/releases/download/'
    r'v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)/driver\.tar\.gz$')
RECEIPT_PATH = re.compile(r'^receipts/[a-z0-9-]+/[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9a-f]{12}\.txt$')
PIN_RECEIPT_URL = re.compile(
    r'^https://github\.com/openwizdev/WizMarket/blob/([0-9a-f]{40})/'
    r'(receipts/([a-z0-9-]+)/([0-9]{4}-[0-9]{2}-[0-9]{2})-([0-9a-f]{12})\.txt)$')
LIMIT = 8 * 1024 * 1024
UNCOMPRESSED_LIMIT = 32 * 1024 * 1024
VERSION_OUTPUT_LIMIT = 64 * 1024
README_LIMIT = 64 * 1024
README_MAX_LINES = 500
README_FIELD_LIMIT = 200
README_MAX_ABILITIES = 32


class Refused(Exception):
    def __init__(self, error, next_step):
        self.error, self.next = error, next_step
        if '\n' in error or '\n' in next_step or not 1 <= len(error) <= 300 or not 1 <= len(next_step) <= 300:
            raise ValueError('bad refusal')


class Malformed(Exception):
    pass


def refuse_reason(kind):
    detail, next_step = REASONS[kind]
    if kind == 'asset-repository':
        raise Refused(detail, next_step)
    raise Refused(INTEGRITY_REFUSAL, f'{detail}. {next_step}')


def unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate field')
        value[key] = item
    return value


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load_json(raw):
    if isinstance(raw, bytes):
        raw = raw.decode('utf-8')
    return json.loads(raw, object_pairs_hook=unique)


def version_key(value):
    return tuple(int(part) for part in value.split('.'))


def release_url(package):
    return 'https://github.com/%s/releases/download/v%s/driver.tar.gz' % (
        package['repository'], package['version'])


def package_shape(package):
    fields = ('driver', 'version', 'repository', 'commit', 'asset_url', 'sha256', 'kit_commit')
    if not isinstance(package, dict) or set(package) != set(fields):
        return False
    return bool(
        isinstance(package['driver'], str) and DRIVER.fullmatch(package['driver'])
        and isinstance(package['version'], str) and VERSION.fullmatch(package['version'])
        and isinstance(package['repository'], str) and REPOSITORY.fullmatch(package['repository'])
        and isinstance(package['commit'], str) and COMMIT.fullmatch(package['commit'])
        and isinstance(package['asset_url'], str) and ASSET_URL.fullmatch(package['asset_url'])
        and isinstance(package['sha256'], str) and SHA.fullmatch(package['sha256'])
        and isinstance(package['kit_commit'], str) and COMMIT.fullmatch(package['kit_commit']))


def key_host_shape(value):
    return isinstance(value, dict) and set(value) == set(KEY_HOST) and all(
        isinstance(value[key], str) and pattern.fullmatch(value[key]) for key, pattern in KEY_HOST.items())


def listing_key_host(body):
    if 'key_host' not in body:
        return None
    if not key_host_shape(body['key_host']):
        raise Refused('the key host block is malformed',
                      'do not install this listing; its key_host must be origin, variable and keychain; '
                      'nothing was installed')
    return body['key_host']


def guard(path, label='the install root', flag='--root', path_label='the install path'):
    if not path.is_absolute() or '..' in path.parts or '.' in path.parts:
        raise Refused('%s must be an absolute path' % label,
                      'pass an absolute %s; nothing was written' % flag)
    for parent in (path, *path.parents):
        if parent.exists() or parent.is_symlink():
            if parent.is_symlink() or not parent.is_dir():
                raise Refused('a folder in %s is a link' % path_label,
                              'use a real directory you own; nothing was written')


def private(path, label='the install root'):
    try:
        meta = path.lstat()
    except OSError:
        raise Refused('%s must be a private directory you own' % label,
                      'create it as mode 0700 and owned by you; nothing was written')
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or stat.S_IMODE(meta.st_mode) != 0o700:
        raise Refused('%s must be a private directory you own' % label,
                      'set it to mode 0700; nothing was written')


def check_build_dir(build, rel=None):
    guard(build, label='the build directory', flag='--build', path_label='the build path')
    private(build, 'the build directory')
    if rel is not None:
        current = build
        for part in Path(rel).parts:
            if part in ('', '.', '..'):
                raise Refused('the build directory must be an absolute path',
                              'pass an absolute --build; nothing was written')
            current = current / part
            private(current, 'the build directory')


def read_build_file(build, rel, label, expected_mode=0o600, limit=LIMIT):
    rel = Path(rel)
    if rel.is_absolute() or '..' in rel.parts or '.' in rel.parts:
        raise Refused('the build file %s is not a private regular file you own' % label,
                      'select a complete verified build; nothing was installed')
    parent_rel = rel.parent if rel.parent != Path('.') else None
    check_build_dir(build, parent_rel)
    path = build / rel
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except (FileNotFoundError, NotADirectoryError):
        raise Refused('this build is missing %s' % label,
                      'select a complete build; nothing was installed')
    except OSError:
        raise Refused('the build file %s is not a private regular file you own' % label,
                      'select a complete verified build; nothing was installed')
    try:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                or stat.S_IMODE(meta.st_mode) != expected_mode
                or meta.st_nlink != 1 or meta.st_size > limit):
            raise Refused('the build file %s is not a private regular file you own' % label,
                          'select a complete verified build; nothing was installed')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(limit + 1)
    except Refused:
        raise
    except OSError:
        raise Refused('the build file %s is not a private regular file you own' % label,
                      'select a complete verified build; nothing was installed')
    finally:
        os.close(fd)
    if len(data) > limit:
        raise Refused('the build file %s is not a private regular file you own' % label,
                      'select a complete verified build; nothing was installed')
    return data


@contextmanager
def locked_root(root, exclusive):
    guard(root)
    private(root)
    flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise Refused('the private install root could not be opened',
                      'check the install root and try again')
    try:
        try:
            fcntl.flock(fd, flags | fcntl.LOCK_NB)
        except OSError:
            raise Refused('the install root could not be locked',
                          'wait for any running driver command to finish and try again')
        yield
    finally:
        os.close(fd)


class Client:
    def __init__(self, loopback):
        self.address = None
        self.verified_market_commits = set()
        if loopback:
            match = re.fullmatch(r'127\.0\.0\.1:([1-9][0-9]{0,4})', loopback)
            port = int(match.group(1)) if match else 0
            if not match or port > 65535:
                raise Refused('the loopback address is not 127.0.0.1:<port>',
                              'pass the fake GitHub as 127.0.0.1 and a port; nothing was installed')
            self.address = ('127.0.0.1', port)
        self.ssl = None if loopback else ssl.create_default_context()

    def get(self, url, role):
        current = url
        for hop in range(4):
            parts = urllib.parse.urlsplit(current)
            self._allow(parts, role, hop)
            target = parts.path or '/'
            if parts.query:
                target += '?' + parts.query
            if self.address:
                conn = http.client.HTTPConnection(self.address[0], self.address[1], timeout=30)
            else:
                conn = http.client.HTTPSConnection(parts.hostname, timeout=30, context=self.ssl)
            try:
                conn.request('GET', target, headers={
                    'Host': parts.hostname,
                    'User-Agent': 'OpenWiz-driver-package-v1',
                    'Accept': '*/*',
                    'Connection': 'close'})
                response = conn.getresponse()
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader('Location')
                    response.read(LIMIT + 1)
                    if not location:
                        break
                    current = urllib.parse.urljoin(current, location)
                    continue
                if response.status != 200:
                    response.read(LIMIT + 1)
                    raise Refused('the pinned release could not be downloaded',
                                  'try again when GitHub answers; nothing was installed')
                length = response.getheader('Content-Length')
                if length is not None and (not length.isdigit() or int(length) > LIMIT):
                    raise Refused('the download is larger than a driver package',
                                  'do not use this release; nothing was installed')
                data = response.read(LIMIT + 1)
            except Refused:
                raise
            except (http.client.HTTPException, OSError, ssl.SSLError, ValueError):
                raise Refused('the pinned release could not be downloaded',
                              'try again when GitHub answers; nothing was installed')
            finally:
                conn.close()
            if len(data) > LIMIT:
                raise Refused('the download is larger than a driver package',
                              'do not use this release; nothing was installed')
            return data
        raise Refused('the download redirected off GitHub',
                      'do not follow that link; the asset must stay on GitHub')

    def _allow(self, parts, role, hop):
        if parts.username or parts.password or parts.fragment or parts.port is not None:
            raise Refused('the download URL carries credentials',
                          'use a release URL with no user name, port or fragment; nothing was installed')
        if parts.scheme != 'https':
            raise Refused('the download switched to an unsecured link',
                          'the release must stay on HTTPS; nothing was installed')
        host = parts.hostname or ''
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise Refused('the download redirected off GitHub',
                          'do not follow that link; the asset must stay on GitHub')
        allowed = ASSET_HOSTS if role == 'asset' else READ_HOSTS
        if host not in allowed or (role == 'asset' and hop == 0 and host != 'github.com'):
            raise Refused('the download redirected off GitHub',
                          'do not follow that link; the asset must stay on GitHub')
        if role == 'read' and hop == 0 and host not in ('api.github.com', 'raw.githubusercontent.com'):
            raise Refused('the download redirected off GitHub',
                          'do not follow that link; the asset must stay on GitHub')
        if parts.query and not (host in CDN_HOSTS or (
                hop == 0 and host == 'api.github.com' and re.fullmatch(r'ref=[0-9a-f]{40}', parts.query))):
            raise Refused('the download URL carries credentials',
                          'use a release URL with no token; nothing was installed')


def manifest_of(raw):
    try:
        value = load_json(raw)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        return None
    files = value.get('files') if isinstance(value, dict) else None
    if not isinstance(value, dict) or set(value) != {
            'driver', 'version', 'driver_contract', 'kit_commit', 'files'}:
        return None
    if value['driver_contract'] != 'openwiz:driver v1' or not isinstance(files, list) or len(files) != 3:
        return None
    if not DRIVER.fullmatch(value['driver']) or not VERSION.fullmatch(value['version']):
        return None
    if not COMMIT.fullmatch(value['kit_commit']):
        return None
    seen = {}
    for item in files:
        if not isinstance(item, dict) or set(item) != {'path', 'mode', 'sha256'}:
            return None
        path, mode, hashed = item['path'], item['mode'], item['sha256']
        if path in seen or path not in REQUIRED or mode != REQUIRED[path] or not SHA.fullmatch(hashed):
            return None
        seen[path] = item
    if set(seen) != set(REQUIRED):
        return None
    value['files'] = seen
    return value


def safe_name(name):
    if not isinstance(name, str) or '\\' in name or name.startswith('/'):
        return False
    parts = name.split('/')
    return bool(parts) and all(part not in ('', '.', '..') for part in parts)


def archive_members(archive):
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(archive), mode='rb') as compressed:
            raw = compressed.read(UNCOMPRESSED_LIMIT + 1)
    except (OSError, EOFError, zlib.error) as error:
        raise Malformed() from error
    if len(raw) > UNCOMPRESSED_LIMIT:
        raise Malformed()
    offset = 0
    found = []
    while raw[offset:offset + 512] != bytes(512):
        block = raw[offset:offset + 512]
        if len(block) < 512 or block[257:265] != b'ustar\x0000':
            raise Malformed()
        try:
            member = tarfile.TarInfo.frombuf(block, 'ascii', 'strict')
        except (ValueError, tarfile.TarError) as error:
            raise Malformed() from error
        offset += 512
        end = offset + member.size
        if member.size < 0 or end > len(raw):
            raise Malformed()
        found.append((member, raw[offset:end]))
        offset += ((member.size + 511) // 512) * 512
    if len(raw) - offset < 1024 or any(raw[offset:]):
        raise Malformed()
    return found


def judge(package, manifest, archive, kit_schema):
    failures = set()
    if manifest['driver'] != package['driver']:
        failures.add('driver-name')
    if manifest['version'] != package['version'] or manifest['kit_commit'] != package['kit_commit']:
        failures.add('release-identity')
    seen, readme = set(), None
    try:
        members = archive_members(archive)
    except Malformed:
        return {'malformed-archive'}, None
    for member, data in members:
        path = member.name
        if not safe_name(path):
            failures.add('unsafe-path')
        if path in seen:
            failures.add('duplicate-member')
        seen.add(path)
        if path not in manifest['files']:
            failures.add('extra-file')
        if member.type != tarfile.REGTYPE:
            failures.add('member-type')
            continue
        entry = manifest['files'].get(path)
        if entry is not None:
            if '%04o' % member.mode != entry['mode']:
                failures.add('member-mode')
            if digest(data) != entry['sha256']:
                failures.add('member-sha256')
        if path == 'schema.json' and data != kit_schema:
            failures.add('kit-schema')
        if path == 'README.md':
            readme = data
    if set(REQUIRED) - seen:
        failures.add('missing-file')
    return failures, readme


def unsafe_display_char(char):
    category = unicodedata.category(char)
    return category[0] == 'C' or category in ('Zl', 'Zp')


def sanitize_display(text, limit=README_FIELD_LIMIT):
    return ''.join(char for char in str(text) if not unsafe_display_char(char))[:limit]


def readme_of(data, driver):
    if len(data) > README_LIMIT:
        return None
    try:
        lines = data.decode('utf-8').replace('\r\n', '\n').split('\n')
    except UnicodeError:
        return None
    if len(lines) > README_MAX_LINES:
        return None
    names = [line[len('Driver: '):] for line in lines if line.startswith('Driver: ')]
    logins = [line[len('Login: '):] for line in lines if line.startswith('Login: ')]
    abilities = [line[len('Abilities: '):] for line in lines if line.startswith('Abilities: ')]
    if names != [driver] or len(logins) != 1 or len(abilities) != 1:
        return None
    login, ability_text = logins[0], abilities[0]
    if (not login.strip() or len(login) > README_FIELD_LIMIT or len(ability_text) > README_FIELD_LIMIT
            or any(unsafe_display_char(char) for value in (login, ability_text) for char in value)):
        return None
    can = [part.strip() for part in ability_text.split(',')]
    if not can or len(can) > README_MAX_ABILITIES or any(not part for part in can):
        return None
    return login, can, ability_text


def tag_commit(client, repository, version):
    owner, repo = repository.split('/', 1)
    url = 'https://api.github.com/repos/%s/%s/git/ref/tags/v%s' % (owner, repo, version)
    try:
        body = load_json(client.get(url, 'read'))
    except (UnicodeError, json.JSONDecodeError, ValueError, Refused):
        raise Refused('the release tag does not resolve to the pinned commit',
                      'do not install this package; its tag and commit disagree')
    obj = body.get('object') if isinstance(body, dict) else None
    for _ in range(3):
        if not isinstance(obj, dict):
            break
        kind, sha = obj.get('type'), obj.get('sha')
        if kind == 'commit' and isinstance(sha, str) and COMMIT.fullmatch(sha):
            return sha
        if kind != 'tag' or not isinstance(sha, str) or not COMMIT.fullmatch(sha):
            break
        try:
            peeled = load_json(client.get(
                'https://api.github.com/repos/%s/%s/git/tags/%s' % (owner, repo, sha), 'read'))
        except (UnicodeError, json.JSONDecodeError, ValueError, Refused):
            break
        obj = peeled.get('object') if isinstance(peeled, dict) else None
    raise Refused('the release tag does not resolve to the pinned commit',
                  'do not install this package; its tag and commit disagree')


def prepare(package, publisher, kind, client, kit_schema, receipt_date, key_host=None):
    if not package_shape(package) or not PUBLISHER.fullmatch(publisher):
        raise Refused('the package block is malformed',
                      'do not install this listing; its package block does not match the contract')
    if package['asset_url'] != release_url(package):
        refuse_reason('asset-repository')
    if tag_commit(client, package['repository'], package['version']) != package['commit']:
        raise Refused('the release tag does not resolve to the pinned commit',
                      'do not install this package; its tag and commit disagree')
    base = package['asset_url'][:-len('driver.tar.gz')]
    archive = client.get(package['asset_url'], 'asset')
    manifest_bytes = client.get(base + 'manifest.json', 'asset')
    sums = client.get(base + 'SHA256SUMS', 'asset')
    if digest(archive) != package['sha256']:
        refuse_reason('archive-sha256')
    expect = ('%s  driver.tar.gz\n%s  manifest.json\n' % (digest(archive), digest(manifest_bytes))).encode()
    if sums != expect:
        refuse_reason('checksums')
    manifest = manifest_of(manifest_bytes)
    if manifest is None:
        raise Refused(INTEGRITY_REFUSAL,
                      'do not use this release; its manifest must name the three files')
    failures, readme = judge(package, manifest, archive, kit_schema)
    if failures:
        refuse_reason(next(kind for kind in PRIORITY if kind in failures))
    declared = readme_of(readme, package['driver'])
    if declared is None:
        refuse_reason('readme')
    login, can, ability_text = declared
    files = {}
    for member, data in archive_members(archive):
        if member.name in REQUIRED:
            files[member.name] = data
    return {
        'name': package['driver'], 'publisher': publisher, 'version': package['version'],
        'repository': package['repository'], 'sha256': package['sha256'],
        'login': login, 'can': can, 'abilities': ability_text,
        'receipt_date': receipt_date, 'kind': kind, 'key_host': key_host,
        'files': files,
    }


def show(checked, ask):
    lines = []
    if checked['kind'] == 'listed':
        lines.append('Warning: %s has not passed the kit.' % checked['name'])
    lines.extend([
        'Name: ' + checked['name'],
        'Publisher: ' + checked['publisher'],
        'Version: ' + checked['version'],
        'Login: ' + sanitize_display(checked['login']),
        'Abilities: ' + sanitize_display(checked['abilities']),
    ])
    if checked['key_host']:
        lines.extend([
            'Key host: ' + checked['key_host']['origin'],
            'Key names: variable %s, keychain entry %s' % (
                checked['key_host']['variable'], checked['key_host']['keychain']),
        ])
    if checked['receipt_date']:
        lines.append('Receipt: ' + checked['receipt_date'])
    if checked['kind'] != 'pin':
        lines.extend(['Repository: ' + checked['repository'], 'SHA-256: ' + checked['sha256']])
    if ask:
        lines.append('This change needs its own yes.')
    elif checked['kind'] == 'listed':
        lines.append('This listed driver needs its own yes.')
    elif checked['kind'] == 'verified':
        lines.append('Confirm this verified driver to install it.')
    print('\n'.join(lines), file=sys.stderr, flush=True)


def gate(checked, ask):
    show(checked, ask)
    kind = checked['kind']
    if kind == 'pin':
        return True
    yes = 'install-unverified' if kind == 'listed' else 'yes'
    if sys.stdin is not None and sys.stdin.isatty():
        print('Type %s to install this release or no to skip it.' % yes, file=sys.stderr, flush=True)
        try:
            answer = sys.stdin.readline().strip()
        except OSError:
            answer = ''
        if ask and answer == 'no':
            return False
        if answer == yes:
            return True
    if ask:
        error = ('this listed driver has not passed the kit' if kind == 'listed'
                 else 'this change is not covered by the earlier yes')
        raise Refused(error, 'rerun update in a terminal and type %s for this release after the confirmation' % yes)
    if kind == 'listed':
        raise Refused('this listed driver has not passed the kit',
                      'rerun add in a terminal and type install-unverified after the warning')
    raise Refused('this verified driver is not installed without a yes',
                  'rerun add in a terminal and type yes after the confirmation')


def spawn(program):
    with tempfile.TemporaryDirectory(prefix='openwiz-driver-home-') as home:
        os.chmod(home, 0o700)
        proc = subprocess.Popen(
            [str(program), 'version'], cwd=str(program.parent),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={'PATH': '/usr/bin:/bin', 'HOME': home, 'TMPDIR': home})
        deadline = time.monotonic() + 30
        chunks = []
        size = 0
        overflow = False
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                os.set_blocking(proc.stdout.fileno(), False)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise subprocess.TimeoutExpired(proc.args, 30)
                    try:
                        chunk = os.read(proc.stdout.fileno(), VERSION_OUTPUT_LIMIT + 1 - size)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > VERSION_OUTPUT_LIMIT:
                        overflow = True
                        proc.kill()
                        break
            if overflow:
                proc.wait(timeout=5)
                return subprocess.CompletedProcess(proc.args, 1, b'', b'')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(proc.args, 30)
            returncode = proc.wait(timeout=remaining)
            return subprocess.CompletedProcess(proc.args, returncode, b''.join(chunks), b'')
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            raise
        finally:
            if proc.stdout is not None:
                proc.stdout.close()


def stage_and_run(kit, checked):
    with tempfile.TemporaryDirectory(prefix='openwiz-driver-') as temporary:
        root = Path(temporary)
        os.chmod(root, 0o700)
        with ExitStack() as cleanup:
            write_kit(root, kit, kit, cleanup)
            cleanup.pop_all()
        folder = root / 'drivers' / checked['name']
        folder.mkdir(parents=True)
        os.chmod(folder.parent, 0o700)
        os.chmod(folder, 0o700)
        for name, mode in REQUIRED.items():
            write_file(folder / name, checked['files'][name], int(mode, 8))
        try:
            result = spawn(folder / 'driver')
        except (OSError, subprocess.TimeoutExpired):
            raise Refused('the driver version answer failed',
                          'do not install this package; nothing was saved')
    if result.returncode != 0:
        raise Refused('the driver version answer failed',
                      'do not install this package; nothing was saved')
    try:
        value = load_json(result.stdout)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise Refused('the driver version answer does not match its declared name and abilities',
                      'do not install this package; nothing was saved')
    if (not isinstance(value, dict) or set(value) != {'driver', 'records', 'can'}
            or value['driver'] != checked['name'] or value['can'] != checked['can']
            or not isinstance(value['records'], list) or not value['records']):
        raise Refused('the driver version answer does not match its declared name and abilities',
                      'do not install this package; nothing was saved')


def write_file(path, data, mode):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
    except OSError:
        path.unlink()
        raise


def load_install_manifest(build):
    raw = read_build_file(build, 'install-manifest.json', 'install-manifest.json', 0o600)
    try:
        manifest = load_json(raw)
        assets = manifest.get('assets') if isinstance(manifest, dict) else None
        if not isinstance(assets, list) or manifest.get('schema') != 'openwiz.install.v1':
            raise ValueError('invalid install manifest')
    except (UnicodeError, ValueError):
        raise Refused('the build has an invalid install manifest',
                      'select a complete verified build; nothing was installed')
    return manifest


def build_kit(build, manifest=None):
    if manifest is None:
        manifest = load_install_manifest(build)
    assets = manifest['assets']
    files = {}
    for rel in KIT_FILES:
        entries = [item for item in assets if isinstance(item, dict) and item.get('path') == 'runtime/' + rel]
        data = read_build_file(build, Path('runtime') / rel, rel, 0o600)
        identity = {'path': 'runtime/' + rel, 'mode': '0600', 'bytes': len(data), 'sha256': digest(data)}
        if entries != [identity]:
            raise Refused('the build kit file %s does not match the install manifest' % rel,
                          'select a complete verified build; nothing was installed')
        files[rel] = data
    return files


def missing_kit(root, kit):
    missing = []
    for rel, data in kit.items():
        path = root / rel
        guard(path.parent)
        for parent in path.parents:
            if parent == root:
                break
            if parent.exists():
                private(parent)
        try:
            meta = path.lstat()
        except FileNotFoundError:
            missing.append(rel)
            continue
        if (not stat.S_ISREG(meta.st_mode) or stat.S_IMODE(meta.st_mode) != 0o600
                or meta.st_uid != os.getuid() or meta.st_nlink != 1 or path.read_bytes() != data):
            raise Refused('the installed kit file %s does not match the selected build' % rel,
                          'use a fresh private install root for this build; nothing was replaced')
    return missing


def write_kit(root, kit, paths, rollback):
    for rel in paths:
        for parent in reversed(Path(rel).parents[:-1]):
            folder = root / parent
            if not folder.exists():
                folder.mkdir(mode=0o700)
                rollback.callback(folder.rmdir)
                folder.chmod(0o700)
        path = root / rel
        write_file(path, kit[rel], 0o600)
        rollback.callback(path.unlink)


def install(root, kit, checked):
    drivers = root / 'drivers'
    if drivers.is_symlink() or (drivers.exists() and not drivers.is_dir()):
        raise Refused('the drivers folder is a link',
                      'use a real drivers directory you own; nothing was written')
    if drivers.exists():
        private(drivers)
        guard(drivers)
    dest = drivers / checked['name']
    if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
        raise Refused('the driver folder is a link',
                      'remove the link and add the driver again; nothing was replaced')
    token = secrets.token_hex(8)
    stage = drivers / ('.staging-%s-%s' % (checked['name'], token))
    backup = drivers / ('.backup-%s-%s' % (checked['name'], token))
    approval = (json.dumps({key: checked[key] for key in APPROVAL_FIELDS}, indent=2) + '\n').encode()
    try:
        missing = missing_kit(root, kit)
        stage_and_run(kit, checked)
        with ExitStack() as rollback:
            if not drivers.exists():
                drivers.mkdir(mode=0o700)
                rollback.callback(drivers.rmdir)
                drivers.chmod(0o700)
            stage.mkdir(mode=0o700)
            rollback.callback(shutil.rmtree, stage, ignore_errors=True)
            stage.chmod(0o700)
            for name, mode in REQUIRED.items():
                write_file(stage / name, checked['files'][name], int(mode, 8))
            write_file(stage / 'approval.json', approval, 0o600)
            write_file(stage / TRUST_FILE, (checked['kind'] + '\n').encode(), 0o600)
            if checked['key_host']:
                record = {'approval': {key: checked[key] for key in APPROVAL_FIELDS}, 'key_host': checked['key_host']}
                write_file(stage / KEY_HOST_FILE, (json.dumps(record, indent=2) + '\n').encode(), 0o600)
            write_kit(root, kit, missing, rollback)
            if dest.exists():
                os.rename(dest, backup)
                rollback.callback(os.rename, backup, dest)
            os.rename(stage, dest)
            rollback.pop_all()
            shutil.rmtree(backup, ignore_errors=True)
    except OSError:
        raise Refused('the driver could not be written',
                      'check that the drivers folder is yours; the previous driver was left in place')


def core_driver(build, name, manifest):
    check_build_dir(build, Path('runtime'))
    rel = 'runtime/adapters/%s/driver' % name
    entries = [item for item in manifest['assets'] if isinstance(item, dict) and item.get('path') == rel]
    adapters = build / 'runtime' / 'adapters'
    if adapters.exists() or adapters.is_symlink():
        private(adapters, 'the build directory')
        folder = adapters / name
        if folder.exists() or folder.is_symlink():
            private(folder, 'the build directory')
            driver_path = folder / 'driver'
            if driver_path.exists() or driver_path.is_symlink():
                data = read_build_file(build, Path(rel), rel, 0o700)
                identity = {'path': rel, 'mode': '0700', 'bytes': len(data), 'sha256': digest(data)}
                if entries != [identity]:
                    raise Refused('the core driver %s does not match the install manifest' % name,
                                  'select a complete verified build; nothing was installed')
                return True
    if entries:
        raise Refused('this build is missing %s' % rel,
                      'select a complete verified build; nothing was installed')
    return False


def pin_evidence_shape(evidence):
    if not isinstance(evidence, dict):
        return False
    if set(evidence) == {'bundled_version'}:
        return isinstance(evidence['bundled_version'], str) and bool(VERSION.fullmatch(evidence['bundled_version']))
    if set(evidence) == {'receipt'}:
        return isinstance(evidence['receipt'], str) and bool(PIN_RECEIPT_URL.fullmatch(evidence['receipt']))
    return False


def verify_market_commit(client, commit):
    if not COMMIT.fullmatch(commit):
        raise Refused('the WizMarket commit is not a full commit',
                      'pass the recorded 40-character main commit; nothing was installed')
    if commit in client.verified_market_commits:
        return
    try:
        body = load_json(client.get(
            'https://api.github.com/repos/openwizdev/WizMarket/git/ref/heads/main', 'read'))
    except (UnicodeError, json.JSONDecodeError, ValueError, Refused):
        raise Refused('the WizMarket commit could not be checked against WizMarket main',
                      'pass a recorded 40-character WizMarket main commit; nothing was installed')
    obj = body.get('object') if isinstance(body, dict) else None
    main_sha = obj.get('sha') if isinstance(obj, dict) else None
    if (not isinstance(body, dict) or body.get('ref') != 'refs/heads/main'
            or not isinstance(obj, dict) or obj.get('type') != 'commit'
            or not isinstance(main_sha, str) or not COMMIT.fullmatch(main_sha)):
        raise Refused('the WizMarket commit could not be checked against WizMarket main',
                      'pass a recorded 40-character WizMarket main commit; nothing was installed')
    if commit == main_sha:
        client.verified_market_commits.add(commit)
        return
    try:
        compared = load_json(client.get(
            'https://api.github.com/repos/openwizdev/WizMarket/compare/%s...%s' % (main_sha, commit), 'read'))
    except (UnicodeError, json.JSONDecodeError, ValueError, Refused):
        raise Refused('the WizMarket commit does not belong to WizMarket main',
                      'pass a recorded 40-character WizMarket main commit; nothing was installed')
    base = compared.get('base_commit') if isinstance(compared, dict) else None
    merge_base = compared.get('merge_base_commit') if isinstance(compared, dict) else None
    ahead = compared.get('ahead_by') if isinstance(compared, dict) else None
    behind = compared.get('behind_by') if isinstance(compared, dict) else None
    if (not isinstance(compared, dict) or compared.get('status') != 'behind'
            or type(ahead) is not int or ahead != 0
            or type(behind) is not int or behind <= 0
            or not isinstance(base, dict) or base.get('sha') != main_sha
            or not isinstance(merge_base, dict) or merge_base.get('sha') != commit):
        raise Refused('the WizMarket commit does not belong to WizMarket main',
                      'pass a recorded 40-character WizMarket main commit; nothing was installed')
    client.verified_market_commits.add(commit)


def verify_pin_evidence(client, package, publisher, evidence, manifest):
    if 'bundled_version' in evidence:
        build_version = manifest.get('version')
        if (not isinstance(build_version, str) or not VERSION.fullmatch(build_version)
                or version_key(evidence['bundled_version']) >= version_key(build_version)):
            raise Refused('the pin evidence is not valid',
                          "use the build's pins.json; nothing was installed")
        return None
    matched = PIN_RECEIPT_URL.fullmatch(evidence['receipt'])
    receipt_commit, receipt_path, listing_id, _, commit_prefix = matched.groups()
    if commit_prefix != package['commit'][:12]:
        raise Refused("this pin's receipt is not a reviewed receipt for the pinned commit",
                      'do not install it; the receipt must match the package and the kit run')
    verify_market_commit(client, receipt_commit)
    try:
        body = load_json(client.get(
            'https://raw.githubusercontent.com/openwizdev/WizMarket/%s/listings/%s.json' % (
                receipt_commit, listing_id), 'read'))
    except (UnicodeError, json.JSONDecodeError, ValueError, Refused):
        raise Refused("this pin's receipt is not a reviewed receipt for the pinned commit",
                      'do not install it; the receipt must match the package and the kit run')
    tags = body.get('tags') if isinstance(body, dict) else None
    proof = body.get('proof') if isinstance(body, dict) else None
    if (not isinstance(body, dict) or body.get('status') != 'verified'
            or body.get('publisher') != publisher or body.get('package') != package
            or not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags)
            or not ({'driver', 'harness'} & set(tags))
            or not isinstance(proof, dict) or proof.get('receipt') != receipt_path):
        raise Refused("this pin's receipt is not a reviewed receipt for the pinned commit",
                      'do not install it; the receipt must match the package and the kit run')
    try:
        text = client.get(
            'https://raw.githubusercontent.com/openwizdev/WizMarket/%s/%s' % (
                receipt_commit, receipt_path), 'read').decode('utf-8')
    except (UnicodeError, Refused):
        raise Refused("this pin's receipt is not a reviewed receipt for the pinned commit",
                      'do not install it; the receipt must match the package and the kit run')
    date = bind_receipt(text, package, receipt_path, listing_id)
    if date is None:
        raise Refused("this pin's receipt is not a reviewed receipt for the pinned commit",
                      'do not install it; the receipt must match the package and the kit run')
    return date


def load_pin(build, name, client, manifest):
    check_build_dir(build, Path('runtime'))
    rel = 'runtime/pins.json'
    entries = [item for item in manifest['assets'] if isinstance(item, dict) and item.get('path') == rel]
    path = build / 'runtime' / 'pins.json'
    if not entries:
        if path.exists() or path.is_symlink():
            raise Refused('the pin file does not match the install manifest',
                          'select a complete verified build; nothing was installed')
        return None
    data = read_build_file(build, Path(rel), 'pins.json', 0o600)
    identity = {'path': rel, 'mode': '0600', 'bytes': len(data), 'sha256': digest(data)}
    if entries != [identity]:
        raise Refused('the pin file does not match the install manifest',
                      'select a complete verified build; nothing was installed')
    try:
        value = load_json(data)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise Refused('the pin file is not a driver package pin',
                      "use the build's pins.json; nothing was installed")
    if not isinstance(value, dict) or set(value) != {'contract', 'pins'} or value['contract'] != 'openwiz.driver-package.v1':
        raise Refused('the pin file is not a driver package pin',
                      "use the build's pins.json; nothing was installed")
    if not isinstance(value['pins'], list):
        raise Refused('the pin file is not a driver package pin',
                      "use the build's pins.json; nothing was installed")
    found = None
    seen_drivers = set()
    for entry in value['pins']:
        if not isinstance(entry, dict) or set(entry) != {'package', 'publisher', 'evidence'}:
            raise Refused('the pin file is not a driver package pin',
                          "use the build's pins.json; nothing was installed")
        package = entry['package']
        publisher = entry['publisher']
        evidence = entry['evidence']
        if (not package_shape(package) or len(package['driver']) > 40
                or not isinstance(publisher, str) or not PUBLISHER.fullmatch(publisher) or len(publisher) > 39
                or not pin_evidence_shape(evidence)):
            raise Refused('the pin file is not a driver package pin',
                          "use the build's pins.json; nothing was installed")
        driver = package['driver']
        if driver in seen_drivers:
            if driver == name:
                raise Refused('more than one pin matches this host',
                              'keep one pin for this driver; nothing was installed')
            raise Refused('the pin file is not a driver package pin',
                          "use the build's pins.json; nothing was installed")
        seen_drivers.add(driver)
        if driver == name:
            found = (package, publisher, evidence)
    if found is None:
        return None
    package, publisher, evidence = found
    date = verify_pin_evidence(client, package, publisher, evidence, manifest)
    return package, publisher, date


def filled(line, prefix):
    return line.startswith(prefix) and len(line) > len(prefix) and line[len(prefix)] != ' '


def bind_receipt(text, package, path, listing_id):
    found = re.fullmatch(
        r'receipts/([a-z0-9-]+)/([0-9]{4}-[0-9]{2}-[0-9]{2})-([0-9a-f]{12})\.txt', path)
    if (found is None or found.group(1) != listing_id or '\r' in text
            or text.count('\n') != 14 or not text.endswith('\n')):
        return None
    file_date, prefix = found.group(2), found.group(3)
    if prefix != package['commit'][:12]:
        return None
    lines = text.splitlines()
    if len(lines) != 14:
        return None
    try:
        datetime.date.fromisoformat(file_date)
    except ValueError:
        return None
    variable = ((1, '# host: '), (4, '# harness: '), (5, '# model: '),
                (7, '# run by: '), (8, 'pass version: '), (11, 'pass stop: '))
    if any(not filled(lines[index], prefix) for index, prefix in variable):
        return None
    if lines[0] != '# listing: ' + listing_id:
        return None
    if lines[2] != '# driver: %s@%s' % (package['repository'], package['commit']):
        return None
    if lines[3] != '# kit: openwizdev/OpenWiz@%s' % package['kit_commit']:
        return None
    if lines[6] != '# date: ' + file_date:
        return None
    if lines[9] != 'pass start: the run posted builder status note <note>':
        return None
    if lines[10] != 'pass wake: the run edited builder status note <note>':
        return None
    if lines[12] != 'pass token: no login or token passed through the driver':
        return None
    if lines[13] != 'Result: 5 of 5 pass':
        return None
    return file_date


def market_listing(client, commit, name):
    verify_market_commit(client, commit)
    try:
        rows = load_json(client.get(
            'https://api.github.com/repos/openwizdev/WizMarket/contents/listings?ref=' + commit, 'read'))
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise Refused('the WizMarket snapshot could not be read',
                      'use the recorded main commit; nothing was installed')
    if not isinstance(rows, list):
        raise Refused('the WizMarket snapshot could not be read',
                      'use the recorded main commit; nothing was installed')
    matches = []
    for row in rows:
        filename = row.get('name') if isinstance(row, dict) else None
        if row.get('type') != 'file' or not isinstance(filename, str):
            continue
        if not re.fullmatch(r'[a-z0-9-]{2,40}\.json', filename):
            continue
        try:
            body = load_json(client.get(
                'https://raw.githubusercontent.com/openwizdev/WizMarket/%s/listings/%s' % (commit, filename),
                'read'))
        except (UnicodeError, json.JSONDecodeError, ValueError):
            raise Refused('a WizMarket listing is not JSON',
                          'use a snapshot whose listings are JSON; nothing was installed')
        if not isinstance(body, dict) or 'package' not in body:
            continue
        package = body.get('package')
        if isinstance(package, dict) and package.get('driver') == name:
            matches.append((body, filename[:-len('.json')]))
    if not matches:
        return None
    if len(matches) > 1:
        raise Refused('more than one WizMarket listing matches this host',
                      'use a snapshot with one listing for this driver; nothing was installed')
    body, listing_id = matches[0]
    tags = body.get('tags')
    if (not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags)
            or not ({'driver', 'harness'} & set(tags))):
        raise Refused('this listing is not a driver',
                      'pick a driver or harness listing; nothing was installed')
    publisher = body.get('publisher')
    status = body.get('status')
    if not isinstance(publisher, str) or status not in ('listed', 'verified'):
        raise Refused('the package block is malformed',
                      'do not install this listing; its package block does not match the contract')
    date = None
    if status == 'verified':
        proof = body.get('proof')
        path = proof.get('receipt') if isinstance(proof, dict) else None
        if not isinstance(path, str) or not RECEIPT_PATH.fullmatch(path):
            raise Refused("this verified listing's receipt is not a reviewed receipt for the pinned commit",
                          'do not install it; the receipt must match the package and the kit run')
        try:
            text = client.get(
                'https://raw.githubusercontent.com/openwizdev/WizMarket/%s/%s' % (commit, path), 'read').decode('utf-8')
        except (UnicodeError, Refused):
            raise Refused("this verified listing's receipt is not a reviewed receipt for the pinned commit",
                          'do not install it; the receipt must match the package and the kit run')
        date = bind_receipt(text, body['package'], path, listing_id)
        if date is None:
            raise Refused("this verified listing's receipt is not a reviewed receipt for the pinned commit",
                          'do not install it; the receipt must match the package and the kit run')
    key_host = listing_key_host(body)
    return body['package'], publisher, 'verified' if status == 'verified' else 'listed', date, key_host


def resolve(name, build, commit, client, manifest):
    if not DRIVER.fullmatch(name):
        raise Refused('that host name is not a driver name',
                      'use the lowercase name the driver declares; nothing was installed')
    if not COMMIT.fullmatch(commit):
        raise Refused('the WizMarket commit is not a full commit',
                      'pass the recorded 40-character main commit; nothing was installed')
    if core_driver(build, name, manifest):
        return None, None, 'core', None, None
    pin = load_pin(build, name, client, manifest)
    if pin is not None:
        package, publisher, date = pin
        return package, publisher, 'pin', date, None
    return market_listing(client, commit, name)


def place(root, kit, checked):
    install(root, kit, checked)
    return {
        'name': checked['name'], 'version': checked['version'],
        'publisher': checked['publisher'], 'repository': checked['repository'],
        'sha256': checked['sha256']}


def add(name, root, build, commit, client):
    manifest = load_install_manifest(build)
    found = resolve(name, build, commit, client, manifest)
    if found is None:
        raise Refused('no WizMarket listing matches this host',
                      'check the name, or the recorded WizMarket commit; nothing was installed')
    package, publisher, kind, date, key_host = found
    if kind == 'core':
        raise Refused('this host is a core driver in the selected build',
                      "use the build's copy; nothing was downloaded")
    if kind == 'pin':
        key_host = pinned_key_host(root, name, package, publisher)
    kit = build_kit(build, manifest)
    checked = prepare(package, publisher, kind, client, kit['kernel/driver-kit/schema.json'], date, key_host)
    refuse_key_host_clash(checked, kit, saved_key_hosts(root, replacing=name))
    if not gate(checked, False):
        raise Refused('this driver is not installed without a yes',
                      'rerun add in a terminal after the confirmation')
    return place(root, kit, checked)


def private_record(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or stat.S_IMODE(meta.st_mode) != 0o600 or meta.st_uid != os.getuid()
                or meta.st_nlink != 1 or meta.st_size > KEY_HOST_LIMIT):
            raise ValueError('not a private regular file')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            raw = stream.read(KEY_HOST_LIMIT + 1)
        if len(raw) > KEY_HOST_LIMIT:
            raise ValueError('record exceeds byte limit')
    finally:
        os.close(fd)
    return load_json(raw)


def closed_strings(value, fields):
    return isinstance(value, dict) and set(value) == set(fields) and all(isinstance(value[k], str) for k in fields)


def saved_key_host_record(folder):
    path = folder / KEY_HOST_FILE
    if not path.exists() and not path.is_symlink():
        return None, None
    try:
        record, approval = private_record(path), private_record(folder / 'approval.json')
    except (OSError, UnicodeError, ValueError):
        record = approval = None
    if (not isinstance(record, dict) or set(record) != {'approval', 'key_host'}
            or not closed_strings(record['approval'], APPROVAL_FIELDS) or not key_host_shape(record['key_host'])
            or not closed_strings(approval, APPROVAL_FIELDS) or record['approval'] != approval):
        raise Refused('the saved key host for %s could not be read' % folder.name,
                      'add that driver again, or remove its folder; nothing was installed')
    return record['key_host'], approval


def saved_key_host(folder):
    return saved_key_host_record(folder)[0]


def saved_key_hosts(root, replacing=None):
    drivers = root / 'drivers'
    if not drivers.exists() and not drivers.is_symlink():
        return {}
    if drivers.is_symlink() or not drivers.is_dir():
        raise Refused('the drivers folder is a link',
                      'use a real drivers directory you own; nothing was changed')
    private(drivers)
    saved = {}
    for child in sorted(drivers.iterdir(), key=lambda item: item.name):
        if child.name.startswith('.') or child.is_symlink() or not child.is_dir() or child.name == replacing:
            continue
        entry = saved_key_host(child)
        if entry is not None:
            saved[child.name] = entry
    return saved


def pinned_key_host(root, name, package, publisher):
    folder = root / 'drivers' / name
    if folder.is_symlink() or not folder.is_dir():
        return None
    try:
        entry, approval = saved_key_host_record(folder)
    except Refused as refused:
        raise Refused(refused.error, 'a pin carries no key host, so remove that driver\'s folder and add it again; '
                      'nothing was installed')
    if entry is None:
        return None
    if approval['repository'] != package['repository'] or approval['publisher'] != publisher:
        return None
    return entry


def refuse_key_host_clash(checked, kit, saved):
    if not checked['key_host']:
        return
    try:
        kernel = load_json(kit[KERNEL_HOSTS].decode('utf-8'))
    except (UnicodeError, json.JSONDecodeError, ValueError):
        kernel = None
    if not isinstance(kernel, dict) or not all(
            isinstance(entry, dict) and all(isinstance(entry.get(key), str) for key in ('variable', 'keychain'))
            for entry in kernel.values()):
        raise Refused("the selected build's key host registry is not valid",
                      'reinstall OpenWiz; nothing was installed')
    name = checked['name']
    others = list(kernel.values()) + [entry for other, entry in saved.items() if other != name]
    if name in kernel or any(checked['key_host'][key] == entry[key]
                             for entry in others for key in ('variable', 'keychain')):
        raise Refused('this key host is already used by another host (its name, variable or keychain entry)',
                      'ask the driver author for different names, or remove the other driver; nothing was installed')


def approvals(root):
    drivers = root / 'drivers'
    if not drivers.exists() and not drivers.is_symlink():
        return []
    if drivers.is_symlink() or not drivers.is_dir():
        raise Refused('the drivers folder is a link',
                      'use a real drivers directory you own; nothing was changed')
    private(drivers)
    rows = []
    for child in sorted(drivers.iterdir(), key=lambda item: item.name):
        if child.name.startswith('.') or child.is_symlink() or not child.is_dir():
            continue
        path = child / 'approval.json'
        if not path.exists() and not path.is_symlink():
            continue
        try:
            value = private_record(path)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
            raise Refused('the saved approval for %s is not valid' % child.name,
                          'add that driver again; nothing else was changed')
        if not isinstance(value, dict) or any(
                not isinstance(value.get(key), str) for key in APPROVAL_FIELDS):
            raise Refused('the saved approval for %s is not valid' % child.name,
                          'add that driver again; nothing else was changed')
        rows.append((child.name, value))
    return rows


def approval_source(root, name):
    path = root / 'drivers' / name / TRUST_FILE
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                or stat.S_IMODE(meta.st_mode) != 0o600 or meta.st_nlink != 1 or meta.st_size > 9):
            return None
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            raw = stream.read(10)
        return raw.decode('utf-8').strip() if len(raw) <= 9 else None
    except (OSError, UnicodeError):
        return None
    finally:
        os.close(fd)


def decide(old, old_kind, package, publisher, kind, key_hosts=(None, None)):
    same = (old['repository'] == package['repository'] and old['publisher'] == publisher
            and key_hosts[0] == key_hosts[1])
    version = package['version']
    if same and old_kind == kind and old['version'] == version and old['sha256'] == package['sha256']:
        return 'unchanged'
    if kind == 'pin':
        return 'pin'
    if (same and old_kind in ('verified', 'listed') and kind == 'verified'
            and VERSION.fullmatch(old['version']) and version_key(version) > version_key(old['version'])):
        return 'move'
    return 'ask'


def update(root, build, commit, client):
    manifest = load_install_manifest(build)
    kit = None
    updated, unchanged, planned = [], [], []
    saved = saved_key_hosts(root)
    for name, old in approvals(root):
        previous = {'name': name, 'version': old['version']}
        found = resolve(name, build, commit, client, manifest)
        if found is None or found[2] == 'core':
            unchanged.append(previous)
            continue
        package, publisher, kind, date, key_host = found
        if kind == 'pin':
            same_source = old['repository'] == package['repository'] and old['publisher'] == publisher
            key_host = saved.get(name) if same_source else None
        if not package_shape(package):
            raise Refused('the package block is malformed',
                          'do not install this listing; its package block does not match the contract')
        choice = decide(old, approval_source(root, name), package, publisher, kind, (saved.get(name), key_host))
        if choice == 'unchanged':
            unchanged.append(previous)
            continue
        if kit is None:
            kit = build_kit(build, manifest)
        checked = prepare(package, publisher, kind, client, kit['kernel/driver-kit/schema.json'], date, key_host)
        current = dict(saved)
        for item, _, _ in planned:
            current.pop(item['name'], None)
            if item['key_host']:
                current[item['name']] = item['key_host']
        refuse_key_host_clash(checked, kit, current)
        if choice == 'ask' and not gate(checked, True):
            unchanged.append(previous)
            continue
        planned.append((checked, old['version'], choice))
    for checked, previous, choice in planned:
        row = place(root, kit, checked)
        if choice == 'move':
            notice = 'Notice: %s moved from %s to %s, same publisher %s.' % (
                row['name'], previous, row['version'], row['publisher'])
            print(notice, file=sys.stderr)
            row = {'name': row['name'], 'from': previous, 'to': row['version'], 'notice': notice}
        updated.append(row)
    return {'updated': updated, 'unchanged': unchanged}


def list_drivers(root):
    rows = []
    for name, value in approvals(root):
        rows.append({'name': name, 'repository': value['repository'], 'publisher': value['publisher'],
                     'version': value['version'], 'sha256': value['sha256']})
    return {'drivers': rows}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused('the command was not understood',
                      'use add, list or update with --root; nothing was changed')


def parse(argv):
    parser = Parser(prog='fetch.py', description=DESCRIPTION)
    sub = parser.add_subparsers(dest='command')
    commands = {}
    for name in ('add', 'update', 'list'):
        commands[name] = sub.add_parser(name)
        commands[name].add_argument('--root', required=True)
    for name in ('add', 'update'):
        commands[name].add_argument('--build', required=True)
        commands[name].add_argument('--market-commit', required=True)
        commands[name].add_argument('--loopback')
    commands['add'].add_argument('name')
    args = parser.parse_args(argv)
    if args.command not in commands:
        raise Refused('the command was not understood',
                      'use add, list or update with --root; nothing was changed')
    return args


def main(argv):
    try:
        args = parse(argv)
        root = Path(args.root)
        with locked_root(root, exclusive=args.command != 'list'):
            if args.command == 'list':
                result = list_drivers(root)
            else:
                client = Client(args.loopback)
                build = Path(args.build)
                if args.command == 'add':
                    result = add(args.name, root, build, args.market_commit, client)
                else:
                    result = update(root, build, args.market_commit, client)
    except Refused as refused:
        sys.stdout.write(json.dumps({'error': refused.error, 'next': refused.next}) + '\n')
        return 1
    sys.stdout.write(json.dumps(result) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
