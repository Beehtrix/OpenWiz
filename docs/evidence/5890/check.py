#!/usr/bin/env python3
import re
import sys

RELEASE = 'https://github.com/openwizdev/OpenWiz/releases/tag/v0.1.2'
GUIDE = 'https://github.com/openwizdev/OpenWiz/blob/v0.1.2/docs/install.md#'
HEADINGS = ['### OpenWiz 0.1.2', '### OpenWiz 0.1.1', '### OpenWiz 0.1.0']
END = '## How it works'


def read(path):
    with open(path, encoding='utf-8') as file:
        text = file.read()
    if not text.strip():
        raise ValueError(f'{path}: empty')
    return text


def slug(heading):
    return re.sub(r'[^a-z0-9 -]', '', heading.strip().lower()).replace(' ', '-')


def parts(text):
    lines = text.splitlines()
    status = [i for i, line in enumerate(lines) if line.startswith('**Status:**')]
    first = [i for i, line in enumerate(lines) if line.startswith('### OpenWiz ')]
    end = [i for i, line in enumerate(lines) if line == END]
    if len(status) != 1 or not first or len(end) != 1 or not status[0] < first[0] < end[0]:
        raise ValueError('README: expected one Status line, then release sections, then one "How it works"')
    sections = {}
    for line in lines[first[0]:end[0]]:
        if line.startswith('### '):
            name = line
            if name in sections:
                raise ValueError(f'README: two sections named {name!r}')
            sections[name] = ''
        else:
            sections[name] += line + '\n'
    rest = lines[:status[0]] + lines[status[0] + 1:first[0]] + lines[end[0]:]
    return lines[status[0]], sections, rest


def sentences(text):
    return [s for p in re.split(r'\n\s*\n', text) for s in re.split(r'(?<=[.!?])\s+', ' '.join(p.split())) if s]


def failures(readme, guide, base):
    status, sections, rest = parts(readme)
    out = []

    def need(where, text, wanted):
        if wanted not in text:
            out.append(f'{where}: does not say {wanted!r}')

    need('Status', status, 'OpenWiz 0.1.2 is the current release, published 2026-12-13')
    need('Status', status, f']({RELEASE})')
    need('Status', status, 'The previous release is OpenWiz 0.1.1')
    need('Status', status, 'the install skill shipped with 0.1.2 still turns ARM Linux away')

    current = [s for s in sentences(readme) if 'current release' in s]
    if len(current) != 2:
        out.append(f'README: {len(current)} sentences say "current release", expected exactly 2')
    for sentence in current:
        if '0.1.2' not in sentence or '0.1.1' in sentence or '0.1.0' in sentence:
            out.append(f'README: a sentence calls another release current: {sentence[:70]!r}')

    if list(sections) != HEADINGS:
        out.append(f'Release sections: found {list(sections)}, expected {HEADINGS} in that order')
    new, previous, earlier = (sections.get(name, '') for name in HEADINGS)
    need('0.1.2 section', new, 'OpenWiz 0.1.2 is the current release')
    need('0.1.2 section', new, f']({RELEASE})')
    need('0.1.2 section', new, 'published 2026-12-13')
    need('0.1.2 section', new, 'tested on synthetic fixtures only')
    need('0.1.1 section', previous, 'is the previous release')
    need('0.1.1 section', previous, '[install guide](docs/install.md)')
    need('0.1.0 section', earlier, 'is an earlier release')
    need('0.1.0 section', earlier, '(docs/install.md#openwiz-010)')

    if '/blob/v0.1.1/docs/install.md' in readme:
        out.append('README: still links the v0.1.1 install guide')
    anchors = re.findall(re.escape(GUIDE) + r'([^)\s]*)\)', status)
    slugs = [slug(h) for h in re.findall(r'^#+ (.*)$', guide, re.M)]
    if len(anchors) != 1:
        out.append(f'Status: {len(anchors)} links into the v0.1.2 install guide, expected exactly 1')
    for anchor in anchors:
        if slugs.count(anchor) != 1:
            out.append(f'Status: #{anchor} is the anchor of {slugs.count(anchor)} headings in the v0.1.2 guide')

    if rest != parts(base)[2]:
        out.append('README: a line outside the Status line and the release sections differs from the base')
    return out


def main():
    if len(sys.argv) != 4:
        print('usage: check.py <README.md> <the v0.1.2 docs/install.md> <the base README.md>')
        return 2
    try:
        found = failures(*(read(path) for path in sys.argv[1:]))
    except (OSError, ValueError) as why:
        print(f'check: unreadable: {why}')
        return 2
    for failure in found:
        print(f'FAIL {failure}')
    print(f'check: {len(found)} failed' if found else 'check: ok, README names 0.1.2 as the current release')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
