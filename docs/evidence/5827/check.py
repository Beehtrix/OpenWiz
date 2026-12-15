#!/usr/bin/env python3
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[3]
PAGE = ROOT / 'docs' / 'run-card.md'

REQUIRED_PHRASES = (
    '# Run card',
    'Orchestrated by OpenWiz',
    'openwiz:run-card v1',
    '| Run card | off |',
    '| Run card | on |',
    '## Presence',
    'docs/agents/fleet.md',
    'not a model',
    'Built',
    'Reviewed',
    'Merged',
    'driver',
    'public repository',
    'Record authors',
    'settings.py check',
    'unknown',
    '--no-merge',
)

FORBIDDEN_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]')


def strip_fenced_blocks(text):
    out = []
    fence = None
    for line in text.splitlines():
        m = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if fence is None and m:
            fence = m.group(1)
            continue
        if fence is not None:
            if line.lstrip().startswith(fence):
                fence = None
            continue
        out.append(line)
    return '\n'.join(out)


def check_text(text):
    errors = []
    if not text.startswith('# Run card\n'):
        errors.append('page must start with "# Run card"')
    if FORBIDDEN_CONTROL.search(text):
        errors.append('page contains hidden zero-width or control characters')
    outside = strip_fenced_blocks(text)
    plain_outside = re.sub(r'`[^`\n]+`', '', outside)
    if '<!--' in plain_outside or '-->' in plain_outside:
        errors.append('page contains an HTML comment outside a fenced example')
    for phrase in REQUIRED_PHRASES:
        if phrase not in text:
            errors.append(f'missing required phrase: {phrase}')
    if re.search(r'^ {0,3}```(?:sh|bash|zsh)\b', text, re.M):
        errors.append('unexpected shell fence in reference doc')
    for match in re.finditer(r'\]\(([^)]+)\)', outside):
        href = match.group(1).strip()
        if href.startswith(('http://', 'https://', '#')):
            continue
        rel = href.split('#', 1)[0].split('?', 1)[0]
        target = (PAGE.parent / rel).resolve()
        try:
            target.relative_to(ROOT)
        except ValueError:
            errors.append(f'relative link leaves repository: {href}')
            continue
        if not target.exists():
            errors.append(f'broken relative link: {href}')
    return errors


def self_test():
    missing = check_text('# Run card\n\nIncomplete draft.\n')
    assert any('openwiz:run-card v1' in item for item in missing), missing
    assert any('| Run card | off |' in item for item in missing), missing
    hidden = check_text('# Run card\n\nText with \u200b zero-width.\n<!-- hidden -->\n')
    assert any('zero-width' in item for item in hidden), hidden
    assert any('HTML comment' in item for item in hidden), hidden
    broken = check_text('# Run card\n\nSee [missing](does-not-exist.md).\n')
    assert any('broken relative link' in item for item in broken), broken


def main():
    self_test()
    if not PAGE.is_file():
        print(f'FAIL: {PAGE.relative_to(ROOT)} does not exist')
        return 1
    errors = check_text(PAGE.read_text(encoding='utf-8'))
    if errors:
        for item in errors:
            print(f'FAIL: {item}')
        return 1
    print(f'OK: {PAGE.relative_to(ROOT)} satisfies all run-card doc checks')
    return 0


if __name__ == '__main__':
    sys.exit(main())
