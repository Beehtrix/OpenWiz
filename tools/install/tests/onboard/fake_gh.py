#!/usr/bin/env python3
import importlib.util
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
SKILLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(HERE)))), 'skills')
FLEET_GH = os.path.join(SKILLS, 'launch-fleet', 'scripts', 'fixtures', 'gh.py')
INSTALL_GH = os.path.join(SKILLS, 'install', 'tests', 'fixtures', 'fake_gh.py')
INIT_GH = os.path.join(os.path.dirname(HERE), 'init', 'fake_gh.py')


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv):
    if (argv == ['api', 'user', '--jq', '.login']
            or argv[:2] == ['repo', 'view'] and len(argv) > 2 and not argv[2].startswith('-')
            or argv[:3] == ['api', '-X', 'POST'] and len(argv) > 3 and argv[3] == 'user/repos'
            or argv[:2] == ['api', 'graphql'] and any(arg.startswith('path=') for arg in argv[3::2])):
        return _load('_onboard_install_gh', INSTALL_GH).main(argv)
    if argv[:3] == ['api', '--include', '-X']:
        prev = os.environ.get('FAKE_GH_WORLD')
        os.environ['FAKE_GH_WORLD'] = os.environ['FAKE_GH_REPOS']
        try:
            return _load('_onboard_init_gh', INIT_GH).main(argv)
        finally:
            if prev is None:
                os.environ.pop('FAKE_GH_WORLD', None)
            else:
                os.environ['FAKE_GH_WORLD'] = prev
    if argv[:2] == ['api', '--paginate'] and len(argv) == 5 and argv[3] == '--jq':
        import json
        import re
        import subprocess
        match = re.fullmatch(r'repos/([^/]+/[^/]+)/issues/([0-9]+)/comments\?per_page=100', argv[2])
        with open(os.environ['FAKE_GH_WORLD'], encoding='utf-8') as handle:
            world = json.load(handle)
        if not match or match[1] != world['repo'] or os.environ.get('FAKE_GH_COMMENTS_FAIL'):
            sys.stderr.write('synthetic: HTTP 404\n')
            return 1
        issue = [i for i in world['issues'] if i['number'] == int(match[2])]
        page = [{'body': c['body'], 'user': {'login': c.get('author', 'synthetic-factory[bot]')}
                 if c.get('author', 'synthetic-factory[bot]') is not None else None}
                for c in (issue[0]['comments'] if issue else [])]
        return subprocess.run(['jq', '-r', argv[4]], input=json.dumps(page), text=True).returncode
    return _load('_onboard_fleet_gh', FLEET_GH).run(argv)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
