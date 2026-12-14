use super::{ROOT, fixture_cli, place};
use openwiz_core::model::Timestamp;
use openwiz_core::ops::Clock;
use serde_json::{Value, json};
use std::fs;
use std::os::unix::fs::{DirBuilderExt, PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

struct UsageHome {
    root: PathBuf,
    adapters: PathBuf,
}

impl UsageHome {
    fn new() -> Self {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let root = std::env::temp_dir().canonicalize().unwrap().join(format!(
            "openwiz usage 'case' {}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        let adapters = root.join("adapters");
        let mut directory = fs::DirBuilder::new();
        directory.recursive(true).mode(0o700);
        directory.create(root.join(".openwiz")).unwrap();
        directory.create(root.join("home")).unwrap();
        directory.create(&adapters).unwrap();
        Self { root, adapters }
    }

    fn write_settings(&self, doc: &Value) {
        fs::write(
            self.root.join(".openwiz/settings.json"),
            serde_json::to_vec(doc).unwrap(),
        )
        .unwrap();
    }

    fn install(&self, name: &str, script: &str) {
        let dir = self.adapters.join(name);
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(&dir)
            .unwrap();
        place::place_script(&dir.join("driver"), script);
    }

    fn run(&self, args: &[&str]) -> Output {
        self.command(args).output().unwrap()
    }

    fn command(&self, args: &[&str]) -> Command {
        self.command_at(fixture_cli(), args)
    }

    fn command_at(&self, cli: &Path, args: &[&str]) -> Command {
        let mut command = Command::new(cli);
        command
            .args(args)
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .env("HOME", self.root.join("home"))
            .env("OPENWIZ_ADAPTERS", &self.adapters)
            .current_dir(&self.root)
            .stdin(Stdio::null());
        command
    }
}

fn usage_settings(home: &UsageHome) {
    home.write_settings(&settings_doc(
        json!({"local": true}),
        json!({"demo": {"harness": "claude", "host": "local", "reserved": false}}),
        json!({}),
        "2030-01-10T00:00:00Z",
    ));
}

#[test]
fn usage_hardening_only_passes_supported_environment_on_success_and_failure() {
    let home = UsageHome::new();
    usage_settings(&home);
    let credentials = [
        "OPENWIZ_GITHUB_APP_KEY",
        "OPENWIZ_GITHUB_APP_ID",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "GITHUB_ENTERPRISE_TOKEN",
        "SYNTHETIC_UNLISTED_INPUT",
    ];
    let inputs = [
        ("CLAUDE_CONFIG_DIR", home.root.join("claude profile")),
        ("CODEX_HOME", home.root.join("codex profile")),
        ("TMPDIR", home.root.join("temporary")),
        ("XDG_CONFIG_HOME", home.root.join("config")),
    ];
    let path = format!(
        "{}:/usr/bin:/bin",
        home.root.join("synthetic bin").display()
    );
    let probe = r#"#!/usr/bin/env sh
test "$#" = 1 && test "$1" = usage || exit 90
cat > request.json
printf '%s\n' "$HOME" "$PATH" "$CLAUDE_CONFIG_DIR" "$CODEX_HOME" "$TMPDIR" "$XDG_CONFIG_HOME" "$TZ" > inputs
printf '%s\n' "${OPENWIZ_GITHUB_APP_KEY+x}${OPENWIZ_GITHUB_APP_ID+x}${GH_TOKEN+x}${GITHUB_TOKEN+x}${GH_ENTERPRISE_TOKEN+x}${GITHUB_ENTERPRISE_TOKEN+x}${SYNTHETIC_UNLISTED_INPUT+x}" > presence
"#;
    let success = format!("{probe}printf '%s\\n' '{SIGNED_IN}'\n");
    let failure = format!(
        "{probe}printf '%s\\n' 'synthetic-meter-error'\nprintf '%s\\n' 'synthetic-meter-stderr' >&2\nexit 7\n"
    );
    for (script, expected_status) in [(&success, "signed-in"), (&failure, "unavailable")] {
        home.install("local", script);
        let mut cmd = home.command(&["usage", "--record", "--json"]);
        cmd.env("PATH", &path).env("TZ", "UTC0");
        for name in credentials {
            cmd.env(name, "synthetic-credential-sentinel");
        }
        for (name, value) in &inputs {
            cmd.env(name, value);
        }
        let out = cmd.output().unwrap();
        assert_eq!(out.status.code(), Some(0));
        let doc: Value = serde_json::from_slice(&out.stdout).unwrap();
        check_usage_schema(&doc);
        assert_eq!(doc["lanes"][0]["status"], expected_status);
        if expected_status == "unavailable" {
            assert_eq!(doc["lanes"][0]["reason"], "probe-failed");
        }
        assert_eq!(
            fs::read_to_string(home.root.join("inputs")).unwrap(),
            format!(
                "{}\n{path}\n{}\n{}\n{}\n{}\nUTC0\n",
                home.root.join("home").display(),
                inputs[0].1.display(),
                inputs[1].1.display(),
                inputs[2].1.display(),
                inputs[3].1.display(),
            )
        );
        assert_eq!(
            fs::read_to_string(home.root.join("presence")).unwrap(),
            "\n",
            "unlisted variables reached the driver"
        );
        let req: Value =
            serde_json::from_slice(&fs::read(home.root.join("request.json")).unwrap()).unwrap();
        assert_eq!(
            req,
            json!({"accounts":[{"label":"demo","harness":"claude"}]})
        );
        assert!(out.stderr.is_empty());
        for bytes in [
            out.stdout,
            out.stderr,
            fs::read(home.root.join(".openwiz/usage/history.v1.jsonl")).unwrap(),
        ] {
            let text = String::from_utf8(bytes).unwrap();
            assert!(!text.contains("synthetic-credential-sentinel"));
            assert!(!text.contains("synthetic-meter-"));
        }
    }
}

const SIGNED_IN: &str = r#"{"schema":"openwiz.usage.v1","lanes":[{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":0,"resets_at":null}],"checked_at":"2099-01-01T00:00:00Z"}]}"#;

fn set_dir_mode(path: &Path, mode: u32) {
    assert!(path.is_dir(), "{} is not a directory", path.display());
    fs::set_permissions(path, fs::Permissions::from_mode(mode)).unwrap();
}

#[test]
fn usage_hardening_installed_current_selector() {
    let mut home = UsageHome::new();
    usage_settings(&home);
    let root = home.root.join("home/.local/lib/openwiz");
    let builds = root.join("state/service/builds");
    let build = builds.join("a".repeat(40));
    let current = root.join("current");
    let cli = current.join("openwiz");
    home.adapters = build.join("runtime/adapters");
    home.install("local", &json_driver(SIGNED_IN));
    place::place(fixture_cli(), &build.join("openwiz"));
    symlink(&build, &current).unwrap();
    home.adapters = current.join("runtime/adapters");
    let args = ["usage", "--json"];
    let check = |cmd: &mut Command, expected: &str| {
        let out = cmd.output().unwrap();
        assert!(out.status.success());
        let reply: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(reply["lanes"][0]["status"], expected);
        if expected == "unavailable" {
            assert_eq!(reply["lanes"][0]["reason"], "probe-failed");
        }
    };
    let mut installed = home.command_at(&cli, &args);
    check(&mut installed, "signed-in");
    check(installed.env_remove("OPENWIZ_ADAPTERS"), "signed-in");
    let refused = || check(&mut home.command(&args), "unavailable");
    let alias = builds.join("b".repeat(40));
    symlink(&build, &alias).unwrap();
    for target in [alias, build.strip_prefix(&root).unwrap().to_owned()] {
        fs::remove_file(&current).unwrap();
        symlink(target, &current).unwrap();
        refused();
    }
    fs::remove_file(&current).unwrap();
    symlink(&build, &current).unwrap();
    for path in [&root, &builds, &build] {
        set_dir_mode(path, 0o777);
        refused();
        set_dir_mode(path, 0o700);
    }
    let malformed = builds.join("not-a-source");
    fs::rename(&build, &malformed).unwrap();
    fs::remove_file(&current).unwrap();
    symlink(malformed, current).unwrap();
    refused();
}

#[test]
fn usage_hardening_refuses_unsafe_driver_locations() {
    let home = UsageHome::new();
    usage_settings(&home);
    home.install("local", "#!/bin/sh\nprintf ran > driver-ran\nexit 1\n");
    let dir = home.adapters.join("local");
    let executable = dir.join("driver");
    let refused = || {
        let out = home.run(&["usage", "--json"]);
        assert_eq!(out.status.code(), Some(0));
        let answer: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(answer["lanes"][0]["reason"], "probe-failed");
        assert!(
            !home.root.join("driver-ran").exists(),
            "unsafe usage driver ran"
        );
        assert!(!home.root.join(".openwiz/usage").exists());
    };
    for (path, mode) in [
        (&home.adapters, 0o775),
        (&dir, 0o777),
        (&executable, 0o775),
        (&executable, 0o600),
    ] {
        let old = fs::metadata(path).unwrap().permissions();
        fs::set_permissions(path, fs::Permissions::from_mode(mode)).unwrap();
        refused();
        fs::set_permissions(path, old).unwrap();
    }
    for path in [&executable, &dir, &home.adapters] {
        let actual = path.with_extension("real");
        fs::rename(path, &actual).unwrap();
        symlink(&actual, path).unwrap();
        refused();
        fs::remove_file(path).unwrap();
        fs::rename(actual, path).unwrap();
    }

    let installed = home.root.join("home/.local/lib/openwiz");
    fs::create_dir_all(&installed).unwrap();
    symlink(&home.adapters, installed.join("drivers")).unwrap();
    let out = home
        .command(&["usage", "--json"])
        .env_remove("OPENWIZ_ADAPTERS")
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(0));
    assert_eq!(
        serde_json::from_slice::<Value>(&out.stdout).unwrap()["lanes"][0]["reason"],
        "probe-failed"
    );
    assert!(!home.root.join("driver-ran").exists());

    let alias = home.root.join("alias");
    symlink(&home.root, &alias).unwrap();
    let out = home
        .command(&["usage", "--json"])
        .env("OPENWIZ_ADAPTERS", alias.join("adapters"))
        .output()
        .unwrap();
    fs::remove_file(alias).unwrap();
    assert_eq!(out.status.code(), Some(0));
    assert_eq!(
        serde_json::from_slice::<Value>(&out.stdout).unwrap()["lanes"][0]["reason"],
        "probe-failed"
    );
    assert!(!home.root.join("driver-ran").exists());

    let missing = home
        .command(&["usage", "--json"])
        .env("OPENWIZ_ADAPTERS", home.root.join("missing"))
        .output()
        .unwrap();
    assert_eq!(missing.status.code(), Some(0));
    assert_eq!(
        serde_json::from_slice::<Value>(&missing.stdout).unwrap()["lanes"][0]["reason"],
        "probe-failed"
    );
}

#[test]
fn usage_hardening_refuses_linked_history_and_preserves_records_on_retry() {
    let home = UsageHome::new();
    usage_settings(&home);
    home.install("local", "#!/bin/sh\nprintf ran > driver-ran\nexit 1\n");
    let args = ["usage", "--json", "--record"];
    assert_eq!(home.run(&args).status.code(), Some(0));
    let directory = home.root.join(".openwiz/usage");
    let history = directory.join("history.v1.jsonl");
    let original = fs::read_to_string(&history).unwrap();
    fs::remove_file(home.root.join("driver-ran")).unwrap();

    let refused = || {
        let out = home.run(&args);
        assert_eq!(out.status.code(), Some(1), "linked history was accepted");
        check_cli_error(
            &serde_json::from_slice(&out.stdout).unwrap(),
            1,
            "read_failed",
        );
        assert!(!home.root.join("driver-ran").exists());
    };
    let backup = home.root.join("previous.jsonl");
    fs::rename(&history, &backup).unwrap();
    symlink(&backup, &history).unwrap();
    refused();
    assert_eq!(fs::read_to_string(&backup).unwrap(), original);
    assert!(fs::symlink_metadata(&history).unwrap().is_symlink());
    fs::remove_file(&history).unwrap();
    fs::rename(&backup, &history).unwrap();

    for linked in [&directory, &home.root.join(".openwiz")] {
        let held = linked.with_extension("saved");
        fs::rename(linked, &held).unwrap();
        symlink(&held, linked).unwrap();
        refused();
        assert_eq!(fs::read_to_string(&history).unwrap(), original);
        fs::remove_file(linked).unwrap();
        fs::rename(&held, linked).unwrap();
    }
    assert_eq!(
        fs::metadata(&directory).unwrap().permissions().mode() & 0o777,
        0o700
    );
    assert_eq!(home.run(&["usage", "--json"]).status.code(), Some(0));
    assert_eq!(fs::read_to_string(&history).unwrap(), original);
    assert_eq!(home.run(&args).status.code(), Some(0));
    let after = fs::read_to_string(&history).unwrap();
    assert!(after.starts_with(&original));
    assert_eq!(after.lines().count(), 2);

    fs::remove_file(home.root.join("driver-ran")).unwrap();
    let malformed = format!("{after}{{\"synthetic-credential-sentinel\":0}}\n");
    fs::write(&history, &malformed).unwrap();
    let out = home.run(&args);
    assert_eq!(out.status.code(), Some(1));
    check_cli_error(
        &serde_json::from_slice(&out.stdout).unwrap(),
        1,
        "read_failed",
    );
    for stream in [&out.stdout, &out.stderr] {
        assert!(!String::from_utf8_lossy(stream).contains("synthetic-credential-sentinel"));
    }
    assert_eq!(fs::read_to_string(&history).unwrap(), malformed);
    assert!(!home.root.join("driver-ran").exists());
}

impl Drop for UsageHome {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

struct FixedClock(i64);
impl Clock for FixedClock {
    fn now(&self) -> Timestamp {
        Timestamp(self.0 * 1_000)
    }
    fn monotonic(&self) -> Instant {
        Instant::now()
    }
}

fn check_usage_schema(doc: &Value) {
    let mut child = Command::new("python3")
        .args([
            "-I",
            "-c",
            "import json, runpy, sys; from pathlib import Path; root = Path(sys.argv[1]); schema = json.loads((root / 'contracts/usage.v1.schema.json').read_text()); proof = runpy.run_path(str(root / 'contracts/fixtures/settings/test_fixtures.py')); errs = proof['errors'](json.load(sys.stdin), schema['$defs']['response'], schema); print('\\n'.join(errs)); sys.exit(1 if errs else 0)",
            ROOT,
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    use std::io::Write;
    child
        .stdin
        .take()
        .unwrap()
        .write_all(&serde_json::to_vec(doc).unwrap())
        .unwrap();
    let out = child.wait_with_output().unwrap();
    assert!(
        out.status.success(),
        "usage schema errors: {}{}\n{doc}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
}

fn check_cli_error(doc: &Value, code: i64, kind: &str) {
    let schema: Value = serde_json::from_str(
        &fs::read_to_string(Path::new(ROOT).join("contracts/cli.v1.schema.json")).unwrap(),
    )
    .unwrap();
    let errors = super::schema::validate(&schema, doc);
    assert!(errors.is_empty(), "cli error schema: {errors:?}\n{doc}");
    assert_eq!(
        (
            &doc["schema"],
            &doc["command"],
            &doc["exit_code"],
            &doc["error"]["kind"]
        ),
        (
            &json!("openwiz.cli-error.v1"),
            &json!("usage"),
            &json!(code),
            &json!(kind)
        )
    );
}

fn settings_doc(drivers: Value, accounts: Value, budgets: Value, changed_at: &str) -> Value {
    json!({
        "schema": "openwiz.settings.v1",
        "roles": { "orchestrator": "not set", "builder": "not set", "fixer": "follows builder", "reviewer": "waits", "small_builder": "follows builder" },
        "accounts": accounts,
        "hosts": { "home": { "orchestrator": "local", "builder": "local", "reviewer": "local" }, "overflow": null, "max_agents": null, "projects": {} },
        "drivers": drivers, "budgets": budgets, "keys": {}, "channels": { "t3": true },
        "telemetry": false, "updates": "ask", "version": 1, "changed_at": changed_at, "changed_by": "fill", "history": []
    })
}

fn json_driver(body: &str) -> String {
    format!("#!/bin/sh\ncat >/dev/null\nprintf '%s\\n' '{body}'\n")
}

#[test]
fn usage_merges_turned_on_drivers_skips_off_drivers_and_formats_text() {
    let home = UsageHome::new();
    home.write_settings(&settings_doc(
        json!({"local": true, "boat": true, "cloudroom": false}),
        json!({
            "demo": {
                "harness": "claude",
                "host": "local",
                "reserved": false,
                "profile": {"variable": "CLAUDE_CONFIG_DIR", "folder": "~/.claude-demo"}
            },
            "off-acct": {"harness": "claude", "host": "cloudroom", "reserved": false}
        }),
        json!({}),
        "2030-01-10T00:00:00Z",
    ));
    let stdin_capture = home.root.join("local-stdin.json");
    home.install("local", &format!(
        "#!/bin/sh\ncat > \"{}\"\nprintf '%s\\n' '{{\"schema\":\"openwiz.usage.v1\",\"lanes\":[{{\"lane\":\"local:claude:demo\",\"label\":\"demo\",\"driver\":\"local\",\"source\":\"claude /usage\",\"status\":\"signed-in\",\"windows\":[{{\"label\":\"Session\",\"used_percent\":0,\"resets_at\":\"2030-01-10T15:00:00Z\"}},{{\"label\":\"Weekly\",\"used_percent\":38.5,\"resets_at\":\"2030-01-13T00:00:00Z\"}}],\"checked_at\":\"2030-01-10T12:00:00Z\"}}]}}'\n",
        stdin_capture.display()
    ));
    home.install("boat", &json_driver(
        r#"{"schema":"openwiz.usage.v1","lanes":[{"lane":"boat:plan:demo","label":"demo","driver":"boat","source":"boat limits","status":"signed-in","windows":[{"label":"Plan period","used_percent":25,"resets_at":"2030-02-01T00:00:00Z"}],"checked_at":"2030-01-10T12:00:00Z","left":{"amount":5400,"unit":"seconds"}}]}"#,
    ));
    let off_trap = home.root.join("cloudroom-ran");
    home.install(
        "cloudroom",
        &format!(
            "#!/bin/sh\nprintf 'ran\\n' > \"{}\"\nexit 99\n",
            off_trap.display()
        ),
    );

    let out = home.run(&["usage", "--json"]);
    assert_eq!(
        out.status.code(),
        Some(0),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let doc: Value = serde_json::from_slice(&out.stdout).unwrap();
    check_usage_schema(&doc);
    assert!(!off_trap.exists() && !home.root.join(".openwiz/usage").exists());
    assert_eq!(
        serde_json::from_str::<Value>(&fs::read_to_string(&stdin_capture).unwrap()).unwrap(),
        json!({"accounts": [{"label": "demo", "harness": "claude", "profile": {"variable": "CLAUDE_CONFIG_DIR", "folder": "~/.claude-demo"}}]})
    );

    let lanes = doc["lanes"].as_array().unwrap();
    assert_eq!(lanes.len(), 3);
    assert_eq!(
        (&lanes[0]["lane"], &lanes[1]["lane"], &lanes[2]["lane"]),
        (
            &json!("boat:plan:demo"),
            &json!("local:claude:demo"),
            &json!("cloudroom:claude:off-acct")
        )
    );
    assert_eq!(
        (
            &lanes[2]["status"],
            &lanes[2]["reason"],
            &lanes[2]["message"]
        ),
        (
            &json!("unavailable"),
            &json!("driver-off"),
            &json!("driver off")
        )
    );

    let text = home.run(&["usage"]);
    assert_eq!(text.status.code(), Some(0));
    let stdout = String::from_utf8(text.stdout).unwrap();
    assert!(
        stdout.contains("demo · 0% of Session · resets 2030-01-10T15:00:00Z")
            && stdout.contains("38.5% of Weekly · resets 2030-01-13T00:00:00Z"),
        "{stdout}"
    );
    assert!(
        stdout.contains(
            "demo · 25% of Plan period · resets 2030-02-01T00:00:00Z · 5400 seconds left"
        ),
        "{stdout}"
    );
    assert!(
        stdout.contains("off-acct · unavailable: driver off"),
        "{stdout}"
    );
}

#[test]
fn usage_classifies_pace_at_contract_edges_and_amount_targets() {
    let home = UsageHome::new();
    home.write_settings(&settings_doc(
        json!({"local": true, "boat": true}),
        json!({"demo": {"harness": "claude", "host": "local", "reserved": false}}),
        json!({
            "local:claude:demo": {"amount": 60, "unit": "percent", "by": "2030-01-11T00:00:00Z"},
            "boat:plan:demo": {"amount": 1000, "unit": "seconds", "by": "2030-01-11T00:00:00Z"}
        }),
        "2030-01-10T00:00:00Z",
    ));
    fs::create_dir_all(home.root.join(".openwiz/usage")).unwrap();
    fs::write(home.root.join(".openwiz/usage/history.v1.jsonl"), concat!(
        r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":"2030-01-13T00:00:00Z"}],"checked_at":"2030-01-10T00:00:00Z"}"#, "\n",
        r#"{"lane":"boat:plan:demo","label":"demo","driver":"boat","source":"boat limits","status":"signed-in","windows":[{"label":"Plan period","used_percent":25,"resets_at":"2030-02-01T00:00:00Z"}],"checked_at":"2030-01-10T00:00:00Z","left":{"amount":5400,"unit":"seconds"}}"#, "\n"
    )).unwrap();

    for (used, exp_pace, boat_left, exp_boat_pace) in [
        (35.0, "on pace", 4900.0, Some("on pace")),
        (45.0, "on pace", 4950.0, Some("on pace")),
        (34.99, "behind", 4800.0, Some("ahead")),
        (45.01, "ahead", 6000.0, None),
    ] {
        home.install("local", &json_driver(&format!(r#"{{"schema":"openwiz.usage.v1","lanes":[{{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{{"label":"Weekly","used_percent":{used},"resets_at":"2030-01-13T00:00:00Z"}}],"checked_at":"2030-01-10T12:00:00Z"}}]}}"#)));
        home.install("boat", &json_driver(&format!(r#"{{"schema":"openwiz.usage.v1","lanes":[{{"lane":"boat:plan:demo","label":"demo","driver":"boat","source":"boat limits","status":"signed-in","windows":[{{"label":"Plan period","used_percent":35,"resets_at":"2030-02-01T00:00:00Z"}}],"checked_at":"2030-01-10T12:00:00Z","left":{{"amount":{boat_left},"unit":"seconds"}}}}]}}"#)));
        let out = home.run(&["usage", "--json"]);
        assert_eq!(out.status.code(), Some(0));
        let doc: Value = serde_json::from_slice(&out.stdout).unwrap();
        check_usage_schema(&doc);
        let lanes = doc["lanes"].as_array().unwrap();
        let claude = lanes
            .iter()
            .find(|l| l["lane"] == "local:claude:demo")
            .unwrap();
        assert_eq!(
            (&claude["pace"], &claude["margin"]),
            (&json!(exp_pace), &json!(5.0))
        );
        let boat = lanes
            .iter()
            .find(|l| l["lane"] == "boat:plan:demo")
            .unwrap();
        assert_eq!(
            (
                boat["margin"].as_f64(),
                boat.get("pace").and_then(Value::as_str)
            ),
            (Some(50.0), exp_boat_pace)
        );
    }

    fs::remove_file(home.root.join(".openwiz/usage/history.v1.jsonl")).unwrap();
    let doc: Value = serde_json::from_slice(&home.run(&["usage", "--json"]).stdout).unwrap();
    check_usage_schema(&doc);
    let claude = doc["lanes"]
        .as_array()
        .unwrap()
        .iter()
        .find(|l| l["lane"] == "local:claude:demo")
        .unwrap();
    assert!(
        claude.get("target").is_some()
            && claude.get("margin").is_some()
            && claude.get("pace").is_none()
    );
}

#[test]
fn usage_reports_unavailable_on_refusal_bad_json_spoof_no_usage_and_timeout() {
    let home = UsageHome::new();
    home.write_settings(&settings_doc(
        json!({"local": true, "boat": true, "ssh": true, "hang": true, "signal": true, "bad-interpreter": true}),
        json!({"demo": {"harness": "claude", "host": "local", "reserved": false}}),
        json!({}),
        "2030-01-10T00:00:00Z",
    ));
    home.install("local", "#!/bin/sh\nprintf 'not-json\\n'\n");
    home.install("boat", "#!/bin/sh\nprintf '{\"error\":\"unknown command\",\"next\":\"run one of: version, schema, start, wake, stop\"}\\n'\nexit 1\n");
    home.install(
        "ssh",
        "#!/bin/sh\nprintf '{\"error\":\"refused\",\"next\":\"retry\"}\\n'\nexit 1\n",
    );
    home.install("signal", "#!/bin/sh\nkill -TERM $$\n");
    home.install("bad-interpreter", "#!/synthetic-missing-interpreter\n");
    let hang_finished = home.root.join("hang-finished");
    home.install(
        "hang",
        &format!(
            "#!/bin/sh\nexec sleep 30\nprintf 'done\\n' > \"{}\"\n",
            hang_finished.display()
        ),
    );

    let mut out = Vec::new();
    let mut err = Vec::new();
    let code = openwiz_cli::usage::run_in(
        &home.root,
        Some(&home.adapters),
        &["--json".to_owned()],
        Duration::from_millis(150),
        &FixedClock(1_894_276_800),
        &mut out,
        &mut err,
    );
    assert_eq!(code, 0, "{}", String::from_utf8_lossy(&err));
    assert!(
        !hang_finished.exists(),
        "hanging driver must be killed on timeout"
    );
    let doc: Value = serde_json::from_slice(&out).unwrap();
    check_usage_schema(&doc);
    let lanes = doc["lanes"].as_array().unwrap();
    let find = |drv: &str| lanes.iter().find(|l| l["driver"] == drv).unwrap();
    assert_eq!(
        (&find("local")["reason"], &find("local")["message"]),
        (&json!("probe-failed"), &json!("probe failed"))
    );
    assert_eq!(
        (&find("boat")["reason"], &find("boat")["message"]),
        (
            &json!("no-usage-command"),
            &json!("the driver has no usage command")
        )
    );
    assert_eq!(
        (&find("ssh")["reason"], &find("ssh")["message"]),
        (&json!("probe-failed"), &json!("probe failed"))
    );
    assert_eq!(
        (&find("hang")["reason"], &find("hang")["message"]),
        (&json!("probe-failed"), &json!("probe failed"))
    );
    for driver in ["signal", "bad-interpreter"] {
        assert_eq!(find(driver)["reason"], "probe-failed");
    }

    home.install("local", &json_driver(r#"{"schema":"openwiz.usage.v1","lanes":[{"lane":"boat:claude:demo","label":"demo","driver":"boat","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":0,"resets_at":null}],"checked_at":"2030-01-10T12:00:00Z"}]}"#));
    out.clear();
    let code = openwiz_cli::usage::run_in(
        &home.root,
        Some(&home.adapters),
        &["--json".to_owned()],
        Duration::from_millis(150),
        &FixedClock(1_894_276_800),
        &mut out,
        &mut err,
    );
    assert_eq!(code, 0);
    let doc: Value = serde_json::from_slice(&out).unwrap();
    check_usage_schema(&doc);
    assert_eq!(
        doc["lanes"]
            .as_array()
            .unwrap()
            .iter()
            .find(|l| l["driver"] == "local")
            .unwrap()["reason"],
        "probe-failed"
    );
}

#[test]
fn usage_record_trims_14_days_preserves_on_failure_and_checks_cli_boundaries() {
    let home = UsageHome::new();
    let missing = home.run(&["usage", "--json"]);
    assert_eq!(missing.status.code(), Some(3));
    check_cli_error(
        &serde_json::from_slice(&missing.stdout).unwrap(),
        3,
        "not_found",
    );

    for bad in [
        &["usage", "--unknown", "--json"][..],
        &["usage", "--json", "--json"][..],
        &["usage", "--record", "--record", "--json"][..],
        &["usage", "lane", "--json"][..],
    ] {
        let res = home.run(bad);
        assert_eq!(res.status.code(), Some(2), "{bad:?}");
        check_cli_error(&serde_json::from_slice(&res.stdout).unwrap(), 2, "usage");
    }

    home.write_settings(&settings_doc(
        json!({"local": true}),
        json!({"demo": {"harness": "claude", "host": "local", "reserved": false}}),
        json!({}),
        "2030-01-10T00:00:00Z",
    ));
    home.install("local", &json_driver(r#"{"schema":"openwiz.usage.v1","lanes":[{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":40,"resets_at":"2030-01-31T00:00:00Z"}],"checked_at":"2030-01-24T00:00:00Z"}]}"#));

    let hist_dir = home.root.join(".openwiz/usage");
    let hist_file = hist_dir.join("history.v1.jsonl");
    fs::create_dir_all(&hist_dir).unwrap();
    let too_old = r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":10,"resets_at":"2030-01-31T00:00:00Z"}],"checked_at":"2030-01-09T23:59:59Z"}"#;
    let exact_edge = r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":"2030-01-31T00:00:00Z"}],"checked_at":"2030-01-10T00:00:00Z"}"#;
    let initial = format!("{too_old}\n{exact_edge}\n");
    fs::write(&hist_file, &initial).unwrap();

    assert_eq!(home.run(&["usage", "--json"]).status.code(), Some(0));
    assert_eq!(fs::read_to_string(&hist_file).unwrap(), initial);

    set_dir_mode(&hist_dir, 0o500);
    let fail_rec = home.run(&["usage", "--record", "--json"]);
    set_dir_mode(&hist_dir, 0o700);
    assert_eq!(fail_rec.status.code(), Some(1));
    check_cli_error(
        &serde_json::from_slice(&fail_rec.stdout).unwrap(),
        1,
        "read_failed",
    );
    assert_eq!(fs::read_to_string(&hist_file).unwrap(), initial);

    let (mut out, mut err) = (Vec::new(), Vec::new());
    let now_2030_01_24 = openwiz_core::usage::parse_utc("2030-01-24T00:00:00Z").unwrap();
    let code = openwiz_cli::usage::run_in(
        &home.root,
        Some(&home.adapters),
        &["--record".to_owned(), "--json".to_owned()],
        Duration::from_secs(5),
        &FixedClock(now_2030_01_24),
        &mut out,
        &mut err,
    );
    assert_eq!(code, 0, "{}", String::from_utf8_lossy(&err));
    check_usage_schema(&serde_json::from_slice(&out).unwrap());
    let after = fs::read_to_string(&hist_file).unwrap();
    assert_eq!(after.lines().count(), 2, "{after}");
    assert!(
        !after.contains("2030-01-09T23:59:59Z")
            && after.contains("2030-01-10T00:00:00Z")
            && after.contains("2030-01-24T00:00:00Z")
    );

    fs::write(&hist_file, "{bad json\n").unwrap();
    let bad = home.run(&["usage", "--json"]);
    assert_eq!(bad.status.code(), Some(1));
    check_cli_error(
        &serde_json::from_slice(&bad.stdout).unwrap(),
        1,
        "read_failed",
    );
    assert_eq!(fs::read_to_string(&hist_file).unwrap(), "{bad json\n");
    fs::write(&hist_file, &after).unwrap();
    assert_eq!(
        home.run(&["usage", "--json", "--record"]).status.code(),
        Some(0)
    );
}
