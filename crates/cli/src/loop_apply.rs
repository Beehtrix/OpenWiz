use std::fs;
use std::io::{ErrorKind, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use openwiz_adapter_cloudroom::loop_files::{
    self, Action, Difference, PlanItem, Refusal, RoomCommand, Written,
};
use openwiz_adapter_cloudroom::source::CloudRoomSource;
use openwiz_core::loops::{actions, binding, cron};
use serde_json::{Value, json};

use super::{Args, Runner, escape_untrusted as esc, loop_plan};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Outcome {
    Created,
    Updated,
    Unchanged,
    Different,
    Refused,
    Failed,
    Unknown,
}

impl Outcome {
    fn word(self) -> &'static str {
        match self {
            Self::Created => "created",
            Self::Updated => "updated",
            Self::Unchanged => "unchanged",
            Self::Different => "different",
            Self::Refused => "refused",
            Self::Failed => "failed",
            Self::Unknown => "unknown",
        }
    }

    fn exit_code(self) -> i32 {
        match self {
            Self::Created | Self::Updated | Self::Unchanged => 0,
            Self::Different | Self::Refused | Self::Failed => 5,
            Self::Unknown => 6,
        }
    }
}

struct Report {
    file: String,
    action: String,
    loop_id: Option<String>,
    commands: Vec<RoomCommand>,
    outcome: Outcome,
    read_back: Option<Vec<Difference>>,
    refusals: Vec<Refusal>,
    webhook_address: Option<String>,
    notes: Vec<String>,
    unclear: Option<String>,
    previewed: bool,
}

pub fn run(args: &Args, stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let fail =
        |stdout: &mut dyn Write, stderr: &mut dyn Write, code: i32, kind: &str, message: String| {
            let _ = writeln!(stderr, "openwiz: loop apply: {}", esc(&message));
            if args.json {
                let doc = json!({
                    "schema": "openwiz.cli-error.v1", "command": "loop.apply", "exit_code": code,
                    "error": {"kind": kind, "message": message},
                });
                let _ = writeln!(stdout, "{doc}");
            }
            code
        };
    let id = args.operands[0].as_str();
    let project = args.project.as_deref().unwrap_or_default();
    if let Some((other, _)) = args.adopt.iter().find(|(bound, _)| bound != id) {
        return fail(
            stdout,
            stderr,
            2,
            "usage",
            format!("--adopt names the id {other}, not {id}; nothing was read"),
        );
    }
    let shown = args.file.clone().unwrap_or_else(|| format!("./{id}.md"));
    if Path::new(&shown).is_dir() {
        return fail(
            stdout,
            stderr,
            1,
            "read_failed",
            format!("{shown} is a folder, not one loop file; nothing was applied"),
        );
    }
    let files = match loop_files::read_paths(std::slice::from_ref(&shown)) {
        Ok(files) => files,
        Err(why) => {
            return fail(
                stdout,
                stderr,
                1,
                "read_failed",
                format!("{why}; nothing was applied"),
            );
        }
    };
    let read = &files[0].1;
    let mut report = Report {
        file: shown.clone(),
        action: "refused".into(),
        loop_id: None,
        commands: Vec::new(),
        outcome: Outcome::Refused,
        read_back: None,
        refusals: Vec::new(),
        webhook_address: None,
        notes: Vec::new(),
        unclear: None,
        previewed: false,
    };
    if let Some(file_id) = read.id.as_deref().filter(|f| *f != id) {
        report.refusals.push(Refusal {
            code: "apply-id-mismatch",
            field: "id".into(),
            message: format!("the file's id is {file_id}, not {id}"),
        });
        return finish(args, project, id, &report, stdout, stderr);
    }
    let source = CloudRoomSource::from_path();
    let deadline = || Instant::now() + openwiz_core::limits::READ_TIMEOUT;
    let live = match source.loop_files_list(deadline()) {
        Ok(live) => live,
        Err(e) => {
            return fail(
                stdout,
                stderr,
                1,
                "read_failed",
                format!("room-cli loop list {e}; nothing was applied"),
            );
        }
    };
    let now = || {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |d| i64::try_from(d.as_secs()).unwrap_or(i64::MAX))
    };
    let item: PlanItem = loop_files::plan(&files, &live, project, &args.adopt, now())
        .items
        .remove(0);
    report.action = item.action_word();
    report.loop_id.clone_from(&item.loop_id);
    report.commands.clone_from(&item.commands);
    report.notes.clone_from(&item.notes);
    match item.action {
        Action::Refused => {
            report.refusals = item.refusals;
            return finish(args, project, id, &report, stdout, stderr);
        }
        Action::None => {
            report.outcome = Outcome::Unchanged;
            return finish(args, project, id, &report, stdout, stderr);
        }
        Action::Create | Action::Update => {}
    }
    if let Some(target) = live
        .iter()
        .find(|l| Some(&l.loop_id) == item.loop_id.as_ref())
        .filter(|l| !l.unmapped.is_empty())
    {
        report.refusals.push(Refusal {
            code: "apply-unmapped",
            field: "file".into(),
            message: format!(
                "Cloudroom loop {} carries settings the adapter does not map ({}), and nothing shows that a write keeps them; nothing was written",
                target.loop_id,
                target.unmapped.join(", ")
            ),
        });
        return finish(args, project, id, &report, stdout, stderr);
    }
    if !args.json && stdout.write_all(preview(&report).as_bytes()).is_err() {
        let _ = writeln!(
            stderr,
            "openwiz: loop apply: the output could not be written; nothing was applied"
        );
        return 1;
    }
    report.previewed = true;
    let dir = match private_folder() {
        Ok(dir) => dir,
        Err(e) => {
            return fail(
                stdout,
                stderr,
                1,
                "write_failed",
                format!("apply's temporary folder could not be made ({e}); nothing was applied"),
            );
        }
    };
    let clock = || {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
    };
    let seconds = |d: std::time::Duration| i64::try_from(d.as_secs()).unwrap_or(i64::MAX);
    let before = seconds(clock());
    let mut accepted = true;
    for command in &item.commands {
        let written = source.loop_files_write(command, &dir, deadline());
        match written {
            Ok(Written::Accepted(out)) => {
                if item.action == Action::Create {
                    report.webhook_address = loop_files::webhook_address(&out).map(str::to_owned);
                }
            }
            Ok(Written::Refused(message)) => {
                report.outcome = Outcome::Failed;
                report.refusals.push(Refusal {
                    code: "room-cli",
                    field: "file".into(),
                    message,
                });
                accepted = false;
                break;
            }
            Ok(Written::Unclear(why)) => {
                report.outcome = Outcome::Unknown;
                report.unclear = Some(why);
                accepted = false;
                break;
            }
            Err(e) => {
                let _ = std::fs::remove_dir_all(&dir);
                return fail(
                    stdout,
                    stderr,
                    1,
                    "write_failed",
                    format!("a file for room-cli could not be written ({e}); nothing was run"),
                );
            }
        }
    }
    let after = clock();
    let after = seconds(after).saturating_add(i64::from(after.subsec_nanos() > 0));
    let _ = std::fs::remove_dir_all(&dir);
    if accepted {
        let written = (before, after);
        read_back(
            &mut report,
            item.action,
            &source,
            &files,
            project,
            now(),
            written,
        );
    }
    finish(args, project, id, &report, stdout, stderr)
}

fn read_back(
    report: &mut Report,
    action: Action,
    source: &CloudRoomSource,
    files: &[(String, loop_files::FileRead)],
    project: &str,
    now: i64,
    written: (i64, i64),
) {
    let deadline = Instant::now() + openwiz_core::limits::READ_TIMEOUT;
    let live = match source.loop_files_list(deadline) {
        Ok(live) => live,
        Err(e) => {
            report.outcome = Outcome::Unknown;
            report.unclear = Some(format!(
                "room-cli loop list {e} after Cloudroom accepted the write"
            ));
            return;
        }
    };
    let (shown, read) = &files[0];
    let item = loop_files::read_back(shown, read, &live, project, now, written);
    match item.action {
        Action::None | Action::Update => {
            report.loop_id = item.loop_id;
            report.outcome = match (item.differences.is_empty(), action) {
                (false, _) => Outcome::Different,
                (true, Action::Create) => Outcome::Created,
                (true, _) => Outcome::Updated,
            };
            report.read_back = Some(item.differences);
        }
        Action::Create | Action::Refused => {
            report.outcome = Outcome::Unknown;
            report.refusals.extend(item.refusals);
            report.read_back = Some(Vec::new());
            report.unclear = Some(
                "Cloudroom accepted the write, and the read-back shows no one loop of this project with this file's marker to compare"
                    .into(),
            );
        }
    }
}

fn private_folder() -> std::io::Result<PathBuf> {
    use std::os::unix::fs::DirBuilderExt as _;
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_nanos());
    let mut n = 0u32;
    loop {
        let dir = std::env::temp_dir().join(format!(
            "openwiz-loop-apply-{}-{stamp}-{n}",
            std::process::id()
        ));
        match std::fs::DirBuilder::new().mode(0o700).create(&dir) {
            Ok(()) => return Ok(dir),
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists && n < 100 => n += 1,
            Err(e) => return Err(e),
        }
    }
}

fn finish(
    args: &Args,
    project: &str,
    id: &str,
    report: &Report,
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> i32 {
    let code = report.outcome.exit_code();
    let written = if args.json {
        writeln!(stdout, "{}", document(report, project, id, code))
    } else {
        let mut text = if report.previewed {
            String::new()
        } else {
            preview(report)
        };
        text.push_str(&summary(report));
        stdout.write_all(text.as_bytes())
    };
    if written.is_err() {
        let _ = writeln!(
            stderr,
            "openwiz: loop apply: the output could not be written"
        );
        return 1;
    }
    code
}

fn document(report: &Report, project: &str, id: &str, code: i32) -> Value {
    let file = &report.file;
    let mut doc = json!({
        "schema": "openwiz.loop-apply.v1", "command": "apply", "exit_code": code,
        "project": project, "id": id, "file": file, "action": report.action,
        "loop": report.loop_id,
        "commands": report.commands.iter().map(RoomCommand::to_json).collect::<Vec<_>>(),
        "outcome": report.outcome.word(),
        "read_back": report.read_back.as_ref().map(|differences| json!({
            "differences": differences.iter().map(|d| json!({"field": d.field, "file": d.file, "live": d.live})).collect::<Vec<_>>(),
        })),
        "refusals": report.refusals.iter().map(|r| json!({"file": file, "code": r.code, "field": r.field, "message": r.message})).collect::<Vec<_>>(),
    });
    if let Some(address) = &report.webhook_address {
        doc["webhook_address"] = json!(address);
    }
    doc
}

fn preview(report: &Report) -> String {
    let file = esc(&report.file);
    let mut out = match &report.loop_id {
        Some(l) => format!("{file}: {} {}\n", report.action, esc(l)),
        None => format!("{file}: {}\n", report.action),
    };
    for command in &report.commands {
        let argv: Vec<String> = command
            .argv()
            .iter()
            .map(|a| loop_plan::quoted(a))
            .collect();
        out.push_str(&format!("  room-cli {}\n", argv.join(" ")));
        for (name, text) in &command.files {
            out.push_str(&format!("  {name}:\n{}", loop_plan::block(text)));
            if !text.ends_with('\n') {
                out.push('\n');
            }
        }
    }
    for note in &report.notes {
        out.push_str(&format!("{file}: note: {}\n", esc(note)));
    }
    out
}

fn summary(report: &Report) -> String {
    let file = esc(&report.file);
    let mut out = match &report.loop_id {
        Some(l) => format!("{file}: {} {}\n", report.outcome.word(), esc(l)),
        None => format!("{file}: {}\n", report.outcome.word()),
    };
    if let Some(why) = &report.unclear {
        out.push_str(&format!(
            "{file}: unknown: {}; it was not retried, so read the loop with openwiz loop plan before applying again\n",
            esc(why)
        ));
    }
    for r in &report.refusals {
        out.push_str(&format!("{file}: {}: {}\n", esc(&r.field), esc(&r.message)));
    }
    for d in report.read_back.iter().flatten() {
        out.push_str(&format!(
            "{file}: {}: {} -> {}\n",
            d.field,
            esc(&d.live.to_string()),
            esc(&d.file.to_string())
        ));
    }
    if let Some(address) = &report.webhook_address {
        out.push_str(&format!(
            "{file}: webhook address, shown this once: {}\n",
            esc(address)
        ));
    }
    out
}

pub fn run_github_actions(args: &Args, stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let fail =
        |stdout: &mut dyn Write, stderr: &mut dyn Write, code: i32, kind: &str, message: String| {
            let _ = writeln!(stderr, "openwiz: loop apply: {}", esc(&message));
            if args.json {
                let doc = json!({
                    "schema": "openwiz.cli-error.v1", "command": "loop.apply", "exit_code": code,
                    "error": {"kind": kind, "message": message},
                });
                let _ = writeln!(stdout, "{doc}");
            }
            code
        };
    let id = args.operands[0].as_str();
    let repo_dir_raw = args.repo_dir.as_deref().unwrap_or_default();
    let canonical_repo = match loop_plan::canonical_repo_dir(repo_dir_raw) {
        Ok(dir) => dir,
        Err(why) => {
            return fail(
                stdout,
                stderr,
                1,
                "read_failed",
                format!("{why}; nothing was applied"),
            );
        }
    };
    let harnesses = match loop_plan::load_harnesses(&canonical_repo, args.harnesses.as_deref()) {
        Ok(h) => h,
        Err(why) => {
            return fail(
                stdout,
                stderr,
                1,
                "read_failed",
                format!("{why}; nothing was applied"),
            );
        }
    };
    let shown = args.file.clone().unwrap_or_else(|| format!("{id}.md"));
    let entry =
        match loop_plan::read_one_repo_loop(&canonical_repo, Path::new(repo_dir_raw), &shown) {
            Ok(entry) => entry,
            Err(why) => {
                return fail(
                    stdout,
                    stderr,
                    1,
                    "read_failed",
                    format!("{why}; nothing was applied"),
                );
            }
        };
    let notes: Vec<&str> = actions::RUNNER_NOTES.to_vec();
    let finish_ga = |outcome: Outcome,
                     action: &str,
                     path: Option<&str>,
                     workflow: Option<&str>,
                     differences: &[String],
                     read_back: Option<bool>,
                     refusals: Vec<Value>,
                     stdout: &mut dyn Write,
                     stderr: &mut dyn Write|
     -> i32 {
        let code = outcome.exit_code();
        let written = if args.json {
            let doc = json!({
                "schema": "openwiz.loop-github-actions-apply.v1",
                "command": "apply",
                "runner": "github-actions",
                "exit_code": code,
                "repo_dir": repo_dir_raw,
                "id": id,
                "file": entry.shown,
                "action": action,
                "path": path,
                "outcome": outcome.word(),
                "workflow": workflow,
                "differences": differences,
                "read_back": read_back.map(|unchanged| json!({"unchanged": unchanged})),
                "refusals": refusals,
                "notes": notes,
            });
            writeln!(stdout, "{doc}")
        } else {
            let mut out = String::new();
            let file = esc(&entry.shown);
            if let Some(p) = path {
                out.push_str(&format!("{file}: {} {}\n", outcome.word(), esc(p)));
            } else {
                out.push_str(&format!("{file}: {}\n", outcome.word()));
            }
            for r in &refusals {
                let field = esc(r["field"].as_str().unwrap_or_default());
                let msg = esc(r["message"].as_str().unwrap_or_default());
                out.push_str(&format!("{file}: {field}: {msg}\n"));
            }
            for d in differences {
                out.push_str(&format!("{file}: difference: {}\n", esc(d)));
            }
            for n in &notes {
                out.push_str(&format!("note: {}\n", esc(n)));
            }
            stdout.write_all(out.as_bytes())
        };
        if written.is_err() {
            let _ = writeln!(
                stderr,
                "openwiz: loop apply: the output could not be written"
            );
            return 1;
        }
        code
    };

    if let Some(file_id) = entry.read.id.as_deref().filter(|f| *f != id) {
        let refusal = json!({
            "file": entry.shown,
            "code": "apply-id-mismatch",
            "field": "id",
            "message": format!("the file's id is {file_id}, not {id}"),
        });
        return finish_ga(
            Outcome::Refused,
            "refused",
            None,
            None,
            &[],
            None,
            vec![refusal],
            stdout,
            stderr,
        );
    }
    let Some(loop_input) = entry
        .read
        .file
        .as_ref()
        .and_then(loop_plan::to_actions_loop)
    else {
        let refusals: Vec<Value> = entry
            .read
            .refusals
            .iter()
            .map(|r| {
                json!({
                    "file": entry.shown,
                    "code": r.code,
                    "field": r.field,
                    "message": r.message,
                })
            })
            .collect();
        return finish_ga(
            Outcome::Refused,
            "refused",
            None,
            None,
            &[],
            None,
            refusals,
            stdout,
            stderr,
        );
    };

    let workflows = loop_plan::read_workflows(&canonical_repo).ok();
    let plan_req = actions::PlanRequest {
        file: &entry.repo_rel,
        loop_file: &loop_input,
        starter: args.starter.as_deref(),
        harnesses: &harnesses,
        accept_utc: args.utc,
        workflows: workflows.as_ref(),
    };
    let planned = match actions::plan(&plan_req) {
        Ok(outcome) => outcome,
        Err(refusal) => {
            return finish_ga(
                Outcome::Refused,
                "refused",
                None,
                None,
                &[],
                None,
                vec![loop_plan::actions_refusal_json(&entry.shown, &refusal)],
                stdout,
                stderr,
            );
        }
    };
    let action_word = planned.action.word();
    if planned.action == actions::Action::Unchanged {
        return finish_ga(
            Outcome::Unchanged,
            &action_word,
            Some(&planned.path),
            Some(&planned.workflow),
            &planned.differences,
            None,
            Vec::new(),
            stdout,
            stderr,
        );
    }

    let own = actions::own_workflow_filename(&loop_input.id);
    if let Err(why) = write_workflow_atomic(&canonical_repo, &own, planned.workflow.as_bytes()) {
        let refusal = json!({
            "file": entry.shown,
            "code": "actions-write",
            "field": "workflow",
            "message": format!("could not write {}: {why}", planned.path),
        });
        return finish_ga(
            Outcome::Failed,
            &action_word,
            Some(&planned.path),
            Some(&planned.workflow),
            &planned.differences,
            None,
            vec![refusal],
            stdout,
            stderr,
        );
    }

    let after = match loop_plan::read_workflows(&canonical_repo) {
        Ok(wf) => wf,
        Err(why) => {
            let refusal = json!({
                "file": entry.shown,
                "code": "actions-read",
                "field": "workflows",
                "message": format!("read-back failed after write: {why}"),
            });
            return finish_ga(
                Outcome::Unknown,
                &action_word,
                Some(&planned.path),
                Some(&planned.workflow),
                &planned.differences,
                None,
                vec![refusal],
                stdout,
                stderr,
            );
        }
    };
    let check_back = actions::plan(&actions::PlanRequest {
        file: &entry.repo_rel,
        loop_file: &loop_input,
        starter: args.starter.as_deref(),
        harnesses: &harnesses,
        accept_utc: args.utc,
        workflows: Some(&after),
    });
    match check_back {
        Ok(rb) if rb.action == actions::Action::Unchanged => {
            let outcome = match planned.action {
                actions::Action::Create => Outcome::Created,
                actions::Action::Update => Outcome::Updated,
                actions::Action::Unchanged => Outcome::Unchanged,
            };
            finish_ga(
                outcome,
                &action_word,
                Some(&planned.path),
                Some(&planned.workflow),
                &planned.differences,
                Some(true),
                Vec::new(),
                stdout,
                stderr,
            )
        }
        Ok(_) => finish_ga(
            Outcome::Different,
            &action_word,
            Some(&planned.path),
            Some(&planned.workflow),
            &planned.differences,
            Some(false),
            Vec::new(),
            stdout,
            stderr,
        ),
        Err(refusal) => finish_ga(
            Outcome::Unknown,
            &action_word,
            Some(&planned.path),
            Some(&planned.workflow),
            &planned.differences,
            Some(false),
            vec![loop_plan::actions_refusal_json(&entry.shown, &refusal)],
            stdout,
            stderr,
        ),
    }
}

fn no_follow_flag() -> i32 {
    if cfg!(target_vendor = "apple") {
        0x0100
    } else if cfg!(any(target_arch = "arm", target_arch = "aarch64")) {
        0o100000
    } else {
        0o400000
    }
}

fn ensure_real_dir(path: &Path) -> std::io::Result<()> {
    match fs::symlink_metadata(path) {
        Ok(meta) if !meta.file_type().is_symlink() && meta.is_dir() => Ok(()),
        Ok(_) => Err(std::io::Error::other("path is not a real directory")),
        Err(e) if e.kind() == ErrorKind::NotFound => fs::create_dir(path),
        Err(e) => Err(e),
    }
}

fn write_workflow_atomic(
    canonical_repo: &Path,
    filename: &str,
    bytes: &[u8],
) -> std::io::Result<()> {
    let github_dir = canonical_repo.join(".github");
    ensure_real_dir(&github_dir)?;
    let wf_dir = github_dir.join("workflows");
    ensure_real_dir(&wf_dir)?;
    let target = wf_dir.join(filename);
    match fs::symlink_metadata(&target) {
        Ok(meta) if meta.file_type().is_symlink() || !meta.is_file() => {
            return Err(std::io::Error::other(
                "target workflow path is not a regular file",
            ));
        }
        Ok(_) => {}
        Err(e) if e.kind() == ErrorKind::NotFound => {}
        Err(e) => return Err(e),
    }
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_nanos());
    let mut attempt = 0u32;
    let (tmp_path, mut file) = loop {
        let candidate = wf_dir.join(format!(
            ".{filename}.tmp.{}.{stamp}.{attempt}",
            std::process::id()
        ));
        match fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .custom_flags(no_follow_flag())
            .open(&candidate)
        {
            Ok(f) => break (candidate, f),
            Err(e) if e.kind() == ErrorKind::AlreadyExists && attempt < 100 => attempt += 1,
            Err(e) => return Err(e),
        }
    };
    let write_res = file.write_all(bytes).and_then(|()| file.sync_all());
    drop(file);
    if let Err(e) = write_res {
        let _ = fs::remove_file(&tmp_path);
        return Err(e);
    }
    if let Err(e) = fs::rename(&tmp_path, &target) {
        let _ = fs::remove_file(&tmp_path);
        return Err(e);
    }
    Ok(())
}

fn write_unit(dir: &Path, name: &str, bytes: &str) -> std::io::Result<()> {
    fs::create_dir_all(dir)?;
    let target = dir.join(name);
    if fs::symlink_metadata(&target).is_ok_and(|m| !m.is_file()) {
        return Err(ErrorKind::AlreadyExists.into());
    }
    let tmp = dir.join(format!(".{name}.{}.tmp", std::process::id()));
    let mut file = fs::File::options()
        .write(true)
        .create_new(true)
        .mode(0o644)
        .open(&tmp)?;
    let done = file
        .write_all(bytes.as_bytes())
        .and_then(|()| file.sync_all())
        .and_then(|()| fs::rename(&tmp, &target));
    if done.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    done
}

#[derive(Clone, Copy)]
pub(super) enum SchedulerCall<'a> {
    CrontabList,
    CrontabInstall(&'a str),
    SystemdReload,
    SystemdEnable(&'a str),
}

pub(super) struct Ran {
    pub ok: bool,
    pub code: Option<i32>,
    pub stdout: String,
    pub stderr: String,
}

const SCHEDULER_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(30);

fn scheduler_argv(call: SchedulerCall<'_>) -> Option<(&'static str, Vec<String>)> {
    let fixed = |words: &[&str]| words.iter().map(|w| (*w).to_owned()).collect::<Vec<_>>();
    match call {
        SchedulerCall::CrontabList => Some(("crontab", fixed(&["-l"]))),
        SchedulerCall::CrontabInstall(_) => Some(("crontab", fixed(&["-"]))),
        SchedulerCall::SystemdReload => Some(("systemctl", fixed(&["--user", "daemon-reload"]))),
        SchedulerCall::SystemdEnable(id) if openwiz_core::loops::marker::is_id(id) => {
            let mut argv = fixed(&["--user", "enable", "--now"]);
            argv.push(cron::timer_name(id));
            Some(("systemctl", argv))
        }
        SchedulerCall::SystemdEnable(_) => None,
    }
}

pub(super) fn run_scheduler_call(call: SchedulerCall<'_>) -> Result<Ran, String> {
    use std::io::Read;
    let (program, argv) = scheduler_argv(call).ok_or("scheduler call refused")?;
    let input = match call {
        SchedulerCall::CrontabInstall(text) => Some(text),
        _ => None,
    };
    let shown = format!("{program} {}", argv.join(" "));
    let stdin = if input.is_some() {
        std::process::Stdio::piped()
    } else {
        std::process::Stdio::null()
    };
    let mut child = std::process::Command::new(program)
        .args(&argv)
        .stdin(stdin)
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|e| format!("{shown}: {e}"))?;
    if let (Some(text), Some(mut stdin)) = (input, child.stdin.take()) {
        stdin
            .write_all(text.as_bytes())
            .map_err(|e| format!("{shown}: {e}"))?;
    }
    let pipe = |r: Option<Box<dyn Read + Send>>| {
        std::thread::spawn(move || {
            let mut buf = Vec::new();
            if let Some(mut r) = r {
                let _ = r.read_to_end(&mut buf);
            }
            buf
        })
    };
    let out = pipe(
        child
            .stdout
            .take()
            .map(|s| Box::new(s) as Box<dyn Read + Send>),
    );
    let err = pipe(
        child
            .stderr
            .take()
            .map(|s| Box::new(s) as Box<dyn Read + Send>),
    );
    let started = Instant::now();
    let status = loop {
        match child.try_wait().map_err(|e| format!("{shown}: {e}"))? {
            Some(status) => break status,
            None if started.elapsed() > SCHEDULER_TIMEOUT => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("{shown}: timed out"));
            }
            None => std::thread::sleep(std::time::Duration::from_millis(10)),
        }
    };
    let text =
        |h: std::thread::JoinHandle<Vec<u8>>| String::from_utf8(h.join().unwrap_or_default());
    Ok(Ran {
        ok: status.success(),
        code: status.code(),
        stdout: text(out).map_err(|_| format!("{shown}: output is not UTF-8"))?,
        stderr: text(err).unwrap_or_default(),
    })
}

fn apply_scheduler(
    runner: Runner,
    plan: &loop_plan::SchedulerPlan,
) -> Result<bool, actions::Refusal> {
    let unconfirmed = || {
        actions::Refusal::new(
            "cron-read",
            "scheduler",
            "scheduler read failed before changes could be confirmed",
        )
    };
    let changed = plan.action != cron::Action::Unchanged;
    if runner == Runner::Cron {
        let after = plan.crontab_after.as_deref().unwrap_or_default();
        if changed {
            let ran = run_scheduler_call(SchedulerCall::CrontabInstall(after))
                .map_err(|_| unconfirmed())?;
            if !ran.ok {
                return Err(unconfirmed());
            }
        }
        return Ok(loop_plan::read_crontab().map_err(|_| unconfirmed())? == after);
    }
    let dir = loop_plan::unit_dir().map_err(|_| unconfirmed())?;
    if changed {
        for (name, bytes) in &plan.writes {
            write_unit(&dir, name, bytes).map_err(|_| unconfirmed())?;
        }
    }
    for call in [
        SchedulerCall::SystemdReload,
        SchedulerCall::SystemdEnable(&plan.id),
    ] {
        let ran = run_scheduler_call(call).map_err(|_| unconfirmed())?;
        if !ran.ok {
            return Err(unconfirmed());
        }
    }
    let units = loop_plan::read_units(&dir).map_err(|_| unconfirmed())?;
    Ok(plan
        .writes
        .iter()
        .all(|(name, bytes)| units.get(name).cloned().flatten().as_deref() == Some(bytes)))
}

pub fn run_scheduler(
    runner: Runner,
    args: &Args,
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> i32 {
    let id = args.operands[0].as_str();
    let project_raw = args.project.as_deref().unwrap_or_default();
    let shown = args.file.clone().unwrap_or_default();
    let read = loop_plan::canonical_repo_dir(project_raw).and_then(|project| {
        let harnesses = loop_plan::load_harnesses(&project, None)?;
        let entry = loop_plan::read_one_repo_loop(&project, Path::new(project_raw), &shown)?;
        Ok((project, harnesses, entry))
    });
    let (project, harnesses, entry) = match read {
        Ok(read) => read,
        Err(why) => {
            let message = format!("{why}; nothing was applied");
            let _ = writeln!(stderr, "openwiz: loop apply: {}", esc(&message));
            if args.json {
                let doc = json!({
                    "schema": "openwiz.cli-error.v1", "command": "loop.apply", "exit_code": 1,
                    "error": {"kind": "read_failed", "message": message},
                });
                let _ = writeln!(stdout, "{doc}");
            }
            return 1;
        }
    };
    let mut action = "refused".to_owned();
    let mut writes = Value::Array(Vec::new());
    let mut read_back = Value::Null;
    let outcome = if entry.read.id.as_deref() != Some(id) {
        Err((
            Outcome::Refused,
            actions::Refusal::new("loop-id", "id", "the loop file holds another loop id"),
        ))
    } else {
        loop_plan::plan_scheduler(
            runner,
            &project,
            &entry,
            args.starter.as_deref(),
            &harnesses,
        )
        .map_err(|r| {
            let failed = r.code == "cron-read";
            (
                if failed {
                    Outcome::Failed
                } else {
                    Outcome::Refused
                },
                r,
            )
        })
        .and_then(|plan| {
            action = plan.action.word();
            writes = loop_plan::writes_json(&plan.writes);
            let unconfirmed = |_| {
                (
                    Outcome::Failed,
                    actions::Refusal::new(
                        "cron-binding",
                        "id",
                        "the loop binding could not be written",
                    ),
                )
            };
            let bytes = fs::read(project.join(&entry.repo_rel)).map_err(|_| unconfirmed(()))?;
            let starter = openwiz_core::loops::starter::Starter::parse(args.starter.as_deref())
                .map_err(|_| unconfirmed(()))?;
            let at = binding::locate(&project, id).map_err(|_| unconfirmed(()))?;
            let bound = binding::Binding::new(id, &entry.repo_rel, &bytes, starter)
                .map_err(|_| unconfirmed(()))?;
            binding::write(&at, &bound).map_err(|_| unconfirmed(()))?;
            let matched = apply_scheduler(runner, &plan).map_err(|r| (Outcome::Failed, r))?;
            read_back = json!({"unchanged": matched});
            if !matched {
                return Err((
                    Outcome::Failed,
                    actions::Refusal::new(
                        "cron-read",
                        "scheduler",
                        "scheduler read failed before changes could be confirmed",
                    ),
                ));
            }
            Ok(match plan.action {
                cron::Action::Create => Outcome::Created,
                cron::Action::Update => Outcome::Updated,
                cron::Action::Unchanged => Outcome::Unchanged,
            })
        })
    };
    let (outcome, refusals) = match outcome {
        Ok(outcome) => (outcome, Vec::new()),
        Err((outcome, r)) => {
            let mut refusals: Vec<Value> = entry
                .read
                .refusals
                .iter()
                .map(|x| json!({"file": shown, "code": x.code, "field": x.field, "message": x.message}))
                .collect();
            if refusals.is_empty() {
                refusals.push(loop_plan::refusal_json(&shown, &r));
            }
            (outcome, refusals)
        }
    };
    let code = outcome.exit_code();
    let written = if args.json {
        let doc = json!({
            "schema": "openwiz.loop-cron-apply.v1", "command": "apply", "runner": runner.name(),
            "exit_code": code, "project": project_raw, "id": id, "file": shown,
            "action": action, "outcome": outcome.word(), "writes": writes,
            "read_back": read_back, "refusals": refusals,
        });
        writeln!(stdout, "{doc}")
    } else {
        let mut text = format!("{}: {} {}\n", esc(&shown), runner.name(), outcome.word());
        for r in &refusals {
            text.push_str(&format!(
                "  refused: {} ({}): {}\n",
                esc(r["code"].as_str().unwrap_or("")),
                esc(r["field"].as_str().unwrap_or("")),
                esc(r["message"].as_str().unwrap_or(""))
            ));
        }
        stdout.write_all(text.as_bytes())
    };
    if written.is_err() {
        let _ = writeln!(
            stderr,
            "openwiz: loop apply: the output could not be written"
        );
        return 1;
    }
    code
}
