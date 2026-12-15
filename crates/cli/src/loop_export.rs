use std::collections::BTreeMap;
use std::fs;
use std::io::{ErrorKind, Read, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::time::Instant;

use openwiz_adapter_cloudroom::loop_files::{self, ExportRefusal, Exported};
use openwiz_adapter_cloudroom::source::CloudRoomSource;
use openwiz_core::limits::RUN_BUDGET;
use openwiz_core::loops::{actions, marker};
use serde_json::{Value, json};

use super::{Args, escape_untrusted, loop_plan};

struct Outcome {
    exported: Exported,
    result: &'static str,
    files: Vec<String>,
}

pub fn run(args: &Args, stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let project = args.project.as_deref().unwrap_or_default();
    let out = args.out.as_deref().unwrap_or(".");
    let source = CloudRoomSource::from_path();
    let read = loop_files::read_list(&source, Instant::now() + RUN_BUDGET)
        .and_then(|items| loop_files::export_project(&items, project));
    let exports = match read {
        Ok(exports) => exports,
        Err(why) => {
            return failed(
                args.json,
                "read_failed",
                &format!("room-cli loop list failed: {why}; nothing was written"),
                "The loop list could not be read; nothing was written.",
                stdout,
                stderr,
            );
        }
    };
    if !HOLDS_FOLDERS
        && exports
            .iter()
            .any(|e| e.files.iter().any(|(rel, _)| rel.contains('/')))
    {
        return failed(
            args.json,
            "unavailable",
            &format!("{NO_HELD_FOLDER}; nothing was written"),
            "A loop with a check is exported only on Linux; nothing was written.",
            stdout,
            stderr,
        );
    }
    let mut outcomes = Vec::new();
    for exported in exports {
        match write(Path::new(out), exported) {
            Ok(outcome) => outcomes.push(outcome),
            Err(why) => {
                return failed(
                    args.json,
                    "read_failed",
                    &format!("could not write to {out}: {why}; the loops before it were written"),
                    "The export folder could not be written; the loops before it were written.",
                    stdout,
                    stderr,
                );
            }
        }
    }
    let code = if outcomes.iter().any(|o| o.result == "refused") {
        5
    } else {
        0
    };
    let printed = if args.json {
        let loops: Vec<Value> = outcomes.iter().map(entry).collect();
        let doc = json!({
            "schema": "openwiz.loop-export.v1", "command": "export", "exit_code": code,
            "project": project, "out": out, "loops": loops,
        });
        writeln!(stdout, "{doc}")
    } else {
        text(&outcomes, project, out, stdout, stderr)
    };
    if printed.is_err() { 1 } else { code }
}

fn write(out: &Path, mut exported: Exported) -> std::io::Result<Outcome> {
    if !exported.refusals.is_empty() {
        return Ok(refused(exported, Vec::new()));
    }
    let files = exported.files.clone();
    let mut exists = Vec::new();
    let mut missing = Vec::new();
    let mut held = None;
    for (rel, text) in &files {
        match rel.split_once('/') {
            None => match state(&out.join(rel), text)? {
                State::Missing => missing.push(rel.clone()),
                State::Same => {}
                State::Other => exists.push(out.join(rel)),
            },
            Some((dir, name)) => match Folder::open(&out.join(dir))? {
                Held::Missing => missing.push(rel.clone()),
                Held::NotFolder => exists.push(out.join(dir)),
                Held::Folder(folder) => {
                    match state(&folder.entry(name)?, text)? {
                        State::Missing => missing.push(rel.clone()),
                        State::Same => {}
                        State::Other => exists.push(out.join(rel)),
                    }
                    held = Some(folder);
                }
            },
        }
    }
    if !exists.is_empty() {
        return Ok(refused(exported, exists));
    }
    if !missing.is_empty() {
        fs::create_dir_all(out)?;
    }
    for (rel, text) in files.iter().rev().filter(|(rel, _)| missing.contains(rel)) {
        let Some((dir, name)) = rel.split_once('/') else {
            create_new(&out.join(rel), text)?;
            continue;
        };
        let folder = match held.take() {
            Some(folder) => folder,
            None => {
                match fs::create_dir(out.join(dir)) {
                    Err(e) if e.kind() != ErrorKind::AlreadyExists => return Err(e),
                    _ => {}
                }
                match Folder::open(&out.join(dir))? {
                    Held::Folder(folder) => folder,
                    Held::Missing | Held::NotFolder => {
                        exported.files.clear();
                        return Ok(refused(exported, vec![out.join(dir)]));
                    }
                }
            }
        };
        create_new(&folder.entry(name)?, text)?;
    }
    let result = if missing.is_empty() {
        "unchanged"
    } else {
        "written"
    };
    Ok(Outcome {
        files: files.into_iter().map(|(rel, _)| rel).collect(),
        exported,
        result,
    })
}

fn refused(mut exported: Exported, exists: Vec<PathBuf>) -> Outcome {
    for path in exists {
        exported.refusals.push(ExportRefusal {
            file: exported.name.clone(),
            code: "export-exists".into(),
            field: "file".into(),
            message: format!(
                "{} already exists with other bytes; nothing was written for this loop",
                path.display()
            ),
        });
    }
    Outcome {
        exported,
        result: "refused",
        files: Vec::new(),
    }
}

const HOLDS_FOLDERS: bool = cfg!(target_os = "linux");

const NO_HELD_FOLDER: &str = "a loop with a check is exported only on Linux: this system cannot write a check through its folder held open, so a folder swapped for a link could put the check outside --out";

fn no_follow() -> i32 {
    if cfg!(target_vendor = "apple") {
        0x0100 | 0x0004
    } else if cfg!(any(target_arch = "arm", target_arch = "aarch64")) {
        0o100000 | 0o4000
    } else {
        0o400000 | 0o4000
    }
}

fn directory() -> i32 {
    if cfg!(target_vendor = "apple") {
        0x0010_0000
    } else if cfg!(any(target_arch = "arm", target_arch = "aarch64")) {
        0o40000
    } else {
        0o200000
    }
}

enum State {
    Missing,
    Same,
    Other,
}

fn state(path: &Path, text: &str) -> std::io::Result<State> {
    let file = match fs::OpenOptions::new()
        .read(true)
        .custom_flags(no_follow())
        .open(path)
    {
        Ok(file) => file,
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(State::Missing),
        Err(e) => {
            return match fs::symlink_metadata(path) {
                Ok(_) => Ok(State::Other),
                Err(_) => Err(e),
            };
        }
    };
    let meta = file.metadata()?;
    if !meta.is_file() || meta.len() != text.len() as u64 {
        return Ok(State::Other);
    }
    let mut bytes = Vec::with_capacity(text.len() + 1);
    file.take(text.len() as u64 + 1).read_to_end(&mut bytes)?;
    Ok(if bytes == text.as_bytes() {
        State::Same
    } else {
        State::Other
    })
}

fn create_new(path: &Path, text: &str) -> std::io::Result<()> {
    fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .custom_flags(no_follow())
        .open(path)?
        .write_all(text.as_bytes())
}

struct Folder {
    file: fs::File,
}

enum Held {
    Missing,
    NotFolder,
    Folder(Folder),
}

impl Folder {
    fn open(path: &Path) -> std::io::Result<Held> {
        let file = match fs::OpenOptions::new()
            .read(true)
            .custom_flags(no_follow() | directory())
            .open(path)
        {
            Ok(file) => file,
            Err(e) if e.kind() == ErrorKind::NotFound => return Ok(Held::Missing),
            Err(e) => {
                return match fs::symlink_metadata(path) {
                    Ok(_) => Ok(Held::NotFolder),
                    Err(_) => Err(e),
                };
            }
        };
        if !file.metadata()?.is_dir() {
            return Ok(Held::NotFolder);
        }
        Ok(Held::Folder(Folder { file }))
    }

    fn entry(&self, name: &str) -> std::io::Result<PathBuf> {
        if !HOLDS_FOLDERS {
            return Err(std::io::Error::new(ErrorKind::Unsupported, NO_HELD_FOLDER));
        }
        use std::os::fd::AsRawFd;
        Ok(PathBuf::from(format!("/proc/self/fd/{}", self.file.as_raw_fd())).join(name))
    }
}

fn entry(outcome: &Outcome) -> Value {
    let e = &outcome.exported;
    json!({
        "loop": e.loop_id,
        "id": e.id,
        "result": outcome.result,
        "files": outcome.files,
        "binding": e.binding.as_ref().map(|id| json!({"id": id, "loop": e.loop_id})),
        "refusals": e.refusals.iter().map(|r| json!({
            "file": r.file, "code": r.code, "field": r.field, "message": r.message,
        })).collect::<Vec<_>>(),
        "unmapped": e.unmapped,
    })
}

fn text(
    outcomes: &[Outcome],
    project: &str,
    out: &str,
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> std::io::Result<()> {
    let done = outcomes.iter().filter(|o| o.result != "refused").count();
    line(
        stdout,
        &format!(
            "Exported {done} of {} loops of project {project} to {out}.",
            outcomes.len()
        ),
    )?;
    for o in outcomes {
        let e = &o.exported;
        let id = e.id.as_deref().unwrap_or("-");
        let files: Vec<String> = o
            .files
            .iter()
            .map(|f| PathBuf::from(out).join(f).display().to_string())
            .collect();
        line(
            stdout,
            &format!("  {} {id}: {} {}", e.loop_id, o.result, files.join(" ")),
        )?;
        if let Some(binding) = &e.binding {
            line(
                stdout,
                &format!(
                    "    unmarked: plan and apply need --adopt {binding}={}",
                    e.loop_id
                ),
            )?;
        }
        if !e.unmapped.is_empty() {
            line(
                stdout,
                &format!(
                    "    unmapped: the file does not carry {}, which Cloudroom returned and the adapter does not map",
                    e.unmapped.join(", ")
                ),
            )?;
        }
        for r in &e.refusals {
            line(stderr, &format!("{}: {}: {}", r.file, r.field, r.message))?;
        }
    }
    Ok(())
}

fn failed(
    json: bool,
    kind: &str,
    what: &str,
    message: &str,
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> i32 {
    let _ = line(stderr, &format!("openwiz: loop export: {what}"));
    if json {
        let doc = json!({
            "schema": "openwiz.cli-error.v1", "command": "loop.export", "exit_code": 1,
            "error": {"kind": kind, "message": message},
        });
        let _ = writeln!(stdout, "{doc}");
    }
    1
}

fn line(stream: &mut dyn Write, text: &str) -> std::io::Result<()> {
    writeln!(stream, "{}", escape_untrusted(text))
}

pub fn run_github_actions(args: &Args, stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let repo_dir_raw = args.repo_dir.as_deref().unwrap_or_default();
    let out = args.out.as_deref().unwrap_or(".");
    let canonical_repo = match loop_plan::canonical_repo_dir(repo_dir_raw) {
        Ok(dir) => dir,
        Err(why) => {
            return failed(
                args.json,
                "read_failed",
                &format!("{why}; nothing was written"),
                "The repository folder could not be read; nothing was written.",
                stdout,
                stderr,
            );
        }
    };
    let harnesses = match loop_plan::load_harnesses(&canonical_repo, args.harnesses.as_deref()) {
        Ok(h) => h,
        Err(why) => {
            return failed(
                args.json,
                "read_failed",
                &format!("{why}; nothing was written"),
                "The harnesses file could not be read; nothing was written.",
                stdout,
                stderr,
            );
        }
    };
    let workflows = match loop_plan::read_workflows(&canonical_repo) {
        Ok(w) => w,
        Err(why) => {
            return failed(
                args.json,
                "read_failed",
                &format!("{why}; nothing was written"),
                "The repository's workflows could not be read; nothing was written.",
                stdout,
                stderr,
            );
        }
    };

    let mut marked: Vec<(String, String, String)> = Vec::new();
    let mut id_counts: BTreeMap<String, usize> = BTreeMap::new();
    for (wf_name, content) in workflows {
        let Some(title) = actions::read_workflow_name(&content) else {
            continue;
        };
        let Some((id, _)) = marker::split_marker(&title) else {
            continue;
        };
        let id = id.to_owned();
        *id_counts.entry(id.clone()).or_insert(0) += 1;
        marked.push((wf_name, content, id));
    }

    let mut items: Vec<(String, Option<String>, Option<String>, Outcome)> = Vec::new();
    for (wf_name, content, id) in marked {
        let source_and_starter = actions::read_workflow_env(&content);
        let source_display = source_and_starter.as_ref().map(|(f, _)| f.clone());
        let make_refusal = |code: &str, field: &str, message: &str| Exported {
            loop_id: wf_name.clone(),
            name: wf_name.clone(),
            id: Some(id.clone()),
            files: Vec::new(),
            binding: None,
            refusals: vec![ExportRefusal {
                file: wf_name.clone(),
                code: code.into(),
                field: field.into(),
                message: message.into(),
            }],
            unmapped: Vec::new(),
        };

        let exported = if id_counts.get(&id).copied().unwrap_or(0) > 1 {
            make_refusal(
                "actions-marker",
                "id",
                "the workflow marker is ambiguous or the workflow file is already owned",
            )
        } else if let Some((file_rel, starter)) = source_and_starter {
            verify_and_build_export(
                &canonical_repo,
                &wf_name,
                &content,
                &id,
                &file_rel,
                &starter,
                &harnesses,
            )
            .unwrap_or_else(|r| make_refusal(r.code, &r.field, &r.message))
        } else {
            make_refusal(
                "actions-export",
                "workflow",
                "this workflow is not one these rules write for its loop file",
            )
        };

        if !HOLDS_FOLDERS && exported.files.iter().any(|(rel, _)| rel.contains('/')) {
            return failed(
                args.json,
                "unavailable",
                &format!("{NO_HELD_FOLDER}; nothing was written"),
                "A loop with a check is exported only on Linux; nothing was written.",
                stdout,
                stderr,
            );
        }
        match write(Path::new(out), exported) {
            Ok(outcome) => items.push((wf_name, Some(id), source_display, outcome)),
            Err(why) => {
                return failed(
                    args.json,
                    "read_failed",
                    &format!("could not write to {out}: {why}; the loops before it were written"),
                    "The export folder could not be written; the loops before it were written.",
                    stdout,
                    stderr,
                );
            }
        }
    }

    let code = if items.iter().any(|(_, _, _, o)| o.result == "refused") {
        5
    } else {
        0
    };
    let printed = if args.json {
        let entries: Vec<Value> = items
            .iter()
            .map(|(wf_name, id, source, o)| {
                json!({
                    "workflow": wf_name,
                    "id": id,
                    "source": source,
                    "result": o.result,
                    "files": o.files,
                    "refusals": o.exported.refusals.iter().map(|r| json!({
                        "file": r.file,
                        "code": r.code,
                        "field": r.field,
                        "message": r.message,
                    })).collect::<Vec<_>>(),
                })
            })
            .collect();
        let doc = json!({
            "schema": "openwiz.loop-github-actions-export.v1",
            "command": "export",
            "runner": "github-actions",
            "exit_code": code,
            "repo_dir": repo_dir_raw,
            "out": out,
            "workflows": entries,
        });
        writeln!(stdout, "{doc}")
    } else {
        github_actions_export_text(&items, repo_dir_raw, out, stdout, stderr)
    };
    if printed.is_err() { 1 } else { code }
}

fn verify_and_build_export(
    canonical_repo: &Path,
    wf_name: &str,
    content: &str,
    id: &str,
    file_rel: &str,
    starter: &str,
    harnesses: &BTreeMap<String, actions::HarnessRow>,
) -> Result<Exported, actions::Refusal> {
    let refuse = || {
        actions::Refusal::new(
            "actions-export",
            "workflow",
            "this workflow is not one these rules write for its loop file",
        )
    };
    let norm_rel = actions::normalize_repo_path(file_rel).ok_or_else(refuse)?;
    let source_path = canonical_repo.join(&norm_rel);
    let canon_source = fs::canonicalize(&source_path).map_err(|_| refuse())?;
    if !canon_source.starts_with(canonical_repo) {
        return Err(refuse());
    }
    let source_text = fs::read_to_string(&canon_source).map_err(|_| refuse())?;
    let read = loop_files::read_loop_path(&canon_source).map_err(|_| refuse())?;
    let loop_file = read.file.as_ref().ok_or_else(refuse)?;
    let loop_input = loop_plan::to_actions_loop(loop_file).ok_or_else(refuse)?;
    if loop_input.id != id {
        return Err(refuse());
    }
    actions::verify_export(wf_name, content, &loop_input, &norm_rel, starter, harnesses)?;
    let mut files = vec![(format!("{id}.md"), source_text)];
    if let Some(check) = loop_input.check {
        files.push((check.run, check.text));
    }
    Ok(Exported {
        loop_id: wf_name.to_owned(),
        name: wf_name.to_owned(),
        id: Some(id.to_owned()),
        files,
        binding: None,
        refusals: Vec::new(),
        unmapped: Vec::new(),
    })
}

fn github_actions_export_text(
    items: &[(String, Option<String>, Option<String>, Outcome)],
    repo_dir: &str,
    out: &str,
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> std::io::Result<()> {
    let done = items
        .iter()
        .filter(|(_, _, _, o)| o.result != "refused")
        .count();
    line(
        stdout,
        &format!(
            "Exported {done} of {} GitHub Actions workflows from {repo_dir} to {out}.",
            items.len()
        ),
    )?;
    for (wf_name, id, _, o) in items {
        let id = id.as_deref().unwrap_or("-");
        let files: Vec<String> = o
            .files
            .iter()
            .map(|f| PathBuf::from(out).join(f).display().to_string())
            .collect();
        line(
            stdout,
            &format!("  {wf_name} {id}: {} {}", o.result, files.join(" ")),
        )?;
        for r in &o.exported.refusals {
            line(stderr, &format!("{}: {}: {}", r.file, r.field, r.message))?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::DirBuilderExt;

    fn scratch(name: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!("openwiz-lc3-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        for dir in ["out/syn", "elsewhere"] {
            fs::DirBuilder::new()
                .recursive(true)
                .mode(0o700)
                .create(root.join(dir))
                .unwrap();
        }
        root
    }

    #[test]
    fn a_held_folder_keeps_the_check_inside_it_after_a_swap() {
        let root = scratch("swap");
        let Held::Folder(folder) = Folder::open(&root.join("out/syn")).unwrap() else {
            panic!("a real folder opens");
        };
        fs::rename(root.join("out/syn"), root.join("out/moved")).unwrap();
        std::os::unix::fs::symlink(root.join("elsewhere"), root.join("out/syn")).unwrap();
        let created = folder
            .entry("check")
            .and_then(|path| create_new(&path, "#!/bin/sh\nexit 0\n"));
        assert!(
            !root.join("elsewhere/check").exists(),
            "the check went through the link"
        );
        if cfg!(target_os = "linux") {
            created.unwrap();
            assert_eq!(
                fs::read_to_string(root.join("out/moved/check")).unwrap(),
                "#!/bin/sh\nexit 0\n"
            );
        } else {
            assert_eq!(created.unwrap_err().kind(), ErrorKind::Unsupported);
            assert!(!root.join("out/moved/check").exists());
        }
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_folder_is_never_opened_through_a_link() {
        let root = scratch("link");
        fs::remove_dir(root.join("out/syn")).unwrap();
        std::os::unix::fs::symlink(root.join("elsewhere"), root.join("out/syn")).unwrap();
        assert!(matches!(
            Folder::open(&root.join("out/syn")).unwrap(),
            Held::NotFolder
        ));
        fs::write(root.join("out/file"), "x").unwrap();
        assert!(matches!(
            Folder::open(&root.join("out/file")).unwrap(),
            Held::NotFolder
        ));
        assert!(matches!(
            Folder::open(&root.join("out/none")).unwrap(),
            Held::Missing
        ));
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_huge_sparse_collision_refuses_only_its_loop() {
        let root = scratch("sparse");
        let out = root.join("out");
        fs::File::create(out.join("a.md"))
            .unwrap()
            .set_len(1 << 30)
            .unwrap();
        let exported = |id: &str| Exported {
            loop_id: format!("loop_syn_{id}"),
            name: format!("Loop [wizloop:{id}]"),
            id: Some(id.into()),
            files: vec![(format!("{id}.md"), "---\nid: \"x\"\n---\nGo.\n".into())],
            binding: None,
            refusals: Vec::new(),
            unmapped: Vec::new(),
        };
        let a = write(&out, exported("a")).unwrap();
        assert_eq!(a.result, "refused");
        assert_eq!(a.exported.refusals[0].code, "export-exists");
        assert_eq!(fs::metadata(out.join("a.md")).unwrap().len(), 1 << 30);
        assert_eq!(write(&out, exported("b")).unwrap().result, "written");
        assert_eq!(
            fs::read_to_string(out.join("b.md")).unwrap(),
            "---\nid: \"x\"\n---\nGo.\n"
        );
        fs::remove_dir_all(&root).unwrap();
    }
}
