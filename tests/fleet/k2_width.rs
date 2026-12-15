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

// catches: placeholder slot for the v0.1.5 K2 plan-width preview ticket so it lands without touching tests/fleet/main.rs.
#[test]
#[ignore = "placeholder for v0.1.5 K2 plan-width preview"]
fn k2_width_preview_placeholder() {}

// catches: fleet-tick.v1.schema.json rejecting valid width payloads (including empty collisions and zero total) or accepting malformed width or collision entries.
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
