use std::io::Read as _;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::thread;
use std::time::{Duration, Instant};

use openwiz_core::limits::READ_TIMEOUT;
use openwiz_core::source::SourceError;

use crate::allowlist::Invocation;

pub type Execute = dyn Fn(&Invocation, Instant) -> Result<Vec<u8>, SourceError> + Send + Sync;

#[derive(Clone)]
pub struct Executor(Execution);

#[derive(Clone)]
enum Execution {
    Program(std::path::PathBuf, Duration),
    Supplied(std::sync::Arc<Execute>),
}

impl std::fmt::Debug for Executor {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("GitHub executor")
    }
}

impl Executor {
    pub fn program(program: impl Into<std::path::PathBuf>) -> Self {
        Self(Execution::Program(program.into(), READ_TIMEOUT))
    }

    pub fn supplied(execute: std::sync::Arc<Execute>) -> Self {
        Self(Execution::Supplied(execute))
    }
    pub fn run(&self, call: &Invocation, deadline: Instant) -> Result<Vec<u8>, SourceError> {
        match &self.0 {
            Execution::Program(program, timeout) => {
                run_inner(program, call, deadline, false, *timeout)?.ordinary()
            }
            Execution::Supplied(execute) => execute(call, deadline),
        }
    }
    pub(crate) fn checks(
        &self,
        call: &Invocation,
        deadline: Instant,
    ) -> Result<Vec<u8>, SourceError> {
        match &self.0 {
            Execution::Program(program, timeout) => run_checks(program, call, deadline, *timeout),
            Execution::Supplied(execute) => execute(call, deadline),
        }
    }
}

pub const MAX_STDOUT_BYTES: usize = 32 * 1024 * 1024;

const MAX_STDERR_BYTES: usize = 64 * 1024;

const DRAIN_GRACE: Duration = Duration::from_millis(100);

const POLL: Duration = Duration::from_millis(5);

pub fn run(program: &Path, call: &Invocation, deadline: Instant) -> Result<Vec<u8>, SourceError> {
    run_inner(program, call, deadline, false, READ_TIMEOUT)?.ordinary()
}

fn run_checks(
    program: &Path,
    call: &Invocation,
    deadline: Instant,
    read_timeout: Duration,
) -> Result<Vec<u8>, SourceError> {
    let argv = call.argv();
    if argv.len() != 5
        || argv[0] != "pr"
        || argv[1] != "checks"
        || argv[3] != "--json"
        || argv[4] != "bucket,name"
    {
        return Err(SourceError::Unavailable {
            detail: "the checks runner accepts only the checks read".to_owned(),
        });
    }
    run_inner(program, call, deadline, true, read_timeout)?.ordinary()
}

struct Captured {
    stdout: Vec<u8>,
    failure: Option<SourceError>,
}

impl Captured {
    fn ordinary(self) -> Result<Vec<u8>, SourceError> {
        match self.failure {
            Some(error) => Err(error),
            None => Ok(self.stdout),
        }
    }
}

fn run_inner(
    program: &Path,
    invocation: &Invocation,
    deadline: Instant,
    checks: bool,
    read_timeout: Duration,
) -> Result<Captured, SourceError> {
    let started = Instant::now();
    let stop_at = deadline.min(started + read_timeout);
    if started >= stop_at {
        return Err(SourceError::TimedOut { after_ms: 0 });
    }
    let child = Command::new(program)
        .args(invocation.argv())
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| SourceError::Unavailable {
            detail: format!("{} could not be started: {e}", program.display()),
        })?;
    finish(child, started, stop_at, checks, program)
}

fn finish(
    mut child: Child,
    started: Instant,
    stop_at: Instant,
    checks: bool,
    program: &Path,
) -> Result<Captured, SourceError> {
    let stdout = collect(child.stdout.take(), MAX_STDOUT_BYTES);
    let stderr = collect(child.stderr.take(), MAX_STDERR_BYTES);
    let timed_out = || SourceError::TimedOut {
        after_ms: u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX),
    };

    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {
                let left = stop_at.saturating_duration_since(Instant::now());
                if left.is_zero() {
                    stop(&mut child);
                    return Err(timed_out());
                }
                thread::sleep(POLL.min(left));
            }
            Err(e) => {
                stop(&mut child);
                return Err(SourceError::Unavailable {
                    detail: format!("waiting for {} failed: {e}", program.display()),
                });
            }
        }
    };

    let drain_until = stop_at.max(Instant::now() + DRAIN_GRACE);
    let left = drain_until.saturating_duration_since(Instant::now());
    let (out, out_complete) = stdout.recv_timeout(left).map_err(|_| timed_out())?;
    let left = drain_until.saturating_duration_since(Instant::now());
    let (err, err_complete) = stderr.recv_timeout(left).unwrap_or_default();

    if out.len() > MAX_STDOUT_BYTES {
        return Err(SourceError::Malformed {
            detail: format!("printed more than {MAX_STDOUT_BYTES} bytes"),
        });
    }
    if status.success() {
        return Ok(Captured {
            stdout: out,
            failure: None,
        });
    }
    if checks
        && status.code() == Some(1)
        && out_complete
        && out.is_empty()
        && err_complete
        && err.len() <= MAX_STDERR_BYTES
        && no_checks(&err)
    {
        return Ok(Captured {
            stdout: b"[]".to_vec(),
            failure: None,
        });
    }
    Ok(Captured {
        stdout: out,
        failure: Some(SourceError::CommandFailed {
            exit_code: status.code(),
            detail: diagnostic(&err),
        }),
    })
}

// comment-ok: P8a (tests/proof/p08a_allowlist_static.rs) reads the next line as the App runner's start
// T7 App runner. The personal runner above retains its original spawn chain.
pub(crate) fn run_app(
    program: &Path,
    call: &Invocation,
    credential: &str,
    repository: &str,
    deadline: Instant,
) -> Result<Vec<u8>, SourceError> {
    let started = Instant::now();
    let stop_at = deadline.min(started + READ_TIMEOUT);
    if started >= stop_at || credential.is_empty() {
        return Err(SourceError::TimedOut { after_ms: 0 });
    }
    let child = Command::new(program)
        .args(call.argv())
        .env_clear()
        .env("GH_TOKEN", credential)
        .env("GH_REPO", repository)
        .env("GH_HOST", "github.com")
        .env("PATH", "/usr/bin:/bin")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|_| SourceError::Unavailable {
            detail: "App child could not start".to_owned(),
        })?;
    let argv = call.argv();
    let checks = argv.len() == 5
        && argv[0] == "pr"
        && argv[1] == "checks"
        && argv[3] == "--json"
        && argv[4] == "bucket,name";
    finish(child, started, stop_at, checks, program)?.ordinary()
}

pub(crate) fn app_output(
    mut child: Child,
    input: Vec<u8>,
    deadline: Instant,
) -> Result<Vec<u8>, SourceError> {
    use std::io::Write as _;
    let started = Instant::now();
    let stop_at = deadline.min(started + READ_TIMEOUT);
    let stdin = child.stdin.take();
    let (sent, received) = mpsc::channel();
    thread::spawn(move || {
        let ok = stdin.is_some_and(|mut pipe| pipe.write_all(&input).is_ok());
        let _ = sent.send(ok);
    });
    let out = finish(child, started, stop_at, false, Path::new("App child"))?.ordinary()?;
    match received.recv_timeout(stop_at.saturating_duration_since(Instant::now())) {
        Ok(true) => Ok(out),
        _ => Err(SourceError::Unavailable {
            detail: "App child input failed".to_owned(),
        }),
    }
}
// comment-ok: P8a (tests/proof/p08a_allowlist_static.rs) reads the next line as the App runner's end
// End T7 App runner.

fn no_checks(stderr: &[u8]) -> bool {
    std::str::from_utf8(stderr)
        .ok()
        .and_then(|s| s.strip_prefix("no checks reported on the '"))
        .and_then(|s| s.strip_suffix("' branch\n"))
        .is_some_and(crate::fleets::is_branch)
}

fn diagnostic(stderr: &[u8]) -> String {
    let text = String::from_utf8_lossy(stderr);
    let Some(line) = text.lines().map(str::trim).find(|l| !l.is_empty()) else {
        return "no error output".to_owned();
    };
    match http_status(line) {
        Some(code) => format!("gh error: HTTP {code} (detail withheld)"),
        None => "gh error (detail withheld)".to_owned(),
    }
}

fn http_status(line: &str) -> Option<&str> {
    let bytes = line.as_bytes();
    line.match_indices("HTTP ").find_map(|(i, _)| {
        let code = line.get(i + 5..i + 8)?;
        let starts_word = i == 0 || !bytes[i - 1].is_ascii_alphanumeric();
        let ends_word = !bytes.get(i + 8).is_some_and(u8::is_ascii_digit);
        (starts_word && ends_word && is_status(code)).then_some(code)
    })
}

fn is_status(code: &str) -> bool {
    let b = code.as_bytes();
    b.len() == 3 && (b'1'..=b'5').contains(&b[0]) && b[1..].iter().all(u8::is_ascii_digit)
}

fn collect(
    pipe: Option<impl std::io::Read + Send + 'static>,
    limit: usize,
) -> Receiver<(Vec<u8>, bool)> {
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut buf = Vec::new();
        let complete =
            pipe.is_some_and(|pipe| pipe.take(limit as u64 + 1).read_to_end(&mut buf).is_ok());
        let _ = tx.send((buf, complete));
    });
    rx
}

fn stop(child: &mut Child) {
    let _ = child.kill();
    let _ = child.wait();
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::path::PathBuf;
    use std::time::Duration;

    use super::*;

    const SH: &str = "/bin/sh";

    fn sh(script: &str, args: &[&str], deadline: Instant) -> Result<Vec<u8>, SourceError> {
        let mut argv = vec!["-c", script, "sh"];
        argv.extend_from_slice(args);
        run(Path::new(SH), &Invocation::for_test(&argv), deadline)
    }

    fn soon() -> Instant {
        Instant::now() + Duration::from_secs(10)
    }

    fn scratch(test: &str) -> PathBuf {
        let dir = std::env::temp_dir()
            .join(format!("openwiz-github-process-{}", std::process::id()))
            .join(test);
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).expect("scratch directory");
        dir
    }

    #[test]
    fn a_call_that_succeeds_returns_exactly_its_stdout() {
        assert_eq!(
            sh("printf 'a\\n\\tb'; printf 'ignored' >&2", &[], soon()),
            Ok(b"a\n\tb".to_vec())
        );
    }

    #[test]
    fn the_call_gets_exactly_the_invocations_arguments() {
        let args = ["one two", "--json", "-x", "", "a'b\"c", "$HOME"];
        assert_eq!(
            sh("printf '%s|' \"$@\"", &args, soon()),
            Ok(b"one two|--json|-x||a'b\"c|$HOME|".to_vec())
        );
    }

    #[test]
    fn its_stdin_is_closed_so_it_can_never_wait_for_input() {
        assert_eq!(sh("cat", &[], soon()), Ok(Vec::new()));
    }

    #[test]
    fn a_failed_call_shows_only_its_exit_code_and_an_http_status() {
        for (stderr, detail) in [
            (
                "HTTP 404: Not Found (https://api.github.invalid/repos/someone/repo/issues/1)",
                "gh error: HTTP 404 (detail withheld)",
            ),
            (
                "gh: Not Found (HTTP 404)",
                "gh error: HTTP 404 (detail withheld)",
            ),
            (
                "\n  \nHTTP 502: Bad Gateway",
                "gh error: HTTP 502 (detail withheld)",
            ),
            (
                "GraphQL: Could not resolve to an Issue with the number of 1. (repository.issue)",
                "gh error (detail withheld)",
            ),
            (
                "token=synthetic-secret /synthetic/path",
                "gh error (detail withheld)",
            ),
            ("\u{1b}[31merror\u{1b}[0m", "gh error (detail withheld)"),
            ("HTTP 4040: not a status", "gh error (detail withheld)"),
            ("XHTTP 404", "gh error (detail withheld)"),
            ("HTTP 700", "gh error (detail withheld)"),
            ("", "no error output"),
        ] {
            assert_eq!(
                sh("printf '%s' \"$1\" >&2; exit 3", &[stderr], soon()),
                Err(SourceError::CommandFailed {
                    exit_code: Some(3),
                    detail: detail.to_owned(),
                }),
                "{stderr:?}"
            );
        }
    }

    #[test]
    fn the_ordinary_runner_still_refuses_the_exact_no_checks_error() {
        assert_eq!(
            sh(
                "printf '%s' \"$1\" >&2; exit 1",
                &["no checks reported on the 'room/syn-2' branch\n"],
                soon(),
            ),
            Err(SourceError::CommandFailed {
                exit_code: Some(1),
                detail: "gh error (detail withheld)".to_owned(),
            })
        );
    }

    #[test]
    fn the_checks_runner_refuses_other_reads_before_starting_anything() {
        for argv in [
            &["--version"][..],
            &["repo", "view", "--json", "nameWithOwner"],
            &[
                "pr",
                "view",
                "2",
                "--json",
                "comments",
                "--jq",
                "[.comments[].body]",
            ],
        ] {
            let invocation = Invocation::new(argv).expect("an allowlisted read");
            assert_eq!(
                run_checks(
                    Path::new("/synthetic/missing-gh"),
                    &invocation,
                    soon(),
                    READ_TIMEOUT
                ),
                Err(SourceError::Unavailable {
                    detail: "the checks runner accepts only the checks read".to_owned(),
                })
            );
        }
    }

    #[test]
    fn a_call_is_stopped_at_the_deadline_and_reaped() {
        let dir = scratch("deadline");
        let pid_file = dir.join("pid");
        let deadline = Instant::now() + Duration::from_secs(2);
        let script = "echo $$ > \"$1\"; exec sleep 30";
        let got = sh(script, &[pid_file.to_str().unwrap()], deadline);
        assert!(matches!(got, Err(SourceError::TimedOut { .. })), "{got:?}");
        let pid = fs::read_to_string(&pid_file).expect("the call started");
        assert!(
            !Path::new("/proc").join(pid.trim()).exists(),
            "the stopped call {pid} is still there"
        );
    }

    #[test]
    fn a_deadline_already_passed_starts_nothing() {
        let dir = scratch("passed");
        let marker = dir.join("started");
        let got = sh("touch \"$1\"", &[marker.to_str().unwrap()], Instant::now());
        assert_eq!(got, Err(SourceError::TimedOut { after_ms: 0 }));
        assert!(!marker.exists(), "the call was started");
    }

    #[test]
    fn too_much_output_is_malformed() {
        let script = "head -c 33554433 /dev/zero";
        let got = sh(script, &[], soon());
        assert!(matches!(got, Err(SourceError::Malformed { .. })), "{got:?}");
    }

    #[test]
    fn a_program_that_cannot_start_is_unavailable() {
        let invocation = Invocation::for_test(&["--version"]);
        let got = run(Path::new("/synthetic/no/gh"), &invocation, soon());
        assert!(
            matches!(got, Err(SourceError::Unavailable { .. })),
            "{got:?}"
        );
    }
}
