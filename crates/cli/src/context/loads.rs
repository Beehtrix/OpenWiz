use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::ErrorKind;
use std::path::{Component, Path, PathBuf};

use serde_json::Value;

use super::Context;
use super::estimate;
use super::report::{
    AgentEntry, AgentName, AgentState, AgentUnknown, ConfigFolder, Item, Kind, Loads, Origin,
    Tokens, TokensUnknown, Triggers, TriggersUnknown,
};

const CLAUDE_DESC_CHAR_CAP: usize = 1_536;
const CODEX_NAME_CHAR_CAP: usize = 64;
const CODEX_DEFAULT_DOC_MAX_BYTES: usize = 32 * 1024;
const MAX_IMPORT_HOPS: usize = 4;

pub fn agents(context: &Context) -> Vec<AgentEntry> {
    vec![load_claude(context), load_codex(context)]
}

fn unreadable(agent: AgentName) -> AgentEntry {
    AgentEntry {
        agent,
        state: AgentState::Unknown {
            reason: AgentUnknown::Unreadable,
        },
    }
}

fn finish_agent(agent: AgentName, config_folder: ConfigFolder, mut items: Vec<Item>) -> AgentEntry {
    items.sort_by(|a, b| {
        (a.kind, a.origin, a.name.as_bytes()).cmp(&(b.kind, b.origin, b.name.as_bytes()))
    });
    let totals = estimate::totals(&items);
    AgentEntry {
        agent,
        state: AgentState::Installed {
            config_folder,
            items,
            totals,
        },
    }
}

fn skill_item(name: String, origin: Origin, loads: Loads, tokens: Tokens) -> Item {
    Item {
        kind: Kind::Skill,
        name,
        origin,
        loads,
        tokens,
        triggers: Some(Triggers::Unknown {
            reason: TriggersUnknown::NotRead,
        }),
    }
}

fn doc_item(name: String, origin: Origin, loads: Loads, tokens: Tokens) -> Item {
    Item {
        kind: Kind::InstructionFile,
        name,
        origin,
        loads,
        tokens,
        triggers: None,
    }
}

fn server_item(name: String, origin: Origin) -> Item {
    Item {
        kind: Kind::ToolServer,
        name,
        origin,
        loads: Loads::Launch,
        tokens: Tokens::Unknown {
            reason: TokensUnknown::NotStarted,
        },
        triggers: None,
    }
}

fn resolve_config_dir(
    moved: &Option<PathBuf>,
    home: &Option<PathBuf>,
    default_subdir: &str,
) -> Result<(PathBuf, ConfigFolder), AgentState> {
    let (dir, kind) = match (moved, home) {
        (Some(dir), _) => (dir.clone(), ConfigFolder::Moved),
        (None, Some(home)) => (home.join(default_subdir), ConfigFolder::Default),
        (None, None) => return Err(AgentState::NotInstalled),
    };
    match fs::metadata(&dir) {
        Ok(meta) if meta.is_dir() && fs::read_dir(&dir).is_ok() => Ok((dir, kind)),
        Err(err) if err.kind() == ErrorKind::NotFound => Err(AgentState::NotInstalled),
        _ => Err(AgentState::Unknown {
            reason: AgentUnknown::Unreadable,
        }),
    }
}

fn dir_chain(root: &Path, cwd: &Path) -> Vec<PathBuf> {
    let Ok(rel) = cwd.strip_prefix(root) else {
        return vec![root.to_path_buf()];
    };
    let mut chain = vec![root.to_path_buf()];
    let mut cur = root.to_path_buf();
    for comp in rel.components() {
        if let Component::Normal(part) = comp {
            cur.push(part);
            chain.push(cur.clone());
        }
    }
    chain
}

fn rel_posix(base: &Path, target: &Path) -> Option<String> {
    let parts: Vec<String> = target
        .strip_prefix(base)
        .ok()?
        .components()
        .filter_map(|c| match c {
            Component::Normal(p) => Some(p.to_string_lossy().into_owned()),
            _ => None,
        })
        .collect();
    (!parts.is_empty()).then(|| parts.join("/"))
}

fn is_openwiz_skill(skill_dir: &Path) -> bool {
    fs::read(skill_dir.join(".openwiz-skill")).is_ok_and(|bytes| {
        bytes.len() == 63
            && bytes.starts_with(b"openwiz.skill-copy.v1\n")
            && bytes.ends_with(b"\n")
            && bytes[22..62]
                .iter()
                .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
    })
}

fn sanitize_name(raw: &str, fallback: &str, allow_item: bool) -> String {
    let max = if allow_item { 300 } else { 200 };
    let pick = |s: &str| {
        let cleaned: String = crate::clean(s.trim())
            .chars()
            .filter(|c| {
                c.is_ascii_alphanumeric()
                    || matches!(c, '.' | '_' | ':' | '-')
                    || (allow_item && matches!(c, '/' | ' '))
            })
            .take(max)
            .collect();
        let trimmed = if allow_item {
            cleaned.trim_start_matches('/')
        } else {
            cleaned.as_str()
        };
        let valid_first = trimmed
            .chars()
            .next()
            .is_some_and(|c| c.is_ascii_alphanumeric() || (allow_item && matches!(c, '.' | '_')));
        valid_first.then(|| trimmed.to_owned())
    };
    pick(raw)
        .or_else(|| pick(fallback))
        .unwrap_or_else(|| if allow_item { "item" } else { "skill" }.to_owned())
}

#[derive(Default)]
struct Frontmatter {
    name: Option<String>,
    description: Option<String>,
    when_to_use: Option<String>,
    disable_model_invocation: bool,
    has_paths: bool,
}

fn parse_frontmatter(text: &str) -> Frontmatter {
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let mut lines = text.lines();
    if lines.next().map(str::trim_end) != Some("---") {
        return Frontmatter::default();
    }
    let mut body = Vec::new();
    let mut closed = false;
    for line in lines {
        if matches!(line.trim_end(), "---" | "...") {
            closed = true;
            break;
        }
        body.push(line);
    }
    if !closed {
        return Frontmatter::default();
    }

    let mut fields: BTreeMap<String, String> = BTreeMap::new();
    let mut has_paths = false;
    let mut i = 0;
    while i < body.len() {
        let line = body[i];
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') || line.starts_with([' ', '\t']) {
            i += 1;
            continue;
        }
        let Some((raw_key, raw_val)) = line.split_once(':') else {
            i += 1;
            continue;
        };
        let (key, val) = (raw_key.trim(), raw_val.trim());
        if key == "paths" {
            let mut found = !val.is_empty() && !matches!(val, "[]" | "null" | "~");
            let mut j = i + 1;
            while j < body.len() && (body[j].starts_with([' ', '\t']) || body[j].trim().is_empty())
            {
                let sub = body[j].trim();
                if !sub.is_empty() && !sub.starts_with('#') {
                    found = true;
                }
                j += 1;
            }
            has_paths |= found;
            i = j;
            continue;
        }
        let parsed = if matches!(val, "|" | "|-" | "|+" | ">" | ">-" | ">+") {
            let folded = val.starts_with('>');
            let (mut block, mut j, mut indent) = (Vec::new(), i + 1, None);
            while j < body.len() {
                let next = body[j];
                if next.trim().is_empty() {
                    block.push("");
                    j += 1;
                    continue;
                }
                let spaces = next.bytes().take_while(|&b| b == b' ').count();
                if spaces == 0 {
                    break;
                }
                let cut = (*indent.get_or_insert(spaces)).min(spaces);
                block.push(&next[cut..]);
                j += 1;
            }
            i = j;
            while block.last() == Some(&"") {
                block.pop();
            }
            block.join(if folded { " " } else { "\n" })
        } else {
            let mut combined = unquote_yaml(val);
            let mut j = i + 1;
            if val.is_empty() || (!val.starts_with('"') && !val.starts_with('\'')) {
                while j < body.len() && body[j].starts_with([' ', '\t']) {
                    let sub = body[j].trim();
                    if !sub.is_empty() && !sub.starts_with('#') {
                        if !combined.is_empty() {
                            combined.push(' ');
                        }
                        combined.push_str(sub);
                    }
                    j += 1;
                }
            }
            i = j;
            combined
        };
        fields.insert(key.to_owned(), parsed);
    }

    Frontmatter {
        name: fields.remove("name").filter(|s| !s.is_empty()),
        description: fields.remove("description"),
        when_to_use: fields.remove("when_to_use").filter(|s| !s.is_empty()),
        disable_model_invocation: fields
            .get("disable-model-invocation")
            .is_some_and(|v| v.eq_ignore_ascii_case("true")),
        has_paths,
    }
}

fn unquote_yaml(val: &str) -> String {
    if val.len() >= 2 && val.starts_with('\'') && val.ends_with('\'') {
        return val[1..val.len() - 1].replace("''", "'");
    }
    if val.len() >= 2 && val.starts_with('"') && val.ends_with('"') {
        if let Ok(parsed) = serde_json::from_str::<String>(val) {
            return parsed;
        }
        return val[1..val.len() - 1].to_owned();
    }
    val.to_owned()
}

fn read_json_object(path: &Path) -> Result<Option<serde_json::Map<String, Value>>, ()> {
    match fs::read_to_string(path) {
        Ok(text) => match serde_json::from_str::<Value>(&text) {
            Ok(Value::Object(map)) => Ok(Some(map)),
            _ => Err(()),
        },
        Err(err) if err.kind() == ErrorKind::NotFound => Ok(None),
        Err(_) => Err(()),
    }
}

fn list_skill_dirs(skills_root: &Path, skip_hidden: bool) -> Result<Vec<(String, PathBuf)>, ()> {
    let entries = match fs::read_dir(skills_root) {
        Ok(entries) => entries,
        Err(err) if err.kind() == ErrorKind::NotFound => return Ok(Vec::new()),
        Err(_) => return Err(()),
    };
    let mut dirs = Vec::new();
    for entry in entries.flatten() {
        let path = entry.path();
        let Some(folder) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if !path.is_dir() || (skip_hidden && folder.starts_with('.')) {
            continue;
        }
        if fs::symlink_metadata(path.join("SKILL.md")).is_ok() {
            dirs.push((folder.to_owned(), path));
        }
    }
    dirs.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(dirs)
}

fn collect_md_files(dir: &Path, out: &mut Vec<PathBuf>) -> Result<(), ()> {
    let entries = match fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(err) if err.kind() == ErrorKind::NotFound => return Ok(()),
        Err(_) => return Err(()),
    };
    let mut paths: Vec<PathBuf> = entries.flatten().map(|e| e.path()).collect();
    paths.sort();
    for path in paths {
        if path.is_dir() {
            collect_md_files(&path, out)?;
        } else if path.extension().and_then(|e| e.to_str()) == Some("md") {
            out.push(path);
        }
    }
    Ok(())
}

fn extract_at_imports(text: &str) -> Vec<String> {
    let mut found = Vec::new();
    let mut in_fence = false;
    for line in text.lines() {
        let trimmed = line.trim_start();
        if trimmed.starts_with("```") || trimmed.starts_with("~~~") {
            in_fence = !in_fence;
            continue;
        }
        if in_fence {
            continue;
        }
        let bytes = line.as_bytes();
        let (mut i, mut in_code) = (0, false);
        while i < bytes.len() {
            if bytes[i] == b'`' {
                in_code = !in_code;
                i += 1;
                continue;
            }
            if !in_code
                && bytes[i] == b'@'
                && (i == 0
                    || bytes[i - 1].is_ascii_whitespace()
                    || matches!(bytes[i - 1], b'(' | b'['))
            {
                let start = i + 1;
                let mut end = start;
                while end < bytes.len()
                    && !bytes[end].is_ascii_whitespace()
                    && !matches!(bytes[end], b')' | b']' | b'`' | b'"' | b'\'')
                {
                    end += 1;
                }
                let raw = line[start..end].trim_end_matches([',', ';', ':']);
                if !raw.is_empty() && !raw.starts_with('@') {
                    found.push(raw.to_owned());
                }
                i = end;
                continue;
            }
            i += 1;
        }
    }
    found
}

fn resolve_import(importer: &Path, raw: &str, home: Option<&Path>) -> Option<PathBuf> {
    let candidate = |token: &str| -> Option<PathBuf> {
        if let Some(rest) = token.strip_prefix("~/") {
            home.map(|h| h.join(rest))
        } else if Path::new(token).is_absolute() {
            Some(PathBuf::from(token))
        } else {
            importer.parent().map(|p| p.join(token))
        }
    };
    for token in [raw, raw.trim_end_matches('.')] {
        if token.is_empty() {
            continue;
        }
        let path = candidate(token)?;
        if fs::metadata(&path).is_ok_and(|m| m.is_file()) {
            return Some(path);
        }
    }
    None
}

fn load_claude(context: &Context) -> AgentEntry {
    let (config_dir, config_folder) =
        match resolve_config_dir(&context.claude_config_dir, &context.home, ".claude") {
            Ok(found) => found,
            Err(state) => {
                return AgentEntry {
                    agent: AgentName::ClaudeCode,
                    state,
                };
            }
        };

    let mut skill_overrides: BTreeMap<String, String> = BTreeMap::new();
    let mut enabled_plugins: BTreeMap<String, bool> = BTreeMap::new();
    for settings_path in [
        config_dir.join("settings.json"),
        context.root.join(".claude/settings.json"),
        context.root.join(".claude/settings.local.json"),
    ] {
        let map = match read_json_object(&settings_path) {
            Ok(Some(map)) => map,
            Ok(None) => continue,
            Err(()) => return unreadable(AgentName::ClaudeCode),
        };
        if let Some(Value::Object(overrides)) = map.get("skillOverrides") {
            for (k, v) in overrides {
                if let Some(s) = v.as_str() {
                    skill_overrides.insert(k.clone(), s.to_owned());
                }
            }
        }
        if let Some(Value::Object(plugins)) = map.get("enabledPlugins") {
            for (k, v) in plugins {
                if let Some(b) = v.as_bool() {
                    enabled_plugins.insert(k.clone(), b);
                }
            }
        }
    }

    let mut skills_map: BTreeMap<(Origin, String), Item> = BTreeMap::new();
    let mut add_claude_skill =
        |folder: &str, skill_dir: &Path, natural_origin: Origin, plugin_prefix: Option<&str>| {
            let origin = if is_openwiz_skill(skill_dir) {
                Origin::Openwiz
            } else {
                natural_origin
            };
            let Ok(raw_bytes) = fs::read(skill_dir.join("SKILL.md")) else {
                let raw_name = match plugin_prefix {
                    Some(p) => format!("{p}:{folder}"),
                    None => folder.to_owned(),
                };
                let name = sanitize_name(&raw_name, folder, false);
                skills_map.insert(
                    (origin, name.clone()),
                    skill_item(
                        name,
                        origin,
                        Loads::Launch,
                        Tokens::Unknown {
                            reason: TokensUnknown::Unreadable,
                        },
                    ),
                );
                return;
            };
            let fm = parse_frontmatter(&String::from_utf8_lossy(&raw_bytes));
            let base_name = fm.name.as_deref().unwrap_or(folder);
            let raw_name = match plugin_prefix {
                Some(p) if !base_name.starts_with(&format!("{p}:")) => format!("{p}:{base_name}"),
                _ => base_name.to_owned(),
            };
            let name = sanitize_name(&raw_name, folder, false);
            let override_val = if natural_origin == Origin::Plugin {
                None
            } else {
                skill_overrides.get(&name).map(String::as_str)
            };
            if override_val == Some("off") {
                return;
            }
            let (loads, tokens) =
                if override_val == Some("user-invocable-only") || fm.disable_model_invocation {
                    (Loads::OnDemand, estimate::tokens(&raw_bytes))
                } else if override_val == Some("name-only") {
                    (Loads::Launch, estimate::tokens(name.as_bytes()))
                } else {
                    let desc = match (
                        fm.description
                            .as_deref()
                            .map(str::trim)
                            .filter(|s| !s.is_empty()),
                        fm.when_to_use
                            .as_deref()
                            .map(str::trim)
                            .filter(|s| !s.is_empty()),
                    ) {
                        (Some(d), Some(w)) => format!("{d} {w}"),
                        (Some(d), None) => d.to_owned(),
                        (None, Some(w)) => w.to_owned(),
                        (None, None) => String::new(),
                    };
                    let capped: String = desc.chars().take(CLAUDE_DESC_CHAR_CAP).collect();
                    let mut combined = Vec::with_capacity(name.len() + capped.len());
                    combined.extend_from_slice(name.as_bytes());
                    combined.extend_from_slice(capped.as_bytes());
                    (Loads::Launch, estimate::tokens(&combined))
                };
            skills_map.insert(
                (origin, name.clone()),
                skill_item(name, origin, loads, tokens),
            );
        };

    let Ok(user_skills) = list_skill_dirs(&config_dir.join("skills"), false) else {
        return unreadable(AgentName::ClaudeCode);
    };
    for (folder, dir) in user_skills {
        add_claude_skill(&folder, &dir, Origin::User, None);
    }
    let chain = dir_chain(&context.root, &context.cwd);
    for ancestor in &chain {
        let Ok(project_skills) = list_skill_dirs(&ancestor.join(".claude/skills"), false) else {
            return unreadable(AgentName::ClaudeCode);
        };
        for (folder, dir) in project_skills {
            add_claude_skill(&folder, &dir, Origin::Project, None);
        }
    }
    if enabled_plugins.values().any(|&on| on) {
        let installed = match read_json_object(&config_dir.join("plugins/installed_plugins.json")) {
            Ok(Some(map)) => map,
            Ok(None) => serde_json::Map::new(),
            Err(()) => return unreadable(AgentName::ClaudeCode),
        };
        if let Some(Value::Object(plugins)) = installed.get("plugins") {
            for (plugin_key, enabled) in &enabled_plugins {
                if !enabled {
                    continue;
                }
                let Some(plugin_short) = plugin_key.split('@').next().filter(|s| !s.is_empty())
                else {
                    continue;
                };
                let install_path = match plugins.get(plugin_key) {
                    Some(Value::Array(list)) => list
                        .iter()
                        .find(|v| {
                            v.get("projectPath")
                                .and_then(Value::as_str)
                                .is_some_and(|p| Path::new(p) == context.root)
                        })
                        .or_else(|| list.first())
                        .and_then(|v| v.get("installPath"))
                        .and_then(Value::as_str),
                    Some(Value::Object(obj)) => obj.get("installPath").and_then(Value::as_str),
                    _ => None,
                };
                if let Some(path) = install_path {
                    let root_dir = expand_tilde(path, context.home.as_deref());
                    let Ok(plugin_skills) = list_skill_dirs(&root_dir.join("skills"), false) else {
                        return unreadable(AgentName::ClaudeCode);
                    };
                    for (folder, dir) in plugin_skills {
                        add_claude_skill(&folder, &dir, Origin::Plugin, Some(plugin_short));
                    }
                }
            }
        }
    }

    let mut items: Vec<Item> = skills_map.into_values().collect();
    let mut visited_files: BTreeSet<PathBuf> = BTreeSet::new();
    let mut pending_imports: Vec<(PathBuf, Origin, usize)> = Vec::new();
    let mut seen_instructions: BTreeSet<(Origin, String)> = BTreeSet::new();

    let mut add_instruction =
        |file: PathBuf,
         origin: Origin,
         check_paths_fm: bool,
         depth: usize,
         imports: &mut Vec<(PathBuf, Origin, usize)>| {
            if fs::symlink_metadata(&file).is_err_and(|e| e.kind() == ErrorKind::NotFound) {
                return;
            }
            let canon = fs::canonicalize(&file).unwrap_or_else(|_| file.clone());
            if !visited_files.insert(canon) {
                return;
            }
            let base = if origin == Origin::User {
                &config_dir
            } else {
                &context.root
            };
            let raw_name = rel_posix(base, &file).unwrap_or_else(|| {
                file.file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_else(|| "instruction.md".to_owned())
            });
            let name = sanitize_name(&raw_name, "instruction.md", true);
            if !seen_instructions.insert((origin, name.clone())) {
                return;
            }
            let Ok(bytes) = fs::read(&file) else {
                items.push(doc_item(
                    name,
                    origin,
                    Loads::Launch,
                    Tokens::Unknown {
                        reason: TokensUnknown::Unreadable,
                    },
                ));
                return;
            };
            let text = String::from_utf8_lossy(&bytes);
            let loads = if check_paths_fm && parse_frontmatter(&text).has_paths {
                Loads::OnDemand
            } else {
                Loads::Launch
            };
            if loads == Loads::Launch && depth < MAX_IMPORT_HOPS {
                for raw in extract_at_imports(&text) {
                    if let Some(target) = resolve_import(&file, &raw, context.home.as_deref()) {
                        imports.push((target, origin, depth + 1));
                    }
                }
            }
            items.push(doc_item(name, origin, loads, estimate::tokens(&bytes)));
        };

    add_instruction(
        config_dir.join("CLAUDE.md"),
        Origin::User,
        false,
        0,
        &mut pending_imports,
    );
    let mut user_rules = Vec::new();
    if collect_md_files(&config_dir.join("rules"), &mut user_rules).is_err() {
        return unreadable(AgentName::ClaudeCode);
    }
    for rule in user_rules {
        add_instruction(rule, Origin::User, true, 0, &mut pending_imports);
    }
    for ancestor in &chain {
        for name in ["CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md"] {
            add_instruction(
                ancestor.join(name),
                Origin::Project,
                false,
                0,
                &mut pending_imports,
            );
        }
        let mut project_rules = Vec::new();
        if collect_md_files(&ancestor.join(".claude/rules"), &mut project_rules).is_err() {
            return unreadable(AgentName::ClaudeCode);
        }
        for rule in project_rules {
            add_instruction(rule, Origin::Project, true, 0, &mut pending_imports);
        }
    }
    let mut idx = 0;
    while idx < pending_imports.len() {
        let (target, origin, depth) = pending_imports[idx].clone();
        idx += 1;
        add_instruction(target, origin, false, depth, &mut pending_imports);
    }

    let mut servers: BTreeSet<(Origin, String)> = BTreeSet::new();
    match read_json_object(&context.root.join(".mcp.json")) {
        Ok(Some(map)) => {
            if let Some(Value::Object(mcp)) = map.get("mcpServers") {
                for key in mcp.keys() {
                    servers.insert((Origin::Project, sanitize_name(key, "server", true)));
                }
            }
        }
        Ok(None) => {}
        Err(()) => return unreadable(AgentName::ClaudeCode),
    }

    let claude_json = if config_folder == ConfigFolder::Moved {
        Some(config_dir.join(".claude.json"))
    } else {
        context.home.as_ref().map(|h| h.join(".claude.json"))
    };
    if let Some(path) = claude_json {
        match read_json_object(&path) {
            Ok(Some(map)) => {
                if let Some(Value::Object(mcp)) = map.get("mcpServers") {
                    for key in mcp.keys() {
                        servers.insert((Origin::User, sanitize_name(key, "server", true)));
                    }
                }
                if let Some(Value::Object(projects)) = map.get("projects") {
                    for (project_key, val) in projects {
                        if same_path(Path::new(project_key), &context.root)
                            && let Some(Value::Object(mcp)) =
                                val.as_object().and_then(|o| o.get("mcpServers"))
                        {
                            for key in mcp.keys() {
                                servers
                                    .insert((Origin::Project, sanitize_name(key, "server", true)));
                            }
                        }
                    }
                }
            }
            Ok(None) => {}
            Err(()) => return unreadable(AgentName::ClaudeCode),
        }
    }

    for (origin, name) in servers {
        items.push(server_item(name, origin));
    }
    finish_agent(AgentName::ClaudeCode, config_folder, items)
}

#[derive(Default)]
struct CodexSkillRule {
    name: Option<String>,
    path: Option<String>,
    enabled: Option<bool>,
}

#[derive(Default)]
struct CodexConfig {
    project_doc_max_bytes: Option<usize>,
    project_doc_fallback_filenames: Option<Vec<String>>,
    skills_config: Vec<CodexSkillRule>,
    mcp_servers: BTreeSet<String>,
    trusted_projects: BTreeSet<String>,
}

fn strip_toml_comment(line: &str) -> &str {
    let (mut in_double, mut in_single, mut escaped) = (false, false, false);
    for (i, ch) in line.char_indices() {
        if escaped {
            escaped = false;
            continue;
        }
        match ch {
            '\\' if in_double => escaped = true,
            '"' if !in_single => in_double = !in_double,
            '\'' if !in_double => in_single = !in_single,
            '#' if !in_double && !in_single => return &line[..i],
            _ => {}
        }
    }
    line
}

fn split_toml_path(header: &str) -> Vec<String> {
    let (mut parts, mut cur) = (Vec::new(), String::new());
    let mut chars = header.trim().chars();
    let (mut in_double, mut in_single) = (false, false);
    while let Some(c) = chars.next() {
        if in_double {
            if c == '\\' {
                if let Some(esc) = chars.next() {
                    cur.push(match esc {
                        'n' => '\n',
                        't' => '\t',
                        'r' => '\r',
                        other => other,
                    });
                }
            } else if c == '"' {
                in_double = false;
            } else {
                cur.push(c);
            }
        } else if in_single {
            if c == '\'' {
                in_single = false;
            } else {
                cur.push(c);
            }
        } else {
            match c {
                '"' => in_double = true,
                '\'' => in_single = true,
                '.' => {
                    parts.push(cur.trim().to_owned());
                    cur.clear();
                }
                _ => cur.push(c),
            }
        }
    }
    if !cur.trim().is_empty() || !parts.is_empty() {
        parts.push(cur.trim().to_owned());
    }
    parts
}

fn parse_toml_string(val: &str) -> Option<String> {
    let v = val.trim();
    if v.len() >= 2 && v.starts_with('\'') && v.ends_with('\'') {
        return Some(v[1..v.len() - 1].to_owned());
    }
    if v.len() >= 2 && v.starts_with('"') && v.ends_with('"') {
        return serde_json::from_str::<String>(v).ok();
    }
    None
}

fn parse_toml_string_array(raw: &str) -> Option<Vec<String>> {
    let inner = raw.trim().strip_prefix('[')?.strip_suffix(']')?;
    let (mut items, mut cur) = (Vec::new(), String::new());
    let (mut in_double, mut in_single, mut escaped) = (false, false, false);
    for ch in inner.chars() {
        if escaped {
            cur.push(ch);
            escaped = false;
            continue;
        }
        match ch {
            '\\' if in_double => {
                cur.push(ch);
                escaped = true;
            }
            '"' if !in_single => {
                in_double = !in_double;
                cur.push(ch);
            }
            '\'' if !in_double => {
                in_single = !in_single;
                cur.push(ch);
            }
            ',' if !in_double && !in_single => {
                if !cur.trim().is_empty() {
                    items.push(parse_toml_string(&cur)?);
                }
                cur.clear();
            }
            _ => cur.push(ch),
        }
    }
    if !cur.trim().is_empty() {
        items.push(parse_toml_string(&cur)?);
    }
    Some(items)
}

fn parse_codex_config(path: &Path) -> Result<Option<CodexConfig>, ()> {
    let text = match fs::read_to_string(path) {
        Ok(t) => t,
        Err(err) if err.kind() == ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(()),
    };
    let mut cfg = CodexConfig::default();
    let (mut section, mut in_skills_array) = (Vec::new(), false);
    let lines: Vec<&str> = text.lines().collect();
    let mut i = 0;
    while i < lines.len() {
        let line = strip_toml_comment(lines[i]).trim();
        i += 1;
        if line.is_empty() {
            continue;
        }
        if line.starts_with("[[") && line.ends_with("]]") {
            section = split_toml_path(&line[2..line.len() - 2]);
            in_skills_array = section == ["skills", "config"];
            if in_skills_array {
                cfg.skills_config.push(CodexSkillRule::default());
            }
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') {
            section = split_toml_path(&line[1..line.len() - 1]);
            in_skills_array = false;
            if section.len() >= 2 && section[0] == "mcp_servers" && !section[1].is_empty() {
                cfg.mcp_servers.insert(section[1].clone());
            }
            continue;
        }
        let Some((raw_key, raw_val)) = line.split_once('=') else {
            continue;
        };
        let key = raw_key.trim();
        let mut val = raw_val.trim().to_owned();
        if val.starts_with('[') && !val.ends_with(']') {
            while i < lines.len() && !val.trim_end().ends_with(']') {
                let next = strip_toml_comment(lines[i]).trim();
                i += 1;
                if !next.is_empty() {
                    val.push(' ');
                    val.push_str(next);
                }
            }
        }
        if section.is_empty() {
            if key == "project_doc_max_bytes" {
                if let Ok(n) = val.replace('_', "").parse::<usize>() {
                    cfg.project_doc_max_bytes = Some(n);
                }
            } else if key == "project_doc_fallback_filenames"
                && let Some(arr) = parse_toml_string_array(&val)
            {
                cfg.project_doc_fallback_filenames = Some(arr);
            }
        } else if in_skills_array {
            if let Some(rule) = cfg.skills_config.last_mut() {
                match key {
                    "name" => rule.name = parse_toml_string(&val),
                    "path" => rule.path = parse_toml_string(&val),
                    "enabled" if val == "true" => rule.enabled = Some(true),
                    "enabled" if val == "false" => rule.enabled = Some(false),
                    _ => {}
                }
            }
        } else if section.len() == 2
            && section[0] == "projects"
            && key == "trust_level"
            && parse_toml_string(&val).as_deref() == Some("trusted")
        {
            cfg.trusted_projects.insert(section[1].clone());
        }
    }
    Ok(Some(cfg))
}

fn expand_tilde(raw: &str, home: Option<&Path>) -> PathBuf {
    raw.strip_prefix("~/")
        .and_then(|rest| home.map(|h| h.join(rest)))
        .unwrap_or_else(|| PathBuf::from(raw))
}

fn same_path(a: &Path, b: &Path) -> bool {
    a == b
        || match (fs::canonicalize(a), fs::canonicalize(b)) {
            (Ok(ca), Ok(cb)) => ca == cb,
            _ => false,
        }
}

fn codex_skill_disabled(
    rules: &[CodexSkillRule],
    name: &str,
    skill_dir: &Path,
    home: Option<&Path>,
) -> bool {
    let skill_md = skill_dir.join("SKILL.md");
    let mut enabled = true;
    for rule in rules {
        let hit = rule.name.as_deref() == Some(name)
            || rule.path.as_deref().is_some_and(|raw| {
                let p = expand_tilde(raw, home);
                same_path(&p, skill_dir) || same_path(&p, &skill_md)
            });
        if hit && let Some(flag) = rule.enabled {
            enabled = flag;
        }
    }
    !enabled
}

fn load_codex(context: &Context) -> AgentEntry {
    let (config_dir, config_folder) =
        match resolve_config_dir(&context.codex_home, &context.home, ".codex") {
            Ok(found) => found,
            Err(state) => {
                return AgentEntry {
                    agent: AgentName::Codex,
                    state,
                };
            }
        };

    let Ok(user_cfg) = parse_codex_config(&config_dir.join("config.toml")) else {
        return unreadable(AgentName::Codex);
    };
    let user_cfg = user_cfg.unwrap_or_default();
    let project_trusted = user_cfg.trusted_projects.iter().any(|p| {
        let trimmed = p.trim_end_matches('/');
        same_path(
            if trimmed.is_empty() {
                Path::new("/")
            } else {
                Path::new(trimmed)
            },
            &context.root,
        )
    });
    let project_cfg = if project_trusted {
        match parse_codex_config(&context.root.join(".codex/config.toml")) {
            Ok(cfg) => cfg.unwrap_or_default(),
            Err(()) => return unreadable(AgentName::Codex),
        }
    } else {
        CodexConfig::default()
    };

    let doc_max_bytes = project_cfg
        .project_doc_max_bytes
        .or(user_cfg.project_doc_max_bytes)
        .unwrap_or(CODEX_DEFAULT_DOC_MAX_BYTES);
    let fallback_names = project_cfg
        .project_doc_fallback_filenames
        .or(user_cfg.project_doc_fallback_filenames)
        .unwrap_or_default();

    let mut skills_map: BTreeMap<(Origin, String), Item> = BTreeMap::new();
    let mut add_codex_skill = |folder: &str, skill_dir: &Path, natural_origin: Origin| {
        let origin = if is_openwiz_skill(skill_dir) {
            Origin::Openwiz
        } else {
            natural_origin
        };
        let Ok(raw_bytes) = fs::read(skill_dir.join("SKILL.md")) else {
            let capped: String = folder.chars().take(CODEX_NAME_CHAR_CAP).collect();
            let name = sanitize_name(&capped, folder, false);
            if !codex_skill_disabled(
                &user_cfg.skills_config,
                &name,
                skill_dir,
                context.home.as_deref(),
            ) {
                skills_map.insert(
                    (origin, name.clone()),
                    skill_item(
                        name,
                        origin,
                        Loads::Launch,
                        Tokens::Unknown {
                            reason: TokensUnknown::Unreadable,
                        },
                    ),
                );
            }
            return;
        };
        let fm = parse_frontmatter(&String::from_utf8_lossy(&raw_bytes));
        let capped: String = fm
            .name
            .as_deref()
            .unwrap_or(folder)
            .chars()
            .take(CODEX_NAME_CHAR_CAP)
            .collect();
        let name = sanitize_name(&capped, folder, false);
        if codex_skill_disabled(
            &user_cfg.skills_config,
            &name,
            skill_dir,
            context.home.as_deref(),
        ) {
            return;
        }
        let desc = fm
            .description
            .as_deref()
            .map(|d| d.split_whitespace().collect::<Vec<_>>().join(" "))
            .unwrap_or_default();
        let mut combined = Vec::with_capacity(name.len() + desc.len());
        combined.extend_from_slice(name.as_bytes());
        combined.extend_from_slice(desc.as_bytes());
        skills_map.insert(
            (origin, name.clone()),
            skill_item(name, origin, Loads::Launch, estimate::tokens(&combined)),
        );
    };

    let Ok(codex_skills) = list_skill_dirs(&config_dir.join("skills"), true) else {
        return unreadable(AgentName::Codex);
    };
    for (folder, dir) in codex_skills {
        add_codex_skill(&folder, &dir, Origin::User);
    }
    if let Some(home) = &context.home {
        let Ok(agent_skills) = list_skill_dirs(&home.join(".agents/skills"), true) else {
            return unreadable(AgentName::Codex);
        };
        for (folder, dir) in agent_skills {
            add_codex_skill(&folder, &dir, Origin::User);
        }
    }
    let chain = dir_chain(&context.root, &context.cwd);
    for ancestor in &chain {
        let Ok(project_agent_skills) = list_skill_dirs(&ancestor.join(".agents/skills"), true)
        else {
            return unreadable(AgentName::Codex);
        };
        for (folder, dir) in project_agent_skills {
            add_codex_skill(&folder, &dir, Origin::Project);
        }
    }
    if project_trusted {
        let Ok(project_codex_skills) = list_skill_dirs(&context.root.join(".codex/skills"), true)
        else {
            return unreadable(AgentName::Codex);
        };
        for (folder, dir) in project_codex_skills {
            add_codex_skill(&folder, &dir, Origin::Project);
        }
    }

    let mut items: Vec<Item> = skills_map.into_values().collect();
    for candidate in ["AGENTS.override.md", "AGENTS.md"] {
        match fs::read(config_dir.join(candidate)) {
            Ok(bytes) if !bytes.is_empty() => {
                items.push(doc_item(
                    candidate.to_owned(),
                    Origin::User,
                    Loads::Launch,
                    estimate::tokens(&bytes),
                ));
                break;
            }
            Ok(_) => continue,
            Err(err) if err.kind() == ErrorKind::NotFound => continue,
            Err(_) => {
                items.push(doc_item(
                    candidate.to_owned(),
                    Origin::User,
                    Loads::Launch,
                    Tokens::Unknown {
                        reason: TokensUnknown::Unreadable,
                    },
                ));
                break;
            }
        }
    }

    let mut remaining = doc_max_bytes;
    let mut project_candidates: Vec<&str> = vec!["AGENTS.override.md", "AGENTS.md"];
    project_candidates.extend(fallback_names.iter().map(String::as_str));
    for ancestor in &chain {
        if remaining == 0 {
            break;
        }
        for candidate in &project_candidates {
            let file = ancestor.join(candidate);
            let name = rel_posix(&context.root, &file)
                .map(|r| sanitize_name(&r, candidate, true))
                .unwrap_or_else(|| sanitize_name(candidate, "AGENTS.md", true));
            match fs::read(&file) {
                Ok(bytes) if !bytes.is_empty() => {
                    let take = bytes.len().min(remaining);
                    remaining -= take;
                    items.push(doc_item(
                        name,
                        Origin::Project,
                        Loads::Launch,
                        estimate::tokens(&bytes[..take]),
                    ));
                    break;
                }
                Ok(_) => continue,
                Err(err) if err.kind() == ErrorKind::NotFound => continue,
                Err(_) => {
                    items.push(doc_item(
                        name,
                        Origin::Project,
                        Loads::Launch,
                        Tokens::Unknown {
                            reason: TokensUnknown::Unreadable,
                        },
                    ));
                    break;
                }
            }
        }
    }

    for (servers, origin) in [
        (&user_cfg.mcp_servers, Origin::User),
        (&project_cfg.mcp_servers, Origin::Project),
    ] {
        for server in servers {
            items.push(server_item(sanitize_name(server, "server", true), origin));
        }
    }
    finish_agent(AgentName::Codex, config_folder, items)
}
