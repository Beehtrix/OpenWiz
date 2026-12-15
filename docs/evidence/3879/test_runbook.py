import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest


REPO = Path(__file__).resolve().parents[3]
KIT = REPO / "docs/launch/0.2.0"
CHECK_RUNBOOK = Path(__file__).with_name("check_runbook.py")
CHECK_POSTS = REPO / "tools/launch/check_posts.py"
LEDGER = REPO / "tools/skills-eval/ledger.json"


def run_check(kit_dir):
    return subprocess.run(
        [sys.executable, "-I", str(CHECK_RUNBOOK), str(kit_dir), str(LEDGER)],
        capture_output=True, text=True, check=False, cwd=REPO,
    )


def git(cwd, *args):
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Synthetic",
        "GIT_AUTHOR_EMAIL": "synthetic@example.com",
        "GIT_COMMITTER_NAME": "Synthetic",
        "GIT_COMMITTER_EMAIL": "synthetic@example.com",
    }
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env, check=False)


def record_receipt_atomic(path, slot, entry, fail_before_replace=False):
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if slot in existing and existing[slot].get("status") == "posted":
        raise ValueError(f"refuse to overwrite posted receipt for {slot}")
    updated = dict(existing, **{slot: entry})
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(updated, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if fail_before_replace:
        raise OSError("simulated partial write before replace")
    os.replace(tmp, path)


def extract_tag_check_block(runbook_text):
    blocks = re.findall(r"(?ms)^[ \t]*```sh[^\n]*\n(.*?)^[ \t]*```[ \t]*$", runbook_text)
    for block in blocks:
        dedented = "\n".join(line[3:] if line.startswith("   ") else line for line in block.splitlines())
        if "tools/release/check.py" in dedented and "tools/launch/check_posts.py" in dedented:
            return dedented + "\n"
    return None


class RunbookTests(unittest.TestCase):
    def copy_kit(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        dst = Path(temp.name) / "kit"
        shutil.copytree(KIT, dst)
        return dst

    def assert_no_failures_with_prefix(self, res, prefix):
        hits = [line for line in res.stdout.splitlines() if line.startswith(f"FAIL {prefix}")]
        self.assertEqual(hits, [], "\n".join(hits))

    def test_current_runbook_passes(self):
        result = run_check(KIT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("result: green", result.stdout)

    def test_r1_platform_workflow_variants_refused(self):
        self.assert_no_failures_with_prefix(run_check(KIT), "R1:")
        kit = self.copy_kit()
        book = kit / "runbook.md"
        original = book.read_text(encoding="utf-8")

        book.write_text(
            re.sub(
                r"(?m)^\|[^|\n]*\| `product-hunt\.md` \|.*$",
                "| 12:01 AM | `product-hunt.md` | Product Hunt | Approve A1–A5. Post the maker comment as soon as the launch is live. | The owner |",
                original,
            ),
            encoding="utf-8",
        )
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R1: product-hunt.md", res.stdout)

        book.write_text(original.replace("no third-party scheduling tool", "no scheduling tool"), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R1: intro bans all scheduling", res.stdout)

        book.write_text(re.sub(r"(?i)future weekday", "weekday", original), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R1: preflight must pick a future weekday", res.stdout)

        ph_copy = kit / "product-hunt.md"
        ph_copy.write_text(ph_copy.read_text(encoding="utf-8").replace('status = "draft"', 'status = "scheduled"'), encoding="utf-8")
        chk = subprocess.run(
            [sys.executable, "-I", str(CHECK_POSTS), str(kit), "--changelog", str(REPO / "CHANGELOG.md")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(chk.returncode, 1)
        self.assertIn("product-hunt.md: post-form:", chk.stderr)

    def test_r2_reddit_multi_draft_state_and_safe_retry(self):
        self.assert_no_failures_with_prefix(run_check(KIT), "R2:")
        reddit_raw = (KIT / "reddit.md").read_text(encoding="utf-8")
        header = tomllib.loads(reddit_raw.split("\n+++\n", 1)[0].removeprefix("+++\n"))
        subs = re.findall(r"(?m)^## (r/[A-Za-z0-9_]+)\s*$", reddit_raw)
        dated = re.findall(r"(?m)^Post: [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} PT$", reddit_raw)
        self.assertEqual(subs, ["r/sideprojects", "r/ClaudeCode"])
        self.assertEqual(len(dated), 2)
        self.assertIsInstance(header["status"], str)
        self.assertIsInstance(header["posted_link"], str)

        kit = self.copy_kit()
        book = kit / "runbook.md"
        original = book.read_text(encoding="utf-8")

        book.write_text(original.replace("per-subreddit", "generic"), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R2: missing per-subreddit receipt rules", res.stdout)

        book.write_text(re.sub(r"(?i)shared[^\n]*header[^\n]*", "update the file immediately.", original), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R2: missing shared TOML header update rule", res.stdout)

        book.write_text(re.sub(r"(?i)both dated[^\n]*", "scheduled_pt only", original), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R2: preflight must update both dated Post: lines", res.stdout)

        no_resume = re.sub(r"(?is)## 3\. .*?(?=## Support)", "## 3. After each post\n\n- Record links in `docs/evidence/3882/`.\n\n", original)
        book.write_text(no_resume, encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R2: Section 3 must instruct resuming", res.stdout)

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        receipts = Path(temp.name) / "receipts.json"
        slot1 = {"status": "posted", "url": "https://www.reddit.com/r/sideprojects/comments/syn001/example/"}
        slot2 = {"status": "posted", "url": "https://www.reddit.com/r/ClaudeCode/comments/syn002/example/"}
        record_receipt_atomic(receipts, "reddit:r/sideprojects", slot1)
        with self.assertRaises(OSError):
            record_receipt_atomic(receipts, "reddit:r/ClaudeCode", slot2, fail_before_replace=True)
        self.assertEqual(json.loads(receipts.read_text(encoding="utf-8")), {"reddit:r/sideprojects": slot1})
        record_receipt_atomic(receipts, "reddit:r/ClaudeCode", slot2)
        self.assertEqual(
            json.loads(receipts.read_text(encoding="utf-8")),
            {"reddit:r/sideprojects": slot1, "reddit:r/ClaudeCode": slot2},
        )
        with self.assertRaises(ValueError):
            record_receipt_atomic(receipts, "reddit:r/sideprojects", {"status": "posted", "url": "https://www.reddit.com/r/sideprojects/comments/syn999/dup/"})

    def test_r3_missing_workflow_and_support_routing(self):
        self.assert_no_failures_with_prefix(run_check(KIT), "R3:")
        ledger = json.loads(LEDGER.read_text(encoding="utf-8"))["skills"]
        self.assertEqual(ledger["feedback-triage"]["status"], "historical-only")
        self.assertEqual(ledger["triage"]["status"], "shipped")

        kit = self.copy_kit()
        book = kit / "runbook.md"
        original = book.read_text(encoding="utf-8")

        book.write_text(original.replace("`triage`", "`feedback-triage`"), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R3: support names non-shipped skill feedback-triage", res.stdout)

        book.write_text(re.sub(r"(?i)no installed skill[^\n]*discussions[^\n]*", "all channels use triage.", original), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R3: support must document an owner-triggered draft-only handoff", res.stdout)

        book.write_text(original.replace("## Support\n", "## Support\n\n- Also answer users on Discord.\n"), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL support mentions a non-GitHub support channel", res.stdout)

    def test_r4_release_tag_changelog_e2e_and_failed_read_retry(self):
        self.assert_no_failures_with_prefix(run_check(KIT), "R4:")
        kit = self.copy_kit()
        book = kit / "runbook.md"
        original = book.read_text(encoding="utf-8")
        extract_script = extract_tag_check_block(original)
        self.assertIsNotNone(extract_script, "runbook.md must provide the v0.2.0 tag changelog extraction and check_posts.py block")

        book.write_text(original.replace("v0.2.0", "v9.9.9").replace("tools/release/check.py", "cat"), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R4: preflight must extract the 0.2.0 entry", res.stdout)

        with_main = re.sub(r"(?m)^2\. .*$", "2. `CHANGELOG.md` on `main` carries 0.2.0 and `--changelog CHANGELOG.md` passes.", original)
        book.write_text(with_main, encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL R4: preflight must read the 0.2.0 changelog entry from the verified v0.2.0 release tag", res.stdout)

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        remote, work = root / "remote.git", root / "work"
        self.assertEqual(git(root, "init", "--bare", str(remote)).returncode, 0)
        self.assertEqual(git(root, "clone", str(remote), str(work)).returncode, 0)
        main_changelog = "# Changelog\n\n## 0.1.0 · 2026-11-21\n\n- Old claim only in 0.1.0.\n"
        (work / "CHANGELOG.md").write_text(main_changelog, encoding="utf-8")
        shutil.copytree(REPO / "tools/release", work / "tools/release")
        shutil.copytree(REPO / "tools/launch", work / "tools/launch")
        shutil.copytree(KIT, work / "docs/launch/0.2.0")
        (work / "docs/launch/0.2.0/video").mkdir(exist_ok=True)
        (work / "docs/launch/0.2.0/video/cut-01-tiktok.md").write_text(
            '+++\nchannel = "tiktok"\nscheduled_pt = "2030-01-15 09:00"\ntitle = "Synthetic cut"\n'
            'links = ["https://openwiz.dev/app/"]\nmedia = ["video/syn.mp4"]\nstatus = "draft"\n'
            'posted_link = ""\nclaims = ["Synthetic 0.2.0 claim."]\n+++\n\nSynthetic 0.2.0 claim.\n',
            encoding="utf-8",
        )
        self.assertEqual(git(work, "checkout", "-b", "main").returncode, 0)
        self.assertEqual(git(work, "add", ".").returncode, 0)
        self.assertEqual(git(work, "commit", "-m", "main at 0.1.0").returncode, 0)
        self.assertEqual(git(work, "push", "-u", "origin", "main").returncode, 0)

        sentinel = work / "existing-evidence.txt"
        sentinel.write_text("keep-me\n", encoding="utf-8")
        fail_run = subprocess.run(["/bin/sh", "-eu", "-c", extract_script], cwd=work, capture_output=True, text=True, check=False)
        self.assertNotEqual(fail_run.returncode, 0)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep-me\n")
        self.assertEqual((work / "CHANGELOG.md").read_text(encoding="utf-8"), main_changelog)

        self.assertEqual(git(work, "checkout", "-b", "release-0.2.0").returncode, 0)
        rel_changelog = "# Changelog\n\n## 0.2.0 · 2030-01-15\n\n- Synthetic 0.2.0 claim.\n\n## 0.1.0 · 2026-11-21\n\n- Old claim only in 0.1.0.\n"
        (work / "CHANGELOG.md").write_text(rel_changelog, encoding="utf-8")
        self.assertEqual(git(work, "add", "CHANGELOG.md").returncode, 0)
        self.assertEqual(git(work, "commit", "-m", "release-0.2.0 changelog").returncode, 0)
        self.assertEqual(git(work, "tag", "-a", "v0.2.0", "-m", "v0.2.0").returncode, 0)
        self.assertEqual(git(work, "push", "origin", "release-0.2.0", "v0.2.0").returncode, 0)
        self.assertEqual(git(work, "checkout", "main").returncode, 0)
        self.assertEqual(git(work, "tag", "-d", "v0.2.0").returncode, 0)

        retry_run = subprocess.run(["/bin/sh", "-eu", "-c", extract_script], cwd=work, capture_output=True, text=True, check=False)
        self.assertEqual(retry_run.returncode, 0, retry_run.stdout + retry_run.stderr)
        self.assertEqual(retry_run.stdout.strip(), "Checked 7 launch post(s).")
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep-me\n")
        self.assertEqual((work / "CHANGELOG.md").read_text(encoding="utf-8"), main_changelog)

        (work / "docs/launch/0.2.0/video/cut-01-tiktok.md").write_text(
            '+++\nchannel = "tiktok"\nscheduled_pt = "2030-01-15 09:00"\ntitle = "Stale claim"\n'
            'links = ["https://openwiz.dev/app/"]\nmedia = ["video/syn.mp4"]\nstatus = "draft"\n'
            'posted_link = ""\nclaims = ["Old claim only in 0.1.0."]\n+++\n\nOld claim only in 0.1.0.\n',
            encoding="utf-8",
        )
        stale_run = subprocess.run(["/bin/sh", "-eu", "-c", extract_script], cwd=work, capture_output=True, text=True, check=False)
        self.assertEqual(stale_run.returncode, 1)
        self.assertIn("changelog-claim", stale_run.stderr)

    def test_r5_schedule_time_approval_and_inventory_guards(self):
        kit = self.copy_kit()
        book = kit / "runbook.md"
        original = book.read_text(encoding="utf-8")

        (kit / "video").mkdir(exist_ok=True)
        (kit / "video/cut-01-tiktok.md").write_text("+++\n+++\n", encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("post files: 7 (6 named, 1 in video/)", res.stdout)

        book.write_text(original.replace("| 9:00 AM | Every post file in `video/`", "| 11:00 AM | Every post file in `video/`"), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL video/: batch row time is '11:00 AM'", res.stdout)

        book.write_text(original.replace("Approve A1–A5.", "Post without approval."), encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("schedule row has no valid owner approval step", res.stdout)

        dup = re.sub(
            r"(?m)^(\| 10:45 AM \| `x\.md` \|.*)$",
            r"\1\n| 11:00 AM | `show-hn.md` | Show HN | Approve A1–A5. | The owner |",
            original,
        )
        book.write_text(dup, encoding="utf-8")
        res = run_check(kit)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL show-hn.md: in the schedule 2 times, want 1", res.stdout)


if __name__ == "__main__":
    unittest.main()
