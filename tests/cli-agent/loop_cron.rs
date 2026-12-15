use serde_json::Value;
use std::fs;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::process::Output;

use super::{ROOT, Sandbox, place, schema};

const FAKES: &str = r#"#!/bin/sh
log="$HOME/calls.log"
printf '%s %s\n' "${0##*/}" "$*" >> "$log"
case "${0##*/} $*" in
  "crontab -l")
    [ -e "$HOME/crontab.fail-read" ] && { echo 'synthetic read failure' >&2; exit 2; }
    [ -e "$HOME/crontab.txt" ] || [ ! -e "$HOME/crontab.bsd-empty" ] ||
      { echo 'crontab: no crontab for synthetic' >&2; exit 1; }
    [ -e "$HOME/crontab.txt" ] || { echo 'no crontab for synthetic' >&2; exit 1; }
    /bin/cat "$HOME/crontab.txt";;
  "crontab -") /bin/cat > "$HOME/crontab.txt";;
  "systemctl --user daemon-reload")
    [ ! -e "$HOME/systemctl.fail-reload" ] || { echo 'synthetic reload failure' >&2; exit 1; };;
  "systemctl --user enable --now "*) : > "$HOME/enabled-$4";;
  *) echo "unexpected call" >&2; exit 99;;
esac
"#;

struct Bed {
    sandbox: Sandbox,
    project: PathBuf,
}

impl Bed {
    fn new(project_name: &str) -> Self {
        let sandbox = Sandbox::new();
        let bin = sandbox.0.join("bin");
        place::place_script(&bin.join("crontab"), FAKES);
        place::place_script(&bin.join("systemctl"), FAKES);
        fs::create_dir_all(sandbox.0.join("home/.config/systemd/user")).unwrap();
        let project = sandbox.0.join(project_name);
        fs::create_dir_all(&project).unwrap();
        Self { sandbox, project }
    }

    fn home(&self) -> PathBuf {
        self.sandbox.0.join("home")
    }

    fn units(&self) -> PathBuf {
        self.home().join(".config/systemd/user")
    }

    fn calls(&self) -> String {
        fs::read_to_string(self.home().join("calls.log")).unwrap_or_default()
    }

    fn crontab(&self) -> Option<String> {
        fs::read_to_string(self.home().join("crontab.txt")).ok()
    }

    fn write_loop(&self, name: &str, frontmatter: &str) -> String {
        let path = self.project.join(name);
        fs::write(
            &path,
            format!(
                "---\n{frontmatter}---\nSummarize the messages waiting in the example inbox.\n"
            ),
        )
        .unwrap();
        name.to_owned()
    }

    fn json(&self, args: &[&str]) -> (i32, Value) {
        let mut all: Vec<&str> = args.to_vec();
        all.extend(["--project", self.project.to_str().unwrap(), "--json"]);
        let output: Output = self.sandbox.run(&all);
        let code = output.status.code().unwrap();
        let stdout = String::from_utf8(output.stdout).unwrap();
        assert!(
            stdout.ends_with('\n') && stdout.lines().count() == 1,
            "{stdout}"
        );
        let doc: Value = serde_json::from_str(&stdout).unwrap();
        let name = if doc["schema"] == "openwiz.cli-error.v1" {
            "cli.v1.schema.json"
        } else {
            "loop-cli.v1.schema.json"
        };
        let against: Value = serde_json::from_str(
            &fs::read_to_string(Path::new(ROOT).join("contracts").join(name)).unwrap(),
        )
        .unwrap();
        assert_eq!(
            schema::validate(&against, &doc),
            Vec::<String>::new(),
            "{doc:#}"
        );
        assert_eq!(doc["exit_code"], code, "{doc:#}");
        (code, doc)
    }
}

fn fixture() -> Value {
    let path = Path::new(ROOT).join("contracts/fixtures/wizloops/cron/cases.json");
    serde_json::from_str(&fs::read_to_string(path).unwrap()).unwrap()
}

fn machine_zone() -> String {
    let link = fs::read_link("/etc/localtime").unwrap();
    let link = link.to_str().unwrap();
    let zone = &link[link.find("zoneinfo/").unwrap() + "zoneinfo/".len()..];
    if zone == "Etc/UTC" {
        "UTC".into()
    } else {
        zone.into()
    }
}

fn digest(trigger: &str, extra: &str) -> String {
    format!(
        "id: \"syn-digest\"\nname: \"Synthetic digest\"\ntrigger: {trigger}\nthread: \"new\"\n{extra}"
    )
}

fn local_cron() -> String {
    format!(
        r#"{{"cron": "15 9 * * 1-5", "timezone": "{}"}}"#,
        machine_zone()
    )
}

fn refusal(doc: &Value) -> [String; 2] {
    let r = &doc["refusals"][0];
    [
        r["code"].as_str().unwrap().into(),
        r["field"].as_str().unwrap().into(),
    ]
}

#[test]
fn loop_cron_every_pinned_case_plans_its_exact_bytes_or_refusal() {
    let fx = fixture();
    let default_trigger = r#"{"cron": "15 9 * * 1-5", "timezone": "UTC"}"#.to_owned();
    let unreachable = ["supports_tz", "effective_zone", "cron_exact", "deadline"];
    let mut ran = 0;
    for (case_name, case) in fx["cases"].as_object().unwrap() {
        if unreachable.iter().any(|k| case.get(*k).is_some()) || case_name == "systemd-in" {
            continue;
        }
        let project = case["project"].as_str().unwrap_or("synthetic project");
        let project = Path::new(project).file_name().unwrap().to_str().unwrap();
        let bed = Bed::new(project);
        let trigger = case
            .get("trigger")
            .map_or(default_trigger.clone(), Value::to_string);
        let mut front = digest(&trigger, "");
        if let Some(name) = case["name"].as_str() {
            front = front.replace("Synthetic digest", name);
        }
        if case["thread"] == "same" {
            front = front.replace("thread: \"new\"", "thread: \"same\"");
        }
        if case["agent_exact"] == false {
            front.push_str(r#"agent: {"provider": "synthetic", "model": "synthetic-model", "reasoning": "high"}"#);
            front.push('\n');
        }
        if case["grants_exact"] == false {
            front.push_str("secrets: [\"SYN_TOKEN\", \".env\"]\n");
        }
        let file = bed.write_loop("digest.md", &front);
        let runner = case["runner"].as_str().unwrap();
        let mut args = vec!["loop", "plan", &file, "--runner", runner];
        if !case["starter"].is_null() || case.get("starter").is_none() {
            args.extend(["--starter", "t3"]);
        }
        let (code, doc) = bed.json(&args);
        let item = &doc["items"][0];
        let real = bed.project.to_str().unwrap();
        let fake = fx["project"].as_str().unwrap();
        match &case["want"] {
            Value::Array(want) if want.len() == 2 && !want[0].as_str().unwrap().contains(' ') => {
                assert_eq!(code, 5, "{case_name}: {doc:#}");
                assert_eq!(item["action"], "refused", "{case_name}");
                assert_eq!(
                    refusal(item),
                    [want[0].as_str().unwrap(), want[1].as_str().unwrap()],
                    "{case_name}"
                );
                assert_eq!(item["writes"], Value::Array(vec![]), "{case_name}");
            }
            Value::Array(want) => {
                assert_eq!(code, 0, "{case_name}: {doc:#}");
                assert_eq!(item["action"], "create", "{case_name}");
                let line = want[0].as_str().unwrap().replace(fake, real);
                assert_eq!(
                    item["writes"][0]["bytes"],
                    format!("{line}\n"),
                    "{case_name}"
                );
            }
            Value::String(timer) => {
                assert_eq!(code, 0, "{case_name}: {doc:#}");
                assert_eq!(item["action"], "create", "{case_name}");
                let service = fx["service"].as_str().unwrap().replace(fake, real);
                assert_eq!(item["writes"][0]["bytes"], service, "{case_name}");
                assert_eq!(item["writes"][1]["bytes"], *timer, "{case_name}");
            }
            other => panic!("{case_name}: unexpected want {other}"),
        }
        assert_eq!(bed.crontab(), None, "{case_name}: plan wrote a crontab");
        assert!(!bed.calls().contains("crontab -\n"), "{case_name}");
        assert!(!bed.calls().contains("systemctl"), "{case_name}");
        ran += 1;
    }
    assert!(ran >= 20, "only {ran} pinned cases ran");
}

#[test]
fn loop_cron_apply_changes_only_the_marked_line_and_retries_safely() {
    let bed = Bed::new("synthetic project");
    let real = bed.project.to_str().unwrap().to_owned();
    let file = bed.write_loop("digest.md", &digest(&local_cron(), ""));
    let others = "SHELL=/bin/sh\n5 8 * * * /usr/bin/true\n";
    let old = format!(
        "*/15 8 * * * openwiz loop fire syn-digest --project '{real}' --starter t3 # Synthetic digest [wizloop:syn-digest]\n"
    );
    let tail = "17 10 * * * /usr/bin/true\n";
    fs::write(
        bed.home().join("crontab.txt"),
        format!("{others}{old}{tail}"),
    )
    .unwrap();
    fs::write(bed.home().join("crontab.fail-read"), "").unwrap();
    let args = [
        "loop",
        "apply",
        "syn-digest",
        "--runner",
        "cron",
        "--from",
        &file,
        "--starter",
        "t3",
    ];
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, doc["outcome"].as_str()),
        (5, Some("failed")),
        "{doc:#}"
    );
    assert_eq!(refusal(&doc), ["cron-read", "scheduler"]);
    assert_eq!(doc["action"], "refused");
    assert_eq!(bed.crontab().unwrap(), format!("{others}{old}{tail}"));
    assert!(!bed.calls().contains("crontab -\n"));

    fs::remove_file(bed.home().join("crontab.fail-read")).unwrap();
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, doc["outcome"].as_str()),
        (0, Some("updated")),
        "{doc:#}"
    );
    assert_eq!(doc["action"], "update");
    assert_eq!(doc["read_back"]["unchanged"], true);
    let new = format!(
        "15 9 * * 1-5 openwiz loop fire syn-digest --project '{real}' --starter t3 # Synthetic digest [wizloop:syn-digest]\n"
    );
    assert_eq!(bed.crontab().unwrap(), format!("{others}{new}{tail}"));
    let binding = fs::read_to_string(
        bed.project
            .join(".openwiz/loops/cron/syn-digest/binding.json"),
    )
    .unwrap();
    assert!(
        binding.contains("\"starter\":\"t3\"") || binding.contains("\"starter\": \"t3\""),
        "{binding}"
    );

    let writes = bed.calls().matches("crontab -\n").count();
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, doc["outcome"].as_str()),
        (0, Some("unchanged")),
        "{doc:#}"
    );
    assert_eq!(doc["action"], "none");
    assert_eq!(
        bed.calls().matches("crontab -\n").count(),
        writes,
        "an unchanged job is not rewritten"
    );

    let doubled = format!("{others}{new}{new}{tail}");
    fs::write(bed.home().join("crontab.txt"), &doubled).unwrap();
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, refusal(&doc)),
        (5, ["cron-marker".into(), "id".into()]),
        "{doc:#}"
    );
    assert_eq!(bed.crontab().unwrap(), doubled);
}

#[test]
fn loop_cron_apply_without_starter_is_refused_and_writes_nothing() {
    for runner in ["cron", "systemd"] {
        let bed = Bed::new("synthetic project");
        let file = bed.write_loop("digest.md", &digest(&local_cron(), ""));
        fs::write(bed.home().join("crontab.txt"), "5 8 * * * /usr/bin/true\n").unwrap();
        let (code, doc) = bed.json(&[
            "loop",
            "apply",
            "syn-digest",
            "--runner",
            runner,
            "--from",
            &file,
        ]);
        assert_eq!(
            (code, doc["outcome"].as_str()),
            (5, Some("refused")),
            "{doc:#}"
        );
        assert_eq!(refusal(&doc), ["cron-starter", "starter"]);
        assert_eq!(bed.crontab().unwrap(), "5 8 * * * /usr/bin/true\n");
        assert!(!bed.calls().contains("crontab -\n") && !bed.calls().contains("systemctl"));
        assert_eq!(fs::read_dir(bed.units()).unwrap().count(), 0);
        assert!(!bed.project.join(".openwiz").exists());
    }
}

#[test]
fn loop_cron_reads_a_bsd_empty_crontab_as_empty() {
    let bed = Bed::new("synthetic project");
    let real = bed.project.to_str().unwrap().to_owned();
    let file = bed.write_loop("digest.md", &digest(&local_cron(), ""));
    fs::write(bed.home().join("crontab.bsd-empty"), "").unwrap();
    let (code, doc) = bed.json(&["loop", "plan", &file, "--runner", "cron", "--starter", "t3"]);
    assert_eq!(code, 0, "{doc:#}");
    assert_eq!(doc["items"][0]["action"], "create", "{doc:#}");
    let (code, doc) = bed.json(&[
        "loop",
        "apply",
        "syn-digest",
        "--runner",
        "cron",
        "--from",
        &file,
        "--starter",
        "t3",
    ]);
    assert_eq!(
        (code, doc["outcome"].as_str()),
        (0, Some("created")),
        "{doc:#}"
    );
    assert_eq!(
        bed.crontab().unwrap(),
        format!(
            "15 9 * * 1-5 openwiz loop fire syn-digest --project '{real}' --starter t3 # Synthetic digest [wizloop:syn-digest]\n"
        )
    );
}

#[test]
fn loop_cron_grants_named_secrets_and_a_harness_login() {
    let bed = Bed::new("synthetic project");
    fs::create_dir_all(bed.project.join(".openwiz")).unwrap();
    fs::write(
        bed.project.join(".openwiz/harnesses.json"),
        r#"{"syn": {"command": ["syn-harness"], "login": ["SYN_LOGIN"], "agent": {"provider": "example-provider", "model": "example-model", "reasoning": "medium"}}}"#,
    )
    .unwrap();
    for runner in ["cron", "systemd"] {
        for (secrets, want) in [
            ("secrets: [\"SYN_TOKEN\"]\n", None),
            ("secrets: [\"SYN_TOKEN\", \".env\"]\n", Some("cron-secrets")),
            ("secrets: \"all\"\n", Some("cron-secrets")),
        ] {
            let file = bed.write_loop("digest.md", &digest(&local_cron(), secrets));
            let (code, doc) = bed.json(&[
                "loop",
                "plan",
                &file,
                "--runner",
                runner,
                "--starter",
                "harness:syn",
            ]);
            let item = &doc["items"][0];
            match want {
                None => assert_eq!(
                    (code, item["action"].as_str()),
                    (0, Some("create")),
                    "{doc:#}"
                ),
                Some(code_word) => {
                    assert_eq!(
                        (code, item["action"].as_str()),
                        (5, Some("refused")),
                        "{doc:#}"
                    );
                    assert_eq!(refusal(item), [code_word, "secrets"]);
                }
            }
        }
    }
    let file = bed.write_loop(
        "digest.md",
        &digest(&local_cron(), "secrets: [\"SYN_TOKEN\"]\n"),
    );
    let (code, doc) = bed.json(&[
        "loop",
        "apply",
        "syn-digest",
        "--runner",
        "cron",
        "--from",
        &file,
        "--starter",
        "harness:syn",
    ]);
    assert_eq!(
        (code, doc["outcome"].as_str()),
        (0, Some("created")),
        "{doc:#}"
    );
    assert!(
        bed.crontab()
            .unwrap()
            .contains("--starter harness:syn # Synthetic digest [wizloop:syn-digest]\n"),
        "{:?}",
        bed.crontab()
    );
}

#[test]
fn loop_cron_apply_keeps_a_commented_marker_line_byte_identical() {
    let bed = Bed::new("synthetic project");
    let real = bed.project.to_str().unwrap().to_owned();
    let file = bed.write_loop("digest.md", &digest(&local_cron(), ""));
    let new = format!(
        "15 9 * * 1-5 openwiz loop fire syn-digest --project '{real}' --starter t3 # Synthetic digest [wizloop:syn-digest]\n"
    );
    let old = new.replacen("15 9 * * 1-5", "*/15 8 * * *", 1);
    let paused = format!("SHELL=/bin/sh\n# {old}5 8 * * * /usr/bin/true\n");
    let args = [
        "loop",
        "apply",
        "syn-digest",
        "--runner",
        "cron",
        "--from",
        &file,
        "--starter",
        "t3",
    ];

    fs::write(bed.home().join("crontab.txt"), format!("{paused}{old}")).unwrap();
    fs::write(bed.home().join("crontab.fail-read"), "").unwrap();
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, refusal(&doc)),
        (5, ["cron-read".into(), "scheduler".into()]),
        "{doc:#}"
    );
    assert_eq!(bed.crontab().unwrap(), format!("{paused}{old}"));
    assert!(!bed.calls().contains("crontab -\n"));
    fs::remove_file(bed.home().join("crontab.fail-read")).unwrap();

    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, doc["outcome"].as_str()),
        (0, Some("updated")),
        "{doc:#}"
    );
    assert_eq!(bed.crontab().unwrap(), format!("{paused}{new}"));

    fs::write(bed.home().join("crontab.txt"), &paused).unwrap();
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, doc["outcome"].as_str()),
        (0, Some("created")),
        "{doc:#}"
    );
    assert_eq!(bed.crontab().unwrap(), format!("{paused}{new}"));
}

#[test]
fn loop_cron_systemd_apply_writes_only_its_pair_then_enables_and_reads_back() {
    let bed = Bed::new("synthetic project");
    let fx = fixture();
    let file = bed.write_loop(
        "digest.md",
        &digest(r#"{"cron": "15 9 * * 1-5", "timezone": "UTC"}"#, ""),
    );
    let other = "[Unit]\nDescription=Someone else's unit\n";
    fs::write(bed.units().join("backup.service"), other).unwrap();
    let args = [
        "loop",
        "apply",
        "syn-digest",
        "--runner",
        "systemd",
        "--from",
        &file,
        "--starter",
        "t3",
    ];
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, doc["outcome"].as_str()),
        (0, Some("created")),
        "{doc:#}"
    );
    let service = fx["service"].as_str().unwrap().replace(
        fx["project"].as_str().unwrap(),
        bed.project.to_str().unwrap(),
    );
    assert_eq!(
        fs::read_to_string(bed.units().join("wizloop-syn-digest.service")).unwrap(),
        service
    );
    assert_eq!(
        fs::read_to_string(bed.units().join("wizloop-syn-digest.timer")).unwrap(),
        fx["cases"]["systemd-weekdays"]["want"].as_str().unwrap()
    );
    assert_eq!(
        fs::read_to_string(bed.units().join("backup.service")).unwrap(),
        other
    );
    assert_eq!(fs::read_dir(bed.units()).unwrap().count(), 3);
    let enable =
        "systemctl --user daemon-reload\nsystemctl --user enable --now wizloop-syn-digest.timer\n";
    assert_eq!(bed.calls(), enable);
    assert_eq!(doc["action"], "create");
    let pair = |bed: &Bed| {
        ["wizloop-syn-digest.service", "wizloop-syn-digest.timer"]
            .map(|name| fs::metadata(bed.units().join(name)).unwrap().ino())
    };
    let written = pair(&bed);
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, doc["outcome"].as_str(), doc["action"].as_str()),
        (0, Some("unchanged"), Some("none")),
        "{doc:#}"
    );
    assert_eq!(pair(&bed), written, "a matching pair is not rewritten");
    assert_eq!(bed.calls(), format!("{enable}{enable}"));

    let bed = Bed::new("synthetic project");
    let file = bed.write_loop(
        "digest.md",
        &digest(r#"{"cron": "15 9 * * 1-5", "timezone": "UTC"}"#, ""),
    );
    let args = [
        args[0], args[1], args[2], args[3], args[4], args[5], &file, args[7], args[8],
    ];
    fs::write(bed.units().join("backup.service"), other).unwrap();
    fs::write(bed.home().join("systemctl.fail-reload"), "").unwrap();
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, doc["outcome"].as_str(), refusal(&doc)),
        (5, Some("failed"), ["cron-read".into(), "scheduler".into()]),
        "{doc:#}"
    );
    assert_eq!(bed.calls(), "systemctl --user daemon-reload\n");
    assert!(!bed.home().join("enabled-wizloop-syn-digest.timer").exists());
    let written = pair(&bed);
    fs::remove_file(bed.home().join("systemctl.fail-reload")).unwrap();
    let (code, doc) = bed.json(&args);
    assert_eq!(
        (code, doc["outcome"].as_str()),
        (0, Some("unchanged")),
        "{doc:#}"
    );
    assert_eq!(pair(&bed), written, "the retry keeps the written pair");
    assert_eq!(
        bed.calls(),
        format!("systemctl --user daemon-reload\n{enable}")
    );
    assert!(bed.home().join("enabled-wizloop-syn-digest.timer").exists());
    assert_eq!(
        fs::read_to_string(bed.units().join("backup.service")).unwrap(),
        other
    );

    let bed = Bed::new("synthetic project");
    let file = bed.write_loop(
        "digest.md",
        &digest(r#"{"cron": "15 9 * * 1-5", "timezone": "UTC"}"#, ""),
    );
    let unowned = "[Unit]\nDescription=Hand written\n";
    fs::write(bed.units().join("wizloop-syn-digest.timer"), unowned).unwrap();
    let (code, doc) = bed.json(&[
        "loop",
        "apply",
        "syn-digest",
        "--runner",
        "systemd",
        "--from",
        &file,
        "--starter",
        "t3",
    ]);
    assert_eq!(
        (code, refusal(&doc)),
        (5, ["cron-marker".into(), "id".into()]),
        "{doc:#}"
    );
    assert_eq!(
        fs::read_to_string(bed.units().join("wizloop-syn-digest.timer")).unwrap(),
        unowned
    );
    assert!(!bed.units().join("wizloop-syn-digest.service").exists());
    assert!(!bed.calls().contains("systemctl"));
}
