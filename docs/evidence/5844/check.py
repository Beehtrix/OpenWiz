#!/usr/bin/env python3
"""#5844: the receipt contract, help and catalogue describe exit 1 the same way.

Usage, from the repository root: python3 -I docs/evidence/5844/check.py [ROOT]
Exit 0 when every text states every fact, 1 when one does not, 2 on unreadable input.
"""
import json
import re
import sys

# Each fact is one phrase every exit 1 text must carry, compared after joining
# wrapped lines. The facts are what the shipped command does (tests/cli-agent/receipt.rs
# and contracts/cli.v1.md): a failed read prints nothing in text form and one
# openwiz.cli-error.v1 document with --json; a failed write may leave part of the
# receipt on standard output and no error document follows it.
FACTS = [
    ('the --json form', r'--json'),
    ('the error document a failed read prints with --json', r'openwiz\.cli-error\.v1'),
    ('that a failed write also exits 1', r'could not be written|output failed'),
    ('that part of the receipt may already be out', r'may already be on (stdout|standard output)'),
    ('that no error document follows a failed write', r'no (JSON error|error document) follows'),
]
STALE = [('the old blanket claim that nothing is printed', r'nothing (was )?printed')]


def flat(text):
    return re.sub(r'\s+', ' ', text).strip()


def contract(root):
    text = open(f'{root}/contracts/receipt.v1.md', encoding='utf-8').read()
    parts = text.split('\n## Exit codes\n')
    if len(parts) != 2:
        raise ValueError('contracts/receipt.v1.md: expected exactly one "## Exit codes" section')
    section = parts[1].split('\n## ', 1)[0]
    if len(re.findall(r'^\| 1 \|', section, flags=re.M)) != 1:
        raise ValueError('contracts/receipt.v1.md: expected exactly one row for code 1')
    return flat(section)


def help_text(root):
    text = open(f'{root}/crates/cli/src/receipt.rs', encoding='utf-8').read()
    found = re.findall(r'pub const EXIT_CODES: &str = "(.*?)";', text, flags=re.S)
    if len(found) != 1:
        raise ValueError('crates/cli/src/receipt.rs: expected exactly one EXIT_CODES text')
    lines, keep, ones = [], False, 0
    for line in found[0].splitlines():
        if re.match(r' {2}\d+ +receipt:', line):
            keep = line.startswith('  1 ')
            ones += keep
        if keep:
            lines.append(line)
    if ones < 1:
        raise ValueError('crates/cli/src/receipt.rs: no exit 1 line in EXIT_CODES')
    return flat(' '.join(lines))


def catalogue(root):
    with open(f'{root}/crates/cli/src/agent-catalogue.json', encoding='utf-8') as file:
        commands = json.load(file)['commands']
    entries = [c for c in commands if c['name'] == 'receipt']
    if len(entries) != 1:
        raise ValueError('agent-catalogue.json: expected exactly one receipt entry')
    exits = [e['meaning'] for e in entries[0]['exits'] if e['code'] == 1]
    if len(exits) != 1:
        raise ValueError('agent-catalogue.json: expected exactly one exit 1 meaning for receipt')
    return flat(exits[0])


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else '.'
    try:
        texts = [('contract', contract(root)), ('help', help_text(root)), ('catalogue', catalogue(root))]
    except (OSError, ValueError, KeyError, TypeError) as why:
        print(f'check: unreadable: {why}')
        return 2
    missing = 0
    for name, text in texts:
        for label, pattern in FACTS:
            if not re.search(pattern, text):
                print(f'FAIL {name}: exit 1 text leaves out {label}')
                missing += 1
        for label, pattern in STALE:
            if re.search(pattern, text):
                print(f'FAIL {name}: exit 1 text still has {label}')
                missing += 1
    if missing:
        print(f'check: {missing} failed of {len(texts) * (len(FACTS) + len(STALE))}')
        return 1
    print(f'check: ok, {len(texts)} texts state {len(FACTS)} facts each')
    return 0


if __name__ == '__main__':
    sys.exit(main())
