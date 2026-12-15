#!/usr/bin/env python3
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


PLANNER = Path(__file__).with_name("plan_paths.py")
ROOT = PLANNER.parents[1]
WORKFLOW = ROOT / ".github/workflows/ci.yml"
PRIVACY = ROOT / ".github/workflows/privacy.yml"
FAMILIES = (
    "adapters/",
    "tools/install/",
    "tools/github-app/",
    "docs/",
    "kernel/records-kit/",
    "contracts/fixtures/",
    "kernel/driver-kit/",
    "kernel/live-rig/",
    "tools/release/",
    "tools/skills-eval/",
    "tools/live-smoke/",
    "tests/new-thread/",
    "tests/red-team/",
)


def plan(event, branch, *paths, cwd=None, planner=PLANNER):
    result = subprocess.run(
        [sys.executable, "-I", str(planner), event, branch, *paths],
        cwd=cwd, capture_output=True, check=True, text=True,
    )
    return json.loads(result.stdout)


class PathPlanTests(unittest.TestCase):
    def test_documentation_skips_test_jobs(self):
        result = plan("pull_request", "main", "docs/adr/0001-example.md")
        self.assertEqual((result["lint"], result["rust"], result["parts"]), (False, False, []))

    def test_driver_runner_checks_both_of_its_consumers(self):
        result = plan("pull_request", "build/example", "ci/driver-tests.py")
        self.assertEqual((result["lint"], result["rust"], result["parts"], result["suites"]),
                         (False, False, [3, 4], ["driver-tests", "kernel-kits"]))

    def test_main_push_only_warms_the_three_cargo_caches(self):
        result = plan("push", "main")
        self.assertEqual(result, {
            "lint": True, "rust": True, "parts": [2], "suites": [], "cache_only": True,
        })


    def test_mixed_changes_select_the_union(self):
        result = plan("pull_request", "main", "ci/rust-tests.sh", "tools/github-app/test.py",
                      "docs/adr/0001-example.md")
        self.assertEqual(result, {
            "lint": False, "rust": True, "parts": [2], "suites": ["github-app"], "cache_only": False,
        })

    def test_shared_test_files_select_every_suite_that_runs_or_imports_them(self):
        cases = (
            ("tools/install/tests/onboard/test_journey.py", True, [], []),
            ("tools/install/tests/journey/test_journey.py", True, [], []),
            ("tools/install/setup/test_github_login.py", True, [2], ["installer"]),
            ("tools/install/tests/setup-onboard-contract/test_contract.py", True, [2], ["installer"]),
            ("tools/install/tests/init/test_init.py", True, [2], ["installer"]),
            ("tools/install/cloudroom/test_cloudroom.py", False, [1, 2], ["helpers", "installer"]),
            ("tools/wizskills/test_install.py", False, [2], ["release-package", "wizskills"]),
            ("kernel/driver-kit/test_kit.py", False, [2, 3, 4], ["driver-tests", "kernel-kits", "live-rig", "release-package"]),
        )
        for path, rust, parts, suites in cases:
            with self.subTest(path=path):
                self.assertEqual(plan("pull_request", "main", path), {
                    "lint": False, "rust": rust, "parts": parts, "suites": suites, "cache_only": False,
                })

    def test_unlisted_installer_tests_take_the_full_fallback(self):
        extra = "tools/install/tests/example/test_new.py"
        self.assertEqual(plan("pull_request", "main", extra), plan("merge_group", "main"))

    def test_common_source_and_evidence_paths_skip_kernel_kits_while_keeping_all_consumers(self):
        cases = (
            (
                (
                    "crates/cli/src/usage.rs",
                    "crates/core/src/lib.rs",
                    "tests/cli-agent/main.rs",
                    "changes/3494.md",
                    "docs/cli.md",
                    "docs/evidence/3494/red.txt",
                ),
                True, True, [2], ["installer", "release-package"],
            ),
            (
                ("crates/cli/src/agent-catalogue.json",),
                True, True, [2, 4], ["installer", "live-smoke", "release-package"],
            ),
            (
                ("crates/adapters/cloudroom/src/allowlist.rs",),
                True, True, [1, 2], ["helpers", "installer", "release-package"],
            ),
            (
                (
                    "contracts/fixtures/models/settings/case.json",
                    "crates/cli/src/models.rs",
                    "tests/cli-agent/models_settings.rs",
                ),
                True, True, [2], ["installer", "release-package"],
            ),
            (
                ("extensions/chrome/bridge/bridge.py", "extensions/chrome/bridge/test_bridge.py"),
                False, False, [1], ["chrome"],
            ),
            (
                ("tools/memo/memo.py", "tools/memo/test_memo.py"),
                False, True, [2], ["importer"],
            ),
            (
                ("tools/install/setup/github_login.py", "tools/install/setup/test_github_login.py"),
                False, True, [1, 2], ["helpers", "installer", "release-package", "release-proofs"],
            ),
            (
                ("tools/install/setup/setup.py", "tools/install/setup/test_check.py"),
                False, True, [1, 2], ["github-app", "helpers", "installer", "release-package", "release-proofs"],
            ),
            (
                ("tools/install/cloudroom/cloudroom.py", "tools/install/cloudroom/test_cloudroom.py"),
                False, True, [1, 2], ["helpers", "installer", "release-package", "release-proofs"],
            ),
            (
                ("docs/evidence/2227/check_docs.py",),
                False, False, [2], ["installer"],
            ),
            (
                ("docs/evidence/2895/approach.md",),
                False, False, [2], ["live-rig"],
            ),
        )
        full = plan("merge_group", "main")
        for paths, lint, rust, parts, suites in cases:
            with self.subTest(paths=paths):
                selected = plan("pull_request", "main", *paths)
                self.assertNotIn(3, selected["parts"])
                self.assertEqual(selected, {
                    "lint": lint, "rust": rust, "parts": parts, "suites": suites, "cache_only": False,
                })
                self.assertEqual(plan("merge_group", "main", *paths), full)

    def test_remaining_path_families_select_only_their_consumers(self):
        adapter = (False, True, [2, 3, 4], ["driver-tests", "installer", "kernel-kits", "live-rig", "release-package"])
        records = (False, False, [2, 3, 4], ["driver-tests", "kernel-kits", "live-rig", "release-package"])
        app_shipped = (False, True, [1, 2], ["github-app", "helpers", "installer", "release-package", "release-proofs"])
        none = (False, False, [], [])
        cases = (
            ("adapters/boat/driver", adapter),
            ("adapters/devin/test_driver.py", adapter),
            ("adapters/template/README.md", adapter),
            ("adapters/local/driver", adapter),
            ("kernel/records-kit/fixtures/valid.json", records),
            ("kernel/records-kit/check.py",
             (False, True, [2, 3, 4], ["driver-tests", "installer", "kernel-kits", "live-rig", "release-package"])),
            ("tools/github-app/setup.py", app_shipped),
            ("tools/github-app/manifest.json", app_shipped),
            ("tools/github-app/mint-token.py", (False, True, [1, 2], ["github-app", "installer", "release-proofs"])),
            ("tools/github-app/refresh-token.py", (False, True, [1, 2], ["github-app", "release-proofs"])),
            ("tools/github-app/agent-token.py", (False, True, [2], ["github-app"])),
            ("tools/github-app/test_support.py", (False, False, [2], ["github-app"])),
            ("tools/install/access/fixtures/provider.py", (False, False, [1, 2], ["helpers", "installer"])),
            ("tools/install/cloudroom/fixtures/release.json", (False, False, [1, 2], ["helpers", "installer"])),
            ("tools/install/tests/onboard/fake_gh.py", (False, True, [], [])),
            ("tools/install/tests/init/fake_gh.py", (False, True, [2], ["installer"])),
            ("tools/install/tests/setup-onboard-contract/fixtures/hosts.json",
             (False, True, [1, 2], ["github-app", "helpers", "installer"])),
            ("tools/install/tests/fixtures/install-connections/gh", (False, True, [2], ["installer"])),
            ("docs/drivers/visuals/example.png", none),
            ("docs/launch/README.md", none),
            ("docs/home.md", none),
            ("docs/github-app.md", (False, False, [2], ["github-app"])),
            ("docs/first-hour.md", (False, False, [2], ["installer"])),
            ("docs/memo.md", (False, False, [2], ["importer"])),
        )
        for path, (lint, rust, parts, suites) in cases:
            with self.subTest(path=path):
                self.assertEqual(plan("pull_request", "main", path), {
                    "lint": lint, "rust": rust, "parts": parts, "suites": suites, "cache_only": False,
                })
        full = plan("merge_group", "main")
        for path in ("docs/agents/fleet.md", "tools/install/install.py", "adapters/README.md"):
            with self.subTest(path=path):
                self.assertEqual(plan("pull_request", "main", path), full)

    def test_lock_installer_script_and_install_docs_select_their_consumers(self):
        cases = (
            (
                "wizskills.lock",
                (False, True, [1, 2, 4], ["driver-tests", "helpers", "installer", "release-package", "wizskills"]),
            ),
            (
                "tools/install/install",
                (False, True, [1, 2], ["installer", "release-proofs"]),
            ),
            (
                "README.md",
                (False, False, [2], ["installer"]),
            ),
            (
                "docs/install.md",
                (False, True, [2], ["installer"]),
            ),
        )
        full = plan("merge_group", "main")
        for path, (lint, rust, parts, suites) in cases:
            with self.subTest(path=path):
                selected = plan("pull_request", "main", path)
                self.assertNotEqual(selected, full)
                self.assertEqual(selected, {
                    "lint": lint, "rust": rust, "parts": parts, "suites": suites, "cache_only": False,
                })
                self.assertEqual(plan("pull_request", "build/example", path), selected)
                self.assertEqual(plan("merge_group", "main", path), full)
                self.assertEqual(plan("pull_request", "main", path, "unknown.file"), full)
        lock_plan = plan("pull_request", "main", "wizskills.lock")
        self.assertEqual(plan("pull_request", "main", "wizskills.lock", "README.md"), lock_plan)
        results = {"plan": "success", "lint": "skipped", "rust": "success", "release": "success",
                   "owned-paths": "success", "line-budget": "success"}
        passed = run_gate("pull_request", "main", lock_plan, results)
        self.assertEqual((passed.returncode, passed.stdout.strip()), (0, "ci: all planned jobs passed"))
        self.assertEqual(run_gate("merge_group", "main", lock_plan, results).returncode, 1)

    def test_release_and_contract_fixture_families_select_only_their_consumers(self):
        none = (False, False, [], [])
        rust_lint = (True, True, [], [])
        cases = (
            ("docs/hosts.md", none),
            ("CONTRIBUTORS.md", none),
            ("tools/contributors/credit.py", (False, True, [], [])),
            ("tools/contributors/test_credit.py", none),
            ("tests/new-thread/main.rs", rust_lint),
            ("tests/harness_eval/main.rs", rust_lint),
            ("tests/fuzz/main.rs", rust_lint),
            ("tests/benches/fleet.rs", rust_lint),
            ("tests/red-team/fetcher/loopback.py", none),
            ("contracts/fixtures/wizloops/t3/at-past.json", rust_lint),
            ("contracts/fixtures/roster/all-full/case.json", rust_lint),
            ("contracts/fixtures/hosts/test_fixtures.py", none),
            ("contracts/fixtures/release-grant/README.md", (False, False, [1], ["release-proofs"])),
            ("contracts/fixtures/room/test_fixtures.py", (True, True, [4], ["driver-tests", "live-smoke"])),
            ("contracts/fixtures/settings/test_fixtures.py", (True, True, [3], ["kernel-kits"])),
            ("contracts/fixtures/token-service/valid.json", (False, False, [2], ["github-app"])),
            ("contracts/fixtures/feedback-loop/valid.json", (False, False, [3], ["kernel-kits"])),
            ("contracts/loop-cli.v1.md", rust_lint),
            ("contracts/hosts.v1.schema.json", rust_lint),
            ("contracts/models.v1.md", (True, True, [2], ["installer"])),
            ("contracts/driver-package.v1.md",
             (False, False, [1, 2, 3], ["importer", "installer", "kernel-kits", "release-package", "release-proofs"])),
            ("kernel/driver-kit/fixtures/no-proc/python3",
             (False, False, [2, 3, 4], ["driver-tests", "kernel-kits", "live-rig", "release-package"])),
            ("kernel/driver-kit/kit.py",
             (False, True, [2, 3, 4], ["driver-tests", "installer", "kernel-kits", "live-rig", "release-package"])),
            ("kernel/driver-kit/schema.json",
             (False, False, [1, 2, 3, 4], ["driver-tests", "installer", "kernel-kits", "live-rig", "release-package", "release-proofs"])),
            ("kernel/live-rig/rig.py", (False, True, [2], ["live-rig"])),
            ("kernel/live-rig/fixtures/hosts/cost-unknown.json", (False, False, [2], ["live-rig"])),
            ("kernel/records/model/model.py", (False, True, [4], ["driver-tests"])),
            ("tools/release/check.py", (False, True, [1], ["release-proofs"])),
            ("tools/release/test_candidate.py", (False, False, [1], ["release-proofs"])),
            ("tools/release/build_products.py", (False, True, [1, 2], ["helpers", "installer", "release-package"])),
            ("tools/release/package.py", (False, True, [1, 2], ["installer", "release-package", "release-proofs"])),
            ("tools/live-smoke/README.md", (False, False, [2, 4], ["importer", "live-smoke"])),
            ("tools/live-smoke/test_receipt.py", (False, False, [1, 4], ["live-smoke", "release-proofs"])),
            ("tools/live-smoke/test_fixture.py", (False, False, [1, 2, 4], ["importer", "live-smoke", "release-proofs"])),
            ("tools/skills-eval/cases.py", (False, True, [2], ["importer"])),
            ("tools/skills-eval/eval.py", (False, True, [1, 2], ["importer", "release-proofs"])),
        )
        full = plan("merge_group", "main")
        for path, (lint, rust, parts, suites) in cases:
            with self.subTest(path=path):
                self.assertEqual(plan("pull_request", "main", path), {
                    "lint": lint, "rust": rust, "parts": parts, "suites": suites, "cache_only": False,
                })
                self.assertEqual(plan("merge_group", "main", path), full)
        for unmapped in ("contracts/decisions.v1.md", "contracts/open-development.v1.md",
                         "contracts/checkpoints.v1.md", "kernel/driver.v1.md"):
            with self.subTest(unmapped=unmapped):
                self.assertEqual(plan("pull_request", "main", unmapped), full)

    def test_mapped_egress_audit_sources_always_select_rust(self):
        planner = load_planner()
        spec = importlib.util.spec_from_file_location("egress_audit_under_test", ROOT / "tools/egress-audit/audit.py")
        audit = importlib.util.module_from_spec(spec)
        sys.dont_write_bytecode = True
        spec.loader.exec_module(audit)
        checked = 0
        for path in sorted(str(p.relative_to(ROOT)) for p in audit.source_files(ROOT, audit.SOURCE_ROOTS)):
            selected = planner.scoped_suites([path])
            if selected == planner.ALL_SUITES:
                continue
            checked += 1
            with self.subTest(path=path):
                self.assertIn("rust", selected)
        self.assertGreater(checked, 60)

    def test_mapped_family_files_keep_every_ci_test_that_names_them(self):
        planner = load_planner()
        consumers = paths_named_by_each_suites_ci_tests()
        checked = 0
        for path in tracked(*FAMILIES):
            selected = planner.scoped_suites([path])
            if selected == planner.ALL_SUITES:
                continue
            checked += 1
            needed = {suite for suite, names in consumers.items() if path in names}
            with self.subTest(path=path):
                self.assertLessEqual(needed, selected)
        self.assertGreater(checked, 1500)

    def test_each_family_falls_back_to_every_suite_for_under_a_tenth_of_its_files(self):
        planner = load_planner()
        for family in FAMILIES:
            paths = tracked(family)
            fallback = [path for path in paths if planner.scoped_suites([path]) == planner.ALL_SUITES]
            with self.subTest(family=family):
                self.assertGreater(len(paths), 10)
                self.assertLess(len(fallback) / len(paths), 0.10, fallback)

    def test_unknown_and_ci_paths_run_all_suites(self):
        full = plan("merge_group", "main", "docs/adr/0001-example.md")
        self.assertEqual((full["lint"], full["rust"], full["parts"], len(full["suites"])),
                         (True, True, [1, 2, 3, 4], 12))
        for path in ("unknown.file", ".github/workflows/ci.yml", ".github/actions/setup/action.yml",
                     "ci/paths.yml", "ci/plan_paths.py", "ci/test_plan_paths.py"):
            with self.subTest(path=path):
                self.assertEqual(plan("pull_request", "main", "docs/adr/0001-example.md", path), full)
        self.assertEqual(plan("pull_request", "release-example", "docs/adr/0001-example.md"), full)
        self.assertEqual(plan("push", "release-example"), full)

    def test_bad_or_missing_map_runs_all_suites(self):
        full = plan("merge_group", "main")
        inputs = (None, "{", '{"docs/*":[],"docs/*":[]}', '{"docs/*": ["invented"]}', '{"docs/*":{}}')
        with tempfile.TemporaryDirectory() as temp:
            planner = Path(temp, PLANNER.name)
            shutil.copyfile(PLANNER, planner)
            for contents in inputs:
                with self.subTest(contents=contents):
                    if contents is not None:
                        planner.with_name("paths.yml").write_text(contents, encoding="utf-8")
                    self.assertEqual(
                        plan("pull_request", "main", "docs/adr/example.md", planner=planner), full,
                    )

    def test_merge_tree_uses_its_base_and_keeps_both_rename_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            git(root, "init", "-q", "-b", "main")
            git(root, "config", "user.name", "Synthetic")
            git(root, "config", "user.email", "synthetic@example.com")
            (root / "docs/adr").mkdir(parents=True)
            (root / "unknown.file").write_text("rename fixture\n", encoding="utf-8")
            commit(root)
            git(root, "switch", "-qc", "topic")
            (root / "docs/adr/with\na newline.md").write_text("ADR fixture\n", encoding="utf-8")
            commit(root)
            git(root, "switch", "-q", "main")
            (root / "base-only.file").touch()
            commit(root)
            git(root, "merge", "-q", "--no-ff", "topic")
            self.assertEqual(plan("pull_request", "main", cwd=root)["parts"], [])
            git(root, "switch", "-q", "topic")
            git(root, "mv", "unknown.file", "docs/adr/renamed.md")
            commit(root)
            git(root, "switch", "-q", "main")
            git(root, "merge", "-q", "--no-ff", "topic")
            self.assertEqual(plan("pull_request", "main", cwd=root)["parts"], [1, 2, 3, 4])

    def test_unavailable_diff_and_empty_diff_run_all_suites(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(plan("pull_request", "main", cwd=root)["parts"], [1, 2, 3, 4])
            git(root, "init", "-q")
            git(root, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.com",
                "commit", "-q", "--allow-empty", "-m", "base")
            git(root, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.com",
                "commit", "-q", "--allow-empty", "-m", "empty")
            self.assertEqual(plan("pull_request", "main", cwd=root)["parts"], [1, 2, 3, 4])


def load_planner():
    spec = importlib.util.spec_from_file_location("plan_paths_under_test", PLANNER)
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


def tracked(*prefixes):
    output = subprocess.check_output(["git", "ls-files", "-z", "--", *prefixes], cwd=ROOT)
    return [os.fsdecode(path) for path in output.split(b"\0") if path]


PATH_TOKEN = re.compile(r"[\w.-]+(?:/[\w.-]+)+")


def paths_named_by_each_suites_ci_tests():
    runs, suite = {}, None
    for line in WORKFLOW.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("- name:"):
            suite = None
        found = re.search(r"\.suites, '([\w-]+)'\)", line)
        if found:
            suite = found.group(1)
        if suite:
            for test in re.findall(r"python3 (?:-I )?([\w./-]+\.py)", line):
                runs.setdefault(suite, set()).add(test)
    runs.setdefault("live-rig", set()).update(
        path for path in tracked("kernel/live-rig/") if re.fullmatch(r"kernel/live-rig/(?:[^/]+/)?test_[^/]+\.py", path))
    runs.setdefault("driver-tests", set()).update(
        path for path in tracked("adapters/") if re.fullmatch(r"adapters/[^/]+/test_[^/]+\.py", path))
    runs["rust"] = {path for path in tracked("tests/", "crates/") if path.endswith(".rs") and (
        path.startswith("tests/") or "/tests/" in path)}
    names = {}
    for suite, files in runs.items():
        for name in files:
            try:
                text = (ROOT / name).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            names.setdefault(suite, set()).update(PATH_TOKEN.findall(text))
    return names


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)


def commit(root):
    git(root, "add", "--all")
    git(root, "commit", "-qm", "fixture")


def run_gate(event, branch, selection, results, draft=False):
    block = WORKFLOW.read_text(encoding="utf-8").split("      - name: Every job passed\n", 1)[1]
    block = block.split("        run: |\n", 1)[1].split("\n\n", 1)[0]
    script = "\n".join(line[10:] for line in block.splitlines())
    env = dict(os.environ, DRAFT=str(draft).lower(), EVENT=event, REF=f"refs/heads/{branch}",
               SELECTION=json.dumps(selection) if selection else "",
               NEEDS=json.dumps({job: {"result": status} for job, status in results.items()}))
    return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script],
                          env=env, text=True, capture_output=True)


class RequiredCheckTests(unittest.TestCase):
    def test_pull_request_accepts_only_planned_skips(self):
        selected = plan("pull_request", "main", "tools/github-app/test.py")
        results = {"plan": "success", "lint": "skipped", "rust": "skipped", "release": "success",
                   "owned-paths": "success", "line-budget": "success"}
        passed = run_gate("pull_request", "main", selected, results)
        self.assertEqual((passed.returncode, passed.stdout.strip()), (0, "ci: all planned jobs passed"))
        for job, bad in (("release", "skipped"), ("plan", "failure"), ("owned-paths", "cancelled"),
                         ("line-budget", "failure"), ("lint", "failure")):
            with self.subTest(job=job):
                failed = run_gate("pull_request", "main", selected, dict(results, **{job: bad}))
                self.assertEqual(failed.returncode, 1)
                self.assertIn(f"{job}: {bad}", failed.stderr)
        self.assertEqual(run_gate("pull_request", "main", None, results).returncode, 1)
        self.assertEqual(run_gate("pull_request", "main", selected, results, draft=True).returncode, 1)

    def test_merge_queue_checks_cannot_use_a_scoped_plan(self):
        scoped = plan("pull_request", "main", "docs/adr/example.md")
        results = {"plan": "success", "lint": "skipped", "rust": "skipped", "release": "skipped",
                   "line-budget": "success", "owned-paths": "skipped"}
        self.assertEqual(run_gate("merge_group", "main", scoped, results).returncode, 1)
        full = plan("merge_group", "main")
        results.update(lint="success", rust="success", release="success")
        self.assertEqual(run_gate("merge_group", "main", full, results).returncode, 0)
        results["release"] = "skipped"
        self.assertEqual(run_gate("merge_group", "main", full, results).returncode, 1)

    def test_cache_only_push_accepts_skipped_line_budget(self):
        selected = plan("push", "main")
        results = {"plan": "success", "lint": "success", "rust": "success", "release": "success",
                   "owned-paths": "skipped", "line-budget": "skipped"}
        self.assertEqual(run_gate("push", "main", selected, results).returncode, 0)
        results["rust"] = "cancelled"
        self.assertEqual(run_gate("push", "main", selected, results).returncode, 1)


def privacy_selection(root, event, base="", head="", output=None):
    lines = PRIVACY.read_text(encoding="utf-8").splitlines()
    start = next((i for i, line in enumerate(lines) if line == "      - name: Select privacy self-tests"), None)
    if start is None:
        return None
    body = lines[lines.index("        run: |", start) + 1:]
    script = "\n".join(line[10:] for line in body[:next(
        (i for i, line in enumerate(body) if not line.startswith("          ")), len(body))])
    output = output or Path(root, "github-output")
    env = dict(os.environ, EVENT=event, BASE=base, HEAD=head, GITHUB_OUTPUT=str(output))
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], cwd=root, env=env,
                            text=True, capture_output=True)
    return result, output.read_text(encoding="utf-8") if output.exists() else ""


class PrivacySelfTestTests(unittest.TestCase):
    def repository(self, temp, *paths):
        root = Path(temp, "repo")
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.name", "Synthetic")
        git(root, "config", "user.email", "synthetic@example.com")
        (root / "README.md").write_text("base\n", encoding="utf-8")
        commit(root)
        base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        for path in paths:
            Path(root, path).parent.mkdir(parents=True, exist_ok=True)
            Path(root, path).write_text("change\n", encoding="utf-8")
        if paths:
            commit(root)
        else:
            git(root, "commit", "-q", "--allow-empty", "-m", "empty")
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        return root, base, head

    def selection(self, event, *paths, base=None, head=None):
        with tempfile.TemporaryDirectory() as temp:
            root, first, last = self.repository(temp, *paths)
            selected = privacy_selection(root, event, first if base is None else base,
                                         last if head is None else head)
            self.assertIsNotNone(selected, "privacy.yml has no 'Select privacy self-tests' step")
            result, output = selected
            self.assertEqual(result.returncode, 0, result.stderr)
            return output

    def test_pull_requests_outside_the_privacy_tools_skip_the_self_tests(self):
        for paths in (("docs/adr/0001-example.md",), ("ci/paths.yml", "crates/core/src/lib.rs"),
                      ("tools/privacy-checker/note.md",), ("-leading dash.md", "with\nnewline.md"),
                      ("x\ntools/privacy-check/y",)):
            with self.subTest(paths=paths):
                self.assertEqual(self.selection("pull_request", *paths), "run=false\n")

    def test_privacy_inputs_or_any_unreadable_diff_run_the_self_tests(self):
        for paths in (("tools/privacy-check/check.py",), (".githooks/pre-push",),
                      (".github/workflows/ci.yml",), ("docs/a.md", "contracts/open-development.v1.md")):
            with self.subTest(paths=paths):
                self.assertEqual(self.selection("pull_request", *paths), "run=true\n")
        for event in ("push", "merge_group"):
            with self.subTest(event=event):
                self.assertEqual(self.selection(event, "docs/a.md"), "run=true\n")
        for base, head in (("", None), ("0" * 40, None), (None, ""), ("--output=/dev/null", None)):
            with self.subTest(base=base, head=head):
                self.assertEqual(self.selection("pull_request", "docs/a.md", base=base, head=head), "run=true\n")
        self.assertEqual(self.selection("pull_request"), "run=true\n")

    def test_only_the_two_self_tests_wait_on_the_selection(self):
        text = PRIVACY.read_text(encoding="utf-8")
        gated = "        if: ${{ steps.select.outputs.run == 'true' }}\n"
        for name, command in (("Synthetic privacy proofs", "python3 -I tools/privacy-check/test_check.py"),
                              ("Synthetic hook proofs", "sh .githooks/test.sh --fixtures-only")):
            with self.subTest(step=name):
                self.assertIn(f"      - name: {name}\n{gated}        run: {command}\n", text)
        self.assertIn("      - name: Public event privacy gate\n        run: python3 -I tools/privacy-check/ci.py\n", text)
        self.assertEqual(text.count("steps.select.outputs.run"), 2)


if __name__ == "__main__":
    unittest.main()
