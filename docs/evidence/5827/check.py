#!/usr/bin/env python3
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[3]
PAGE = ROOT / 'docs' / 'run-card.md'
REQUIRED_PHRASES = (
    '# Run card', 'Orchestrated by OpenWiz', 'openwiz:run-card v1',
    '| Run card | off |', '| Run card | on |', '## Presence',
    'docs/agents/fleet.md', 'not a model', 'Built', 'Reviewed', 'Merged',
    'driver', 'public repository', 'Record authors', 'settings.py check',
    'unknown', '--no-merge',
)
FORBIDDEN_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]')
FLEET_LINK = re.compile(r'(?:^|/)fleet\.md(?:$|[#?])', re.I)


def split_sections(text):
    sections, current, fence = {'': ([], [])}, '', None
    for line in text.splitlines():
        m = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if fence is None and m:
            fence = m.group(1)
        elif fence is not None:
            if line.lstrip().startswith(fence):
                fence = None
            else:
                sections[current][1].append(line)
        elif line.startswith('## '):
            current = line[3:].strip()
            sections.setdefault(current, ([], []))
        else:
            sections[current][0].append(line)
    return {k: ('\n'.join(v[0]), '\n'.join(v[1])) for k, v in sections.items()}


def check_text(text):
    errors, sections = [], split_sections(text)
    if not text.startswith('# Run card\n'):
        errors.append('page must start with "# Run card"')
    if FORBIDDEN_CONTROL.search(text):
        errors.append('page contains hidden zero-width or control characters')
    outside = re.sub(r'`[^`\n]+`', '', '\n'.join(p for p, _ in sections.values()))
    if '<!--' in outside or '-->' in outside:
        errors.append('page contains an HTML comment outside a fenced example')
    errors += [f'missing required phrase: {p}' for p in REQUIRED_PHRASES if p not in text]
    if re.search(r'^ {0,3}```(?:sh|bash|zsh)\b', text, re.M):
        errors.append('unexpected shell fence in reference doc')
    for heading, (prose, _) in sections.items():
        for href in (m.group(1).strip() for m in re.finditer(r'\]\(([^)]+)\)', prose)):
            if FLEET_LINK.search(href):
                errors.append(f'section "{heading}" links to OpenWiz fleet.md: {href}')
            elif not href.startswith(('http://', 'https://', '#')):
                target = (PAGE.parent / href.split('#', 1)[0].split('?', 1)[0]).resolve()
                if ROOT not in target.parents and target != ROOT:
                    errors.append(f'relative link leaves repository: {href}')
                elif not target.exists():
                    errors.append(f'broken relative link: {href}')
    turn_prose, turn_fenced = sections.get('Turn it off', ('', ''))
    if "your repository's default branch" not in turn_prose or '`docs/agents/fleet.md`' not in turn_prose:
        errors.append('Turn it off must tell owners to edit `docs/agents/fleet.md` on their own repository default branch')
    if 'set `| Run card | off |`' not in turn_prose or '| Run card | off |' not in turn_fenced:
        errors.append('Turn it off must instruct `| Run card | off |` in both prose and example')
    return errors


def self_test():
    assert any('openwiz:run-card v1' in e for e in check_text('# Run card\n\nDraft.\n'))
    assert any('zero-width' in e for e in check_text('# Run card\n\n\u200b\n'))
    assert any('HTML comment' in e for e in check_text('# Run card\n\n<!-- x -->\n'))
    assert any('broken relative link' in e for e in check_text('# Run card\n\n[x](missing.md)\n'))
    assert any('Who writes it' in e and 'fleet.md' in e for e in check_text('# Run card\n\n## Who writes it\n\nSee [docs/agents/fleet.md](agents/fleet.md).\n'))
    r1_off = check_text('# Run card\n\n## Turn it off\n\nEdit [docs/agents/fleet.md](agents/fleet.md).\n')
    assert any('Turn it off' in e and 'fleet.md' in e for e in r1_off) and any('own repository default branch' in e for e in r1_off)
    assert any('in both prose and example' in e for e in check_text('# Run card\n\n## Turn it off\n\nEdit `docs/agents/fleet.md` on your repository\'s default branch and set `| Run card | on |`.\n\n```markdown\n| Run card | off |\n```\n'))


def main():
    self_test()
    if not PAGE.is_file():
        print(f'FAIL: {PAGE.relative_to(ROOT)} does not exist')
        return 1
    errors = check_text(PAGE.read_text(encoding='utf-8'))
    if errors:
        print('\n'.join(f'FAIL: {item}' for item in errors))
        return 1
    print(f'OK: {PAGE.relative_to(ROOT)} satisfies all run-card doc checks')
    return 0


if __name__ == '__main__':
    sys.exit(main())
