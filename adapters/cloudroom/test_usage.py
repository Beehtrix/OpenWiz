#!/usr/bin/env python3
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DRIVER = HERE / "driver"
FIXTURES = HERE / "fixtures" / "usage"
USAGE_CHECK = ROOT / "kernel" / "driver-kit" / "usage_check.py"
SCHEMA = json.loads((ROOT / "contracts" / "usage.v1.schema.json").read_text(encoding="utf-8"))
VALIDATE = runpy.run_path(str(ROOT / "contracts" / "fixtures" / "settings" / "test_fixtures.py"))["errors"]
KIT_SCHEMA = json.loads((ROOT / "kernel" / "driver-kit" / "schema.json").read_text(encoding="utf-8"))
TOKEN = "gh" + "p_" + "Synthetic0Usage0Val" * 2 + "00"


def pinned_path(folder, include_fake=True):
    tools = Path(folder) / "bin"
    tools.mkdir(exist_ok=True)
    for name, target in (("python3", sys.executable), ("env", shutil.which("env"))):
        link = tools / name
        if target and not link.exists():
            os.symlink(target, link)
    parts = [str(FIXTURES), str(tools)] if include_fake else [str(tools)]
    return os.pathsep.join(parts)


class CloudroomUsage(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.state = self.folder / "state"
        self.log = self.folder / "usage.log"
        self.env = {
            "PATH": pinned_path(self.folder, include_fake=True),
            "HOME": str(self.folder),
            "OPENWIZ_CLOUDROOM_STATE": str(self.state),
            "FAKE_USAGE_LOG": str(self.log),
        }

    def tearDown(self):
        self.temp.cleanup()

    def run_usage(self, payload, *, raw=False, env_extra=None, include_fake=True):
        env = dict(self.env, PATH=pinned_path(self.folder, include_fake=include_fake))
        if env_extra:
            env.update(env_extra)
        text = payload if raw else json.dumps(payload)
        proc = subprocess.run(
            [sys.executable, "-I", str(DRIVER), "usage"],
            input=text,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return proc, json.loads(proc.stdout)

    def assert_valid_response(self, proc, body):
        self.assertEqual(proc.returncode, 0, (body, proc.stderr))
        self.assertEqual(VALIDATE(body, SCHEMA["$defs"]["response"], SCHEMA), [], body)
        lane_ids = [lane["lane"] for lane in body["lanes"]]
        self.assertEqual(len(lane_ids), len(set(lane_ids)), lane_ids)
        for lane in body["lanes"]:
            labels = [w["label"] for w in lane["windows"]]
            self.assertEqual(len(labels), len(set(labels)), lane)

    def calls(self):
        if not self.log.is_file():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def by_lane(self, body):
        return {lane["lane"]: lane for lane in body["lanes"]}

    def test_plan_credits_left_and_schema_end_to_end(self):
        proc, body = self.run_usage({"accounts": []})
        self.assert_valid_response(proc, body)
        self.assertEqual(len(body["lanes"]), 1)
        plan = body["lanes"][0]
        self.assertEqual(plan["lane"], "cloudroom:plan:pro")
        self.assertEqual(plan["label"], "pro")
        self.assertEqual(plan["driver"], "cloudroom")
        self.assertEqual(plan["source"], "room-cli cloud status")
        self.assertEqual(plan["status"], "signed-in")
        self.assertEqual(plan["left"], {"amount": 53000, "unit": "credits"})
        self.assertEqual(
            plan["windows"],
            [{"label": "Plan period", "used_percent": 29.33, "resets_at": "2030-01-19T00:00:00Z"}],
        )
        self.assertEqual(self.calls(), [["cloud", "status", "--json"]])

        cases = [
            (
                {"plan": "pro", "credits": 50000, "creditsLimit": 50000, "extraCredits": 25000,
                 "extraCreditsTotal": 50000, "resetsAt": "2030-02-01T00:00Z"},
                25000,
                75,
                "2030-02-01T00:00:00Z",
            ),
            (
                {"plan": "pro", "credits": 12500, "creditsLimit": 50000, "resetsAt": None},
                37500,
                25,
                None,
            ),
            (
                {"plan": "pro", "credits": 50000, "creditsLimit": 50000, "extraCredits": 0, "resetsAt": None},
                0,
                100,
                None,
            ),
        ]
        for plan_usage, expected_left, expected_pct, expected_reset in cases:
            with self.subTest(left=expected_left):
                proc, body = self.run_usage(
                    {"accounts": []},
                    env_extra={"FAKE_CLOUD_STATUS_OUT": json.dumps({"planUsage": plan_usage})},
                )
                self.assert_valid_response(proc, body)
                lane = body["lanes"][0]
                self.assertEqual(lane["left"], {"amount": expected_left, "unit": "credits"})
                self.assertEqual(lane["windows"][0]["used_percent"], expected_pct)
                self.assertEqual(lane["windows"][0]["resets_at"], expected_reset)

    def test_percent_reaches_100_only_when_exhausted(self):
        for credits, used, expected in [(49999, 99.9999999, (99.998, 99.9999999)), (50000, 100, (100, 100))]:
            proc, body = self.run_usage({"accounts": [{"label": "work", "harness": "codex"}]}, env_extra={
                "FAKE_CLOUD_STATUS_OUT": json.dumps({"planUsage": {"plan": "pro", "credits": credits, "creditsLimit": 50000}}),
                "FAKE_SETTINGS_USAGE_OUT": json.dumps({"codex": {"status": "authenticated",
                    "windows": [{"label": "Weekly", "usedPercent": used}]}}),
            })
            self.assert_valid_response(proc, body)
            plan, provider = body["lanes"]
            self.assertEqual(plan["left"]["amount"], 50000 - credits)
            for lane, pct in zip((plan, provider), expected):
                with self.subTest(lane=lane["lane"], expected=pct):
                    self.assertEqual(lane["windows"][0]["used_percent"], pct)

    def test_provider_lanes_and_unauthenticated_signed_out(self):
        request = {
            "accounts": [
                {"label": "work", "harness": "codex"},
                {"label": "main", "harness": "claude"},
                {"label": "lab", "harness": "antigravity"},
                {"label": "ide", "harness": "cursor"},
                {"label": "other", "harness": "pi"},
            ]
        }
        proc, body = self.run_usage(request)
        self.assert_valid_response(proc, body)
        lanes = self.by_lane(body)
        self.assertEqual(
            set(lanes),
            {
                "cloudroom:plan:pro",
                "cloudroom:codex:work",
                "cloudroom:claude:main",
                "cloudroom:antigravity:lab",
                "cloudroom:cursor:ide",
                "cloudroom:pi:other",
            },
        )
        self.assertEqual(lanes["cloudroom:codex:work"]["label"], "work")
        self.assertEqual(lanes["cloudroom:codex:work"]["status"], "signed-in")
        self.assertEqual(
            lanes["cloudroom:codex:work"]["windows"],
            [{"label": "Weekly", "used_percent": 17, "resets_at": "2030-01-17T08:16:00Z"}],
        )
        self.assertEqual(
            lanes["cloudroom:claude:main"]["windows"],
            [
                {"label": "Session", "used_percent": 24.5, "resets_at": "2030-01-10T17:00:00Z"},
                {"label": "Weekly", "used_percent": 33, "resets_at": "2030-01-16T23:00:00Z"},
            ],
        )
        self.assertEqual(
            lanes["cloudroom:antigravity:lab"]["windows"],
            [
                {"label": "Five-hour", "used_percent": 11, "resets_at": "2030-01-10T15:27:00Z"},
                {"label": "Weekly", "used_percent": 6, "resets_at": "2030-01-16T21:00:00Z"},
            ],
        )
        cursor = lanes["cloudroom:cursor:ide"]
        self.assertEqual(cursor["status"], "signed-out")
        self.assertEqual(cursor["windows"], [])
        self.assertNotIn("reason", cursor)
        self.assertNotIn("message", cursor)
        self.assertNotIn("left", cursor)
        pi = lanes["cloudroom:pi:other"]
        self.assertEqual(pi["status"], "unavailable")
        self.assertEqual(pi["reason"], "no-meter")
        self.assertEqual(pi["windows"], [])
        self.assertEqual(
            self.calls(),
            [["cloud", "status", "--json"], ["settings", "usage", "--json"]],
        )

        proc2, body2 = self.run_usage(
            {"accounts": [{"label": "team", "harness": "claude-code"}]},
            env_extra={"FAKE_SETTINGS_USAGE_OUT": json.dumps({"providers": [
                {"provider": "claude-code", "status": "authenticated",
                 "windows": [{"label": "Weekly", "usedPercent": 42, "resetsAt": "2030-01-16T23:00:00Z"}]}
            ]})},
        )
        self.assert_valid_response(proc2, body2)
        team = self.by_lane(body2)["cloudroom:claude-code:team"]
        self.assertEqual(team["status"], "signed-in")
        self.assertEqual(team["windows"], [{"label": "Weekly", "used_percent": 42, "resets_at": "2030-01-16T23:00:00Z"}])

    def test_machine_meter_cannot_identify_explicit_profile(self):
        profile = {"label": "team", "harness": "claude",
                   "profile": {"variable": "CLAUDE_CONFIG_DIR", "folder": "~/.claude-team"}}
        codex = {"label": "work", "harness": "codex"}
        default = {"label": "main", "harness": "claude-code"}
        for accounts, settings_exit, calls in [([profile], "0", 1), ([profile, codex], "0", 2),
                                               ([profile, codex], "1", 2), ([profile, default], "0", 1)]:
            with self.subTest(accounts=[a["label"] for a in accounts], settings_exit=settings_exit):
                self.log.unlink(missing_ok=True)
                proc, body = self.run_usage({"accounts": accounts}, env_extra={
                    "FAKE_SETTINGS_USAGE_EXIT": settings_exit, "FAKE_SETTINGS_USAGE_ERR": "Not signed in",
                })
                self.assert_valid_response(proc, body)
                lanes = self.by_lane(body)
                team = lanes["cloudroom:claude:team"]
                self.assertEqual((team["status"], team.get("reason"), team["windows"]), ("unavailable", "probe-failed", []))
                if codex in accounts:
                    self.assertEqual(lanes["cloudroom:codex:work"]["status"], "signed-in" if settings_exit == "0" else "signed-out")
                if default in accounts:
                    self.assertEqual(lanes["cloudroom:claude-code:main"]["status"], "unavailable")
                self.assertEqual(self.calls(), [["cloud", "status", "--json"], ["settings", "usage", "--json"]][:calls])

    def test_plain_meter_identifiers_cannot_be_display_labels(self):
        for meter, value in (("plan", "syn-plan-owner"), ("provider", "syn-window-owner")):
            with self.subTest(meter=meter):
                plan = {"planUsage": {"plan": value, "credits": 1, "creditsLimit": 10}, "accountKey": value}
                provider = {"codex": {"status": "authenticated", "accountKey": value,
                    "windows": [{"label": "Weekly", "usedPercent": 5}, {"label": value, "usedPercent": 5}]}}
                env = {"FAKE_CLOUD_STATUS_OUT": json.dumps(plan)} if meter == "plan" else {
                    "FAKE_SETTINGS_USAGE_OUT": json.dumps(provider)}
                proc, body = self.run_usage({"accounts": [{"label": "work", "harness": "codex"}]}, env_extra=env)
                self.assert_valid_response(proc, body)
                self.assertNotIn(value, proc.stdout + proc.stderr)
                lane = body["lanes"][0 if meter == "plan" else 1]
                self.assertEqual((lane["status"], lane["reason"], lane["windows"]), ("unavailable", "probe-failed", []))
                self.assertEqual(lane["lane"], "cloudroom:plan:default" if meter == "plan" else "cloudroom:codex:work")

    def test_no_identifiers_or_diagnostics_leak(self):
        request = {
            "accounts": [
                {"label": "work", "harness": "codex"},
                {"label": "main", "harness": "claude"},
                {"label": "lab", "harness": "antigravity"},
                {"label": "ide", "harness": "cursor"},
            ]
        }
        proc, body = self.run_usage(request)
        self.assert_valid_response(proc, body)
        combined = proc.stdout + proc.stderr
        for leaked in (
            "acct_syn_",
            "usr_syn_",
            "@example.com",
            "accountKey",
            "accountEmail",
            "accountId",
        ):
            self.assertNotIn(leaked, combined)

        dirty_status = json.dumps({"planUsage": {"plan": "acct_syn_leak", "credits": 1, "creditsLimit": 10}})
        dirty_settings = json.dumps(
            {
                "claude-code": {
                    "status": "authenticated",
                    "accountKey": "acct_syn_hidden",
                    "windows": [{"label": "user@example.com", "usedPercent": 10, "resetsAt": None}],
                }
            }
        )
        proc2, body2 = self.run_usage(
            {"accounts": [{"label": "main", "harness": "claude"}]},
            env_extra={"FAKE_CLOUD_STATUS_OUT": dirty_status, "FAKE_SETTINGS_USAGE_OUT": dirty_settings},
        )
        self.assert_valid_response(proc2, body2)
        lanes2 = self.by_lane(body2)
        self.assertEqual(lanes2["cloudroom:plan:default"]["status"], "unavailable")
        self.assertEqual(lanes2["cloudroom:plan:default"]["reason"], "probe-failed")
        self.assertEqual(lanes2["cloudroom:claude:main"]["status"], "unavailable")
        self.assertEqual(lanes2["cloudroom:claude:main"]["reason"], "probe-failed")
        for leaked in ("acct_syn_", "user@example.com"):
            self.assertNotIn(leaked, proc2.stdout + proc2.stderr)

        proc3, body3 = self.run_usage(
            {"accounts": [{"label": "main", "harness": "claude"}]},
            env_extra={
                "FAKE_CLOUD_STATUS_EXIT": "1",
                "FAKE_CLOUD_STATUS_ERR": f"failed for acct_syn_err synthetic@example.com {TOKEN}",
                "FAKE_SETTINGS_USAGE_EXIT": "1",
                "FAKE_SETTINGS_USAGE_OUT": json.dumps({"error": f"bad token {TOKEN}"}),
            },
        )
        self.assert_valid_response(proc3, body3)
        for leaked in ("acct_syn_err", "synthetic@example.com", TOKEN):
            self.assertNotIn(leaked, proc3.stdout + proc3.stderr)

    def test_usage_check_passes(self):
        env = dict(os.environ, PATH=pinned_path(self.folder, include_fake=True), OPENWIZ_CLOUDROOM_STATE=str(self.state))
        proc = subprocess.run(
            [sys.executable, "-I", str(USAGE_CHECK), "--driver", str(DRIVER)],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual((proc.returncode, proc.stdout), (0, "usage: pass\n"), proc.stderr)
        self.assertFalse(self.state.exists())

    def test_failures_and_ambiguous_data_fail_closed_without_writing_state(self):
        self.state.mkdir(mode=0o700)
        run_file = self.state / "run-0123456789ab.json"
        lock_file = self.state / "run-0123456789ab.lock"
        run_bytes = b'{"thread":"thr_syn_0001","stopped":false}'
        lock_bytes = b"live"
        run_file.write_bytes(run_bytes)
        lock_file.write_bytes(lock_bytes)

        req = {"accounts": [{"label": "main", "harness": "claude"}]}
        bad_cases = [
            ("malformed-json", {"FAKE_CLOUD_STATUS_OUT": "{bad", "FAKE_SETTINGS_USAGE_OUT": "{bad"}, True, "unavailable"),
            ("repeated-key", {"FAKE_CLOUD_STATUS_OUT": '{"planUsage":{"credits":1,"credits":2,"creditsLimit":10}}',
                              "FAKE_SETTINGS_USAGE_OUT": '{"claude-code":{"status":"authenticated","windows":[]},"claude-code":{"status":"authenticated","windows":[]}}'}, True, "unavailable"),
            ("negative-left", {"FAKE_CLOUD_STATUS_OUT": json.dumps({"planUsage": {"plan": "pro", "credits": 200, "creditsLimit": 100, "extraCredits": 0}})}, True, "unavailable"),
            ("duplicate-provider-list", {"FAKE_SETTINGS_USAGE_OUT": json.dumps([
                {"provider": "claude-code", "status": "authenticated", "windows": [{"label": "Weekly", "usedPercent": 10, "resetsAt": None}]},
                {"provider": "claude-code", "status": "authenticated", "windows": [{"label": "Weekly", "usedPercent": 20, "resetsAt": None}]},
            ])}, True, "unavailable"),
            ("alias-collision", {"FAKE_SETTINGS_USAGE_OUT": json.dumps({
                "claude": {"status": "authenticated", "windows": [{"label": "Weekly", "usedPercent": 10, "resetsAt": None}]},
                "claude-code": {"status": "authenticated", "windows": [{"label": "Weekly", "usedPercent": 20, "resetsAt": None}]},
            })}, True, "unavailable"),
            ("duplicate-window-label", {"FAKE_SETTINGS_USAGE_OUT": json.dumps({
                "claude-code": {"status": "authenticated", "windows": [
                    {"label": "Weekly", "usedPercent": 10, "resetsAt": "2030-01-17T00:00:00Z"},
                    {"label": "Weekly", "usedPercent": 20, "resetsAt": "2030-01-18T00:00:00Z"},
                ]}
            })}, True, "unavailable"),
            ("empty-signed-in-windows", {"FAKE_SETTINGS_USAGE_OUT": json.dumps({
                "claude-code": {"status": "authenticated", "windows": []}
            })}, True, "unavailable"),
            ("signed-out-cli", {"FAKE_CLOUD_STATUS_EXIT": "1", "FAKE_CLOUD_STATUS_ERR": "Not signed in to Cloudroom",
                                "FAKE_SETTINGS_USAGE_EXIT": "1", "FAKE_SETTINGS_USAGE_ERR": "Not signed in"}, True, "signed-out"),
            ("missing-room-cli", {}, False, "unavailable"),
        ]
        for name, extra, include_fake, expected_status in bad_cases:
            with self.subTest(case=name):
                proc, body = self.run_usage(req, env_extra=extra, include_fake=include_fake)
                self.assert_valid_response(proc, body)
                lanes = self.by_lane(body)
                if name in ("negative-left", "malformed-json", "repeated-key", "signed-out-cli", "missing-room-cli"):
                    plan = lanes["cloudroom:plan:default"]
                    self.assertEqual(plan["status"], expected_status)
                    self.assertEqual(plan["windows"], [])
                if name != "negative-left":
                    claude = lanes["cloudroom:claude:main"]
                    self.assertEqual(claude["status"], expected_status)
                    self.assertEqual(claude["windows"], [])

        ambiguous_req = {"accounts": [{"label": "a", "harness": "claude"}, {"label": "b", "harness": "claude"}]}
        proc_amb, body_amb = self.run_usage(ambiguous_req)
        self.assert_valid_response(proc_amb, body_amb)
        lanes_amb = self.by_lane(body_amb)
        self.assertEqual(lanes_amb["cloudroom:claude:a"]["status"], "unavailable")
        self.assertEqual(lanes_amb["cloudroom:claude:b"]["status"], "unavailable")

        self.assertEqual(sorted(p.name for p in self.state.iterdir()), [run_file.name, lock_file.name])
        self.assertEqual(run_file.read_bytes(), run_bytes)
        self.assertEqual(lock_file.read_bytes(), lock_bytes)

        retry_proc, retry_body = self.run_usage(req)
        self.assert_valid_response(retry_proc, retry_body)
        retry_lanes = self.by_lane(retry_body)
        self.assertEqual(retry_lanes["cloudroom:plan:pro"]["left"], {"amount": 53000, "unit": "credits"})
        self.assertEqual(retry_lanes["cloudroom:claude:main"]["status"], "signed-in")
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), [run_file.name, lock_file.name])
        self.assertEqual(run_file.read_bytes(), run_bytes)
        self.assertEqual(lock_file.read_bytes(), lock_bytes)

    def test_invalid_usage_stdin_is_refused(self):
        bad_inputs = [
            ("not-json", "{bad", True),
            ("repeated-key", '{"accounts":[],"accounts":[]}', True),
            ("extra-token", {"accounts": [], "token": TOKEN}, False),
            ("credential-label", {"accounts": [{"label": TOKEN[:28], "harness": "claude"}]}, False),
            ("email-label", {"accounts": [{"label": "a@example.com", "harness": "claude"}]}, False),
            ("duplicate-account", {"accounts": [{"label": "work", "harness": "claude"}, {"label": "work", "harness": "claude"}]}, False),
            ("bad-profile-traversal", {"accounts": [{"label": "work", "harness": "claude", "profile": {"variable": "CLAUDE_CONFIG_DIR", "folder": "~/../etc"}}]}, False),
        ]
        for name, payload, raw in bad_inputs:
            with self.subTest(case=name):
                proc, body = self.run_usage(payload, raw=raw)
                self.assertEqual(proc.returncode, 1, body)
                self.assertNotEqual(body.get("error"), "unknown command", body)
                self.assertEqual(VALIDATE(body, KIT_SCHEMA["error"], KIT_SCHEMA), [], body)
                self.assertNotIn(TOKEN[:20], proc.stdout + proc.stderr)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
