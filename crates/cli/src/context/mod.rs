pub mod apply;
pub mod estimate;
pub mod loads;
pub mod project;
pub mod recommend;
pub mod report;
pub mod text;
pub mod triggers;

use std::io::Write;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

use report::{AnswerKind, Estimate, Project, Report, SCHEMA, WINDOW_DAYS, Window};

pub const EXIT_REFUSED: i32 = 5;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Form {
    Show,
    Apply { id: String, yes: bool },
    Undo { id: String },
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Args {
    pub form: Form,
    pub json: bool,
}

impl Form {
    fn catalogue_name(&self) -> &'static str {
        match self {
            Form::Show => "context",
            Form::Apply { .. } => "context.apply",
            Form::Undo { .. } => "context.undo",
        }
    }
}

#[derive(Clone, Debug)]
pub struct Context {
    pub home: Option<PathBuf>,
    pub claude_config_dir: Option<PathBuf>,
    pub codex_home: Option<PathBuf>,
    pub cwd: PathBuf,
    pub root: PathBuf,
    pub now: u64,
}

impl Context {
    pub fn from_environment() -> std::io::Result<Self> {
        let var = |name: &str| {
            std::env::var_os(name)
                .filter(|v| !v.is_empty())
                .map(PathBuf::from)
        };
        let cwd = std::env::current_dir()?;
        let root = cwd
            .ancestors()
            .find(|dir| dir.join(".git").exists())
            .unwrap_or(&cwd)
            .to_path_buf();
        Ok(Context {
            home: var("HOME"),
            claude_config_dir: var("CLAUDE_CONFIG_DIR"),
            codex_home: var("CODEX_HOME"),
            cwd,
            root,
            now: SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_or(0, |d| d.as_secs()),
        })
    }

    pub fn folder(&self) -> String {
        self.root
            .file_name()
            .map(|name| crate::clean(&name.to_string_lossy()).replace('/', "-"))
            .filter(|name| !name.is_empty())
            .unwrap_or_else(|| "-".to_owned())
    }
}

pub fn parse(args: &[String]) -> Result<Args, String> {
    let (form, rest) = match args.first().map(String::as_str) {
        Some("apply") => ("apply", &args[1..]),
        Some("undo") => ("undo", &args[1..]),
        _ => ("show", args),
    };
    let (mut json, mut yes, mut id) = (false, false, None);
    for arg in rest {
        match arg.as_str() {
            "--json" if !json => json = true,
            "--yes" if !yes && form == "apply" => yes = true,
            "--json" | "--yes" => return Err(format!("{arg} is repeated or not taken here")),
            flag if flag.starts_with('-') => {
                return Err(format!("unknown option {}", crate::clean(flag)));
            }
            value if form != "show" && id.is_none() => id = Some(value.to_owned()),
            value => return Err(format!("unexpected argument {}", crate::clean(value))),
        }
    }
    let id = |prefix: &str| match id {
        Some(id) if is_id(&id, prefix) => Ok(id),
        Some(_) => Err(format!("{form} needs an id like {prefix}-0123456789abcdef")),
        None => Err(format!("{form} needs an id")),
    };
    let form = match form {
        "apply" => Form::Apply {
            id: id("ctx")?,
            yes,
        },
        "undo" => Form::Undo { id: id("undo")? },
        _ => Form::Show,
    };
    Ok(Args { form, json })
}

fn is_id(id: &str, prefix: &str) -> bool {
    id.strip_prefix(prefix)
        .and_then(|rest| rest.strip_prefix('-'))
        .is_some_and(|hex| {
            hex.len() == 16 && hex.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
        })
}

pub fn run(args: &[String], stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let parsed = match parse(args) {
        Ok(parsed) => parsed,
        Err(message) => return usage(args, &message, stdout, stderr),
    };
    let context = match Context::from_environment() {
        Ok(context) => context,
        Err(_) => {
            let _ = writeln!(
                stderr,
                "openwiz context: the current directory is unreadable"
            );
            return crate::EXIT_READ_FAILED;
        }
    };
    let (code, json, human) = match &parsed.form {
        Form::Show => {
            let report = show(&context);
            (0, to_json(&report), text::report(&report))
        }
        Form::Apply { id, yes } => {
            let (code, answer) = apply::apply(&context, id, *yes);
            (code, to_json(&answer), text::answer(&answer))
        }
        Form::Undo { id } => {
            let (code, answer) = apply::undo(&context, id);
            (code, to_json(&answer), text::answer(&answer))
        }
    };
    let out = if parsed.json { json } else { human };
    if stdout
        .write_all(out.as_bytes())
        .and_then(|()| stdout.flush())
        .is_err()
    {
        let _ = writeln!(stderr, "openwiz context: could not write output");
        return crate::EXIT_READ_FAILED;
    }
    code
}

pub fn show(context: &Context) -> Report {
    let mut agents = loads::agents(context);
    triggers::fill(context, &mut agents);
    let words = project::words(context);
    let recommendations = recommend::recommend(context, &agents, words.as_ref());
    Report {
        schema: SCHEMA,
        kind: "report",
        read_at: utc(context.now),
        project: Project {
            folder: context.folder(),
        },
        window: Window {
            days: WINDOW_DAYS,
            from: utc(window_start(context.now)),
            to: utc(context.now),
        },
        estimate: Estimate {
            method: estimate::METHOD,
            label: "estimate",
            margins: estimate::margins(),
        },
        agents,
        recommendations,
    }
}

pub fn window_start(now: u64) -> u64 {
    now.saturating_sub(u64::from(WINDOW_DAYS) * 86_400)
}

fn to_json<T: serde::Serialize>(value: &T) -> String {
    let mut text = serde_json::to_string_pretty(value).expect("the report serializes");
    text.push('\n');
    text
}

fn usage(args: &[String], message: &str, stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let _ = writeln!(
        stderr,
        "openwiz context: {message} (see openwiz help --agent)"
    );
    if args.iter().any(|a| a == "--json") {
        let command = match args.first().map(String::as_str) {
            Some("apply") => Form::Apply {
                id: String::new(),
                yes: false,
            },
            Some("undo") => Form::Undo { id: String::new() },
            _ => Form::Show,
        };
        let doc = serde_json::json!({
            "schema": "openwiz.cli-error.v1", "command": command.catalogue_name(),
            "exit_code": crate::EXIT_USAGE,
            "error": {"kind": "usage", "message": "Invalid command arguments or input; see openwiz help --agent."}
        });
        let _ = writeln!(stdout, "{doc}");
    }
    crate::EXIT_USAGE
}

pub fn utc(secs: u64) -> String {
    let days = i64::try_from(secs / 86_400).unwrap_or(0);
    let rem = secs % 86_400;
    let z = days + 719_468;
    let (era, doe) = (z.div_euclid(146_097), z.rem_euclid(146_097));
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        rem / 3_600,
        rem % 3_600 / 60,
        rem % 60
    )
}

impl AnswerKind {
    pub fn word(self) -> &'static str {
        match self {
            AnswerKind::Apply => "apply",
            AnswerKind::Undo => "undo",
        }
    }
}
