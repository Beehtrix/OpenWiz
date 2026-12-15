use std::fs;
use std::path::Path;

use serde_json::{Value, json};

#[allow(
    dead_code,
    reason = "shared with other fleet test targets; this seam test uses only World"
)]
#[path = "b5_fake.rs"]
mod fake;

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

// catches: placeholder slot for the v0.1.5 K1 lease preview ticket so it lands without touching tests/fleet/main.rs.
#[test]
#[ignore = "placeholder for v0.1.5 K1 lease preview"]
fn k1_leases_preview_placeholder() {}

// catches: fleet-tick.v1.schema.json rejecting old envelopes without preview fields, rejecting valid leases[]/reap[] entries, or accepting malformed lease/reap shapes.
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

// catches: fleet_tick.rs serializing empty leases, reap, or width fields into openwiz fleet tick --dry-run --json output instead of keeping byte-identical output.
#[test]
fn k1_tick_cli_output_omits_empty_preview_fields_byte_for_byte() {
    let w = fake::World::new("k1-empty-preview");
    let out = w.run(&["fleet", "tick", "--dry-run", "--json"]);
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
