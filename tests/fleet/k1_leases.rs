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

const LEASES: &str = "tests/fixtures/github/leases/cases.json";
const WRITE_WORDS: &[&str] = &[
    "-X",
    "--method",
    "-f",
    "-F",
    "--field",
    "--raw-field",
    "--input",
    "close",
    "comment",
    "edit",
    "merge",
    "create",
    "delete",
    "reopen",
];

struct Tick {
    stdout: Vec<u8>,
    calls: Vec<Vec<String>>,
    answered: Vec<Value>,
}

fn tick_with(name: &str, issues: Value, prs: Value, comments: Value) -> Tick {
    let (dir, path) = crate::support::fakes_on_path(name);
    let codex = "| Setting | Value | `room-cli thread spawn` flag |\n| --- | --- | --- |\n| Harness | Codex | `--provider codex` |\n| Model | Sol | `--model gpt-6.1-sol` |\n| Effort | High | `--reasoning-level high` |\n";
    let claude = codex
        .replace(
            "Codex | `--provider codex`",
            "Claude | `--provider claude-code`",
        )
        .replace(
            "Sol | `--model gpt-6.1-sol`",
            "Opus | `--model claude-opus-5-5`",
        );
    let fleet_md = format!(
        "## Builder\n{claude}## Reviewer\n{codex}## CI checks\n| Check | Runs | Required on |\n| --- | --- | --- |\n| `rust` | tests | `main` |\n## Standing merge rules\n| Pull request | Review | Merged by, and when |\n| --- | --- | --- |\n| A ticket in an approved plan graph | its reviewer | The loop, as soon as the reviewer's APPROVE names that exact commit and CI is green |\n\n## Builder for small tickets\n{codex}## Reviewer for Claude-built\n{codex}## Reviewer for GPT-built\n{claude}## GitHub identity\n| Setting | Value |\n| --- | --- |\n| Record authors | `openwiz[bot]`, `syn-owner` |\n"
    );
    let responses = json!([
        {"argv": ["repo", "view", "--json", "defaultBranchRef,nameWithOwner,url"],
         "stdout": "{\"defaultBranchRef\":{\"name\":\"main\"},\"nameWithOwner\":\"synthetic/example\",\"url\":\"https://example.invalid/synthetic/example\"}"},
        {"argv": ["repo", "view", "--json", "nameWithOwner,isPrivate"], "stdout": "{\"nameWithOwner\":\"synthetic/example\",\"isPrivate\":false}"},
        {"argv": ["issue", "list", "--state", "all", "--limit", "1000", "--json", "blockedBy,body,id,labels,milestone,number,state,subIssues,title"], "stdout": issues.to_string()},
        {"argv": ["pr", "list", "--state", "all", "--limit", "1000", "--json", "baseRefName,closingIssuesReferences,headRefName,headRefOid,isDraft,mergeCommit,mergedAt,number,state,title"], "stdout": prs.to_string()},
        {"argv": ["api", "repos/{owner}/{repo}/git/ref/heads/main", "--jq", "{sha: .object.sha}"], "stdout": "{\"sha\":\"0000000000000000000000000000000000000001\"}"},
        {"argv": ["api", "repos/{owner}/{repo}/contents/docs/agents/fleet.md?ref=0000000000000000000000000000000000000001", "--header", "Accept: application/vnd.github.raw+json"], "stdout": fleet_md},
        {"argv": ["api", "repos/{owner}/{repo}/issues/comments?per_page=100&page=1", "--jq", "map({issue_url,id,author: (.user.login // null),body,created: (.created_at | fromdateiso8601 * 1000),updated: (.updated_at | fromdateiso8601 * 1000)})"], "stdout": comments.to_string()}
    ]);
    let gh_scenario = dir.join("gh-scenario.json");
    let scenario = json!({"synthetic_assumptions": ["Synthetic open tickets and pull requests with lease records"], "responses": responses});
    fs::write(&gh_scenario, serde_json::to_vec(&scenario).unwrap()).unwrap();
    fs::write(dir.join("fake-gh.scenario"), gh_scenario.to_str().unwrap()).unwrap();
    let room =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("fixtures/room-cli-0.43.1/normal/scenario.json");
    fs::write(dir.join("fake-room-cli.scenario"), room.to_str().unwrap()).unwrap();
    let state = std::env::temp_dir().join(format!("openwiz-{name}-{}", std::process::id()));
    let _ = fs::remove_dir_all(&state);
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&state)
        .unwrap();
    let out = Command::new(crate::support::openwiz_release())
        .args(["fleet", "tick", "--dry-run", "--json"])
        .current_dir(&dir)
        .env("PATH", path)
        .env("OPENWIZ_STATE_DIR", state.join("state"))
        .output()
        .unwrap();
    let _ = fs::remove_dir_all(&state);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(
        out.stderr.is_empty(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let log = fs::read_to_string(dir.join("gh-invocations.log")).unwrap_or_default();
    let calls = log
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    let answered = responses
        .as_array()
        .unwrap()
        .iter()
        .map(|r| r["argv"].clone())
        .collect();
    Tick {
        stdout: out.stdout,
        calls,
        answered,
    }
}

fn ms(utc: &str) -> u64 {
    openwiz_core::usage::parse_utc(utc).unwrap() as u64 * 1000
}

fn lease_world(with_records: bool) -> (Value, Value, Value, Value) {
    let cases: Value =
        serde_json::from_str(&fs::read_to_string(Path::new(ROOT).join(LEASES)).unwrap()).unwrap();
    let beat = ms(cases["synthetic_beat"].as_str().unwrap());
    let (mut issues, mut prs, mut comments) = (vec![], vec![], vec![]);
    for (i, c) in cases["synthetic_leases"]
        .as_array()
        .unwrap()
        .iter()
        .enumerate()
    {
        let t = c["synthetic_ticket"].as_u64().unwrap();
        let pr = c["synthetic_pr"].as_u64().unwrap();
        let (login, until) = (
            c["synthetic_login"].as_str().unwrap(),
            c["synthetic_until"].as_str().unwrap(),
        );
        issues.push(json!({"blockedBy": {"nodes": [], "totalCount": 0}, "body": "Synthetic ticket body.\n", "id": format!("syn-issue-{t}"), "labels": [], "milestone": null, "number": t, "state": "OPEN", "subIssues": {"nodes": [], "totalCount": 0}, "title": format!("Synthetic ticket {t}")}));
        prs.push(json!({"baseRefName": "main", "closingIssuesReferences": [{"id": format!("syn-issue-{t}"), "number": t, "repository": {"id": "syn-repo-0001", "name": "example", "owner": {"id": "syn-owner-0001", "login": "synthetic"}}, "url": format!("https://example.invalid/synthetic/example/issues/{t}")}], "headRefName": format!("room/syn-{t}"), "headRefOid": "e".repeat(40), "isDraft": false, "mergeCommit": null, "mergedAt": null, "number": pr, "state": "OPEN", "title": format!("Synthetic PR {pr}")}));
        let body = if with_records {
            format!("launch-fleet: lease {login} until {until}")
        } else {
            "launch-fleet: started".to_owned()
        };
        comments.push(json!({"issue_url": format!("https://example.invalid/api/v3/repos/synthetic/example/issues/{t}"), "id": 9000 + i, "author": "openwiz[bot]", "body": body, "created": beat, "updated": beat}));
        comments.push(json!({"issue_url": format!("https://example.invalid/api/v3/repos/synthetic/example/issues/{t}"), "id": 9100 + i, "author": "syn-stranger", "body": "launch-fleet: lease syn-stranger until 2099-01-01T00:00:00Z", "created": beat + 1, "updated": beat + 1}));
    }
    (json!(issues), json!(prs), json!(comments), json!(beat))
}

fn assert_read_only(tick: &Tick) {
    assert_eq!(tick.calls.len(), tick.answered.len(), "{:?}", tick.calls);
    for argv in &tick.answered {
        let made = tick.calls.iter().filter(|c| json!(c) == *argv).count();
        assert_eq!(made, 1, "read {argv} made {made} times");
    }
    for call in &tick.calls {
        assert!(
            !call.iter().any(|w| WRITE_WORDS.contains(&w.as_str())),
            "write-shaped gh call: {call:?}"
        );
    }
}

#[test]
fn k1_tick_previews_fresh_expired_bot_and_expired_human_leases_end_to_end() {
    let (issues, prs, comments, beat) = lease_world(true);
    let tick = tick_with("k1-leases", issues, prs, comments);
    assert_read_only(&tick);
    let doc: Value = serde_json::from_slice(&tick.stdout).expect("valid JSON");
    let lease = |t: u64, pr: u64, login: &str, kind: &str, until: &str| json!({"ticket": t, "pr": pr, "builder_login": login, "kind": kind, "last_beat_at": beat, "expires_at": ms(until)});
    assert_eq!(
        doc["leases"],
        json!([
            lease(961, 1961, "syn-bot[bot]", "bot", "2099-01-01T00:00:00Z"),
            lease(962, 1962, "syn-bot[bot]", "bot", "2026-01-01T00:00:00Z"),
            lease(963, 1963, "syn-human", "human", "2026-01-01T00:00:00Z"),
        ])
    );
    assert_eq!(
        doc["reap"],
        json!([{"pr": 1962, "reason": "lease expired", "action": "comment-close"}])
    );
    assert_eq!(
        crate::schema::validate(&tick_schema(), &doc),
        Vec::<String>::new(),
        "{doc}"
    );

    let (issues, prs, comments, _) = lease_world(false);
    let bare = tick_with("k1-leases-none", issues, prs, comments);
    assert_read_only(&bare);
    let mut without = doc.clone();
    let bare_doc: Value = serde_json::from_slice(&bare.stdout).expect("valid JSON");
    let obj = without.as_object_mut().unwrap();
    obj.remove("leases");
    obj.remove("reap");
    obj.insert("planned_at".into(), bare_doc["planned_at"].clone());
    let mut expected = serde_json::to_vec_pretty(&without).unwrap();
    expected.push(b'\n');
    assert_eq!(
        String::from_utf8_lossy(&bare.stdout),
        String::from_utf8_lossy(&expected)
    );
}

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

#[test]
#[should_panic(expected = "write-shaped gh call")]
fn k1_read_only_check_refuses_a_planted_gh_write() {
    let close = vec!["pr".to_owned(), "close".to_owned(), "1962".to_owned()];
    assert_read_only(&Tick {
        stdout: vec![],
        answered: vec![json!(close)],
        calls: vec![close],
    });
}

// catches: the preview re-filtering record authors case-sensitively after the
// graph's case-insensitive check, so a record author whose login GitHub returns
// with capitals loses its leases and its reap candidate end to end (R3).
#[test]
fn k1_tick_keeps_leases_from_a_capitalised_record_author_login() {
    let (issues, prs, mut comments, _) = lease_world(true);
    for c in comments.as_array_mut().unwrap() {
        if c["author"] == "openwiz[bot]" {
            c["author"] = json!("OpenWiz[bot]");
        }
    }
    let tick = tick_with("k1-leases-case", issues, prs, comments);
    assert_read_only(&tick);
    let doc: Value = serde_json::from_slice(&tick.stdout).expect("valid JSON");
    let tickets: Vec<_> = doc["leases"]
        .as_array()
        .expect("leases[] present")
        .iter()
        .map(|l| l["ticket"].as_u64().unwrap())
        .collect();
    assert_eq!(tickets, vec![961, 962, 963]);
    assert_eq!(
        doc["reap"],
        json!([{"pr": 1962, "reason": "lease expired", "action": "comment-close"}])
    );
}
