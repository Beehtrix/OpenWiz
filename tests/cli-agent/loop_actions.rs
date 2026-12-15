use serde_json::{Value, json};
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use super::{ROOT, Sandbox, dirs, schema};

const GA_FIXTURES: &str = "contracts/fixtures/wizloops/github-actions";

fn load_json(path: &Path) -> Value {
    serde_json::from_str(&fs::read_to_string(path).unwrap()).unwrap()
}

fn contract() -> Value {
    load_json(&Path::new(ROOT).join("contracts/loop-cli.v1.schema.json"))
}

fn fixture_dir() -> PathBuf {
    Path::new(ROOT).join(GA_FIXTURES)
}

fn write_file(path: &Path, bytes: &[u8]) {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).unwrap();
    }
    fs::write(path, bytes).unwrap();
}

fn run_json(sandbox: &Sandbox, args: &[&str]) -> (i32, Value, String) {
    let mut argv = args.to_vec();
    argv.push("--json");
    let out = sandbox.run(&argv);
    let code = out.status.code().unwrap();
    let stdout = String::from_utf8(out.stdout).unwrap();
    let stderr = String::from_utf8(out.stderr).unwrap();
    assert!(
        stdout.ends_with('\n'),
        "{args:?}: stdout={stdout:?} stderr={stderr:?}"
    );
    let doc: Value = serde_json::from_str(&stdout).unwrap_or_else(|e| {
        panic!("{args:?}: invalid json ({e}): stdout={stdout:?} stderr={stderr:?}")
    });
    let schema_doc = if doc["schema"] == "openwiz.cli-error.v1" {
        load_json(&Path::new(ROOT).join("contracts/cli.v1.schema.json"))
    } else {
        contract()
    };
    assert_eq!(
        schema::validate(&schema_doc, &doc),
        Vec::<String>::new(),
        "{args:?}: {doc}"
    );
    assert_eq!(doc["exit_code"], code, "{args:?}: {doc}");
    assert!(
        !sandbox.0.join("calls").exists(),
        "{args:?} called room-cli/gh"
    );
    (code, doc, stderr)
}

fn render_loop_md(fm: &serde_json::Map<String, Value>, body: &str) -> String {
    let mut out = String::from("---\n");
    for (k, v) in fm {
        out.push_str(&format!("{k}: {}\n", serde_json::to_string(v).unwrap()));
    }
    out.push_str("---\n");
    out.push_str(body);
    out
}

fn parse_example() -> (serde_json::Map<String, Value>, String) {
    let raw = fs::read_to_string(fixture_dir().join("example.md")).unwrap();
    let mut parts = raw.splitn(3, "---\n");
    let _ = parts.next();
    let fm_text = parts.next().unwrap();
    let body = parts.next().unwrap().to_owned();
    let mut fm = serde_json::Map::new();
    for line in fm_text.lines() {
        let (k, v) = line.split_once(": ").unwrap();
        fm.insert(k.to_owned(), serde_json::from_str(v).unwrap());
    }
    (fm, body)
}

#[test]
fn pinned_github_actions_fixtures_match_readme_sha256() {
    let readme =
        fs::read_to_string(Path::new(ROOT).join("contracts/fixtures/wizloops/README.md")).unwrap();
    let mut checked = 0;
    for line in readme.lines() {
        let Some((digest, rel)) = line.split_once("  ") else {
            continue;
        };
        if !rel.contains("github-actions") {
            continue;
        }
        let bytes = fs::read(Path::new(ROOT).join(rel)).unwrap_or_else(|e| panic!("{rel}: {e}"));
        assert_eq!(openwiz_core::messaging::sha256_hex(&bytes), digest, "{rel}");
        checked += 1;
    }
    assert_eq!(checked, 8);
}

#[test]
fn plan_matches_all_pinned_github_actions_cases() {
    let cases_doc = load_json(&fixture_dir().join("cases.json"));
    let (base_fm, base_body) = parse_example();
    let base_check = fs::read_to_string(fixture_dir().join("syn-digest/check.sh")).unwrap();
    let harnesses_json = serde_json::to_string(&cases_doc["harnesses"]).unwrap();
    let sandbox = Sandbox::new();
    let mut tested = 0;

    for (name, case) in cases_doc["cases"].as_object().unwrap() {
        let case_dir = sandbox.0.join(format!("case-{name}"));
        let repo = case_dir.join("repo");
        fs::create_dir_all(&repo).unwrap();
        let harnesses_path = case_dir.join("harnesses.json");
        write_file(&harnesses_path, harnesses_json.as_bytes());

        let mut fm = base_fm.clone();
        if let Some(overrides) = case.get("loop").and_then(Value::as_object) {
            for (k, v) in overrides {
                if v.is_null() {
                    fm.remove(k);
                } else {
                    fm.insert(k.clone(), v.clone());
                }
            }
        }
        let body = case
            .get("body")
            .and_then(Value::as_str)
            .unwrap_or(&base_body);
        let check_src = case
            .get("check")
            .and_then(Value::as_str)
            .unwrap_or(&base_check);
        let rel_file = case
            .get("file")
            .and_then(Value::as_str)
            .unwrap_or("loops/syn-digest.md");
        let loop_path = repo.join(rel_file);
        write_file(&loop_path, render_loop_md(&fm, body).as_bytes());
        if let Some(check_run) = fm
            .get("check")
            .and_then(|c| c.get("run"))
            .and_then(Value::as_str)
        {
            let check_path = loop_path.parent().unwrap().join(check_run);
            write_file(&check_path, check_src.as_bytes());
            fs::set_permissions(&check_path, fs::Permissions::from_mode(0o700)).unwrap();
        }
        if let Some(wfs) = case.get("workflows").and_then(Value::as_object) {
            for (wf_name, wf_val) in wfs {
                let content = if let Some(fix) = wf_val.get("fixture").and_then(Value::as_str) {
                    fs::read_to_string(fixture_dir().join(fix)).unwrap()
                } else {
                    wf_val.as_str().unwrap().to_owned()
                };
                write_file(
                    &repo.join(".github/workflows").join(wf_name),
                    content.as_bytes(),
                );
            }
        }
        let locked_wf = case
            .get("read_fails")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        if locked_wf {
            let wf_dir = repo.join(".github/workflows");
            fs::create_dir_all(&wf_dir).unwrap();
            fs::set_permissions(&wf_dir, fs::Permissions::from_mode(0o000)).unwrap();
            if fs::read_dir(&wf_dir).is_ok() {
                fs::set_permissions(&wf_dir, fs::Permissions::from_mode(0o700)).unwrap();
                continue;
            }
        }

        let repo_s = repo.to_str().unwrap();
        let h_s = harnesses_path.to_str().unwrap();
        let mut args = vec![
            "loop",
            "plan",
            rel_file,
            "--runner",
            "github-actions",
            "--repo-dir",
            repo_s,
            "--harnesses",
            h_s,
        ];
        let starter_val = match case.get("starter") {
            Some(Value::Null) => None,
            Some(Value::String(s)) => Some(s.as_str()),
            _ => Some("harness:synthetic"),
        };
        if let Some(s) = starter_val {
            args.extend(["--starter", s]);
        }
        if case
            .get("accept_utc")
            .and_then(Value::as_bool)
            .unwrap_or(false)
        {
            args.push("--utc");
        }
        let (code, doc, _) = run_json(&sandbox, &args);
        if locked_wf {
            fs::set_permissions(
                repo.join(".github/workflows"),
                fs::Permissions::from_mode(0o700),
            )
            .unwrap();
        }
        let item = &doc["items"][0];
        if let Some(want_err) = case["want"].as_array() {
            assert_eq!(code, 5, "{name}: {doc}");
            assert_eq!(item["action"], "refused", "{name}: {doc}");
            assert_eq!(item["refusals"][0]["code"], want_err[0], "{name}: {doc}");
            assert_eq!(item["refusals"][0]["field"], want_err[1], "{name}: {doc}");
        } else {
            assert_eq!(code, 0, "{name}: {doc}");
            let want = case["want"].as_object().unwrap();
            let want_unmanaged = want.get("unmanaged").cloned().unwrap_or_else(|| json!([]));
            let want_diffs = want
                .get("differences")
                .cloned()
                .unwrap_or_else(|| json!([]));
            assert_eq!(doc["unmanaged"], want_unmanaged, "{name}: {doc}");
            assert_eq!(item["differences"], want_diffs, "{name}: {doc}");
            if let Some(fix) = want.get("create").and_then(Value::as_str) {
                assert_eq!(item["action"], "create", "{name}");
                assert_eq!(
                    item["workflow"],
                    fs::read_to_string(fixture_dir().join(fix)).unwrap(),
                    "{name}"
                );
            } else if let Some(fix) = want.get("update").and_then(Value::as_str) {
                assert_eq!(item["action"], "update", "{name}");
                assert_eq!(
                    item["workflow"],
                    fs::read_to_string(fixture_dir().join(fix)).unwrap(),
                    "{name}"
                );
            } else {
                assert_eq!(item["action"], "none", "{name}");
            }
        }
        tested += 1;
    }
    assert!(
        tested >= 30,
        "expected all cases.json entries, tested {tested}"
    );
}

#[test]
fn apply_updates_existing_workflow_preserves_other_workflows_and_exports_round_trip() {
    let cases_doc = load_json(&fixture_dir().join("cases.json"));
    let sandbox = Sandbox::new();
    let repo = sandbox.0.join("repo");
    dirs::private_dir(&repo).unwrap();
    let harnesses = sandbox.0.join("harnesses.json");
    write_file(
        &harnesses,
        serde_json::to_string(&cases_doc["harnesses"])
            .unwrap()
            .as_bytes(),
    );
    let example_bytes = fs::read(fixture_dir().join("example.md")).unwrap();
    let check_bytes = fs::read(fixture_dir().join("syn-digest/check.sh")).unwrap();
    let expected_wf = fs::read_to_string(fixture_dir().join("cron-check.yml")).unwrap();
    let older_wf = fs::read_to_string(fixture_dir().join("single-number-step.yml")).unwrap();
    write_file(&repo.join("loops/syn-digest.md"), &example_bytes);
    write_file(&repo.join("loops/syn-digest/check.sh"), &check_bytes);
    fs::set_permissions(
        repo.join("loops/syn-digest/check.sh"),
        fs::Permissions::from_mode(0o700),
    )
    .unwrap();
    let ci_bytes = b"name: CI\non: push\n";
    write_file(&repo.join(".github/workflows/ci.yml"), ci_bytes);
    write_file(&repo.join(".git/HEAD"), b"ref: refs/heads/main\n");

    let (r, h) = (repo.to_str().unwrap(), harnesses.to_str().unwrap());
    let (code, doc, _) = run_json(
        &sandbox,
        &[
            "loop",
            "apply",
            "syn-digest",
            "--runner",
            "github-actions",
            "--repo-dir",
            r,
            "--from",
            "loops/syn-digest.md",
            "--starter",
            "harness:synthetic",
            "--harnesses",
            h,
        ],
    );
    assert_eq!((code, doc["outcome"].as_str()), (0, Some("created")));
    assert_eq!(doc["read_back"]["unchanged"], json!(true));
    let wf_path = repo.join(".github/workflows/wizloop-syn-digest.yml");
    let written = fs::read_to_string(&wf_path).unwrap();
    assert_eq!(written, expected_wf);
    assert!(!written.contains("${{"));
    assert_eq!(
        fs::read(repo.join(".github/workflows/ci.yml")).unwrap(),
        ci_bytes
    );
    assert_eq!(
        fs::read(repo.join(".git/HEAD")).unwrap(),
        b"ref: refs/heads/main\n"
    );

    let (code, doc, _) = run_json(
        &sandbox,
        &[
            "loop",
            "apply",
            "syn-digest",
            "--runner",
            "github-actions",
            "--repo-dir",
            r,
            "--from",
            "loops/syn-digest.md",
            "--starter",
            "harness:synthetic",
            "--harnesses",
            h,
        ],
    );
    assert_eq!((code, doc["outcome"].as_str()), (0, Some("unchanged")));

    write_file(&wf_path, older_wf.as_bytes());
    let (code, doc, _) = run_json(
        &sandbox,
        &[
            "loop",
            "apply",
            "syn-digest",
            "--runner",
            "github-actions",
            "--repo-dir",
            r,
            "--from",
            "loops/syn-digest.md",
            "--starter",
            "harness:synthetic",
            "--harnesses",
            h,
        ],
    );
    assert_eq!((code, doc["outcome"].as_str()), (0, Some("updated")));
    assert_eq!(fs::read_to_string(&wf_path).unwrap(), expected_wf);
    assert_eq!(
        fs::read(repo.join(".github/workflows/ci.yml")).unwrap(),
        ci_bytes
    );

    let out_dir = sandbox.0.join("exported");
    let (code, doc, _) = run_json(
        &sandbox,
        &[
            "loop",
            "export",
            "--runner",
            "github-actions",
            "--repo-dir",
            r,
            "--out",
            out_dir.to_str().unwrap(),
            "--harnesses",
            h,
        ],
    );
    assert_eq!(code, 0, "{doc}");
    assert_eq!(doc["workflows"][0]["result"], "written");
    assert_eq!(
        fs::read(out_dir.join("syn-digest.md")).unwrap(),
        example_bytes
    );
    assert_eq!(
        fs::read(out_dir.join("syn-digest/check.sh")).unwrap(),
        check_bytes
    );

    write_file(
        &wf_path,
        expected_wf
            .replace("contents: read", "contents: write")
            .as_bytes(),
    );
    let out_edited = sandbox.0.join("exported-edited");
    let (code, doc, _) = run_json(
        &sandbox,
        &[
            "loop",
            "export",
            "--runner",
            "github-actions",
            "--repo-dir",
            r,
            "--out",
            out_edited.to_str().unwrap(),
            "--harnesses",
            h,
        ],
    );
    assert_eq!(code, 5, "{doc}");
    assert_eq!(doc["workflows"][0]["refusals"][0]["code"], "actions-export");
    assert!(!out_edited.exists());
}

#[test]
fn failure_paths_preserve_existing_workflows_and_allow_safe_retry() {
    let cases_doc = load_json(&fixture_dir().join("cases.json"));
    let sandbox = Sandbox::new();
    let repo = sandbox.0.join("repo");
    dirs::private_dir(&repo).unwrap();
    let harnesses = sandbox.0.join("harnesses.json");
    write_file(
        &harnesses,
        serde_json::to_string(&cases_doc["harnesses"])
            .unwrap()
            .as_bytes(),
    );
    write_file(
        &repo.join("loops/syn-digest.md"),
        &fs::read(fixture_dir().join("example.md")).unwrap(),
    );
    write_file(
        &repo.join("loops/syn-digest/check.sh"),
        &fs::read(fixture_dir().join("syn-digest/check.sh")).unwrap(),
    );
    fs::set_permissions(
        repo.join("loops/syn-digest/check.sh"),
        fs::Permissions::from_mode(0o700),
    )
    .unwrap();
    let older_wf = fs::read_to_string(fixture_dir().join("single-number-step.yml")).unwrap();
    let wf_path = repo.join(".github/workflows/wizloop-syn-digest.yml");
    write_file(&wf_path, older_wf.as_bytes());
    write_file(
        &repo.join(".github/workflows/copy.yml"),
        older_wf.as_bytes(),
    );
    let (r, h) = (repo.to_str().unwrap(), harnesses.to_str().unwrap());

    let (code, doc, _) = run_json(
        &sandbox,
        &[
            "loop",
            "apply",
            "syn-digest",
            "--runner",
            "github-actions",
            "--repo-dir",
            r,
            "--from",
            "loops/syn-digest.md",
            "--starter",
            "harness:synthetic",
            "--harnesses",
            h,
        ],
    );
    assert_eq!(
        (code, doc["refusals"][0]["code"].as_str()),
        (5, Some("actions-marker"))
    );
    assert_eq!(fs::read_to_string(&wf_path).unwrap(), older_wf);
    fs::remove_file(repo.join(".github/workflows/copy.yml")).unwrap();

    let wf_dir = repo.join(".github/workflows");
    fs::set_permissions(&wf_dir, fs::Permissions::from_mode(0o500)).unwrap();
    let ro_enforced = fs::write(wf_dir.join("probe"), b"x").is_err();
    let _ = fs::remove_file(wf_dir.join("probe"));
    if ro_enforced {
        let (code, doc, _) = run_json(
            &sandbox,
            &[
                "loop",
                "apply",
                "syn-digest",
                "--runner",
                "github-actions",
                "--repo-dir",
                r,
                "--from",
                "loops/syn-digest.md",
                "--starter",
                "harness:synthetic",
                "--harnesses",
                h,
            ],
        );
        assert_eq!((code, doc["outcome"].as_str()), (5, Some("failed")));
        assert_eq!(fs::read_to_string(&wf_path).unwrap(), older_wf);
    }
    fs::set_permissions(&wf_dir, fs::Permissions::from_mode(0o700)).unwrap();
    let (code, doc, _) = run_json(
        &sandbox,
        &[
            "loop",
            "apply",
            "syn-digest",
            "--runner",
            "github-actions",
            "--repo-dir",
            r,
            "--from",
            "loops/syn-digest.md",
            "--starter",
            "harness:synthetic",
            "--harnesses",
            h,
        ],
    );
    assert_eq!((code, doc["outcome"].as_str()), (0, Some("updated")));

    for bad in [
        &[
            "loop",
            "plan",
            "loops/syn-digest.md",
            "--runner",
            "github-actions",
        ][..],
        &[
            "loop",
            "plan",
            "loops/syn-digest.md",
            "--runner",
            "github-actions",
            "--repo-dir",
            r,
            "--project",
            "p",
        ],
        &[
            "loop",
            "plan",
            "loops/syn-digest.md",
            "--project",
            "p",
            "--utc",
        ],
        &["loop", "export", "--runner", "github-actions"],
    ] {
        let (code, doc, _) = run_json(&sandbox, bad);
        assert_eq!(
            (code, doc["error"]["kind"].as_str()),
            (2, Some("usage")),
            "{bad:?}"
        );
    }
}

#[test]
fn generated_workflow_check_and_agent_scripts_enforce_timeout_and_outcomes() {
    let wf = fs::read_to_string(fixture_dir().join("cron-check.yml")).unwrap();
    let extract = |marker: &str| {
        let lines: Vec<&str> = wf.lines().collect();
        let pos = lines.iter().position(|l| l.starts_with(marker)).unwrap();
        let run = (pos..lines.len())
            .find(|&i| lines[i].trim() == "run: |")
            .unwrap();
        let mut s = String::new();
        for l in &lines[run + 1..] {
            let Some(rest) = l.strip_prefix("          ") else {
                break;
            };
            s.push_str(rest);
            s.push('\n');
        }
        s
    };
    let check_script = extract("      - id: check")
        .replace("timeout --signal=KILL 30 ", "timeout --signal=KILL 1 ");
    let agent_script = extract("      - if: steps.check.outputs.printed == 'true'");
    let sandbox = Sandbox::new();
    for (name, exit_cmd, stdout, want_job, want_agent) in [
        ("quiet-zero", "exit 0", "", true, false),
        ("output", "exit 1", "Synthetic work\n", true, true),
        ("failed", "exit 2", "Synthetic work\n", false, false),
        (
            "timeout",
            "trap 'sleep 2; exit 0' TERM; sleep 5",
            "",
            false,
            false,
        ),
    ] {
        let root = sandbox.0.join(format!("fire-{name}"));
        write_file(
            &root.join("loops/syn-digest/check.sh"),
            format!("#!/bin/sh\nprintf '%s' '{stdout}'\n{exit_cmd}\n").as_bytes(),
        );
        write_file(
            &root.join("bin/synthetic-agent"),
            b"#!/bin/sh\n[ \"$1\" = --print ] && cat > \"$RUNNER_TEMP/agent.in\"\n",
        );
        fs::set_permissions(
            root.join("bin/synthetic-agent"),
            fs::Permissions::from_mode(0o700),
        )
        .unwrap();
        write_file(&root.join("out"), b"");
        let path_env = format!("{}:/usr/bin:/bin", root.join("bin").display());
        let checked = Command::new("bash")
            .args([
                "--noprofile",
                "--norc",
                "-eo",
                "pipefail",
                "-c",
                &check_script,
            ])
            .current_dir(&root)
            .env_clear()
            .env("PATH", &path_env)
            .env("RUNNER_TEMP", &root)
            .env("GITHUB_OUTPUT", root.join("out"))
            .stdin(Stdio::null())
            .output()
            .unwrap();
        assert_eq!(checked.status.success(), want_job, "{name}");
        let printed = fs::read_to_string(root.join("out")).unwrap() == "printed=true\n";
        assert_eq!(printed, want_agent, "{name}");
        if want_job && printed {
            let st = Command::new("bash")
                .args([
                    "--noprofile",
                    "--norc",
                    "-eo",
                    "pipefail",
                    "-c",
                    &agent_script,
                ])
                .current_dir(&root)
                .env_clear()
                .env("PATH", &path_env)
                .env("RUNNER_TEMP", &root)
                .env("WIZLOOP_PROMPT", "Prompt")
                .stdin(Stdio::null())
                .status()
                .unwrap();
            assert!(st.success(), "{name}");
            assert!(
                fs::read_to_string(root.join("agent.in"))
                    .unwrap()
                    .ends_with(stdout)
            );
        }
    }
}
