# WizSkills lock proof

Run this from a fresh OpenWiz checkout. The proof checks that the installer
gets the annotated patch release and that its installed tree and release
record agree with the approved pin.

```bash no-run: needs a fresh OpenWiz checkout and network access to fetch the tagged WizSkills release
python3 -I - <<'PY'
import json
from pathlib import Path
import subprocess

def run(*args):
    return subprocess.check_output(args, text=True, timeout=120).strip()

print(run("python3", "-I", "tools/wizskills/install.py"), flush=True)
tag = "refs/tags/v0.5.1"
commit = "603b7eb0a48f5e1411ddfd14efafba0f5b4a9396"
tree = "c1ca8f111f085e8a83fa373c8c8133aa6e1f3dd9"
git = ("git", "-C", ".wizskills")
actual = run(*git, "rev-parse", "HEAD")
assert actual == commit, f"installed commit {actual}, expected {commit}"
assert run(*git, "cat-file", "-t", tag) == "tag"
assert run(*git, "rev-parse", f"{tag}^{{commit}}") == commit
assert run(*git, "rev-parse", "HEAD^{tree}") == tree
record = json.loads(run(*git, "cat-file", "-p", tag).split("\n\n", 1)[1])
lock = {"version": "0.5.1", "commit": commit, "tree": tree}
assert record == {"schema": "openwiz.wizskills.release.v1", **lock}, record
assert json.loads(Path("wizskills.lock").read_text(encoding="utf-8")) == lock
print("Verified v0.5.1 annotated release record, installed commit, and tree.")
PY

```

Before the lock update, the installer exited successfully and the proof exited 1 at the installed-commit assertion.

```text
wizskills: installed: .wizskills
Traceback (most recent call last):
  File "<stdin>", line 14, in <module>
AssertionError: installed commit cf2abfe13020661b47c47adb71afa993caaf16bf, expected 603b7eb0a48f5e1411ddfd14efafba0f5b4a9396
```
