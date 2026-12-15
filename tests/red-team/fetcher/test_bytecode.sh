#!/bin/sh
set -eu

tracked_cache=$(git ls-files -- ':(glob)tests/red-team/fetcher/**/__pycache__/**' ':(glob)tests/red-team/market/**/__pycache__/**')
failed=0
if [ -n "$tracked_cache" ]; then
    printf '%s\n' 'FAIL: Python cache files are tracked.' "$tracked_cache"
    failed=1
fi

for copy in fetcher market; do
    cache="tests/red-team/$copy/__pycache__/synthetic.pyc"
    if git check-ignore --no-index -q -- "$cache"; then
        printf 'PASS: %s ignores Python cache files.\n' "$copy"
    else
        printf 'FAIL: %s allows staging Python cache files.\n' "$copy"
        failed=1
    fi
done

exit "$failed"
