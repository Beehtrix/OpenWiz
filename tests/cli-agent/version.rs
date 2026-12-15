use std::ffi::OsString;
use std::fs;
use std::os::unix::ffi::OsStringExt;
use std::process::{Command, Stdio};

use serde_json::Value;

use crate::{Sandbox, dirs, discovered, fixture_cli};

fn is_short_commit(token: &str) -> bool {
    token == "unavailable"
        || (token.len() == 7
            && token
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)))
}

fn parse_version_output(stdout: &[u8]) -> (String, String, String) {
    let text = std::str::from_utf8(stdout).expect("version output must be UTF-8");
    assert_eq!(
        text.bytes().filter(|&b| b == b'\n').count(),
        1,
        "expected exactly one line, got {text:?}"
    );
    let line = text.strip_suffix('\n').expect("trailing newline");
    let rest = line
        .strip_prefix("openwiz ")
        .unwrap_or_else(|| panic!("expected 'openwiz ' prefix, got {line:?}"));
    let (version, rest) = rest
        .split_once(" (")
        .unwrap_or_else(|| panic!("expected ' (<commit>) ', got {line:?}"));
    let (commit, kind) = rest
        .split_once(") ")
        .unwrap_or_else(|| panic!("expected ') <build kind>', got {line:?}"));
    (version.to_owned(), commit.to_owned(), kind.to_owned())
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
        assert_eq!(
            out.status.code(),
            Some(0),
            "{flag} failed: {}",
            String::from_utf8_lossy(&out.stderr)
        );
        assert!(out.stderr.is_empty(), "{flag} stderr must be empty");
        let (version, commit, kind) = parse_version_output(&out.stdout);
        assert_eq!(version, env!("CARGO_PKG_VERSION"), "{flag}");
        assert!(is_short_commit(&commit), "unexpected commit {commit:?}");
        assert!(
            kind == "source build" || kind == "release build",
            "unexpected build kind {kind:?}"
        );
        outputs.push(out.stdout);
    }

    assert_eq!(outputs[0], outputs[1], "--version and -V must match");
    assert!(!sandbox.0.join("calls").exists(), "zero source calls");
    assert!(!sandbox.0.join("state").exists(), "no state created");
    assert!(!sandbox.0.join("home").exists(), "no home created");
    assert_eq!(
        fs::read_dir(&empty_cwd).unwrap().count(),
        0,
        "empty working directory stays untouched"
    );
}

#[test]
fn version_preserves_existing_state_and_rejects_extra_arguments_before_discovery() {
    let sandbox = Sandbox::new();
    dirs::private_dir(sandbox.0.join("state")).unwrap();
    fs::write(sandbox.0.join("state/sentinel"), b"existing state\n").unwrap();

    let ok = sandbox.run(&["--version"]);
    assert_eq!(ok.status.code(), Some(0));
    assert_eq!(
        fs::read(sandbox.0.join("state/sentinel")).unwrap(),
        b"existing state\n"
    );
    assert_eq!(fs::read_dir(sandbox.0.join("state")).unwrap().count(), 1);

    let invalid_utf8 = vec![OsString::from("--version"), OsString::from_vec(vec![0xff])];
    for args in [
        vec![OsString::from("--version"), OsString::from("extra")],
        vec![OsString::from("-V"), OsString::from("extra")],
        vec![OsString::from("--version"), OsString::from("--json")],
        vec![OsString::from("-V"), OsString::from("--help")],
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
    let help_text = std::str::from_utf8(&help.stdout).unwrap();
    assert!(
        help_text.contains("openwiz --version | -V"),
        "help must list --version | -V:\n{help_text}"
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
        openwiz_cli::version::format_line("0.1.4", sha, false),
        "openwiz 0.1.4 (0123456) release build\n"
    );
    assert_eq!(
        openwiz_cli::version::format_line("0.1.4", sha, true),
        "openwiz 0.1.4 (0123456) source build\n"
    );
    assert_eq!(
        openwiz_cli::version::format_line("0.0.1-dev", sha, false),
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
            openwiz_cli::version::format_line("0.1.4", bad, false),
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

    let args = vec![OsString::from("--version")];
    let mut err = Vec::new();
    let code = openwiz_cli::version::run(&args, &mut FailingWriter, &mut err);
    assert_eq!(code, openwiz_cli::EXIT_READ_FAILED);
    assert_eq!(
        std::str::from_utf8(&err).unwrap(),
        "openwiz: could not write output\n"
    );

    let mut out = Vec::new();
    let mut retry_err = Vec::new();
    let retry_code = openwiz_cli::version::run(&args, &mut out, &mut retry_err);
    assert_eq!(retry_code, openwiz_cli::EXIT_OK);
    assert!(retry_err.is_empty());
    assert_eq!(
        std::str::from_utf8(&out).unwrap(),
        openwiz_cli::version::render()
    );
}

#[test]
fn compiled_openwiz_binary_version_agrees_with_build_identity() {
    let target = std::path::Path::new(env!("CARGO_TARGET_TMPDIR"))
        .parent()
        .unwrap();
    let build = Command::new(env!("CARGO"))
        .args([
            "build",
            "--locked",
            "-p",
            "openwiz-cli",
            "--bin",
            "openwiz",
            "--target-dir",
        ])
        .arg(target)
        .current_dir(crate::ROOT)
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

    let id_out = Command::new(&bin)
        .arg("--build-identity")
        .env_clear()
        .current_dir(&empty_cwd)
        .stdin(Stdio::null())
        .output()
        .unwrap();
    assert_eq!(id_out.status.code(), Some(0));
    let id_json: Value = serde_json::from_slice(&id_out.stdout).unwrap();

    let ver_out = Command::new(&bin)
        .arg("--version")
        .env_clear()
        .current_dir(&empty_cwd)
        .stdin(Stdio::null())
        .output()
        .unwrap();
    assert_eq!(ver_out.status.code(), Some(0));
    assert!(ver_out.stderr.is_empty());
    let (version, commit, kind) = parse_version_output(&ver_out.stdout);
    assert_eq!(version, id_json["version"].as_str().unwrap());
    let source = id_json["source"].as_str().unwrap();
    let expected_commit = if source == "unavailable" {
        "unavailable"
    } else {
        &source[..7]
    };
    assert_eq!(commit, expected_commit);
    assert_eq!(commit, openwiz_cli::version::short_commit(source));
    assert_eq!(kind, "source build");
    assert_eq!(fs::read_dir(&empty_cwd).unwrap().count(), 0);
}
