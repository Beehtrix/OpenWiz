use std::fs;
#[cfg(unix)]
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::process::{Command, Stdio};

use serde_json::{Value, json};

use super::context::{Home, MARKER, check, fixtures};
use super::{ROOT, Sandbox, fixture_cli, place};

fn load_golden(name: &str) -> Value {
    let path = fixtures().join("reports").join(format!("{name}.json"));
    serde_json::from_str(&fs::read_to_string(&path).unwrap()).unwrap()
}

fn strip_cw3_triggers(mut agent: Value) -> Value {
    if let Some(items) = agent.get_mut("items").and_then(Value::as_array_mut) {
        for item in items {
            if item["kind"] == "skill" {
                item["triggers"] = json!({"state": "unknown", "reason": "not-read"});
            }
        }
    }
    agent
}

#[test]
fn cw2_golden_homes_match_golden_items_totals_and_schema() {
    for name in ["full", "moved"] {
        let home = Home::new(name);
        let before = home.tree();
        let out = home.run(&["context", "--json"]);
        assert_eq!(out.status.code(), Some(0), "{name}: {:?}", out);
        assert!(out.stderr.is_empty(), "{name}");
        let raw_json = String::from_utf8(out.stdout).unwrap();
        assert!(!raw_json.contains(MARKER), "{name}: leaked marker in json");
        assert!(
            !raw_json.contains("\"error\""),
            "{name}: error envelope on exit 0"
        );
        let report: Value = serde_json::from_str(&raw_json).unwrap();
        assert_eq!(check("report", &report), Vec::<String>::new(), "{name}");

        let golden = load_golden(name);
        let expected_agents: Vec<Value> = golden["agents"]
            .as_array()
            .unwrap()
            .iter()
            .cloned()
            .map(strip_cw3_triggers)
            .collect();
        assert_eq!(report["agents"], Value::Array(expected_agents), "{name}");
        assert_eq!(report["project"], golden["project"], "{name}");
        assert_eq!(report["estimate"], golden["estimate"], "{name}");

        let human = home.run(&["context"]);
        assert_eq!(human.status.code(), Some(0), "{name}");
        assert!(human.stderr.is_empty(), "{name}");
        let text = String::from_utf8(human.stdout).unwrap();
        assert!(!text.contains(MARKER), "{name}: leaked marker in text");
        assert!(text.contains("about "), "{name}: missing 'about' in {text}");
        if name == "full" {
            assert!(
                text.contains("Claude Code: about 182 tokens at launch, plus 1 unknown"),
                "{text}"
            );
            assert!(
                text.contains("Codex: about 74 tokens at launch, plus 2 unknown"),
                "{text}"
            );
            assert!(text.contains("synthetic-docs · unknown"), "{text}");
            assert!(!text.contains("synthetic-docs · about 0"), "{text}");
            assert!(!text.contains("synthetic-tracker · about 0"), "{text}");
        } else {
            assert!(
                text.contains("Claude Code: about 35 tokens at launch"),
                "{text}"
            );
            assert!(text.contains("Codex: not installed"), "{text}");
        }
        assert_eq!(home.tree(), before, "{name}: show modified home");
    }
}

#[test]
fn cw2_moved_codex_overrides_truncation_imports_and_trust_rules() {
    let sandbox = Sandbox::new();
    let root = sandbox.0.canonicalize().unwrap();
    let home = root.join("home");
    let proj = home.join("proj");
    let sub = proj.join("sub");
    let claude = home.join(".claude");
    let codex_moved = root.join("custom-codex");
    fs::create_dir_all(sub.join(".claude/skills/proj-skill")).unwrap();
    fs::create_dir_all(proj.join(".git")).unwrap();
    fs::create_dir_all(claude.join("skills/name-only-skill")).unwrap();
    fs::create_dir_all(claude.join("skills/user-only-skill")).unwrap();
    fs::create_dir_all(claude.join("skills/long-desc")).unwrap();
    fs::create_dir_all(codex_moved.join("skills/kept-by-last")).unwrap();
    fs::create_dir_all(codex_moved.join("skills/off-by-path")).unwrap();
    fs::create_dir_all(codex_moved.join("skills/.system/internal")).unwrap();
    fs::create_dir_all(proj.join(".codex/skills/untrusted-skill")).unwrap();

    fs::write(
        claude.join("settings.json"),
        r#"{"skillOverrides":{"name-only-skill":"off","user-only-skill":"user-invocable-only"}}"#,
    )
    .unwrap();
    fs::create_dir_all(proj.join(".claude")).unwrap();
    fs::write(
        proj.join(".claude/settings.local.json"),
        r#"{"skillOverrides":{"name-only-skill":"name-only"}}"#,
    )
    .unwrap();
    fs::write(
        home.join(".claude.json"),
        json!({
            "mcpServers": {"user-srv": {}},
            "projects": {proj.to_str().unwrap(): {"mcpServers": {"proj-srv": {}}}}
        })
        .to_string(),
    )
    .unwrap();

    fs::write(
        claude.join("skills/name-only-skill/SKILL.md"),
        "---\nname: name-only-skill\ndescription: Ignored when name-only.\n---\nBody\n",
    )
    .unwrap();
    fs::write(
        claude.join("skills/user-only-skill/SKILL.md"),
        "---\nname: user-only-skill\ndescription: On demand.\n---\nBody\n",
    )
    .unwrap();
    let long = "a".repeat(2000);
    fs::write(
        claude.join("skills/long-desc/SKILL.md"),
        format!("---\nname: long-desc\ndescription: {long}\nwhen_to_use: extra\n---\n"),
    )
    .unwrap();
    fs::write(
        sub.join(".claude/skills/proj-skill/SKILL.md"),
        "---\nname: proj-skill\ndescription: Subdir skill.\n---\n",
    )
    .unwrap();
    fs::write(
        proj.join("CLAUDE.md"),
        [
            "See @notes.md and email synthetic@example.invalid",
            "```",
            "@ignored.md",
            "```",
            "",
        ]
        .join("\n"),
    )
    .unwrap();
    fs::write(proj.join("notes.md"), "Imported body @deep.md\n").unwrap();
    fs::write(proj.join("deep.md"), "Deep note.\n").unwrap();
    fs::write(proj.join("ignored.md"), "Should not load.\n").unwrap();

    let off_path = codex_moved.join("skills/off-by-path");
    let kept_path = codex_moved.join("skills/kept-by-last");
    fs::write(
        codex_moved.join("config.toml"),
        format!(
            "project_doc_max_bytes = 12\n\
             project_doc_fallback_filenames = [\"TEAM.md\"]\n\
             [[skills.config]]\nname = \"kept-by-last\"\nenabled = false\n\
             [[skills.config]]\npath = \"{}\"\nenabled = true\n\
             [[skills.config]]\npath = \"{}\"\nenabled = false\n",
            kept_path.display(),
            off_path.display(),
        ),
    )
    .unwrap();
    fs::write(
        kept_path.join("SKILL.md"),
        "---\nname: kept-by-last\ndescription: Multi   space\tdesc.\n---\n",
    )
    .unwrap();
    fs::write(
        off_path.join("SKILL.md"),
        "---\nname: off-by-path\ndescription: Disabled.\n---\n",
    )
    .unwrap();
    fs::write(
        codex_moved.join("skills/.system/internal/SKILL.md"),
        "---\nname: internal\ndescription: System.\n---\n",
    )
    .unwrap();
    fs::write(
        proj.join(".codex/skills/untrusted-skill/SKILL.md"),
        "---\nname: untrusted-skill\ndescription: Untrusted.\n---\n",
    )
    .unwrap();
    fs::write(
        proj.join(".codex/config.toml"),
        "[mcp_servers.untrusted-srv]\ncommand = \"x\"\n",
    )
    .unwrap();
    fs::write(codex_moved.join("AGENTS.override.md"), "Override.\n").unwrap();
    fs::write(codex_moved.join("AGENTS.md"), "Fallback user.\n").unwrap();
    fs::write(proj.join("TEAM.md"), "0123456789abcdef0123456789").unwrap();

    let out = Command::new(fixture_cli())
        .args(["context", "--json"])
        .env_clear()
        .env("PATH", sandbox.0.join("bin"))
        .env("HOME", &home)
        .env("CLAUDE_CONFIG_DIR", "")
        .env("CODEX_HOME", &codex_moved)
        .current_dir(&sub)
        .stdin(Stdio::null())
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(0), "{:?}", out);
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(check("report", &report), Vec::<String>::new());

    let claude_entry = &report["agents"][0];
    assert_eq!(claude_entry["config_folder"], "default");
    let c_items = claude_entry["items"].as_array().unwrap();
    fn find<'a>(items: &'a [Value], name: &str) -> Option<&'a Value> {
        items.iter().find(|i| i["name"] == name)
    }
    assert_eq!(
        find(c_items, "name-only-skill").unwrap()["tokens"],
        json!({"state": "estimate", "value": 4})
    );
    assert_eq!(
        find(c_items, "user-only-skill").unwrap()["loads"],
        "on-demand"
    );
    assert_eq!(
        find(c_items, "long-desc").unwrap()["tokens"],
        json!({"state": "estimate", "value": 387})
    );
    assert!(find(c_items, "proj-skill").is_some());
    assert!(find(c_items, "notes.md").is_some());
    assert!(find(c_items, "deep.md").is_some());
    assert!(find(c_items, "ignored.md").is_none());
    assert_eq!(find(c_items, "user-srv").unwrap()["origin"], "user");
    assert_eq!(find(c_items, "proj-srv").unwrap()["origin"], "project");

    let codex_entry = &report["agents"][1];
    assert_eq!(codex_entry["config_folder"], "moved");
    let x_items = codex_entry["items"].as_array().unwrap();
    assert_eq!(
        find(x_items, "kept-by-last").unwrap()["tokens"],
        json!({"state": "estimate", "value": 8})
    );
    assert!(find(x_items, "off-by-path").is_none());
    assert!(find(x_items, "internal").is_none());
    assert!(find(x_items, "untrusted-skill").is_none());
    assert!(find(x_items, "untrusted-srv").is_none());
    assert!(find(x_items, "AGENTS.override.md").is_some());
    assert!(find(x_items, "AGENTS.md").is_none());
    assert_eq!(
        find(x_items, "TEAM.md").unwrap()["tokens"],
        json!({"state": "estimate", "value": 3})
    );
}

#[test]
fn cw2_failure_paths_report_unknown_never_zero_and_retry_preserves_files() {
    let home = Home::new("moved");
    let settings = home.cwd.join(".claude/settings.local.json");
    fs::create_dir_all(settings.parent().unwrap()).unwrap();
    fs::write(&settings, "{not json").unwrap();
    let bad = home.run(&["context", "--json"]);
    assert_eq!(bad.status.code(), Some(0));
    let report: Value = serde_json::from_slice(&bad.stdout).unwrap();
    assert_eq!(check("report", &report), Vec::<String>::new());
    assert_eq!(
        report["agents"][0],
        json!({"agent": "claude-code", "status": "unknown", "reason": "unreadable"})
    );
    let human = String::from_utf8(home.run(&["context"]).stdout).unwrap();
    assert!(human.contains("Claude Code: unknown (config folder is unreadable)"));
    assert_eq!(fs::read(&settings).unwrap(), b"{not json");

    fs::remove_file(&settings).unwrap();
    let retry = home.run(&["context", "--json"]);
    assert_eq!(retry.status.code(), Some(0));
    let report: Value = serde_json::from_slice(&retry.stdout).unwrap();
    assert_eq!(report["agents"][0]["status"], "installed");
    assert_eq!(report["agents"][0]["totals"]["known_tokens"], 35);

    #[cfg(unix)]
    {
        let skill = home
            .home
            .join(".config/claude-moved/skills/notes-helper/SKILL.md");
        fs::set_permissions(&skill, fs::Permissions::from_mode(0o000)).unwrap();
        let readable_anyway = fs::read(&skill).is_ok();
        if !readable_anyway {
            let out = home.run(&["context", "--json"]);
            assert_eq!(out.status.code(), Some(0));
            let r: Value = serde_json::from_slice(&out.stdout).unwrap();
            assert_eq!(check("report", &r), Vec::<String>::new());
            assert_eq!(
                r["agents"][0]["items"][0]["tokens"],
                json!({"state": "unknown", "reason": "unreadable"})
            );
            assert_eq!(r["agents"][0]["totals"]["unknown_items"], 1);
            assert_eq!(r["agents"][0]["totals"]["known_tokens"], 22);
        }
        fs::set_permissions(&skill, fs::Permissions::from_mode(0o600)).unwrap();
    }

    let err = home.run(&["context", "--bogus", "--json"]);
    assert_eq!(err.status.code(), Some(2));
    let env: Value = serde_json::from_slice(&err.stdout).unwrap();
    assert_eq!(env["schema"], "openwiz.cli-error.v1");
}

#[test]
fn cw2_show_makes_no_network_call_and_starts_no_child_process() {
    let home = Home::new("full");
    let bin = home.sandbox.0.join("bin");
    let trap = "#!/bin/sh\nprintf 'unexpected call: %s\\n' \"$0\" >> \"$CP1_CALLS\"\nexit 99\n";
    for prog in [
        "claude",
        "codex",
        "curl",
        "git",
        "sh",
        "synthetic-docs-server",
        "synthetic-tracker-server",
        "synthetic-search-server",
    ] {
        place::place_script(&bin.join(prog), trap);
    }
    for args in [&["context", "--json"][..], &["context"][..]] {
        let out = home.run(args);
        assert_eq!(out.status.code(), Some(0), "{args:?}");
    }
    assert!(
        !home.sandbox.0.join("calls").exists(),
        "show invoked a child process"
    );

    for file in [
        "crates/cli/src/context/loads.rs",
        "crates/cli/src/context/estimate.rs",
        "crates/cli/src/context/text.rs",
    ] {
        let src = fs::read_to_string(Path::new(ROOT).join(file)).unwrap();
        for banned in [
            "std::process",
            "Command::new",
            "std::net",
            "TcpStream",
            "UdpSocket",
        ] {
            assert!(!src.contains(banned), "{file} references {banned}");
        }
    }
}
