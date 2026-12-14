use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::fs;
use std::io::{ErrorKind, Write};
use std::path::{Component, Path, PathBuf};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use openwiz_adapter_cloudroom::loop_files::{
    self, LoopFile, Plan, PlanItem, PlanParam, RoomCommand,
};
use openwiz_adapter_cloudroom::source::CloudRoomSource;
use openwiz_core::loops::marker::split_marker;
use openwiz_core::loops::t3::{
    self, T3Action, T3Agent, T3ApplyingThread, T3Check, T3Context, T3ExistingTask, T3LoopInput,
    T3ParamValue, T3PlanOutcome, T3Schedule, T3Secrets, T3ThreadKind, T3Trigger,
};
use openwiz_core::loops::{actions, binding, cron};
use serde::Deserialize;
use serde::de::{self, Deserializer, MapAccess, Visitor};
use serde_json::{Value, json};

use super::{Args, Runner, escape_untrusted as esc, loop_apply};

pub fn run(args: &Args, stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let fail =
        |stdout: &mut dyn Write, stderr: &mut dyn Write, code: i32, kind: &str, message: String| {
            let _ = writeln!(stderr, "openwiz: loop plan: {}", esc(&message));
            if args.json {
                let doc = json!({
                    "schema": "openwiz.cli-error.v1", "command": "loop.plan", "exit_code": code,
                    "error": {"kind": kind, "message": message},
                });
                let _ = writeln!(stdout, "{doc}");
            }
            code
        };
    let files = match loop_files::read_paths(&args.operands) {
        Ok(files) => files,
        Err(why) => {
            return fail(
                stdout,
                stderr,
                1,
                "read_failed",
                format!("{why}; nothing was planned"),
            );
        }
    };
    if let Some((id, _)) = args
        .adopt
        .iter()
        .find(|(id, _)| !files.iter().any(|(_, f)| f.id.as_deref() == Some(id)))
    {
        return fail(
            stdout,
            stderr,
            2,
            "usage",
            format!("--adopt names the id {id}, which no file given has; nothing was read"),
        );
    }
    let deadline = Instant::now() + openwiz_core::limits::READ_TIMEOUT;
    let live = match CloudRoomSource::from_path().loop_files_list(deadline) {
        Ok(live) => live,
        Err(e) => {
            return fail(
                stdout,
                stderr,
                1,
                "read_failed",
                format!("room-cli loop list {e}; nothing was planned"),
            );
        }
    };
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| i64::try_from(d.as_secs()).unwrap_or(i64::MAX));
    let project = args.project.as_deref().unwrap_or_default();
    let plan = loop_files::plan(&files, &live, project, &args.adopt, now);
    let code = if plan.items.iter().any(|i| !i.refusals.is_empty()) {
        5
    } else {
        0
    };
    let written = if args.json {
        writeln!(stdout, "{}", report(&plan, project, code))
    } else {
        stdout.write_all(text(&plan).as_bytes())
    };
    if written.is_err() {
        let _ = writeln!(
            stderr,
            "openwiz: loop plan: the output could not be written"
        );
        return 1;
    }
    code
}

fn report(plan: &Plan, project: &str, code: i32) -> Value {
    let items: Vec<Value> = plan.items.iter().map(item_json).collect();
    json!({
        "schema": "openwiz.loop-plan.v1", "command": "plan", "exit_code": code,
        "project": project, "items": items,
        "unmanaged": plan.unmanaged.iter().map(|(l, name)| json!({"loop": l, "name": name})).collect::<Vec<_>>(),
        "orphans": plan.orphans.iter().map(|(l, id)| json!({"loop": l, "id": id})).collect::<Vec<_>>(),
    })
}

fn item_json(item: &PlanItem) -> Value {
    json!({
        "file": item.file, "id": item.id, "action": item.action_word(), "loop": item.loop_id,
        "paused": item.paused,
        "commands": item.commands.iter().map(RoomCommand::to_json).collect::<Vec<_>>(),
        "differences": item.differences.iter().map(|d| json!({"field": d.field, "file": d.file, "live": d.live})).collect::<Vec<_>>(),
        "refusals": item.refusals.iter().map(|r| json!({"file": item.file, "code": r.code, "field": r.field, "message": r.message})).collect::<Vec<_>>(),
        "notes": item.notes,
    })
}

pub(super) fn quoted(word: &str) -> String {
    let mut out = String::from("'");
    for c in word.chars() {
        let s = c.to_string();
        if c == '\n' || esc(&s) == s {
            out.push_str(&s.replace('\'', "'\\''"));
        } else {
            let octal: String = s.bytes().map(|b| format!("\\{b:03o}")).collect();
            out.push_str(&format!("'\"$(printf '{octal}')\"'"));
        }
    }
    out.push('\'');
    out
}

pub(super) fn block(text: &str) -> String {
    text.split('\n').map(esc).collect::<Vec<_>>().join("\n")
}

fn text(plan: &Plan) -> String {
    let mut out = String::new();
    for item in &plan.items {
        let file = esc(&item.file);
        let what = match &item.loop_id {
            Some(l) if item.action == loop_files::Action::None => {
                format!("no change to {}", esc(l))
            }
            Some(l) => format!("{} {}", item.action_word(), esc(l)),
            None => item.action_word(),
        };
        let paused = if item.paused { " (paused)" } else { "" };
        out.push_str(&format!("{file}: {what}{paused}\n"));
        for r in &item.refusals {
            out.push_str(&format!("{file}: {}: {}\n", esc(&r.field), esc(&r.message)));
        }
        for d in &item.differences {
            out.push_str(&format!(
                "{file}: {}: {} -> {}\n",
                d.field,
                esc(&d.live.to_string()),
                esc(&d.file.to_string())
            ));
        }
        for command in &item.commands {
            let argv: Vec<String> = command.argv().iter().map(|a| quoted(a)).collect();
            out.push_str(&format!("  room-cli {}\n", argv.join(" ")));
            for (name, text) in &command.files {
                out.push_str(&format!("  {name}:\n{}", block(text)));
                if !text.ends_with('\n') {
                    out.push('\n');
                }
            }
        }
        for note in &item.notes {
            out.push_str(&format!("{file}: note: {}\n", esc(note)));
        }
    }
    for (l, name) in &plan.unmanaged {
        out.push_str(&format!("unmanaged: {}: {}\n", esc(l), esc(name)));
    }
    for (l, id) in &plan.orphans {
        out.push_str(&format!("no file: {}: {}\n", esc(l), esc(id)));
    }
    out.push_str("Nothing was changed.\n");
    out
}

pub fn run_github_actions(args: &Args, stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let fail =
        |stdout: &mut dyn Write, stderr: &mut dyn Write, code: i32, kind: &str, message: String| {
            let _ = writeln!(stderr, "openwiz: loop plan: {}", esc(&message));
            if args.json {
                let doc = json!({
                    "schema": "openwiz.cli-error.v1", "command": "loop.plan", "exit_code": code,
                    "error": {"kind": kind, "message": message},
                });
                let _ = writeln!(stdout, "{doc}");
            }
            code
        };
    let repo_dir_raw = args.repo_dir.as_deref().unwrap_or_default();
    let canonical_repo = match canonical_repo_dir(repo_dir_raw) {
        Ok(dir) => dir,
        Err(why) => {
            return fail(
                stdout,
                stderr,
                1,
                "read_failed",
                format!("{why}; nothing was planned"),
            );
        }
    };
    let harnesses = match load_harnesses(&canonical_repo, args.harnesses.as_deref()) {
        Ok(h) => h,
        Err(why) => {
            return fail(
                stdout,
                stderr,
                1,
                "read_failed",
                format!("{why}; nothing was planned"),
            );
        }
    };
    let entries =
        match read_repo_loop_paths(&canonical_repo, Path::new(repo_dir_raw), &args.operands) {
            Ok(entries) => entries,
            Err(why) => {
                return fail(
                    stdout,
                    stderr,
                    1,
                    "read_failed",
                    format!("{why}; nothing was planned"),
                );
            }
        };
    let workflows = read_workflows(&canonical_repo).ok();
    let mut items = Vec::with_capacity(entries.len());
    let mut unmanaged = Vec::new();
    let mut any_refused = false;
    if let Some(ref wf_map) = workflows {
        for (name, content) in wf_map {
            let has_marker = actions::read_workflow_name(content)
                .as_deref()
                .and_then(openwiz_core::loops::marker::split_marker)
                .is_some();
            if !has_marker {
                unmanaged.push(name.clone());
            }
        }
        unmanaged.sort();
    }
    for entry in &entries {
        if let Some(loop_input) = entry.read.file.as_ref().and_then(to_actions_loop) {
            let req = actions::PlanRequest {
                file: &entry.repo_rel,
                loop_file: &loop_input,
                starter: args.starter.as_deref(),
                harnesses: &harnesses,
                accept_utc: args.utc,
                workflows: workflows.as_ref(),
            };
            match actions::plan(&req) {
                Ok(outcome) => items.push(json!({
                    "file": entry.shown,
                    "id": loop_input.id,
                    "action": outcome.action.word(),
                    "path": outcome.path,
                    "workflow": outcome.workflow,
                    "differences": outcome.differences,
                    "refusals": [],
                })),
                Err(refusal) => {
                    any_refused = true;
                    items.push(json!({
                        "file": entry.shown,
                        "id": loop_input.id,
                        "action": "refused",
                        "path": Value::Null,
                        "workflow": Value::Null,
                        "differences": [],
                        "refusals": [actions_refusal_json(&entry.shown, &refusal)],
                    }));
                }
            }
        } else {
            any_refused = true;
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
            items.push(json!({
                "file": entry.shown,
                "id": entry.read.id,
                "action": "refused",
                "path": Value::Null,
                "workflow": Value::Null,
                "differences": [],
                "refusals": refusals,
            }));
        }
    }
    let code = if any_refused { 5 } else { 0 };
    let notes: Vec<&str> = actions::RUNNER_NOTES.to_vec();
    let written = if args.json {
        let doc = json!({
            "schema": "openwiz.loop-github-actions-plan.v1",
            "command": "plan",
            "runner": "github-actions",
            "exit_code": code,
            "repo_dir": repo_dir_raw,
            "items": items,
            "unmanaged": unmanaged,
            "notes": notes,
        });
        writeln!(stdout, "{doc}")
    } else {
        stdout.write_all(github_actions_text(&items, &unmanaged, &notes).as_bytes())
    };
    if written.is_err() {
        let _ = writeln!(
            stderr,
            "openwiz: loop plan: the output could not be written"
        );
        return 1;
    }
    code
}

fn github_actions_text(items: &[Value], unmanaged: &[String], notes: &[&str]) -> String {
    let mut out = String::new();
    for item in items {
        let file = esc(item["file"].as_str().unwrap_or_default());
        let action = item["action"].as_str().unwrap_or("refused");
        if let Some(path) = item["path"].as_str() {
            out.push_str(&format!("{file}: {action} {}\n", esc(path)));
        } else {
            out.push_str(&format!("{file}: {action}\n"));
        }
        for r in item["refusals"].as_array().into_iter().flatten() {
            let field = esc(r["field"].as_str().unwrap_or_default());
            let message = esc(r["message"].as_str().unwrap_or_default());
            out.push_str(&format!("{file}: {field}: {message}\n"));
        }
        for d in item["differences"].as_array().into_iter().flatten() {
            out.push_str(&format!(
                "{file}: difference: {}\n",
                esc(d.as_str().unwrap_or_default())
            ));
        }
        if !matches!(action, "none" | "refused")
            && let Some(wf) = item["workflow"].as_str()
        {
            out.push_str(&block(wf));
            if !wf.ends_with('\n') {
                out.push('\n');
            }
        }
    }
    for wf in unmanaged {
        out.push_str(&format!("unmanaged: {}\n", esc(wf)));
    }
    for note in notes {
        out.push_str(&format!("note: {}\n", esc(note)));
    }
    out.push_str("Nothing was changed.\n");
    out
}

pub(super) struct RepoLoopEntry {
    pub shown: String,
    pub repo_rel: String,
    pub read: loop_files::FileRead,
}

pub(super) fn canonical_repo_dir(repo_dir: &str) -> Result<PathBuf, String> {
    let path = Path::new(repo_dir);
    let meta = fs::metadata(path).map_err(|e| format!("{repo_dir}: {e}"))?;
    if !meta.is_dir() {
        return Err(format!("{repo_dir}: not a directory"));
    }
    fs::canonicalize(path).map_err(|e| format!("{repo_dir}: {e}"))
}

pub(super) fn load_harnesses(
    canonical_repo: &Path,
    explicit: Option<&str>,
) -> Result<BTreeMap<String, actions::HarnessRow>, String> {
    let (path, required) = match explicit {
        Some(p) => (PathBuf::from(p), true),
        None => (canonical_repo.join(".openwiz/harnesses.json"), false),
    };
    let text = match fs::read_to_string(&path) {
        Ok(text) => text,
        Err(e) if !required && e.kind() == ErrorKind::NotFound => return Ok(BTreeMap::new()),
        Err(e) => return Err(format!("{}: {e}", path.display())),
    };
    serde_json::from_str(&text)
        .map_err(|e| format!("{}: invalid harness map ({e})", path.display()))
}

pub(super) fn read_workflows(canonical_repo: &Path) -> Result<BTreeMap<String, String>, String> {
    let github_dir = canonical_repo.join(".github");
    match fs::symlink_metadata(&github_dir) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(BTreeMap::new()),
        Err(e) => return Err(format!(".github: {e}")),
        Ok(meta) if meta.file_type().is_symlink() || !meta.is_dir() => {
            return Err(".github is not a real directory".into());
        }
        Ok(_) => {}
    }
    let wf_dir = github_dir.join("workflows");
    match fs::symlink_metadata(&wf_dir) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(BTreeMap::new()),
        Err(e) => return Err(format!(".github/workflows: {e}")),
        Ok(meta) if meta.file_type().is_symlink() || !meta.is_dir() => {
            return Err(".github/workflows is not a real directory".into());
        }
        Ok(_) => {}
    }
    let mut workflows = BTreeMap::new();
    let entries = fs::read_dir(&wf_dir).map_err(|e| format!(".github/workflows: {e}"))?;
    for entry in entries {
        let entry = entry.map_err(|e| format!(".github/workflows: {e}"))?;
        let name = entry
            .file_name()
            .into_string()
            .map_err(|_| ".github/workflows contains a non-UTF-8 file name".to_owned())?;
        let path = entry.path();
        let meta = fs::symlink_metadata(&path).map_err(|e| format!("{name}: {e}"))?;
        if meta.file_type().is_symlink() {
            return Err(format!(".github/workflows/{name} is a symlink"));
        }
        if !meta.is_file() {
            continue;
        }
        let text =
            fs::read_to_string(&path).map_err(|e| format!(".github/workflows/{name}: {e}"))?;
        workflows.insert(name, text);
    }
    Ok(workflows)
}

pub(super) fn resolve_repo_file(
    canonical_repo: &Path,
    repo_dir: &Path,
    raw: &str,
) -> (PathBuf, String) {
    let path = Path::new(raw);
    let physical = if path.is_absolute() {
        path.to_path_buf()
    } else {
        repo_dir.join(path)
    };
    let raw_rel_ok = !path.is_absolute() && actions::normalize_repo_path(raw).is_some();
    let repo_rel = if !raw_rel_ok && !path.is_absolute() {
        raw.to_owned()
    } else if let Ok(canon) = fs::canonicalize(&physical) {
        if let Ok(stripped) = canon.strip_prefix(canonical_repo) {
            stripped
                .components()
                .map(|c| c.as_os_str().to_string_lossy())
                .collect::<Vec<_>>()
                .join("/")
        } else {
            format!(
                "../outside/{}",
                path.file_name()
                    .and_then(|n| n.to_str())
                    .unwrap_or("loop.md")
            )
        }
    } else {
        raw.to_owned()
    };
    (physical, repo_rel)
}

pub(super) fn read_one_repo_loop(
    canonical_repo: &Path,
    repo_dir: &Path,
    raw: &str,
) -> Result<RepoLoopEntry, String> {
    let (physical, repo_rel) = resolve_repo_file(canonical_repo, repo_dir, raw);
    let meta = fs::metadata(&physical).map_err(|e| format!("{raw}: {e}"))?;
    if meta.is_dir() {
        return Err(format!("{raw} is a folder, not one loop file"));
    }
    let read = loop_files::read_loop_path(&physical).map_err(|e| format!("{raw}: {e}"))?;
    Ok(RepoLoopEntry {
        shown: raw.to_owned(),
        repo_rel,
        read,
    })
}

fn read_repo_loop_paths(
    canonical_repo: &Path,
    repo_dir: &Path,
    paths: &[String],
) -> Result<Vec<RepoLoopEntry>, String> {
    let mut out = Vec::new();
    for raw in paths {
        let (physical, _) = resolve_repo_file(canonical_repo, repo_dir, raw);
        let meta = fs::metadata(&physical).map_err(|e| format!("{raw}: {e}"))?;
        if !meta.is_dir() {
            out.push(read_one_repo_loop(canonical_repo, repo_dir, raw)?);
            continue;
        }
        let mut folder =
            loop_files::read_loop_folder(&physical, false).map_err(|e| format!("{raw}: {e}"))?;
        for (name, refusal) in folder.refusals {
            if let Some((_, read)) = folder.files.iter_mut().find(|(n, _)| *n == name) {
                read.refusals.push(refusal);
                read.file = None;
            }
        }
        let prefix = raw.strip_suffix('/').unwrap_or(raw);
        for (name, read) in folder.files {
            let shown = format!("{prefix}/{name}");
            let (_, repo_rel) = resolve_repo_file(canonical_repo, repo_dir, &shown);
            out.push(RepoLoopEntry {
                shown,
                repo_rel,
                read,
            });
        }
    }
    Ok(out)
}

pub(super) fn to_actions_loop(file: &loop_files::LoopFile) -> Option<actions::LoopInput> {
    let get = |key: &str| file.frontmatter.get(key);
    let text = |v: &Value| v.as_str().map(str::to_owned);
    let trigger = get("trigger")?;
    let trigger = if let Some(cron) = trigger.get("cron") {
        actions::Trigger::Cron {
            cron: text(cron)?,
            timezone: text(trigger.get("timezone")?)?,
        }
    } else if let Some(at) = trigger.get("at") {
        actions::Trigger::At(text(at)?)
    } else if let Some(delay) = trigger.get("in") {
        actions::Trigger::In(text(delay)?)
    } else {
        trigger.get("webhook")?;
        actions::Trigger::Webhook
    };
    let check = match get("check") {
        None => None,
        Some(c) => Some(actions::Check {
            run: text(c.get("run")?)?,
            timeout: c.get("timeout")?.as_i64()?,
            text: file.check.clone()?,
        }),
    };
    let agent = match get("agent") {
        None => None,
        Some(a) => Some(actions::Agent {
            provider: text(a.get("provider")?)?,
            model: text(a.get("model")?)?,
            reasoning: text(a.get("reasoning")?)?,
        }),
    };
    let secrets = match get("secrets") {
        None => actions::Secrets::List(Vec::new()),
        Some(Value::Array(items)) => {
            actions::Secrets::List(items.iter().map(text).collect::<Option<_>>()?)
        }
        Some(_) => actions::Secrets::All,
    };
    let params = file
        .params
        .iter()
        .map(|(k, v)| {
            let s = match v {
                loop_files::PlanParam::Str(s) | loop_files::PlanParam::Int(s) => s.clone(),
            };
            (k.clone(), s)
        })
        .collect();
    Some(actions::LoopInput {
        id: text(get("id")?)?,
        name: text(get("name")?)?,
        trigger,
        check,
        new_thread: get("thread")?.as_str()? == "new",
        agent,
        secrets,
        params,
        body: file.body.clone(),
    })
}

pub(super) fn actions_refusal_json(file: &str, refusal: &actions::Refusal) -> Value {
    json!({
        "file": file,
        "code": refusal.code,
        "field": refusal.field,
        "message": refusal.message,
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RawT3Context {
    list: RawT3List,
    #[serde(default)]
    server: Option<RawT3Server>,
    thread: RawT3Thread,
    project_root: String,
    state: String,
    #[serde(default)]
    now: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RawT3List {
    tasks: Vec<RawT3Task>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RawT3Server {
    #[serde(rename = "timeZone", default)]
    time_zone: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RawT3Thread {
    id: String,
    provider: String,
    model: String,
    #[serde(default)]
    reasoning: Option<String>,
}

struct RawT3Task {
    scheduled_task_id: String,
    title: String,
    prompt: String,
    bound_thread_id: Option<String>,
    fresh_session: bool,
    schedule: T3Schedule,
}

impl<'de> Deserialize<'de> for RawT3Task {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct TaskVisitor;
        impl<'de> Visitor<'de> for TaskVisitor {
            type Value = RawT3Task;

            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("a T3 scheduled task object")
            }

            fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Self::Value, M::Error> {
                let mut seen = BTreeSet::new();
                let mut scheduled_task_id: Option<String> = None;
                let mut title: Option<String> = None;
                let mut prompt: Option<String> = None;
                let mut bound_thread_id: Option<Option<String>> = None;
                let mut fresh_session: Option<bool> = None;
                let mut schedule: Option<T3Schedule> = None;
                while let Some(key) = map.next_key::<String>()? {
                    if !seen.insert(key.clone()) {
                        return Err(de::Error::custom(format!("duplicate task key {key}")));
                    }
                    match key.as_str() {
                        "scheduledTaskId" => scheduled_task_id = Some(map.next_value()?),
                        "title" => title = Some(map.next_value()?),
                        "prompt" => prompt = Some(map.next_value()?),
                        "boundThreadId" => bound_thread_id = Some(map.next_value()?),
                        "freshSession" => fresh_session = Some(map.next_value()?),
                        "schedule" => schedule = Some(map.next_value()?),
                        _ => {
                            let _: de::IgnoredAny = map.next_value()?;
                        }
                    }
                }
                Ok(RawT3Task {
                    scheduled_task_id: scheduled_task_id
                        .ok_or_else(|| de::Error::missing_field("scheduledTaskId"))?,
                    title: title.ok_or_else(|| de::Error::missing_field("title"))?,
                    prompt: prompt.ok_or_else(|| de::Error::missing_field("prompt"))?,
                    bound_thread_id: bound_thread_id
                        .ok_or_else(|| de::Error::missing_field("boundThreadId"))?,
                    fresh_session: fresh_session
                        .ok_or_else(|| de::Error::missing_field("freshSession"))?,
                    schedule: schedule.ok_or_else(|| de::Error::missing_field("schedule"))?,
                })
            }
        }
        deserializer.deserialize_map(TaskVisitor)
    }
}

fn validate_state_path(state: &str) -> Result<(), String> {
    if state.is_empty()
        || state.starts_with('/')
        || state.ends_with('/')
        || state.chars().any(char::is_control)
    {
        return Err("state must be a non-empty relative path".to_owned());
    }
    let path = Path::new(state);
    if path.components().any(|c| {
        matches!(
            c,
            Component::ParentDir | Component::RootDir | Component::Prefix(_)
        )
    }) {
        return Err("state must stay inside project_root".to_owned());
    }
    Ok(())
}

fn read_t3_context(path: &str) -> Result<(T3Context, std::path::PathBuf), String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))?;
    let raw: RawT3Context =
        serde_json::from_str(&text).map_err(|e| format!("{path}: invalid T3 context JSON: {e}"))?;
    if raw.project_root.is_empty() || raw.project_root.chars().any(char::is_control) {
        return Err(format!("{path}: project_root must be a non-empty path"));
    }
    validate_state_path(&raw.state).map_err(|why| format!("{path}: {why}"))?;
    if raw.thread.id.is_empty() || raw.thread.provider.is_empty() || raw.thread.model.is_empty() {
        return Err(format!(
            "{path}: thread.id, thread.provider and thread.model must be non-empty"
        ));
    }
    if raw.thread.reasoning.as_deref().is_some_and(str::is_empty) {
        return Err(format!("{path}: thread.reasoning must not be empty"));
    }
    let server_time_zone = raw.server.and_then(|s| s.time_zone);
    if server_time_zone.as_deref().is_some_and(str::is_empty) {
        return Err(format!("{path}: server.timeZone must not be empty"));
    }
    let root_path = std::fs::canonicalize(&raw.project_root)
        .map_err(|e| format!("{path}: project_root {}: {e}", raw.project_root))?;
    if !root_path.is_dir() {
        return Err(format!("{path}: project_root is not a directory"));
    }
    let (now_utc_secs, now_subsec_nanos) = match raw.now {
        Some(now_str) => t3::parse_rfc3339_instant(&now_str)
            .ok_or_else(|| format!("{path}: now must be a valid RFC 3339 timestamp"))?,
        None => {
            let d = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_err(|_| format!("{path}: system clock precedes UNIX_EPOCH"))?;
            (
                i64::try_from(d.as_secs()).unwrap_or(i64::MAX),
                d.subsec_nanos(),
            )
        }
    };
    let mut tasks = Vec::with_capacity(raw.list.tasks.len());
    for task in raw.list.tasks {
        if task.scheduled_task_id.is_empty()
            || task.bound_thread_id.as_deref().is_some_and(str::is_empty)
        {
            return Err(format!("{path}: task id fields must be non-empty"));
        }
        if !t3::valid_schedule(&task.schedule) {
            return Err(format!(
                "{path}: task {} has an invalid schedule",
                task.scheduled_task_id
            ));
        }
        tasks.push(T3ExistingTask {
            scheduled_task_id: task.scheduled_task_id,
            title: task.title,
            prompt: task.prompt,
            bound_thread_id: task.bound_thread_id,
            fresh_session: task.fresh_session,
            schedule: task.schedule,
        });
    }
    let ctx = T3Context {
        server_time_zone,
        thread: T3ApplyingThread {
            id: raw.thread.id,
            provider: raw.thread.provider,
            model: raw.thread.model,
            reasoning: raw.thread.reasoning,
        },
        state: raw.state,
        now_utc_secs,
        now_subsec_nanos,
        tasks,
    };
    Ok((ctx, root_path))
}

fn project_relative_path(file: &str, canonical_root: &Path) -> Result<String, String> {
    let canonical_file = std::fs::canonicalize(file).map_err(|e| format!("{file}: {e}"))?;
    let rel = canonical_file
        .strip_prefix(canonical_root)
        .map_err(|_| format!("{file}: loop file is outside project_root"))?;
    let mut parts = Vec::new();
    for comp in rel.components() {
        match comp {
            Component::Normal(s) => {
                parts.push(
                    s.to_str()
                        .ok_or_else(|| format!("{file}: path is not valid UTF-8"))?,
                );
            }
            _ => return Err(format!("{file}: invalid relative path inside project_root")),
        }
    }
    if parts.is_empty() {
        return Err(format!("{file}: loop file path cannot be project_root"));
    }
    Ok(parts.join("/"))
}

fn to_t3_input(file: &LoopFile, file_rel: String) -> Option<T3LoopInput> {
    let get = |k: &str| file.frontmatter.get(k);
    let id = get("id")?.as_str()?.to_owned();
    let name = get("name")?.as_str()?.to_owned();
    let trig = get("trigger")?;
    let trigger = if let Some(cron) = trig.get("cron").and_then(Value::as_str) {
        T3Trigger::Cron {
            expr: cron.to_owned(),
            timezone: trig.get("timezone")?.as_str()?.to_owned(),
        }
    } else if let Some(at) = trig.get("at").and_then(Value::as_str) {
        T3Trigger::At(at.to_owned())
    } else if let Some(delay) = trig.get("in").and_then(Value::as_str) {
        T3Trigger::In(delay.to_owned())
    } else {
        trig.get("webhook")?;
        T3Trigger::Webhook
    };
    let thread = match get("thread")?.as_str()? {
        "same" => T3ThreadKind::Same,
        "new" => T3ThreadKind::New,
        _ => return None,
    };
    let agent = match get("agent") {
        Some(a) => Some(T3Agent {
            provider: a.get("provider")?.as_str()?.to_owned(),
            model: a.get("model")?.as_str()?.to_owned(),
            reasoning: a.get("reasoning")?.as_str()?.to_owned(),
        }),
        None => None,
    };
    let secrets = match get("secrets") {
        Some(Value::String(s)) if s == "all" => T3Secrets::All,
        Some(Value::Array(items)) if items.is_empty() => T3Secrets::Empty,
        Some(Value::Array(_)) => T3Secrets::Named,
        None => T3Secrets::Empty,
        _ => return None,
    };
    let params = file
        .params
        .iter()
        .map(|(k, v)| {
            let val = match v {
                PlanParam::Str(s) => T3ParamValue::Str(s.clone()),
                PlanParam::Int(n) => T3ParamValue::Int(n.clone()),
            };
            (k.clone(), val)
        })
        .collect();
    let check = match (get("check"), &file.check) {
        (Some(c), Some(text)) => Some(T3Check {
            run: c.get("run")?.as_str()?.to_owned(),
            timeout: c.get("timeout")?.as_u64()?,
            text: text.clone(),
        }),
        (None, None) => None,
        _ => return None,
    };
    Some(T3LoopInput {
        id,
        name,
        file_rel,
        trigger,
        thread,
        agent,
        secrets,
        params,
        body: file.body.clone(),
        check,
    })
}

pub fn run_t3(args: &Args, stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let fail = |stdout: &mut dyn Write, stderr: &mut dyn Write, message: String| {
        let _ = writeln!(stderr, "openwiz: loop plan: {}", esc(&message));
        if args.json {
            let doc = json!({
                "schema": "openwiz.cli-error.v1",
                "command": "loop.plan",
                "exit_code": 1,
                "error": {"kind": "read_failed", "message": message},
            });
            let _ = writeln!(stdout, "{doc}");
        }
        1
    };
    let Some(context_path) = args.context.as_deref() else {
        return fail(
            stdout,
            stderr,
            "missing --context path; nothing was planned".into(),
        );
    };
    let (ctx, canonical_root) = match read_t3_context(context_path) {
        Ok(loaded) => loaded,
        Err(why) => return fail(stdout, stderr, format!("{why}; nothing was planned")),
    };
    let mut files = match loop_files::read_paths(&args.operands) {
        Ok(files) => files,
        Err(why) => return fail(stdout, stderr, format!("{why}; nothing was planned")),
    };
    let mut rel_paths = Vec::with_capacity(files.len());
    for (file_display, _) in &files {
        match project_relative_path(file_display, &canonical_root) {
            Ok(rel) => rel_paths.push(rel),
            Err(why) => return fail(stdout, stderr, format!("{why}; nothing was planned")),
        }
    }
    let mut id_counts: BTreeMap<String, usize> = BTreeMap::new();
    for (_, read) in &files {
        if let Some(id) = &read.id {
            *id_counts.entry(id.clone()).or_insert(0) += 1;
        }
    }
    for (_, read) in &mut files {
        if let Some(id) = read.id.clone()
            && id_counts.get(&id).copied().unwrap_or(0) > 1
            && !read.refusals.iter().any(|r| r.code == "duplicate-id")
        {
            read.refusals.push(loop_files::Refusal {
                code: "duplicate-id",
                field: "id".to_owned(),
                message: format!("another file in this run already has id {id}"),
            });
            read.file = None;
        }
    }

    let mut items = Vec::with_capacity(files.len());
    let mut seen_ids = BTreeSet::new();
    let mut any_refused = false;

    for ((file_display, read), file_rel) in files.into_iter().zip(rel_paths) {
        if let Some(id) = &read.id {
            seen_ids.insert(id.clone());
        }
        if !read.refusals.is_empty() || read.file.is_none() {
            any_refused = true;
            let refusals: Vec<Value> = read
                .refusals
                .iter()
                .map(|r| {
                    json!({
                        "file": file_display,
                        "code": r.code,
                        "field": r.field,
                        "message": r.message,
                    })
                })
                .collect();
            items.push(json!({
                "file": file_display,
                "id": read.id,
                "action": "refused",
                "schedule_task": Value::Null,
                "unchanged": Value::Null,
                "refusals": refusals,
                "notes": [],
            }));
            continue;
        }
        let loop_file = read.file.expect("checked above");
        let Some(input) = to_t3_input(&loop_file, file_rel) else {
            return fail(
                stdout,
                stderr,
                format!(
                    "{file_display}: valid loop file could not map to T3 inputs; nothing was planned"
                ),
            );
        };
        let planned = t3::plan(&input, &ctx);
        let item = match planned.outcome {
            T3PlanOutcome::Create(task) => json!({
                "file": file_display,
                "id": input.id,
                "action": T3Action::Create,
                "schedule_task": serde_json::to_value(task).expect("serialize create"),
                "unchanged": Value::Null,
                "refusals": [],
                "notes": planned.notes,
            }),
            T3PlanOutcome::Update(task) => json!({
                "file": file_display,
                "id": input.id,
                "action": T3Action::Update,
                "schedule_task": serde_json::to_value(task).expect("serialize update"),
                "unchanged": Value::Null,
                "refusals": [],
                "notes": planned.notes,
            }),
            T3PlanOutcome::Unchanged(task_id) => json!({
                "file": file_display,
                "id": input.id,
                "action": T3Action::Unchanged,
                "schedule_task": Value::Null,
                "unchanged": task_id,
                "refusals": [],
                "notes": planned.notes,
            }),
            T3PlanOutcome::Refused(refusals) => {
                any_refused = true;
                let list: Vec<Value> = refusals
                    .into_iter()
                    .map(|r| {
                        json!({
                            "file": file_display,
                            "code": r.code,
                            "field": r.field,
                            "message": r.message,
                        })
                    })
                    .collect();
                json!({
                    "file": file_display,
                    "id": input.id,
                    "action": T3Action::Refused,
                    "schedule_task": Value::Null,
                    "unchanged": Value::Null,
                    "refusals": list,
                    "notes": [],
                })
            }
        };
        items.push(item);
    }

    let unmanaged = t3::unmanaged_task_ids(&ctx.tasks);
    let orphans: Vec<Value> = ctx
        .tasks
        .iter()
        .filter_map(|t| {
            let (id, _) = split_marker(&t.title)?;
            (!seen_ids.contains(id)).then(|| json!({"task": t.scheduled_task_id, "id": id}))
        })
        .collect();
    let code = if any_refused { 5 } else { 0 };
    let report = json!({
        "schema": "openwiz.loop-plan-t3.v1",
        "command": "plan",
        "runner": "t3",
        "exit_code": code,
        "items": items,
        "unmanaged": unmanaged,
        "orphans": orphans,
    });
    let written = if args.json {
        writeln!(stdout, "{report}")
    } else {
        stdout.write_all(t3_text(&report).as_bytes())
    };
    if written.is_err() {
        let _ = writeln!(
            stderr,
            "openwiz: loop plan: the output could not be written"
        );
        return 1;
    }
    code
}

fn t3_text(report: &Value) -> String {
    let mut out = String::new();
    for item in report["items"].as_array().into_iter().flatten() {
        let file = esc(item["file"].as_str().unwrap_or_default());
        let action = esc(item["action"].as_str().unwrap_or_default());
        if let Some(id) = item["unchanged"].as_str() {
            out.push_str(&format!("{file}: no change to {}\n", esc(id)));
        } else if item["schedule_task"].is_object() {
            if let Some(id) = item["schedule_task"]["scheduledTaskId"].as_str() {
                out.push_str(&format!("{file}: {action} {}\n", esc(id)));
            } else {
                out.push_str(&format!("{file}: {action}\n"));
            }
            out.push_str(&format!(
                "  schedule_task: {}\n",
                block(&item["schedule_task"].to_string())
            ));
        } else {
            out.push_str(&format!("{file}: refused\n"));
            for r in item["refusals"].as_array().into_iter().flatten() {
                out.push_str(&format!(
                    "{file}: {}: {}\n",
                    esc(r["field"].as_str().unwrap_or_default()),
                    esc(r["message"].as_str().unwrap_or_default()),
                ));
            }
        }
        for note in item["notes"].as_array().into_iter().flatten() {
            out.push_str(&format!(
                "{file}: note: {}\n",
                esc(note.as_str().unwrap_or_default())
            ));
        }
    }
    for task_id in report["unmanaged"].as_array().into_iter().flatten() {
        out.push_str(&format!(
            "unmanaged: {}\n",
            esc(task_id.as_str().unwrap_or_default())
        ));
    }
    for orphan in report["orphans"].as_array().into_iter().flatten() {
        out.push_str(&format!(
            "no file: {}: {}\n",
            esc(orphan["task"].as_str().unwrap_or_default()),
            esc(orphan["id"].as_str().unwrap_or_default()),
        ));
    }
    out.push_str("Nothing was changed.\n");
    out
}

pub(super) fn read_crontab() -> Result<String, String> {
    let ran = loop_apply::run_scheduler_call(loop_apply::SchedulerCall::CrontabList)?;
    if ran.ok {
        return Ok(ran.stdout);
    }
    let said = ran.stderr.strip_prefix("crontab:").unwrap_or(&ran.stderr);
    if ran.code == Some(1)
        && ran.stdout.is_empty()
        && said.trim_start().starts_with("no crontab for ")
    {
        return Ok(String::new());
    }
    Err("crontab -l failed".into())
}

pub(super) fn unit_dir() -> Result<PathBuf, String> {
    let home = std::env::var_os("HOME").filter(|h| Path::new(h).is_absolute());
    let home = home.ok_or("HOME is not an absolute path")?;
    Ok(PathBuf::from(home).join(".config/systemd/user"))
}

pub(super) fn read_units(dir: &Path) -> Result<BTreeMap<String, Option<String>>, String> {
    let mut units = BTreeMap::new();
    let entries = match fs::read_dir(dir) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(units),
        Err(e) => return Err(format!("{}: {e}", dir.display())),
        Ok(entries) => entries,
    };
    for entry in entries {
        let entry = entry.map_err(|e| format!("{}: {e}", dir.display()))?;
        let Ok(name) = entry.file_name().into_string() else {
            continue;
        };
        let meta = fs::symlink_metadata(entry.path()).map_err(|e| format!("{name}: {e}"))?;
        let text = if meta.is_file() {
            Some(fs::read_to_string(entry.path()).map_err(|e| format!("{name}: {e}"))?)
        } else {
            None
        };
        units.insert(name, text);
    }
    Ok(units)
}

pub(super) fn machine_zone() -> Option<String> {
    let link = fs::read_link("/etc/localtime").ok()?;
    let link = link.to_str()?;
    Some(link[link.find("zoneinfo/")? + "zoneinfo/".len()..].to_owned())
}

pub(super) struct SchedulerPlan {
    pub id: String,
    pub action: cron::Action,
    pub writes: Vec<(String, String)>,
    pub crontab_after: Option<String>,
}

fn owns_unit(text: &str, id: &str) -> bool {
    let tail = format!(" {}", openwiz_core::loops::marker::marker(id));
    text.lines()
        .any(|l| l.starts_with("Description=") && l.ends_with(&tail))
}

pub(super) fn plan_scheduler(
    runner: Runner,
    canonical_project: &Path,
    entry: &RepoLoopEntry,
    starter: Option<&str>,
    harnesses: &BTreeMap<String, actions::HarnessRow>,
) -> Result<SchedulerPlan, actions::Refusal> {
    let read_refusal = || {
        actions::Refusal::new(
            "cron-read",
            "scheduler",
            "scheduler read failed before changes could be confirmed",
        )
    };
    let marker_refusal = || {
        actions::Refusal::new(
            "cron-marker",
            "id",
            "the scheduler marker is ambiguous or the unit name is already owned",
        )
    };
    let lp = entry
        .read
        .file
        .as_ref()
        .and_then(to_actions_loop)
        .ok_or_else(|| actions::Refusal::new("loop-file", "file", "the loop file is not valid"))?;
    let starter = cron::starter(&lp, starter, harnesses)?;
    let project = canonical_project.to_str().ok_or_else(|| {
        actions::Refusal::new(
            "cron-text",
            "project",
            "this field cannot be written safely in the scheduler",
        )
    })?;
    if runner == Runner::Cron {
        let line = cron::cron_line(&lp, project, starter)?;
        let crontab = read_crontab().map_err(|_| read_refusal())?;
        cron::cron_zone(&lp, machine_zone().as_deref(), &crontab)?;
        let (after, action) = cron::merge_crontab(&crontab, &lp.id, &line)?;
        return Ok(SchedulerPlan {
            id: lp.id,
            action,
            writes: vec![("crontab".into(), format!("{line}\n"))],
            crontab_after: Some(after),
        });
    }
    let service = cron::service_unit(&lp, project, starter)?;
    let units = unit_dir()
        .and_then(|d| read_units(&d))
        .map_err(|_| read_refusal())?;
    let (service_name, timer_name) = (cron::service_name(&lp.id), cron::timer_name(&lp.id));
    for (name, text) in &units {
        let ours = *name == service_name || *name == timer_name;
        match text {
            Some(text) if ours && !owns_unit(text, &lp.id) => return Err(marker_refusal()),
            Some(text) if !ours && owns_unit(text, &lp.id) => return Err(marker_refusal()),
            None if ours => return Err(marker_refusal()),
            _ => {}
        }
    }
    let old_service = units.get(&service_name).cloned().flatten();
    let old_timer = units.get(&timer_name).cloned().flatten();
    let loop_unchanged = binding::locate(canonical_project, &lp.id)
        .and_then(|at| binding::read(&at))
        .and_then(|b| {
            b.verify_loop(&fs::read(canonical_project.join(&entry.repo_rel)).unwrap_or_default())
        })
        .is_ok();
    let kept = old_timer
        .as_deref()
        .filter(|_| loop_unchanged)
        .and_then(cron::kept_deadline);
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| i64::try_from(d.as_secs()).unwrap_or(i64::MAX));
    let timer = cron::timer_unit(&lp, now, kept.as_deref())?;
    let action = match (&old_service, &old_timer) {
        (None, None) => cron::Action::Create,
        (Some(s), Some(t)) if *s == service && *t == timer => cron::Action::Unchanged,
        _ => cron::Action::Update,
    };
    Ok(SchedulerPlan {
        id: lp.id,
        action,
        writes: vec![(service_name, service), (timer_name, timer)],
        crontab_after: None,
    })
}

pub(super) fn writes_json(writes: &[(String, String)]) -> Value {
    Value::Array(
        writes
            .iter()
            .map(|(target, bytes)| json!({"target": target, "bytes": bytes}))
            .collect(),
    )
}

pub(super) fn refusal_json(file: &str, r: &actions::Refusal) -> Value {
    json!({"file": file, "code": r.code, "field": r.field, "message": r.message})
}

pub fn run_scheduler(
    runner: Runner,
    args: &Args,
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> i32 {
    let project_raw = args.project.as_deref().unwrap_or_default();
    let read = canonical_repo_dir(project_raw).and_then(|project| {
        let harnesses = load_harnesses(&project, None)?;
        let entries = read_repo_loop_paths(&project, Path::new(project_raw), &args.operands)?;
        Ok((project, harnesses, entries))
    });
    let (project, harnesses, entries) = match read {
        Ok(read) => read,
        Err(why) => {
            let message = format!("{why}; nothing was planned");
            let _ = writeln!(stderr, "openwiz: loop plan: {}", esc(&message));
            if args.json {
                let doc = json!({
                    "schema": "openwiz.cli-error.v1", "command": "loop.plan", "exit_code": 1,
                    "error": {"kind": "read_failed", "message": message},
                });
                let _ = writeln!(stdout, "{doc}");
            }
            return 1;
        }
    };
    let mut items = Vec::new();
    let mut refused = false;
    for entry in &entries {
        let id = entry.read.id.clone();
        items.push(match plan_scheduler(runner, &project, entry, args.starter.as_deref(), &harnesses) {
            Ok(plan) => json!({
                "file": entry.shown, "id": plan.id, "action": plan.action.word(),
                "writes": writes_json(&plan.writes), "refusals": [],
            }),
            Err(r) => {
                refused = true;
                let mut refusals: Vec<Value> = entry
                    .read
                    .refusals
                    .iter()
                    .map(|x| json!({"file": entry.shown, "code": x.code, "field": x.field, "message": x.message}))
                    .collect();
                if refusals.is_empty() {
                    refusals.push(refusal_json(&entry.shown, &r));
                }
                json!({"file": entry.shown, "id": id, "action": "refused", "writes": [], "refusals": refusals})
            }
        });
    }
    let code = if refused { 5 } else { 0 };
    let written = if args.json {
        let doc = json!({
            "schema": "openwiz.loop-cron-plan.v1", "command": "plan", "runner": runner.name(),
            "exit_code": code, "project": project_raw, "items": items,
        });
        writeln!(stdout, "{doc}")
    } else {
        let mut text = String::new();
        for item in &items {
            text.push_str(&format!(
                "{}: {}\n",
                esc(item["file"].as_str().unwrap_or("")),
                item["action"].as_str().unwrap_or("")
            ));
            for w in item["writes"].as_array().into_iter().flatten() {
                text.push_str(&format!("  {}:\n", esc(w["target"].as_str().unwrap_or(""))));
                for line in w["bytes"].as_str().unwrap_or("").lines() {
                    text.push_str(&format!("    {}\n", esc(line)));
                }
            }
            for r in item["refusals"].as_array().into_iter().flatten() {
                text.push_str(&format!(
                    "  refused: {} ({}): {}\n",
                    esc(r["code"].as_str().unwrap_or("")),
                    esc(r["field"].as_str().unwrap_or("")),
                    esc(r["message"].as_str().unwrap_or(""))
                ));
            }
        }
        text.push_str("Nothing was changed.\n");
        stdout.write_all(text.as_bytes())
    };
    if written.is_err() {
        let _ = writeln!(
            stderr,
            "openwiz: loop plan: the output could not be written"
        );
        return 1;
    }
    code
}
