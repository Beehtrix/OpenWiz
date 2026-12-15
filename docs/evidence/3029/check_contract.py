import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path.cwd()
BASE = sys.argv[1] if len(sys.argv) > 1 else 'origin/main'
NEXT = 'this host is full: start on the next host, or wait for a free place'
EXAMPLE = {'error': 'local is full: 2 of 2 agents are running', 'next': NEXT}
problems = []
if BASE.startswith('-'):
    sys.exit('check_contract.py: the base ref may not start with -')


def need(ok, why):
    if not ok:
        problems.append(why)


def text_between_heading_and_next(text, start, end):
    m = re.search(r'(?ms)^%s\n(.*?)(?=^%s)' % (re.escape(start), end), text)
    return m.group(1) if m else ''

driver = (ROOT / 'kernel/driver.v1.md').read_text()
records = (ROOT / 'kernel/records.v1.md').read_text()


def check_driver_full_section_follows_effort():
    heads = re.findall(r'(?m)^#{2,3} .*$', driver)
    need('### Full' in heads, 'driver v1 has no `### Full` section')
    if '### Full' in heads:
        i = heads.index('### Full')
        need(heads[i - 1] == '### Effort', 'the Full section does not come right after Effort')
    full = text_between_heading_and_next(driver, '### Full', r'#{2,3} ')
    flat = ' '.join(full.split())
    need('`next` is exactly `%s`' % NEXT in flat, 'the Full section does not give the exact `next` text')
    need('`%s`' % EXAMPLE['error'] in flat, 'the Full section does not give the error example')
    need('exit 1' in flat and 'D3' in flat and 'starts nothing' in flat, 'a full start is not a D3 exit 1 that starts nothing')
    need(re.search(r'Only `start` answers full', flat), 'the Full section does not make full start-only')
    need(re.search(r'`wake` and `stop` are never refused as full', flat), 'wake and stop may still answer full')
    need('no `can` entry' in flat and 'no schema change' in flat, 'the Full section does not rule out a can entry and a schema change')
    need('ordinary refusal' in flat, 'an older caller is not told to read full as an ordinary refusal')
    need(re.search(r'never (sent|carried) in (an|any) input', flat) and 'D1' in flat, 'the cap may arrive in an input')
    need('`Cap:`' in flat and '`Effort:`' in flat and '`Cap: none`' in flat, 'the README Cap line is not defined')


def check_version_can_list_gains_no_entry():
    version_row = next((l for l in driver.splitlines() if l.startswith('| `version` |')), '')
    need('full' not in version_row.lower() and 'cap' not in version_row.lower(), "version's can list names full or cap")


def check_example_refusal_fits_unchanged_error_schema():
    schema = json.loads((ROOT / 'kernel/driver-kit/schema.json').read_text())['error']
    try:
        import jsonschema
        jsonschema.validate(EXAMPLE, schema)
    except ImportError:
        props = schema['properties']
        need(set(EXAMPLE) == set(schema['required']) == set(props), 'the example refusal has other fields than the schema')
        for k, v in EXAMPLE.items():
            need(props[k]['minLength'] <= len(v) <= props[k]['maxLength'] and re.fullmatch(props[k]['pattern'], v),
                 'the example %s breaks the error schema' % k)
    except jsonschema.ValidationError as e:
        need(False, 'the example refusal breaks the error schema: %s' % e.message)


def check_no_schema_json_changed():
    changed = subprocess.run(['git', 'diff', '--name-only', BASE, '--', '*schema.json'], capture_output=True, text=True)
    need(changed.returncode == 0, 'cannot diff against %s' % BASE)
    need(changed.stdout.strip() == '', 'a schema.json changed: %s' % changed.stdout.split())


def check_records_section_six_ordered_host_list():
    six = ' '.join(text_between_heading_and_next(records, '## 6. The host setting', r'## ').split())
    need('`Host: local, boat`' in six, 'section 6 has no `Host: local, boat` example')
    need('1 to 8' in six and 'comma' in six and 'preference order' in six, 'section 6 does not define a 1 to 8 comma list in order')
    need('no name may appear twice' in six, 'section 6 allows a repeated name')
    need(re.search(r'tries the hosts in order', six), 'section 6 has no try-in-order rule')
    need(re.search(r'full answer moves on to the next host', six), 'a full answer does not move on')
    need(re.search(r'other refusal ends the start', six), 'another refusal does not end the start')
    need(re.search(r'every host answers full, the start waits', six), 'an all-full start does not wait')
    need(re.search(r'\*\*H3\.\*\*[^*]*malformed list[^*]*starts nothing', six), 'H3 does not refuse a malformed list')
    need(re.search(r'caps never appear in the file', six), 'section 6 lets a cap into the file')
    for rule in ('H1', 'H2', 'H4'):
        old = subprocess.run(['git', 'show', '%s:kernel/records.v1.md' % BASE], capture_output=True, text=True).stdout
        line = next((l for l in old.splitlines() if l.startswith('- **%s.**' % rule)), None)
        need(line is not None and line in records.splitlines(), '%s changed' % rule)


check_driver_full_section_follows_effort()
check_version_can_list_gains_no_entry()
check_example_refusal_fits_unchanged_error_schema()
check_no_schema_json_changed()
check_records_section_six_ordered_host_list()
for p in problems:
    print('missing: %s' % p)
print('contract: %s' % ('ok' if not problems else '%d missing' % len(problems)))
sys.exit(1 if problems else 0)
