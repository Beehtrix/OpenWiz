#!/usr/bin/env python3
"""The onboarding journey (#1108, joined to install in #636), on fixtures only.

Replays journeys/first-fleet.json, a recorded synthetic conversation, against
the packaged skill: its step order comes from skills/install/SKILL.md's first
fleet, and each tool step runs the packaged helper
skills/install/scripts/first_fleet.py (onboard merged into install, #1187). The
helper carries the setup that install recorded (a setup store written through
setup's own validator, tools/install/setup/store.py), reads launch-fleet's real
frontier (skills/launch-fleet/scripts/fleet.sh, with to-tickets's real
revision.sh) from launch-fleet's fake gh, starts the spec's fleet thread
through a recording fake room-cli (fake_room_cli.py), and reads progress from a
recording fake openwiz (fake_openwiz.py), which answers only the fleet view:
any engine or tick call fails. No live call is possible: the fakes refuse
everything else. Fixtures prove the onboarding's gating and its single start,
never live behaviour.
"""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
SKILL = ROOT / 'skills/install/SKILL.md'
HELPER = ROOT / 'skills/install/scripts/first_fleet.py'
FAKE_GH = HERE / 'fake_gh.py'
REVISION = ROOT / 'skills/to-tickets/revision.sh'
JOURNEY = json.loads((HERE / 'journeys/first-fleet.json').read_text())
NOW = 1793534400  # 2026-11-01T12:00:00Z, the synthetic clock fleet.sh reads
REPO = JOURNEY['repo']
CODEX = ('codex', 'syn-codex-model-01', 'high')
GRILL = 'https://github.com/synthetic-owner/synthetic-private/issues/1#issuecomment-71'
CLAUDE = ('claude-code', 'syn-claude-model-01', 'high')


def table(title, agent):
    return ('## %s\n\n| Setting | Value | `room-cli thread spawn` flag |\n| --- | --- | --- |\n'
            '| Harness | Synthetic | `--provider %s` |\n| Model | Synthetic | `--model %s` |\n'
            '| Effort | Synthetic | `--reasoning-level %s` |\n\nSource: synthetic.\n\n' % (title, *agent))


def fleet_md(builder=CODEX, small=CODEX, for_gpt=CLAUDE, for_claude=CODEX):
    return ('# Fleet settings\n\nSynthetic settings.\n\n' + table('Builder', builder)
            + table('Builder for small tickets', small) + table('Reviewer for Claude-built', for_claude)
            + table('Reviewer for GPT-built', for_gpt) + '## CI checks\n\n'
            '| Check | Runs | Required on |\n| --- | --- | --- |\n| `build` | 1 | `main` |\n\n'
            'Source: synthetic.\n\n## Standing merge rules\n\n'
            '| Pull request | Review | Merged by, and when |\n| --- | --- | --- |\n| `not-a-check` | none | synthetic |\n\n'
            '## GitHub identity\n\n| Setting | Value |\n| --- | --- |\n| Record authors | `synthetic-factory[bot]` |\n')


FILES = {
    'docs/agents/fleet.md': fleet_md(),
    'docs/agents/triage-labels.md': (
        '# Triage labels\n\n## Labels\n\n| Role | Label here | Meaning |\n| --- | --- | --- |\n'
        '| `needs-triage` | `needs-triage` | Synthetic |\n| `needs-info` | `needs-info` | Synthetic |\n'
        '| `ready-for-agent` | `ready-for-agent` | Synthetic |\n| `ready-for-human` | `ready-for-human` | Synthetic |\n'
        '| `wontfix` | `wontfix` | Synthetic |\n'),
}


def module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    value = importlib.util.module_from_spec(spec)
    loader.exec_module(value)
    return value


STORE = module('openwiz_setup_store', ROOT / 'tools/install/setup/store.py')


def skill_steps():
    explain, _, branch = re.split(r'^(## [0-9]+\. The onboarding road)\n', SKILL.read_text(), maxsplit=1, flags=re.M)
    names = re.findall(r'^## [0-9]+\. (Teach)$', explain, re.M)
    names.extend(re.findall(r'^### [0-9]+\. (.+)$', branch.partition('\n## ')[0], re.M))
    return [name.split()[-1].lower() for name in names]


def answers(turns):
    out = {}
    for turn in turns:
        out.update(turn.get('answers', {}))
    return out


def setup_state(identity='personal_login', brain='in_repository', overrides=None, revision=3, at=None,
                repository=REPO, settings=CODEX):
    """A setup store as install's setup and openwiz init leave it: written through
    setup's own validator, every observation current for this selection."""
    at = int(time.time() * 1000) if at is None else at
    value = STORE.empty()
    value['revision'] = revision
    value['checks'] = {'started': 4, 'committed': 4}
    value['project'] = {'repository': repository, 'project': 'prj_synthetic', 'operator': 'synthetic-owner',
                        'service_issue': 7, 'answer_thread': 'thr_synthetic_answer', 'harness': settings[0],
                        'model': settings[1], 'effort': settings[2], 'runtime': None}
    codes = {'cloudroom': 'cloudroom_login_verified', 'harness': 'harness_listed',
             'personal_github': 'identity_verified', 'project': 'project_verified', 'github_app': 'app_missing'}
    if identity == 'personal_login':
        value['identity'] = {'selected': 'personal_login', 'app_choice': 'skip', 'acting_login': 'synthetic-owner',
                             'repository': repository}
    elif identity == 'app':
        value['identity'] = {'selected': 'app', 'app_choice': 'create', 'acting_login': None, 'repository': repository}
        codes['github_app'] = 'app_verified'
    codes.update(overrides or {})
    value['observations'] = {k: {'code': c, 'revision': revision, 'at': at} for k, c in codes.items() if c}
    if brain == 'in_repository':
        value['brain'] = {'location': 'in_repository', 'code_repository': repository, 'code_visibility': 'private',
                          'brain_repository': repository, 'brain_visibility': {'known': 'private'},
                          'visibility_basis': 'github_repository_read', 'folder': '.openwiz/brain',
                          'setting': 'brain_location', 'decision_repositories': None}
    elif brain == 'companion':
        home = repository + '-brain'
        value['brain'] = {'location': 'companion', 'code_repository': repository, 'code_visibility': 'public',
                          'brain_repository': home, 'brain_visibility': {'known': 'private'},
                          'visibility_basis': 'github_repository_read', 'folder': '.openwiz/brain',
                          'setting': 'brain_location',
                          'decision_repositories': {'public': dict(zip(('owner', 'name'), repository.split('/'))),
                                                    'private': dict(zip(('owner', 'name'), home.split('/')))}}
    elif brain == 'other':
        value['brain'] = dict(setup_state(brain='in_repository', repository='synthetic-owner/synthetic-other')['brain'])
    return STORE.validate(value)


def demo_repository(name=REPO, visibility='private', branches=None):
    """One repository in the shared synthetic GitHub world, as init's fake models it."""
    owner, short = name.split('/')
    return {'full_name': name, 'private': visibility == 'private', 'visibility': visibility, 'default_branch': 'main',
            'permissions': {'push': True}, 'owner': {'login': owner, 'type': 'User'}, 'description': None,
            'homepage': None, 'labels': [], 'pulls': [], 'branches': branches or {}}


def github(repos=(), **switches):
    """#1074: the one synthetic GitHub world create-repo and real init both use."""
    world = {'user': {'login': 'synthetic-owner', 'type': 'User'}, 'faults': [], 'log': [], 'create': 'ok',
             'repos': {r['full_name'].lower(): r for r in repos}}
    world.update(switches)
    return json.dumps(world)


class Journey:
    """One replay: a private folder with its state, fakes and synthetic GitHub."""

    def __init__(self, case):
        self.dir = Path(tempfile.mkdtemp(prefix='onboard-'))
        case.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / 'bin').mkdir()
        (self.dir / 'private').mkdir(mode=0o700)
        self.state = self.dir / 'private/onboard.json'
        self.options = self.dir / 'private/models.json'
        self.options.write_text(json.dumps(JOURNEY['options']))
        self.setup_dir = Path(tempfile.mkdtemp(prefix='onboard-setup-')) / 'openwiz-state'
        case.addCleanup(shutil.rmtree, self.setup_dir.parent, True)
        self.world_path = self.dir / 'world.json'
        self.script = self.dir / 'openwiz-script.json'
        self.log = self.dir / 'openwiz.log'
        self.room_script = self.dir / 'room-script.json'
        self.room_log = self.dir / 'room.log'
        self.openwiz = self.dir / 'bin/openwiz'
        self.openwiz.write_text('#!/bin/sh\nexec "%s" -I "%s" "$@"\n' % (sys.executable, HERE / 'fake_openwiz.py'))
        gh = self.dir / 'bin/gh'
        if not any(ch.isspace() for ch in sys.executable):
            gh.write_text('#!%s -ISB\nimport sys\nsys.path.insert(0, %r)\nimport fake_gh\nsys.exit(fake_gh.main(sys.argv[1:]))\n'
                          % (sys.executable, str(HERE)))
        else:
            gh.write_text('#!/bin/sh\nexec "%s" -I -S "%s" "$@"\n' % (sys.executable, FAKE_GH))
        room = self.dir / 'bin/room-cli'
        room.write_text('#!/bin/sh\nexec "%s" -I "%s" "$@"\n' % (sys.executable, HERE / 'fake_room_cli.py'))
        self.repos = self.dir / 'repos.json'
        self.repos.write_text(github())
        self.created_log = self.dir / 'gh-create.log'
        for path in (self.openwiz, gh, room):
            path.chmod(0o755)
        self.world = {'repo': JOURNEY['repo'], 'default': 'main', 'files': dict(FILES), 'issues': [], 'pulls': []}
        self.origin = self.dir / 'origin.git'
        base_tpl = os.environ.get('ONBOARD_BASE_TEMPLATE')
        git_overrides = ('GIT_INDEX_FILE', 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_OBJECT_DIRECTORY', 'GIT_COMMON_DIR')
        if base_tpl and not any(k in os.environ for k in git_overrides) and Path(base_tpl, 'origin.git').is_dir():
            shutil.copytree(Path(base_tpl, 'origin.git'), self.origin)
            shutil.copytree(Path(base_tpl, '.git'), self.dir / '.git')
            old_origin = Path(base_tpl, 'origin_url.txt').read_text()
            cfg = self.dir / '.git/config'
            cfg.write_text(cfg.read_text().replace(old_origin, str(self.origin)))
        else:
            self.git('init', '-q', '--bare', '-b', 'main', str(self.origin))
            self.git('init', '-q', '-b', 'main', str(self.dir))
            self.git('-C', str(self.dir), 'remote', 'add', 'origin', str(self.origin))
            self.origin_write({'README.md': '# synthetic\n'})
        self.checkout = self.dir / 'docs/agents/fleet.md'
        self.checkout.parent.mkdir(parents=True)
        self.checkout.write_text(FILES['docs/agents/fleet.md'])
        self.save_world()
        self.room_script.write_text('{}')
        self.approval = None
        self.calls = []
        self.extra_env = {}
        said = answers(JOURNEY['turns'])
        self.settings = {k: said[k] for k in ('harness', 'model', 'effort')}

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.run(
            ['git', '-c', 'core.hooksPath=' + os.devnull, '-c', 'user.name=Synthetic',
             '-c', 'user.email=synthetic@example.invalid', *args],
            check=True, capture_output=True, env=env, timeout=60)

    def origin_write(self, files):
        work = Path(tempfile.mkdtemp(prefix='origin-', dir=self.dir))
        self.git('clone', '-q', str(self.origin), str(work))
        for name, text in files.items():
            (work / name).parent.mkdir(parents=True, exist_ok=True)
            (work / name).write_text(text)
        self.git('-C', str(work), 'add', '-A')
        self.git('-C', str(work), 'commit', '-q', '-m', 'synthetic')
        self.git('-C', str(work), 'push', '-q', 'origin', 'HEAD:main')
        shutil.rmtree(work)

    def env(self):
        env = {k: v for k, v in os.environ.items() if k in ('HOME', 'LANG', 'LC_ALL', 'TMPDIR')}
        env.update(PATH='%s:/usr/bin:/bin' % (self.dir / 'bin'), GH_REPO=self.world['repo'],
                   FAKE_GH_WORLD=str(self.world_path), FAKE_GH_LOG=str(self.dir / 'gh.log'),
                   LAUNCH_FLEET_NOW=str(NOW), LAUNCH_FLEET_CACHE=str(self.dir / 'cache'),
                   FAKE_OPENWIZ_SCRIPT=str(self.script), FAKE_OPENWIZ_LOG=str(self.log),
                   FAKE_ROOM_SCRIPT=str(self.room_script), FAKE_ROOM_LOG=str(self.room_log),
                   FAKE_GH_REPOS=str(self.repos), FAKE_GH_CREATE_LOG=str(self.created_log), **self.extra_env)
        return env

    def save_world(self):
        self.world_path.write_text(json.dumps(self.world))

    def write_setup(self, value):
        folder = self.setup_dir / 'setup'
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.setup_dir.chmod(0o700)
        path = folder / 'state.json'
        path.write_text(json.dumps(value))
        path.chmod(0o600)

    def write_config(self, value):
        """The private service settings (service/config.json) beside the setup store."""
        folder = self.setup_dir / 'service'
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        (folder / 'config.json').write_text(json.dumps(value))
        (folder / 'config.json').chmod(0o600)

    def plan(self, plan):
        spec = plan['spec']
        self.spec = spec['number']
        self.tickets = plan['tickets']
        self.world['issues'] = [{'number': spec['number'], 'title': spec['title'], 'state': 'OPEN', 'parent': None,
                                 'labels': [], 'body': spec['body'], 'comments': []}]
        for t in plan['tickets']:
            self.world['issues'].append({
                'number': t['number'], 'title': t['title'], 'state': 'OPEN', 'parent': spec['number'],
                'labels': ['ready-for-agent'], 'blockedBy': t['blockers'],
                'body': '## What to build\n\n%s.\n' % t['title'], 'comments': []})
        self.save_world()

    def approve(self, spec=None, tickets=None, comment=90001, grill=GRILL, human=False):
        spec, tickets = spec or self.spec, tickets or self.tickets
        out = subprocess.run(['sh', str(REVISION), str(spec)], env=self.env(), capture_output=True, check=True)
        fingerprint = hashlib.sha256(out.stdout).hexdigest()
        rows = '\n'.join('| #%d | %s | %s | ready-for-agent |' % (
            t['number'], t['title'], ' '.join('#%d' % b for b in sorted(t['blockers'])) or 'none')
            for t in sorted(tickets, key=lambda t: t['number']))
        if human:
            body = ('**Plan graph approved by Robin, 2026-11-01, revision 1:** approved the synthetic plan.\n'
                    'Private record: https://github.com/synthetic-owner/synthetic-private/issues/1#issuecomment-1\n\n'
                    '| Ticket | Title | Blocked by | Label |\n| --- | --- | --- | --- |\n%s\n\n'
                    'Fingerprint: `%s`\n' % (rows, fingerprint))
        else:
            n = len(tickets)
            body = ('**Machine plan approval, 2026-11-01, revision 1:** links, relies, sizes, width and owned paths '
                    'passed.\nGrill confirmed: %s\n\nChecks: %d tickets; links 0; relies 0; sizes S %d, M 0, L 0; '
                    'width: chain 1, widest %d; owned paths %d.\n\n| Ticket | Title | Blocked by | Label |\n'
                    '| --- | --- | --- | --- |\n%s\n\nFingerprint: `%s`\n\n<details><summary>Revision text</summary>'
                    '\n\n```text\n%s```\n\n</details>\n' % (grill, n, n, n, n, rows, fingerprint,
                                                         out.stdout.decode()))
        issue = next(i for i in self.world['issues'] if i['number'] == spec)
        issue['comments'].append({'id': comment, 'at': '2026-11-01T10:00:00Z', 'body': body})
        if spec == self.spec:
            self.approval = {'comment': comment, 'revision': 1, 'fingerprint': fingerprint}
        self.save_world()

    def fleet_record(self):
        """The fleet thread's first-wake record on the spec, as launch-fleet writes it."""
        self.world['issues'][0]['comments'].append(
            {'id': 90002, 'at': '2026-11-01T12:05:00Z', 'body': 'launch-fleet: fleet active, loop fleet-%d' % self.spec})
        self.save_world()

    def fleet_view(self, states):
        counts = {k: 0 for k in ('ready', 'building', 'in_review', 'changes_requested', 'merged', 'held', 'blocked')}
        for s in states:
            counts[s] += 1
        counts.update(tickets=len(states), unknown=0)
        return {'schema': 'openwiz.fleet.v1', 'sources': {}, 'reads': [], 'coverage': {}, 'freshness': {},
                'data': {'view': 'fleet', 'repository': 'r0', 'projects': 'r1', 'threads': 'r2',
                         'fleet': {'spec': self.spec, 'issue': 'r3', 'tickets': 'r4', 'progress': {'known': counts}},
                         'tickets': [{'number': t['number'], 'state': {'known': s}} for t, s in zip(self.tickets, states)],
                         'blockers': [], 'needs_you': {'known': []}, 'unplaced': {'known': []}}}

    def queue(self, script):
        """The installed openwiz's next answers (its fleet view)."""
        self.script.write_text(json.dumps(script))

    def rules(self):
        """The builder and reviewer tables of the world's fleet settings, as the launch reads them."""
        text = self.world['files']['docs/agents/fleet.md']
        found = {}
        for title, key in (('Builder', 'builder'), ('Builder for small tickets', 'builder_small'),
                           ('Reviewer for Claude-built', 'reviewer_claude'), ('Reviewer for GPT-built', 'reviewer_gpt')):
            body = text.split('## %s\n' % title, 1)[1].split('\n## ', 1)[0]
            found[key] = {k: re.search(r'`--%s ([^`\s]+)`' % f, body)[1]
                          for k, f in (('harness', 'provider'), ('model', 'model'), ('effort', 'reasoning-level'))}
        return found

    def helper(self, args):
        argv = [sys.executable, '-I', str(HELPER), *args, '--state', str(self.state)]
        if args[0] in ('continue', 'decisions'):
            argv += ['--setup-state', str(self.setup_dir)]
        if args[0] == 'choose':
            argv += ['--options', str(self.options)]
        if args[0] == 'progress':
            argv += ['--openwiz', str(self.openwiz)]
        result = subprocess.run(argv, env=self.env(), capture_output=True, text=True, cwd=self.dir, timeout=120)
        self.calls.append((args, result))
        return result

    def gh_creates(self):
        """The creation and read-back calls, as the fake gh logged them."""
        if not self.created_log.exists():
            return []
        return [json.loads(line)[:2] for line in self.created_log.read_text().splitlines()]

    def logged(self):
        """Every installed openwiz call, as the fake logged it."""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def spawns(self):
        """Every room-cli call, as the fake logged it."""
        if not self.room_log.exists():
            return []
        return [json.loads(line) for line in self.room_log.read_text().splitlines()]

    def confirmation(self):
        """The confirmation the latest preview printed: what the user said yes to."""
        for args, result in reversed(self.calls):
            found = re.findall(r'^Confirmation: ([0-9a-f]{64})$', result.stdout, re.M)
            if found:
                return found[-1]
        return '0' * 64

    def tool(self, turn):
        """Run one recorded tool step, answering the fakes as the turn records."""
        args = [self.confirmation() if a == '@preview' else a for a in turn['tool']]
        self.queue({'fleet': [{'exit': 0, 'stdout': self.fleet_view(turn['progress'])}]} if 'progress' in turn else {})
        self.room_script.write_text(json.dumps(
            {'spawn': [{'exit': turn['spawn'], 'stdout': ''}]} if 'spawn' in turn else {}))
        return self.helper(args)

    def replay(self, until=None):
        """Every turn of the recorded journey, in order, up to step `until` (exclusive)."""
        launch_tpl = os.environ.get('ONBOARD_LAUNCH_TEMPLATE')
        if (until == 'launch' and launch_tpl and Path(launch_tpl, 'meta.json').is_file()
                and not self.calls and not self.extra_env and not self.state.exists()
                and self.world['files'] == FILES and not self.world['issues'] and not self.world['pulls']):
            return self._restore_prelaunch(Path(launch_tpl))
        results = []
        for turn in JOURNEY['turns']:
            if until is not None and turn['step'] == until:
                break
            if 'plan' in turn:
                self.plan(turn['plan'])
            elif turn.get('approve'):
                self.approve()
            elif turn.get('world') == 'fleet_record':
                self.fleet_record()
            elif 'setup' in turn:
                self.write_setup(setup_state(turn['setup'], repository=JOURNEY['repo'],
                                             settings=tuple(self.settings[k] for k in ('harness', 'model', 'effort'))))
            elif 'tool' in turn:
                results.append((turn, self.tool(turn)))
        return results

    def _restore_prelaunch(self, template):
        meta = json.loads((template / 'meta.json').read_text())
        old_setup = meta['setup_dir']
        state_text = (template / 'onboard.json').read_text().replace(old_setup, str(self.setup_dir))
        self.state.write_text(state_text)
        self.state.chmod(0o600)
        for name in ('world.json', 'repos.json', 'gh.log', 'gh-create.log'):
            src = template / name
            if src.is_file():
                shutil.copy2(src, self.dir / name)
        setup_folder = self.setup_dir / 'setup'
        setup_folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.setup_dir.chmod(0o700)
        setup_state_path = setup_folder / 'state.json'
        shutil.copy2(template / 'setup_state.json', setup_state_path)
        setup_state_path.chmod(0o600)
        self.world = json.loads(self.world_path.read_text())
        self.spec = meta['spec']
        self.tickets = json.loads(json.dumps(meta['tickets']))
        self.approval = dict(meta['approval'])
        results = []
        tool_turns = []
        for turn in JOURNEY['turns']:
            if turn['step'] == 'launch':
                break
            if 'tool' in turn:
                tool_turns.append(turn)
        for turn, entry in zip(tool_turns, meta['calls']):
            proc = subprocess.CompletedProcess(
                entry['args'], entry['returncode'], entry['stdout'], entry['stderr']
            )
            self.calls.append((list(entry['args']), proc))
            results.append((turn, proc))
        return results


PREVIEW = {'tool': ['launch', '--spec', '900']}
YES = {'tool': ['launch', '--spec', '900', '--yes', '--confirm', '@preview']}


class RecordedJourney(unittest.TestCase):
    def test_the_conversation_follows_the_packaged_skill(self):
        steps = skill_steps()
        self.assertEqual(steps, ['teach', 'run', 'start', 'connect', 'grill', 'agents', 'setting', 'plan', 'launch',
                                 'watch'])
        seen = [turn['step'] for turn in JOURNEY['turns']]
        self.assertEqual(sorted(set(seen), key=steps.index), steps, 'every step, and only the skill\'s')
        self.assertEqual(seen, sorted(seen, key=steps.index), 'in the skill\'s order')

    def test_every_effect_follows_its_yes_and_every_choice_is_the_users_once(self):
        # #636: the harness, model and effort answered during setup are reused,
        # never asked twice; the agent location is its own answer.
        turns = JOURNEY['turns']
        permitted, asked = set(), []
        for i, turn in enumerate(turns):
            permitted |= set(turn.get('permits', []))
            asked += list(turn.get('answers', {}))
            if turn.get('tool', [None])[0] == 'create-repo' and '--yes' in turn['tool']:
                self.assertIn('create_repository', permitted, 'repository created only after a yes')
            if turn.get('tool', [None])[0] == 'where' and '--yes' in turn['tool']:
                self.assertIn('spend_cloud_credits', permitted, 'what Cloudroom spends is answered before it is recorded')
                self.assertEqual(turn['tool'][2], answers(turns[:i])['agents'])
            if turn.get('tool', [None])[:2] == ['launch', '--spec'] and '--yes' in turn['tool']:
                self.assertIn('start_fleet', permitted, 'the fleet starts only after its own yes (ruling 7029073685)')
                self.assertEqual(turns[i - 1].get('permits'), ['start_fleet'], 'the yes comes right before the start')
            if turn.get('tool', [None])[0] == 'choose':
                self.assertEqual(turn['tool'], ['choose', '--from-setup'])
        self.assertEqual(len(asked), len(set(asked)), 'no choice is asked twice')
        self.assertEqual(answers(turns)['agents'], 'cloud')
        self.assertNotIn('engine', json.dumps(turns).lower(), 'no engine question or effect')

    def test_the_plan_is_this_grills_small_first_fleet(self):
        plan = next(t['plan'] for t in JOURNEY['turns'] if 'plan' in t)
        self.assertTrue(4 <= len(plan['tickets']) <= 7)
        start = [t['number'] for t in plan['tickets'] if not t['blockers']]
        self.assertGreaterEqual(len(start), 2, 'several start at once')
        # No prewritten plan ships with the skill: none of this plan's titles,
        # and no ticket table, appear anywhere in the skill's runtime material.
        folder = SKILL.parent
        packaged = ''.join(p.read_text() for p in folder.rglob('*')
                           if p.is_file() and p.suffix in {'.md', '.py', '.yaml'}
                           and p.relative_to(folder).parts[0] not in {'tests', 'evidence'})
        for ticket in plan['tickets']:
            self.assertNotIn(ticket['title'].split(': ', 1)[1], packaged)
        self.assertNotIn('| Ticket |', packaged)


class Continuation(unittest.TestCase):
    """#636: onboarding continues from install's verified setup and init, never
    from a guess. Catches a fabricated, stale or unselected identity or brain
    being carried into the first fleet."""

    def carried(self, state):
        j = Journey(self)
        if state is not None:
            j.write_setup(state)
        return j, j.helper(['continue', '--explained'])

    def test_only_current_verified_setup_and_a_brain_are_carried(self):
        stale = int(time.time() * 1000) - 2 * 60 * 60 * 1000
        app_unverified = setup_state('app', overrides={'github_app': 'app_missing'})
        old_generation = setup_state()
        old_generation['observations']['personal_github']['revision'] = 2
        cases = {
            'no setup yet': (None, 5, 'Setup has not run'),
            'no project prepared': (dict(setup_state(), project=None, identity=None, brain=None), 5, 'no prepared project'),
            'login not verified': (setup_state(overrides={'personal_github': 'identity_no_push'}), 5,
                                   'Personal GitHub: not verified (identity_no_push)'),
            'login checked for another selection': (old_generation, 5, 'Personal GitHub: unknown'),
            'every check out of date': (setup_state(at=stale), 5, 'CloudRoom: unknown'),
            'App chosen but not verified': (app_unverified, 5, 'OpenWiz GitHub App: not verified (app_missing)'),
            'no identity choice: the App rule': (setup_state(identity=None), 5, 'OpenWiz GitHub App'),
            'no brain': (setup_state(brain=None), 5, 'Private brain: missing (run openwiz init'),
            'a brain for another repository': (setup_state(brain='other'), 5, 'Private brain: missing'),
            'harness refused': (setup_state(overrides={'harness': 'harness_unavailable'}), 5, 'Agent harness'),
            'unreadable store': ('{"schema": "openwiz.setup-state.v1", "revision": 1, "revision": 2}', 10, 'unreadable'),
            'a project without its CloudRoom project': (json.dumps(dict(setup_state(), project=dict(
                setup_state()['project'], project=None))), 10, 'unreadable'),
        }
        for name, (state, code, words) in cases.items():
            with self.subTest(name):
                j = Journey(self)
                if isinstance(state, str):
                    j.write_setup({})
                    (j.setup_dir / 'setup/state.json').write_text(state)
                elif state is not None:
                    j.write_setup(state)
                result = j.helper(['continue'])
                self.assertEqual(result.returncode, code, result.stdout)
                self.assertIn(words, result.stdout)
                self.assertIn('nothing started', result.stdout)
                self.assertFalse(j.state.exists() and 'setup' in json.loads(j.state.read_text()), 'nothing carried')

    def test_both_identities_carry_the_same_repository_brain_and_settings(self):
        for identity, acting in (('personal_login', 'synthetic-owner, your personal GitHub login (the App is skipped)'),
                                 ('app', 'your OpenWiz GitHub App')):
            with self.subTest(identity):
                j, result = self.carried(setup_state(identity))
                self.assertEqual(result.returncode, 0, result.stdout)
                for line in ('repository %s, CloudRoom project prj_synthetic' % REPO, 'Acting identity: %s.' % acting,
                             'Private brain: %s (in repository)' % REPO, 'harness listed by CloudRoom; its login is not proven',
                             'Next: the grill (the explanation is done)'):
                    self.assertIn(line, result.stdout)
                saved = json.loads(j.state.read_text())
                self.assertEqual((saved['repo'], saved['setup']['settings']),
                                 (REPO, {'harness': 'codex', 'model': 'syn-codex-model-01', 'effort': 'high'}))

    def test_the_carried_repository_is_the_only_one(self):
        j, result = self.carried(setup_state())
        self.assertEqual(result.returncode, 0, result.stdout)
        other = 'synthetic-owner/synthetic-other'
        self.assertEqual(j.helper(['create-repo', '--repo', other, '--yes']).returncode, 5)
        self.assertEqual(j.helper(['spec', '--spec', '900', '--repo', other]).returncode, 5)
        self.assertEqual(j.gh_creates(), [], 'no second repository is read or created')
        j.write_setup(setup_state(repository=other))
        moved = j.helper(['continue'])
        self.assertEqual(moved.returncode, 5, moved.stdout)
        self.assertIn('setup selected %s' % other, moved.stdout)

    def test_a_failed_refresh_withdraws_the_carried_setup_but_keeps_the_choices(self):
        # Review R4: catches an old carried setup staying eligible after setup refuses.
        j, result = self.carried(setup_state())
        self.assertEqual(j.helper(['where', '--agents', 'cloud', '--yes']).returncode, 0)
        self.assertEqual(j.helper(['choose', '--from-setup']).returncode, 0)
        j.write_setup(setup_state(overrides={'personal_github': 'identity_no_push'}))
        refused = j.helper(['continue'])
        self.assertEqual(refused.returncode, 5, refused.stdout)
        saved = json.loads(j.state.read_text())
        self.assertNotIn('setup', saved, 'the refused refresh withdraws the carried setup')
        self.assertEqual(saved['choices']['agents'], 'cloud', "the owner's choices stay")

    def test_a_companion_brain_reaches_decisions_only_through_its_configured_pair(self):
        # Review R5: catches a public repository's private companion carried while
        # Decisions' existing repository-pair setting (service/config.json) does not name it.
        pair = setup_state(brain='companion')['brain']['decision_repositories']
        for name, config, code in (('no settings file', None, 5),
                                   ('another pair', {'decision_repositories': {'public': pair['public'],
                                                     'private': {'owner': 'synthetic-owner', 'name': 'elsewhere'}}}, 5),
                                   ('the companion pair', {'decision_repositories': pair}, 0)):
            with self.subTest(name):
                j = Journey(self)
                j.write_setup(setup_state(brain='companion'))
                if config is not None:
                    j.write_config(config)
                result = j.helper(['continue'])
                self.assertEqual(result.returncode, code, result.stdout)
                if code:
                    self.assertIn('Decisions repository pair', result.stdout)
                else:
                    self.assertIn('Private brain: %s-brain (companion)' % REPO, result.stdout)

    def test_the_decisions_pair_is_written_once_and_only_on_yes(self):
        # Review R5 (ruling: option A): catches a writer that changes or drops
        # another settings key, writes on a preview, or rewrites on a second run.
        pair = setup_state(brain='companion')['brain']['decision_repositories']
        for name, existing in (('no settings file', None),
                               ('an existing settings file', {'schema': 'synthetic', 'server': {'port': 7370},
                                                              'decision_repositories': {'public': pair['public'],
                                                              'private': {'owner': 'synthetic-owner', 'name': 'old'}}})):
            with self.subTest(name):
                j = Journey(self)
                j.write_setup(setup_state(brain='companion'))
                path = j.setup_dir / 'service/config.json'
                if existing is not None:
                    j.write_config(existing)
                before = path.read_bytes() if path.exists() else None
                shown = j.helper(['decisions'])
                self.assertEqual(shown.returncode, 12, shown.stdout)
                self.assertIn('public %s, private %s-brain' % (REPO, REPO), shown.stdout)
                self.assertEqual(path.read_bytes() if path.exists() else None, before, 'a preview writes nothing')
                done = j.helper(['decisions', '--yes'])
                self.assertEqual(done.returncode, 0, done.stdout)
                written = json.loads(path.read_text())
                kept = {k: v for k, v in (existing or {}).items() if k != 'decision_repositories'}
                self.assertEqual(written, dict(kept, decision_repositories=pair), 'only that key changes')
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                first = (path.read_bytes(), path.stat().st_mtime_ns)
                again = j.helper(['decisions', '--yes'])
                self.assertEqual(again.returncode, 0, again.stdout)
                self.assertIn('already reads', again.stdout)
                self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), first, 'a second run changes nothing')
                self.assertEqual(j.helper(['continue']).returncode, 0, 'the companion is then carried')
        private = Journey(self)
        private.write_setup(setup_state())
        self.assertEqual(private.helper(['decisions', '--yes']).returncode, 5, 'no companion, nothing to connect')
        self.assertFalse((private.setup_dir / 'service/config.json').exists())

    def test_a_decisions_write_cut_short_before_its_replace_can_be_confirmed_again(self):
        # Review R6: catches a staging file left by an interrupted write blocking
        # every later confirmation, so the companion could never be connected.
        pair = setup_state(brain='companion')['brain']['decision_repositories']
        for name, existing in (('no settings file', None),
                               ('an existing settings file', {'schema': 'synthetic', 'server': {'port': 7370}})):
            with self.subTest(name):
                j = Journey(self)
                j.write_setup(setup_state(brain='companion'))
                path = j.setup_dir / 'service/config.json'
                if existing is not None:
                    j.write_config(existing)
                before = path.read_bytes() if path.exists() else None
                # The real helper, its process killed (SIGKILL) just before its final replace.
                cut = subprocess.run(
                    [sys.executable, '-I', '-c', 'import os, runpy, signal, sys\n'
                     'os.replace = lambda *a: os.kill(os.getpid(), signal.SIGKILL)\n'
                     'sys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name="__main__")',
                     str(HELPER), 'decisions', '--yes', '--state', str(j.state), '--setup-state', str(j.setup_dir)],
                    env=j.env(), capture_output=True, text=True, cwd=j.dir, timeout=60)
                self.assertEqual(cut.returncode, -9, cut.stdout + cut.stderr)
                self.assertEqual(path.read_bytes() if path.exists() else None, before, 'the cut write changed nothing')
                self.assertEqual(j.helper(['decisions']).returncode, 12)
                done = j.helper(['decisions', '--yes'])
                self.assertEqual(done.returncode, 0, done.stdout)
                self.assertEqual(json.loads(path.read_text()), dict(existing or {}, decision_repositories=pair),
                                 'connected, every other key kept')
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                first = (path.read_bytes(), path.stat().st_mtime_ns)
                self.assertEqual(j.helper(['decisions', '--yes']).returncode, 0)
                self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), first, 'a second run changes nothing')
                self.assertEqual(j.helper(['continue']).returncode, 0, 'the companion is then carried')

    def test_the_prepared_agents_are_reused_only_when_offered(self):
        j = Journey(self)
        self.assertEqual(j.helper(['where', '--agents', 'cloud', '--yes']).returncode, 0)
        self.assertEqual(j.helper(['choose', '--from-setup', '--agents', 'cloud']).returncode, 5, 'nothing carried yet')
        j.write_setup(setup_state(settings=('codex', 'syn-codex-model-01', 'xhigh')))
        self.assertEqual(j.helper(['continue']).returncode, 0)
        unoffered = j.helper(['choose', '--from-setup', '--agents', 'cloud'])
        self.assertEqual(unoffered.returncode, 5, unoffered.stdout)
        both = j.helper(['choose', '--from-setup', '--harness', 'codex', '--model', 'syn-codex-model-01',
                         '--effort', 'high', '--agents', 'cloud'])
        self.assertEqual(both.returncode, 2, 'a carried choice is never overridden in the same call')
        self.assertNotIn('choices', json.loads(j.state.read_text()))


class Launch(unittest.TestCase):
    def test_the_whole_journey_starts_its_fleet_through_launch_fleets_own_path(self):
        # #636 (J87 Q1): the first fleet starts as launch-fleet starts every
        # fleet; catches any engine or tick call, a second start, or a start
        # with other settings, project or brief than the carried ones.
        j = Journey(self)
        results = j.replay()
        for turn, result in results:
            self.assertEqual(result.returncode, turn['exit'], (turn['tool'], result.stdout, result.stderr))
        self.assertEqual([c['form'] for c in j.logged()], ['fleet'], 'the installed openwiz only reads progress')
        self.assertEqual(j.spawns(), [], "the start is launch-fleet's own path, never a one-off thread (R7)")
        yes = next(r for turn, r in results if turn['tool'][0] == 'launch' and '--yes' in turn['tool']).stdout
        for words in ("Nothing is started by this command", "follow launch-fleet's Launch section",
                      'spec #900 of %s' % REPO, 'Starting one', 'launch-fleet: fleet active, loop fleet-900'):
            self.assertIn(words, yes)
        preview = next(r for turn, r in results if turn['tool'] == ['launch', '--spec', '900']).stdout
        for line in ('Ready to start the fleet for spec #900 in Cloudroom, through launch-fleet: 1 fleet thread '
                     '(codex syn-codex-model-01 high)', 'checks the spec every 10 minutes', '#901 S1: the field and its sheep',
                     'reviewed by claude-code syn-claude-model-01 high',
                     'Start the fleet in Cloudroom now? It can cost money: it uses your Cloud Credits'):
            self.assertIn(line, preview)
        self.assertNotIn('#904', preview)
        started = results[-2][1].stdout
        for line in ("Spec #900 has its fleet record: launch-fleet's loop runs the spec.",
                     'The plan passed its checks, so the fleet started: 3 builders'):
            self.assertIn(line, started)
        watch = results[-1][1].stdout
        for line in ('Spec #900 has its fleet record', '#901 building', '#904 blocked',
                     '5 tickets: 3 building, 2 blocked', 'Counts are progress, not a first merge'):
            self.assertIn(line, watch)
        self.assertEqual(stat.S_IMODE(j.state.stat().st_mode), 0o600, 'owner-only state')

    def test_repeat_and_reload_never_start_again(self):
        j = Journey(self)
        j.replay()
        again = j.tool(YES)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn('already started', again.stdout)
        self.assertEqual(j.spawns(), [])

    def test_a_start_settles_only_on_launch_fleets_activation_record(self):
        j = Journey(self)
        j.replay(until='launch')
        self.assertEqual(j.tool(PREVIEW).returncode, 12)
        first = j.tool(YES)
        self.assertEqual(first.returncode, 0, first.stdout)
        self.assertNotIn('so the fleet started', first.stdout)
        second = j.tool(YES)
        self.assertEqual(second.returncode, 6, second.stdout)
        self.assertIn('no fleet record yet', second.stdout)
        j.extra_env = {'FAKE_GH_COMMENTS_FAIL': '1'}
        unread = j.tool(YES)
        self.assertEqual(unread.returncode, 6, 'an unread record settles nothing')
        j.extra_env = {}
        j.fleet_record()
        third = j.tool(YES)
        self.assertEqual(third.returncode, 0, third.stdout)
        self.assertIn('has its fleet record', third.stdout)
        self.assertIn('so the fleet started', third.stdout)
        self.assertEqual(j.spawns(), [], 'never a start of its own')

    def test_uncertain_launch_accepts_only_configured_record_authors(self):
        # Catches #1096 F1: outsider text settling an uncertain launch, or an
        # unread author policy/comment read being treated as a started fleet.
        # Earlier recovery tests supplied only the factory's own comment.
        j = Journey(self)
        j.replay(until='launch')
        self.assertEqual(j.tool(PREVIEW).returncode, 12)
        self.assertEqual(j.tool(YES).returncode, 0)
        j.fleet_record()
        record = j.world['issues'][0]['comments'][-1]
        unresolved = j.state.read_text()
        settings = j.world['files']['docs/agents/fleet.md']
        for author in ('synthetic-outsider', None):
            with self.subTest(author=author):
                j.state.write_text(unresolved)
                record['author'] = author
                j.save_world()
                result = j.tool(YES)
                self.assertEqual(result.returncode, 6, result.stdout)
                self.assertIn('no fleet record yet', result.stdout)
                self.assertEqual(json.loads(j.state.read_text())['launch']['state'], 'authorized')
        record['author'] = 'SYNTHETIC-FACTORY[bot]'
        row = '| Record authors | `synthetic-factory[bot]` |'
        policies = {'unreadable': None, 'missing': settings.replace(row, ''),
                    'duplicate': settings.replace(row, row + '\n' + row),
                    'empty': settings.replace(row, '| Record authors | |'),
                    'malformed login': settings.replace(row, '| Record authors | `synthetic-factory[bot]`, invalid |'),
                    'extra cell': settings.replace(row, row + ' extra |')}
        for name, policy in policies.items():
            with self.subTest(policy=name):
                j.state.write_text(unresolved)
                if policy is None:
                    j.world['files'].pop('docs/agents/fleet.md', None)
                else:
                    j.world['files']['docs/agents/fleet.md'] = policy
                j.save_world()
                result = j.tool(YES)
                self.assertEqual(result.returncode, 6, result.stdout)
                self.assertIn('could not be read', result.stdout)
                self.assertEqual(json.loads(j.state.read_text())['launch']['state'], 'authorized')
        j.world['files']['docs/agents/fleet.md'] = settings
        j.save_world()
        j.state.write_text(unresolved)
        j.extra_env['FAKE_GH_COMMENTS_FAIL'] = '1'
        unread = j.tool(YES)
        self.assertEqual(unread.returncode, 6, unread.stdout)
        self.assertIn('could not be read', unread.stdout)
        self.assertEqual(json.loads(j.state.read_text())['launch']['state'], 'authorized')
        j.extra_env = {}
        # R2 catches an outsider's U+2028 inside JSON blocking a trusted record.
        j.world['issues'][0]['comments'].append(
            {'id': 90003, 'author': 'synthetic-outsider', 'body': 'Thanks!\u2028Looks good.'})
        for author in ('SYNTHETIC-FACTORY[bot]', 'Synthetic-Owner'):
            with self.subTest(trusted=author):
                # Both configured logins, including the fallback user, work
                # case-insensitively on an unresolved start.
                j.state.write_text(unresolved)
                record['author'] = author
                j.world['files']['docs/agents/fleet.md'] = settings.replace(
                    row, '| Record authors | `synthetic-factory[bot]`, `synthetic-owner` |')
                j.save_world()
                settled = j.tool(YES)
                self.assertEqual(settled.returncode, 0, settled.stdout)
                self.assertIn('has its fleet record', settled.stdout)
                self.assertEqual(json.loads(j.state.read_text())['launch']['state'], 'started')
        self.assertEqual(j.spawns(), [], 'reconciliation never dispatches a fleet of its own')

    def test_no_start_once_setup_no_longer_verifies(self):
        stale = int(time.time() * 1000) - 2 * 60 * 60 * 1000
        for name, state in (('login lost push access', setup_state(overrides={'personal_github': 'identity_no_push'})),
                            ('checks expired', setup_state(at=stale))):
            with self.subTest(name):
                j = Journey(self)
                j.replay(until='launch')
                j.write_setup(state)
                result = j.tool(PREVIEW)
                self.assertEqual(result.returncode, 5, result.stdout)
                self.assertIn('nothing started', result.stdout)
                self.assertEqual(j.spawns(), [])
                self.assertNotIn('setup', json.loads(j.state.read_text()), 'run continue again')

    def test_missing_or_stale_approval_starts_nothing(self):
        for change in ('missing', 'stale'):
            with self.subTest(change):
                j = Journey(self)
                j.replay(until='launch')
                if change == 'missing':
                    j.world['issues'][0]['comments'] = []
                else:
                    j.world['issues'][3]['body'] += 'A changed body.\n'
                j.save_world()
                result = j.tool(PREVIEW)
                self.assertEqual(result.returncode, 5, result.stdout + result.stderr)
                self.assertIn('nothing started', result.stdout)
                self.assertEqual(j.spawns(), [])

    def test_another_specs_frontier_is_not_this_fleets(self):
        # Catches a first fleet that would also start an approved ticket of
        # another spec in the same repository.
        j = Journey(self)
        j.replay(until='launch')
        other = {'number': 951, 'title': 'O1: another ticket', 'blockers': []}
        j.world['issues'] += [{'number': 950, 'title': 'Another spec', 'state': 'OPEN', 'parent': None, 'labels': [],
                               'body': 'Synthetic.\n', 'comments': []},
                              {'number': 951, 'title': other['title'], 'state': 'OPEN', 'parent': 950,
                               'labels': ['ready-for-agent'], 'blockedBy': [], 'body': 'Synthetic.\n', 'comments': []}]
        j.save_world()
        j.approve(spec=950, tickets=[other], comment=90009)
        shown = j.tool(PREVIEW)
        self.assertEqual(shown.returncode, 12, shown.stdout)
        self.assertIn('#903 S3: sheep flee the dog', shown.stdout)
        self.assertNotIn('#951', shown.stdout)

    def test_the_yes_binds_the_preview_the_user_saw(self):
        # The user said yes to two starts; a third ticket becoming ready before
        # the yes runs must not start without a new preview and yes.
        j = Journey(self)
        j.replay(until='launch')
        j.world['issues'][1]['labels'] = ['ready-for-agent', 'held']
        j.save_world()
        shown = j.tool(PREVIEW)
        self.assertEqual(shown.returncode, 12, shown.stdout)
        self.assertNotIn('#901 ', shown.stdout)
        self.assertIn('#902 ', shown.stdout)
        j.world['issues'][1]['labels'] = ['ready-for-agent']
        j.save_world()
        shutil.rmtree(j.dir / 'cache', ignore_errors=True)
        result = j.tool(YES)
        self.assertEqual(result.returncode, 5, result.stdout + result.stderr)
        self.assertIn('preview again', result.stdout)
        self.assertEqual(j.spawns(), [], 'no start of effects the user never saw')
        bare = j.tool(dict(YES, tool=['launch', '--spec', '900', '--yes']))
        self.assertEqual(bare.returncode, 2, 'a yes names the preview it answers')
        self.assertEqual(j.tool(PREVIEW).returncode, 12)
        self.assertEqual(j.tool(YES).returncode, 0)
        self.assertEqual(json.loads(j.state.read_text())['launch']['state'], 'authorized')
        self.assertEqual(j.spawns(), [])

    def test_every_builder_profile_the_fleet_can_use_is_the_users_choice(self):
        # Blocked tickets may later use the small-ticket builder; the reviewer
        # stays in the other model family.
        for name, text in (('small builder differs', fleet_md(small=CLAUDE)),
                           ('reviewer in the same family', fleet_md(for_gpt=CODEX)),
                           ('builder tables missing', fleet_md().replace('## Builder', '## Retired builder'))):
            with self.subTest(name):
                j = Journey(self)
                j.replay(until='launch')
                j.world['files']['docs/agents/fleet.md'] = text
                j.save_world()
                result = j.tool(PREVIEW)
                self.assertEqual(result.returncode, 5, result.stdout + result.stderr)
                self.assertIn('nothing started', result.stdout)
                self.assertEqual(j.spawns(), [])

    def test_without_carried_setup_local_agents_or_another_spec_nothing_starts(self):
        j = Journey(self)
        j.replay(until='launch')
        state = json.loads(j.state.read_text())
        j.state.write_text(json.dumps({k: v for k, v in state.items() if k != 'setup'}))
        uncarried = j.tool(PREVIEW)
        self.assertEqual(uncarried.returncode, 5, uncarried.stdout)
        self.assertIn('run continue first', uncarried.stdout)
        k = Journey(self)
        k.replay(until='launch')
        saved = json.loads(k.state.read_text())
        saved['choices']['agents'] = 'local'
        k.state.write_text(json.dumps(saved))
        local = k.tool(PREVIEW)
        self.assertEqual(local.returncode, 5, local.stdout)
        self.assertIn('not chosen for where agents run', local.stdout)
        other = k.tool({'tool': ['launch', '--spec', '950']})
        self.assertEqual(other.returncode, 5, other.stdout)
        self.assertEqual(j.spawns() + k.spawns() + j.logged() + k.logged(), [], 'not even a read of the engine')

    def test_another_repository_never_runs_this_onboardings_launch(self):
        # The same state and issue numbers, resumed in another repository.
        j = Journey(self)
        j.replay(until='launch')
        j.world['repo'] = 'synthetic-owner/synthetic-other'
        j.save_world()
        for turn in (PREVIEW, YES, {'tool': ['progress', '--spec', '900'], 'progress': ['building'] * 5}):
            result = j.tool(turn)
            self.assertEqual(result.returncode, 5, (turn['tool'], result.stdout + result.stderr))
            self.assertIn(REPO, result.stdout)
        self.assertEqual(j.spawns() + j.logged(), [])

    def test_the_demo_repository_is_created_once_and_read_back(self):
        j = Journey(self)
        j.replay(until='connect')
        self.assertEqual(j.gh_creates(), [['repo', 'view'], ['repo', 'create'], ['repo', 'view']],
                         'checked absent, created once, read back')
        made = json.loads(j.repos.read_text())['repos']
        self.assertEqual((list(made), made[REPO.lower()]['private']), ([REPO.lower()], True))
        preview = next(r for a, r in j.calls if a[0] == 'create-repo' and '--yes' not in a)
        for words in ('private', REPO, 'your gh identity'):
            self.assertIn(words, preview.stdout)
        again = j.helper(['create-repo', '--repo', REPO, '--yes'])
        self.assertEqual(again.returncode, 0, again.stdout)
        self.assertEqual([c[1] for c in j.gh_creates()].count('create'), 1, 'a repeat only reads')

    def test_a_lost_create_is_read_before_any_retry(self):
        for create, fails, outcomes, creates in (
            ('lost', 0, (5, 5), 1),
            ('lost', 2, (6, 6, 5), 1),
            ('ok', 2, (6, 6, 0), 1),
            ('fail', 0, (5, 0), 2),
        ):
            with self.subTest(create=create, fails=fails):
                j = Journey(self)
                j.repos.write_text(github(create=create, fail_after_create=fails))
                for index, code in enumerate(outcomes):
                    if index and create == 'fail':
                        state = json.loads(j.repos.read_text())
                        j.repos.write_text(json.dumps(dict(state, create='ok')))
                    result = j.helper(YES_DEMO)
                    self.assertEqual(result.returncode, code, result.stdout)
                    if code == 6:
                        message = 'is uncertain' if index == 0 else 'Could not read whether'
                        self.assertIn(message, result.stdout)
                    if create == 'lost' and code == 5:
                        self.assertIn('no create reply', result.stdout)
                self.assertEqual([c[1] for c in j.gh_creates()].count('create'), creates)
                writes = [call for call in json.loads(j.repos.read_text())['log'] if call[0] != 'GET']
                self.assertEqual(writes, [['POST', 'user/repos'], *(SEED_WRITES if outcomes[-1] == 0 else [])])

    def test_an_existing_or_public_repository_is_never_taken_as_the_demo(self):
        j = Journey(self)
        j.repos.write_text(github([demo_repository(visibility='public')]))
        self.assertEqual(j.helper(['create-repo', '--repo', REPO]).returncode, 12)
        result = j.helper(['create-repo', '--repo', REPO, '--yes'])
        self.assertEqual(result.returncode, 5, result.stdout)
        self.assertIn('already exists', result.stdout)
        self.assertNotIn(['repo', 'create'], j.gh_creates())

    def test_a_busy_state_file_is_refused(self):
        j = Journey(self)
        j.replay(until='launch')
        with open(str(j.state) + '.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            busy = j.tool(YES)
        self.assertEqual(busy.returncode, 7, busy.stdout + busy.stderr)
        self.assertEqual(j.spawns() + j.logged(), [])



INIT = ROOT / 'tools/install/setup/init.py'
YES_DEMO = ['create-repo', '--repo', REPO, '--yes']
SEED_WRITES = [['POST', 'graphql createCommitOnBranch %s %s' % (REPO, path)]
               for path in ('tests/test_check.py', '.github/workflows/check.yml')]


class DemoToInit(unittest.TestCase):
    """#1074: the default demo path, from create-repo into real init, on ONE
    shared synthetic GitHub world (fake_gh.py over init's own recording fake).
    Earlier cases replaced init's result with a written setup store, so they
    never saw that a created demo had no default branch for init to propose on."""

    def init(self, j, *args):
        """Real init (tools/install/setup/init.py, as the installed CLI runs it) on the same world."""
        argv = [sys.executable, '-I', str(INIT), '--repository', REPO, '--state-dir', str(j.setup_dir), '--json', *args]
        result = subprocess.run(argv, env=j.env(), capture_output=True, text=True, timeout=120)
        return result.returncode, json.loads(result.stdout)

    def world(self, j):
        return json.loads(j.repos.read_text())

    def writes(self, j):
        return [call for call in self.world(j)['log'] if call[0] != 'GET']

    def test_signed_out_demo_creation_refuses_with_a_sign_in_pointer(self):
        # Catches #1096 F2: the real demo command reaching repo creation before
        # GitHub sign-in, then failing with no usable onboarding next step.
        # Earlier demo cases always supplied a signed-in synthetic user.
        j = Journey(self)
        j.repos.write_text(github(signed_out=True))
        before = self.world(j)['repos']
        preview = j.helper(['create-repo', '--repo', REPO])
        self.assertEqual(preview.returncode, 12, preview.stdout)
        result = j.helper(YES_DEMO)
        self.assertEqual(result.returncode, 5, result.stdout)
        for words in ('GitHub', 'sign-in', 'github_login.py sign-in', 'nothing created'):
            self.assertIn(words, result.stdout)
        self.assertEqual((self.world(j)['repos'], self.writes(j)), (before, []))
        self.assertNotIn(['repo', 'create'], j.gh_creates(), 'no creation attempted while signed out')
        self.assertFalse(j.state.exists(), 'no pending creation is saved for a refused sign-in')
        # Once sign-in is available, the same demo can be created and read
        # back; the refusal neither creates nor strands an operation.
        world = self.world(j)
        world['signed_out'] = False
        j.repos.write_text(json.dumps(world))
        created = j.helper(YES_DEMO)
        self.assertEqual(created.returncode, 0, created.stdout)
        self.assertIn('Created and read back', created.stdout)
        self.assertEqual(self.writes(j), [['POST', 'user/repos'], *SEED_WRITES])

    # Catches: the default demo created empty, so init's mandatory brain
    # proposal finds no default-branch ref and stops uncertain (the #1074 bug).
    def test_a_created_demo_carries_on_into_init_s_brain_proposal(self):
        j = Journey(self)
        j.replay(until='connect')
        created = self.world(j)['repos'][REPO.lower()]
        self.assertEqual(created['private'], True)
        code, preview = self.init(j)
        self.assertEqual((code, preview['outcome']), (0, 'proposed'), preview)
        code, applied = self.init(j, '--yes', '--operation', preview['operation_id'])
        self.assertEqual((code, applied['outcome'], applied['reason_code']), (0, 'applied', 'brain_proposed'), applied)
        self.assertEqual(applied['pull_requests'], [{'repository': REPO, 'number': 1, 'visible': True, 'state': 'open'}])
        demo = self.world(j)['repos'][REPO.lower()]
        self.assertEqual([(p['head'], p['base']) for p in demo['pulls']], [('openwiz/brain', 'main')])
        self.assertEqual(demo['branches']['main'], created['branches']['main'],
                         'init only proposes; the created default branch is unchanged')
        self.assertEqual([c for c in self.writes(j) if c == ['POST', 'user/repos']], [['POST', 'user/repos']],
                         'one repository, created once')

    # Catches: a yes given to a preview that never said the repository gets
    # an initial README commit on its default branch, or a preview that writes.
    def test_the_preview_discloses_the_initial_commit_and_writes_nothing(self):
        j = Journey(self)
        preview = j.helper(['create-repo', '--repo', REPO])
        self.assertEqual(preview.returncode, 12, preview.stdout)
        for words in ('private', REPO, 'README.md', 'initial commit', 'default branch',
                      'tests/test_check.py', '.github/workflows/check.yml'):
            self.assertIn(words, preview.stdout)
        self.assertEqual((self.world(j)['repos'], self.writes(j)), ({}, []))

    # Catches: a created repository reported complete (and init started) while
    # its default branch or commit could not be read, or a retry that creates
    # a second repository or pushes its own seed commit.
    def test_an_unread_or_missing_default_branch_is_never_created(self):
        ref = 'repos/%s/git/ref/heads/main' % REPO
        for name, faults, first in (('ref read lost', [{'method': 'GET', 'path': ref, 'mode': 'drop', 'times': 1}], 6),
                                    ('ref read refused', [{'method': 'GET', 'path': ref, 'mode': 500, 'times': 1}], 6)):
            with self.subTest(name):
                j = Journey(self)
                j.repos.write_text(github(faults=faults))
                result = j.helper(YES_DEMO)
                self.assertEqual(result.returncode, first, result.stdout)
                self.assertNotIn('Created', result.stdout)
                again = j.helper(YES_DEMO)
                self.assertEqual(again.returncode, 0, again.stdout)
                self.assertIn('Created and read back', again.stdout)
                self.assertEqual(self.writes(j), [['POST', 'user/repos'], *SEED_WRITES],
                                 'one create and two disclosed seed commits')

    # Catches: an onboarding whose own repository exists without a default
    # branch (an interrupted or earlier empty create) being reported created,
    # retried, or seeded by a separate push.
    def test_its_own_repository_without_a_default_branch_stays_unresolved(self):
        for state, code in (('pending', 6), ('uncertain', 6), ('created', 5)):
            with self.subTest(state):
                j = Journey(self)
                j.repos.write_text(github([demo_repository()]))
                j.state.write_text(json.dumps({'created': {'repo': REPO, 'state': state}}))
                j.state.chmod(0o600)
                before = self.world(j)['repos']
                for _ in range(2):
                    result = j.helper(YES_DEMO)
                    self.assertEqual(result.returncode, code, result.stdout)
                    self.assertIn('default branch', result.stdout)
                    self.assertNotIn('Created and read back', result.stdout)
                self.assertEqual(self.world(j)['repos'], before, 'nothing created, seeded or pushed')
                self.assertEqual(self.writes(j), [])
                if state != 'created':
                    self.assertNotEqual(json.loads(j.state.read_text())['created']['state'], 'created')

    # Catches: someone else's repository, private or public, taken as the demo
    # or written to, and a repeat that rewrites the owner's later work.
    def test_existing_repositories_and_owner_work_are_never_written(self):
        owned = {'main': {'README.md': 'Owner work.\n', 'game.py': 'print(1)\n'}}
        for visibility in ('private', 'public'):
            with self.subTest(visibility):
                j = Journey(self)
                j.repos.write_text(github([demo_repository(visibility=visibility, branches=owned)]))
                before = self.world(j)['repos']
                result = j.helper(YES_DEMO)
                self.assertEqual(result.returncode, 5, result.stdout)
                self.assertIn('already exists', result.stdout)
                self.assertEqual((self.world(j)['repos'], self.writes(j)), (before, []))
        j = Journey(self)
        self.assertEqual(j.helper(YES_DEMO).returncode, 0, j.calls[-1][1].stdout)
        world = self.world(j)
        world['repos'][REPO.lower()]['branches'].setdefault('main', {})['game.py'] = 'print(1)\n'  # the owner's later commit
        j.repos.write_text(json.dumps(world))
        again = j.helper(YES_DEMO)
        self.assertEqual(again.returncode, 0, again.stdout)
        self.assertEqual(self.world(j)['repos'], world['repos'], 'a repeat only reads')
        self.assertEqual(self.writes(j), [['POST', 'user/repos'], *SEED_WRITES])

    def test_git_helper_ignores_host_pre_push_hook(self):
        with tempfile.TemporaryDirectory(prefix='onboard-hook-') as raw:
            root = Path(raw)
            hooks = root / 'hooks'
            hooks.mkdir()
            hook = hooks / 'pre-push'
            hook.write_text('#!/bin/sh\necho blocked-by-host-hook >&2\nexit 1\n')
            hook.chmod(0o755)
            gitconfig = root / 'gitconfig'
            gitconfig.write_text('[core]\n\thooksPath = %s\n[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /nonexistent\n' % hooks)
            overrides = {
                'GIT_CONFIG_GLOBAL': str(gitconfig),
                'GIT_CONFIG_COUNT': '2',
                'GIT_CONFIG_KEY_0': 'core.hooksPath',
                'GIT_CONFIG_VALUE_0': str(hooks),
                'GIT_CONFIG_KEY_1': 'commit.gpgsign',
                'GIT_CONFIG_VALUE_1': 'true',
            }
            prior = {k: os.environ.get(k) for k in overrides}
            os.environ.update(overrides)
            try:
                j = Journey(self)
                j.origin_write({'probe.txt': 'ok\n'})
                pushed = j.git('--git-dir', str(j.origin), 'show', 'main:probe.txt').stdout
                self.assertEqual(pushed, b'ok\n')
            finally:
                for k, v in prior.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_git_helper_keeps_caller_repository_untouched(self):
        def snapshot(root):
            return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob('*')) if p.is_file()}

        with tempfile.TemporaryDirectory(prefix='onboard-caller-') as raw:
            caller = Path(raw) / 'caller'
            caller.mkdir()
            base = ['git', '-c', 'core.hooksPath=' + os.devnull, '-c', 'user.name=Synthetic',
                    '-c', 'user.email=synthetic@example.invalid']
            clean = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
            clean.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
            subprocess.run([*base, 'init', '-q', '-b', 'main', str(caller)], check=True, capture_output=True, env=clean)
            (caller / 'existing.txt').write_text('staged by the caller\n')
            subprocess.run([*base, '-C', str(caller), 'add', 'existing.txt'], check=True, capture_output=True, env=clean)
            git_dir = caller / '.git'
            variants = {
                'GIT_INDEX_FILE': {'GIT_INDEX_FILE': str(git_dir / 'index')},
                'GIT_DIR': {'GIT_DIR': str(git_dir)},
                'GIT_WORK_TREE': {'GIT_WORK_TREE': str(caller)},
                'GIT_OBJECT_DIRECTORY': {'GIT_OBJECT_DIRECTORY': str(git_dir / 'objects')},
                'GIT_COMMON_DIR': {'GIT_COMMON_DIR': str(git_dir)},
            }
            for name, overrides in variants.items():
                with self.subTest(variable=name):
                    before = snapshot(caller)
                    pushed = None
                    with mock.patch.dict(os.environ, overrides):
                        try:
                            j = Journey(self)
                            j.origin_write({'probe.txt': 'ok\n'})
                        except subprocess.CalledProcessError as error:
                            pushed = error
                    self.assertEqual(snapshot(caller), before, '%s let the fixture write the caller repository' % name)
                    self.assertIsNone(pushed, '%s broke the fixture git call' % name)
                    tree = j.git('--git-dir', str(j.origin), 'ls-tree', '--name-only', 'main').stdout
                    self.assertEqual(tree, b'README.md\nprobe.txt\n', name)
            staged = subprocess.run([*base, '-C', str(caller), 'ls-files', '--stage'],
                                    check=True, capture_output=True, env=clean).stdout
            self.assertEqual(staged.split(b'\t')[-1], b'existing.txt\n')
            self.assertEqual(staged.count(b'\n'), 1)


def journey_jobs():
    raw = os.environ.get('JOURNEY_JOBS')
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    quota = None
    try:
        parts = Path('/sys/fs/cgroup/cpu.max').read_text().split()
        if len(parts) == 2 and parts[0] != 'max':
            quota = max(1, int(parts[0]) // int(parts[1]))
    except (OSError, ValueError, ZeroDivisionError):
        pass
    avail = len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else (os.cpu_count() or 1)
    return max(1, min(4, min(avail, quota) if quota is not None else avail))


def journey_plan(module=None):
    ids = []
    def collect(suite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                collect(item)
            else:
                ids.append('.'.join(item.id().split('.')[-2:]))
    collect(unittest.defaultTestLoader.loadTestsFromModule(module or sys.modules[__name__]))
    return ids


def prioritize_journey_plan(ids):
    heaviest = (
        'Launch.test_every_builder_profile_the_fleet_can_use_is_the_users_choice',
        'Launch.test_the_yes_binds_the_preview_the_user_saw',
    )
    rank = {tid: i for i, tid in enumerate(heaviest)}
    return sorted(ids, key=lambda tid: (0 if tid in rank else 1 if tid.startswith('Launch.') else 2, rank.get(tid, 0)))


@contextlib.contextmanager
def build_journey_templates():
    class _TemplateCase:
        def __init__(self):
            self.cleanups = []

        def addCleanup(self, fn, *args):
            self.cleanups.append((fn, args))

        def cleanup(self):
            for fn, args in reversed(self.cleanups):
                fn(*args)

    with tempfile.TemporaryDirectory(prefix='onboard-template-') as raw:
        root = Path(raw)
        base_dir = root / 'base'
        launch_dir = root / 'launch'
        base_dir.mkdir()
        launch_dir.mkdir()
        holder = _TemplateCase()
        saved = {k: os.environ.pop(k, None) for k in ('ONBOARD_BASE_TEMPLATE', 'ONBOARD_LAUNCH_TEMPLATE')}
        try:
            j = Journey(holder)
            shutil.copytree(j.origin, base_dir / 'origin.git')
            shutil.copytree(j.dir / '.git', base_dir / '.git')
            (base_dir / 'origin_url.txt').write_text(str(j.origin))
            j.replay(until='launch')
            shutil.copy2(j.state, launch_dir / 'onboard.json')
            for name in ('world.json', 'repos.json', 'gh.log', 'gh-create.log'):
                src = j.dir / name
                if src.is_file():
                    shutil.copy2(src, launch_dir / name)
            shutil.copy2(j.setup_dir / 'setup/state.json', launch_dir / 'setup_state.json')
            meta = {
                'setup_dir': str(j.setup_dir),
                'spec': j.spec,
                'tickets': j.tickets,
                'approval': j.approval,
                'calls': [
                    {'args': args, 'returncode': proc.returncode, 'stdout': proc.stdout, 'stderr': proc.stderr}
                    for args, proc in j.calls
                ],
            }
            (launch_dir / 'meta.json').write_text(json.dumps(meta))
        finally:
            holder.cleanup()
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v
        yield {'ONBOARD_BASE_TEMPLATE': str(base_dir), 'ONBOARD_LAUNCH_TEMPLATE': str(launch_dir)}


def run_journey_parallel(plan=None, runner=None, jobs=None, timeout=180, stream=None):
    ids = list(journey_plan() if plan is None else plan)
    if not ids or len(set(ids)) != len(ids):
        return 1
    ordered = prioritize_journey_plan(ids)
    out = sys.stderr if stream is None else stream
    workers = max(1, min(len(ids), journey_jobs() if jobs is None else jobs))
    template_ctx = build_journey_templates() if runner is None else contextlib.nullcontext({})
    with template_ctx as template_env:
        env = {**os.environ, **template_env, 'JOURNEY_SERIAL': '1'}
        run_one = runner or (lambda tid: subprocess.run(
            [sys.executable, '-I', str(Path(__file__).resolve()), tid],
            env=env, capture_output=True, text=True, timeout=timeout,
        ))
        completed, failures = {}, []
        def execute(tid):
            try:
                res = run_one(tid)
            except subprocess.TimeoutExpired as err:
                return tid, False, f'TIMEOUT {tid}: {err}\n'
            output = (res.stdout or '') + (res.stderr or '')
            ok = (res.returncode == 0 and bool(re.search(r'^Ran 1 test in ', output, re.M))
                  and bool(re.search(r'^OK$', output, re.M)))
            return tid, ok, output
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for tid, ok, output in pool.map(execute, ordered):
                completed[tid] = ok
                if not ok:
                    failures.append((tid, output))
    if len(completed) != len(ids) or failures:
        for tid, output in failures:
            out.write(f'FAIL: {tid}\n{output}\n')
        return 1
    out.write(f'Ran {len(ids)} tests in parallel ({workers} workers)\n\nOK\n')
    return 0


class ParallelRunner(unittest.TestCase):

    def test_parallel_plan_covers_every_test_method_once(self):
        expected = []
        def walk(suite):
            for item in suite:
                if isinstance(item, unittest.TestSuite):
                    walk(item)
                else:
                    expected.append('.'.join(item.id().split('.')[-2:]))
        walk(unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]))
        plan = journey_plan()
        self.assertEqual(len(plan), len(set(plan)))
        self.assertEqual(plan, expected)
        self.assertGreaterEqual(len(plan), 34)

    def test_parallel_run_fails_closed_on_worker_failure_or_early_exit(self):
        ok = lambda tid: subprocess.CompletedProcess([tid], 0, '', '.\nRan 1 test in 0.01s\n\nOK\n')
        buf = io.StringIO()
        self.assertEqual(run_journey_parallel(['A.test_a', 'B.test_b'], runner=ok, jobs=2, stream=buf), 0)
        self.assertIn('OK', buf.getvalue())

        for label, bad, needle in [
            ('failure', lambda tid: subprocess.CompletedProcess([tid], 1, '', 'FAIL: planted\n') if tid == 'B.test_b' else ok(tid), 'FAIL: planted'),
            ('early-exit', lambda tid: subprocess.CompletedProcess([tid], 0, '', '') if tid == 'B.test_b' else ok(tid), 'FAIL: B.test_b'),
            ('timeout', lambda tid: (_ for _ in ()).throw(subprocess.TimeoutExpired([tid], 1)) if tid == 'B.test_b' else ok(tid), 'TIMEOUT B.test_b'),
        ]:
            with self.subTest(case=label):
                out = io.StringIO()
                self.assertEqual(run_journey_parallel(['A.test_a', 'B.test_b'], runner=bad, jobs=2, stream=out), 1)
                self.assertIn(needle, out.getvalue())

    def test_fake_gh_dispatches_in_process_without_execv(self):
        j = Journey(self)
        j.repos.write_text(github([demo_repository()]))
        if not any(ch.isspace() for ch in sys.executable):
            first_line = (j.dir / 'bin/gh').read_text().splitlines()[0]
            self.assertTrue(first_line.startswith('#!' + sys.executable), first_line)
        fake_gh = module('onboard_fake_gh_under_test', FAKE_GH)
        env = j.env()
        cases = (
            ('fleet', ['repo', 'view', '--json', 'nameWithOwner', '--jq', '.nameWithOwner'], 0, REPO),
            ('install', ['api', 'user', '--jq', '.login'], 0, 'synthetic-owner'),
            ('init', ['api', '--include', '-X', 'GET', 'repos/' + REPO], 0, '"full_name"'),
        )
        for name, argv, expected_rc, needle in cases:
            with self.subTest(dispatch=name):
                buf = io.StringIO()
                with mock.patch.dict(os.environ, env, clear=False), \
                        mock.patch('os.execv', side_effect=AssertionError('must not execv')), \
                        mock.patch('subprocess.run', side_effect=AssertionError('must not spawn subprocess')), \
                        mock.patch('sys.stdout', buf):
                    rc = fake_gh.main(argv)
                self.assertEqual(rc, expected_rc)
                self.assertIn(needle, buf.getvalue())

    def test_parallel_runner_shares_prelaunch_template_and_prioritizes_launch(self):
        self.assertTrue(hasattr(sys.modules[__name__], 'prioritize_journey_plan'))
        self.assertTrue(hasattr(sys.modules[__name__], 'build_journey_templates'))
        ordered = prioritize_journey_plan(['DemoToInit.test_a', 'Launch.test_b', 'SetupCarry.test_c'])
        self.assertEqual(ordered[0], 'Launch.test_b')
        self.assertEqual(sorted(ordered), ['DemoToInit.test_a', 'Launch.test_b', 'SetupCarry.test_c'])
        with build_journey_templates() as template_env:
            with mock.patch.dict(os.environ, template_env, clear=False), \
                    mock.patch.object(Journey, 'git', side_effect=AssertionError('must use base template')), \
                    mock.patch.object(Journey, 'helper', side_effect=AssertionError('must use prelaunch template')):
                cloned = Journey(self)
                cloned.replay(until='launch')
            self.assertEqual(cloned.spec, 900)
            self.assertEqual(len(cloned.tickets), 5)
            self.assertIsNotNone(cloned.approval)
            self.assertEqual(
                json.loads(cloned.state.read_text())['setup']['setup_state'],
                str(cloned.setup_dir),
            )
            self.assertIn(str(cloned.origin), (cloned.dir / '.git/config').read_text())
            self.assertTrue((cloned.setup_dir / 'setup/state.json').is_file())
            nxt = cloned.helper(['next'])
            self.assertEqual(nxt.returncode, 0, nxt.stdout + nxt.stderr)
            self.assertIn(REPO, nxt.stdout)
            with mock.patch.dict(os.environ, {**template_env, 'GIT_DIR': str(cloned.dir / '.git')}, clear=False):
                calls = []
                orig_git = Journey.git
                def spy_git(inst, *args):
                    calls.append(args)
                    return orig_git(inst, *args)
                with mock.patch.object(Journey, 'git', spy_git):
                    Journey(self)
                self.assertGreater(len(calls), 0)


if __name__ == '__main__':
    if len(sys.argv) == 1 and os.environ.get('JOURNEY_SERIAL') != '1':
        sys.exit(run_journey_parallel())
    unittest.main()
