use super::{ROOT, Sandbox, schema};
use serde_json::{Value, json};
use std::os::unix::fs::PermissionsExt;
use std::{fs, path::Path, process::Output};

const FLEET: &str = "docs/agents/fleet.md";
const SETTINGS: &str = ".openwiz/settings.json";

fn fixture(rel: &str) -> String {
    fs::read_to_string(Path::new(ROOT).join("contracts/fixtures").join(rel)).unwrap()
}

fn doc(rel: &str) -> Value {
    serde_json::from_str(&fixture(rel)).unwrap()
}

fn validate_show(value: &Value) {
    let mut contract: Value = serde_json::from_str(
        &fs::read_to_string(Path::new(ROOT).join("contracts/models.v1.schema.json")).unwrap(),
    )
    .unwrap();
    contract["$ref"] = json!("#/$defs/show_report");
    contract.as_object_mut().unwrap().remove("oneOf");
    assert_eq!(
        schema::validate(&contract, value),
        Vec::<String>::new(),
        "{value}"
    );
}

fn validate_cli_error(value: &Value) {
    let contract: Value = serde_json::from_str(
        &fs::read_to_string(Path::new(ROOT).join("contracts/cli.v1.schema.json")).unwrap(),
    )
    .unwrap();
    assert_eq!(
        schema::validate(&contract, value),
        Vec::<String>::new(),
        "{value}"
    );
}

fn show_json(output: Output) -> Value {
    assert_eq!(
        output.status.code(),
        Some(0),
        "stdout: {}\nstderr: {}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    let stdout = String::from_utf8(output.stdout).unwrap();
    assert!(stdout.ends_with('\n'), "{stdout}");
    let value: Value = serde_json::from_str(&stdout).unwrap();
    validate_show(&value);
    assert_ne!(value["schema"], "openwiz.cli-error.v1");
    value
}

fn failed_json(output: Output, code: i32, kind: &str) -> (Value, String) {
    assert_eq!(
        output.status.code(),
        Some(code),
        "stdout: {}\nstderr: {}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    let value: Value = serde_json::from_slice(&output.stdout).unwrap();
    validate_cli_error(&value);
    assert_eq!(value["schema"], "openwiz.cli-error.v1");
    assert_eq!(value["command"], "models");
    assert_eq!(value["error"]["kind"], kind);
    (value, String::from_utf8(output.stderr).unwrap())
}

fn home_with(fleet: Option<&str>, settings: Option<&[u8]>) -> Sandbox {
    let sandbox = Sandbox::new();
    if let Some(text) = fleet {
        fs::create_dir_all(sandbox.0.join("docs/agents")).unwrap();
        fs::write(sandbox.0.join(FLEET), text).unwrap();
    }
    if let Some(bytes) = settings {
        fs::create_dir_all(sandbox.0.join(".openwiz")).unwrap();
        fs::write(sandbox.0.join(SETTINGS), bytes).unwrap();
    }
    sandbox
}

#[test]
fn models_show_follows_settings_over_fleet_md_and_names_source() {
    let case = doc("models/settings/case.json");
    let fleet = fixture("models/settings/fleet.md");
    let settings_bytes = serde_json::to_vec_pretty(&case["settings"]).unwrap();
    let want = doc("models/settings/show.json");
    let sandbox = home_with(Some(&fleet), Some(&settings_bytes));

    for argv in [
        &["models", "show", "--json"][..],
        &["models", "show", "--host", "local", "--json"],
        &["models", "show", "--json", "--host", "local"],
    ] {
        let got = show_json(sandbox.run(argv));
        assert_eq!(got, want, "{argv:?}");
        assert_eq!(got["source"], "settings");
    }

    let text_out = sandbox.run(&["models", "show"]);
    assert_eq!(text_out.status.code(), Some(0));
    let text = String::from_utf8(text_out.stdout).unwrap();
    for line in [
        "Source: settings (.openwiz/settings.json)",
        "Orchestrator: Sol 6.2 High on Codex (codex gpt-6.2-sol high)",
        "Builder: Sol 6.2 Medium on Codex (codex gpt-6.2-sol medium)",
        "Reviewer: Opus 5.5 High on Claude Code (claude-code claude-opus-5-5 high)",
        "Small builder: follows Builder: Sol 6.2 Medium on Codex (codex gpt-6.2-sol medium)",
        "Fixer: Sonnet 5.5 Medium on Claude Code (claude-code claude-sonnet-5-5 medium)",
        "Review of Claude-built work: Builder: Sol 6.2 Medium on Codex (codex gpt-6.2-sol medium)",
        "Review of GPT-built work: Reviewer: Opus 5.5 High on Claude Code (claude-code claude-opus-5-5 high)",
        "Fix round for a Claude builder: Fixer: Sonnet 5.5 Medium on Claude Code (claude-code claude-sonnet-5-5 medium)",
        "Fix round for a GPT builder: waits",
    ] {
        assert!(text.lines().any(|l| l == line), "{line:?} not in:\n{text}");
    }

    assert_eq!(fs::read_to_string(sandbox.0.join(FLEET)).unwrap(), fleet);
    assert_eq!(fs::read(sandbox.0.join(SETTINGS)).unwrap(), settings_bytes);
    assert!(!sandbox.0.join("calls").exists());

    let settings_only = home_with(None, Some(&settings_bytes));
    assert_eq!(
        show_json(settings_only.run(&["models", "show", "--json"])),
        want
    );
    assert!(!settings_only.0.join("calls").exists());
}

#[test]
fn models_show_falls_back_to_fleet_md_and_reads_full_settings_fixture() {
    let fleet = fixture("models/settings/fleet.md");
    let want_fleet = doc("models/settings/fleet-show.json");
    let without_dir = home_with(Some(&fleet), None);
    assert_eq!(
        show_json(without_dir.run(&["models", "show", "--json"])),
        want_fleet
    );
    let text = String::from_utf8(without_dir.run(&["models", "show"]).stdout).unwrap();
    assert!(
        text.lines()
            .any(|l| l == "Source: fleet.md (docs/agents/fleet.md)"),
        "{text}"
    );

    fs::create_dir_all(without_dir.0.join(".openwiz")).unwrap();
    assert_eq!(
        show_json(without_dir.run(&["models", "show", "--json"])),
        want_fleet
    );
    assert!(!without_dir.0.join("calls").exists());

    let full_bytes = fixture("settings/valid/full.json").into_bytes();
    let existing = home_with(Some(&fleet), Some(&full_bytes));
    let shown = show_json(existing.run(&["models", "show", "--json"]));
    assert_eq!(shown["source"], "settings");
    assert_eq!(shown["file"], SETTINGS);
    assert_eq!(shown["read"], "settings");
    assert_eq!(shown["roles"]["orchestrator"]["choice"]["effort"], "high");
    assert_eq!(
        shown["roles"]["fixer"]["choice"]["model"],
        "claude-sonnet-5-5"
    );
    assert_eq!(shown["roles"]["small_builder"]["follows"], "builder");
    assert_eq!(fs::read(existing.0.join(SETTINGS)).unwrap(), full_bytes);
    assert_eq!(fs::read_to_string(existing.0.join(FLEET)).unwrap(), fleet);
    assert!(!existing.0.join("calls").exists());

    let new_file_bytes = fixture("settings/valid/new-file.json").into_bytes();
    let new_home = home_with(Some(&fleet), Some(&new_file_bytes));
    let new_shown = show_json(new_home.run(&["models", "show", "--json"]));
    assert_eq!(new_shown["source"], "settings");
    assert_eq!(new_shown["roles"]["small_builder"]["follows"], "builder");
    assert_eq!(new_shown["roles"]["fixer"]["follows"], "builder");
    assert_eq!(
        new_shown["roles"]["fixer"]["choice"],
        new_shown["roles"]["builder"]["choice"]
    );
    assert!(!new_home.0.join("calls").exists());
}

#[test]
fn models_show_refuses_same_family_reviewer_in_settings() {
    let case = doc("models/settings/case.json");
    let fleet = fixture("models/settings/fleet.md");
    let cases = [
        (
            "fixture same_family",
            serde_json::to_vec_pretty(&case["same_family"]).unwrap(),
        ),
        (
            "fixture same_family_fallback",
            serde_json::to_vec_pretty(&case["same_family_fallback"]).unwrap(),
        ),
        (
            "contract reviewer-builder-family",
            fixture("settings/invalid/reviewer-builder-family.json").into_bytes(),
        ),
        (
            "contract reviewer-fallback-builder-family",
            fixture("settings/invalid/reviewer-fallback-builder-family.json").into_bytes(),
        ),
    ];
    for (label, bytes) in cases {
        let sandbox = home_with(Some(&fleet), Some(&bytes));
        let (_, err) = failed_json(sandbox.run(&["models", "show", "--json"]), 1, "read_failed");
        assert!(err.contains("ADR 0008"), "{label}: {err}");
        let plain = sandbox.run(&["models", "show"]);
        assert_eq!(plain.status.code(), Some(1), "{label}");
        assert!(plain.stdout.is_empty(), "{label}");
        assert_eq!(fs::read_to_string(sandbox.0.join(FLEET)).unwrap(), fleet);
        assert_eq!(fs::read(sandbox.0.join(SETTINGS)).unwrap(), bytes);
        assert!(!sandbox.0.join("calls").exists());
    }
}

#[test]
fn models_show_refuses_broken_duplicate_linked_and_unreadable_settings_and_recovers() {
    let case = doc("models/settings/case.json");
    let fleet = fixture("models/settings/fleet.md");
    let valid_bytes = serde_json::to_vec_pretty(&case["settings"]).unwrap();
    let want = doc("models/settings/show.json");
    let dup = format!(
        "{{\"schema\":\"openwiz.settings.v1\",{}",
        String::from_utf8(valid_bytes.clone())
            .unwrap()
            .trim_start()
            .strip_prefix('{')
            .unwrap()
    );
    let mut positional = case["settings"].clone();
    positional["roles"]["builder"] = json!(["codex", "gpt-6.2-sol", "medium", "codex-work", []]);
    let invalid_payloads: [(&str, Vec<u8>); 7] = [
        ("duplicate key", dup.into_bytes()),
        (
            "positional array role",
            serde_json::to_vec(&positional).unwrap(),
        ),
        (
            "truncated json",
            b"{\"schema\":\"openwiz.settings.v1\"".to_vec(),
        ),
        (
            "reserved account",
            fixture("settings/invalid/reserved-in-role.json").into_bytes(),
        ),
        (
            "unknown field",
            fixture("settings/invalid/unknown-field.json").into_bytes(),
        ),
        (
            "reviewer waits",
            fixture("settings/valid/new-file-one-family.json").into_bytes(),
        ),
        (
            "roles not set",
            fixture("settings/valid/new-file-nothing-signed-in.json").into_bytes(),
        ),
    ];
    for (label, bytes) in invalid_payloads {
        let sandbox = home_with(Some(&fleet), Some(&bytes));
        let (_, err) = failed_json(sandbox.run(&["models", "show", "--json"]), 1, "read_failed");
        assert!(err.starts_with("openwiz: models show: "), "{label}: {err}");
        assert_eq!(fs::read(sandbox.0.join(SETTINGS)).unwrap(), bytes);
        assert_eq!(fs::read_to_string(sandbox.0.join(FLEET)).unwrap(), fleet);
    }

    let linked = home_with(Some(&fleet), None);
    let outside = linked.0.join("outside.json");
    fs::write(&outside, &valid_bytes).unwrap();
    fs::create_dir_all(linked.0.join(".openwiz")).unwrap();
    std::os::unix::fs::symlink(&outside, linked.0.join(SETTINGS)).unwrap();
    failed_json(linked.run(&["models", "show", "--json"]), 1, "read_failed");

    let linked_dir = home_with(Some(&fleet), None);
    let other_dir = linked_dir.0.join("elsewhere");
    fs::create_dir_all(&other_dir).unwrap();
    fs::write(other_dir.join("settings.json"), &valid_bytes).unwrap();
    std::os::unix::fs::symlink(&other_dir, linked_dir.0.join(".openwiz")).unwrap();
    failed_json(
        linked_dir.run(&["models", "show", "--json"]),
        1,
        "read_failed",
    );

    let as_dir = home_with(Some(&fleet), None);
    fs::create_dir_all(as_dir.0.join(SETTINGS)).unwrap();
    failed_json(as_dir.run(&["models", "show", "--json"]), 1, "read_failed");

    let retry = home_with(Some(&fleet), Some(&valid_bytes));
    let path = retry.0.join(SETTINGS);
    fs::set_permissions(&path, fs::Permissions::from_mode(0o000)).unwrap();
    failed_json(retry.run(&["models", "show", "--json"]), 1, "read_failed");
    fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
    assert_eq!(fs::read(&path).unwrap(), valid_bytes);
    assert_eq!(show_json(retry.run(&["models", "show", "--json"])), want);
    failed_json(
        retry.run(&["models", "show", "--json", "--json"]),
        2,
        "usage",
    );
    assert!(!retry.0.join("calls").exists());
}
