use std::fs;
use std::path::Path;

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

fn scenario(name: &str) -> (std::process::Command, std::path::PathBuf, Value) {
    let (dir, path) = crate::support::fakes_on_path(name);
    let fixtures = Path::new(crate::support::FIXTURES);
    let width = fixtures.join("width");
    let codex = "| Setting | Value | `room-cli thread spawn` flag |\n| --- | --- | --- |\n| Harness | Codex | `--provider codex` |\n| Model | Sol | `--model gpt-6.1-sol` |\n| Effort | High | `--reasoning-level high` |\n";
    let claude = "| Setting | Value | `room-cli thread spawn` flag |\n| --- | --- | --- |\n| Harness | Claude | `--provider claude-code` |\n| Model | Opus | `--model claude-opus-5-5` |\n| Effort | High | `--reasoning-level high` |\n";
    let fleet_md = format!(
        "## Builder\n| Setting | Value | `room-cli thread spawn` flag |\n| --- | --- | --- |\n| Harness | Claude Code | `--provider claude-code` |\n| Model | Opus | `--model claude-opus-5-5` |\n| Effort | XHigh | `--reasoning-level xhigh` |\n## Reviewer\n{codex}## CI checks\n| Check | Runs | Required on |\n| --- | --- | --- |\n| `rust` | tests | `main` |\n## Standing merge rules\n| Pull request | Review | Merged by, and when |\n| --- | --- | --- |\n| A ticket in an approved plan graph | its reviewer | The loop, as soon as the reviewer's APPROVE names that exact commit and CI is green |\n\n## Builder for small tickets\n{codex}## Reviewer for Claude-built\n{codex}## Reviewer for GPT-built\n{claude}## GitHub identity\n| Setting | Value |\n| --- | --- |\n| Record authors | `openwiz[bot]`, `syn-owner` |\n"
    );
    let approval = r#"**Plan graph approved by Robin, 2026-10-30, revision 1:** "approved"

| Ticket | Title | Blocked by | Label |
| --- | --- | --- | --- |
| #10 | Synthetic 10 | none | ready-for-agent |
| #11 | Synthetic 11 | #10 | ready-for-agent |
| #12 | Synthetic 12 | #11 | ready-for-agent |

Fingerprint: `2f6d206ae7bc2974a78dacf2838a14c8310c3f16478cccd944e7d1ae263b9fbc`

```text
plan-graph revision v2
spec #9 body sha256 f4279a56b475c816dd898074a251925d6423ee796eb774081536c88eb7fdf9df
ticket #10 blocked-by none body sha256 404147f9a973f6f9a7d15522ea61dac8c1a201e3620e6f99d5e785db953d3aa3 title Synthetic 10
ticket #11 blocked-by #10 body sha256 4355c3e2ad57a5e88d1bb204034467ebd9df7dbc486061bd0391634cb7398e8d title Synthetic 11
ticket #12 blocked-by #11 body sha256 e42593bf34c6de632055616b584478cb0142fef45ad6720d974d24ba693e91b1 title Synthetic 12
```
"#;
    let comments = json!([{"issue_url":"https://example.invalid/api/v3/repos/synthetic/example/issues/9",
        "id":100,"author":"syn-owner","created":1793400000000_u64,"updated":1793400000000_u64,"body":approval}]);
    let mut scenario: Value =
        serde_json::from_slice(&fs::read(width.join("scenario.json")).unwrap()).unwrap();
    let responses = scenario["responses"].as_array_mut().unwrap();
    responses.push(json!({"argv":["api", "repos/{owner}/{repo}/contents/docs/agents/fleet.md?ref=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "--header", "Accept: application/vnd.github.raw+json"],"stdout":fleet_md}));
    responses.push(json!({"argv":["api", "repos/{owner}/{repo}/issues/comments?per_page=100&page=1", "--jq", "map({issue_url,id,author: (.user.login // null),body,created: (.created_at | fromdateiso8601 * 1000),updated: (.updated_at | fromdateiso8601 * 1000)})"],"stdout":comments.to_string()}));
    fs::write(dir.join("scenario.json"), scenario.to_string()).unwrap();
    fs::write(
        dir.join("fake-gh.scenario"),
        dir.join("scenario.json").to_str().unwrap(),
    )
    .unwrap();
    fs::write(
        dir.join("fake-room-cli.scenario"),
        fixtures
            .join("../room-cli-0.43.1/normal/scenario.json")
            .to_str()
            .unwrap(),
    )
    .unwrap();
    let mut cmd = std::process::Command::new(crate::support::openwiz_release());
    cmd.current_dir(&dir)
        .env("PATH", path)
        .env(
            "OPENWIZ_STATE_DIR",
            std::env::temp_dir()
                .join(format!("openwiz-{name}-{}", std::process::id()))
                .join("state"),
        )
        .env_remove("OPENWIZ_FLEET_TICK_WIDTH")
        .args(["fleet", "tick", "--json", "--dry-run"]);
    let rows = serde_json::from_slice(&fs::read(width.join("issues.json")).unwrap()).unwrap();
    (cmd, dir.join("issues.json"), rows)
}

fn tick(cmd: &mut std::process::Command, path: &Path, rows: &Value) -> Value {
    fs::write(path, serde_json::to_vec(rows).unwrap()).unwrap();
    let out = cmd.output().unwrap();
    assert!(out.status.success() && out.stderr.is_empty(), "{out:?}");
    let doc: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(
        crate::schema::validate(&tick_schema(), &doc),
        Vec::<String>::new()
    );
    doc["width"].clone()
}

#[test]
fn k2_live_blockers_and_pairwise_path_collisions() {
    let (mut cmd, path, mut rows) = scenario("k2-live");
    assert_eq!(
        tick(&mut cmd, &path, &rows),
        json!({"startable":1,"total":3,"share":0.3333,"collisions":[]})
    );
    rows[1]["state"] = json!("CLOSED");
    assert_eq!(
        tick(&mut cmd, &path, &rows),
        json!({"startable":1,"total":2,"share":0.5,"collisions":[]})
    );
    rows[1]["state"] = json!("OPEN");
    for i in [2, 3] {
        rows[i]["blockedBy"] = rows[1]["blockedBy"].clone();
    }
    assert_eq!(
        tick(&mut cmd, &path, &rows),
        json!({"startable":3,"total":3,"share":1.0,"collisions":[]})
    );
    for i in [1, 2, 3] {
        rows[i]["body"] =
            json!("## Owned paths\n- `src/hub.rs`\n- `src/hub.rs`\n## Examples\n- `ignored`");
    }
    assert_eq!(
        tick(&mut cmd, &path, &rows)["collisions"],
        json!([
            {"path":"src/hub.rs","tickets":[10,11]},
            {"path":"src/hub.rs","tickets":[10,12]},
            {"path":"src/hub.rs","tickets":[11,12]}
        ])
    );
    rows[1]["body"] =
        json!("## Owned paths\n- `src/` (shared: exports)\n- `other` in `synthetic/elsewhere`");
    rows[2]["body"] = json!("## Owned paths\n- `src/hub.rs` (shared)\n- `other`");
    assert_eq!(
        tick(&mut cmd, &path, &rows)["collisions"],
        json!([
            {"path":"src/hub.rs","tickets":[10,12]},
            {"path":"src/hub.rs","tickets":[11,12]}
        ])
    );
    rows[3]["state"] = json!("CLOSED");
    assert_eq!(
        tick(&mut cmd, &path, &rows),
        json!({"startable":2,"total":2,"share":1.0,"collisions":[]})
    );
    rows[1]["body"] = json!(
        "## Owned paths\n- `src/`\n- `lib/a*.rs`\n- `lib/*.md`\n<!--\n- `notes`\n-->\n```\n- `example`\n```"
    );
    rows[2]["body"] = json!(
        "## Owned paths\n- `src/*.rs`\n- `lib/abc.rs` in `Synthetic/Example` (see `src/`)\n- `notes`, `example`"
    );
    assert_eq!(
        tick(&mut cmd, &path, &rows)["collisions"],
        json!([
            {"path":"lib/abc.rs","tickets":[10,11]},
            {"path":"src/*.rs","tickets":[10,11]}
        ])
    );
    rows[1]["state"] = json!("CLOSED");
    rows[2]["state"] = json!("CLOSED");
    assert_eq!(
        tick(&mut cmd, &path, &rows),
        json!({"startable":0,"total":0,"share":0.0,"collisions":[]})
    );
}

#[test]
fn k2_failed_inventory_retries_without_changes_and_off_matches_main() {
    let (mut cmd, path, rows) = scenario("k2-retry");
    let keep = path.with_file_name("keep.txt");
    fs::write(&keep, "unchanged").unwrap();
    let mut duplicate = rows.clone();
    duplicate.as_array_mut().unwrap().push(rows[1].clone());
    for bad in [None, Some(duplicate)] {
        if let Some(bad) = bad {
            fs::write(&path, bad.to_string()).unwrap();
        }
        let out = cmd.output().unwrap();
        assert!(
            out.status.code() == Some(1) && !out.stderr.is_empty(),
            "{out:?}"
        );
        let error: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(error["error"]["kind"], "read_failed");
        assert!(error.get("width").is_none());
    }
    assert_eq!(tick(&mut cmd, &path, &rows)["startable"], 1);
    let out = cmd.env("OPENWIZ_FLEET_TICK_WIDTH", "0").output().unwrap();
    assert!(out.status.success() && out.stderr.is_empty(), "{out:?}");
    let doc: Value = serde_json::from_slice(&out.stdout).unwrap();
    let expected = r#"{
  "actions": [],
  "default_branch": "main",
  "mode": "dry_run",
  "planned_at": 0,
  "rules": {
    "builder": {
      "effort": "xhigh",
      "harness": "claude-code",
      "model": "claude-opus-5-5"
    },
    "builder_small": {
      "effort": "high",
      "harness": "codex",
      "model": "gpt-6.1-sol"
    },
    "ci_checks": [
      {
        "name": "rust",
        "required_on": [
          "main"
        ]
      }
    ],
    "merge": "adr_0008",
    "reviewer_claude": {
      "effort": "high",
      "harness": "codex",
      "model": "gpt-6.1-sol"
    },
    "reviewer_gpt": {
      "effort": "high",
      "harness": "claude-code",
      "model": "claude-opus-5-5"
    }
  },
  "schema": "openwiz.fleet-tick.v1"
}
"#
    .replace(
        "\"planned_at\": 0",
        &format!("\"planned_at\": {}", doc["planned_at"].as_u64().unwrap()),
    );
    assert_eq!(out.stdout, expected.as_bytes());
    assert_eq!(fs::read_to_string(keep).unwrap(), "unchanged");
    assert_eq!(fs::read(path).unwrap(), serde_json::to_vec(&rows).unwrap());
}

#[test]
fn k2_fleet_tick_schema_validates_width_fixtures_and_refuses_bad_shapes() {
    let schema = tick_schema();
    assert_eq!(crate::schema::lint(&schema), Vec::<String>::new());

    for rel in [
        "valid/with-width.json",
        "valid/with-all-preview-fields.json",
    ] {
        let errors = crate::schema::validate(&schema, &fixture(rel));
        assert!(errors.is_empty(), "{rel}: {errors:#?}");
    }

    let mut zero_total = fixture("valid/with-width.json");
    zero_total["width"] = json!({"startable": 0, "total": 0, "share": 0.0, "collisions": []});
    assert_eq!(
        crate::schema::validate(&schema, &zero_total),
        Vec::<String>::new()
    );

    assert!(
        !crate::schema::validate(&schema, &fixture("invalid/width-negative-share.json")).is_empty(),
        "schema accepted invalid/width-negative-share.json"
    );

    let base = fixture("valid/with-width.json");
    type Mutation = (&'static str, fn(&mut Value));
    let mutations: [Mutation; 8] = [
        ("width missing collisions", |v| {
            v["width"].as_object_mut().unwrap().remove("collisions");
        }),
        ("width extra key", |v| {
            v["width"]["extra"] = json!(true);
        }),
        ("width positional array", |v| {
            v["width"] = json!([2, 3, 0.6667, []]);
        }),
        ("width negative startable", |v| {
            v["width"]["startable"] = json!(-1);
        }),
        ("width string share", |v| {
            v["width"]["share"] = json!("0.5");
        }),
        ("collision empty path", |v| {
            v["width"]["collisions"][0]["path"] = json!("");
        }),
        ("collision zero ticket", |v| {
            v["width"]["collisions"][0]["tickets"] = json!([0, 962]);
        }),
        ("collision extra key", |v| {
            v["width"]["collisions"][0]["extra"] = json!(1);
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
