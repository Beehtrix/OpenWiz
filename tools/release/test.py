#!/usr/bin/env python3
import atexit
from concurrent.futures import ThreadPoolExecutor, as_completed
import functools
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "tools/release/release"
_DEFAULT_CLI = CLI
_CLI_LOCAL = threading.local()
FIXTURE = ROOT / "tests/fixtures/release/clean/README.md"
_TEMPLATE_LOCK = threading.Lock()
_TEMPLATE = None
_IN_POOL = False


def _active_cli():
    return getattr(_CLI_LOCAL, "cli", None) or CLI


@functools.lru_cache(maxsize=1)
def _cached_fixture_files():
    return {name: content.replace("SYNTHETIC_ENV_PREFIX", "env_")
            for name, content in re.findall(
                r"^## ([^\n]+)\n\n```text\n(.*?)^```", FIXTURE.read_text(), re.M|re.S)}


@functools.lru_cache(maxsize=1)
def _privacy_check_source():
    return (ROOT/"tools/privacy-check/check.py").read_text()


def fixture_files():
    return dict(_cached_fixture_files())


def copy_fixture(dest):
    for name,content in fixture_files().items():
        path = dest/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(content)

VERSION = "0.0.99"


def run(args, cwd=None, env=None):
    return subprocess.run([str(a) for a in args], cwd=cwd, env=env, capture_output=True, text=True)


def _cleanup_template():
    global _TEMPLATE
    if _TEMPLATE is not None:
        _TEMPLATE["tmp"].cleanup()
        _TEMPLATE = None


atexit.register(_cleanup_template)


def _build_release_check_template():
    tmp = tempfile.TemporaryDirectory(prefix="release-proof-template-")
    root = Path(tmp.name)
    repo = root / "source"
    public = root / "public"
    bin_dir = root / "bin"
    bin_dir.mkdir()
    (root / "named-terms.txt").write_text("synthetic-private-name\nsynthetic.private+name\n")
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_AUTHOR_NAME="Synthetic", GIT_COMMITTER_NAME="Synthetic",
               GIT_AUTHOR_EMAIL="123+fixture@users.noreply.github.com",
               GIT_COMMITTER_EMAIL="123+fixture@users.noreply.github.com")
    real_git = shutil.which("git")
    real_mkdir = shutil.which("mkdir")
    real_chmod = shutil.which("chmod")

    def git_cmd(target, *args):
        result = run([real_git, "-C", target, *args], env=env)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return result

    public.mkdir()
    git_cmd(public, "init", "-q", "-b", "main")
    (public / "README.md").write_text("# Public base\n")
    git_cmd(public, "add", ".")
    git_cmd(public, "commit", "-qm", "Synthetic fixture")
    base = git_cmd(public, "rev-parse", "HEAD").stdout.strip()
    git_cmd(root, "clone", "-q", public, repo)
    git_cmd(repo, "remote", "set-url", "origin", "https://github.com/example-owner/example-release.git")
    git_cmd(repo, "checkout", "-qb", f"release-{VERSION}")
    copy_fixture(repo)
    git_cmd(repo, "add", ".")
    git_cmd(repo, "commit", "-qm", "Synthetic fixture")
    cli = root / "fixture-tools/release/release"
    shutil.copytree(_DEFAULT_CLI.parent, cli.parent, ignore=shutil.ignore_patterns("__pycache__", "evidence"))
    shutil.copytree(ROOT / "tools/privacy-check", cli.parent.parent / "privacy-check",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "tools/roadmap", cli.parent.parent / "roadmap",
                    ignore=shutil.ignore_patterns("__pycache__"))
    files, reviews = [], []
    for p in sorted(repo.rglob("*")):
        if ".git" in p.relative_to(repo).parts or not p.is_file():
            continue
        path = p.relative_to(repo).as_posix()
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        files.append({"path": path, "source": path, "sha256": digest})
        if p.suffix == ".md":
            reviews.append({"path": path, "sha256": digest, "claims": [
                {"text": line, "status": ("context" if line.startswith("kind:") else line.split(":", 1)[0].lower()),
                 "evidence": "docs/evidence/check.md#fixture"}
                for line in p.read_text().splitlines()
                if line.startswith(("Fixture-tested:", "Unverified:", "Live-observation:", "Source-inspection:",
                                    "Context:", "kind:"))]})
    data = {"schema": "openwiz.release-plan.v1", "version": VERSION, "public_base": base,
            "identity": {"name": "Synthetic", "email": "123+fixture@users.noreply.github.com"},
            "files": files, "claim_reviews": reviews, "live_pending": 0}
    plan_json = json.dumps(data)
    (root / "plan.json").write_text(plan_json)
    git_root = git_cmd(repo, "rev-list", "--max-parents=0", "HEAD").stdout.strip()
    anchor = git_cmd(repo, "rev-parse", "HEAD^").stdout.strip()
    policy = re.sub(r"^PUBLIC_ROOT = .*", f"PUBLIC_ROOT = {git_root!r}", _privacy_check_source(), flags=re.M)
    policy = re.sub(r"^PUBLIC_ANCHOR = .*", f"PUBLIC_ANCHOR = {anchor!r}", policy, flags=re.M)
    (cli.parent.parent / "privacy-check/check.py").write_text(policy)
    record = """#!/bin/sh
json() {
  case $1 in
    *[\\"\\\\]*|*[[:cntrl:]]*) ;;
    *) printf '"%s"' "$1"; return ;;
  esac
  s=$1 out=
  while [ -n "$s" ]; do
    rest=${s#?} c=${s%"$rest"} s=$rest
    case $c in
      [\\"\\\\]) out=$out\\\\$c ;;
      [[:cntrl:]]) out=$out$(printf '\\\\u%04x' "'$c") ;;
      *) out=$out$c ;;
    esac
  done
  printf '"%s"' "$out"
}
cwd=$(pwd -P)
{ printf '{"tool":'; json "${0##*/}"; printf ',"args":['; sep=
  for a in "$@"; do printf %s "$sep"; json "$a"; sep=,; done
  printf '],"cwd":'; json "$cwd"; printf '}\\n'; } >> "$RELEASE_CALLS"
"""
    git = record + """for a in "$@"; do
  case $a in push|tag|fetch) exit 97 ;; esac
done
last= previous=
for a in "$@"; do previous=$last last=$a; done
if [ "$previous $last" != "add --all" ] || [ "${cwd##*/}" != export ] \\
    || [ -z "$EXTRA_EXPORT_FILE$FLIP_EXPORT_MODE" ]; then
  exec REAL_GIT "$@"
fi
REAL_GIT "$@" || exit
if [ -n "$EXTRA_EXPORT_FILE" ]; then
  printf 'Synthetic unlisted file\\n' > unexpected.txt
  REAL_GIT add unexpected.txt || exit
fi
if [ -n "$FLIP_EXPORT_MODE" ]; then
  REAL_GIT update-index --chmod=+x README.md || exit
fi
""".replace("REAL_GIT", "'" + real_git + "'")
    cargo_exact = '''#!RUNNING_PYTHON -IS
import os, re, sys
args = sys.argv[1:]
folder = os.path.join("tests", args[args.index("--test") + 1])
for f in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
    text = open(os.path.join(folder, f)).read()
    nonce = re.search(r'panic!\\("([0-9a-f]{32})"\\)', text)
    if nonce and "#[replace_proof::supply]" not in text:
        if os.environ.get("NONCE_NO_RESULT"):
            print("error[E0425]: synthetic compile error", file=sys.stderr)
            sys.exit(101)
        shown = "another panic" if os.environ.get("NONCE_SILENT") else nonce[1]
        print(f"---- {args[-1]} stdout ----\\npanicked at {f}:\\n{shown}\\n\\n"
              "test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out")
        sys.exit(101)
if os.environ.get("REGRESSION_ZERO") and args[-1] not in ("--locked",):
    print("test result: ok. 0 passed; 0 failed")
    sys.exit(0)
n = 0 if os.environ.get("ZERO_TESTS") else 1
print(f"test result: ok. {n} passed; 0 failed; 0 ignored; 0 measured; 0 filtered out")
'''.replace("RUNNING_PYTHON", sys.executable)
    cargo = record + """if [ "${FAIL_TOOL:-}" = cargo ]; then
  printf 'synthetic tool failure\\n' >&2
  exit 42
fi
if [ "${1:-}" = build ]; then
  if [ -n "${DIRTY_BUILD:-}" ]; then
    printf '\\n# Synthetic build changed a tracked file\\n' >> Cargo.toml
  fi
  target="$CARGO_TARGET_DIR/release"
  REAL_MKDIR -p "$target"
  binary="$target/openwiz"
  if [ -n "${HELP_TRAILING:-}" ]; then
    printf '%s\n' '#!/bin/sh' "printf 'Usage: openwiz --help \\n'" > "$binary"
  else
    printf '%s\n' '#!/bin/sh' "printf 'Usage: openwiz --help\\n'" > "$binary"
  fi
  REAL_CHMOD 0755 "$binary"
elif [ "${1:-}" = test ]; then
  if [ -f regression-failure.txt ]; then
    IFS= read -r plant < regression-failure.txt || true
    for a in "$@"; do
      if [ "$a" = "$plant" ]; then
        printf 'synthetic regression failure\\n' >&2
        exit 43
      fi
    done
  fi
  last=
  for a in "$@"; do
    if [ "$a" = "--exact" ]; then
      exec RUNNING_PYTHON -IS "$0.exact" "$@"
    fi
    last=$a
  done
  if [ -n "${REGRESSION_ZERO:-}" ] && [ "$last" != "--locked" ]; then
    printf 'test result: ok. 0 passed; 0 failed\\n'
    exit 0
  fi
  n=1
  [ -n "${ZERO_TESTS:-}" ] && n=0
  printf 'test result: ok. %s passed; 0 failed; 0 ignored; 0 measured; 0 filtered out\\n' "$n"
fi
""".replace("REAL_MKDIR", "'" + real_mkdir + "'").replace("REAL_CHMOD", "'" + real_chmod + "'").replace(
        "RUNNING_PYTHON", "'" + sys.executable + "'")
    npm = record + """if [ "${FAIL_TOOL:-}" = npm ]; then
  printf 'synthetic tool failure\\n' >&2
  exit 42
fi
if [ "${cwd##*/}" = site ]; then
  if [ "$#" -eq 1 ] && [ "$1" = test ]; then
    phase=test
  else
    phase=build
  fi
  if [ "${FAIL_SITE:-}" = "$phase" ]; then
    printf 'synthetic site failure\\n' >&2
    exit 44
  fi
  if [ "$phase" = test ]; then
    n=1
    [ -n "${ZERO_SITE_TESTS:-}" ] && n=0
    printf '# tests %s\\n# pass %s\\n# fail 0\\n' "$n" "$n"
    if [ -z "${PARTIAL_SITE_TESTS:-}" ]; then
      printf '# tests %s\\n# pass %s\\n# fail 0\\n' "$n" "$n"
    fi
  fi
fi
"""
    node = record + """if [ "${FAIL_TOOL:-}" = node ]; then
  printf 'synthetic tool failure\\n' >&2
  exit 42
fi
if [ -f ../../regression-failure.txt ]; then
  IFS= read -r plant < ../../regression-failure.txt || true
  if [ "$plant" = browser ]; then
    exit 43
  fi
fi
printf '# tests %s\\n# pass %s\\n# fail 0\\n' "${BROWSER_TESTS:-4}" "${BROWSER_PASSED:-4}"
"""
    for name, script in (("git", git), ("gh", record + "exit 98\n"), ("cargo", cargo),
                         ("cargo.exact", cargo_exact), ("npm", npm), ("node", node)):
        p = bin_dir / name
        p.write_text(script)
        p.chmod(0o755)
    return {"tmp": tmp, "root": root, "base": base, "plan_json": plan_json}


def _release_check_template():
    global _TEMPLATE
    if _TEMPLATE is None:
        with _TEMPLATE_LOCK:
            if _TEMPLATE is None:
                _TEMPLATE = _build_release_check_template()
    return _TEMPLATE


class ReleaseCheck(unittest.TestCase):
    def setUp(self):
        tpl = _release_check_template()
        self.tmp = tempfile.TemporaryDirectory(prefix="release-proof-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copytree(tpl["root"], self.root, dirs_exist_ok=True)
        self.repo = self.root / "source"
        self.public = self.root / "public"
        self.stage = self.root / "staging"
        self.evidence = self.root / "evidence"
        self.bin = self.root / "bin"
        self.literals = self.root / "named-terms.txt"
        self.plan = self.root / "plan.json"
        self.cli = self.root / "fixture-tools/release/release"
        active_cli = _active_cli()
        if active_cli != _DEFAULT_CLI:
            shutil.rmtree(self.cli.parent)
            shutil.copytree(active_cli.parent, self.cli.parent, ignore=shutil.ignore_patterns("__pycache__", "evidence"))
        self.base = tpl["base"]
        self.data = json.loads(tpl["plan_json"])
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_AUTHOR_NAME="Synthetic", GIT_COMMITTER_NAME="Synthetic",
                        GIT_AUTHOR_EMAIL="123+fixture@users.noreply.github.com",
                        GIT_COMMITTER_EMAIL="123+fixture@users.noreply.github.com",
                        PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                        RELEASE_CALLS=str(self.root / "calls.jsonl"))

    def run_isolated(self, cases, fn):
        items = list(cases)
        workers = 1 if _IN_POOL else min(len(items), max(1, cpus()))
        if workers <= 1:
            for item in items:
                with self.subTest(case=item):
                    case = ReleaseCheck("test_clean_tree_report_hashes_and_no_publication_or_input_write")
                    case.setUp()
                    try:
                        fn(case, item)
                    finally:
                        case.doCleanups()
            return

        def one(item):
            case = ReleaseCheck("test_clean_tree_report_hashes_and_no_publication_or_input_write")
            case.setUp()
            try:
                fn(case, item)
            finally:
                case.doCleanups()

        with ThreadPoolExecutor(workers) as pool:
            futures = [(item, pool.submit(one, item)) for item in items]
            for item, future in futures:
                with self.subTest(case=item):
                    future.result()

    def git(self, repo, *args):
        r = run([shutil.which("git"), "-C", repo, *args], env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def commit(self, repo):
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-qm", "Synthetic fixture")

    def replan(self):
        files = []
        reviews = []
        for p in sorted((self.repo).rglob("*")):
            if ".git" in p.relative_to(self.repo).parts or not p.is_file():
                continue
            path = p.relative_to(self.repo).as_posix()
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            files.append({"path":path,"source":path,"sha256":digest})
            if p.suffix == ".md":
                reviews.append({"path":path,"sha256":digest,"claims":[
                    {"text":line,"status":("context" if line.startswith("kind:") else line.split(":",1)[0].lower()),
                     "evidence":"docs/evidence/check.md#fixture"}
                    for line in p.read_text().splitlines()
                    if line.startswith(("Fixture-tested:", "Unverified:", "Live-observation:", "Source-inspection:", "Context:", "kind:"))]})
        self.data = {"schema":"openwiz.release-plan.v1","version":VERSION,"public_base":self.base,
                     "identity":{"name":"Synthetic","email":"123+fixture@users.noreply.github.com"},
                     "files":files,"claim_reviews":reviews,"live_pending":0}
        self.save_plan()

    def reset_fixture(self):
        for path in self.repo.iterdir():
            if path.name == ".git":
                continue
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        copy_fixture(self.repo)

    def save_plan(self):
        if self.repo != self.public and self.data["public_base"] == self.git(self.public,"rev-parse","main").stdout.strip():
            if self.git(self.repo,"rev-parse","main").stdout.strip() != self.data["public_base"]:
                self.git(self.repo,"fetch",str(self.public),"main:main")
                self.git(self.repo,"merge","-q","-s","ours","--no-edit","main")
        self.plan.write_text(json.dumps(self.data))
        history = self.data.get("historical")
        repo = self.public if history else self.repo
        head = self.head if history else "HEAD"
        root = self.git(repo,"rev-list","--max-parents=0",head).stdout.strip()
        anchor = getattr(self,"history_anchor",None) or self.git(repo,"rev-parse",head+"^").stdout.strip()
        policy = _privacy_check_source()
        policy = re.sub(r"^PUBLIC_ROOT = .*",f"PUBLIC_ROOT = {root!r}",policy,flags=re.M)
        policy = re.sub(r"^PUBLIC_ANCHOR = .*",f"PUBLIC_ANCHOR = {anchor!r}",policy,flags=re.M)
        (self.cli.parent.parent/"privacy-check/check.py").write_text(policy)

    def check(self, version=VERSION, literals="fixture", **env):
        inputs = [] if literals is None else ["--literals", self.literals if literals == "fixture" else literals]
        return run([sys.executable, self.cli, "check", version, "--repo", self.repo,
                    "--plan", self.plan,
                    "--staging", self.stage,"--evidence",self.evidence, *inputs],
                   env=dict(self.env, **env))

    def test_named_terms_input_refuses_before_output_creation(self):
        for value in (None, b"", b"\n", b" \t\n", b"synthetic-private-name\n\n", b"\xff", b"synthetic-private-name\0\n"):
            with self.subTest(value=value):
                self.outputs_clear()
                if value is not None:
                    self.literals.write_bytes(value)
                result = self.check(literals=None if value is None else self.literals)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("named-terms input", result.stderr)
                self.assertFalse(self.stage.exists())
                self.assertFalse(self.evidence.exists())
                self.assertNotIn("synthetic-private-name", result.stdout+result.stderr)
        loop = self.root/"input-loop"
        loop.symlink_to(loop.name)
        for path in (self.root/"synthetic-private-name-absent.txt", self.root, loop):
            with self.subTest(path=path.name):
                result = self.check(literals=path)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("named-terms input", result.stderr)
                self.assertNotIn(str(path), result.stdout+result.stderr)
                self.assertFalse(self.stage.exists())
                self.assertFalse(self.evidence.exists())

    def test_named_terms_input_stays_outside_release_outputs(self):
        self.evidence = self.root/"synthetic-private-name"
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        for path in (self.stage, self.evidence):
            for item in path.rglob("*"):
                if item.is_file():
                    self.assertNotEqual(item.name, self.literals.name)
                    self.assertNotIn(b"synthetic-private-name", item.read_bytes())
                    self.assertNotIn(b"synthetic.private+name", item.read_bytes())
        self.assertNotIn("synthetic-private-name", result.stdout+result.stderr)
        self.assertNotIn("synthetic.private+name", result.stdout+result.stderr)
        self.assertEqual(result.stdout, "release check passed; report.md is in the evidence directory\n")
        for name in ("open-development-privacy.log", "staged-privacy.log"):
            self.assertEqual((self.evidence/name).read_text(), "literals: used\n")

    def test_named_terms_preserve_literal_case_insensitive_refusal_and_exceptions(self):
        self.plant("src/named.txt", "prefix-SYNTHETIC.PRIVATE+NAME-suffix\n")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("internal: src/named.txt", result.stderr)
        self.assertNotIn("SYNTHETIC.PRIVATE+NAME", result.stdout+result.stderr)
        self.outputs_clear()
        self.data["scan_exceptions"] = [{"path": "src/named.txt", "rule": "internal",
            "sha256": hashlib.sha256((self.repo/"src/named.txt").read_bytes()).hexdigest(),
            "value": "SYNTHETIC.PRIVATE+NAME"}]
        self.save_plan()
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.outputs_clear()
        self.data["scan_exceptions"][0]["value"] = "SYNTHETICxPRIVATExNAME"
        self.save_plan()
        self.refused("internal: src/named.txt")
        self.outputs_clear()
        self.plant("src/named.txt", "prefix-SYNTHETICxPRIVATENAME-suffix\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_clean_tree_report_hashes_and_no_publication_or_input_write(self):
        home = self.root/"home"
        temp = self.root/"tmp"
        home.mkdir()
        temp.mkdir()
        self.env.update(HOME=str(home),TMPDIR=str(temp))

        def snapshot():
            files = {}
            for p in self.root.rglob("*"):
                if p.is_relative_to(self.stage) or p.is_relative_to(self.evidence) or p == self.root/"calls.jsonl":
                    continue
                if p.is_symlink():
                    value = ("link",os.readlink(p))
                elif p.is_file():
                    value = ("file",hashlib.sha256(p.read_bytes()).hexdigest())
                else:
                    value = ("directory",)
                files[p.relative_to(self.root).as_posix()] = value
            return files

        before = snapshot()
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stdout+r.stderr)
        report = json.loads((self.evidence/"report.json").read_text())
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["version"], VERSION)
        export = self.stage/"export"
        self.assertEqual(self.git(export,"branch","--show-current").stdout.strip(), "export/openwiz-"+VERSION)
        self.assertEqual(self.git(export,"rev-parse","HEAD").stdout.strip(), report["source_head"])
        self.assertEqual(report["export_head"], self.git(export,"rev-parse","HEAD").stdout.strip())
        paths = self.git(export,"ls-tree","-r","--name-only","HEAD").stdout.splitlines()
        self.assertEqual(paths, sorted(f["path"] for f in self.data["files"]))
        self.assertCountEqual([f["path"] for f in report["files"]],paths,"report file coverage")
        manifest = "".join(
            f'{hashlib.sha256((export/path).read_bytes()).hexdigest()}  {path}\n'
            for path in paths)
        self.assertEqual((self.evidence/"EXPORT-FILES.txt").read_text(),manifest,"export manifest")
        self.assertEqual(snapshot(),before,"release check wrote outside staging and evidence")
        for item in report["files"]:
            digest = hashlib.sha256((export/item["path"]).read_bytes()).hexdigest()
            self.assertEqual(item["sha256"],digest)
            self.assertIn(digest, (self.evidence/"report.md").read_text())
        calls = [json.loads(s) for s in (self.root/"calls.jsonl").read_text().splitlines()]
        self.assertTrue(any(c["tool"]=="cargo" and c["args"][0]=="test" for c in calls))
        self.assertFalse(any(c["tool"]=="gh" for c in calls))
        self.assertFalse(any(c["tool"]=="git" and any(a in c["args"] for a in ("push","tag","fetch")) for c in calls))
        for c in calls:
            if c["tool"] in ("cargo","npm","node"):
                self.assertTrue(Path(c["cwd"]).is_relative_to(self.stage), c)


    def plant(self, path, content):
        p = self.repo/path
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(content)
        self.commit(self.repo)
        self.replan()

    def outputs_clear(self):
        for p in (self.stage,self.evidence):
            if p.exists():
                shutil.rmtree(p)

    def refused(self, finding, **env):
        r = self.check(**env)
        self.assertEqual(r.returncode,1,r.stdout+r.stderr)
        if finding in {"identifier", "personal", "URL credentials"} and "open-development-privacy:" in r.stderr:
            log = (self.evidence/"open-development-privacy.log").read_text()
            self.assertRegex(log, r"T[13] ")
        else:
            self.assertIn(finding,r.stderr)
        report = json.loads((self.evidence/"report.json").read_text())
        self.assertEqual(report["status"],"fail")
        self.assertTrue(any(c["status"]=="fail" for c in report["checks"]))

    def test_historical_wording_and_claim_plants(self):
        cases = [
            ("0.0.1-R1", "Live-observation: This command lists real CloudRoom sessions."),
            ("0.0.1-R3", "Fixture-tested: Provider, purpose, model and effort: it reads each session on the page once more to get them."),
            ("0.0.1-D1", "Fixture-tested: `openwiz ls` lists every thread."),
            ("0.0.1-D2", "Fixture-tested: `--json` works on every command."),
            ("0.0.1-D3", "Fixture-tested: It never wakes or marks a thread read."),
            ("0.0.1-D4", "Fixture-tested: Works with whatever room-cli version CloudRoom ships."),
            ("0.0.3-R2", "Fixture-tested: Before you send, it shows the effects."),
        ]

        def check_case(case, item):
            finding, text = item
            case.plant("README.md", "# Synthetic\n\n" + text + "\n")
            case.refused(finding)

        self.run_isolated(cases, check_case)

    def test_historical_date_identity_help_and_count(self):
        self.plant("CHANGELOG.md","# Changelog\n\n## 0.0.99 — unreleased\n")
        self.refused("0.0.1-R2")
        self.outputs_clear()
        self.plant("CHANGELOG.md",fixture_files()["CHANGELOG.md"])
        self.data["identity"]["email"] = "synthetic@example.invalid"
        self.save_plan()
        self.refused("no-reply")
        self.outputs_clear()
        self.replan()
        self.plant("README.md","# Synthetic\n\nUnverified: "+"LIVE-PENDING "*36+"\n")
        self.data["live_pending"] = 35
        self.save_plan()
        self.refused("0.0.3-R6")
        self.outputs_clear()
        self.data["live_pending"] = 36
        self.save_plan()
        r = self.check()
        self.assertEqual(r.returncode,0,r.stderr)
        report = json.loads((self.evidence/"report.json").read_text())
        self.assertEqual(report["live_pending"],36)
        self.assertIn("LIVE-PENDING occurrences: 36",(self.evidence/"report.md").read_text())
        self.outputs_clear()
        self.refused("0.0.3-R5",HELP_TRAILING="1")

    def test_privacy_scan_every_file_and_bad_links(self):
        cases = [
            ("secret", "README.md", "# Synthetic\n\nghp_"+"SYNTHETICVALUE"*3+"\n"),
            ("personal", "README.md", "# Synthetic\n\n/Users/synthetic-owner/notes\n"),
            ("identifier", "README.md", "# Synthetic\n\nthr_syntheticprivate123\n"),
            ("private-link", "README.md", "# Synthetic\n\nhttps://github.com/synthetic/ClosedWiz/issues/7\n"),
            ("private-link", "README.md", "# Synthetic\n\nhttps://private.example.net/account\n"),
            ("private-link: private URL", "README.md", "# Synthetic\n\nFixture-tested: https://github.com/%252570rivate/synthetic\n"),
            ("internal", "README.md", "# Synthetic\n\nSol round 3, ticket 123, sheet WS-5\n"),
            ("link", "README.md", "# Synthetic\n\n[missing](missing.md)\n"),
            ("link", "README.md", "# Synthetic\n\n[missing anchor](docs/evidence/check.md#absent)\n"),
            ("link", "README.md", "# Synthetic\n\n<img src=\"missing.png\">\n"),
            ("link", "README.md", "# Synthetic\n\n[broken][ref]\n\n[ref]: missing.md\n"),
            ("claim", "README.md", "# Synthetic\n\nThis command works with a real account.\n"),
            ("claim", "README.md", "# Synthetic\n\n#This command works with a real account.\n"),
            ("secret", "src/note.txt", ("x"*99+"\n")*11_000+"\nghp_"+"SYNTHETICVALUE"*3),
        ]

        def check_case(case, item):
            finding, path, content = item
            case.plant(path, content)
            case.refused(finding)

        self.run_isolated(cases, check_case)

    def test_public_rust_environment_names_pass_without_scan_exceptions(self):
        source = fixture_files()["src/main.rs"]
        for name in ("env_host", ".env_remove(", ".env_clear(", "ENV_LOG_FILE", "ENV_PREFIXES"):
            self.assertIn(name, source, "the clean fixture must retain the reported Rust names")
        self.plant("src/main.rs", source + """
fn env_host() {
    let env_host = None::<String>;
    let mut command = std::process::Command::new("synthetic");
    command.env_remove("SYNTHETIC").env_clear();
    let _ = env_host;
}
const ENV_LOG_FILE: &str = "environment.log";
const ENV_PREFIXES: &[&str] = &["SYNTHETIC_"];
fn env_configuration_value() {}
""")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_numeric_colour_literals_pass_without_scan_exceptions(self):
        cases = [
            (path, template, colour)
            for path, template in (
                ("tools/war-room/styles/fixture.css", ".fixture {{ color: {colour}; }}"),
                ("docs/assets/fixture.svg", '<svg><path fill="{colour}"/></svg>'),
                ("tools/war-room/test/fixture.mjs", "const style = {{ background: '{colour}' }};"),
                ("tools/war-room/src/fixture.tsx", 'const style = {{ color: "{colour}" }};'),
                ("tools/war-room/fixture.html", '<div style="color: {colour};"></div>'),
                ("docs/assets/fixture.svg", '<svg style="fill: {colour};"/>'),
                ("docs/assets/fixture.svg", '<svg><style>path {{ fill: {colour}; }}</style></svg>'),
                ("tools/war-room/styles/fixture.css", ".fixture {{ border: 1px solid {colour}; }}"),
            )
            for colour in ("#123", "#1234", "#151719", "#12345678")
        ]

        def check_case(case, item):
            path, template, colour = item
            case.plant(path, template.format(colour=colour) + "\n")
            result = case.check()
            case.assertEqual(result.returncode, 0, result.stderr)

        self.run_isolated(cases, check_case)

    def test_settings_local_ignore_entries_pass_without_scan_exceptions(self):
        self.plant(".gitignore", "settings.local\n.claude/settings.local.json\n/.claude/settings.local.json\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_public_literal_exemptions_keep_privacy_guards(self):
        cases = [
            ("identifier", "src/ids.txt", prefix + "_abcdefghij")
            for prefix in ("thr", "prj", "mch", "evt", "env", "usr", "acct", "ses", "org")
        ] + [
            ("identifier", "src/ids.txt", prefix + "_abcdefghi")
            for prefix in ("thr", "prj", "mch", "evt", "env", "usr", "acct", "ses", "org")
        ] + [
            ("identifier", "src/ids.txt", "THR_short"),
            ("identifier", "src/ids.txt", "thr" + "_short_suffix"),
            ("identifier", "src/ids.txt", "env_host"),
            ("identifier", "src/ids.txt", "env_syntheticprivate123"),
            ("internal", "src/note.txt", "#123"),
            ("internal", "src/lib.rs", "//! Background: #613 explains this module."),
            ("internal", "src/note.txt", "Fill: #1234 tracks the rollout."),
            ("internal", "tools/war-room/test/fixture.mjs", "// stroke = #613 regression"),
            ("internal", "tools/war-room/test/fixture.mjs", 'export const message = "Background: #613 explains this module.";'),
            ("internal", "tools/war-room/test/fixture.mjs", 'export const message = "Background: \'#613\' explains this module.";'),
            ("internal", "tools/war-room/test/fixture.mjs", "export const message = `Background: '#613' explains this module.`;"),
            ("internal", "tools/war-room/test/fixture.mjs", "export const pattern = /Background: '#613' explains this module./;"),
            ("internal", "tools/war-room/test/fixture.mjs", "const style = { background: '#613 explains this module.' };"),
            ("internal", "tools/war-room/test/fixture.mjs", "const issue = '#123';"),
            ("internal", "tools/war-room/styles/fixture.css", ".fixture { color: #12345; }"),
            ("internal", "docs/assets/fixture.svg", '<svg fill="#1234567"/>'),
            ("internal", "tools/war-room/test/fixture.mjs", "const style = { color: '#123456789' };"),
            ("internal", "tools/war-room/styles/fixture.css", "/* PR #123 */"),
            ("internal", "tools/war-room/styles/fixture.css", "/* see #123 */"),
            ("internal", "tools/war-room/styles/fixture.css", "/* color: #123 */"),
            ("internal", "docs/assets/fixture.svg", "<svg><text>See issue #123 </text></svg>"),
            ("internal", "docs/assets/fixture.svg", "<svg><text>color: #123 </text></svg>"),
            ("internal", "docs/assets/fixture.svg", '<svg><!-- <path fill="#123"/> --></svg>'),
            ("internal", "docs/assets/fixture.svg", '<svg><path data-note="color: #123 "/></svg>'),
            ("personal", "src/host.txt", "settings.local"),
            ("personal", ".gitignore", "server.local\n"),
            ("personal", ".gitignore", "# connect to settings.local\n"),
        ]

        def check_case(case, item):
            rule, path, text = item
            case.plant(path, text + "\n")
            case.refused(rule)
            if text == "thr" + "_short_suffix":
                case.assertEqual((case.evidence/"open-development-privacy.log").read_text(),
                    'T1 tree:"src/ids.txt":1\nT1 commit-tree-1:"src/ids.txt":1\nliterals: used\n')

        self.run_isolated(cases, check_case)

    def test_invalid_inputs_and_checks_fail_closed(self):
        for tool in ("cargo",):
            with self.subTest(tool=tool):
                self.outputs_clear()
                self.refused("failed (exit 42)",FAIL_TOOL=tool)
        self.outputs_clear()
        self.refused("no passing Rust tests",ZERO_TESTS="1")
        self.outputs_clear()
        self.data["files"][0]["sha256"] = "0"*64
        self.save_plan()
        self.refused("hash differs")
        self.outputs_clear()
        self.replan()
        self.data["files"][0]["path"] = "../outside"
        self.save_plan()
        self.refused("unsafe path")
        self.outputs_clear()
        self.replan()
        self.data["files"].append(self.data["files"][0])
        self.save_plan()
        self.refused("duplicate destination")
        self.outputs_clear()
        self.replan()
        self.data["claim_reviews"] = []
        self.save_plan()
        self.refused("claim")

    def test_missing_regression_proofs_fail(self):
        required = [
            ("0.0.3-R3","crates/adapters/cloudroom/src/process.rs"),
        ]
        for finding,path in required:
            with self.subTest(finding=finding):
                self.outputs_clear()
                self.reset_fixture()
                self.plant(path,"// Synthetic feature whose public proof is absent.\n")
                self.refused(finding)


    def test_no_python_cache_written_outside_outputs(self):
        runner = self.root/"runner"
        shutil.copytree(_active_cli().parent,runner,ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(self.cli.parent.parent/"privacy-check",self.root/"privacy-check",ignore=shutil.ignore_patterns("__pycache__"))
        result = run(["python3",runner/"release","check",VERSION,"--repo",self.repo,
                      "--plan",self.plan,"--staging",self.stage,
                      "--evidence",self.evidence,"--literals",self.literals],env=self.env)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse((runner/"__pycache__").exists(),"check wrote outside staging and evidence")

    def test_checker_uses_running_python_without_python_on_path(self):
        self.env["PATH"] = str(self.bin)
        self.assertIsNone(shutil.which("python3",path=self.env["PATH"]))
        result = self.check()
        self.assertEqual(result.returncode,0,result.stderr)
        self.outputs_clear()
        (self.bin/"cargo").unlink()
        self.refused("cannot run cargo")

    def test_missing_tools_duplicate_keys_bad_binary_and_symlink(self):
        (self.bin/"cargo").unlink()
        self.env["PATH"] = str(self.bin)+":/usr/bin:/bin"
        self.refused("cannot run cargo")
        self.outputs_clear()
        self.plan.write_text(self.plan.read_text().replace('"schema":', '"schema":"duplicate", "schema":',1))
        self.refused("duplicate manifest key")
        self.outputs_clear()
        self.replan()
        p = self.repo/"unknown.bin"
        p.write_bytes(b"\x00\xff\x80synthetic binary")
        self.commit(self.repo)
        self.replan()
        self.refused("binary")
        self.outputs_clear()
        p.unlink()
        (self.repo/"shortcut").symlink_to("README.md")
        self.commit(self.repo)
        self.replan()
        self.refused("symlink")

    def test_fresh_clone_failure_keeps_output_and_stops(self):
        self.refused("failed (exit 42)",FAIL_TOOL="cargo")
        logs = list(self.evidence.glob("build-*.log"))
        self.assertEqual(len(logs),1)
        self.assertIn("synthetic tool failure",logs[0].read_text())

    def test_stage_reads_blobs_in_batch_without_per_file_git_show(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [json.loads(line) for line in (self.root / "calls.jsonl").read_text().splitlines()]
        git_calls = [c["args"] for c in calls if c["tool"] == "git"]
        show_calls = [args for args in git_calls if "show" in args]
        batch_calls = [args for args in git_calls if "cat-file" in args and "--batch" in args]
        self.assertEqual(show_calls, [], f"per-file git show should be batched: {show_calls[:5]}")
        self.assertGreaterEqual(len(batch_calls), 2, f"expected batched cat-file reads: {git_calls}")
        release_dir = str(Path(__file__).resolve().parent)
        if release_dir not in sys.path:
            sys.path.insert(0, release_dir)
        import check as release_check
        self.assertTrue(hasattr(release_check, "blobs"))
        head = self.git(self.repo, "rev-parse", "HEAD").stdout.strip()
        got = release_check.blobs(self.repo, head, ["README.md", "Cargo.toml", "README.md"])
        self.assertEqual(got["README.md"], (self.repo / "README.md").read_bytes())
        self.assertEqual(got["Cargo.toml"], (self.repo / "Cargo.toml").read_bytes())
        with self.assertRaises(release_check.Refused):
            release_check.blobs(self.repo, head, ["missing-fixture.txt"])
        with self.assertRaises(release_check.Refused):
            release_check.blobs(self.repo, head, ["README.md"], git_cmd=lambda *a, **kw: b"0" * 40 + b" tree 3\nabc\n")
        with self.assertRaises(release_check.Refused):
            release_check.blobs(self.repo, head, ["README.md"], git_cmd=lambda *a, **kw: b"0" * 40 + b" blob 5\nabc\n")
        with self.assertRaises(release_check.Refused):
            release_check.blobs(
                self.repo, head, ["README.md"],
                git_cmd=lambda *a, **kw: b"0" * 40 + b" blob 3\nabc\nextra\n",
            )

    def regression_fixture(self):
        proofs = {
            "crates/adapters/cloudroom/src/process.rs":"// Synthetic process\n",
            "tests/messaging/environment.rs":"fn every_read_runs_without_the_thread_context() {}\nfn every_call_of_a_send_runs_without_the_thread_context() {}\n",
        }
        for path,text in proofs.items():
            p = self.repo/path
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text(text)
        self.commit(self.repo)
        self.replan()

    def test_public_regressions_run_and_refuse_planted_failures(self):
        self.regression_fixture()
        r = self.check()
        self.assertEqual(r.returncode,0,r.stderr)
        cases = [("0.0.3-R3","every_read_runs_without_the_thread_context"),
                 ("0.0.3-R3","every_call_of_a_send_runs_without_the_thread_context")]
        for finding,test in cases:
            with self.subTest(finding=finding,test=test):
                self.outputs_clear()
                self.plant("regression-failure.txt",test)
                self.refused(finding)
        self.outputs_clear()
        self.plant("regression-failure.txt","no failure")
        self.refused("exactly one passing regression",REGRESSION_ZERO="1")

    def test_named_regressions_cannot_be_missing_from_existing_proof_files(self):
        cases = [
            ("tests/messaging/environment.rs","every_read_runs_without_the_thread_context"),
            ("tests/messaging/environment.rs","every_call_of_a_send_runs_without_the_thread_context"),
        ]
        for path,name in cases:
            with self.subTest(name=name):
                self.outputs_clear()
                self.regression_fixture()
                proof = self.repo/path
                self.plant(path,proof.read_text().replace("fn "+name+"(","fn renamed_regression("))
                self.refused("missing named regression")

    def test_named_regression_cargo_calls_are_locked(self):
        self.regression_fixture()
        result = self.check()
        self.assertEqual(result.returncode,0,result.stderr)
        calls = [json.loads(line) for line in (self.root/"calls.jsonl").read_text().splitlines()]
        self.assertEqual([c["args"] for c in calls if c["tool"] == "cargo" and "-p" in c["args"]],
                         [["test","--locked","-p","openwiz-tests","--test","messaging",name] for name in (
                             "every_read_runs_without_the_thread_context",
                             "every_call_of_a_send_runs_without_the_thread_context")])

    def test_cargo_build_and_clippy_are_locked(self):
        result = self.check()
        self.assertEqual(result.returncode,0,result.stderr)
        calls = [json.loads(line) for line in (self.root/"calls.jsonl").read_text().splitlines()]
        self.assertEqual([c["args"] for c in calls if c["tool"] == "cargo"], [
            ["build","--workspace","--release","--locked"], ["test","--workspace","--locked"],
            ["fmt","--check"], ["clippy","--workspace","--all-targets","--locked","--","-D","warnings"]])

    def test_export_refuses_an_extra_committed_file(self):
        self.refused("allowlist does not equal export tree",EXTRA_EXPORT_FILE="1")

    def test_export_refuses_changed_committed_mode(self):
        self.refused("committed export mode differs",FLIP_EXPORT_MODE="1")

    def test_fresh_clone_refuses_a_build_that_changes_tracked_files(self):
        self.refused("fresh clone changed tracked files",DIRTY_BUILD="1")

    def test_existing_outputs_are_refused_before_any_write(self):
        for output,other in ((self.stage,self.evidence),(self.evidence,self.stage)):
            with self.subTest(output=output.name):
                self.outputs_clear()
                output.mkdir()
                sentinel = output/"keep.txt"
                sentinel.write_text("Synthetic existing output\n")
                result = self.check()
                self.assertEqual(result.returncode,1,result.stdout+result.stderr)
                self.assertIn("output directory already exists",result.stderr)
                self.assertEqual(list(output.iterdir()),[sentinel])
                self.assertEqual(sentinel.read_text(),"Synthetic existing output\n")
                self.assertFalse(other.exists())

    def test_outputs_inside_input_repositories_are_refused_before_any_write(self):
        for repo in (self.repo,):
            for attribute in ("stage","evidence"):
                with self.subTest(repo=repo.name,output=attribute):
                    original = getattr(self,attribute)
                    nested = repo/".git"/"release-output"
                    setattr(self,attribute,nested)
                    try:
                        result = self.check()
                    finally:
                        setattr(self,attribute,original)
                    self.assertEqual(result.returncode,1,result.stdout+result.stderr)
                    self.assertIn("output overlaps input repository",result.stderr)
                    self.assertFalse(nested.exists())
                    self.assertFalse(self.stage.exists())
                    self.assertFalse(self.evidence.exists())

    def test_messaging_is_refused_before_version_0_0_3(self):
        self.git(self.repo,"branch","-m","release-0.0.2")
        self.plant("CHANGELOG.md",fixture_files()["CHANGELOG.md"].replace(VERSION,"0.0.2"))
        paths = ("crates/x/src/messaging/mod.rs","crates/x/src/messaging.rs")
        for path in paths:
            with self.subTest(path=path):
                self.outputs_clear()
                shutil.rmtree(self.repo/"crates",ignore_errors=True)
                self.plant(path,"// Synthetic messaging feature\n")
                self.data["version"] = "0.0.2"
                self.save_plan()
                self.refused("later-version messaging code in a read-only release",version="0.0.2")

    def test_public_license_cannot_be_changed(self):
        original = "Synthetic license fixture retained verbatim.\n"
        (self.public/"LICENSE").write_text(original)
        self.commit(self.public)
        self.base = self.git(self.public,"rev-parse","HEAD").stdout.strip()
        self.plant("LICENSE",original)
        result = self.check()
        self.assertEqual(result.returncode,0,result.stderr)
        self.outputs_clear()
        self.plant("LICENSE","Synthetic changed license.\n")
        self.refused("public license must be retained unmodified")

    def test_claim_review_hash_status_and_evidence_fail_closed(self):
        self.data["claim_reviews"][0]["sha256"] = "f"*64
        self.save_plan()
        self.refused("claim review is stale")
        self.outputs_clear()
        self.replan()
        self.data["claim_reviews"][0]["claims"][0]["status"] = "formally-proven"
        self.save_plan()
        self.refused("claim status unknown")
        self.outputs_clear()
        self.replan()
        self.data["claim_reviews"][0]["claims"][0]["evidence"] = "https://private.example.net/proof"
        self.save_plan()
        self.refused("relative public evidence")


    def test_exact_hash_bound_scan_exceptions(self):
        self.plant("src/scan-test.txt","/Users/synthetic-owner\n")
        self.refused("personal")
        self.outputs_clear()
        digest = hashlib.sha256((self.repo/"src/scan-test.txt").read_bytes()).hexdigest()
        self.data["scan_exceptions"] = [{"path":"src/scan-test.txt","sha256":digest,
                                       "rule":"personal","value":"/Users/synthetic-owner"}]
        self.save_plan()
        r = self.check()
        self.assertEqual(r.returncode,0,r.stderr)
        self.outputs_clear()
        self.data["scan_exceptions"][0]["sha256"] = "f"*64
        self.save_plan()
        self.refused("stale scan exception")
        self.outputs_clear()
        self.data["scan_exceptions"][0]["sha256"] = digest
        self.data["scan_exceptions"][0]["value"] = "/Users/synthetic-other-owner"
        self.save_plan()
        self.refused("personal")
        self.assertEqual(json.loads((self.evidence/"report.json").read_text())["checks"][-1],
                         {"id": "privacy", "status": "fail", "reason": "personal: src/scan-test.txt"})

    def test_unreviewed_secret_hex_and_encoded_json(self):
        self.plant("src/hex.txt","1234567890abcdef"*4)
        self.refused("secret-hex")
        self.outputs_clear()
        (self.repo/"src/hex.txt").unlink()
        self.plant("src/encoded.json",'{"value":"thr_\\u0073yntheticprivate123"}\n')
        self.refused("identifier")


    def test_git_attributes_cannot_change_reported_export_bytes(self):
        (self.repo/".gitattributes").write_text("*.txt text eol=lf\n")
        info = self.repo/".git/info/attributes"
        info.write_text("normalization.txt -text\n")
        (self.repo/"normalization.txt").write_bytes(b"synthetic\r\n")
        self.commit(self.repo)
        self.assertEqual(self.git(self.repo,"status","--porcelain").stdout,"")
        self.replan()
        self.refused("committed export hash differs")
        report = json.loads((self.evidence/"report.json").read_text())
        self.assertEqual(report["checks"][-1]["id"],"stage")

    def test_angle_destination_with_spaces_cannot_skip_link_check(self):
        self.plant("README.md","# Synthetic\n\nFixture-tested: [missing](<missing file.md>).\n")
        self.refused("link target missing")


    def test_unlisted_release_symlinks_are_refused(self):
        p = self.repo/"private-helper-link"
        p.symlink_to("public/README.md")
        self.commit(self.repo)
        r = self.check()
        self.assertEqual(r.returncode,1,r.stderr)
        self.assertIn("allowlist does not equal release tree",r.stderr)

    def test_later_version_code_and_removed_public_license_are_refused(self):
        self.plant("crates/core/src/new_thread/mod.rs","// Synthetic later-version capability\n")
        self.plant("CHANGELOG.md",fixture_files()["CHANGELOG.md"].replace("0.0.99","0.0.3"))
        self.git(self.repo,"branch","-m","release-0.0.3")
        self.data["version"] = "0.0.3"
        self.save_plan()
        r = self.check(version="0.0.3")
        self.assertEqual(r.returncode,1,r.stdout+r.stderr)
        self.assertIn("later-version",r.stderr)

    def test_public_license_cannot_be_removed_or_changed(self):
        (self.public/"LICENSE").write_text("Synthetic license fixture retained verbatim.\n")
        self.commit(self.public)
        self.base = self.git(self.public,"rev-parse","HEAD").stdout.strip()
        self.replan()
        self.refused("public license")


    def test_effects_wording_in_decisions_is_rejected_but_page_scope_passes(self):
        original = ("Fixture-tested: **Effects before sending.** Sending starts a turn on an idle thread "
                    "and may wake it; that is said before you press. A queue that appears paused is "
                    "resumed only when you say so, and the effect is shown first.")
        for text in (original, "Fixture-tested: That is said before you press.",
                     "Fixture-tested: The effect is shown first."):
            with self.subTest(text=text):
                self.outputs_clear()
                self.plant("docs/decisions.md","# Decisions\n\n"+text+"\n")
                self.refused("0.0.3-R2")
        self.outputs_clear()
        fixed = ("Fixture-tested: **Effects before sending.** Sending starts a turn on an idle thread "
                 "and may wake it. On the page, the message box says so before you press; in the terminal, "
                 "`openwiz send --preview` says so without sending, and `openwiz send` prints the effects "
                 "with its report, after sending. A queue that appears paused is resumed only when you "
                 "say so: the page shows that effect first, and `openwiz send` refuses without "
                 "`--resume-paused-queue`.")
        self.plant("docs/decisions.md","# Decisions\n\n"+fixed+"\n")
        result = self.check()
        self.assertEqual(result.returncode,0,result.stderr)


    def allow_url(self, path, url):
        row = next(f for f in self.data["files"] if f["path"] == path)
        self.data["scan_exceptions"] = [{"path":path,"sha256":row["sha256"],
                                        "rule":"url","value":url}]
        self.save_plan()

    def test_reviewed_urls_are_exact_hash_bound_exceptions(self):
        cases = [
            ("docs/assets/diagram.svg", '<svg xmlns="http://www.w3.org/2000/svg"/>\n',
             "http://www.w3.org/2000/svg"),
            ("tools/war-room/package-lock.json", '{"funding":{"url":"https://opencollective.com/libvips"}}\n',
             "https://opencollective.com/libvips"),
            ("contracts/fixture.schema.json", '{"$schema":"https://json-schema.org/draft/2020-12/schema"}\n',
             "https://json-schema.org/draft/2020-12/schema"),
            ("src/template.rs", 'const TEMPLATE: &str = "http://{}";\n', "http://{}"),
            ("src/template.mjs", 'const origin = `http://${req.headers.host}`;\n', "http://${req.headers.host}"),
            ("docs/links.md", '# Links\n\nFixture-tested: [Public documentation](https://docs.github.com/en).\n',
             "https://docs.github.com/en"),
        ]

        def check_case(case, item):
            path, text, url = item
            case.plant(path, text)
            case.refused("private-link: unreviewed host")
            case.outputs_clear()
            case.allow_url(path, url)
            result = case.check()
            case.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((case.evidence/"report.json").read_text())
            case.assertEqual(report["scan_exceptions"],
                             [{k: v for k, v in case.data["scan_exceptions"][0].items() if k != "value"}])

        self.run_isolated(cases, check_case)

    def test_url_exception_decoding_and_angle_destinations_agree(self):
        path = "docs/links.md"
        cases = [
            ("https://docs.github.com/synthetic%2520path", "https://docs.github.com/synthetic%20path"),
            ("https://docs.github.com/synthetic)path", "https://docs.github.com/synthetic)path"),
            ("https://docs.github.com/synthetic)%2520path?a=1&amp;b=2",
             "https://docs.github.com/synthetic)%20path?a=1&b=2"),
        ]

        def check_case(case, item):
            source, reviewed = item
            case.plant(path, f'# Links\n\nFixture-tested: [Synthetic](<{source}>).\n')
            case.allow_url(path, reviewed)
            result = case.check()
            case.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((case.evidence/"report.json").read_text())
            case.assertEqual(report["status"], "pass")
            case.assertEqual(len(report["scan_exceptions"]), 1)
            case.outputs_clear()
            case.allow_url(path, reviewed+"-other")
            case.refused("private-link: unreviewed host")

        self.run_isolated(cases, check_case)

    def test_reviewed_destination_does_not_hide_other_urls(self):
        path = "docs/links.md"
        reviewed = "https://docs.github.com/synthetic)path"
        cases = [
            f'[Synthetic](<{reviewed}>) and {other}.'
            for other in ("https://docs.github.com/synthetic", reviewed+"-other")
        ]+[
            "[S](<https://github.com/a)https://intranet.synthetic-corp.net/x>)",
            "[S](https://github.com/a%20https://intranet.synthetic-corp.net/x)",
            "[S](<https://github.com/a https://intranet.synthetic-corp.net/x>)",
            "[S](<HTTPS://github.com/a)https://intranet.synthetic-corp.net/x>)",
        ]

        def check_case(case, markdown):
            case.plant(path, f'# Links\n\nFixture-tested: {markdown}\n')
            if reviewed in markdown:
                case.allow_url(path, reviewed)
            case.refused("private-link: unreviewed host")

        self.run_isolated(cases, check_case)

    def test_url_exceptions_cannot_authorize_private_or_credential_urls(self):
        cases = [
            ("https://user:pass@github.com/synthetic", "URL credentials"),
            ("ftp://github.com/synthetic", "unknown scheme"),
            ("javascript:synthetic", "unknown scheme"),
            ("https://docs.github.com/ClosedWiz", "private URL"),
            ("https://docs.github.com/private/synthetic", "private URL"),
            ("https://docs.github.com/Users/synthetic", "private URL"),
            ("https://docs.github.com/home/synthetic", "private URL"),
            ("https://docs.github.com/%70rivate/synthetic", "private URL"),
        ]

        def check_case(case, item):
            url, reason = item
            case.plant("docs/links.md", f'# Links\n\nFixture-tested: [Synthetic]({url}).\n')
            case.allow_url("docs/links.md", url)
            case.refused("private-link: "+reason)

        self.run_isolated(cases, check_case)

    def test_reviewed_url_exceptions_refuse_stale_duplicate_or_unused_entries(self):
        url = "http://www.w3.org/2000/svg"
        path = "docs/assets/diagram.svg"
        self.plant(path,f'<svg xmlns="{url}"/>\n')
        self.allow_url(path,url)
        exception = dict(self.data["scan_exceptions"][0])
        cases = [
            ([dict(exception,sha256="f"*64)], "stale scan exception"),
            ([dict(exception,path="src/absent.rs")], "stale scan exception"),
            ([exception,exception], "duplicate scan exception"),
            ([dict(exception,value=url+"-other")], "private-link: unreviewed host"),
            ([exception,dict(exception,value="https://docs.github.com/unused")], "unused scan exception"),
        ]
        for entries,reason in cases:
            with self.subTest(reason=reason):
                self.outputs_clear()
                self.data["scan_exceptions"] = entries
                self.save_plan()
                self.refused(reason)


    def test_unpublished_claim_guard_has_public_live_evidence(self):
        self.plant("docs/evidence/check.md", "# Evidence\n\n## Fixture\n\n"
                   "Live-observation: Synthetic invented observation for a guard fixture.\n")
        self.plant("README.md", "# Synthetic\n\nLive-observation: This command lists real CloudRoom "
                   "sessions; the records are not published.\n")
        self.refused("0.0.1-R1: live capability has unpublished evidence")


    def allow_historical(self, path, value):
        row = next(f for f in self.data["files"] if f["path"] == path)
        self.data["scan_exceptions"] = [{"path":path,"sha256":row["sha256"],
                                        "rule":"historical","value":value}]
        self.save_plan()

    def test_uncertainty_about_read_effects_is_not_an_absolute_claim(self):
        cases = [
            ("README.md", "Unverified: That is not proof that a read can never wake a session or mark it read."),
            ("docs/evidence/check.md", "Unverified: That a read can never wake a thread or mark it read is not proven."),
        ]
        for path,text in cases:
            with self.subTest(path=path):
                self.outputs_clear()
                if path == "docs/evidence/check.md":
                    text = "# Evidence\n\n## Fixture\n\n"+text+"\n"
                else:
                    text = "# Synthetic\n\n"+text+"\n"
                self.plant(path,text)
                result = self.check()
                self.assertEqual(result.returncode,0,result.stderr)
        for text in ("It never wakes or marks a thread read.","OpenWiz never wakes a session.",
                     "Reads never wake a session.","It never marks a thread read."):
            with self.subTest(absolute=text):
                self.outputs_clear()
                self.plant("README.md","# Synthetic\n\nFixture-tested: "+text+"\n")
                self.refused("0.0.1-D3")

    def test_historical_wording_exception_requires_exact_approval(self):
        path = "docs/interface.md"
        self.plant(path,"# Interface\n\nFixture-tested: It never wakes, launches, resumes or messages.\n")
        self.refused("0.0.1-D3")
        self.outputs_clear()
        self.allow_historical(path,"It never wakes")
        result = self.check()
        self.assertEqual(result.returncode,0,result.stderr)
        report = json.loads((self.evidence/"report.json").read_text())
        self.assertEqual(report["scan_exceptions"],[{k:v for k,v in self.data["scan_exceptions"][0].items() if k != "value"}])

    def test_historical_exceptions_refuse_stale_duplicate_and_unused_entries(self):
        path = "docs/interface.md"
        self.plant(path,"# Interface\n\nFixture-tested: It never wakes, launches, resumes or messages.\n")
        self.allow_historical(path,"It never wakes")
        entry = dict(self.data["scan_exceptions"][0])
        other = next(f for f in self.data["files"] if f["path"] == "README.md")
        cases = [
            ([dict(entry,sha256="0"*64)], "stale scan exception"),
            ([dict(entry,path="README.md",sha256=other["sha256"])], "0.0.1-D3"),
            ([dict(entry,path="src/absent.rs")], "stale scan exception"),
            ([entry,entry], "duplicate scan exception"),
            ([dict(entry,value="it never wakes")], "0.0.1-D3"),
            ([dict(entry,value="It never wakes, launches")], "0.0.1-D3"),
            ([entry,dict(entry,value="Unused historical wording")], "unused scan exception"),
        ]
        for entries,reason in cases:
            with self.subTest(reason=reason):
                self.outputs_clear()
                self.data["scan_exceptions"] = entries
                self.save_plan()
                self.refused(reason)

    def test_reserved_credential_urls_need_exact_review(self):
        def check_host(case, host):
            url = f"https://synthetic-user:synthetic-pass@{host}/v1/threads"
            case.plant("src/diag.rs", f'const SYNTHETIC_URL: &str = "{url}";\n')
            case.refused("URL credentials")
            case.outputs_clear()
            case.allow_url("src/diag.rs", url)
            if host == "example.com":
                case.data["scan_exceptions"].append(dict(case.data["scan_exceptions"][0],
                    rule="personal", value="synthetic-pass@example.com"))
                case.save_plan()
            result = case.check()
            case.assertEqual(result.returncode, 0, result.stderr)
            case.outputs_clear()
            case.data["scan_exceptions"][0]["value"] = url+"-other"
            case.save_plan()
            case.refused("URL credentials")
            case.outputs_clear()
            case.allow_url("src/diag.rs", url)
            case.data["scan_exceptions"][0]["sha256"] = "f"*64
            case.save_plan()
            case.refused("stale scan exception")

        self.run_isolated(("example.invalid", "synthetic.example", "example.com"), check_host)

    def test_credential_url_exceptions_cannot_extend_reserved_domain_scope(self):
        cases = [
            (f"https://synthetic-user:synthetic-pass@{host}/synthetic", "URL credentials")
            for host in ("github.com", "notexample.com", "example.com.attacker.invalid.test",
                         "example.invalid.test", "example.example.test")
        ] + [
            ("ftp://synthetic-user:synthetic-pass@example.invalid/synthetic", "unknown scheme"),
            ("https://synthetic-user:synthetic-pass@example.invalid/private/synthetic", "private URL"),
        ]

        def check_case(case, item):
            url, reason = item
            case.plant("src/diag.rs", f'const SYNTHETIC_URL: &str = "{url}";\n')
            case.allow_url("src/diag.rs", url)
            case.refused(reason)

        self.run_isolated(cases, check_case)


    def test_historical_exception_does_not_replace_date_or_evidence_checks(self):
        path = "docs/interface.md"
        self.plant(path,"# Interface\n\nFixture-tested: It never wakes, launches, resumes or messages.\n")
        self.plant("CHANGELOG.md","# Changelog\n\n## 0.0.99 — unreleased\n")
        self.allow_historical(path,"It never wakes")
        self.refused("0.0.1-R2")
        self.outputs_clear()
        self.plant("CHANGELOG.md",fixture_files()["CHANGELOG.md"])
        self.plant("README.md","# Synthetic\n\nLive-observation: This command lists real CloudRoom sessions.\n")
        self.allow_historical(path,"It never wakes")
        self.refused("0.0.1-R1: live capability needs published live evidence")


def live_smoke_receipts():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "live_smoke_test_receipt", Path(__file__).resolve().parents[1]/"live-smoke"/"test_receipt.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_tests(loader, tests, pattern):
    import test_backfill, test_candidate, test_entry, test_help, test_publish, test_open, test_review
    for module in (test_entry, test_help, test_publish, test_backfill, test_open, test_review, live_smoke_receipts(),
                   test_candidate):
        tests.addTests(loader.loadTestsFromModule(module))
    return tests


_RELEASE_DIR = str(Path(__file__).resolve().parent)
if sys.path[:1] != [_RELEASE_DIR]:
    sys.path.insert(0, _RELEASE_DIR)
from test_export_review import ExportFindings

HEAVIEST_FIRST = (
    "test_candidate.Rehearsal.test_2451_a_red_missing_or_unbound_rehearsal_blocks_evaluate_and_publish",
    "test_candidate.Candidate.test_2127_evaluate_gives_each_publish_precondition_publish_refuses_before_its_first_write",
    "test_candidate.Candidate.test_private_or_unrelated_source_and_absent_cutover_refuse",
    "test_candidate.Candidate.test_any_mismatched_readback_blocks_success_and_is_never_retried",
    "test_candidate.Candidate.test_r11_only_a_revocation_posted_after_its_record_revokes_it",
    "test_candidate.Candidate.test_missing_failed_unreadable_or_untrusted_ci_and_privacy_refuse",
    "test_candidate.Candidate.test_each_risk_category_without_its_live_result_refuses",
    "test_candidate.EarlyPublish.test_early_publish_lead_time_report_under_and_over_72h_never_blocks",
    "test_candidate.Candidate.test_r12_preparing_the_same_candidate_refreshes_its_supporting_inputs",
    "test_candidate.EarlyPublish.test_unconfigured_path_unchanged_and_invalid_repo_or_failed_gate_writes_nothing",
    "test_candidate.Candidate.test_r3_kit_authority_must_name_this_scope_and_still_apply",
    "test_candidate.EarlyPublish.test_early_publish_uncertain_write_inspects_without_blind_retry",
    "test_candidate.Candidate.test_2552_the_tag_reads_back_as_the_intended_annotated_object",
    "test_candidate.Waiver.test_a_revocation_added_by_editing_an_older_comment_refuses",
    "test_candidate.Candidate.test_prepare_refuses_each_broken_binding_and_publish_its_prewrite_checks",
    "test_candidate.Candidate.test_rl6_curated_notes_pass_every_gate_and_publish_exactly",
)
HEAVIEST_RANK = {name: index for index, name in enumerate(HEAVIEST_FIRST)}
CLASS_PRIORITY = (
    ("test_candidate.Rehearsal.", 10),
    ("test_candidate.Candidate.", 20),
    ("test_candidate.EarlyPublish.", 30),
    ("test_candidate.Waiver.", 40),
    ("test_backfill.", 50),
    ("test_candidate.Notes.", 60),
    ("__main__.ReleaseCheck.", 70),
    ("test_entry.", 80),
    ("test_publish.", 85),
    ("live_smoke_test_receipt.", 90),
    ("test_review.", 95),
    ("test_open.", 100),
    ("test_help.", 105),
)


def _test_priority(test):
    tid = test.id()
    if tid in HEAVIEST_RANK:
        return (0, HEAVIEST_RANK[tid], tid)
    for prefix, rank in CLASS_PRIORITY:
        if tid.startswith(prefix):
            return (1, rank, tid)
    return (2, 999, tid)


def prioritize_tests(tests):
    return sorted(tests, key=_test_priority)


class ReleaseRunner(unittest.TestCase):
    def test_scheduler_starts_slowest_suites_first_without_dropping_tests(self):
        tests = collect_tests()
        ordered = prioritize_tests(tests)
        self.assertEqual(len(ordered), len(tests))
        self.assertEqual({t.id() for t in ordered}, {t.id() for t in tests})
        positions = {t.id(): index for index, t in enumerate(ordered)}
        rehearsal = "test_candidate.Rehearsal.test_2451_a_red_missing_or_unbound_rehearsal_blocks_evaluate_and_publish"
        self.assertLess(positions[rehearsal], 8, f"slowest rehearsal test queued at position {positions[rehearsal]}")
        for fast in (t.id() for t in ordered if ".ExportFindings." in t.id()):
            self.assertLess(positions[rehearsal], positions[fast])

    def test_rehearsal_cases_are_split_for_parallel_execution(self):
        tests = collect_tests()
        ordered = prioritize_tests(tests)
        positions = {t.id(): index for index, t in enumerate(ordered)}
        rehearsal_tests = [t.id() for t in ordered if t.id().startswith("test_candidate.Rehearsal.test_2451_")]
        self.assertGreaterEqual(len(rehearsal_tests), 6)
        fast_min = min(positions[t.id()] for t in ordered if ".ExportFindings." in t.id())
        for tid in rehearsal_tests:
            self.assertLess(positions[tid], fast_min)

    def test_release_check_template_isolates_parallel_cases(self):
        first = ReleaseCheck("test_clean_tree_report_hashes_and_no_publication_or_input_write")
        second = ReleaseCheck("test_clean_tree_report_hashes_and_no_publication_or_input_write")
        first.setUp()
        self.addCleanup(first.doCleanups)
        second.setUp()
        self.addCleanup(second.doCleanups)
        self.assertNotEqual(first.root, second.root)
        self.assertEqual(first.base, second.base)
        self.assertEqual(first.plan.read_text(), second.plan.read_text())
        tpl_readme = (_release_check_template()["root"] / "source/README.md").read_text()
        (first.repo / "README.md").write_text("# Mutated\n")
        self.assertEqual((second.repo / "README.md").read_text(), tpl_readme)
        self.assertEqual((_release_check_template()["root"] / "source/README.md").read_text(), tpl_readme)

    def test_patched_cli_overrides_cached_template_tools(self):
        with tempfile.TemporaryDirectory(prefix="release-cli-override-") as tmp:
            override = Path(tmp) / "release-dir"
            shutil.copytree(_DEFAULT_CLI.parent, override, ignore=shutil.ignore_patterns("__pycache__", "evidence"))
            (override / "override-marker.txt").write_text("synthetic override\n")
            previous = getattr(_CLI_LOCAL, "cli", None)
            _CLI_LOCAL.cli = override / "release"
            try:
                case = ReleaseCheck("test_clean_tree_report_hashes_and_no_publication_or_input_write")
                case.setUp()
                self.addCleanup(case.doCleanups)
                self.assertEqual((case.cli.parent / "override-marker.txt").read_text(), "synthetic override\n")
                self.assertFalse((_release_check_template()["root"] / "fixture-tools/release/override-marker.txt").exists())
            finally:
                if previous is None:
                    delattr(_CLI_LOCAL, "cli")
                else:
                    _CLI_LOCAL.cli = previous

    def test_cli_override_does_not_leak_to_parallel_release_checks(self):
        _release_check_template()
        stop = threading.Event()
        errors, leaked = [], []

        def worker():
            while not stop.is_set():
                case = ReleaseCheck("test_clean_tree_report_hashes_and_no_publication_or_input_write")
                try:
                    case.setUp()
                    if (case.cli.parent / "override-marker.txt").exists():
                        leaked.append(str(case.cli.parent))
                except Exception as exc:
                    errors.append(f"{type(exc).__name__}: {exc}")
                finally:
                    case.doCleanups()

        with ThreadPoolExecutor(3) as pool:
            futures = [pool.submit(worker) for _ in range(3)]
            try:
                for _ in range(15):
                    self.test_patched_cli_overrides_cached_template_tools()
            finally:
                stop.set()
            for future in futures:
                future.result()
        self.assertEqual(errors, [])
        self.assertEqual(leaked, [])


class VersionCheck(unittest.TestCase):
    """#5947: the workspace version is the release version."""
    TOOL = ROOT / "tools/release/version.py"
    TOML = '[workspace]\nmembers = ["a"]\n\n[workspace.package]\nversion = "{v}"\nedition = "2024"\n'
    LOCK = ('version = 4\n\n[[package]]\nname = "openwiz-a"\nversion = "{a}"\n\n'
            '[[package]]\nname = "openwiz-b"\nversion = "{b}"\ndependencies = ["serde"]\n\n'
            '[[package]]\nname = "serde"\nversion = "1.0.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n')

    def check(self, *args):
        return run([sys.executable, "-I", self.TOOL, "check", *args])

    def workspace(self, toml=None, lock=None):
        tmp = tempfile.TemporaryDirectory(prefix="release-version-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        if toml is not None:
            (root / "Cargo.toml").write_text(toml)
        if lock is not None:
            (root / "Cargo.lock").write_text(lock)
        return root

    def test_5947_this_checkout_is_0_1_4_and_refuses_0_1_5(self):
        # catches: Cargo still on a dev version, so a source build is not the release.
        good = self.check("0.1.4")
        self.assertEqual((good.returncode, good.stdout, good.stderr), (0, "version: ok 0.1.4\n", ""))
        bad = self.check("0.1.5")
        self.assertEqual((bad.returncode, bad.stdout), (1, ""))
        self.assertIn("version: refused: cargo_toml_mismatch: Cargo.toml has 0.1.4, not 0.1.5\n", bad.stderr)
        self.assertIn("version: refused: cargo_lock_mismatch: openwiz-cli has 0.1.4, not 0.1.5\n", bad.stderr)

    def test_5947_every_workspace_crate_in_the_lock_must_match_and_registry_crates_are_ignored(self):
        # catches: a lock left behind the manifest, or a registry crate's own version refusing.
        root = self.workspace(self.TOML.format(v="0.2.0"), self.LOCK.format(a="0.2.0", b="0.2.0"))
        ok = self.check("0.2.0", "--root", root)
        self.assertEqual((ok.returncode, ok.stdout, ok.stderr), (0, "version: ok 0.2.0\n", ""))
        root = self.workspace(self.TOML.format(v="0.2.0"), self.LOCK.format(a="0.2.0", b="0.0.1-dev"))
        stale = self.check("0.2.0", "--root", root)
        self.assertEqual((stale.returncode, stale.stdout), (1, ""))
        self.assertEqual(stale.stderr, "version: refused: cargo_lock_mismatch: openwiz-b has 0.0.1-dev, not 0.2.0\n")

    def test_5947_missing_empty_or_malformed_inputs_and_bad_versions_refuse(self):
        # catches: a missing or unreadable file, or a non-release version, read as a pass.
        good_toml, good_lock = self.TOML.format(v="0.2.0"), self.LOCK.format(a="0.2.0", b="0.2.0")
        cases = {
            "no Cargo.toml": (None, good_lock, "cargo_toml_unreadable"),
            "no Cargo.lock": (good_toml, None, "cargo_lock_unreadable"),
            "empty Cargo.toml": ("", good_lock, "cargo_toml_unreadable"),
            "empty Cargo.lock": (good_toml, "", "cargo_lock_unreadable"),
            "invalid TOML": ("[workspace.package\n", good_lock, "cargo_toml_unreadable"),
            "inherited table": ('[workspace.package]\nversion = { workspace = true }\n', good_lock,
                                "cargo_toml_unreadable"),
            "registry crates only": (good_toml, 'version = 4\n\n[[package]]\nname = "serde"\nversion = "1.0.0"\n'
                                     'source = "registry+https://github.com/rust-lang/crates.io-index"\n',
                                     "cargo_lock_unreadable"),
        }
        for name, (toml, lock, reason) in cases.items():
            with self.subTest(name):
                result = self.check("0.2.0", "--root", self.workspace(toml, lock))
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(f"version: refused: {reason}: ", result.stderr)
        root = self.workspace(good_toml, good_lock)
        for version in ("", "0.2", "1.0.0", "0.02.0", "0.2.0-dev", " 0.2.0", "0.2.0\n"):
            with self.subTest(version=version):
                result = self.check("--root", root, "--", version)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertEqual(result.stderr, "version: refused: invalid_version: the release version must be 0.minor.patch\n")
        flag = self.check("--root", root, "-x")
        self.assertEqual((flag.returncode, flag.stdout), (2, ""))

    def test_5947_packages_checks_the_version_instead_of_rewriting_it_and_marks_a_release_build(self):
        # catches: the Packages run still rewriting Cargo at build time, or not setting the release-build flag.
        text = (ROOT / ".github/workflows/packages.yml").read_text()
        job = text[text.index("\n  package:\n"):text.index("\n  rehearse-linux:\n")]
        env = job[job.index("    env:\n"):job.index("    steps:\n")]
        self.assertIn('\n      OPENWIZ_RELEASE_BUILD: "1"\n', env)
        build = job[job.index("      - name: Build the matching program\n"):job.index("      - name: Check Linux glibc")]
        check = 'python3 -I tools/release/version.py check -- "$VERSION"\n'
        self.assertIn(check, build)
        self.assertLess(build.index(check), build.index("cargo zigbuild"))
        self.assertLess(build.index(check), build.index("cargo build --release --locked"))
        for rewrite in ("write_text", "0.0.1-dev", "Cargo.toml", "Cargo.lock"):
            self.assertNotIn(rewrite, build)
        self.assertNotIn("0.0.1-dev", text)

    def test_5947_a_candidate_refuses_a_source_whose_cargo_version_is_not_the_release_version(self):
        # catches: a candidate whose source commit builds a different version from the one it releases.
        import candidate
        tmp = tempfile.TemporaryDirectory(prefix="release-version-candidate-")
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name) / "source"
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_NAME="Synthetic", GIT_COMMITTER_NAME="Synthetic",
                   GIT_AUTHOR_EMAIL="synthetic@example.com", GIT_COMMITTER_EMAIL="synthetic@example.com")

        def git(*args):
            result = run(["git", "-C", repo, *args], env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        repo.mkdir()
        git("init", "-q", "-b", "main")
        (repo / "README.md").write_text("# Synthetic\n")
        git("add", "-A")
        git("commit", "-qm", "no Cargo")
        bare = git("rev-parse", "HEAD")
        (repo / "Cargo.toml").write_text(self.TOML.format(v="0.2.0"))
        (repo / "Cargo.lock").write_text(self.LOCK.format(a="0.2.0", b="0.2.0"))
        git("add", "-A")
        git("commit", "-qm", "Cargo 0.2.0")
        matched = git("rev-parse", "HEAD")
        (repo / "Cargo.lock").write_text(self.LOCK.format(a="0.2.0", b="0.1.9"))
        git("add", "-A")
        git("commit", "-qm", "stale lock")
        stale = git("rev-parse", "HEAD")

        def body(commit, version):
            return {"source": {"commit": commit}, "release_version": version}
        candidate.check_cargo_version(repo, body(matched, "0.2.0"))
        candidate.check_cargo_version(repo, body(bare, "0.2.0"))
        for commit, version in ((matched, "0.2.1"), (stale, "0.2.0"), (matched, None), ("0" * 40, "0.2.0")):
            with self.subTest(commit=commit, version=version):
                with self.assertRaises(candidate.Blocked) as raised:
                    candidate.check_cargo_version(repo, body(commit, version))
                self.assertEqual(raised.exception.reasons, ["cargo_version_mismatch"])


def collect_tests():
    tests = [test for case in (ReleaseCheck, ExportFindings, ReleaseRunner, VersionCheck)
             for test in unittest.defaultTestLoader.loadTestsFromTestCase(case)]
    import test_backfill, test_candidate, test_entry, test_help, test_publish, test_open, test_review

    def flat(suite):
        for item in suite:
            yield from (flat(item) if isinstance(item, unittest.TestSuite) else (item,))
    for module in (test_entry, test_help, test_publish, test_backfill, test_open, test_review, live_smoke_receipts(),
                   test_candidate):
        tests += list(flat(unittest.defaultTestLoader.loadTestsFromModule(module)))
    return tests


def cpus():
    count = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            count = min(count, max(1, int(quota)//int(period)))
    except (OSError, ValueError):
        pass
    return count


def main():
    if len(sys.argv) > 1:
        unittest.main(verbosity=2)
    tests = prioritize_tests(collect_tests())
    if not tests:
        print("no release proofs found", file=sys.stderr)
        return 1

    def run(test):
        result = unittest.TestResult()
        began = time.monotonic()
        test.run(result)
        return test, result, time.monotonic()-began

    global _IN_POOL
    began = time.monotonic()
    workers = min(8, 2*cpus())
    print(f"Running {len(tests)} tests on {workers} threads", file=sys.stderr, flush=True)
    problems, failed = [], 0
    _IN_POOL = True
    try:
        with ThreadPoolExecutor(workers) as pool:
            for done in as_completed([pool.submit(run, test) for test in tests]):
                test, result, seconds = done.result()
                status = "ERROR" if result.errors else "ok" if result.wasSuccessful() else "FAIL"
                failed += status != "ok"
                problems += [("ERROR", case, trace) for case, trace in result.errors]
                problems += [("FAIL", case, trace) for case, trace in result.failures]
                problems += [("UNEXPECTED SUCCESS", case, "") for case in result.unexpectedSuccesses]
                print(f"{test._testMethodName} ({test.id()}) ... {status} ({seconds:.2f} s)", file=sys.stderr, flush=True)
    finally:
        _IN_POOL = False
    for status, case, trace in problems:
        print(f"{'='*70}\n{status}: {case}\n{'-'*70}\n{trace}", file=sys.stderr)
    print(f"{'-'*70}\nRan {len(tests)} tests in {time.monotonic()-began:.3f}s\n", file=sys.stderr)
    print(f"FAILED ({failed} of {len(tests)} tests)" if failed else "OK", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
