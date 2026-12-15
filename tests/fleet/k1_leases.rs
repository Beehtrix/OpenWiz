use std::fs;
use std::os::unix::fs::DirBuilderExt;
use std::path::Path;
use std::process::Command;

use serde_json::{Value, json};

const ROOT: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/..");

fn tick_schema() -> Value {
    let text = fs::read_to_string(Path::new(ROOT).join("contracts/fleet-tick.v1.schema.json"))
        .expect("fleet-tick schema");
    serde_json::from_str(&text).expect("fleet-tick schema is JSON")
}

fn fixture(rel: &str) -> Value {
    let text = fs::read_to_string(
        Path::new(ROOT)
            .join("contracts/fixtures/fleet-tick")
            .join(rel),
    )
    .unwrap_or_else(|e| panic!("fixture {rel}: {e}"));
    serde_json::from_str(&text).unwrap_or_else(|e| panic!("fixture {rel} JSON: {e}"))
}

fn contract_example() -> Value {
    let md = fs::read_to_string(Path::new(ROOT).join("contracts/fleet-tick.v1.md"))
        .expect("fleet-tick contract");
    let start = md.find("```json\n").expect("json example start") + "```json\n".len();
    let end = md[start..].find("\n```").expect("json example end") + start;
    serde_json::from_str(&md[start..end]).expect("contract example JSON")
}

#[test]
#[ignore = "placeholder for v0.1.5 K1 lease preview"]
fn k1_leases_preview_placeholder() {}

#[test]
fn k1_fleet_tick_schema_validates_old_and_lease_reap_fixtures() {
    let schema = tick_schema();
    assert_eq!(crate::schema::lint(&schema), Vec::<String>::new());

    for (name, value) in [
        ("contract example", contract_example()),
        (
            "minimal-no-preview",
            fixture("valid/minimal-no-preview.json"),
        ),
        (
            "with-leases-and-reap",
            fixture("valid/with-leases-and-reap.json"),
        ),
        (
            "with-all-preview-fields",
            fixture("valid/with-all-preview-fields.json"),
        ),
    ] {
        let errors = crate::schema::validate(&schema, &value);
        assert!(errors.is_empty(), "{name}: {errors:#?}");
    }

    let mut empty_arrays = fixture("valid/minimal-no-preview.json");
    empty_arrays["leases"] = json!([]);
    empty_arrays["reap"] = json!([]);
    assert_eq!(
        crate::schema::validate(&schema, &empty_arrays),
        Vec::<String>::new()
    );

    for bad in [
        "invalid/lease-bad-kind.json",
        "invalid/reap-bad-action.json",
    ] {
        let errors = crate::schema::validate(&schema, &fixture(bad));
        assert!(!errors.is_empty(), "schema accepted {bad}");
    }

    let base = fixture("valid/with-leases-and-reap.json");
    type Mutation = (&'static str, fn(&mut Value));
    let mutations: [Mutation; 10] = [
        ("lease missing expires_at", |v| {
            v["leases"][0].as_object_mut().unwrap().remove("expires_at");
        }),
        ("lease unexpected key", |v| {
            v["leases"][0]["extra"] = json!(true);
        }),
        ("lease tagged kind object", |v| {
            v["leases"][0]["kind"] = json!({"bot": null});
        }),
        ("lease zero ticket", |v| {
            v["leases"][0]["ticket"] = json!(0);
        }),
        ("lease string pr", |v| {
            v["leases"][0]["pr"] = json!("1961");
        }),
        ("lease negative last_beat_at", |v| {
            v["leases"][0]["last_beat_at"] = json!(-1);
        }),
        ("lease malformed login", |v| {
            v["leases"][0]["builder_login"] = json!("-bad login");
        }),
        ("reap empty reason", |v| {
            v["reap"][0]["reason"] = json!("");
        }),
        ("reap tagged action object", |v| {
            v["reap"][0]["action"] = json!({"requeue": null});
        }),
        ("reap unexpected key", |v| {
            v["reap"][0]["extra"] = json!(1);
        }),
    ];
    for (what, mutate) in mutations {
        let mut bad = base.clone();
        mutate(&mut bad);
        assert!(
            !crate::schema::validate(&schema, &bad).is_empty(),
            "schema accepted: {what}"
        );
    }
}

#[test]
fn k1_tick_cli_output_omits_empty_preview_fields_byte_for_byte() {
    let (dir, path) = crate::support::fakes_on_path("k1-empty-preview");
    let gh_scenario = dir.join("gh-scenario.json");
    let codex = "| Setting | Value | `room-cli thread spawn` flag |\n| --- | --- | --- |\n| Harness | Codex | `--provider codex` |\n| Model | Sol | `--model gpt-6.1-sol` |\n| Effort | High | `--reasoning-level high` |\n";
    let claude = "| Setting | Value | `room-cli thread spawn` flag |\n| --- | --- | --- |\n| Harness | Claude | `--provider claude-code` |\n| Model | Opus | `--model claude-opus-5-5` |\n| Effort | High | `--reasoning-level high` |\n";
    let fleet_md = format!(
        "## Builder\n| Setting | Value | `room-cli thread spawn` flag |\n| --- | --- | --- |\n| Harness | Claude Code | `--provider claude-code` |\n| Model | Opus | `--model claude-opus-5-5` |\n| Effort | XHigh | `--reasoning-level xhigh` |\n## Reviewer\n{codex}## CI checks\n| Check | Runs | Required on |\n| --- | --- | --- |\n| `rust` | tests | `main` |\n## Standing merge rules\n| Pull request | Review | Merged by, and when |\n| --- | --- | --- |\n| A ticket in an approved plan graph | its reviewer | The loop, as soon as the reviewer's APPROVE names that exact commit and CI is green |\n\n## Builder for small tickets\n{codex}## Reviewer for Claude-built\n{codex}## Reviewer for GPT-built\n{claude}## GitHub identity\n| Setting | Value |\n| --- | --- |\n| Record authors | `openwiz[bot]`, `syn-owner` |\n"
    );
    fs::write(&gh_scenario, serde_json::to_vec(&json!({
        "synthetic_assumptions": ["An empty synthetic repository for empty preview fields"],
        "responses": [
            {"argv": ["repo", "view", "--json", "defaultBranchRef,nameWithOwner,url"],
             "stdout": "{\"defaultBranchRef\":{\"name\":\"main\"},\"nameWithOwner\":\"synthetic/example\",\"url\":\"https://example.invalid/synthetic/example\"}"},
            {"argv": ["issue", "list", "--state", "all", "--limit", "1000", "--json", "blockedBy,body,id,labels,milestone,number,state,subIssues,title"], "stdout": "[]"},
            {"argv": ["pr", "list", "--state", "all", "--limit", "1000", "--json", "baseRefName,closingIssuesReferences,headRefName,headRefOid,isDraft,mergeCommit,mergedAt,number,state,title"], "stdout": "[]"},
            {"argv": ["api", "repos/{owner}/{repo}/git/ref/heads/main", "--jq", "{sha: .object.sha}"], "stdout": "{\"sha\":\"0000000000000000000000000000000000000001\"}"},
            {"argv": ["api", "repos/{owner}/{repo}/contents/docs/agents/fleet.md?ref=0000000000000000000000000000000000000001", "--header", "Accept: application/vnd.github.raw+json"], "stdout": fleet_md},
            {"argv": ["api", "repos/{owner}/{repo}/issues/comments?per_page=100&page=1", "--jq", "map({issue_url,id,author: (.user.login // null),body,created: (.created_at | fromdateiso8601 * 1000),updated: (.updated_at | fromdateiso8601 * 1000)})"], "stdout": "[]"}
        ]
    })).unwrap()).unwrap();
    fs::write(dir.join("fake-gh.scenario"), gh_scenario.to_str().unwrap()).unwrap();
    let room_scenario =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("fixtures/room-cli-0.43.1/normal/scenario.json");
    fs::write(
        dir.join("fake-room-cli.scenario"),
        room_scenario.to_str().unwrap(),
    )
    .unwrap();
    let state_root = std::env::temp_dir().join(format!("openwiz-k1-{}", std::process::id()));
    let _ = fs::remove_dir_all(&state_root);
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&state_root)
        .unwrap();
    let out = Command::new(crate::support::openwiz_release())
        .args(["fleet", "tick", "--dry-run", "--json"])
        .current_dir(&dir)
        .env("PATH", path)
        .env("OPENWIZ_STATE_DIR", state_root.join("state"))
        .output()
        .unwrap();
    let _ = fs::remove_dir_all(&state_root);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(out.stderr.is_empty());
    let doc: Value = serde_json::from_slice(&out.stdout).expect("valid JSON");
    let obj = doc.as_object().expect("JSON object");
    for absent in ["leases", "reap", "width"] {
        assert!(
            !obj.contains_key(absent),
            "empty preview field leaked into output: {absent}"
        );
    }
    let schema = tick_schema();
    assert_eq!(
        crate::schema::validate(&schema, &doc),
        Vec::<String>::new(),
        "{doc}"
    );
    let mut expected = serde_json::to_vec_pretty(&doc).unwrap();
    expected.push(b'\n');
    assert_eq!(out.stdout, expected);
}
