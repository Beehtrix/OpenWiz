#!/usr/bin/env python3
import argparse
import ctypes
import errno
import fcntl
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness
import hot_swap
import install
from install import require

FOLDERS = {'driver': 'drivers', 'market-item': 'market'}
KINDS = ('skills', *FOLDERS)
MEMBER = re.compile(r'[A-Za-z0-9_+-][A-Za-z0-9_+.-]*(/[A-Za-z0-9_+-][A-Za-z0-9_+.-]*)*')
DIGEST = '.sha256'
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_PAYLOAD_BYTES = 32 * 1024 * 1024
MAX_LOGICAL_BYTES = MAX_PAYLOAD_BYTES
MAX_PAYLOAD_MEMBERS = 2000


def exchange(staged, live):
    libc = ctypes.CDLL(None, use_errno=True)
    names = os.fsencode(staged), os.fsencode(live)
    call = getattr(libc, 'renamex_np' if sys.platform == 'darwin' else 'renameat2', None)
    if call is None:
        raise OSError(errno.ENOSYS, 'no atomic exchange on this system', str(live))
    if call(*names, 2) if sys.platform == 'darwin' else call(-100, names[0], -100, names[1], 2):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(live))


def store(state, kind, ident, version):
    return state / 'components' / kind / ident / version


def managed(path):
    return path.is_dir() and not path.is_symlink() and harness.ours(path)


def copies(kind, ident, root, home, codex_home):
    if kind != 'skills':
        place = root / FOLDERS[kind] / ident
        install.path_guard(place)
        return [place] if place.is_dir() else []
    bases = [Path(codex_home) if name == 'codex' and codex_home else home / rel for name, rel, _ in harness.HARNESSES]
    places = []
    for base in (*bases, root):
        place = base / 'skills' / ident
        install.path_guard(place)
        if managed(place):
            places.append(place)
    return places


def tree(folder):
    files = {}
    for path in sorted(folder.rglob('*')):
        meta = path.lstat()
        if stat.S_ISDIR(meta.st_mode):
            continue
        rel = path.relative_to(folder).as_posix()
        if stat.S_ISREG(meta.st_mode):
            data, opened = hot_swap.read_regular_bytes(path, MAX_PAYLOAD_BYTES, label='component file')
            files[rel] = (stat.S_IMODE(opened.st_mode), hashlib.sha256(data).hexdigest())
        else:
            files[rel] = (stat.S_IMODE(meta.st_mode), 'not a regular file')
    return files


def overlaps(path, others):
    return any(path == other or path.startswith(other + '/') or other.startswith(path + '/') for other in others)


def read_archive(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise install.Refused('payload archive must be a regular file') from None
        raise
    with os.fdopen(fd, 'rb') as stream:
        meta = os.fstat(stream.fileno())
        require(stat.S_ISREG(meta.st_mode), 'payload archive must be a regular file')
        require(meta.st_size <= MAX_ARCHIVE_BYTES, 'payload archive exceeds byte limit')
        data = stream.read(MAX_ARCHIVE_BYTES + 1)
    require(len(data) <= MAX_ARCHIVE_BYTES, 'payload archive exceeds byte limit')
    return data


def read_payload(kind, ident, manifest, archive):
    value = hot_swap.read_json(Path(manifest))
    install.shape(value, 'schema record kind id version sha256')
    require((value['schema'], value['record'], value['kind'], value['id'])
            == (hot_swap.SCHEMA, 'component-manifest', kind, ident)
            and hot_swap.matches(hot_swap.VERSION, value['version']) and install.digest(value['sha256']),
            'component manifest does not name this component')
    data = read_archive(Path(archive))
    require(install.sha(data) == value['sha256'], 'payload checksum mismatch')
    with gzip.GzipFile(fileobj=io.BytesIO(data), mode='rb') as compressed:
        raw = compressed.read(MAX_PAYLOAD_BYTES + 1)
    require(len(raw) <= MAX_PAYLOAD_BYTES, 'payload exceeds byte limit')
    files = {}
    remaining = MAX_LOGICAL_BYTES
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as bundle:
        for member in bundle:
            require(len(files) < MAX_PAYLOAD_MEMBERS, 'too many payload members')
            require(member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and member.sparse is None
                    and not member.pax_headers and MEMBER.fullmatch(member.name)
                    and member.mode in (0o600, 0o700), 'unsafe payload member')
            require(not overlaps(member.name, files), 'duplicate or overlapping payload member')
            require(0 <= member.size <= remaining, 'payload exceeds logical byte limit')
            with bundle.extractfile(member) as stream:
                data = stream.read(member.size)
            require(len(data) == member.size, 'incomplete payload member')
            files[member.name] = (member.mode, data)
            remaining -= member.size
    require(files, 'empty payload')
    return value['version'], value['sha256'], files


def write_staged(folder, rel, data, mode):
    destination = folder / rel
    for parent in reversed(destination.relative_to(folder).parents):
        install.directory(folder / parent)
    install.write(destination, data, mode)


def keep(state, kind, ident, version, checksum, files):
    folder = store(state, kind, ident, version)
    if folder.exists():
        install.private(folder)
        digest_path = folder / DIGEST
        install.private(digest_path, False)
        stored, _ = hot_swap.read_regular_bytes(digest_path, 128, label='component digest')
        require(stored.decode('utf-8') == checksum, 'a different payload for the same version')
        return
    for level in (folder.parent.parent.parent, folder.parent.parent, folder.parent):
        install.directory(level)
    staged = Path(tempfile.mkdtemp(prefix='.stage-', dir=folder.parent))
    try:
        for rel, (mode, data) in files.items():
            write_staged(staged, rel, data, mode)
        install.write(staged / DIGEST, checksum.encode())
        os.rename(staged, folder)
    finally:
        shutil.rmtree(staged, ignore_errors=True)


def kept(state, kind, ident, version):
    folder = store(state, kind, ident, version)
    install.private(folder)
    return folder, {rel: entry for rel, entry in tree(folder).items() if rel != DIGEST}


def on(place, shipped):
    live = tree(place)
    return all(live.get(rel) == entry for rel, entry in shipped.items())


def hand_changed(places, *versions):
    return [{'path': str(place), 'reason': f'{place} was changed by hand, so it was left as it is'}
            for place in places if not any(on(place, shipped) for shipped in versions)]


def stage(place, source, shipped, wanted):
    staged = place.parent / f'.openwiz-stage-{place.name}'
    require(not os.path.lexists(staged), f'{staged} is in the way; nothing was changed')
    live = tree(place)
    carried = [rel for rel in live if rel not in shipped]
    require(not any(overlaps(rel, wanted) for rel in carried), f'the new version would replace your own file in {place}')
    require(all(live[rel][1] != 'not a regular file' for rel in carried), f'{place} holds a link; nothing was changed')
    staged.mkdir(mode=0o700)
    try:
        for rel, origin in [(rel, source / rel) for rel in wanted] + [(rel, place / rel) for rel in carried]:
            data, meta = hot_swap.read_regular_bytes(origin, MAX_PAYLOAD_BYTES, label='component file')
            write_staged(staged, rel, data, stat.S_IMODE(meta.st_mode))
    except BaseException:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    return staged


def run(action, kind, ident, root, *, state_root=None, home=None, codex_home=None, manifest=None, archive=None):
    require(action in ('adopt', 'swap', 'back') and kind in KINDS and hot_swap.matches(hot_swap.ID, ident),
            'unknown action or component')
    require((action == 'back') == (manifest is None and archive is None), 'use back alone, or give a payload')
    root = Path(root)
    install.path_guard(root)
    install.private(root)
    with os.fdopen(os.open(root / 'install.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as lock:
        meta = os.fstat(lock.fileno())
        require(stat.S_ISREG(meta.st_mode) and stat.S_IMODE(meta.st_mode) == 0o600
                and meta.st_uid == os.getuid() and meta.st_nlink == 1, 'invalid installer lock')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = Path(state_root) if state_root else root / 'state'
        install.path_guard(state)
        install.private(state)
        require(stat.S_IMODE(state.stat().st_mode) == 0o700, 'installer state mode must be 0700')
        places = copies(kind, ident, root, Path(home) if home else Path.home(), codex_home)
        return locked(action, kind, ident, state, places, manifest, archive)


def locked(action, kind, ident, state, places, manifest, archive):
    require(places, f'{kind} {ident} is not installed here')
    record = state / 'installed-set.json'
    value, _ = hot_swap.read_set(record)
    row = next((r for r in value['components'] if (r['kind'], r['id']) == (kind, ident)), None)
    result = dict(kind=kind, id=ident, action=action, switched=[], skipped=[])
    if action == 'adopt':
        require(row is None, f'{kind} {ident} is already recorded')
        version, checksum, files = read_payload(kind, ident, manifest, archive)
        shipped = {rel: (mode, install.sha(data)) for rel, (mode, data) in files.items()}
        result['skipped'] = hand_changed(places, shipped)
        if result['skipped']:
            return dict(result, outcome='skipped')
        keep(state, kind, ident, version, checksum, files)
        value['components'].append(dict(kind=kind, id=ident, current=version, last_good=version, history=[]))
        hot_swap.write_set(record, value)
        return dict(result, outcome='adopted', current=version, last_good=version)
    require(row is not None, f'{kind} {ident} is not recorded; adopt it first')
    _, shipped = kept(state, kind, ident, row['current'])
    if action == 'swap':
        require(row['current'] == row['last_good'] or row['history'][:1] == [{'version': row['current'],
                                                                                'result': 'good'}],
                'the current version awaits health confirmation; verify it or go back')
        version, checksum, files = read_payload(kind, ident, manifest, archive)
        require(version != row['current'], f'{kind} {ident} is already on {version}')
        target = dict(current=version, last_good=row['current'])
        wanted = {rel: (mode, install.sha(data)) for rel, (mode, data) in files.items()}
    else:
        target = dict(current=row['last_good'], last_good=row['last_good'])
        wanted = kept(state, kind, ident, target['current'])[1]
    result.update(target, skipped=hand_changed(places, shipped, wanted))
    if result['skipped'] or target['current'] == row['current']:
        return dict(result, outcome='skipped' if result['skipped'] else 'unchanged')
    if action == 'swap':
        keep(state, kind, ident, version, checksum, files)
    source, wanted = kept(state, kind, ident, target['current'])
    moving = [place for place in places if not on(place, wanted)]
    staged = []
    try:
        for place in moving:
            staged.append(stage(place, source, shipped, wanted))
        if action == 'swap':
            row.update(target)
            hot_swap.write_set(record, value)
        for place, folder in zip(moving, staged):
            exchange(folder, place)
            result['switched'].append(str(place))
        if action == 'back':
            row.update(target)
            hot_swap.write_set(record, value)
    finally:
        for folder in staged:
            shutil.rmtree(folder, ignore_errors=True)
    return dict(result, outcome='swapped')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Record, swap or restore one skill, driver or market item.')
    parser.add_argument('action', choices=('adopt', 'swap', 'back'))
    parser.add_argument('--kind', choices=KINDS, required=True)
    parser.add_argument('--id', dest='ident', required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--state-root', type=Path)
    parser.add_argument('--manifest', type=Path, help='verified component manifest')
    parser.add_argument('--archive', type=Path, help='the exact payload the manifest names')
    args = vars(parser.parse_args(argv))
    try:
        result = run(args.pop('action'), args.pop('kind'), args.pop('ident'), args.pop('root'),
                     codex_home=os.environ.get('CODEX_HOME'), **args)
    except (OSError, ValueError, EOFError, gzip.BadGzipFile, zlib.error, tarfile.TarError, install.Refused) as error:
        reason = str(error) if isinstance(error, install.Refused) else 'invalid input or filesystem error'
        print(f'component swap refused: {reason}', file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0 if result['outcome'] != 'skipped' else 3


if __name__ == '__main__':
    sys.exit(main())
