use std::ffi::OsString;
use std::fs;
use std::io::{ErrorKind, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use openwiz_adapter_cloudroom::loop_files;
use openwiz_adapter_cloudroom::source::CloudRoomSource;
use openwiz_core::loops::{actions, draft_from_description};
use serde_json::{Value, json};

use super::{Args, Command, Runner, escape_untrusted as esc, loop_apply, loop_plan};

const NEW_USAGE: &str = "  openwiz loop new <description> [--id <id>] [--name <name>] [--out <path>] [--timezone <zone>] [--cron <expr>] [--project <project>] [--runner github-actions --repo-dir <dir> [--starter <starter>] [--utc] [--harnesses <file>]] [--yes] [--json]\n";

struct NewArgs {
    description: String,
    id: Option<String>,
    name: Option<String>,
    out: Option<String>,
    timezone: String,
    cron: Option<String>,
    project: Option<String>,
    runner: Option<Runner>,
    repo_dir: Option<String>,
    starter: Option<String>,
    utc: bool,
    harnesses: Option<String>,
    yes: bool,
    json: bool,
}

fn json_flag(args: &[OsString]) -> bool {
    args.iter()
        .take_while(|a| *a != "--")
        .any(|a| a == "--json")
}

fn help_flag(args: &[OsString]) -> bool {
    args.iter()
        .take_while(|a| *a != "--")
        .any(|a| a == "--help" || a == "-h")
}

fn fail(
    json: bool,
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
    code: i32,
    kind: &str,
    message: String,
) -> i32 {
    let _ = writeln!(stderr, "openwiz: loop new: {}", esc(&message));
    if json {
        let doc = json!({
            "schema": "openwiz.cli-error.v1",
            "command": "loop.new",
            "exit_code": code,
            "error": {"kind": kind, "message": message},
        });
        if writeln!(stdout, "{doc}").is_err() {
            return 1;
        }
    }
    code
}

fn parse_new(args: &[OsString]) -> Result<NewArgs, String> {
    let mut description: Option<String> = None;
    let mut id = None;
    let mut name = None;
    let mut out = None;
    let mut timezone = "UTC".to_owned();
    let mut cron = None;
    let mut project = None;
    let mut runner = None;
    let mut repo_dir = None;
    let mut starter = None;
    let mut utc = false;
    let mut harnesses = None;
    let mut yes = false;
    let mut json = false;

    let mut i = 0;
    let mut end_opts = false;
    while i < args.len() {
        let raw = args[i]
            .to_str()
            .ok_or_else(|| "arguments must be valid UTF-8".to_owned())?;
        if !end_opts && raw == "--" {
            end_opts = true;
            i += 1;
            continue;
        }
        if !end_opts && raw.starts_with('-') {
            let take_val = |flag: &str, idx: &mut usize| -> Result<String, String> {
                *idx += 1;
                let v = args
                    .get(*idx)
                    .and_then(|s| s.to_str())
                    .filter(|s| !s.is_empty() && !s.starts_with('-'))
                    .ok_or_else(|| format!("{flag} needs a value"))?;
                Ok(v.to_owned())
            };
            match raw {
                "--json" => json = true,
                "--yes" => yes = true,
                "--utc" => utc = true,
                "--id" => id = Some(take_val("--id", &mut i)?),
                "--name" => name = Some(take_val("--name", &mut i)?),
                "--out" => out = Some(take_val("--out", &mut i)?),
                "--timezone" => timezone = take_val("--timezone", &mut i)?,
                "--cron" => cron = Some(take_val("--cron", &mut i)?),
                "--project" => project = Some(take_val("--project", &mut i)?),
                "--repo-dir" => repo_dir = Some(take_val("--repo-dir", &mut i)?),
                "--starter" => starter = Some(take_val("--starter", &mut i)?),
                "--harnesses" => harnesses = Some(take_val("--harnesses", &mut i)?),
                "--runner" => {
                    let v = take_val("--runner", &mut i)?;
                    let r = Runner::from_name(&v).ok_or_else(|| {
                        format!(
                            "--runner needs one of cloudroom, t3, cron, systemd or github-actions, not {v}"
                        )
                    })?;
                    if r != Runner::GithubActions {
                        return Err(format!("loop new cannot use --runner {v}"));
                    }
                    runner = Some(r);
                }
                other => return Err(format!("loop new has no option {other}")),
            }
            i += 1;
            continue;
        }
        if description.is_some() {
            return Err("loop new takes one description argument".to_owned());
        }
        description = Some(raw.to_owned());
        i += 1;
    }

    let description = description.ok_or_else(|| "loop new needs a description".to_owned())?;
    if runner == Some(Runner::GithubActions) && repo_dir.is_none() {
        return Err("loop new --runner github-actions needs --repo-dir <dir>".to_owned());
    }
    if runner != Some(Runner::GithubActions) && repo_dir.is_some() {
        return Err("loop new --repo-dir requires --runner github-actions".to_owned());
    }
    if runner == Some(Runner::GithubActions) && project.is_some() {
        return Err("loop new cannot combine --runner github-actions with --project".to_owned());
    }
    Ok(NewArgs {
        description,
        id,
        name,
        out,
        timezone,
        cron,
        project,
        runner,
        repo_dir,
        starter,
        utc,
        harnesses,
        yes,
        json,
    })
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

fn write_new_file_atomic(target: &Path, bytes: &[u8]) -> Result<(), (i32, String)> {
    if fs::symlink_metadata(target).is_ok() {
        return Err((
            5,
            format!(
                "{} already exists; refusing to overwrite a user loop file",
                target.display()
            ),
        ));
    }
    let parent = target.parent().unwrap_or_else(|| Path::new("."));
    match fs::symlink_metadata(parent) {
        Ok(meta) if !meta.file_type().is_symlink() && meta.is_dir() => {}
        Ok(_) => return Err((1, "target parent is not a real directory".to_owned())),
        Err(e) if e.kind() == ErrorKind::NotFound => {
            fs::create_dir_all(parent)
                .map_err(|err| (1, format!("could not prepare {}: {err}", parent.display())))?;
        }
        Err(err) => return Err((1, format!("could not inspect {}: {err}", parent.display()))),
    }
    let file_name = target
        .file_name()
        .and_then(|n| n.to_str())
        .ok_or_else(|| (2, "invalid target filename".to_owned()))?;
    let tmp = parent.join(format!(".{file_name}.tmp.{}", std::process::id()));
    let _ = fs::remove_file(&tmp);
    let write_res = (|| -> std::io::Result<()> {
        let mut f = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .custom_flags(no_follow_flag())
            .open(&tmp)?;
        f.write_all(bytes)?;
        f.sync_all()?;
        fs::rename(&tmp, target)?;
        Ok(())
    })();
    if let Err(err) = write_res {
        let _ = fs::remove_file(&tmp);
        return Err((1, format!("could not write {}: {err}", target.display())));
    }
    Ok(())
}

fn check_no_symlink_ancestors(base: &Path, rel: &str) -> Result<(), (i32, &'static str, String)> {
    let mut cur = base.to_path_buf();
    let parts: Vec<&str> = rel.split('/').collect();
    for part in parts.iter().take(parts.len().saturating_sub(1)) {
        cur.push(part);
        match fs::symlink_metadata(&cur) {
            Ok(meta) if !meta.file_type().is_symlink() && meta.is_dir() => {}
            Ok(_) => {
                return Err((
                    1,
                    "write_failed",
                    format!("{} is not a real directory", cur.display()),
                ));
            }
            Err(e) if e.kind() == ErrorKind::NotFound => break,
            Err(e) => {
                return Err((
                    1,
                    "read_failed",
                    format!("could not inspect {}: {e}", cur.display()),
                ));
            }
        }
    }
    Ok(())
}

fn resolve_repo_target(
    canonical_repo: &Path,
    draft_id: &str,
    explicit_out: Option<&str>,
) -> Result<(String, PathBuf, String), (i32, &'static str, String)> {
    let default_rel = if canonical_repo.join("loops").is_dir() {
        format!("loops/{draft_id}.md")
    } else {
        format!("{draft_id}.md")
    };
    let raw = explicit_out.unwrap_or(&default_rel);
    let raw_path = Path::new(raw);
    let repo_rel = if raw_path.is_absolute() {
        let mut suffix = Vec::new();
        let mut cursor = raw_path;
        let canonical_ancestor = loop {
            if let Ok(canon) = fs::canonicalize(cursor) {
                break canon;
            }
            let Some(name) = cursor.file_name().and_then(|n| n.to_str()) else {
                return Err((5, "refused", format!("{raw} must stay inside --repo-dir")));
            };
            suffix.push(name.to_owned());
            let Some(parent) = cursor.parent() else {
                return Err((5, "refused", format!("{raw} must stay inside --repo-dir")));
            };
            cursor = parent;
        };
        let mut resolved = canonical_ancestor;
        for part in suffix.into_iter().rev() {
            resolved.push(part);
        }
        let Ok(stripped) = resolved.strip_prefix(canonical_repo) else {
            return Err((5, "refused", format!("{raw} must stay inside --repo-dir")));
        };
        let rel = stripped
            .components()
            .map(|c| c.as_os_str().to_string_lossy())
            .collect::<Vec<_>>()
            .join("/");
        actions::normalize_repo_path(&rel)
            .ok_or_else(|| (5, "refused", format!("{raw} must stay inside --repo-dir")))?
    } else {
        actions::normalize_repo_path(raw)
            .ok_or_else(|| (5, "refused", format!("{raw} must stay inside --repo-dir")))?
    };
    check_no_symlink_ancestors(canonical_repo, &repo_rel)?;
    let target = canonical_repo.join(&repo_rel);
    Ok((repo_rel.clone(), target, repo_rel))
}

fn extract_apply_error(code: i32, sub_err: &[u8], val: &Value) -> String {
    let mut parts = Vec::new();
    let err_text = String::from_utf8_lossy(sub_err);
    for line in err_text.lines() {
        let trimmed = line.trim();
        let cleaned = trimmed
            .strip_prefix("openwiz: loop apply: ")
            .unwrap_or(trimmed);
        if !cleaned.is_empty() && !parts.iter().any(|p| p == cleaned) {
            parts.push(cleaned.to_owned());
        }
    }
    if let Some(msg) = val
        .get("error")
        .and_then(|e| e.get("message"))
        .and_then(Value::as_str)
        && !msg.trim().is_empty()
        && !parts.iter().any(|p| p == msg.trim())
    {
        parts.push(msg.trim().to_owned());
    }
    if let Some(refusals) = val.get("refusals").and_then(Value::as_array) {
        for r in refusals {
            if let Some(msg) = r.get("message").and_then(Value::as_str)
                && !msg.trim().is_empty()
                && !parts.iter().any(|p| p == msg.trim())
            {
                parts.push(msg.trim().to_owned());
            }
        }
    }
    if parts.is_empty() {
        format!("apply exited with code {code}")
    } else {
        parts.join("; ")
    }
}

pub fn run(args: &[OsString], stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    if help_flag(args) {
        let body = crate::response::help(json_flag(args), NEW_USAGE.to_owned());
        return if stdout.write_all(body.as_bytes()).is_ok() {
            0
        } else {
            1
        };
    }
    let parsed = match parse_new(args) {
        Ok(p) => p,
        Err(why) => return fail(json_flag(args), stdout, stderr, 2, "usage", why),
    };
    let draft = match draft_from_description(
        &parsed.description,
        parsed.id.as_deref(),
        parsed.name.as_deref(),
        &parsed.timezone,
        parsed.cron.as_deref(),
    ) {
        Ok(d) => d,
        Err(err) => return fail(parsed.json, stdout, stderr, 2, "usage", err.0),
    };
    let markdown = draft.render_markdown();

    let canonical_repo = if parsed.runner == Some(Runner::GithubActions) {
        let repo_raw = parsed.repo_dir.as_deref().unwrap_or(".");
        match fs::canonicalize(repo_raw) {
            Ok(p) if p.is_dir() => Some(p),
            _ => {
                return fail(
                    parsed.json,
                    stdout,
                    stderr,
                    1,
                    "read_failed",
                    format!("--repo-dir {repo_raw} is not a readable directory"),
                );
            }
        }
    } else {
        None
    };

    let (shown_path, target_path, repo_rel) = if let Some(ref repo) = canonical_repo {
        match resolve_repo_target(repo, &draft.id, parsed.out.as_deref()) {
            Ok(resolved) => resolved,
            Err((code, kind, msg)) => return fail(parsed.json, stdout, stderr, code, kind, msg),
        }
    } else {
        let default_rel = if Path::new("loops").is_dir() {
            format!("loops/{}.md", draft.id)
        } else {
            format!("{}.md", draft.id)
        };
        let shown = parsed.out.clone().unwrap_or(default_rel);
        let target = PathBuf::from(&shown);
        (shown.clone(), target, shown)
    };

    let validated = loop_files::read_loop(markdown.as_bytes(), &mut |_| {
        loop_files::CheckText::NotFound
    });
    if !validated.refusals.is_empty() || validated.file.is_none() {
        return fail(
            parsed.json,
            stdout,
            stderr,
            5,
            "refused",
            "generated loop file failed validation".to_owned(),
        );
    }
    let loop_file = validated.file.as_ref().unwrap();

    if fs::symlink_metadata(&target_path).is_ok() {
        return fail(
            parsed.json,
            stdout,
            stderr,
            5,
            "exists",
            format!("{shown_path} already exists; refusing to overwrite an existing loop file"),
        );
    }

    let (plan_value, plan_code) = if let Some(ref canonical) = canonical_repo {
        let harnesses = match loop_plan::load_harnesses(canonical, parsed.harnesses.as_deref()) {
            Ok(h) => h,
            Err(why) => return fail(parsed.json, stdout, stderr, 1, "read_failed", why),
        };
        let workflows = match loop_plan::read_workflows(canonical) {
            Ok(w) => w,
            Err(why) => return fail(parsed.json, stdout, stderr, 1, "read_failed", why),
        };
        let Some(input) = loop_plan::to_actions_loop(loop_file) else {
            return fail(
                parsed.json,
                stdout,
                stderr,
                5,
                "refused",
                "generated loop file could not be mapped for GitHub Actions".to_owned(),
            );
        };
        match actions::plan(&actions::PlanRequest {
            file: &repo_rel,
            loop_file: &input,
            starter: parsed.starter.as_deref(),
            harnesses: &harnesses,
            accept_utc: parsed.utc,
            workflows: Some(&workflows),
        }) {
            Ok(outcome) => (
                json!({
                    "runner": "github-actions",
                    "action": outcome.action.word(),
                    "path": outcome.path,
                    "workflow": outcome.workflow,
                }),
                0,
            ),
            Err(refusal) => (
                json!({
                    "runner": "github-actions",
                    "action": "refused",
                    "refusal": loop_plan::actions_refusal_json(&shown_path, &refusal),
                }),
                5,
            ),
        }
    } else if let Some(project) = parsed.project.as_deref() {
        let deadline = Instant::now() + openwiz_core::limits::READ_TIMEOUT;
        let live = match CloudRoomSource::from_path().loop_files_list(deadline) {
            Ok(l) => l,
            Err(e) => {
                return fail(
                    parsed.json,
                    stdout,
                    stderr,
                    1,
                    "read_failed",
                    format!("room-cli loop list {e}; nothing was written"),
                );
            }
        };
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |d| i64::try_from(d.as_secs()).unwrap_or(i64::MAX));
        let planned =
            loop_files::plan(&[(shown_path.clone(), validated)], &live, project, &[], now);
        let item = &planned.items[0];
        let code = if item.refusals.is_empty() { 0 } else { 5 };
        (
            json!({
                "runner": "cloudroom",
                "project": project,
                "action": item.action_word(),
                "commands": item.commands.iter().map(|c| c.argv()).collect::<Vec<_>>(),
            }),
            code,
        )
    } else {
        (
            json!({
                "runner": "local-file",
                "action": "planned",
                "path": shown_path,
            }),
            0,
        )
    };

    if !parsed.yes || plan_code != 0 {
        let doc = json!({
            "schema": "openwiz.loop-new.v1",
            "id": draft.id,
            "path": shown_path,
            "written": false,
            "applied": false,
            "loop_file": markdown,
            "plan": plan_value,
        });
        let ok = if parsed.json {
            writeln!(stdout, "{doc}").is_ok()
        } else {
            writeln!(
                stdout,
                "{shown_path}: planned (id {})\n{markdown}Nothing was changed. Re-run with --yes to write and apply.",
                draft.id
            )
            .is_ok()
        };
        return if ok { plan_code } else { 1 };
    }

    if let Err((code, msg)) = write_new_file_atomic(&target_path, markdown.as_bytes()) {
        let kind = if code == 5 { "exists" } else { "write_failed" };
        return fail(parsed.json, stdout, stderr, code, kind, msg);
    }

    let (applied, apply_value, apply_code, apply_err) =
        if parsed.runner == Some(Runner::GithubActions) {
            let apply_args = Args {
                command: Command::Apply,
                operands: vec![draft.id.clone()],
                catalog: false,
                project: None,
                context: None,
                out: None,
                file: Some(repo_rel.clone()),
                adopt: vec![],
                repo_dir: parsed.repo_dir.clone(),
                starter: parsed.starter.clone(),
                utc: parsed.utc,
                harnesses: parsed.harnesses.clone(),
                json: true,
            };
            let (mut sub_out, mut sub_err) = (Vec::new(), Vec::new());
            let code = loop_apply::run_github_actions(&apply_args, &mut sub_out, &mut sub_err);
            let val = serde_json::from_slice::<Value>(&sub_out).unwrap_or(Value::Null);
            let err_msg = (code != 0).then(|| extract_apply_error(code, &sub_err, &val));
            (code == 0, Some(val), code, err_msg)
        } else if parsed.project.is_some() {
            let apply_args = Args {
                command: Command::Apply,
                operands: vec![draft.id.clone()],
                catalog: false,
                project: parsed.project.clone(),
                context: None,
                out: None,
                file: Some(shown_path.clone()),
                adopt: vec![],
                repo_dir: None,
                starter: None,
                utc: false,
                harnesses: None,
                json: true,
            };
            let (mut sub_out, mut sub_err) = (Vec::new(), Vec::new());
            let code = loop_apply::run(&apply_args, &mut sub_out, &mut sub_err);
            let val = serde_json::from_slice::<Value>(&sub_out).unwrap_or(Value::Null);
            let err_msg = (code != 0).then(|| extract_apply_error(code, &sub_err, &val));
            (code == 0, Some(val), code, err_msg)
        } else {
            (false, None, 0, None)
        };

    if apply_code != 0 {
        let reason = apply_err.unwrap_or_else(|| format!("apply exited with code {apply_code}"));
        let (written_after, cleanup_note) = if apply_code == 6 {
            (
                true,
                format!("kept {shown_path} because apply outcome is unknown"),
            )
        } else {
            match fs::remove_file(&target_path) {
                Ok(()) => (false, format!("removed {shown_path} so you can retry")),
                Err(e) => (true, format!("could not remove {shown_path}: {e}")),
            }
        };
        let _ = writeln!(
            stderr,
            "openwiz: loop new: apply failed: {}; {}",
            esc(&reason),
            esc(&cleanup_note)
        );
        if parsed.json {
            let doc = json!({
                "schema": "openwiz.loop-new.v1",
                "id": draft.id,
                "path": shown_path,
                "written": written_after,
                "applied": false,
                "loop_file": markdown,
                "plan": plan_value,
                "apply": apply_value,
                "error": {"kind": "apply_failed", "message": reason},
            });
            if writeln!(stdout, "{doc}").is_err() {
                return 1;
            }
        }
        return apply_code;
    }

    let doc = json!({
        "schema": "openwiz.loop-new.v1",
        "id": draft.id,
        "path": shown_path,
        "written": true,
        "applied": applied,
        "loop_file": markdown,
        "plan": plan_value,
        "apply": apply_value,
    });
    let ok = if parsed.json {
        writeln!(stdout, "{doc}").is_ok()
    } else if applied {
        writeln!(
            stdout,
            "{shown_path}: written and applied (id {})",
            draft.id
        )
        .is_ok()
    } else {
        writeln!(stdout, "{shown_path}: written (id {})", draft.id).is_ok()
    };
    if ok { 0 } else { 1 }
}
