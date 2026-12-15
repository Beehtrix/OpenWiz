use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{Value, json};

use super::{ROOT, Sandbox, fixture_cli, schema};

pub(super) const MARKER: &str = "PLANTED-MARKER-CW1-7f3a";

pub(super) fn fixtures() -> PathBuf {
    Path::new(ROOT).join("contracts/fixtures/context-window")
}

fn load(path: &Path) -> Value {
    serde_json::from_str(&fs::read_to_string(path).unwrap())
        .unwrap_or_else(|e| panic!("{}: {e}", path.display()))
}

fn contract() -> Value {
    load(&Path::new(ROOT).join("contracts/context-window.v1.schema.json"))
}

pub(super) fn check(definition: &str, doc: &Value) -> Vec<String> {
    let mut one = contract();
    one.as_object_mut().unwrap().remove("oneOf");
    one["$ref"] = json!(format!("#/$defs/{definition}"));
    schema::validate(&one, doc)
}

fn files(dir: &str) -> Vec<PathBuf> {
    let mut out: Vec<_> = fs::read_dir(fixtures().join(dir))
        .unwrap()
        .map(|e| e.unwrap().path())
        .collect();
    out.sort();
    out
}

#[test]
fn cw1_every_contract_object_is_closed_and_the_schema_lints_clean() {
    fn walk(node: &Value, at: &str, open: &mut Vec<String>) {
        match node {
            Value::Object(map) => {
                if map.contains_key("properties")
                    && map.get("additionalProperties") != Some(&Value::Bool(false))
                {
                    open.push(at.to_owned());
                }
                for (key, child) in map {
                    walk(child, &format!("{at}/{key}"), open);
                }
            }
            Value::Array(list) => {
                for (i, child) in list.iter().enumerate() {
                    walk(child, &format!("{at}/{i}"), open);
                }
            }
            _ => {}
        }
    }
    let contract = contract();
    assert_eq!(schema::lint(&contract), Vec::<String>::new());
    let mut open = Vec::new();
    walk(&contract, "#", &mut open);
    assert_eq!(
        open,
        Vec::<String>::new(),
        "objects that accept extra fields"
    );
}

#[test]
fn cw1_goldens_and_answers_validate_and_every_broken_fixture_is_refused() {
    let contract = contract();
    let valid: Vec<_> = files("reports")
        .into_iter()
        .chain(files("answers"))
        .collect();
    assert!(valid.len() >= 8, "two golden reports and six answers");
    for path in &valid {
        let errors = schema::validate(&contract, &load(path));
        assert_eq!(errors, Vec::<String>::new(), "{}", path.display());
    }
    let mut shapes = BTreeMap::new();
    for path in files("invalid") {
        let name = path.file_stem().unwrap().to_str().unwrap().to_owned();
        let errors = schema::validate(&contract, &load(&path));
        assert!(!errors.is_empty(), "the schema accepted broken {name}");
        *shapes
            .entry(name.split('-').next().unwrap().to_owned())
            .or_insert(0) += 1;
    }
    let shapes: Vec<_> = shapes.keys().map(String::as_str).collect();
    assert_eq!(
        shapes,
        [
            "agent",
            "apply",
            "item",
            "margin",
            "recommendation",
            "report",
            "totals",
            "undo"
        ],
        "each shape has at least one broken fixture"
    );
}

#[test]
fn cw1_each_golden_home_has_one_golden_report_with_no_private_text() {
    for home in files("homes") {
        let case = load(&home.join("case.json"));
        let report = home.join(case["report"].as_str().unwrap());
        let text = fs::read_to_string(&report).unwrap();
        assert_eq!(check("report", &load(&report)), Vec::<String>::new());
        for banned in [
            MARKER,
            "@HOME@",
            "@DAYS_AGO",
            "/Users/",
            "/home/",
            "Synthetic request",
        ] {
            assert!(!text.contains(banned), "{}: {banned}", report.display());
        }
    }
}

pub(super) struct Home {
    pub(super) sandbox: Sandbox,
    pub(super) home: PathBuf,
    pub(super) cwd: PathBuf,
    pub(super) env: Vec<(String, String)>,
}

impl Home {
    pub(super) fn new(name: &str) -> Self {
        let sandbox = Sandbox::new();
        let source = fixtures().join("homes").join(name);
        let case = load(&source.join("case.json"));
        let stored = case["home"].as_str().unwrap();
        let home = sandbox.0.canonicalize().unwrap().join("home");
        let cwd = home.join(
            Path::new(case["cwd"].as_str().unwrap())
                .strip_prefix(stored)
                .unwrap(),
        );
        let key: String = cwd
            .to_str()
            .unwrap()
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() { c } else { '-' })
            .collect();
        let fill = |text: &str| {
            let mut text = text
                .replace("@HOME@", home.to_str().unwrap())
                .replace("@PROJECT_KEY@", &key);
            while let Some(at) = text.find("@DAYS_AGO_") {
                let end = at + text[at + 1..].find('@').unwrap() + 1;
                let days: u64 = text[at + 10..end].parse().unwrap();
                text.replace_range(at..=end, &days_ago(days));
            }
            text
        };
        copy(&source.join(stored), &home, &fill);
        let env = case["env"]
            .as_object()
            .unwrap()
            .iter()
            .map(|(k, v)| (k.clone(), fill(v.as_str().unwrap())))
            .collect();
        Home {
            sandbox,
            home,
            cwd,
            env,
        }
    }

    pub(super) fn run(&self, args: &[&str]) -> Output {
        self.command(args).output().unwrap()
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut command = Command::new(fixture_cli());
        command
            .args(args)
            .env_clear()
            .env("PATH", self.sandbox.0.join("bin"))
            .env("HOME", &self.home)
            .env("OPENWIZ_STATE_DIR", self.sandbox.0.join("state"))
            .env("CP1_CALLS", self.sandbox.0.join("calls"))
            .envs(self.env.iter().map(|(k, v)| (k, v)))
            .current_dir(&self.cwd)
            .stdin(Stdio::null());
        command
    }

    pub(super) fn tree(&self) -> BTreeMap<PathBuf, Vec<u8>> {
        fn walk(dir: &Path, out: &mut BTreeMap<PathBuf, Vec<u8>>) {
            for entry in fs::read_dir(dir).unwrap() {
                let path = entry.unwrap().path();
                if path.is_dir() {
                    walk(&path, out);
                } else {
                    out.insert(path.clone(), fs::read(&path).unwrap());
                }
            }
        }
        let mut out = BTreeMap::new();
        walk(&self.sandbox.0, &mut out);
        out
    }
}

fn copy(from: &Path, to: &Path, fill: &dyn Fn(&str) -> String) {
    fs::create_dir_all(to).unwrap();
    for entry in fs::read_dir(from).unwrap() {
        let path = entry.unwrap().path();
        let name = fill(path.file_name().unwrap().to_str().unwrap());
        let name = name
            .strip_prefix("dot-")
            .map_or(name.clone(), |n| format!(".{n}"));
        let name = name.strip_suffix(".in").unwrap_or(&name).to_owned();
        if path.is_dir() {
            copy(&path, &to.join(name), fill);
        } else {
            fs::write(to.join(name), fill(&fs::read_to_string(&path).unwrap())).unwrap();
        }
    }
}

fn days_ago(days: u64) -> String {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs();
    let secs = now - days * 86_400;
    let z = (secs / 86_400) as i64 + 719_468;
    let (era, doe) = (z.div_euclid(146_097), z.rem_euclid(146_097));
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let (day, month) = (
        doy - (153 * mp + 2) / 5 + 1,
        if mp < 10 { mp + 3 } else { mp - 9 },
    );
    let year = yoe + era * 400 + i64::from(month <= 2);
    let rem = secs % 86_400;
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        rem / 3_600,
        rem % 3_600 / 60,
        rem % 60
    )
}

#[test]
fn cw1_show_prints_a_schema_valid_all_unknown_report_on_every_golden_home() {
    for name in ["full", "moved"] {
        let home = Home::new(name);
        let before = home.tree();
        let out = home.run(&["context", "--json"]);
        assert_eq!(out.status.code(), Some(0), "{name}: {:?}", out);
        assert!(out.stderr.is_empty(), "{name}");
        let report: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(check("report", &report), Vec::<String>::new(), "{name}");
        assert_eq!(report["project"]["folder"], "synthetic-app");
        assert_eq!(report["recommendations"], json!([]));
        let text = home.run(&["context"]);
        assert_eq!(text.status.code(), Some(0));
        let text = String::from_utf8(text.stdout).unwrap();
        assert!(text.contains("about"), "{text}");
        assert!(!text.contains("· about 0 tokens"), "{text}");
        assert_eq!(home.tree(), before, "{name}: show wrote nothing");
    }
}

#[test]
#[cfg(target_os = "linux")]
fn cw1_show_can_retry_after_output_fails_without_changing_the_home() {
    let home = Home::new("full");
    let before = home.tree();
    let args = ["context", "--json"];
    let full = fs::OpenOptions::new()
        .write(true)
        .open("/dev/full")
        .unwrap();
    let failed = home.command(&args).stdout(full).output().unwrap();
    assert_eq!(failed.status.code(), Some(1));
    assert_eq!(failed.stderr, b"openwiz context: could not write output\n");
    assert_eq!(home.tree(), before);

    let retry = home.run(&args);
    assert!(retry.status.success());
    assert!(check("report", &serde_json::from_slice(&retry.stdout).unwrap()).is_empty());
    assert_eq!(home.tree(), before);
}

#[test]
fn cw1_apply_and_undo_refuse_with_a_not_yet_answer_and_change_nothing() {
    let home = Home::new("full");
    let before = home.tree();
    for (args, definition) in [
        (
            vec!["context", "apply", "ctx-15ad451728095739", "--json"],
            "apply_answer",
        ),
        (
            vec![
                "context",
                "apply",
                "ctx-15ad451728095739",
                "--yes",
                "--json",
            ],
            "apply_answer",
        ),
        (
            vec!["context", "undo", "undo-0123456789abcdef", "--json"],
            "undo_answer",
        ),
    ] {
        let out = home.run(&args);
        assert_eq!(out.status.code(), Some(5), "{args:?}");
        let answer: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(check(definition, &answer), Vec::<String>::new());
        assert_eq!(
            (&answer["outcome"], &answer["reason"]),
            (&json!("refused"), &json!("not-built"))
        );
        let human = home.run(&args[..args.len() - 1]);
        assert_eq!(human.status.code(), Some(5));
        assert!(String::from_utf8_lossy(&human.stdout).contains("nothing was changed"));
    }
    for args in [
        vec!["context", "apply", "not-an-id", "--json"],
        vec!["context", "undo", "--json"],
        vec!["context", "--yes"],
        vec!["context", "remove", "ctx-15ad451728095739"],
    ] {
        let out = home.run(&args);
        assert_eq!(out.status.code(), Some(2), "{args:?}");
    }
    assert_eq!(home.tree(), before, "apply and undo changed nothing");
}
