pub mod agent_help;
pub mod context;
pub mod fleet;
pub mod fleets;
pub mod ghost;
pub mod github_token;
pub mod init;
use openwiz_core::json_once;
pub mod loop_files;
pub mod loops;
pub mod models;
pub mod persona;
pub mod receipt;
pub mod response;
mod settings;
pub mod state;
pub mod usage;
pub mod usage_args;
pub mod usage_history;

pub mod version {
    use std::ffi::OsString;
    use std::io::Write;

    pub const USAGE: &str = "  openwiz --version | -V\n";
    pub const VERSION: &str = env!("CARGO_PKG_VERSION");
    pub const COMMIT: &str = match option_env!("OPENWIZ_SERVICE_BUILD") {
        Some(commit) => commit,
        None => "unavailable",
    };
    pub const RELEASE_BUILD: bool = match option_env!("OPENWIZ_RELEASE_BUILD") {
        Some(value) => matches!(value.as_bytes(), b"1"),
        None => false,
    };

    pub fn short_commit(commit: &str) -> &str {
        let valid = commit.len() == 40
            && commit
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
        if valid { &commit[..7] } else { "unavailable" }
    }

    pub fn build_kind(version: &str, debug_assertions: bool, release_build: bool) -> &'static str {
        if release_build && !debug_assertions && !version.contains('-') {
            "release build"
        } else {
            "source build"
        }
    }

    pub fn format_line(
        version: &str,
        commit: &str,
        debug_assertions: bool,
        release_build: bool,
    ) -> String {
        format!(
            "openwiz {version} ({}) {}\n",
            short_commit(commit),
            build_kind(version, debug_assertions, release_build)
        )
    }

    pub fn render() -> String {
        format_line(VERSION, COMMIT, cfg!(debug_assertions), RELEASE_BUILD)
    }

    pub fn parse(args: &[OsString]) -> Result<(), &'static str> {
        match args {
            [flag] if flag == "--version" || flag == "-V" => Ok(()),
            [flag, ..] if flag == "--version" || flag == "-V" => {
                Err("--version takes no arguments")
            }
            _ => Err("expected --version or -V"),
        }
    }

    pub fn run(args: &[OsString], stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
        if let Err(message) = parse(args) {
            let _ = writeln!(stderr, "openwiz: {message} (see openwiz --help)");
            return crate::EXIT_USAGE;
        }
        let text = render();
        if stdout
            .write_all(text.as_bytes())
            .and_then(|()| stdout.flush())
            .is_err()
        {
            let _ = writeln!(stderr, "openwiz: could not write output");
            return crate::EXIT_READ_FAILED;
        }
        crate::EXIT_OK
    }
}

use std::collections::HashSet;
use std::io::Write;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use openwiz_adapter_cloudroom::TESTED_VERSION;
use openwiz_core::envelope::{Completeness, Envelope, SourceInfo};
use openwiz_core::limits::{FINAL_OUTPUT_MAX_BYTES, MAX_LIMIT, READ_TIMEOUT, RUN_BUDGET};
use openwiz_core::model::{
    BoundedText, Fact, FinalOutput, Grouping, Inventory, Location, Recap, Session, SessionId,
    SessionView, Timestamp,
};
use openwiz_core::ops::{self, Clock, Detail, ListRequest, OpError, Report, ShowRequest};
use openwiz_core::source::{Read, SessionSource};
use serde::Serialize;

pub const EXIT_OK: i32 = 0;
pub const EXIT_READ_FAILED: i32 = 1;
pub const EXIT_USAGE: i32 = 2;
pub const EXIT_NOT_FOUND: i32 = 3;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Command {
    Ls(LsArgs),
    Show(ShowArgs),
    Help,
    AgentHelp,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct LsArgs {
    pub long: bool,
    pub all: bool,
    pub hidden: bool,
    pub limit: Option<usize>,
    pub offset: Option<usize>,
    pub json: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ShowArgs {
    pub id: String,
    pub json: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UsageError(pub String);

#[derive(Clone, Copy, Debug, Default)]
pub struct SystemClock;

impl Clock for SystemClock {
    fn now(&self) -> Timestamp {
        let since = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default();
        Timestamp(i64::try_from(since.as_millis()).unwrap_or(i64::MAX))
    }

    fn monotonic(&self) -> Instant {
        Instant::now()
    }
}

pub fn help() -> String {
    format!(
        "openwiz: CloudRoom inventory and approved fleet actions.

Usage:
  openwiz ls [-l] [-a] [--hidden] [--limit N] [--offset N] [--json]
  openwiz show <id> [--json]
  openwiz models [--json] [--host NAME]
  openwiz models show [--json] [--host NAME]
  openwiz models list [--save] [--json]
  openwiz models set <role> <provider> <model> <effort> [--json] [--host NAME]
  openwiz models set <small-builder|fixer> follows-builder [--json] [--host NAME]
{fleets_usage}{fleet_usage}{tick_usage}{receipt_usage}{loops_usage}{loop_files_usage}{init_usage}{github_usage}  openwiz help --agent
  openwiz help
  openwiz --help
{version_usage}
  help --agent  compact JSON catalogue of shipped commands, flags, effects,
                success schemas and exits; no source calls or state changes

  ls          sessions, grouped under /factories/<project>/
  -l          also read each session on the page with thread show, for its
              reported configuration (model and effort)
  -a          include archived sessions
  --hidden    include hidden sessions
  --limit N   sessions per page, 0 to {MAX_LIMIT} (default {default})
  --offset N  skip the first N sessions (default 0)
  --json      print the openwiz.inventory.v1 envelope instead of text
  show <id>   one session, with its final output (at most {kib} KiB), never a log tail

Order: most recently updated first, then by session id; sessions whose update time is unknown come last.

ls and show can read and show room-cli --version.
Any version runs; one other than the run's own live-tested version is marked untested, or not live-tested while it has none.
Live-tested: the reads with {TESTED_VERSION}.
Each read stops after {read} seconds and is not retried; a run stops after {budget} seconds.
A result is complete or partial: its gaps say what is missing.

models
  With the cloud host, reads the options from one CloudRoom cloud status read, which
  may answer from a saved copy. Other hosts show OpenWiz's current choices for the
  Claude Code and Codex programs on PATH. --host NAME overrides the saved project
  host, with cloud as the fallback. Nothing is marked default. --json prints
  openwiz.cloud-options.v1.
models show|list|set
  Run from the project root; they read docs/agents/fleet.md (contracts/models.v1.md).
  show: each role's harness, model and effort, what it follows, and each family's
  review and fix round; no cloud status read. list: the options above with the
  recommended choice per role; --save writes docs/agents/models-offered.json.
  show and set accept --host NAME. Show reads the roles for every host.
  set: checks the choice against the CloudRoom list for cloud, or accepts settable
  IDs for an installed harness for other hosts. It rewrites the role's row and
  matching older rows, writes the snapshot and prints what changed. The
  follows-builder form skips the catalogue. Roles: orchestrator, builder,
  reviewer, small-builder, fixer. --json prints openwiz.models-show.v1,
  openwiz.models-list.v1 or openwiz.models-set.v1.
{loops_help}{loop_files_help}{fleets_help}{fleet_help}{tick_help}{receipt_help}{github_help}
Exit codes:
  0  a result was printed, complete or partial
  1  a read failed
  1  ls, show and the help commands: the output could not be written or flushed;
     some of it may already be on stdout
  2  usage error, or a request out of bounds
  3  show: the session was not found
  0  models: options were printed
  13 models: nothing can be offered right now; the report says why
  1  models show|list|set: fleet.md missing, unreadable or refused, or a failed write
  5  models set: not offered, or not writable to the Models table; nothing was changed
{fleets_exit_codes}{fleet_exit_codes}{receipt_exit_codes}On an error, stdout is empty unless ls, show or a help command fails to write or
flush output, when some of it may already be on stdout, or unless --json was given.
With --json, a handled failure with no outcome report of its own prints
openwiz.cli-error.v1 on stdout; a failed write or flush is the exception and
prints no JSON error. Diagnostics may appear on stderr either way.
",
        default = ops::ListRequest::default().limit,
        kib = FINAL_OUTPUT_MAX_BYTES / 1024,
        read = READ_TIMEOUT.as_secs(),
        budget = RUN_BUDGET.as_secs(),
        loops_usage = loops::USAGE,
        loop_files_usage = loop_files::USAGE,
        init_usage = init::USAGE,
        github_usage = github_token::USAGE,
        github_help = github_token::HELP,
        fleets_usage = fleets::USAGE,
        fleet_usage = fleet::USAGE,
        tick_usage = fleet::tick::USAGE,
        loops_help = loops::HELP,
        loop_files_help = loop_files::HELP,
        fleets_help = fleets::HELP,
        fleet_help = fleet::HELP,
        tick_help = fleet::tick::HELP,
        fleets_exit_codes = fleets::EXIT_CODES,
        fleet_exit_codes = fleet::EXIT_CODES,
        receipt_usage = receipt::USAGE,
        receipt_help = receipt::HELP,
        receipt_exit_codes = receipt::EXIT_CODES,
        version_usage = version::USAGE,
    )
}

pub fn parse(args: &[String]) -> Result<Command, UsageError> {
    if args == ["help", "--agent"] {
        return Ok(Command::AgentHelp);
    }
    if args.first().is_some_and(|a| a == "help") {
        return if args.len() == 1 || args == ["help", "--json"] {
            Ok(Command::Help)
        } else {
            Err(UsageError("help takes only --agent or --json".to_owned()))
        };
    }
    let (command, rest) = match args.split_first() {
        Some((first, rest)) => (first.as_str(), rest),
        None => return Err(UsageError("no command given".to_owned())),
    };
    if rest.iter().any(|a| a == "--help" || a == "-h") {
        return Ok(Command::Help);
    }
    match command {
        "--help" | "-h" => Ok(Command::Help),
        "ls" => parse_ls(rest).map(Command::Ls),
        "show" => parse_show(rest).map(Command::Show),
        "ui" => Err(UsageError(
            "the terminal app was removed in OpenWiz 0.0.16; nothing was opened".to_owned(),
        )),
        other => Err(UsageError(format!("unknown command {}", clean(other)))),
    }
}

fn parse_ls(args: &[String]) -> Result<LsArgs, UsageError> {
    let mut ls = LsArgs::default();
    let mut args = args.iter();
    while let Some(arg) = args.next() {
        let (flag, inline) = match arg.split_once('=') {
            Some((flag, value)) if flag.starts_with("--") => (flag, Some(value.to_owned())),
            _ => (arg.as_str(), None),
        };
        match flag {
            "--hidden" | "--json" if inline.is_some() => {
                return Err(UsageError(format!("{flag} takes no value")));
            }
            "--hidden" => ls.hidden = true,
            "--json" => ls.json = true,
            "--limit" | "--offset" => {
                let value = match inline.or_else(|| args.next().cloned()) {
                    Some(value) => value,
                    None => return Err(UsageError(format!("{flag} needs a number"))),
                };
                let n: usize = value.parse().map_err(|_| {
                    UsageError(format!(
                        "{flag} needs a whole number, not {}",
                        clean(&value)
                    ))
                })?;
                if flag == "--limit" {
                    ls.limit = Some(n);
                } else {
                    ls.offset = Some(n);
                }
            }
            short
                if short.len() > 1
                    && short.starts_with('-')
                    && !short.starts_with("--")
                    && short[1..].chars().all(|c| c == 'l' || c == 'a') =>
            {
                ls.long |= short.contains('l');
                ls.all |= short.contains('a');
            }
            other => return Err(UsageError(format!("unknown option {}", clean(other)))),
        }
    }
    Ok(ls)
}

fn parse_show(args: &[String]) -> Result<ShowArgs, UsageError> {
    let mut id = None;
    let mut json = false;
    for arg in args {
        if arg == "--json" {
            json = true;
        } else if arg.starts_with('-') {
            return Err(UsageError(format!("unknown option {}", clean(arg))));
        } else if id.is_some() {
            return Err(UsageError("show takes one session id".to_owned()));
        } else {
            id = Some(arg.clone());
        }
    }
    match id {
        Some(id) => Ok(ShowArgs { id, json }),
        None => Err(UsageError("show needs a session id".to_owned())),
    }
}

pub fn run(
    args: &[String],
    source: &dyn SessionSource,
    clock: &dyn Clock,
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> i32 {
    if args.first().is_some_and(|a| a == "settings") {
        return settings::run(&args[1..], stdout, stderr);
    }
    if args.first().is_some_and(|a| a == "usage") {
        return usage::run(&args[1..], stdout, stderr);
    }
    if args.first().is_some_and(|a| a == "github") {
        return github_token::run(&args[1..], github_token::Context::system(), stdout, stderr);
    }
    let command = match parse(args) {
        Ok(command) => command,
        Err(UsageError(message)) => {
            let _ = writeln!(stderr, "openwiz: {message} (see openwiz --help)");
            return EXIT_USAGE;
        }
    };
    let printed = match command {
        Command::Help => Ok(response::help(response::Request::new(args).json, help())),
        Command::AgentHelp => Ok(agent_help::render()),
        Command::Ls(ls) => {
            let request = ListRequest {
                detail: if ls.long { Detail::Long } else { Detail::Short },
                include_hidden: ls.hidden,
                include_archived: ls.all,
                limit: ls.limit.unwrap_or(ListRequest::default().limit),
                offset: ls.offset.unwrap_or(0),
                budget: RUN_BUDGET,
            };
            ops::list_report(source, clock, &request).map(|report| {
                if ls.json {
                    json(&report.envelope)
                } else {
                    render_list(&report, ls.long)
                }
            })
        }
        Command::Show(show) => {
            let request = ShowRequest {
                id: SessionId(show.id),
                budget: RUN_BUDGET,
            };
            ops::show_report(source, clock, &request).map(|report| {
                if show.json {
                    json(&report.envelope)
                } else {
                    render_show(&report)
                }
            })
        }
    };
    match printed {
        Ok(text) => {
            if stdout
                .write_all(text.as_bytes())
                .and_then(|()| stdout.flush())
                .is_err()
            {
                let _ = writeln!(stderr, "openwiz: could not write output");
                return EXIT_READ_FAILED;
            }
            EXIT_OK
        }
        Err(error) => {
            let (code, message) = failure(source, &error);
            let _ = writeln!(stderr, "openwiz: {}", clean(&message));
            code
        }
    }
}

fn failure(source: &dyn SessionSource, error: &OpError) -> (i32, String) {
    match error {
        OpError::ListFailed(e) => (
            EXIT_READ_FAILED,
            format!("{} {e}", source.read_name(Read::Sessions)),
        ),
        OpError::ShowFailed(e) => (
            EXIT_READ_FAILED,
            format!("{} {e}", source.read_name(Read::SessionDetail)),
        ),
        OpError::NotFound(id) => (EXIT_NOT_FOUND, format!("session {} not found", id.0)),
        OpError::InvalidRequest(why) => (EXIT_USAGE, why.clone()),
    }
}

fn json<T: Serialize>(envelope: &Envelope<T>) -> String {
    let mut text = serde_json::to_string_pretty(envelope)
        .unwrap_or_else(|e| format!("{{\"error\": \"{e}\"}}"));
    text.push('\n');
    text
}

pub fn render_list(report: &Report<Inventory>, long: bool) -> String {
    let envelope = &report.envelope;
    let mut out = header(if long { "ls -l" } else { "ls" }, envelope);
    if let Some(c) = &envelope.coverage.counts {
        out.push_str(&format!(
            "counts: listed {}, unreadable {}, excluded_hidden {}, excluded_archived {}, \
             hidden_read {}, archived_read {}, matched {}, offset {}, limit {}, shown {}\n",
            c.listed,
            c.unreadable,
            c.excluded_hidden,
            c.excluded_archived,
            c.hidden_read,
            c.archived_read,
            c.matched,
            c.offset,
            c.limit,
            c.shown
        ));
    }
    push_gaps(&mut out, envelope);
    let mut groups: Vec<(GroupKey, &Grouping, Vec<&Session>)> = Vec::new();
    for session in &envelope.data.sessions {
        let key = GroupKey::of(&session.group);
        match groups.iter_mut().find(|(k, ..)| *k == key) {
            Some((.., rows)) => rows.push(session),
            None => groups.push((key, &session.group, vec![session])),
        }
    }
    let paths = group_paths(report, groups.iter().map(|(_, group, _)| *group));
    for ((_, _, rows), path) in groups.into_iter().zip(paths) {
        out.push_str(&format!("{path}\n"));
        for session in rows {
            out.push_str(&format!("  {}", row(session)));
            if long {
                out.push_str(&format!(
                    " · provider {} · {} · {}",
                    fact(&session.provider),
                    configuration(session),
                    recap(&session.recap)
                ));
            }
            out.push('\n');
        }
    }
    if envelope.data.sessions.is_empty() {
        out.push_str("no sessions on this page\n");
    }
    out
}

pub fn render_show(report: &Report<SessionView>) -> String {
    let envelope = &report.envelope;
    let view = &envelope.data;
    let s = &view.session;
    let mut out = header("show", envelope);
    push_gaps(&mut out, envelope);
    let path = group_paths(report, [&s.group]).remove(0);
    out.push_str(&format!("{path}\n"));
    out.push_str(&format!("  {}\n", row(s)));
    out.push_str(&format!("  provider: {}\n", fact(&s.provider)));
    out.push_str(&format!(
        "  hidden: {} · archived: {}\n",
        yes_no(&s.hidden),
        yes_no(&s.archived)
    ));
    out.push_str(&format!("  {}\n", configuration(s)));
    out.push_str(&format!("  {}\n", recap(&s.recap)));
    out.push_str(&format!(
        "  reported error: {}\n",
        match &view.reported_error {
            Fact::Known(Some(error)) => bounded(error),
            Fact::Known(None) => "none".to_owned(),
            Fact::Unknown(why) => unknown(why),
        }
    ));
    match &view.final_output {
        Fact::Known(FinalOutput::Reported(output)) => {
            out.push_str("final output:\n");
            out.push_str(&clean_block(&output.text));
            if output.truncated {
                out.push('…');
            }
            out.push('\n');
            if output.truncated {
                out.push_str(&format!(
                    "final output cut at {FINAL_OUTPUT_MAX_BYTES} bytes\n"
                ));
            }
        }
        Fact::Known(FinalOutput::NoFinalOutputYet) => {
            out.push_str("final output: no final output yet\n");
        }
        Fact::Unknown(why) => out.push_str(&format!("final output: {}\n", unknown(why))),
    }
    out
}

fn header<T>(command: &str, envelope: &Envelope<T>) -> String {
    let state = match envelope.coverage.state {
        Completeness::Complete => "complete".to_owned(),
        Completeness::Partial => format!("partial, {} gaps", envelope.gaps.len()),
    };
    format!(
        "openwiz {command} · {} · snapshot {} · {state}\n",
        source_text(&envelope.source, "reads"),
        utc(envelope.freshness.snapshot_at)
    )
}

pub(crate) fn source_text(source: &SourceInfo, what: &str) -> String {
    let tested = if source.tested_version.is_empty() {
        format!("not live-tested for {what}")
    } else if source.version_tested {
        "tested".to_owned()
    } else {
        format!("untested; live-tested: {}", clean(&source.tested_version))
    };
    format!(
        "{} {} ({tested})",
        clean(&source.name),
        fact(&source.version)
    )
}

fn push_gaps<T>(out: &mut String, envelope: &Envelope<T>) {
    for gap in &envelope.gaps {
        let kind = serde_json::to_value(gap.kind)
            .ok()
            .and_then(|v| v.as_str().map(str::to_owned))
            .unwrap_or_default();
        out.push_str(&format!("gap: {kind}"));
        if let Some(subject) = &gap.subject {
            out.push_str(&format!(" · {}", clean(subject)));
        }
        out.push_str(&format!(" · {}\n", clean(&gap.detail)));
    }
}

fn row(s: &Session) -> String {
    let parent = match &s.parent {
        Fact::Known(None) => "none".to_owned(),
        Fact::Known(Some(id)) => clean(&id.0),
        Fact::Unknown(why) => unknown(why),
    };
    let location = match &s.location {
        Fact::Known(Location::Cloud) => "cloud".to_owned(),
        Fact::Known(Location::Local { machine }) => format!("local on {}", fact(machine)),
        Fact::Unknown(why) => unknown(why),
    };
    let age = match &s.age_ms {
        Fact::Known(ms) => age(*ms),
        Fact::Unknown(why) => unknown(why),
    };
    let mut line = format!(
        "{} · status {} · age {age} · location {location} · parent {parent}",
        clean(&s.id.0),
        fact(&s.status)
    );
    for (flag, value) in [("hidden", &s.hidden), ("archived", &s.archived)] {
        match value {
            Fact::Known(true) => line.push_str(&format!(" · {flag}")),
            Fact::Known(false) => {}
            Fact::Unknown(why) => line.push_str(&format!(" · {flag} {}", unknown(why))),
        }
    }
    line.push_str(&format!(" · title {}", fact(&s.title)));
    if let Grouping::Ungrouped { reason } = &s.group {
        line.push_str(&format!(" · ungrouped: {}", clean(reason)));
    }
    line
}

fn configuration(s: &Session) -> String {
    format!(
        "reported configuration: model {}, effort {}",
        fact(&s.reported_configuration.model),
        fact(&s.reported_configuration.effort)
    )
}

fn recap(recap: &Fact<Recap>) -> String {
    match recap {
        Fact::Known(Recap::PurposeAsReported(text)) => {
            format!("purpose, as reported: {}", bounded(text))
        }
        Fact::Known(Recap::NoRecapYet) => "no recap yet".to_owned(),
        Fact::Unknown(why) => format!("recap {}", unknown(why)),
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum GroupKey {
    Project(String),
    Ungrouped,
}

impl GroupKey {
    fn of(group: &Grouping) -> Self {
        match group {
            Grouping::Project { id, .. } => Self::Project(id.0.clone()),
            Grouping::Ungrouped { .. } => Self::Ungrouped,
        }
    }
}

const UNGROUPED: &str = "_ungrouped";

fn group_paths<'g, T>(
    report: &Report<T>,
    groups: impl IntoIterator<Item = &'g Grouping>,
) -> Vec<String> {
    let groups: Vec<&Grouping> = groups.into_iter().collect();
    let base = |group: &Grouping| match group {
        Grouping::Project { name, .. } => fact(name),
        Grouping::Ungrouped { .. } => UNGROUPED.to_owned(),
    };
    let mut labels: Vec<String> = groups
        .iter()
        .map(|group| match group {
            Grouping::Project { id, name } => {
                let name = fact(name);
                if report.shared_names.contains(id) || name == UNGROUPED {
                    format!("{name}~{}", last_six(&id.0))
                } else {
                    name
                }
            }
            Grouping::Ungrouped { .. } => UNGROUPED.to_owned(),
        })
        .collect();
    for widen in [
        |name: &str, id: &str| format!("{name}~{}", last_six(id)),
        |name: &str, id: &str| format!("{name}~{}", clean(id)),
    ] {
        let clashing: Vec<bool> = labels
            .iter()
            .map(|label| labels.iter().filter(|other| *other == label).count() > 1)
            .collect();
        for (i, group) in groups.iter().enumerate() {
            if let (true, Grouping::Project { id, .. }) = (clashing[i], group) {
                labels[i] = widen(&base(group), &id.0);
            }
        }
    }
    let mut used: HashSet<String> = HashSet::new();
    for (i, group) in groups.iter().enumerate() {
        if matches!(group, Grouping::Ungrouped { .. }) {
            used.insert(labels[i].clone());
        }
    }
    for (i, group) in groups.iter().enumerate() {
        if matches!(group, Grouping::Ungrouped { .. }) || used.insert(labels[i].clone()) {
            continue;
        }
        let free = (2..)
            .map(|n| format!("{}~{n}", labels[i]))
            .find(|label| !used.contains(label) && !labels.contains(label))
            .expect("an unused number exists");
        used.insert(free.clone());
        labels[i] = free;
    }
    labels
        .into_iter()
        .map(|label| format!("/factories/{label}/"))
        .collect()
}

fn last_six(id: &str) -> String {
    let chars: Vec<char> = id.chars().collect();
    clean(
        &chars[chars.len().saturating_sub(6)..]
            .iter()
            .collect::<String>(),
    )
}

fn yes_no(value: &Fact<bool>) -> String {
    match value {
        Fact::Known(true) => "yes".to_owned(),
        Fact::Known(false) => "no".to_owned(),
        Fact::Unknown(why) => unknown(why),
    }
}

fn fact(value: &Fact<String>) -> String {
    match value {
        Fact::Known(text) => clean(text),
        Fact::Unknown(why) => unknown(why),
    }
}

fn unknown(why: &str) -> String {
    format!("unknown ({})", clean(why))
}

fn bounded(text: &BoundedText) -> String {
    let mut shown = clean(&text.text);
    if text.truncated {
        shown.push('…');
    }
    shown
}

fn unsafe_for_terminal(c: char) -> bool {
    c.is_control()
        || matches!(
            c,
            '\u{00AD}'
                | '\u{061C}'
                | '\u{180E}'
                | '\u{200B}'..='\u{200F}'
                | '\u{2028}'..='\u{202E}'
                | '\u{2060}'..='\u{206F}'
                | '\u{FEFF}'
                | '\u{FFF9}'..='\u{FFFB}'
        )
}

fn replacement(c: char) -> char {
    if c.len_utf8() >= '\u{FFFD}'.len_utf8() {
        '\u{FFFD}'
    } else {
        '?'
    }
}

pub fn clean(text: &str) -> String {
    text.chars()
        .map(|c| {
            if unsafe_for_terminal(c) {
                replacement(c)
            } else {
                c
            }
        })
        .collect()
}

fn clean_block(text: &str) -> String {
    text.chars()
        .map(|c| {
            if unsafe_for_terminal(c) && c != '\n' && c != '\t' {
                replacement(c)
            } else {
                c
            }
        })
        .collect()
}

fn age(ms: i64) -> String {
    let sign = if ms < 0 { "-" } else { "" };
    let s = ms.unsigned_abs() / 1_000;
    for (unit, size) in [("d", 86_400), ("h", 3_600), ("m", 60)] {
        if s >= size {
            return format!("{sign}{}{unit}", s / size);
        }
    }
    format!("{sign}{s}s")
}

fn utc(at: Timestamp) -> String {
    let secs = at.0.div_euclid(1_000);
    let (days, rem) = (secs.div_euclid(86_400), secs.rem_euclid(86_400));
    let (year, month, day) = hinnant_civil_from_days(days);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        rem / 3_600,
        rem % 3_600 / 60,
        rem % 60
    )
}

fn hinnant_civil_from_days(days: i64) -> (i64, i64, i64) {
    let z = days + 719_468;
    let (era, doe) = (z.div_euclid(146_097), z.rem_euclid(146_097));
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    (year, month, day)
}

#[cfg(test)]
mod tests {
    #[test]
    fn help_qualifies_the_json_error_and_stderr_promises() {
        let help = super::help();
        assert!(
            help.contains(
                "With --json, a handled failure with no outcome report of its own prints\n\
                 openwiz.cli-error.v1 on stdout; a failed write or flush is the exception and\n\
                 prints no JSON error. Diagnostics may appear on stderr either way.\n"
            ),
            "{help}"
        );
        assert!(!help.contains("printed nothing else"), "{help}");
        assert!(!help.contains("stderr has one line"), "{help}");
    }
}
