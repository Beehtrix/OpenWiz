#!/usr/bin/env python3
import copy
import hashlib
import json
from pathlib import Path
import re
import unittest

HERE = Path(__file__).resolve().parent
CONTRACTS = HERE.parents[1]
CONTRACT = CONTRACTS / 'customer-loop.v1.md'
SCHEMA = CONTRACT.with_suffix('.schema.json')
ENGINE = CONTRACTS / 'context-engine.v1.schema.json'
VERSION = 'openwiz.customer-loop.v1'
ENGINE_VERSION = 'openwiz.context-engine.v1'
KEYWORDS = frozenset('''$schema $id $defs $ref title description oneOf anyOf allOf not type const enum minLength
    maxLength pattern minItems maxItems uniqueItems items required properties propertyNames additionalProperties
    minimum maximum'''.split())
TYPES = {'object': dict, 'array': list, 'string': str, 'boolean': bool, 'integer': int, 'null': type(None)}


def strict(text):
    def pairs(items):
        if len({k for k, _ in items}) != len(items):
            raise ValueError('a repeated key')
        return dict(items)
    return json.loads(text, object_pairs_hook=pairs)


def matches(value, rule, schema, schemas):
    if type(rule) is bool:
        return rule
    if set(rule) - KEYWORDS:
        raise AssertionError(f'unsupported validator keywords: {sorted(set(rule) - KEYWORDS)}')
    if '$ref' in rule:
        where, _, pointer = rule['$ref'].partition('#/$defs/')
        target = schemas[where] if where else schema
        if not matches(value, target['$defs'][pointer], target, schemas):
            return False
    if 'type' in rule and type(value) is not TYPES[rule['type']]:
        return False
    if 'const' in rule and (type(value) is not type(rule['const']) or value != rule['const']):
        return False
    if 'enum' in rule and not any(type(value) is type(x) and value == x for x in rule['enum']):
        return False
    if 'oneOf' in rule and sum(matches(value, part, schema, schemas) for part in rule['oneOf']) != 1:
        return False
    if 'anyOf' in rule and not any(matches(value, part, schema, schemas) for part in rule['anyOf']):
        return False
    if 'allOf' in rule and not all(matches(value, part, schema, schemas) for part in rule['allOf']):
        return False
    if 'not' in rule and matches(value, rule['not'], schema, schemas):
        return False
    if isinstance(value, str):
        return (rule.get('minLength', 0) <= len(value) <= rule.get('maxLength', len(value))
                and re.search(rule.get('pattern', ''), value) is not None)
    if type(value) is int:
        return rule.get('minimum', value) <= value <= rule.get('maximum', value)
    if isinstance(value, list):
        return (rule.get('minItems', 0) <= len(value) <= rule.get('maxItems', len(value))
                and (not rule.get('uniqueItems') or len({json.dumps(x, sort_keys=True) for x in value}) == len(value))
                and all(matches(x, rule.get('items', True), schema, schemas) for x in value))
    if isinstance(value, dict):
        props, extra = rule.get('properties', {}), rule.get('additionalProperties', True)
        return (set(rule.get('required', ())) <= value.keys()
                and all(matches(k, rule.get('propertyNames', True), schema, schemas)
                        and matches(v, props.get(k, extra), schema, schemas) for k, v in value.items()))
    return True


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCHEMA.is_file(), f'{SCHEMA.name} is missing')
        self.schema = strict(SCHEMA.read_text(encoding='utf-8'))
        self.engine = strict(ENGINE.read_text(encoding='utf-8'))
        self.schemas = {'context-engine.v1.schema.json': self.engine}
        self.good = strict((HERE / 'valid.json').read_text(encoding='utf-8'))
        self.reused = strict((HERE / 'reused.json').read_text(encoding='utf-8'))
        self.readme = (HERE / 'README.md').read_text(encoding='utf-8')

    def valid(self, record):
        return matches(record, self.schema, self.schema, self.schemas)

    def test_every_valid_record_and_contract_example_is_accepted(self):
        # comment-ok: catches: a documented record or example that the schema refuses, or an undocumented one.
        self.assertEqual(self.schema['$id'], 'https://openwiz.dev/contracts/customer-loop.v1.schema.json')
        for name, record in self.good.items():
            with self.subTest(fixture=name):
                self.assertEqual(record['schema'], VERSION)
                self.assertTrue(self.valid(record))
                self.assertIn(f'`{name}`', self.readme)
                for draft in record['drafts'] if record['kind'] == 'release-closing' else []:
                    self.assertEqual(draft['ledger']['id'], f"{draft['item']}-shipped-{record['version']}")
        examples = [strict(b) for b in re.findall(r'(?ms)^~~~json\n(.*?)^~~~$', CONTRACT.read_text(encoding='utf-8'))]
        self.assertCountEqual(examples, list(self.good.values()) + list(self.reused.values()))

    def test_reused_shapes_validate_against_the_context_engines_own_schema(self):
        # comment-ok: catches: a reused manifest, transcript or ledger state drifting from the context engine's shape.
        for name, record in self.reused.items():
            with self.subTest(reused=name):
                self.assertEqual(record['schema'], ENGINE_VERSION)
                self.assertTrue(matches(record, self.engine, self.engine, self.schemas))
                self.assertFalse(self.valid(record), 'a context-engine record is not a customer-loop record')
        nested = 0
        for name, record in self.good.items():
            for ledger in ledgers(record):
                nested += 1
                with self.subTest(fixture=name, ledger=ledger['id']):
                    self.assertTrue(matches(ledger, self.engine, self.engine, self.schemas))
        self.assertGreater(nested, 0, 'the customer file and waiting-on-you file carry context-engine ledger items')
        self.assertNotIn('customer-loop', ENGINE.read_text(encoding='utf-8'))

    def test_each_broken_record_is_refused_for_its_documented_rule(self):
        # comment-ok: catches: a permissive schema admitting a record that breaks a privacy, send or routing rule.
        cases = strict((HERE / 'broken.json').read_text(encoding='utf-8'))
        names, used = set(), set()
        for case in cases:
            name, base = case['case'], case['valid']
            with self.subTest(fixture=name):
                self.assertNotIn(name, names)
                names.add(name)
                used.add(base)
                self.assertRegex(self.readme, rf'(?m)^\| {re.escape(name)} \| `{re.escape(base)}` \| \S')
                record = copy.deepcopy(self.good[base])
                parent = record
                for key in case['at'][:-1]:
                    parent = parent[key]
                if 'join' in case:
                    parent[case['at'][-1]] = ''.join(case['join'])
                elif 'value' in case:
                    parent[case['at'][-1]] = case['value']
                else:
                    del parent[case['at'][-1]]
                self.assertFalse(self.valid(record))
        self.assertEqual(set(re.findall(r'(?m)^\| ([a-z][\w-]+) \| `', self.readme)), names)
        self.assertEqual(used, set(self.good), 'every valid record anchors at least one rule')

    def test_the_filer_can_check_the_hand_off_covers_every_verified_person(self):
        # comment-ok: catches: a partial hand-off hiding another verified person's details from the public check.
        data = (HERE / 'people-file.json').read_bytes()
        bug = self.good['bug-item']
        self.assertEqual(strict(data.decode('utf-8')), self.good['people'])
        self.assertEqual(handoff_problems(bug, data), [])
        partial = dict(bug, verified_literals=bug['verified_literals'][:1])
        self.assertTrue(self.valid(partial))
        self.assertEqual(handoff_problems(partial, data), ['incomplete hand-off'])
        self.assertEqual(handoff_problems(bug, data.replace(b'Synthetic Bo', b'Synthetic Bea')), ['stale people file'])
        draft = dict(bug['draft'], title='Synthetic Bo cannot export from the settings page')
        self.assertEqual(person_literal_hits(bug['draft'], bug), [])
        self.assertEqual(person_literal_hits(draft, bug), ['person-bo'])
        self.assertNotEqual(bug['person'], 'person-bo')

    def test_a_release_retry_finishes_the_private_follow_up_once(self):
        # comment-ok: catches: a retried release run writing a second it-shipped draft or leaving the item pending.
        cases = strict((HERE / 'retry.json').read_text(encoding='utf-8'))
        self.assertEqual(len(cases), 2)
        for case in cases:
            with self.subTest(retry=case['case']):
                self.assertEqual(follow_up_problems(case, self.valid), [])
                twice = copy.deepcopy(case)
                twice['after']['waiting_on_you']['entries'] *= 2
                self.assertEqual(follow_up_problems(twice, self.valid),
                                 ['after waiting_on_you is invalid', 'not exactly one it-shipped draft per item, under its fixed id'])
                renamed = copy.deepcopy(case)
                renamed['after']['waiting_on_you']['entries'][0]['ledger']['id'] = 'item-shipped-1'
                self.assertIn('not exactly one it-shipped draft per item, under its fixed id',
                              follow_up_problems(renamed, self.valid))
                pending = copy.deepcopy(case)
                pending['after']['customer_file'] = case['before']['customer_file']
                self.assertIn('item-bug-1 is not Done with the release', follow_up_problems(pending, self.valid))

    def test_no_fixture_or_example_holds_a_real_identifier(self):
        # comment-ok: catches: a real-looking email, number, link, handle or token landing in a public fixture.
        texts = [CONTRACT.read_text(encoding='utf-8'), self.readme]
        for path in sorted(HERE.glob('*.json')):
            texts += list(strings(strict(path.read_text(encoding='utf-8'))))
        self.assertEqual([x for text in texts for x in real_looking(text)], [])
        planted = ['@'.join(('ada', 'mail.test')), '+1 999 000 1234', 'https://github.com/realperson/app/issues/1', 'rk_' + 'live_x']
        self.assertEqual([len(real_looking(x)) for x in planted], [1, 1, 1, 1])


def git_blob(data):
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def literals_of(people):
    return [{'person': p['id'], 'literals': list(dict.fromkeys([p['name']] + [i['handle'] for i in p['identities']]))}
            for p in people['verified']]


def handoff_problems(bug, file_bytes):
    if git_blob(file_bytes) != bug['people_file']['blob']:
        return ['stale people file']
    people = strict(file_bytes.decode('utf-8'))
    if len(people['verified']) != bug['people_file']['verified'] or literals_of(people) != bug['verified_literals']:
        return ['incomplete hand-off']
    return []


def person_literal_hits(draft, bug):
    text = (draft['title'] + '\n' + draft['body']).casefold()
    return sorted({e['person'] for e in bug['verified_literals'] for lit in e['literals'] if lit.casefold() in text})


def follow_up_problems(case, valid):
    problems = [f'{side} {name} is invalid' for side in ('before', 'after')
                for name, record in case[side].items() if not valid(record)]
    suffix = f"-shipped-{case['version']}"
    linked = [i for i in case['after']['customer_file']['items'] if {'rel': 'issue', 'link': case['issue']} in i['links']]
    for i in linked:
        if i['ledger']['state'] != {'kind': 'Done', 'proof': {'link': case['release']}} \
                or {'rel': 'release', 'link': case['release']} not in i['links']:
            problems.append(f"{i['ledger']['id']} is not Done with the release")
    def drafts(side):
        return [e['ledger'] for e in case[side]['waiting_on_you']['entries']
                if e['about'] == 'draft' and e['ledger']['id'].endswith(suffix)]
    if sorted(x['id'] for x in drafts('after')) != sorted(i['ledger']['id'] + suffix for i in linked):
        problems.append('not exactly one it-shipped draft per item, under its fixed id')
    if any(x not in drafts('after') for x in drafts('before')):
        problems.append('a draft an earlier run wrote was rewritten or lost')
    return problems


def real_looking(text):
    text = re.sub(r'\b(?:[0-9a-f]{40}|[0-9a-f]{64})\b', '', text)
    found = [e for e in re.findall(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+', text) if not re.search(r'@example\.(com|invalid)$', e)]
    found += [n for n in re.findall(r'\+?\d[\d .-]{6,}\d', text)
              if not re.fullmatch(r'[\d.]+|\d{4}-\d\d-\d\d.*', n) and not re.search(r'555[ .-]?01\d\d$', n)]
    found += [u for u in re.findall(r'https?://[^\s"`)<>]+', text) if not re.match(
        r'https://(github\.com/(synthetic-[\w-]+|openwizdev)/|[\w.-]+\.example\.invalid/|openwiz\.dev/contracts/)', u)]
    return found + re.findall(r'\b(?:gh[pousr]_|github_pat_|xox[baprs]-|[rs]k_(?:live|test)_)', text)


def ledgers(value):
    if isinstance(value, dict):
        if value.get('kind') == 'ledger-item':
            yield value
        for v in value.values():
            yield from ledgers(v)
    elif isinstance(value, list):
        for v in value:
            yield from ledgers(v)


if __name__ == '__main__':
    unittest.main(verbosity=2)
