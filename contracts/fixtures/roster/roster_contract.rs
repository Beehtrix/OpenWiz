use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};

use serde_json::{Value, json};

use super::ROOT;

const HEADER: [&str; 5] = ["Name", "Kind", "Driver", "Roles", "Writes as"];
const KINDS: [&str; 3] = ["harness", "host", "bot"];
const ROLES: [&str; 4] = ["orchestrator", "builder", "reviewer", "helper"];
const CASES: [&str; 10] = [
    "mixed",
    "namespaced",
    "long-model",
    "role-not-allowed",
    "other-user",
    "starting",
    "no-roster",
    "full",
    "all-full",
    "full-then-failed",
];
const CODES: [&str; 16] = [
    "heading-form",
    "headings",
    "no-table",
    "header",
    "empty",
    "cells",
    "name",
    "duplicate-name",
    "kind",
    "driver",
    "no-role",
    "role",
    "repeated-role",
    "writes-as",
    "person",
    "label",
];

fn dir() -> PathBuf {
    Path::new(ROOT).join("contracts/fixtures/roster")
}

fn text(rel: &str) -> String {
    let path = dir().join(rel);
    fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
}

fn load(rel: &str) -> Value {
    serde_json::from_str(&text(rel)).unwrap_or_else(|e| panic!("{rel}: {e}"))
}

fn listing(rel: &str) -> BTreeSet<String> {
    match fs::read_dir(dir().join(rel)) {
        Ok(entries) => entries
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .collect(),
        Err(_) => BTreeSet::new(),
    }
}

#[derive(Debug)]
struct Entry {
    name: String,
    kind: String,
    driver: String,
    roles: Vec<String>,
    person: String,
}

impl Entry {
    fn label(&self) -> String {
        format!("{} via {}", self.name, self.person)
    }

    fn to_json(&self) -> Value {
        json!({
            "name": self.name,
            "kind": self.kind,
            "driver": self.driver,
            "roles": self.roles,
            "writes_as": format!("{}'s App", self.person),
            "label": self.label(),
        })
    }
}

fn cells(line: &str) -> Option<Vec<String>> {
    let line = line.trim();
    let inner = line.strip_prefix('|')?.strip_suffix('|')?;
    Some(inner.split('|').map(|c| c.trim().to_owned()).collect())
}

fn names_roster(line: &str) -> bool {
    let line = line.trim();
    let level = line.chars().take_while(|c| *c == '#').count();
    let rest = &line[level..];
    (1..=6).contains(&level)
        && (rest.is_empty() || rest.starts_with([' ', '\t']))
        && rest
            .trim()
            .trim_end_matches('#')
            .trim()
            .eq_ignore_ascii_case("roster")
}

fn is_heading(line: &str) -> bool {
    line.starts_with("# ") || line.starts_with("## ")
}

fn word_ok(s: &str, max: usize, ok: impl Fn(char) -> bool, sep: char) -> bool {
    let b = s.as_bytes();
    !s.is_empty()
        && s.len() <= max
        && s.chars().all(|c| ok(c) || c == sep)
        && b[0] as char != sep
        && b[b.len() - 1] as char != sep
        && !s.contains(&format!("{sep}{sep}"))
}

fn name_ok(s: &str) -> bool {
    let first_last = |c: Option<char>| c.is_some_and(|c| c.is_ascii_alphanumeric());
    word_ok(
        s,
        40,
        |c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'),
        ' ',
    ) && first_last(s.chars().next())
        && first_last(s.chars().last())
}

fn driver_ok(s: &str) -> bool {
    word_ok(s, 40, |c| c.is_ascii_lowercase() || c.is_ascii_digit(), '-')
}

fn login_ok(s: &str) -> bool {
    word_ok(s, 39, |c| c.is_ascii_alphanumeric(), '-')
}

fn read(fleet: &str) -> Result<Option<Vec<Entry>>, String> {
    let lines: Vec<&str> = fleet.lines().map(str::trim_end).collect();
    let underlined = |i: usize| {
        lines[i].trim().eq_ignore_ascii_case("roster")
            && lines.get(i + 1).is_some_and(|u| {
                let u = u.trim();
                !u.is_empty() && (u.chars().all(|c| c == '=') || u.chars().all(|c| c == '-'))
            })
    };
    if let Some(odd) = (0..lines.len())
        .find(|&i| (lines[i] != "## Roster" && names_roster(lines[i])) || underlined(i))
        .map(|i| lines[i])
    {
        return Err(format!(
            "Roster refused: the Roster heading must be exactly ## Roster: {odd}"
        ));
    }
    let at: Vec<usize> = (0..lines.len())
        .filter(|&i| lines[i] == "## Roster")
        .collect();
    if at.len() > 1 {
        return Err("Roster refused: more than one ## Roster heading".into());
    }
    let Some(&start) = at.first() else {
        return Ok(None);
    };
    let section: Vec<&str> = lines[start + 1..]
        .iter()
        .copied()
        .take_while(|l| !is_heading(l))
        .collect();
    let Some(first) = section.iter().position(|l| l.trim_start().starts_with('|')) else {
        return Err("Roster refused: the Roster section has no table".into());
    };
    let table: Vec<&str> = section[first..]
        .iter()
        .copied()
        .take_while(|l| l.trim_start().starts_with('|'))
        .collect();
    let header_ok = cells(table[0]).is_some_and(|c| c == HEADER)
        && table.get(1).and_then(|l| cells(l)).is_some_and(|c| {
            c.len() == 5
                && c.iter()
                    .all(|c| c.len() >= 3 && c.chars().all(|c| c == '-'))
        });
    if !header_ok {
        return Err(
            "Roster refused: the header is not Name, Kind, Driver, Roles, Writes as".into(),
        );
    }
    if table.len() == 2 {
        return Err("Roster refused: the table has no entries".into());
    }
    let mut entries: Vec<Entry> = Vec::new();
    for (i, line) in table[2..].iter().enumerate() {
        let n = i + 1;
        let row = cells(line).unwrap_or_default();
        if row.len() != 5 {
            return Err(format!(
                "Roster refused: row {n} has {} cells, not 5",
                row.len()
            ));
        }
        let name = row[0].clone();
        if !name_ok(&name) {
            return Err(format!("Roster refused: row {n}: bad name: {name}"));
        }
        if entries.iter().any(|e| e.name.eq_ignore_ascii_case(&name)) {
            return Err(format!(
                "Roster refused: row {n}: {name} is already an entry"
            ));
        }
        let at = format!("Roster refused: row {n} ({name})");
        if !KINDS.contains(&row[1].as_str()) {
            return Err(format!("{at}: unknown kind: {}", row[1]));
        }
        if !driver_ok(&row[2]) {
            return Err(format!("{at}: bad driver: {}", row[2]));
        }
        if row[3].is_empty() {
            return Err(format!("{at}: no roles"));
        }
        let mut roles: Vec<String> = Vec::new();
        for role in row[3].split(',').map(str::trim) {
            if !ROLES.contains(&role) {
                return Err(format!("{at}: unknown role: {role}"));
            }
            if roles.iter().any(|r| r == role) {
                return Err(format!("{at}: role listed twice: {role}"));
            }
            roles.push(role.to_owned());
        }
        let person = match row[4].strip_suffix("'s App") {
            Some(p) if login_ok(p) => p.to_owned(),
            _ => return Err(format!("{at}: writes as {}, not <person>'s App", row[4])),
        };
        if let Some(first) = entries.first()
            && first.person != person
        {
            return Err(format!(
                "{at}: writes as {}, not {}'s App like row 1",
                row[4], first.person
            ));
        }
        let entry = Entry {
            name,
            kind: row[1].clone(),
            driver: row[2].clone(),
            roles,
            person,
        };
        if entry.label().chars().count() > 60 {
            return Err(format!(
                "{at}: {} is longer than 60 characters",
                entry.label()
            ));
        }
        entries.push(entry);
    }
    Ok(Some(entries))
}

fn models_rows(fleet: &str) -> Vec<(String, Option<Value>)> {
    let mut out = Vec::new();
    let mut inside = false;
    for line in fleet.lines() {
        if is_heading(line) {
            inside = line.trim_end() == "## Models";
            continue;
        }
        let Some(c) = cells(line).filter(|c| inside && c.len() == 5) else {
            continue;
        };
        if c[1] == "follows Builder" && c[2..].iter().all(String::is_empty) {
            out.push((c[0].clone(), None));
            continue;
        }
        let flags: Vec<&str> = c[4].trim_matches('`').split(' ').collect();
        if let [
            "--provider",
            provider,
            "--model",
            model,
            "--reasoning-level",
            effort,
        ] = flags.as_slice()
        {
            out.push((
                c[0].clone(),
                Some(json!({
                    "harness": c[1], "provider": provider, "model": model, "effort": effort,
                    "model_name": c[2],
                })),
            ));
        }
    }
    out
}

fn family(choice: &Value) -> Option<&'static str> {
    match choice["provider"].as_str() {
        Some("claude-code") => Some("claude"),
        Some("codex") => Some("gpt"),
        _ => None,
    }
}

fn models_v1_choice_or_wait(
    rows: &[(String, Option<Value>)],
    start: &Value,
) -> Result<Value, String> {
    let own = |role: &str| {
        rows.iter()
            .find(|(r, _)| r == role)
            .and_then(|(_, c)| c.clone())
    };
    let row_or_followed_builder = |role: &str| match (own(role), role) {
        (Some(c), _) => c,
        (None, "Small builder" | "Fixer") => own("Builder").unwrap_or(Value::Null),
        _ => Value::Null,
    };
    let keys: BTreeSet<&str> = start
        .as_object()
        .map(|o| o.keys().map(String::as_str).collect())
        .unwrap_or_default();
    let kind = start["kind"].as_str().unwrap_or("");
    let want: &[&str] = match kind {
        "spec" | "helper" => &["kind"],
        "build" => &["kind", "labels"],
        "fix" | "review" => &["kind", "builder_family"],
        _ => return Err(format!("unknown start {start}")),
    };
    if keys != want.iter().copied().collect() {
        return Err(format!(
            "a {kind} start has exactly the keys {want:?}: {start}"
        ));
    }
    let builder_family = || match start["builder_family"].as_str() {
        Some(f @ ("claude" | "gpt")) => Ok(Some(f)),
        _ if start["builder_family"].is_null() => Ok(None),
        _ => Err(format!("builder_family is claude, gpt or null: {start}")),
    };
    let first = |roles: &[&str], ok: &dyn Fn(Option<&str>) -> bool| {
        roles
            .iter()
            .map(|r| row_or_followed_builder(r))
            .find(|c| !c.is_null() && ok(family(c)))
            .unwrap_or(Value::Null)
    };
    Ok(match kind {
        "spec" => row_or_followed_builder("Orchestrator"),
        "helper" => row_or_followed_builder("Builder"),
        "build" => {
            let labels = start["labels"]
                .as_array()
                .ok_or(format!("labels is a list: {start}"))?;
            let small = labels
                .iter()
                .any(|l| matches!(l.as_str(), Some("polish" | "huntr" | "proposal")));
            row_or_followed_builder(if small { "Small builder" } else { "Builder" })
        }
        "fix" => match builder_family()? {
            Some(f) => first(&["Fixer", "Reviewer"], &|x| x == Some(f)),
            None => Value::Null,
        },
        _ => match builder_family()? {
            Some(f) => first(&["Reviewer", "Builder"], &|x| x.is_some_and(|x| x != f)),
            None => Value::Null,
        },
    })
}

fn start_role(start: &Value) -> &str {
    match start["kind"].as_str() {
        Some("spec") => "orchestrator",
        Some("build" | "fix") => "builder",
        Some("review") => "reviewer",
        Some("helper") => "helper",
        _ => "",
    }
}

fn harness_name(provider: &str) -> &str {
    match provider {
        "claude-code" => "Claude Code",
        "codex" => "Codex",
        other => other,
    }
}

fn driver_harness(provider: &str) -> &str {
    match provider {
        "claude-code" => "claude",
        other => other,
    }
}

fn driver_takes(harness: &str, model: &str) -> bool {
    let first = |s: &str, f: fn(&char) -> bool| s.chars().next().is_some_and(|c| f(&c));
    let harness_ok = harness.len() <= 60
        && first(harness, |c| c.is_ascii_lowercase() || c.is_ascii_digit())
        && harness
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || "._-".contains(c));
    let model_ok = model.len() <= 60
        && first(model, char::is_ascii_alphanumeric)
        && model
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || " ._:@+-".contains(c));
    harness_ok && model_ok
}

fn note_model(name: &str) -> String {
    let shown = if name.chars().count() > 45 {
        let cut: String = name.chars().take(42).collect();
        format!("{}...", cut.trim_end())
    } else {
        name.to_owned()
    };
    format!("{shown} default effort")
}

fn pick(
    entries: &[Entry],
    repository: &str,
    ticket: u64,
    role: &str,
    choice: &Value,
    full: &BTreeSet<String>,
) -> Value {
    let base = json!({"ticket": ticket, "role": role, "choice": choice});
    let with = |mut v: Value, extra: Value| {
        for (k, x) in extra.as_object().unwrap() {
            v[k] = x.clone();
        }
        v
    };
    if choice.is_null() {
        return with(base, json!({"pick": null, "waits": "models", "look": null}));
    }
    let provider = choice["provider"].as_str().unwrap();
    let model = choice["model"].as_str().unwrap();
    let harness = harness_name(provider);
    if !driver_takes(driver_harness(provider), model) {
        let look = format!(
            "roster: driver v1 can't start {} {model}; choose another model in the Models table",
            driver_harness(provider)
        );
        return with(base, json!({"pick": null, "waits": "driver", "look": look}));
    }
    let candidates: Vec<&Entry> = entries
        .iter()
        .filter(|e| e.roles.iter().any(|r| r == role) && (e.kind != "harness" || e.name == harness))
        .collect();
    if candidates.is_empty() {
        let look = format!("roster: no entry may take the {role} role with {harness}");
        return with(base, json!({"pick": null, "waits": "roster", "look": look}));
    }
    let Some(e) = candidates.into_iter().find(|e| !full.contains(&e.name)) else {
        let look = format!("roster: every entry for the {role} role is full; the start waits");
        return with(base, json!({"pick": null, "waits": "roster", "look": look}));
    };
    let picked = json!({
        "name": e.name,
        "kind": e.kind,
        "driver": e.driver,
        "start": {"harness": driver_harness(provider), "model": choice["model"]},
        "note": {
            "harness": e.label(),
            "model": note_model(choice["model_name"].as_str().unwrap()),
        },
        "writes_as": format!("{}'s App", e.person),
        "token": {
            "service": e.person,
            "requester": format!("{role}-{ticket}"),
            "repositories": [repository],
        },
    });
    with(base, json!({"pick": picked, "waits": null, "look": null}))
}

fn full_names(case: &str, p: &Value, entries: &[Entry]) -> BTreeSet<String> {
    let Some(full) = p.get("full") else {
        return BTreeSet::new();
    };
    let at = format!("{case}: ticket {} full", p["ticket"]);
    let names: Vec<&str> = full
        .as_array()
        .unwrap_or_else(|| panic!("{at} is a list: {full}"))
        .iter()
        .map(|n| {
            n.as_str()
                .unwrap_or_else(|| panic!("{at} holds names: {n}"))
        })
        .collect();
    let set: BTreeSet<String> = names.iter().map(|n| n.to_string()).collect();
    assert!(!names.is_empty(), "{at} is empty: leave it out");
    assert_eq!(set.len(), names.len(), "{at} names an entry twice");
    for name in &set {
        assert!(
            entries.iter().any(|e| &e.name == name),
            "{at} names no entry: {name}"
        );
    }
    set
}

#[test]
fn every_case_reads_and_picks_as_its_fixture_says() {
    let present = listing("");
    let missing: Vec<_> = CASES.iter().filter(|c| !present.contains(**c)).collect();
    assert!(missing.is_empty(), "missing fixture cases: {missing:?}");
    let mut wrong = Vec::new();
    for case in CASES {
        let fleet = text(&format!("{case}/fleet.md"));
        let want = load(&format!("{case}/case.json"));
        let entries = read(&fleet).unwrap_or_else(|e| panic!("{case}: {e}"));
        let Some(entries) = entries else {
            assert_eq!(want, json!({"roster": null, "starts": "today"}), "{case}");
            continue;
        };
        let roster: Vec<Value> = entries.iter().map(Entry::to_json).collect();
        assert_eq!(want["roster"], json!(roster), "{case}: the roster as read");
        assert_eq!(
            want["person"].as_str(),
            Some(entries[0].person.as_str()),
            "{case}"
        );
        let repository = want["repository"].as_str().unwrap();
        let picks = want["picks"].as_array().unwrap();
        assert!(!picks.is_empty(), "{case}: no picks");
        for p in picks {
            let full = full_names(case, p, &entries);
            let mut got = pick(
                &entries,
                repository,
                p["ticket"].as_u64().unwrap(),
                p["role"].as_str().unwrap(),
                &p["choice"],
                &full,
            );
            got["start"] = p["start"].clone();
            if p.get("full").is_some() {
                got["full"] = p["full"].clone();
            }
            if &got != p {
                let keys = ["pick", "waits", "look"];
                let diff: Vec<String> = keys
                    .iter()
                    .filter(|k| got[**k] != p[**k])
                    .map(|k| format!("{k}: got {} want {}", got[*k], p[*k]))
                    .collect();
                wrong.push(format!(
                    "{case}: ticket {} {}: {}",
                    p["ticket"],
                    p["role"],
                    diff.join("; ")
                ));
            }
        }
    }
    assert!(wrong.is_empty(), "picks that differ:\n{}", wrong.join("\n"));
}

#[test]
fn a_malformed_roster_is_refused_by_name() {
    let refusals = if listing("invalid").contains("refusals.json") {
        load("invalid/refusals.json")
    } else {
        json!({})
    };
    let refusals = refusals.as_object().unwrap();
    let missing: Vec<_> = CODES
        .iter()
        .filter(|c| !refusals.contains_key(&format!("{c}.md")))
        .collect();
    assert!(
        missing.is_empty(),
        "refusal codes without a fixture: {missing:?}"
    );
    let files: BTreeSet<String> = listing("invalid")
        .into_iter()
        .filter(|f| f.ends_with(".md"))
        .collect();
    let named: BTreeSet<String> = refusals.keys().cloned().collect();
    assert_eq!(files, named, "invalid/*.md and refusals.json differ");
    for (file, line) in refusals {
        let got = read(&text(&format!("invalid/{file}")));
        assert_eq!(got.err().as_deref(), line.as_str(), "invalid/{file}");
    }
}

#[test]
fn every_choice_is_what_models_v1_resolves_for_its_start() {
    let mut wrong = Vec::new();
    for case in CASES {
        if !listing(case).contains("case.json") {
            continue;
        }
        let rows = models_rows(&text(&format!("{case}/fleet.md")));
        assert!(!rows.is_empty(), "{case}: no Models table");
        let want = load(&format!("{case}/case.json"));
        for p in want["picks"].as_array().into_iter().flatten() {
            let at = format!("{case}: ticket {} {}", p["ticket"], p["role"]);
            if start_role(&p["start"]) != p["role"] {
                wrong.push(format!("{at}: a {} start takes another role", p["start"]));
                continue;
            }
            match models_v1_choice_or_wait(&rows, &p["start"]) {
                Ok(c) if c == p["choice"] => {}
                Ok(c) => wrong.push(format!(
                    "{at}: models.v1 resolves {c}, the case says {}",
                    p["choice"]
                )),
                Err(e) => wrong.push(format!("{at}: {e}")),
            }
        }
    }
    assert!(
        wrong.is_empty(),
        "choices that differ:\n{}",
        wrong.join("\n")
    );
}

#[test]
fn every_entry_writes_the_same_way() {
    let mut kinds = BTreeSet::new();
    let mut people = BTreeSet::new();
    for case in CASES {
        if !listing(case).contains("case.json") {
            continue;
        }
        let want = load(&format!("{case}/case.json"));
        let Some(picks) = want["picks"].as_array() else {
            continue;
        };
        let person = want["person"].as_str().unwrap();
        let repository = want["repository"].as_str().unwrap();
        assert_eq!(
            repository.split('/').next(),
            Some(person),
            "{case}: the person's own repository"
        );
        people.insert(person.to_owned());
        for p in picks.iter().filter(|p| !p["pick"].is_null()) {
            let e = &p["pick"];
            kinds.insert(e["kind"].as_str().unwrap().to_owned());
            let fixed = json!({
                "writes_as": format!("{person}'s App"),
                "note": format!("{} via {person}", e["name"].as_str().unwrap()),
                "token": {
                    "service": person,
                    "requester": format!("{}-{}", p["role"].as_str().unwrap(), p["ticket"]),
                    "repositories": [repository],
                },
            });
            assert_eq!(
                e["note"]["harness"], fixed["note"],
                "{case}: {}",
                p["ticket"]
            );
            for key in ["writes_as", "token"] {
                assert_eq!(e[key], fixed[key], "{case}: ticket {} {key}", p["ticket"]);
            }
            let model = e["note"]["model"].as_str().unwrap();
            assert!(
                model.ends_with(" default effort")
                    && model.chars().count() <= 60
                    && !model.chars().any(char::is_control),
                "{case}: ticket {} note model {model:?}",
                p["ticket"]
            );
        }
    }
    assert_eq!(
        kinds,
        KINDS.iter().map(|k| k.to_string()).collect(),
        "every kind is picked somewhere"
    );
    assert!(
        people.len() >= 2,
        "a user project that isn't ours: {people:?}"
    );
}
