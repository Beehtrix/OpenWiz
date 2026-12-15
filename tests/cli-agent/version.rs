use std::ffi::OsString;
use std::fs;
use std::os::unix::ffi::OsStringExt;
use std::os::unix::fs::symlink;
use std::path::Path;
use std::process::{Command, Stdio};

use serde_json::Value;

use crate::{ROOT, Sandbox, dirs, discovered, fixture_cli, schema};

fn is_short_commit(token: &str) -> bool {
    token == "unavailable"
        || (token.len() == 7
            && token
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)))
}

fn parse_version_output(stdout: &[u8]) -> (String, String, String) {
    let text = std::str::from_utf8(stdout).expect("version output must be UTF-8");
    assert_eq!(text.bytes().filter(|&b| b == b'\n').count(), 1, "{text:?}");
    let line = text.strip_suffix('\n').expect("trailing newline");
    let rest = line.strip_prefix("openwiz ").expect("openwiz prefix");
    let (version, rest) = rest.split_once(" (").expect("commit parens");
    let (commit, kind) = rest.split_once(") ").expect("build kind");
    (version.to_owned(), commit.to_owned(), kind.to_owned())
}

fn os(args: &[&str]) -> Vec<OsString> {
    args.iter().map(OsString::from).collect()
}

fn run_bin(bin: &Path, args: &[&str], cwd: &Path) -> std::process::Output {
    Command::new(bin)
        .args(args)
        .env_clear()
        .current_dir(cwd)
        .stdin(Stdio::null())
        .output()
        .unwrap()
}

#[test]
fn version_long_and_short_flags_print_version_commit_and_build_kind_and_read_nothing() {
    let sandbox = Sandbox::new();
    let empty_cwd = sandbox.0.join("empty-cwd");
    dirs::private_dir(&empty_cwd).unwrap();

    let mut outputs = Vec::new();
    for flag in ["--version", "-V"] {
        let out = Command::new(fixture_cli())
            .arg(flag)
            .env_clear()
            .env("PATH", sandbox.0.join("bin"))
            .env("HOME", sandbox.0.join("home"))
            .env("OPENWIZ_STATE_DIR", sandbox.0.join("state"))
            .env("OPENWIZ_FIXTURE_PROGRAM", sandbox.0.join("bin/room-cli"))
            .env("CP1_CALLS", sandbox.0.join("calls"))
            .current_dir(&empty_cwd)
            .stdin(Stdio::null())
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(0), "{flag}");
        assert!(out.stderr.is_empty(), "{flag} stderr must be empty");
        let (version, commit, kind) = parse_version_output(&out.stdout);
        assert_eq!(version, env!("CARGO_PKG_VERSION"), "{flag}");
        assert!(is_short_commit(&commit), "unexpected commit {commit:?}");
        assert!(matches!(kind.as_str(), "source build" | "release build"));
        outputs.push(out.stdout);
    }

    assert_eq!(outputs[0], outputs[1], "--version and -V must match");
    assert!(!sandbox.0.join("calls").exists());
    assert!(!sandbox.0.join("state").exists());
    assert!(!sandbox.0.join("home").exists());
    assert_eq!(fs::read_dir(&empty_cwd).unwrap().count(), 0);
}

#[test]
fn version_preserves_existing_state_and_rejects_extra_arguments_before_discovery() {
    let sandbox = Sandbox::new();
    dirs::private_dir(sandbox.0.join("state")).unwrap();
    fs::write(sandbox.0.join("state/sentinel"), b"existing state\n").unwrap();

    assert_eq!(sandbox.run(&["--version"]).status.code(), Some(0));
    assert_eq!(
        fs::read(sandbox.0.join("state/sentinel")).unwrap(),
        b"existing state\n"
    );
    assert_eq!(fs::read_dir(sandbox.0.join("state")).unwrap().count(), 1);

    let invalid_utf8 = vec![OsString::from("--version"), OsString::from_vec(vec![0xff])];
    for args in [
        os(&["--version", "extra"]),
        os(&["-V", "extra"]),
        os(&["-V", "--help"]),
        invalid_utf8,
    ] {
        let out = sandbox.run_os(&args);
        assert_eq!(out.status.code(), Some(2), "{args:?}");
        assert!(out.stdout.is_empty(), "{args:?}");
        assert!(out.stderr.starts_with(b"openwiz:"), "{args:?}");
    }
    assert!(!sandbox.0.join("calls").exists());
    assert!(!sandbox.0.join("home").exists());
    assert_eq!(
        fs::read(sandbox.0.join("state/sentinel")).unwrap(),
        b"existing state\n"
    );
}

#[test]
fn version_is_listed_in_help_and_agent_catalogue() {
    let sandbox = Sandbox::new();
    let help = sandbox.run(&["--help"]);
    assert_eq!(help.status.code(), Some(0));
    assert!(
        std::str::from_utf8(&help.stdout)
            .unwrap()
            .contains("openwiz --version | -V")
    );

    let catalogue = discovered();
    let form = catalogue["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|entry| entry["name"] == "version")
        .expect("help --agent must list version");
    assert_eq!(form["argv"], serde_json::json!(["--version"]));
    assert_eq!(form["aliases"], serde_json::json!([["-V"]]));
    assert_eq!(form["effects"], serde_json::json!(["none"]));
    assert_eq!(form["sources"], serde_json::json!([]));
    assert_eq!(form["json"], Value::Bool(false));
}

#[test]
fn version_formatting_distinguishes_release_and_source_builds_and_handles_missing_commit() {
    let sha = "0123456789abcdef0123456789abcdef01234567";
    assert_eq!(
        openwiz_cli::version::format_line("0.1.4", sha, false, true),
        "openwiz 0.1.4 (0123456) release build\n"
    );
    assert_eq!(
        openwiz_cli::version::format_line("0.1.4", sha, false, false),
        "openwiz 0.1.4 (0123456) source build\n"
    );
    assert_eq!(
        openwiz_cli::version::format_line("0.1.4", sha, true, true),
        "openwiz 0.1.4 (0123456) source build\n"
    );
    assert_eq!(
        openwiz_cli::version::format_line("0.0.1-dev", sha, false, true),
        "openwiz 0.0.1-dev (0123456) source build\n"
    );
    for bad in [
        "",
        "unavailable",
        "0123456",
        "0123456789ABCDEF0123456789ABCDEF01234567",
        "zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz",
    ] {
        assert_eq!(
            openwiz_cli::version::format_line("0.1.4", bad, false, true),
            "openwiz 0.1.4 (unavailable) release build\n",
            "bad commit {bad:?}"
        );
    }
}

#[test]
fn version_handles_write_failure_and_safe_retry_without_corrupting_output() {
    struct FailingWriter;
    impl std::io::Write for FailingWriter {
        fn write(&mut self, _buf: &[u8]) -> std::io::Result<usize> {
            Err(std::io::Error::new(
                std::io::ErrorKind::BrokenPipe,
                "synthetic broken pipe",
            ))
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    let args = os(&["--version"]);
    let mut err = Vec::new();
    assert_eq!(
        openwiz_cli::version::run(&args, &mut FailingWriter, &mut err),
        openwiz_cli::EXIT_READ_FAILED
    );
    assert_eq!(
        std::str::from_utf8(&err).unwrap(),
        "openwiz: could not write output\n"
    );

    let (mut out, mut retry_err) = (Vec::new(), Vec::new());
    assert_eq!(
        openwiz_cli::version::run(&args, &mut out, &mut retry_err),
        openwiz_cli::EXIT_OK
    );
    assert!(retry_err.is_empty());
    assert_eq!(
        std::str::from_utf8(&out).unwrap(),
        openwiz_cli::version::render()
    );
}

#[test]
fn compiled_openwiz_binary_version_agrees_with_build_identity() {
    let target = Path::new(env!("CARGO_TARGET_TMPDIR")).parent().unwrap();
    let build = Command::new(env!("CARGO"))
        .args(["build", "--locked", "-p", "openwiz-cli", "--bin", "openwiz"])
        .arg("--target-dir")
        .arg(target)
        .current_dir(ROOT)
        .output()
        .unwrap();
    assert!(
        build.status.success(),
        "{}",
        String::from_utf8_lossy(&build.stderr)
    );
    let bin = target
        .join("debug")
        .join(format!("openwiz{}", std::env::consts::EXE_SUFFIX));
    let sandbox = Sandbox::new();
    let empty_cwd = sandbox.0.join("empty-bin-cwd");
    dirs::private_dir(&empty_cwd).unwrap();

    let id_out = run_bin(&bin, &["--build-identity"], &empty_cwd);
    assert_eq!(id_out.status.code(), Some(0));
    let id_json: Value = serde_json::from_slice(&id_out.stdout).unwrap();

    let ver_out = run_bin(&bin, &["--version"], &empty_cwd);
    assert_eq!(ver_out.status.code(), Some(0));
    assert!(ver_out.stderr.is_empty());
    let (version, commit, kind) = parse_version_output(&ver_out.stdout);
    assert_eq!(version, id_json["version"].as_str().unwrap());
    let source = id_json["source"].as_str().unwrap();
    assert_eq!(commit, openwiz_cli::version::short_commit(source));
    assert_eq!(kind, "source build");
    for flag in ["--version", "-V"] {
        let err_out = run_bin(&bin, &[flag, "--json"], &empty_cwd);
        assert_eq!(err_out.status.code(), Some(2));
        let doc: Value = serde_json::from_slice(&err_out.stdout).unwrap();
        assert_eq!(doc["schema"], "openwiz.cli-error.v1");
        assert_eq!(doc["command"], "version");
    }
    assert_eq!(fs::read_dir(&empty_cwd).unwrap().count(), 0);
}

#[test]
fn version_usage_errors_emit_cli_error_json_only_on_genuine_json_option() {
    let sandbox = Sandbox::new();
    let contract: Value = serde_json::from_str(
        &fs::read_to_string(Path::new(ROOT).join("contracts/cli.v1.schema.json")).unwrap(),
    )
    .unwrap();
    for args in [
        os(&["--version", "--json"]),
        os(&["-V", "--json"]),
        os(&["--version", "extra", "--json"]),
        os(&["-V", "--help", "--json"]),
        vec![
            OsString::from("--version"),
            OsString::from_vec(vec![0xff]),
            OsString::from("--json"),
        ],
        vec![
            OsString::from("-V"),
            OsString::from("--json"),
            OsString::from_vec(vec![0xff]),
        ],
    ] {
        let out = sandbox.run_os(&args);
        assert_eq!(out.status.code(), Some(2), "{args:?}");
        assert!(out.stderr.starts_with(b"openwiz:"), "{args:?}");
        assert!(out.stdout.ends_with(b"\n"), "{args:?}: {:?}", out.stdout);
        let doc: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(schema::validate(&contract, &doc), Vec::<String>::new());
        assert_eq!(doc["schema"], "openwiz.cli-error.v1");
        assert_eq!(doc["command"], "version");
        assert_eq!(doc["exit_code"], 2);
        assert_eq!(doc["error"]["kind"], "usage");
    }
    for args in [
        &["--version", "--", "--json"][..],
        &["-V", "--", "--json"][..],
        &["--version", "--json=true"][..],
        &["-V", "--json=true"][..],
    ] {
        let out = sandbox.run(args);
        assert_eq!(out.status.code(), Some(2), "{args:?}");
        assert!(out.stdout.is_empty(), "{args:?}: {:?}", out.stdout);
        assert!(out.stderr.starts_with(b"openwiz:"), "{args:?}");
    }
    assert!(!sandbox.0.join("calls").exists());
    assert!(!sandbox.0.join("state").exists());
    assert!(!sandbox.0.join("home").exists());
}

#[test]
fn stable_release_profile_builds_distinguish_source_from_explicit_packaged_release() {
    let sandbox = Sandbox::new();
    let (ws, target, empty_cwd) = (
        sandbox.0.join("ws"),
        sandbox.0.join("target"),
        sandbox.0.join("empty-cwd"),
    );
    dirs::private_dir(&ws).unwrap();
    dirs::private_dir(&empty_cwd).unwrap();
    let root = Path::new(ROOT);
    for dir in ["crates", "tests", "contracts", "tools"] {
        symlink(root.join(dir), ws.join(dir)).unwrap();
    }
    let current = env!("CARGO_PKG_VERSION");
    let manifest = fs::read_to_string(root.join("Cargo.toml")).unwrap();
    let old_header = format!("[workspace.package]\nversion = \"{current}\"");
    assert_eq!(manifest.matches(&old_header).count(), 1);
    fs::write(
        ws.join("Cargo.toml"),
        manifest.replace(&old_header, "[workspace.package]\nversion = \"0.1.4\""),
    )
    .unwrap();
    let lock = fs::read_to_string(root.join("Cargo.lock")).unwrap();
    let old_lock = format!("\nversion = \"{current}\"\n");
    let mut blocks: Vec<String> = lock.split("[[package]]").map(str::to_owned).collect();
    for block in blocks.iter_mut().skip(1) {
        if !block.contains("\nsource = ") {
            *block = block.replacen(&old_lock, "\nversion = \"0.1.4\"\n", 1);
        }
    }
    fs::write(ws.join("Cargo.lock"), blocks.join("[[package]]")).unwrap();

    let sha = "0123456789abcdef0123456789abcdef01234567";
    let bin = target
        .join("release")
        .join(format!("openwiz{}", std::env::consts::EXE_SUFFIX));
    for (signal, expected_kind) in [
        (None, "source build"),
        (Some("1"), "release build"),
        (Some("0"), "source build"),
    ] {
        let mut cmd = Command::new(env!("CARGO"));
        cmd.args([
            "build",
            "--locked",
            "--release",
            "-p",
            "openwiz-cli",
            "--bin",
            "openwiz",
        ])
        .arg("--target-dir")
        .arg(&target)
        .current_dir(&ws)
        .env("OPENWIZ_SERVICE_BUILD", sha)
        .env_remove("OPENWIZ_RELEASE_BUILD");
        if let Some(value) = signal {
            cmd.env("OPENWIZ_RELEASE_BUILD", value);
        }
        let build = cmd.output().unwrap();
        assert!(
            build.status.success(),
            "{}",
            String::from_utf8_lossy(&build.stderr)
        );
        for flag in ["--version", "-V"] {
            let out = run_bin(&bin, &[flag], &empty_cwd);
            assert_eq!(out.status.code(), Some(0));
            assert!(out.stderr.is_empty());
            assert_eq!(
                std::str::from_utf8(&out.stdout).unwrap(),
                format!("openwiz 0.1.4 (0123456) {expected_kind}\n"),
                "signal={signal:?} flag={flag}"
            );
        }
    }
}
