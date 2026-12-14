use std::collections::HashSet;
use std::fs;
use std::net::{Ipv4Addr, Ipv6Addr, SocketAddr};
use std::path::Path;

use serde::de::{self, DeserializeSeed, MapAccess, SeqAccess, Visitor};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::context::ContextStore;
use super::protocol::{ContextPack, RefusalCode, RefusalEnvelope, Surface, TurnRole};

#[allow(dead_code, reason = "reuses audited ghost small-model tier")]
#[path = "blend.rs"]
mod blend;
#[allow(dead_code, reason = "reuses audited ghost small-model tier")]
#[path = "model.rs"]
mod model;

pub const SCHEMA_ID: &str = "openwiz.next-prompt.v1";
pub const MIN_CONFIDENCE: f64 = 0.30;
const FEED_SCHEMA_ID: &str = "openwiz.feed.v1";
const STATES_SCHEMA_ID: &str = "openwiz.states.v1";
const WITHHELD_TITLE: &str = "Title withheld by the privacy guard";
const DEFAULT_MODEL: &str = "Qwen3-0.6B-Q4_K_M";
const DEFAULT_LOGPROB_GATE: f64 = -0.35;
const PLACEHOLDER: &str = "ask anything";
const MAX_LOCAL_FILE_BYTES: u64 = 256 * 1024;
const MAX_PROMPT_CHARS: usize = 200;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PredictRequest {
    pub surface: Surface,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PredictionSource {
    OpenDecisionRequest,
    FactoryFeed,
    FactoryStates,
    RecentOwnerAsk,
}

impl PredictionSource {
    fn priority(self) -> u8 {
        match self {
            Self::OpenDecisionRequest => 3,
            Self::FactoryStates => 2,
            Self::FactoryFeed => 1,
            Self::RecentOwnerAsk => 0,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Prediction {
    pub id: String,
    pub prompt: String,
    pub source: PredictionSource,
    pub confidence: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PredictResponse {
    pub schema: String,
    pub prediction: Option<Prediction>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum FeedCardKind {
    SpecToApprove,
    PrReadyToMerge,
    Release,
    KeyNeeded,
    SettingProposal,
    Blocker,
    QuotaSwitch,
    DriverSuggestion,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FeedRecord {
    pub repository: String,
    pub number: u64,
    pub comment_id: Option<u64>,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FeedCard {
    pub id: String,
    pub kind: FeedCardKind,
    pub needs_owner: bool,
    pub title: String,
    pub link: String,
    pub record: FeedRecord,
    pub since: String,
    pub resolved_at: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
struct FeedBudget {
    used: u64,
    allowed: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
struct FeedUnavailable {
    source: String,
    reason: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
struct FeedDoc {
    schema: String,
    read_at: String,
    budget: FeedBudget,
    cards: Vec<FeedCard>,
    unavailable: Vec<FeedUnavailable>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TicketState {
    Waiting,
    Ready,
    Building,
    Ci,
    Review,
    Fix,
    Merged,
    Closed,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ProblemKind {
    Blocked,
    Failing,
    Stale,
    Held,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TicketProblem {
    pub kind: ProblemKind,
    pub reason: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StatePullRequest {
    pub repo: String,
    pub number: u64,
    pub merged_at: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StateTicket {
    pub number: u64,
    pub spec: u64,
    pub version: String,
    pub title: String,
    pub blockers: Vec<u64>,
    pub state: TicketState,
    pub problem: Option<TicketProblem>,
    pub pull_request: Option<StatePullRequest>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AgentRole {
    Builder,
    Reviewer,
    Fixer,
    Fleet,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AgentState {
    Queued,
    Building,
    Ci,
    Review,
    Fix,
    Merge,
    Done,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
struct StateRecord {
    kind: String,
    repo: String,
    number: u64,
    #[serde(default)]
    id: Option<u64>,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StateAgent {
    pub name: String,
    pub role: AgentRole,
    pub ticket: Option<u64>,
    pub pull_request: Option<StatePullRequest>,
    pub state: AgentState,
    pub since: String,
    record: StateRecord,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
struct StateTrack {
    spec: u64,
    tickets: Vec<u64>,
    agents: Vec<String>,
    needs_owner: Vec<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
struct StateUnavailable {
    kind: String,
    #[serde(rename = "ref")]
    reference: String,
    source: String,
    reason: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
struct StatesBudget {
    limit: u64,
    used: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
struct StatesDoc {
    schema: String,
    read_at: String,
    budget: StatesBudget,
    tickets: Vec<StateTicket>,
    agents: Vec<StateAgent>,
    tracks: Vec<StateTrack>,
    unavailable: Vec<StateUnavailable>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct LocalContext {
    pub feed_cards: Vec<FeedCard>,
    pub state_tickets: Vec<StateTicket>,
    pub state_agents: Vec<StateAgent>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ModelBackend {
    LlamaServer,
    Ollama,
}

#[derive(Clone, Debug, PartialEq)]
pub struct SmallModelConfig {
    pub base_url: String,
    pub backend: ModelBackend,
    pub model: String,
    pub logprob_gate: f64,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct LocalSettings {
    pub model: Option<SmallModelConfig>,
    pub confidence_threshold: Option<f64>,
}

pub fn handle(
    body: Value,
    context: &ContextStore,
    next_id: &mut u64,
    threshold: f64,
) -> (u16, Value) {
    let ghost_dir = crate::state::default_state_dir(&|k| std::env::var_os(k))
        .ok()
        .map(|d| d.join("ghost"));
    handle_with_dirs(
        body,
        context,
        next_id,
        threshold,
        Some(Path::new(".")),
        ghost_dir.as_deref(),
    )
}

pub fn handle_with_dirs(
    body: Value,
    context: &ContextStore,
    next_id: &mut u64,
    threshold: f64,
    checkout_dir: Option<&Path>,
    ghost_dir: Option<&Path>,
) -> (u16, Value) {
    if let Err(e) = serde_json::from_value::<PredictRequest>(body) {
        return RefusalEnvelope::new(
            RefusalCode::InvalidRequest,
            format!("invalid predict request: {e}"),
        )
        .into_response();
    }
    let local = checkout_dir.map(load_local_context).unwrap_or_default();
    let settings = ghost_dir
        .map(|d| load_local_settings(&d.join("settings.json")))
        .unwrap_or_default();
    let cutoff = settings.confidence_threshold.unwrap_or(threshold);
    let candidate_id = format!("pred_{:04}", *next_id);
    let response = predict_next(
        context.pack(),
        &local,
        settings.model.as_ref(),
        cutoff,
        &candidate_id,
    );
    if response.prediction.is_some() {
        *next_id = next_id.saturating_add(1);
    }
    (200, serde_json::to_value(&response).expect("serialize"))
}

pub fn predict_next(
    pack: &ContextPack,
    local: &LocalContext,
    model: Option<&SmallModelConfig>,
    threshold: f64,
    prediction_id: &str,
) -> PredictResponse {
    let cutoff = if threshold.is_finite() {
        threshold.clamp(MIN_CONFIDENCE, 1.0)
    } else {
        MIN_CONFIDENCE
    };
    let banned: Vec<String> = pack
        .skill
        .never_suggest
        .iter()
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty())
        .collect();
    let candidates = collect_candidates(pack, local, &banned);
    let winner = candidates
        .iter()
        .filter(|c| c.confidence >= cutoff)
        .max_by(|a, b| {
            a.confidence
                .total_cmp(&b.confidence)
                .then_with(|| a.source.priority().cmp(&b.source.priority()))
                .then_with(|| b.order.cmp(&a.order))
        })
        .map(|c| (c.prompt.clone(), c.source, c.confidence))
        .or_else(|| {
            let cfg = model?;
            let source = primary_eligible_source(pack, local)?;
            let (prompt, conf) = fetch_model_prediction(cfg, pack, local, &banned, cutoff)?;
            Some((prompt, source, conf))
        });

    PredictResponse {
        schema: SCHEMA_ID.to_owned(),
        prediction: winner.map(|(prompt, source, confidence)| Prediction {
            id: valid_prediction_id(prediction_id),
            prompt,
            source,
            confidence,
        }),
    }
}

pub fn load_local_context(checkout_dir: &Path) -> LocalContext {
    let openwiz = checkout_dir.join(".openwiz");
    let feed_cards = read_regular_file(&openwiz.join("feed.v1.json"))
        .and_then(|text| parse_feed_v1(&text))
        .unwrap_or_default();
    let (state_tickets, state_agents) = read_regular_file(&openwiz.join("states.v1.json"))
        .and_then(|text| parse_states_v1(&text))
        .unwrap_or_default();
    LocalContext {
        feed_cards,
        state_tickets,
        state_agents,
    }
}

pub fn load_local_settings(path: &Path) -> LocalSettings {
    let Some(val) = read_regular_file(path).and_then(|t| serde_json::from_str::<Value>(&t).ok())
    else {
        return LocalSettings::default();
    };
    let confidence_threshold = val
        .get("confidence_threshold")
        .and_then(Value::as_f64)
        .filter(|v| v.is_finite() && (0.0..=1.0).contains(v));
    let base_url = val
        .get("model_base_url")
        .and_then(Value::as_str)
        .unwrap_or("");
    let model = parse_loopback_endpoint(base_url).map(|_| SmallModelConfig {
        base_url: base_url.to_owned(),
        backend: match val.get("model_backend").and_then(Value::as_str) {
            Some("ollama") => ModelBackend::Ollama,
            _ => ModelBackend::LlamaServer,
        },
        model: val
            .get("model")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .unwrap_or(DEFAULT_MODEL)
            .to_owned(),
        logprob_gate: val
            .get("logprob_gate")
            .and_then(Value::as_f64)
            .filter(|v| v.is_finite())
            .unwrap_or(DEFAULT_LOGPROB_GATE),
    });
    LocalSettings {
        model,
        confidence_threshold,
    }
}

pub fn parse_loopback_endpoint(url: &str) -> Option<(SocketAddr, String)> {
    let rest = url.strip_prefix("http://")?;
    let authority = match rest.split_once('/') {
        Some((a, "")) => a,
        Some(_) => return None,
        None => rest,
    };
    if authority.is_empty()
        || authority.contains('@')
        || authority.contains('?')
        || authority.contains('#')
    {
        return None;
    }
    if let Some(port_text) = authority.strip_prefix("[::1]:") {
        let port = parse_port(port_text)?;
        return Some((
            SocketAddr::from((Ipv6Addr::LOCALHOST, port)),
            format!("[::1]:{port}"),
        ));
    }
    let (host, port_text) = authority.rsplit_once(':')?;
    if host != "127.0.0.1" && host != "localhost" {
        return None;
    }
    let port = parse_port(port_text)?;
    Some((
        SocketAddr::from((Ipv4Addr::LOCALHOST, port)),
        format!("{host}:{port}"),
    ))
}

fn parse_port(raw: &str) -> Option<u16> {
    if raw.is_empty() || raw.starts_with('0') || !raw.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    raw.parse::<u16>().ok().filter(|&p| p > 0)
}

struct Candidate {
    prompt: String,
    source: PredictionSource,
    confidence: f64,
    order: usize,
}

fn collect_candidates(
    pack: &ContextPack,
    local: &LocalContext,
    banned: &[String],
) -> Vec<Candidate> {
    let mut out = Vec::new();
    let asks = pack
        .conversation
        .turns
        .last()
        .is_some_and(|t| t.role == TurnRole::Agent && t.asks_user);
    let mut push = |raw: String, source: PredictionSource, conf: f64| {
        if let Some(prompt) = sanitize_prompt(&raw, banned)
            && conf.is_finite()
        {
            out.push(Candidate {
                prompt,
                source,
                confidence: conf.clamp(0.0, 1.0),
                order: out.len(),
            });
        }
    };

    for g in &pack.open_work.grills {
        let (code, rec, q) = (
            clean_line(&g.code),
            clean_line(&g.recommended),
            clean_line(&g.question),
        );
        if !code.is_empty() && !rec.is_empty() {
            push(
                format!("{code} {rec}"),
                PredictionSource::OpenDecisionRequest,
                if asks { 0.95 } else { 0.92 },
            );
        } else if !code.is_empty() && !q.is_empty() {
            push(
                format!("Decide {code}: {q}"),
                PredictionSource::OpenDecisionRequest,
                0.80,
            );
        }
    }
    for t in &local.state_tickets {
        if let Some((prompt, conf)) = ticket_candidate(t) {
            push(prompt, PredictionSource::FactoryStates, conf);
        }
    }
    for a in &local.state_agents {
        if let Some((prompt, conf)) = agent_candidate(a) {
            push(prompt, PredictionSource::FactoryStates, conf);
        }
    }
    for t in &pack.open_work.tickets {
        let (act, title) = (clean_line(&t.action), clean_line(&t.title));
        if !act.is_empty() {
            push(
                act,
                PredictionSource::FactoryStates,
                if asks { 0.89 } else { 0.86 },
            );
        } else if !title.is_empty() {
            push(
                format!("Check #{} {title}", t.number),
                PredictionSource::FactoryStates,
                0.74,
            );
        }
    }
    for spec in &pack.open_work.specs {
        let title = clean_line(&spec.title);
        if !title.is_empty() {
            push(
                format!("Where are we on {title}?"),
                PredictionSource::FactoryStates,
                0.66,
            );
        }
    }
    for card in &local.feed_cards {
        if let Some((prompt, conf)) = feed_card_candidate(card) {
            push(prompt, PredictionSource::FactoryFeed, conf);
        }
    }
    for (i, t) in pack
        .conversation
        .turns
        .iter()
        .rev()
        .filter(|t| t.role == TurnRole::User)
        .enumerate()
    {
        push(
            t.text.clone(),
            PredictionSource::RecentOwnerAsk,
            (0.62 - i as f64 * 0.04).max(0.34),
        );
    }
    for (i, p) in pack.skill.phrases.iter().enumerate() {
        push(
            p.clone(),
            PredictionSource::RecentOwnerAsk,
            (0.58 - i as f64 * 0.02).max(0.34),
        );
    }
    out
}

fn feed_card_candidate(card: &FeedCard) -> Option<(String, f64)> {
    if !card.needs_owner || card.resolved_at.is_some() {
        return None;
    }
    let raw_title = clean_line(&card.title);
    let suffix = if raw_title.is_empty() || raw_title == WITHHELD_TITLE {
        String::new()
    } else {
        format!(": {raw_title}")
    };
    let n = card.record.number;
    match card.kind {
        FeedCardKind::PrReadyToMerge => Some((format!("Merge PR #{n}{suffix}"), 0.84)),
        FeedCardKind::SpecToApprove => Some((format!("Approve spec #{n}{suffix}"), 0.84)),
        FeedCardKind::Release => Some((format!("Review release #{n}{suffix}"), 0.84)),
        FeedCardKind::Blocker => Some((format!("Unblock #{n}{suffix}"), 0.84)),
        FeedCardKind::KeyNeeded => Some((format!("Provide key for #{n}{suffix}"), 0.80)),
        FeedCardKind::SettingProposal => Some((format!("Decide setting #{n}{suffix}"), 0.80)),
        FeedCardKind::QuotaSwitch | FeedCardKind::DriverSuggestion => None,
    }
}

fn ticket_candidate(ticket: &StateTicket) -> Option<(String, f64)> {
    if matches!(ticket.state, TicketState::Merged | TicketState::Closed) {
        return None;
    }
    let title = clean_line(&ticket.title);
    let label = if title.is_empty() {
        format!("#{}", ticket.number)
    } else {
        format!("#{} ({title})", ticket.number)
    };
    if let Some(problem) = &ticket.problem {
        let reason = clean_line(&problem.reason);
        let tail = if reason.is_empty() {
            String::new()
        } else {
            format!(": {reason}")
        };
        return match problem.kind {
            ProblemKind::Held => Some((format!("Review held {label}{tail}"), 0.88)),
            ProblemKind::Blocked => Some((format!("Unblock {label}{tail}"), 0.86)),
            ProblemKind::Failing => Some((format!("Fix failing {label}{tail}"), 0.86)),
            ProblemKind::Stale => Some((format!("Check stale {label}{tail}"), 0.84)),
        };
    }
    (ticket.state == TicketState::Fix).then(|| (format!("Fix {label}"), 0.82))
}

fn agent_candidate(agent: &StateAgent) -> Option<(String, f64)> {
    let name = clean_line(&agent.name);
    if name.is_empty() || agent.state == AgentState::Done {
        return None;
    }
    match agent.state {
        AgentState::Merge => {
            let prompt = match &agent.pull_request {
                Some(pr) => format!("Merge PR #{} for {name}", pr.number),
                None => format!("Merge work for {name}"),
            };
            Some((prompt, 0.85))
        }
        AgentState::Fix => Some((format!("Check {name} needing fixes"), 0.80)),
        _ => None,
    }
}

fn primary_eligible_source(pack: &ContextPack, local: &LocalContext) -> Option<PredictionSource> {
    if !pack.open_work.grills.is_empty() {
        Some(PredictionSource::OpenDecisionRequest)
    } else if !local.state_tickets.is_empty()
        || !local.state_agents.is_empty()
        || !pack.open_work.tickets.is_empty()
        || !pack.open_work.specs.is_empty()
    {
        Some(PredictionSource::FactoryStates)
    } else if !local.feed_cards.is_empty() {
        Some(PredictionSource::FactoryFeed)
    } else if pack
        .conversation
        .turns
        .iter()
        .any(|t| t.role == TurnRole::User && !t.text.trim().is_empty())
        || pack.skill.phrases.iter().any(|p| !p.trim().is_empty())
    {
        Some(PredictionSource::RecentOwnerAsk)
    } else {
        None
    }
}

fn clean_line(raw: &str) -> String {
    let mut out = String::new();
    let mut prev_ws = true;
    for ch in raw.chars() {
        if ch.is_control() || ch.is_whitespace() {
            if !prev_ws {
                out.push(' ');
                prev_ws = true;
            }
        } else {
            out.push(ch);
            prev_ws = false;
        }
    }
    out.trim_end().to_owned()
}

fn sanitize_prompt(raw: &str, banned: &[String]) -> Option<String> {
    let line = clean_line(raw);
    if line.is_empty() {
        return None;
    }
    let bounded = if line.chars().count() > MAX_PROMPT_CHARS {
        let cut: String = line.chars().take(MAX_PROMPT_CHARS).collect();
        cut.rsplit_once(' ')
            .filter(|(h, _)| !h.trim().is_empty())
            .map_or_else(
                || cut.trim_end().to_owned(),
                |(h, _)| h.trim_end().to_owned(),
            )
    } else {
        line
    };
    let lower = bounded.to_ascii_lowercase();
    (!bounded.is_empty() && lower != PLACEHOLDER && !banned.iter().any(|b| lower.contains(b)))
        .then_some(bounded)
}

fn valid_prediction_id(raw: &str) -> String {
    let clean: String = raw
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '-')
        .collect();
    if clean.is_empty() {
        "pred_0001".to_owned()
    } else {
        clean
    }
}

fn read_regular_file(path: &Path) -> Option<String> {
    let meta = fs::symlink_metadata(path).ok()?;
    (meta.file_type().is_file()
        && !meta.file_type().is_symlink()
        && meta.len() <= MAX_LOCAL_FILE_BYTES)
        .then(|| fs::read_to_string(path).ok())
        .flatten()
}

struct NoDupKeys;
impl<'de> DeserializeSeed<'de> for NoDupKeys {
    type Value = ();
    fn deserialize<D: de::Deserializer<'de>>(self, d: D) -> Result<(), D::Error> {
        d.deserialize_any(NoDupVisitor)
    }
}

struct NoDupVisitor;
impl<'de> Visitor<'de> for NoDupVisitor {
    type Value = ();
    fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("JSON without duplicate object keys")
    }
    fn visit_bool<E>(self, _: bool) -> Result<(), E> {
        Ok(())
    }
    fn visit_i64<E>(self, _: i64) -> Result<(), E> {
        Ok(())
    }
    fn visit_u64<E>(self, _: u64) -> Result<(), E> {
        Ok(())
    }
    fn visit_f64<E>(self, _: f64) -> Result<(), E> {
        Ok(())
    }
    fn visit_str<E>(self, _: &str) -> Result<(), E> {
        Ok(())
    }
    fn visit_unit<E>(self) -> Result<(), E> {
        Ok(())
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<(), A::Error> {
        while seq.next_element_seed(NoDupKeys)?.is_some() {}
        Ok(())
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<(), A::Error> {
        let mut seen = HashSet::new();
        while let Some(key) = map.next_key::<String>()? {
            if !seen.insert(key) {
                return Err(de::Error::custom("duplicate object key"));
            }
            map.next_value_seed(NoDupKeys)?;
        }
        Ok(())
    }
}

fn parse_strict_json<T: for<'de> Deserialize<'de>>(text: &str) -> Option<T> {
    let mut check = serde_json::Deserializer::from_str(text);
    NoDupKeys.deserialize(&mut check).ok()?;
    check.end().ok()?;
    serde_json::from_str::<T>(text).ok()
}

fn parse_feed_v1(text: &str) -> Option<Vec<FeedCard>> {
    let doc: FeedDoc = parse_strict_json(text)?;
    if doc.schema != FEED_SCHEMA_ID
        || doc.read_at.trim().is_empty()
        || doc.budget.allowed == 0
        || doc.budget.used > doc.budget.allowed
    {
        return None;
    }
    let mut ids = HashSet::new();
    let mut open = Vec::new();
    for card in doc.cards {
        if card.id.is_empty() || card.record.number == 0 || !ids.insert(card.id.clone()) {
            return None;
        }
        if card.resolved_at.is_some() && card.needs_owner {
            return None;
        }
        if matches!(
            card.kind,
            FeedCardKind::QuotaSwitch | FeedCardKind::DriverSuggestion
        ) && card.needs_owner
        {
            return None;
        }
        if card.needs_owner && card.resolved_at.is_none() {
            open.push(card);
        }
    }
    Some(open)
}

fn parse_states_v1(text: &str) -> Option<(Vec<StateTicket>, Vec<StateAgent>)> {
    let doc: StatesDoc = parse_strict_json(text)?;
    if doc.schema != STATES_SCHEMA_ID
        || doc.read_at.trim().is_empty()
        || doc.budget.limit == 0
        || doc.budget.used > doc.budget.limit
    {
        return None;
    }
    let tickets = doc
        .tickets
        .into_iter()
        .filter(|t| ticket_candidate(t).is_some())
        .collect();
    let agents = doc
        .agents
        .into_iter()
        .filter(|a| agent_candidate(a).is_some())
        .collect();
    Some((tickets, agents))
}

fn fetch_model_prediction(
    cfg: &SmallModelConfig,
    pack: &ContextPack,
    local: &LocalContext,
    banned: &[String],
    cutoff: f64,
) -> Option<(String, f64)> {
    parse_loopback_endpoint(&cfg.base_url)?;
    let mut settings = match cfg.backend {
        ModelBackend::LlamaServer => model::Settings::llama(&cfg.base_url),
        ModelBackend::Ollama => model::Settings::ollama(&cfg.base_url),
    };
    if !cfg.model.is_empty() {
        settings.model = cfg.model.clone();
    }
    settings.logprob_gate = cfg.logprob_gate;
    settings.confidence_threshold = cutoff;

    let mut phrases = pack.skill.phrases.clone();
    for card in &local.feed_cards {
        if let Some((prompt, _)) = feed_card_candidate(card) {
            phrases.push(prompt);
        }
    }
    let grills: Vec<(String, String, String)> = pack
        .open_work
        .grills
        .iter()
        .map(|g| (g.code.clone(), g.question.clone(), g.recommended.clone()))
        .collect();
    let mut tickets: Vec<(u64, String, String)> = pack
        .open_work
        .tickets
        .iter()
        .map(|t| (t.number, t.title.clone(), t.action.clone()))
        .collect();
    for t in &local.state_tickets {
        if let Some((prompt, _)) = ticket_candidate(t) {
            tickets.push((t.number, t.title.clone(), prompt));
        }
    }
    for a in &local.state_agents {
        if let Some((prompt, _)) = agent_candidate(a) {
            tickets.push((a.ticket.unwrap_or(0), a.name.clone(), prompt));
        }
    }
    let model_pack = model::ContextPack {
        phrases,
        tone: pack.skill.tone.clone(),
        never_suggest: pack.skill.never_suggest.clone(),
        glossary: pack
            .glossary
            .iter()
            .map(|g| (g.term.clone(), g.meaning.clone()))
            .collect(),
        specs: pack
            .open_work
            .specs
            .iter()
            .map(|s| (s.number, s.title.clone()))
            .collect(),
        tickets,
        grills,
        session_id: pack.conversation.session_id.clone(),
        agent: pack.conversation.agent.clone(),
        turns: pack
            .conversation
            .turns
            .iter()
            .map(|t| model::Turn {
                role: match t.role {
                    TurnRole::User => "user".to_owned(),
                    TurnRole::Agent => "agent".to_owned(),
                },
                text: t.text.clone(),
                asks_user: t.asks_user,
            })
            .collect(),
    };
    let session = model::Session::new();
    match model::answer(&session, &settings, &model_pack, "", 1, None) {
        model::Answer::Suggestion(sug) => {
            let prompt = sanitize_prompt(&sug.text, banned)?;
            (sug.confidence.is_finite() && sug.confidence >= cutoff)
                .then_some((prompt, sug.confidence.clamp(0.0, 1.0)))
        }
        model::Answer::None | model::Answer::Dropped => None,
    }
}
