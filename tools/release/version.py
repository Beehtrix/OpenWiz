#!/usr/bin/env python3
"""The workspace version is the release version.

`version.py check VERSION [--root DIR]` passes, exit 0, only when the root
`Cargo.toml`'s `[workspace.package]` version and every workspace crate in
`Cargo.lock` (a package with no `source`) equal VERSION, a `0.minor.patch`
release version. Anything else refuses with exit 1 and one reason per line on
stderr; a usage error exits 2. It reads and never writes. The Packages run
and `release candidate` use it, so neither rewrites nor trusts a mismatch.
"""
import argparse
from pathlib import Path
import re
import sys
import tomllib

RELEASE = re.compile(r'0\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
ROOT = Path(__file__).resolve().parents[2]


def problems(toml_bytes, lock_bytes, version):
    """Every reason VERSION is not the workspace version; empty when it is."""
    if not isinstance(version, str) or RELEASE.fullmatch(version) is None:
        return ['invalid_version: the release version must be 0.minor.patch']
    reasons = []
    try:
        found = tomllib.loads(toml_bytes.decode('utf-8'))['workspace']['package']['version']
    except (AttributeError, UnicodeDecodeError, tomllib.TOMLDecodeError, KeyError, TypeError):
        found = None
    if not isinstance(found, str):
        reasons.append('cargo_toml_unreadable: no [workspace.package] version in Cargo.toml')
    elif found != version:
        reasons.append(f'cargo_toml_mismatch: Cargo.toml has {found}, not {version}')
    try:
        packages = tomllib.loads(lock_bytes.decode('utf-8'))['package']
    except (AttributeError, UnicodeDecodeError, tomllib.TOMLDecodeError, KeyError, TypeError):
        packages = None
    if not isinstance(packages, list) or not all(isinstance(p, dict) for p in packages):
        return reasons + ['cargo_lock_unreadable: no [[package]] list in Cargo.lock']
    workspace = [p for p in packages if 'source' not in p]
    if not workspace:
        reasons.append('cargo_lock_unreadable: no workspace crate in Cargo.lock')
    for package in workspace:
        if package.get('version') != version:
            reasons.append(f"cargo_lock_mismatch: {package.get('name')} has {package.get('version')}, not {version}")
    return reasons


def read(path):
    try:
        return path.read_bytes()
    except OSError:
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(prog='version.py', description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('check', help='refuse unless VERSION is the workspace version')
    check.add_argument('version', help='the release version, 0.minor.patch')
    check.add_argument('--root', type=Path, default=ROOT, help='the workspace root (default: this checkout)')
    args = parser.parse_args(argv)
    reasons = problems(read(args.root / 'Cargo.toml'), read(args.root / 'Cargo.lock'), args.version)
    for reason in reasons:
        print(f'version: refused: {reason}', file=sys.stderr)
    if reasons:
        return 1
    print(f'version: ok {args.version}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
