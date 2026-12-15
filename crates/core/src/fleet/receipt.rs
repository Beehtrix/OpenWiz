use std::collections::BTreeSet;

use serde::Serialize;

use super::model::Number;
use crate::loops::t3::format_utc_rfc3339;

pub const STATUS_MARKER: &str = "<!-- openwiz:status v1 -->";
pub const WAKES_UNKNOWN: &str = "the fleet's own check-ins are not recorded one by one";
const KEYS: [(&str, bool); 9] = [
    ("agent", true),
    ("state", true),
    ("harness", true),
    ("model", true),
    ("skills", true),
    ("step", true),
    ("time", true),
    ("pr", false),
    ("preview", false),
];

#[derive(Clone, Debug)]
pub struct Record {
    pub id: u64,
    pub created: u64,
    pub body: String,
}

#[derive(Clone, Debug)]
pub struct TicketInput {
    pub number: Number,
    pub outcome: Outcome,
    pub reason: Option<String>,
    pub pull_request: Option<Number>,
    pub records: Option<Vec<Record>>,
    pub pr_records: Option<Vec<Record>>,
}

#[derive(Clone, Debug)]
pub enum Approved {
    Plan { tickets: BTreeSet<Number>, at: u64 },
    None,
    Unread(String),
}

#[derive(Clone, Debug)]
pub struct Input {
    pub as_of: u64,
    pub repository: String,
    pub spec: Number,
    pub approved: Approved,
    pub tickets: Vec<TicketInput>,
    pub ticket_list_partial: bool,
    pub gaps: Vec<String>,
}

pub const TICKET_LIST_PARTIAL: &str = "the spec's ticket list was read only in part";
const ROLE_SHARED: &str =
    "not every record of its ticket was read, so another agent may share this role's cost";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    Builder,
    Reviewer,
    Unknown,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    Merged,
    InReview,
    ChangesRequested,
    Building,
    NotStarted,
    Stopped,
    Approved,
    Caught,
    Reviewing,
    GivenUp,
    Unknown,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Spend {
    pub state: &'static str,
    pub credits: Option<f64>,
    pub tokens: (),
    pub reason: Option<String>,
}

impl Spend {
    fn of(micros: Result<u64, String>) -> Self {
        Self {
            state: if micros.is_ok() {
                "metered"
            } else {
                "unmetered"
            },
            credits: micros.as_ref().ok().map(|m| *m as f64 / 1e6),
            tokens: (),
            reason: micros.err(),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Agent {
    pub ticket: Number,
    pub role: Role,
    pub purpose: String,
    pub harness: Option<String>,
    pub model: Option<String>,
    pub skills: Vec<String>,
    pub started_at: Option<String>,
    pub last_step_at: Option<String>,
    pub elapsed_seconds: Option<u64>,
    pub state: String,
    pub outcome: Outcome,
    pub pull_request: Option<Number>,
    pub spend: Spend,
    #[serde(skip)]
    pub stopped_why: Option<String>,
    #[serde(skip)]
    pub elsewhere: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Ticket {
    pub ticket: Number,
    pub outcome: Outcome,
    pub reason: Option<String>,
    pub pull_request: Option<Number>,
    pub cost: Spend,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Metric {
    pub state: &'static str,
    pub value: Option<u64>,
    pub known_count: u64,
    pub total_count: u64,
    pub reason: Option<String>,
    #[serde(skip)]
    pub detail: String,
}

impl Metric {
    fn unknown(known: usize, total: usize, reason: String) -> Self {
        Self {
            state: "unknown",
            value: None,
            known_count: known as u64,
            total_count: total as u64,
            reason: Some(reason.clone()),
            detail: reason,
        }
    }

    fn of(value: usize, known: usize, total: usize, what: &str, detail: String) -> Self {
        if known < total {
            return Self::unknown(known, total, format!("{known} of {total} {what} were read"));
        }
        Self {
            state: "known",
            value: Some(value as u64),
            known_count: known as u64,
            total_count: total as u64,
            reason: None,
            detail,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Proof {
    pub duplicate_starts: Metric,
    pub unapproved_agents: Metric,
    pub caught_before_merge: Metric,
    pub left_running: Metric,
    pub refused_starts: Metric,
    pub orchestration_wakes: Metric,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Coverage {
    pub state: &'static str,
    pub gaps: Vec<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Window {
    pub started_at: Option<String>,
    pub last_record_at: Option<String>,
    pub open: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Receipt {
    pub schema: &'static str,
    pub kind: &'static str,
    pub as_of: String,
    pub repository: String,
    pub spec: Number,
    pub coverage: Coverage,
    pub window: Window,
    pub agents: Vec<Agent>,
    pub tickets: Vec<Ticket>,
    pub quota: [(); 0],
    pub proof: Proof,
}

fn utc(secs: u64) -> String {
    format_utc_rfc3339(i64::try_from(secs).unwrap_or(i64::MAX))
}

fn first(record: &Record) -> &str {
    record.body.lines().next().unwrap_or("")
}

struct Note<'a> {
    role: Role,
    state: &'a str,
    why: Option<&'a str>,
    harness: &'a str,
    model: &'a str,
    skills: Vec<String>,
    time: u64,
    pr: Option<&'a str>,
}

fn note(body: &str) -> Option<Note<'_>> {
    let mut keys = KEYS.iter();
    let mut found = [""; 9];
    for line in body.lines().skip(1) {
        let (key, value) = line.split_once(": ")?;
        loop {
            let (name, required) = keys.next()?;
            if *name == key && !value.is_empty() {
                found[9 - keys.len() - 1] = value;
                break;
            } else if *required {
                return None;
            }
        }
    }
    if keys.any(|(_, required)| *required) {
        return None;
    }
    let [agent, state, harness, model, skills, _, time, pr, _] = found;
    let (state, why) = match state.split_once(" (") {
        Some(("stopped", why)) => ("stopped", Some(why.strip_suffix(')')?)),
        Some(_) => return None,
        None => (state, None),
    };
    let role = match agent {
        "builder" => Role::Builder,
        "reviewer" => Role::Reviewer,
        "fleet" => Role::Unknown,
        _ => return None,
    };
    let version = |v: &str| v.split('.').count() == 3 && v.split('.').all(digits);
    let skill = |s: &&str| {
        s.split_once('@').is_some_and(|(name, v)| {
            !name.is_empty()
                && name
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
                && version(v)
        })
    };
    let listed: Vec<&str> = skills.split(", ").collect();
    let shaped = ["working", "asking", "done", "stopped"].contains(&state)
        && harness.chars().count() <= 60
        && model.chars().count() <= 60
        && listed.iter().all(skill);
    Some(Note {
        role,
        state,
        why,
        harness,
        model,
        skills: listed.into_iter().map(str::to_owned).collect(),
        pr: (!pr.is_empty()).then_some(pr),
        time: shaped
            .then(|| crate::usage::parse_utc(time).ok())
            .flatten()
            .and_then(|t| u64::try_from(t).ok())?,
    })
}

fn marker_version(line: &str) -> Option<&str> {
    if line == STATUS_MARKER {
        return Some("1");
    }
    let v = line
        .strip_prefix("<!-- openwiz:status v")?
        .strip_suffix(" -->")?;
    (digits(v) && v != "1").then_some(v)
}

fn pull_of(link: &str, repository: &str) -> Option<Number> {
    let (name, number) = link
        .strip_prefix("https://github.com/")?
        .split_once("/pull/")?;
    let number = digits(number).then(|| number.parse().ok()).flatten()?;
    name.eq_ignore_ascii_case(repository).then_some(number)
}

fn digits(text: &str) -> bool {
    !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit())
}

fn amount(text: &str) -> Option<u64> {
    let (whole, part) = text.split_once('.').unwrap_or((text, ""));
    let groups: Vec<&str> = whole.split(',').collect();
    let grouped =
        groups.len() == 1 || (groups[0].len() <= 3 && groups[1..].iter().all(|g| g.len() == 3));
    if !grouped || !groups.iter().all(|g| digits(g)) || part.len() > 6 {
        return None;
    }
    if text.contains('.') && !digits(part) {
        return None;
    }
    let whole: u64 = groups.concat().parse().ok()?;
    let part: u64 = format!("{part:0<6}").parse().ok()?;
    whole.checked_mul(1_000_000)?.checked_add(part)
}

struct Cost {
    total: Result<u64, String>,
    builder: Option<u64>,
    reviewer: Option<u64>,
    pull: Option<(String, String)>,
}

impl Cost {
    fn elsewhere(&self, repository: &str, own: Option<Number>) -> Option<String> {
        let (name, number) = self.pull.as_ref()?;
        let here = name.is_empty() || name.eq_ignore_ascii_case(repository);
        let covers = format!("{}#{number}", if here { "" } else { name });
        match own {
            Some(own) if here && number.parse().ok() == Some(own) => None,
            Some(own) => Some(format!(
                "the cost record covers PR {covers}, not this agent's PR #{own}"
            )),
            None => Some(format!(
                "the cost record covers PR {covers}; this agent has no pull request"
            )),
        }
    }
}

fn cost(records: &[Record]) -> Option<Cost> {
    let line = records
        .iter()
        .filter(|r| first(r).starts_with("launch-fleet: cost"))
        .max_by_key(|r| r.id)
        .map(first)?;
    let unknown = |why: &str| Cost {
        total: Err(why.to_owned()),
        builder: None,
        reviewer: None,
        pull: None,
    };
    let pull = |rest: &'_ str| -> Option<(String, String, String)> {
        let (named, tail) = rest.strip_prefix("(PR ")?.split_once(')')?;
        let (name, number) = named.rsplit_once('#')?;
        digits(number).then(|| (name.to_owned(), number.to_owned(), tail.to_owned()))
    };
    if let Some(rest) = line.strip_prefix("launch-fleet: cost unknown ") {
        return Some(match pull(rest) {
            Some((_, _, tail)) if tail.is_empty() || tail.starts_with(':') => {
                unknown("the cost record says unknown")
            }
            _ => unknown("the cost record could not be read"),
        });
    }
    let read = || {
        let rest = line.strip_prefix("launch-fleet: cost: Ticket #")?;
        let (ticket, rest) = rest.split_once(" cost ")?;
        let (name, number, tail) = pull(rest).filter(|_| digits(ticket))?;
        let (roles, total) = tail.strip_prefix(": ")?.rsplit_once("; total ")?;
        let total = if total.split([',', ' ']).next() == Some("unknown") {
            Err("the cost record says unknown".to_owned())
        } else {
            let (figure, rest) = total.split_once(" credits")?;
            if !rest.is_empty() && !rest.starts_with(", ") {
                return None;
            }
            Ok(amount(figure)?)
        };
        let role = |name: &str| {
            let figure = roles.split("; ").find_map(|r| r.strip_prefix(name))?;
            let (credits, tokens) = figure.split_once(" credits, ")?;
            let tokens = tokens.strip_suffix(" tokens")?;
            (tokens == "unknown" || amount(tokens).is_some()).then(|| amount(credits))?
        };
        Some(Cost {
            total,
            builder: role("builder "),
            reviewer: role("reviewer "),
            pull: Some((name, number)),
        })
    };
    Some(read().unwrap_or_else(|| unknown("the cost record could not be read")))
}

fn verdicts(records: &[Record]) -> Vec<(bool, &str)> {
    let mut found: Vec<(u64, bool, &str)> = records
        .iter()
        .filter_map(|r| {
            let (word, head) = first(r).strip_prefix("VERDICT: ")?.split_once(" at ")?;
            let hex = head.len() == 40 && head.bytes().all(|b| b.is_ascii_hexdigit());
            let approve = match word {
                "APPROVE" => true,
                "CHANGES" => false,
                _ => return None,
            };
            hex.then_some((r.id, approve, head))
        })
        .collect();
    found.sort_by_key(|v| v.0);
    found.into_iter().map(|(_, a, h)| (a, h)).collect()
}

fn caught<'a>(verdicts: &[(bool, &'a str)]) -> Option<&'a str> {
    let at = verdicts.iter().position(|(approve, _)| !approve)?;
    let head = verdicts[at].1;
    verdicts[at..]
        .iter()
        .any(|(approve, later)| *approve && *later != head)
        .then_some(head)
}

fn count(records: &[Record], prefixes: &[&str]) -> usize {
    let tail = |r: &Record| first(r).strip_prefix("launch-fleet: ").map(str::to_owned);
    records
        .iter()
        .filter_map(tail)
        .filter(|l| prefixes.iter().any(|p| l.starts_with(p)))
        .count()
}

fn plural(n: usize, one: &str) -> String {
    format!("{n} {one}{}", if n == 1 { "" } else { "s" })
}

pub fn project(input: &Input) -> Receipt {
    let mut agents = Vec::new();
    let mut tickets = Vec::new();
    let (mut readable, mut pulls, mut pulls_read) = (0, 0, 0);
    let (mut duplicates, mut refused, mut starts) = (Vec::new(), Vec::new(), 0);
    let (mut catches, mut left, mut archived) = (Vec::new(), Vec::new(), 0);
    let (mut merged, mut merged_read) = (0, 0);
    let mut last = None;
    for t in &input.tickets {
        let n = t.number;
        let both = t.records.as_ref().zip(t.pr_records.as_ref());
        readable += usize::from(both.is_some());
        pulls += usize::from(t.pull_request.is_some() || t.pr_records.is_none());
        pulls_read += usize::from(t.pull_request.is_some() && t.pr_records.is_some());
        let own = t.records.as_deref().unwrap_or_default();
        let pr = t.pr_records.as_deref().unwrap_or_default();
        last = last.max(own.iter().chain(pr).map(|r| r.created).max());
        let seen = verdicts(pr);
        let review = match (seen.last(), caught(&seen)) {
            _ if t.pr_records.is_none() => Outcome::Unknown,
            (Some((true, _)), Some(_)) => Outcome::Caught,
            (Some((true, _)), None) => Outcome::Approved,
            (Some((false, _)), _) => Outcome::ChangesRequested,
            (None, _) if count(pr, &["review given up "]) > 0 => Outcome::GivenUp,
            (None, _) => Outcome::Reviewing,
        };
        let from = agents.len();
        for record in own.iter().chain(pr) {
            let unsupported = match marker_version(first(record)) {
                None => continue,
                Some("1") => None,
                Some(v) if v.len() <= 6 => Some(format!(
                    "its status note is version {v}, which this reader does not support"
                )),
                Some(_) => {
                    Some("its status note is of a version this reader does not support".to_owned())
                }
            };
            let read = unsupported.is_none().then(|| note(&record.body)).flatten();
            if read.as_ref().is_some_and(|n| n.role == Role::Unknown) {
                continue;
            }
            let role = read.as_ref().map_or(Role::Unknown, |n| n.role);
            let stopped = read.as_ref().is_some_and(|n| n.state == "stopped");
            let linked = read
                .as_ref()
                .and_then(|n| n.pr)
                .map(|link| pull_of(link, &input.repository));
            let pull_request = linked.unwrap_or(t.pull_request);
            let elsewhere = match (linked, t.pull_request) {
                (None, _) => unsupported,
                (Some(Some(p)), Some(own)) if p == own => None,
                (Some(Some(p)), Some(own)) => Some(format!(
                    "its status note names PR #{p}; the cost record covers PR #{own}"
                )),
                (Some(Some(p)), None) => Some(format!(
                    "its status note names PR #{p}; the ticket has no pull request of its own"
                )),
                (Some(None), _) => {
                    Some("its status note names a pull request in another repository".to_owned())
                }
            };
            let time = read.as_ref().map(|n| n.time);
            last = last.max(time);
            agents.push(Agent {
                ticket: n,
                role,
                purpose: match (role, pull_request) {
                    (Role::Reviewer, Some(p)) => format!("review PR #{p}"),
                    (Role::Reviewer, None) => format!("review #{n}"),
                    (Role::Builder, _) => format!("build #{n}"),
                    (Role::Unknown, _) => format!("unknown, on #{n}"),
                },
                harness: read.as_ref().map(|n| n.harness.to_owned()),
                model: read.as_ref().map(|n| n.model.to_owned()),
                skills: read.as_ref().map(|n| n.skills.clone()).unwrap_or_default(),
                started_at: Some(utc(record.created)),
                last_step_at: time.map(utc),
                elapsed_seconds: time.and_then(|t| t.checked_sub(record.created)),
                state: read.as_ref().map_or("unknown", |n| n.state).to_owned(),
                outcome: match (role, t.outcome) {
                    (Role::Unknown, _) => Outcome::Unknown,
                    _ if elsewhere.is_some() && stopped => Outcome::Stopped,
                    _ if elsewhere.is_some() => Outcome::Unknown,
                    (Role::Reviewer, _) if stopped && seen.is_empty() => Outcome::Stopped,
                    (Role::Reviewer, _) => review,
                    (Role::Builder, _) if stopped => Outcome::Stopped,
                    (Role::Builder, Outcome::NotStarted) => Outcome::Building,
                    (Role::Builder, ticket) => ticket,
                },
                pull_request,
                spend: Spend::of(Err(String::new())),
                stopped_why: read.as_ref().and_then(|n| n.why).map(str::to_owned),
                elsewhere,
            });
        }
        let rows = &mut agents[from..];
        let of = |rows: &[Agent], role| rows.iter().filter(|a| a.role == role).count();
        let here = |a: &Agent, role| a.role == role && a.elsewhere.is_none();
        let ended = |a: &Agent| matches!(a.state.as_str(), "done" | "stopped");
        let read = cost(own);
        let total = match (&read, t.outcome) {
            _ if t.records.is_none() => Err("its records could not be read".to_owned()),
            (Some(cost), _) => cost.total.clone(),
            (None, Outcome::Merged) => Err("no cost record on the ticket".to_owned()),
            (None, _) => Err("not merged yet".to_owned()),
        };
        for role in [Role::Builder, Role::Reviewer, Role::Unknown] {
            let several = rows.iter().filter(|a| here(a, role)).count();
            let figure = read.as_ref().and_then(|c| match role {
                Role::Builder => c.builder,
                Role::Reviewer => c.reviewer,
                Role::Unknown => None,
            });
            let spend = match (figure, &total) {
                (Some(_), _) if both.is_none() => Err(ROLE_SHARED.to_owned()),
                (Some(micros), _) if several == 1 => Ok(micros),
                (Some(_), _) => Err(format!(
                    "the cost record has one figure for {several} agents"
                )),
                (None, Ok(_)) => Err("the cost record has no figure for this agent".to_owned()),
                (None, Err(why)) => Err(why.clone()),
            };
            for agent in rows.iter_mut().filter(|a| a.role == role) {
                let covers = read
                    .as_ref()
                    .and_then(|c| c.elsewhere(&input.repository, agent.pull_request));
                agent.spend = Spend::of(match (&agent.elsewhere, covers, &spend) {
                    (Some(why), _, _) => Err(why.clone()),
                    (None, Some(why), Ok(_)) => Err(why),
                    (None, _, spend) => spend.clone(),
                });
            }
        }
        let rows = &agents[from..];
        let stopped = rows
            .iter()
            .filter(|a| a.role == Role::Builder && a.state == "stopped")
            .count();
        let reviews = count(pr, &["review started "]);
        starts += reviews;
        let lost = count(
            pr,
            &["review given up ", "review failed ", "review refused "],
        );
        let over =
            of(rows, Role::Builder).saturating_sub(2 + stopped) + reviews.saturating_sub(2 + lost);
        if over > 0 {
            duplicates.push((n, over));
        }
        let no = count(
            own,
            &["start refused: ", "start failed: ", "start withdrawn"],
        ) + count(pr, &["review refused ", "review withdrawn "]);
        if no > 0 {
            refused.push((n, no));
        }
        if let Some(head) = caught(&seen) {
            catches.push((n, head[..7].to_owned(), t.outcome == Outcome::Merged));
        }
        if t.outcome == Outcome::Merged {
            merged += 1;
            merged_read += usize::from(both.is_some());
            if count(own, &["archived"]) > 0 {
                archived += 1;
            } else if !rows.iter().all(ended) {
                left.push(n);
            }
        }
        let outcome = match t.outcome {
            Outcome::NotStarted if !rows.is_empty() => Outcome::Building,
            outcome => outcome,
        };
        tickets.push(Ticket {
            ticket: n,
            outcome,
            reason: t.reason.clone().filter(|_| outcome == t.outcome),
            pull_request: t.pull_request,
            cost: Spend::of(total),
        });
    }
    let all = input.tickets.len();
    let list = |rows: &[(Number, usize)], what: &str| {
        let rows: Vec<String> = rows.iter().map(|(n, k)| format!("#{n}: {k}")).collect();
        format!("{} {what}", rows.join(", "))
    };
    let by = |role| agents.iter().filter(|a| a.role == role).count();
    let outside: Vec<Number> = match &input.approved {
        Approved::Plan { tickets, .. } => agents
            .iter()
            .filter(|a| !tickets.contains(&a.ticket))
            .map(|a| a.ticket)
            .collect(),
        _ => agents.iter().map(|a| a.ticket).collect(),
    };
    let unapproved = match &input.approved {
        _ if readable < all => Metric::unknown(
            0,
            agents.len(),
            format!("{readable} of {all} tickets' records were read"),
        ),
        Approved::Unread(why) => Metric::unknown(0, agents.len(), why.clone()),
        Approved::None => Metric::of(
            outside.len(),
            agents.len(),
            agents.len(),
            "",
            "no plan approval is on the spec".to_owned(),
        ),
        Approved::Plan { at, .. } => Metric::of(
            outside.len(),
            agents.len(),
            agents.len(),
            "",
            if outside.is_empty() {
                format!(
                    "{0} of {0} are on a ticket of the plan approved {1}",
                    agents.len(),
                    &utc(*at)[..10]
                )
            } else {
                let on: BTreeSet<String> = outside.iter().map(|n| format!("#{n}")).collect();
                let on: Vec<String> = on.into_iter().collect();
                format!("on {}: not in the approved plan", on.join(", "))
            },
        ),
    };
    let mut proof = Proof {
        duplicate_starts: Metric::of(
            duplicates.iter().map(|d| d.1).sum(),
            readable,
            all,
            "tickets' records",
            if duplicates.is_empty() {
                format!(
                    "{}, {}; {}, {}",
                    plural(all, "ticket"),
                    plural(by(Role::Builder), "builder"),
                    plural(pulls, "pull request"),
                    plural(starts, "review start")
                )
            } else {
                list(&duplicates, "beyond the bound")
            },
        ),
        unapproved_agents: unapproved,
        caught_before_merge: Metric::of(
            catches.len(),
            pulls_read,
            pulls,
            "pull requests' records",
            if catches.is_empty() {
                format!("no change was asked on {}", plural(pulls, "pull request"))
            } else {
                let rows: Vec<String> = catches
                    .iter()
                    .map(|(n, head, merged)| {
                        let then = if *merged { ", then merged" } else { "" };
                        format!("#{n}: changes asked at {head}, fixed, approved{then}")
                    })
                    .collect();
                rows.join("; ")
            },
        ),
        left_running: Metric::of(
            left.len(),
            merged_read,
            merged,
            "merged tickets' records",
            if !left.is_empty() {
                let rows: Vec<String> = left.iter().map(|n| format!("#{n}")).collect();
                format!(
                    "{}: merged, not archived, an agent not ended",
                    rows.join(", ")
                )
            } else if archived == merged {
                format!("{merged} of {merged} merged tickets have their agents archived")
            } else {
                format!(
                    "{merged} merged tickets: {archived} archived, {} ended by their agents' own notes",
                    merged - archived
                )
            },
        ),
        refused_starts: Metric::of(
            refused.iter().map(|r| r.1).sum(),
            readable,
            all,
            "tickets' records",
            if refused.is_empty() {
                format!("no start was refused on {}", plural(all, "ticket"))
            } else {
                list(&refused, "refused or withdrawn, no agent ran")
            },
        ),
        orchestration_wakes: Metric::unknown(0, 0, WAKES_UNKNOWN.to_owned()),
    };
    if input.ticket_list_partial {
        for m in [
            &mut proof.duplicate_starts,
            &mut proof.unapproved_agents,
            &mut proof.caught_before_merge,
            &mut proof.left_running,
            &mut proof.refused_starts,
        ] {
            *m = Metric {
                known_count: m.known_count,
                total_count: m.total_count,
                ..Metric::unknown(0, 0, TICKET_LIST_PARTIAL.to_owned())
            };
        }
    }
    Receipt {
        schema: "openwiz.receipt.v1",
        kind: "receipt",
        as_of: utc(input.as_of),
        repository: input.repository.clone(),
        spec: input.spec,
        coverage: Coverage {
            state: if input.gaps.is_empty() {
                "complete"
            } else {
                "partial"
            },
            gaps: input.gaps.clone(),
        },
        window: Window {
            started_at: agents.iter().filter_map(|a| a.started_at.clone()).min(),
            last_record_at: last.map(utc),
            open: tickets.iter().any(|t| t.outcome != Outcome::Merged),
        },
        agents,
        tickets,
        quota: [],
        proof,
    }
}
