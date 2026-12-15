use std::collections::BTreeSet;

use serde::Serialize;

use crate::models::{self, Choice, Pick, Show, SpawnFlags};

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct AgentRule {
    pub harness: String,
    pub model: String,
    pub effort: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct RequiredCheck {
    pub name: String,
    pub required_on: Vec<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Rules {
    pub(crate) builder: AgentRule,
    pub(crate) builder_small: AgentRule,
    pub(crate) reviewer_claude: Option<AgentRule>,
    pub(crate) reviewer_gpt: Option<AgentRule>,
    pub(crate) ci_checks: Vec<RequiredCheck>,
    pub(crate) merge: MergeRule,
    #[serde(skip)]
    pub(crate) fixers: [Option<AgentRule>; 2],
    #[serde(skip)]
    pub(crate) reviewer_candidates: Vec<AgentRule>,
    #[serde(skip)]
    pub(crate) fixer_candidates: Vec<AgentRule>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum MergeRule {
    #[serde(rename = "adr_0008")]
    Adr0008,
    None,
}

struct Agents {
    builder: AgentRule,
    builder_small: AgentRule,
    reviews: [Option<AgentRule>; 2],
    fixers: [Option<AgentRule>; 2],
    reviewer_candidates: Vec<AgentRule>,
    fixer_candidates: Vec<AgentRule>,
}

const MODELS_HEADER: [&str; 5] = [
    "Role",
    "Harness",
    "Model",
    "Effort",
    "`room-cli thread spawn` flags",
];
const MODEL_ROLES: [&str; 5] = [
    "Orchestrator",
    "Builder",
    "Reviewer",
    "Small builder",
    "Fixer",
];

fn agent_family(rule: &AgentRule) -> Option<super::BuilderFamily> {
    let model = (!rule.model.is_empty()).then_some(rule.model.as_str());
    super::BuilderFamily::of(&rule.harness, model)
}

fn setting(c: &Choice) -> Result<AgentRule, &'static str> {
    let ids = [&c.provider, &c.model, &c.effort];
    if ids.iter().any(|id| id.len() > 128)
        || !(models::is_id(&c.provider)
            && models::is_model_id(&c.model)
            && models::is_id(&c.effort))
    {
        return Err("invalid agent setting");
    }
    Ok(AgentRule {
        harness: c.provider.clone(),
        model: c.model.clone(),
        effort: c.effort.clone(),
    })
}

fn from_show(show: &Show) -> Result<Agents, &'static str> {
    let pick = |p: &Pick| p.choice.as_ref().map(setting).transpose();
    let builder = setting(&show.roles.builder.choice)?;
    let builder_small = setting(&show.roles.small_builder.choice)?;
    let reviewer = setting(&show.roles.reviewer.choice)?;
    let fixer = setting(&show.roles.fixer.choice)?;
    Ok(Agents {
        builder: builder.clone(),
        builder_small,
        reviews: [pick(&show.reviews.claude)?, pick(&show.reviews.gpt)?],
        fixers: [pick(&show.fixers.claude)?, pick(&show.fixers.gpt)?],
        reviewer_candidates: vec![reviewer.clone(), builder],
        fixer_candidates: vec![fixer, reviewer],
    })
}

fn parse_models_flags(
    cell: &str,
    f: &SpawnFlags,
) -> Result<(String, String, String), &'static str> {
    let inner = cell
        .strip_prefix('`')
        .and_then(|c| c.strip_suffix('`'))
        .filter(|c| !c.contains('`'))
        .ok_or("models table refused")?;
    let words: Vec<&str> = inner.split(' ').collect();
    let (p, m, e) = match words.as_slice() {
        [a, p, b, m, c, e]
            if [*a, *b, *c] == [f.provider.as_str(), f.model.as_str(), f.effort.as_str()]
                && models::is_id(p)
                && models::is_model_id(m)
                && models::is_id(e) =>
        {
            (*p, *m, *e)
        }
        [a, p, c, e]
            if [*a, *c] == [f.provider.as_str(), f.effort.as_str()]
                && models::is_id(p)
                && models::is_id(e) =>
        {
            return Err("models table refused: a row without --model");
        }
        _ => return Err("models table refused"),
    };
    if p.len() > 128 || m.len() > 128 || e.len() > 128 {
        return Err("invalid agent setting");
    }
    Ok((p.to_owned(), m.to_owned(), e.to_owned()))
}

fn models_choice(row: &[&str], f: &SpawnFlags) -> Result<AgentRule, &'static str> {
    if row[1].is_empty() || row[2].is_empty() || row[3].is_empty() {
        return Err("models table refused");
    }
    let (harness, model, effort) = parse_models_flags(row[4], f)?;
    Ok(AgentRule {
        harness,
        model,
        effort,
    })
}

fn parse_models_table(text: &str, f: &SpawnFlags) -> Result<Agents, &'static str> {
    let lines: Vec<&str> = text.lines().collect();
    let starts: Vec<usize> = lines
        .iter()
        .enumerate()
        .filter(|(_, l)| **l == "## Models")
        .map(|(i, _)| i)
        .collect();
    let [from] = starts.as_slice() else {
        return Err("models table refused");
    };
    let to = (from + 1..lines.len())
        .find(|&j| lines[j].starts_with("## "))
        .unwrap_or(lines.len());
    let start = (from + 1..to)
        .find(|&i| lines[i].starts_with('|'))
        .ok_or("models table refused")?;
    let end = (start..to)
        .find(|&i| !lines[i].starts_with('|'))
        .unwrap_or(to);
    let mut rows = Vec::new();
    for line in &lines[start..end] {
        let inner = line
            .strip_prefix('|')
            .and_then(|s| s.strip_suffix('|'))
            .ok_or("models table refused")?;
        let cells: Vec<&str> = inner.split('|').map(str::trim).collect();
        rows.push(cells);
    }
    if rows.len() < 2 || rows[0].as_slice() != MODELS_HEADER || rows[1].as_slice() != ["---"; 5] {
        return Err("models table refused");
    }
    let mut roles: [Option<AgentRule>; 5] = [None, None, None, None, None];
    let mut fallbacks = Vec::new();
    let mut next = 0usize;
    let mut next_fb = 1usize;
    for row in &rows[2..] {
        if row.len() != 5 {
            return Err("models table refused");
        }
        let is_follows = row[1] == "follows Builder" && row[2..].iter().all(|c| c.is_empty());
        if next >= 3 && row[0] == format!("Reviewer fall-back {next_fb}") {
            if is_follows {
                return Err("models table refused");
            }
            fallbacks.push(models_choice(row, f)?);
            next = MODEL_ROLES.len();
            next_fb += 1;
            continue;
        }
        let at = MODEL_ROLES[next..]
            .iter()
            .position(|r| *r == row[0])
            .ok_or("models table refused")?
            + next;
        if at > next && next < 3 {
            return Err("models table refused");
        }
        if is_follows {
            if at < 3 {
                return Err("models table refused");
            }
            roles[at] = None;
        } else {
            roles[at] = Some(models_choice(row, f)?);
        }
        next = at + 1;
    }
    if next < 3 {
        return Err("models table refused");
    }
    let builder = roles[1].take().ok_or("models table refused")?;
    let reviewer = roles[2].take().ok_or("models table refused")?;
    let builder_small = roles[3].take().unwrap_or_else(|| builder.clone());
    let fixer = roles[4].take().unwrap_or_else(|| builder.clone());
    let mut reviewer_candidates = Vec::with_capacity(2 + fallbacks.len());
    reviewer_candidates.push(reviewer.clone());
    reviewer_candidates.push(builder.clone());
    reviewer_candidates.extend(fallbacks);
    let fixer_candidates = vec![fixer, reviewer];
    let pick_review = |family: super::BuilderFamily| {
        reviewer_candidates
            .iter()
            .find(|r| agent_family(r).is_some_and(|f| f != family))
            .cloned()
    };
    let pick_fixer = |family: super::BuilderFamily| {
        fixer_candidates
            .iter()
            .find(|r| agent_family(r) == Some(family))
            .cloned()
    };
    Ok(Agents {
        builder,
        builder_small,
        reviews: [
            pick_review(super::BuilderFamily::Claude),
            pick_review(super::BuilderFamily::Gpt),
        ],
        fixers: [
            pick_fixer(super::BuilderFamily::Claude),
            pick_fixer(super::BuilderFamily::Gpt),
        ],
        reviewer_candidates,
        fixer_candidates,
    })
}

fn older(text: &str, f: &SpawnFlags) -> Result<Agents, &'static str> {
    let read = |heading| {
        agent(
            table(
                text,
                heading,
                &["Setting", "Value", "`room-cli thread spawn` flag"],
            )?,
            f,
        )
    };
    let reviewer_claude = read("## Reviewer for Claude-built")?;
    let reviewer_gpt = read("## Reviewer for GPT-built")?;
    Ok(Agents {
        builder: read("## Builder")?,
        builder_small: read("## Builder for small tickets")?,
        reviews: [Some(reviewer_claude.clone()), Some(reviewer_gpt.clone())],
        fixers: [None, None],
        reviewer_candidates: vec![reviewer_claude, reviewer_gpt],
        fixer_candidates: Vec::new(),
    })
}

impl Rules {
    pub fn parse(text: &str, flags: &SpawnFlags) -> Result<Self, &'static str> {
        let has_models = text.lines().any(|l| l == "## Models");
        let agents = if has_models {
            parse_models_table(text, flags)?
        } else {
            let mut agents = older(text, flags)?;
            if let Some(read) = models::read(text, flags)
                .ok()
                .and_then(|s| from_show(&s).ok())
            {
                agents.fixers = read.fixers;
            }
            agents
        };
        if !has_models
            && agents
                .reviews
                .each_ref()
                .map(|r| r.as_ref().map(|r| r.harness.as_str()))
                != [Some("codex"), Some("claude-code")]
        {
            return Err("reviewer must be the other family");
        }
        let rows = table(text, "## CI checks", &["Check", "Runs", "Required on"])?;
        let mut ci_checks = Vec::new();
        for row in rows {
            let name = quoted(row[0])?;
            if !name_form(name, false) {
                return Err("invalid check name");
            }
            let required_on = row[2]
                .split(", ")
                .map(|s| {
                    let branch = quoted(s)?;
                    if !branch_pattern(branch) {
                        return Err("invalid branch pattern");
                    }
                    Ok(branch.to_owned())
                })
                .collect::<Result<Vec<_>, _>>()?;
            if !unique(&required_on) {
                return Err("duplicate required branch");
            }
            ci_checks.push(RequiredCheck {
                name: name.to_owned(),
                required_on,
            });
        }
        if ci_checks.is_empty() || !unique(&ci_checks.iter().map(|c| &c.name).collect::<Vec<_>>()) {
            return Err("missing or duplicate check");
        }
        let rows = table(
            text,
            "## Standing merge rules",
            &["Pull request", "Review", "Merged by, and when"],
        )?;
        let matching = rows
            .iter()
            .filter(|r| {
                r[0].starts_with("A ticket in an approved plan graph")
                    && r[2].starts_with(
                        "The loop, as soon as the reviewer's APPROVE names that exact commit",
                    )
            })
            .collect::<Vec<_>>();
        let merge = match matching.as_slice() {
            [] => MergeRule::None,
            [_] => MergeRule::Adr0008,
            _ => return Err("ambiguous merge rule"),
        };
        let [reviewer_claude, reviewer_gpt] = agents.reviews;
        Ok(Self {
            builder: agents.builder,
            builder_small: agents.builder_small,
            reviewer_claude,
            reviewer_gpt,
            ci_checks,
            merge,
            fixers: agents.fixers,
            reviewer_candidates: agents.reviewer_candidates,
            fixer_candidates: agents.fixer_candidates,
        })
    }

    pub fn builder(&self) -> &AgentRule {
        &self.builder
    }
    pub fn builder_for(&self, labels: &[super::super::model::NonEmpty]) -> &AgentRule {
        if labels
            .iter()
            .any(|l| matches!(l.as_str(), "polish" | "huntr" | "proposal"))
        {
            &self.builder_small
        } else {
            &self.builder
        }
    }
    pub fn small_builder(&self) -> &AgentRule {
        &self.builder_small
    }
    pub fn reviewer_for(&self, family: super::BuilderFamily) -> Option<&AgentRule> {
        self.reviewer_for_excluding(family, &[])
    }
    pub fn reviewer_for_excluding(
        &self,
        family: super::BuilderFamily,
        excluded: &[super::BuilderFamily],
    ) -> Option<&AgentRule> {
        self.reviewer_candidates
            .iter()
            .find(|r| agent_family(r).is_some_and(|f| f != family && !excluded.contains(&f)))
    }
    pub fn fixer(&self, family: super::BuilderFamily) -> Option<&AgentRule> {
        if !self.fixer_candidates.is_empty() {
            return self
                .fixer_candidates
                .iter()
                .find(|r| agent_family(r) == Some(family));
        }
        match family {
            super::BuilderFamily::Claude => self.fixers[0].as_ref(),
            super::BuilderFamily::Gpt => self.fixers[1].as_ref(),
            super::BuilderFamily::Gemini | super::BuilderFamily::Grok => None,
        }
    }
}

fn table<'a>(
    text: &'a str,
    heading: &str,
    header: &[&str; 3],
) -> Result<Vec<[&'a str; 3]>, &'static str> {
    let lines = text.lines().collect::<Vec<_>>();
    let starts = lines
        .iter()
        .enumerate()
        .filter(|(_, l)| **l == heading)
        .map(|(i, _)| i)
        .collect::<Vec<_>>();
    let [start] = starts.as_slice() else {
        return Err("missing or repeated section");
    };
    let section = &lines[start + 1..];
    let end = section
        .iter()
        .position(|l| l.starts_with("## "))
        .unwrap_or(section.len());
    let section = &section[..end];
    let blocks = section
        .iter()
        .enumerate()
        .filter(|(i, l)| l.starts_with('|') && (*i == 0 || !section[i - 1].starts_with('|')))
        .map(|(i, _)| i)
        .collect::<Vec<_>>();
    let [start] = blocks.as_slice() else {
        return Err("missing or repeated table");
    };
    let rows = section[*start..]
        .iter()
        .take_while(|l| l.starts_with('|'))
        .map(|l| {
            let row = l
                .strip_prefix('|')
                .and_then(|s| s.strip_suffix('|'))
                .ok_or("incomplete table row")?;
            let cells = row.split('|').map(str::trim).collect::<Vec<_>>();
            cells.try_into().map_err(|_| "wrong table width")
        })
        .collect::<Result<Vec<[&str; 3]>, _>>()?;
    if rows.len() < 2 || rows[0] != *header || rows[1] != ["---"; 3] {
        return Err("wrong table header or separator");
    }
    Ok(rows[2..].to_vec())
}

fn agent(rows: Vec<[&str; 3]>, f: &SpawnFlags) -> Result<AgentRule, &'static str> {
    if rows.len() != 3 {
        return Err("wrong agent row count");
    }
    let mut values = Vec::new();
    for (row, (key, flag)) in rows.iter().zip([
        ("Harness", &f.provider),
        ("Model", &f.model),
        ("Effort", &f.effort),
    ]) {
        if row[0] != key {
            return Err("wrong agent row");
        }
        let value = quoted(row[2])?
            .strip_prefix(flag.as_str())
            .and_then(|v| v.strip_prefix(' '))
            .ok_or("wrong agent flag")?;
        if value.len() > 128 || !name_form(value, true) {
            return Err("invalid agent setting");
        }
        values.push(value.to_owned());
    }
    Ok(AgentRule {
        harness: values[0].clone(),
        model: values[1].clone(),
        effort: values[2].clone(),
    })
}

fn quoted(s: &str) -> Result<&str, &'static str> {
    s.strip_prefix('`')
        .and_then(|s| s.strip_suffix('`'))
        .filter(|s| !s.contains('`'))
        .ok_or("expected one quoted value")
}

fn name_form(s: &str, lowercase: bool) -> bool {
    let letter = |b: u8| {
        b.is_ascii_lowercase() || (!lowercase && b.is_ascii_uppercase()) || b.is_ascii_digit()
    };
    s.as_bytes().first().is_some_and(|b| letter(*b))
        && s.bytes().all(|b| letter(b) || b"._-".contains(&b))
}

fn branch_pattern(s: &str) -> bool {
    if s.len() > 255 {
        return false;
    }
    let s = s.strip_suffix('*').unwrap_or(s);
    !s.is_empty()
        && s.len() <= 255
        && s.as_bytes()[0].is_ascii_alphanumeric()
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-/".contains(&b))
}

pub(crate) fn unique<T: Ord>(values: &[T]) -> bool {
    values.iter().collect::<BTreeSet<_>>().len() == values.len()
}

pub(crate) fn branch_matches(pattern: &str, branch: &str) -> bool {
    pattern
        .strip_suffix('*')
        .map_or(pattern == branch, |prefix| branch.starts_with(prefix))
}
