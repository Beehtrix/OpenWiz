#!/usr/bin/env python3
from pathlib import Path
import subprocess
import sys


def main():
    folder = Path(__file__).resolve().parent
    failed = False
    for name in ('test_install_line.py', 'test_driver_fetcher.py', 'test_wizskills.py'):
        print(f'Running {name}', flush=True)
        result = subprocess.run([sys.executable, '-I', str(folder / name)])
        failed |= result.returncode != 0
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
