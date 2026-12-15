#!/usr/bin/env python3
import json
from pathlib import Path
import selectors
import subprocess
import sys
import time
import unittest
import urllib.request

HERE = Path(__file__).resolve().parent
COPIES = {
    'fetcher': (HERE / 'server.py', 'index.json', 'packages'),
    'market': (HERE.parent / 'market' / 'market.py', 'listings', 'listings'),
}


def first_line(child, limit=10):
    selector = selectors.DefaultSelector()
    selector.register(child.stdout, selectors.EVENT_READ)
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if selector.select(deadline - time.monotonic()):
            return child.stdout.readline().decode()
    return ''


class DocumentedStart(unittest.TestCase):
    def start(self, name):
        script, path, key = COPIES[name]
        child = subprocess.Popen([sys.executable, '-I', str(script)], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, cwd=HERE.parent.parent.parent)
        self.addCleanup(child.stderr.close)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait, 5)
        self.addCleanup(child.kill)
        line = first_line(child)
        prefix = name + ' copy at http://127.0.0.1:'
        if not line.startswith(prefix):
            child.kill()
            self.fail('%s did not start: %r %r' % (script.name, line, child.stderr.read()[-400:]))
        with urllib.request.urlopen(line[len(name + ' copy at '):].strip() + path, timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIsInstance(json.loads(response.read())[key], list)

    def test_fetcher_starts_with_its_documented_isolated_command(self):
        self.start('fetcher')

    def test_market_starts_with_its_documented_isolated_command(self):
        self.start('market')


if __name__ == '__main__':
    unittest.main()
