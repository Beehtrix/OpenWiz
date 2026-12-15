use openwiz_core::messaging::sha256_hex;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use super::{ROOT, Sandbox, schema};

const T3_FIXTURES: &str = "contracts/fixtures/wizloops/t3";

fn load_json(path: &Path) -> Value {
    serde_json::from_str(&fs::read_to_string(path).unwrap()).unwrap()
}

fn copy_tree(src: &Path, dst: &Path) {
    super::dirs::private_dir_all(dst).unwrap();
    for entry in fs::read_dir(src).unwrap() {
        let (from, to) = {
            let e = entry.unwrap();
            (e.path(), dst.join(e.file_name()))
        };
        if from.is_dir() {
            copy_tree(&from, &to);
        } else {
            fs::copy(&from, &to).unwrap();
        }
    }
}

fn collect_files(dir: &Path, out: &mut Vec<PathBuf>) {
    for entry in fs::read_dir(dir).unwrap() {
        let p = entry.unwrap().path();
        if p.is_dir() {
            collect_files(&p, out);
        } else {
            out.push(p);
        }
    }
}

fn write_ctx(sb: &Sandbox, name: &str, root: &Path, srv: &Value, list: &Value) -> PathBuf {
    let ctx = json!({
        "list": list, "server": srv["server"], "thread": srv["thread"],
        "project_root": root.to_str().unwrap(), "state": srv["state"], "now": srv["now"],
    });
    let path = sb.0.join(name);
    fs::write(&path, ctx.to_string()).unwrap();
    path
}

fn plan_json(sb: &Sandbox, args: &[&str]) -> (i32, Value) {
    let mut argv = vec!["loop", "plan"];
    argv.extend(args);
    argv.push("--json");
    let out = sb.run(&argv);
    let code = out.status.code().unwrap();
    let stdout = String::from_utf8(out.stdout).unwrap();
    assert!(stdout.ends_with('\n') && stdout.lines().count() == 1);
    let doc: Value = serde_json::from_str(&stdout).unwrap();
    let schema_name = if doc["schema"] == "openwiz.cli-error.v1" {
        "cli.v1.schema.json"
    } else {
        "loop-cli.v1.schema.json"
    };
    let against = load_json(&Path::new(ROOT).join("contracts").join(schema_name));
    assert_eq!(schema::lint(&against), Vec::<String>::new());
    assert_eq!(
        schema::validate(&against, &doc),
        Vec::<String>::new(),
        "{doc:#}"
    );
    assert_eq!(doc["exit_code"], code);
    assert!(!sb.0.join("calls").exists());
    (code, doc)
}

#[test]
fn pinned_t3_files_match_readme_sha256_record() {
    let root = Path::new(ROOT);
    let readme = fs::read_to_string(root.join("contracts/fixtures/wizloops/README.md")).unwrap();
    let mut recorded = BTreeMap::new();
    let mut in_sha = false;
    for line in readme.lines() {
        if line == "```sha256" {
            in_sha = true;
        } else if in_sha && line == "```" {
            in_sha = false;
        } else if in_sha {
            let (hash, rel) = line.split_once("  ").unwrap();
            recorded.insert(rel.to_owned(), hash.to_owned());
        }
    }
    let mut required = vec![
        root.join("contracts/wizloops-runner.v1.md"),
        root.join("contracts/wizloops-t3.v1.md"),
    ];
    collect_files(&root.join(T3_FIXTURES), &mut required);
    required.sort();
    assert!(required.len() >= 40);
    for path in required {
        let rel = path.strip_prefix(root).unwrap().to_str().unwrap();
        let expected = recorded.get(rel).unwrap();
        assert_eq!(&sha256_hex(&fs::read(&path).unwrap()), expected, "{rel}");
    }
}

#[test]
fn every_pinned_t3_plan_fixture_matches_json_and_schema() {
    let sb = Sandbox::new();
    let project_root = sb.0.join("project");
    let dir = project_root.join("adapters/fixtures/t3");
    copy_tree(&Path::new(ROOT).join(T3_FIXTURES), &dir);
    let srv = load_json(&dir.join("server.json"));
    let mut cases: Vec<String> = fs::read_dir(&dir)
        .unwrap()
        .filter_map(|e| {
            let s = e.unwrap().file_name().into_string().ok()?;
            let stem = s.strip_suffix(".json")?;
            (stem != "server").then(|| stem.to_owned())
        })
        .collect();
    cases.sort();
    let mut checked = 0;
    for case in cases {
        let md = dir.join(format!("{case}.md"));
        if !md.exists() {
            continue;
        }
        let exp = load_json(&dir.join(format!("{case}.json")));
        let ctx = write_ctx(
            &sb,
            &format!("ctx-{case}.json"),
            &project_root,
            &srv,
            &exp["list"],
        );
        let md_s = md.to_str().unwrap();
        let (code, doc) = plan_json(
            &sb,
            &[md_s, "--runner", "t3", "--context", ctx.to_str().unwrap()],
        );
        assert_eq!(doc["schema"], "openwiz.loop-plan-t3.v1", "{case}");
        assert_eq!(doc["unmanaged"], exp["plan"]["unmanaged"], "{case}");
        let item = &doc["items"][0];
        assert_eq!(item["file"], md_s, "{case}");
        if let Some(refusals) = exp["plan"].get("refusals") {
            assert_eq!(code, 5, "{case}");
            assert_eq!(item["action"], "refused", "{case}");
            let want: Vec<Value> = refusals
                .as_array()
                .unwrap()
                .iter()
                .map(|r| json!({"file": md_s, "code": r["code"], "field": r["field"], "message": r["message"]}))
                .collect();
            assert_eq!(item["refusals"], Value::Array(want), "{case}");
        } else if let Some(unchanged) = exp["plan"].get("unchanged") {
            assert_eq!(code, 0, "{case}");
            assert_eq!(item["action"], "unchanged", "{case}");
            assert_eq!(item["unchanged"], *unchanged, "{case}");
        } else {
            let want = &exp["plan"]["schedule_task"];
            let act = if want.get("scheduledTaskId").is_some() {
                "update"
            } else {
                "create"
            };
            assert_eq!(code, 0, "{case}");
            assert_eq!(item["action"], act, "{case}");
            assert_eq!(item["schedule_task"], *want, "{case}");
        }
        checked += 1;
    }
    assert_eq!(checked, 21);
}

#[test]
fn text_output_folder_input_and_orphans_are_reported_without_writes() {
    let sb = Sandbox::new();
    let project_root = sb.0.join("project");
    let loops_dir = project_root.join("loops");
    super::dirs::private_dir_all(&loops_dir).unwrap();
    let src = Path::new(ROOT).join(T3_FIXTURES);
    fs::copy(src.join("once-at.md"), loops_dir.join("once-at.md")).unwrap();
    fs::copy(
        src.join("cron-monthly.md"),
        loops_dir.join("cron-monthly.md"),
    )
    .unwrap();
    let srv = load_json(&src.join("server.json"));
    let list = json!({"tasks": [
        {"scheduledTaskId": "task-orphan", "title": "Removed loop [wizloop:old-loop]", "prompt": "Old", "boundThreadId": null, "freshSession": true, "schedule": {"type": "webhook"}},
        {"scheduledTaskId": "task-hand", "title": "Manual task", "prompt": "Say hello", "boundThreadId": null, "freshSession": true, "schedule": {"type": "webhook"}}
    ]});
    let ctx = write_ctx(&sb, "ctx-folder.json", &project_root, &srv, &list);
    let (dir_s, ctx_s) = (loops_dir.to_str().unwrap(), ctx.to_str().unwrap());
    let (code, doc) = plan_json(&sb, &[dir_s, "--runner", "t3", "--context", ctx_s]);
    assert_eq!(code, 5);
    assert_eq!(doc["unmanaged"], json!(["task-hand"]));
    assert_eq!(
        doc["orphans"],
        json!([{"task": "task-orphan", "id": "old-loop"}])
    );
    assert_eq!(doc["items"].as_array().unwrap().len(), 2);

    let out = sb.run(&["loop", "plan", dir_s, "--runner", "t3", "--context", ctx_s]);
    assert_eq!(out.status.code(), Some(5));
    let text = String::from_utf8(out.stdout).unwrap();
    for want in [
        "create",
        "trigger.cron:",
        "unmanaged: task-hand",
        "no file: task-orphan: old-loop",
    ] {
        assert!(text.contains(want), "{text}");
    }
    assert!(text.ends_with("Nothing was changed.\n"));
}

#[test]
fn invalid_or_missing_context_fails_closed_and_retry_preserves_files() {
    let sb = Sandbox::new();
    let project_root = sb.0.join("project");
    let dir = project_root.join("adapters/fixtures/t3");
    copy_tree(&Path::new(ROOT).join(T3_FIXTURES), &dir);
    let sentinel = project_root.join("keep.txt");
    fs::write(&sentinel, "existing-user-data\n").unwrap();
    let md_s = dir.join("once-at.md").to_str().unwrap().to_owned();
    let srv = load_json(&dir.join("server.json"));
    let bad = [
        ("bad.json", "{not-json"),
        (
            "dup.json",
            r#"{"list":{"tasks":[]},"list":{"tasks":[]},"thread":{"id":"t","provider":"p","model":"m"},"project_root":"/x","state":".openwiz/loops/t3"}"#,
        ),
        (
            "extra.json",
            r#"{"extra":1,"list":{"tasks":[]},"thread":{"id":"t","provider":"p","model":"m"},"project_root":"/x","state":".openwiz/loops/t3"}"#,
        ),
        (
            "nolist.json",
            r#"{"thread":{"id":"t","provider":"p","model":"m"},"project_root":"/x","state":".openwiz/loops/t3"}"#,
        ),
        (
            "emptystate.json",
            r#"{"list":{"tasks":[]},"thread":{"id":"t","provider":"p","model":"m"},"project_root":"/x","state":""}"#,
        ),
        (
            "badnow.json",
            r#"{"list":{"tasks":[]},"thread":{"id":"t","provider":"p","model":"m"},"project_root":"/x","state":".openwiz/loops/t3","now":"nope"}"#,
        ),
    ];
    for (name, body) in bad {
        let p = sb.0.join(name);
        fs::write(&p, body).unwrap();
        let (code, doc) = plan_json(
            &sb,
            &[&md_s, "--runner", "t3", "--context", p.to_str().unwrap()],
        );
        assert_eq!(
            (code, &doc["error"]["kind"]),
            (1, &json!("read_failed")),
            "{name}"
        );
    }
    let missing = sb.0.join("missing.json");
    let (code, doc) = plan_json(
        &sb,
        &[
            &md_s,
            "--runner",
            "t3",
            "--context",
            missing.to_str().unwrap(),
        ],
    );
    assert_eq!((code, &doc["error"]["kind"]), (1, &json!("read_failed")));
    let other = sb.0.join("other-root");
    super::dirs::private_dir_all(&other).unwrap();
    let outside = write_ctx(&sb, "ctx-out.json", &other, &srv, &json!({"tasks": []}));
    let (code, doc) = plan_json(
        &sb,
        &[
            &md_s,
            "--runner",
            "t3",
            "--context",
            outside.to_str().unwrap(),
        ],
    );
    assert_eq!((code, &doc["error"]["kind"]), (1, &json!("read_failed")));
    assert_eq!(
        fs::read_to_string(&sentinel).unwrap(),
        "existing-user-data\n"
    );

    let good = write_ctx(
        &sb,
        "ctx-good.json",
        &project_root,
        &srv,
        &json!({"tasks": []}),
    );
    let (code, _) = plan_json(
        &sb,
        &[&md_s, "--runner", "t3", "--context", good.to_str().unwrap()],
    );
    assert_eq!(code, 0);
    assert_eq!(
        fs::read_to_string(&sentinel).unwrap(),
        "existing-user-data\n"
    );
}

#[test]
fn t3_cli_usage_errors_and_cloudroom_unchanged() {
    let sb = Sandbox::new();
    for args in [
        &["a.md", "--runner", "t3"][..],
        &["a.md", "--context", "ctx.json"],
        &["a.md", "--project", "prj_syn_0001", "--context", "ctx.json"],
        &[
            "a.md",
            "--runner",
            "t3",
            "--context",
            "ctx.json",
            "--project",
            "prj_syn_0001",
        ],
        &[
            "a.md",
            "--runner",
            "t3",
            "--context",
            "ctx.json",
            "--adopt",
            "a=loop_1",
        ],
        &[
            "a.md",
            "--runner",
            "t3",
            "--context",
            "a.json",
            "--context",
            "b.json",
        ],
        &["a.md", "--runner", "t3", "--context", "-bad"],
        &["a.md", "--runner", "t3", "--context=ctx.json"],
        &["a.md"],
    ] {
        let (code, doc) = plan_json(&sb, args);
        assert_eq!(
            (code, &doc["error"]["kind"]),
            (2, &json!("usage")),
            "{args:?}"
        );
    }
    let out = sb.run(&[
        "loop",
        "validate",
        "a.md",
        "--context",
        "ctx.json",
        "--json",
    ]);
    assert_eq!(out.status.code(), Some(2));
}
