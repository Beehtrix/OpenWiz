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
    fs::copy(width.join("scenario.json"), dir.join("scenario.json")).unwrap();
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
    let expected = include_str!("../fixtures/github/width/off.json").replace(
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
