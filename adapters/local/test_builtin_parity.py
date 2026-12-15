#!/usr/bin/env python3
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DRIVER = HERE / 'driver'
README = HERE / 'README.md'
HELP_DIR = HERE / 'fixtures' / 'help'
BOAT_FIXTURES = ROOT / 'adapters' / 'boat' / 'fixtures'
BOAT_SYNTHETIC_HELP = BOAT_FIXTURES / 'prompt-help.txt'
BOAT_105_HELP = BOAT_FIXTURES / 'prompt-help-1.0.105.txt'
BOAT_TRUNCATED_HELP = BOAT_FIXTURES / 'prompt-help-truncated.txt'
BOAT_VERSION = '1.0.105'
CANT_SET_EFFORT = (
    "this host can't set effort: remove the effort for this harness in your Models table or Roster "
    "to run it at the host's default"
)
TOKEN = 'gh' + 'p_' + 'Synthetic0Parity0Value' * 2 + '0'
CPU_ENV = ('OMP_NUM_THREADS', 'PYTHON_CPU_COUNT', 'CARGO_BUILD_JOBS', 'BASH_ENV', 'CLAUDE_ENV_FILE')


def documented_local_levels(harness):
    if harness == 'claude':
        text = (HELP_DIR / 'claude.txt').read_text(encoding='utf-8')
        found = re.search(r'--effort <level> .*\n +\((.*?)\)', text)
    elif harness == 'codex':
        text = (HELP_DIR / 'codex-exec.txt').read_text(encoding='utf-8')
        found = re.search(r'such as (.*?)\. ', text)
    else:
        raise ValueError(f'unexpected built-in harness: {harness}')
    if not found:
        raise ValueError(f'could not parse documented levels for {harness}')
    return re.split(r',\s*(?:or\s+)?', found.group(1))


def parse_boat_help(text):
    lines = text.splitlines()
    models_idx = next((i for i, line in enumerate(lines) if line.startswith('Models (')), None)
    levels_idx = next((i for i, line in enumerate(lines) if line.startswith('Reasoning / thinking levels')), None)
    if models_idx is None or levels_idx is None:
        raise ValueError('incomplete boat prompt help: missing Models or Reasoning / thinking levels section')

    models = {}
    current = None
    for line in lines[models_idx + 1:]:
        if not line.strip():
            break
        head = re.match(r'^  ([a-z0-9-]+)\s+(.*)$', line)
        if head:
            current = head.group(1)
            if current in models:
                raise ValueError(f'duplicate provider in Models: {current}')
            models[current] = []
            rest = head.group(2)
        elif current and line.startswith('   '):
            rest = line.strip()
        else:
            raise ValueError(f'unexpected line in Models section: {line}')
        for item in rest.split(','):
            cleaned = item.replace('(default)', '').strip()
            if cleaned:
                models[current].append(cleaned)

    levels = {}
    provider = None
    for line in lines[levels_idx + 1:]:
        if not line.strip():
            break
        if not line.startswith('  '):
            raise ValueError(f'unexpected line in Reasoning / thinking levels section: {line}')
        indent = len(line) - len(line.lstrip())
        if indent == 2:
            provider = line.strip()
            if provider in levels:
                raise ValueError(f'duplicate provider in levels: {provider}')
            levels[provider] = []
        elif provider is None:
            raise ValueError('levels row before provider heading')
        elif ' : ' in line:
            said, _, raw_models = line.partition(' : ')
            group_levels = [] if said.strip() == 'no thinking levels' else [
                part.replace('(default)', '').strip() for part in said.split(',') if part.strip()
            ]
            group_models = [m.strip() for m in raw_models.split(',') if m.strip()]
            if not group_models:
                raise ValueError(f'empty model list in levels row: {line}')
            levels[provider].append((group_models, group_levels))
        elif levels[provider]:
            levels[provider][-1][0].extend(m.strip() for m in line.split(',') if m.strip())
        else:
            raise ValueError(f'continuation before levels row: {line}')

    if not models or not levels or any(not groups for groups in levels.values()):
        raise ValueError('incomplete boat prompt help')
    if any(m.endswith(',') or '...' in m for groups in levels.values() for ms, _ in groups for m in ms):
        raise ValueError('truncated model list in boat prompt help')
    return models, levels


def section_lines(text, heading):
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == heading), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith('## ')), len(lines))
    return lines[start:end]


class BuiltinParityTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.bin = self.folder / 'bin'
        self.bin.mkdir()
        for name, fake in (('claude', 'fake-harness'), ('codex', 'fake-harness'), ('gh', 'gh')):
            (self.bin / name).symlink_to(HERE / 'fixtures' / fake)
        repos = self.folder / 'repos'
        fleet_dir = repos / 'example' / 'quick' / 'docs' / 'agents'
        fleet_dir.mkdir(parents=True)
        (fleet_dir / 'fleet.md').write_text(
            '# Fleet\n\n| Setting | Value |\n| --- | --- |\n| Harness permission mode | `quick` |\n',
            encoding='utf-8',
        )
        self.tracker = self.folder / 'tracker.json'
        self.tracker.write_text(json.dumps({'record_authors': ['Example-Bot[bot]'], 'comments': []}), encoding='utf-8')
        self.state = self.folder / 'state'
        self.state.mkdir(mode=0o700)
        approvals = self.state / 'approvals.json'
        fd = os.open(approvals, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump({'example/quick': {'claude': 'quick', 'codex': 'quick'}}, f)
        self.argv_log = self.folder / 'argv.jsonl'
        self.turns_log = self.folder / 'turns'
        self.env = {k: v for k, v in os.environ.items() if k not in CPU_ENV}
        self.env.pop('CLAUDE_CODE_EFFORT_LEVEL', None)
        self.env.update(
            KIT_TRACKER=str(self.tracker),
            LOCAL_TEST=secrets.token_hex(8),
            GH_TOKEN=TOKEN,
            FAKE_TURNS=str(self.turns_log),
            FAKE_ARGS=str(self.argv_log),
            FAKE_REPOS=str(repos),
            OPENWIZ_LOCAL_SETTLE='2',
            OPENWIZ_LOCAL_STATE=str(self.state),
            PATH=str(self.bin) + os.pathsep + os.environ.get('PATH', ''),
        )

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def run_driver(self, command, payload):
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        proc = subprocess.run(
            [str(DRIVER), command],
            input=raw,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return proc.returncode, json.loads(proc.stdout)

    def argv_records(self):
        if not self.argv_log.exists():
            return []
        return [json.loads(line) for line in self.argv_log.read_text(encoding='utf-8').splitlines() if line.strip()]

    def assert_cli_received(self, record, harness, model, effort, woken=False):
        self.assertEqual(record['cli'], harness)
        self.assertEqual(record['woken'], woken)
        argv = record['argv']
        self.assertIn('--model', argv)
        self.assertEqual(argv[argv.index('--model') + 1], model)
        self.assertEqual(record['effort'], effort)
        if harness == 'claude':
            if effort is None:
                self.assertNotIn('--effort', argv)
                self.assertIsNone(record['CLAUDE_CODE_EFFORT_LEVEL'])
            else:
                self.assertEqual(argv[-2:], ['--effort', effort])
                self.assertEqual(record['CLAUDE_CODE_EFFORT_LEVEL'], effort)
        else:
            if effort is None:
                self.assertNotIn('-c', argv)
            else:
                self.assertEqual(argv[1:3], ['-c', f'model_reasoning_effort={effort}'])

    def check_case(self, harness, model, effort, local_levels):
        req = {
            'repository': 'example/quick',
            'ticket': 3551,
            'skill': 'build-ticket',
            'harness': harness,
            'model': model,
        }
        if effort is not None:
            req['effort'] = effort
        before_args = len(self.argv_records())
        before_files = set(os.listdir(self.state))
        code, out = self.run_driver('start', req)
        if effort is None or effort in local_levels:
            self.assertEqual(code, 0, f'{harness} {model} {effort}: {out}')
            self.assertIn('run', out)
            records = self.argv_records()
            self.assertEqual(len(records), before_args + 1)
            self.assert_cli_received(records[-1], harness, model, effort, woken=False)
            return out['run']
        self.assertEqual(code, 1, f'expected refusal for {harness} {model} {effort}: {out}')
        self.assertEqual(out['error'], f"harness {harness} can't set effort {effort}; nothing was started")
        self.assertEqual(out['next'], CANT_SET_EFFORT)
        self.assertEqual(len(self.argv_records()), before_args)
        self.assertEqual(set(os.listdir(self.state)), before_files)
        return None

    def test_synthetic_prompt_help_models_and_levels_match_or_refuse(self):
        # comment-ok: catches: any model or effort in adapters/boat/fixtures/prompt-help.txt failing to reach claude/codex verbatim or failing to refuse cleanly.
        models, levels = parse_boat_help(BOAT_SYNTHETIC_HELP.read_text(encoding='utf-8'))
        for harness in ('claude', 'codex'):
            local_levels = set(documented_local_levels(harness))
            seen_models = set()
            for group_models, group_levels in levels[harness]:
                for model in group_models:
                    seen_models.add(model)
                    for effort in group_levels or [None]:
                        with self.subTest(fixture='prompt-help.txt', harness=harness, model=model, effort=effort):
                            self.check_case(harness, model, effort, local_levels)
            self.assertTrue(set(models[harness]) <= seen_models)

    def test_boat_1_0_105_every_model_and_level_reaches_cli_or_refuses_with_reason(self):
        # comment-ok: catches: any real boat 1.0.105 model or level for claude/codex being mangled, silently dropped, or missing its fixed refusal.
        models, levels = parse_boat_help(BOAT_105_HELP.read_text(encoding='utf-8'))
        for harness in ('claude', 'codex'):
            local_levels = set(documented_local_levels(harness))
            self.assertEqual(set(models[harness]), {m for ms, _ in levels[harness] for m in ms})
            tested_levels = set()
            for group_models, group_levels in levels[harness]:
                for idx, model in enumerate(group_models):
                    efforts = (group_levels if idx == 0 else group_levels[:1]) or [None]
                    for effort in efforts:
                        tested_levels.add(effort)
                        with self.subTest(fixture=BOAT_VERSION, harness=harness, model=model, effort=effort):
                            self.check_case(harness, model, effort, local_levels)
            offered = {lv for _, lvs in levels[harness] for lv in (lvs or [None])}
            self.assertEqual(tested_levels, offered)
            if harness == 'codex':
                self.assertIn('none', offered)
                self.assertNotIn('none', local_levels)
            else:
                self.assertIn(None, offered)
                self.assertEqual({lv for lv in offered if lv is not None}, local_levels)

        for harness, unsupported in (('claude', ('none', 'minimal', 'ultra', 'ultracode')),
                                     ('codex', ('none', 'minimal'))):
            local_levels = set(documented_local_levels(harness))
            for level in unsupported:
                with self.subTest(refused=harness, effort=level):
                    self.check_case(harness, models[harness][0], level, local_levels)

    def test_existing_saved_run_preserves_model_and_effort_on_wake_and_refused_retry(self):
        # comment-ok: catches: losing model or effort across wake, or a refused/malformed start clobbering an existing saved run.
        for harness, model, effort in (('claude', 'opus-5-5', 'xhigh'), ('codex', 'gpt-6.1-sol', 'max')):
            local_levels = set(documented_local_levels(harness))
            run_id = self.check_case(harness, model, effort, local_levels)
            state_file = self.state / f'{run_id}.json'
            saved_before = state_file.read_text(encoding='utf-8')
            saved_obj = json.loads(saved_before)
            self.assertEqual(saved_obj['request']['model'], model)
            self.assertEqual(saved_obj['request']['effort'], effort)

            self.check_case(harness, model, 'none', local_levels)
            dup_code, dup_out = self.run_driver(
                'start',
                '{"repository":"example/quick","repository":"example/quick","ticket":1,'
                f'"skill":"build-ticket","harness":"{harness}","model":"{model}"}}',
            )
            self.assertEqual(dup_code, 1)
            self.assertEqual(dup_out['error'], 'a key is repeated')
            self.assertEqual(state_file.read_text(encoding='utf-8'), saved_before)

            before_args = len(self.argv_records())
            wcode, wout = self.run_driver('wake', {'run': run_id})
            self.assertEqual(wcode, 0, wout)
            deadline = time.monotonic() + 5.0
            while len(self.argv_records()) < before_args + 1 and time.monotonic() < deadline:
                time.sleep(0.05)
            records = self.argv_records()
            self.assertEqual(len(records), before_args + 1)
            self.assert_cli_received(records[-1], harness, model, effort, woken=True)

    def test_truncated_boat_help_is_refused(self):
        # comment-ok: catches: an incomplete boat prompt-help fixture silently passing as a valid parity source.
        with self.assertRaises(ValueError):
            parse_boat_help(BOAT_TRUNCATED_HELP.read_text(encoding='utf-8'))

    def test_readme_against_boat_section_names_version_and_covers_both_builtins(self):
        # comment-ok: catches: missing Against boat.dev section, missing boat version, or undocumented models, levels, refusals, or usage-limit parity.
        section = section_lines(README.read_text(encoding='utf-8'), '## Against boat.dev')
        self.assertIsNotNone(section, 'adapters/local/README.md is missing an `## Against boat.dev` section')
        body = '\n'.join(section)
        self.assertIn(BOAT_VERSION, body)
        self.assertIn('prompt-help-1.0.105.txt', body)
        self.assertIn('prompt-help.txt', body)
        self.assertIn('claude', body)
        self.assertIn('codex', body)
        self.assertIn('usage limit', body.lower())
        self.assertIn('--fast', body)
        self.assertIn('--ultrafast', body)
        self.assertIn('none', body)
        self.assertIn('no thinking levels', body)
        models, levels = parse_boat_help(BOAT_105_HELP.read_text(encoding='utf-8'))
        for harness in ('claude', 'codex'):
            for model in models[harness]:
                self.assertIn(f'`{model}`', body, f'missing {harness} model `{model}` in Against boat.dev')
            for _, group_levels in levels[harness]:
                for level in group_levels:
                    self.assertIn(f'`{level}`', body, f'missing {harness} level `{level}` in Against boat.dev')


if __name__ == '__main__':
    unittest.main(verbosity=2)
