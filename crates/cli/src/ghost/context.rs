use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use openwiz_adapter_github::fleets::GitHubFleets;
use openwiz_core::fleet::fleets::{FleetsSource, IssueRow};
use openwiz_core::fleet::model::IssueState;

use super::Sources;
use super::protocol::{
    ContextPack, ConversationContext, GlossaryEntry, GrillEntry, OpenWork, SCHEMA_ID, SkillContext,
    SpecEntry, TicketEntry, Turn, TurnRole,
};
use super::recall::RecallIndex;

const RECORDS_READ_BUDGET: Duration = Duration::from_secs(10);
const MAX_SENT_MESSAGES: usize = 2000;

pub struct ContextStore {
    pack: ContextPack,
    recall: RecallIndex,
    revision_seq: u64,
    sent_messages: Vec<String>,
    github: Option<GitHubFleets>,
    glossary_path: Option<PathBuf>,
    skill_path: Option<PathBuf>,
    rebuild_count: u64,
}

impl ContextStore {
    pub fn from_pack(pack: ContextPack) -> Self {
        let recall = RecallIndex::build(&pack, &[]);
        Self {
            pack,
            recall,
            revision_seq: 1,
            sent_messages: Vec::new(),
            github: None,
            glossary_path: None,
            skill_path: None,
            rebuild_count: 1,
        }
    }

    pub fn from_sources(
        github: Option<GitHubFleets>,
        glossary_path: Option<PathBuf>,
        skill_path: Option<PathBuf>,
        sent_messages: Vec<String>,
    ) -> Self {
        let mut store = Self {
            pack: ContextPack::empty("ctx-0001"),
            recall: RecallIndex::default(),
            revision_seq: 0,
            sent_messages,
            github,
            glossary_path,
            skill_path,
            rebuild_count: 0,
        };
        store.rebuild_from_sources();
        store
    }

    pub fn for_sources(sources: &Sources) -> Self {
        let skill_path = sources
            .state_dir
            .as_ref()
            .map(|dir| dir.join("ghost").join("skill.json"));
        let glossary_path = sources.checkout.join("GLOSSARY.md");
        let glossary_opt = glossary_path.exists().then_some(glossary_path);
        Self::from_sources(
            Some(GitHubFleets::with_program(&sources.gh)),
            glossary_opt,
            skill_path,
            Vec::new(),
        )
    }

    pub fn pack(&self) -> &ContextPack {
        &self.pack
    }

    pub fn recall(&self) -> &RecallIndex {
        &self.recall
    }

    pub fn revision(&self) -> &str {
        &self.pack.revision
    }

    pub fn rebuild_count(&self) -> u64 {
        self.rebuild_count
    }

    pub fn refresh_records(&mut self) -> &str {
        self.rebuild_from_sources();
        self.revision()
    }

    pub fn update_turns(
        &mut self,
        session_id: String,
        agent: String,
        mut turns: Vec<Turn>,
    ) -> &str {
        if turns.len() > 3 {
            let start = turns.len() - 3;
            turns = turns.split_off(start);
        }
        for turn in &turns {
            if turn.role == TurnRole::User {
                self.ingest_sent_message(&turn.text);
            }
        }
        self.pack.conversation = ConversationContext {
            session_id,
            agent,
            turns,
        };
        if self.has_sources() {
            self.rebuild_from_sources();
        } else {
            self.rebuild_recall();
        }
        self.revision()
    }

    pub fn record_sent_message(&mut self, text: String) -> &str {
        self.ingest_sent_message(&text);
        self.rebuild_recall();
        self.revision()
    }

    fn has_sources(&self) -> bool {
        self.github.is_some() || self.glossary_path.is_some() || self.skill_path.is_some()
    }

    fn ingest_sent_message(&mut self, text: &str) {
        let trimmed = text.trim();
        if trimmed.is_empty() || self.sent_messages.iter().any(|m| m == trimmed) {
            return;
        }
        if self.sent_messages.len() >= MAX_SENT_MESSAGES {
            self.sent_messages.remove(0);
        }
        self.sent_messages.push(trimmed.to_owned());
        add_phrase(&mut self.pack.skill, trimmed);
    }

    fn rebuild_recall(&mut self) {
        self.revision_seq += 1;
        self.pack.revision = format!("ctx-{:04}", self.revision_seq);
        self.recall = RecallIndex::build(&self.pack, &self.sent_messages);
        self.rebuild_count += 1;
    }

    fn rebuild_from_sources(&mut self) {
        self.revision_seq += 1;
        let revision = format!("ctx-{:04}", self.revision_seq);

        let mut skill = self
            .skill_path
            .as_deref()
            .and_then(load_skill_file)
            .unwrap_or_default();
        for msg in &self.sent_messages {
            add_phrase(&mut skill, msg);
        }

        let glossary = self
            .glossary_path
            .as_deref()
            .and_then(load_glossary_file)
            .unwrap_or_default();

        let open_work = match self.github.as_ref().map(read_open_work) {
            Some(Some(read)) => read,
            Some(None) => self.pack.open_work.clone(),
            None => OpenWork::default(),
        };

        self.pack = ContextPack {
            schema: SCHEMA_ID.to_owned(),
            kind: "context_pack".to_owned(),
            revision,
            skill,
            glossary,
            open_work,
            conversation: self.pack.conversation.clone(),
        };
        self.recall = RecallIndex::build(&self.pack, &self.sent_messages);
        self.rebuild_count += 1;
    }
}

fn load_skill_file(path: &Path) -> Option<SkillContext> {
    let text = fs::read_to_string(path).ok()?;
    serde_json::from_str::<SkillContext>(&text).ok()
}

fn load_glossary_file(path: &Path) -> Option<Vec<GlossaryEntry>> {
    let text = fs::read_to_string(path).ok()?;
    Some(parse_glossary(&text))
}

fn bold_definition(line: &str) -> Option<(&str, &str)> {
    let rest = line.strip_prefix("**")?;
    let (term, after) = rest.split_once("**")?;
    let meaning = after.strip_prefix(':')?;
    let term = term.trim();
    (!term.is_empty()).then_some((term, meaning.trim()))
}

fn parse_glossary(text: &str) -> Vec<GlossaryEntry> {
    let mut entries: Vec<GlossaryEntry> = Vec::new();
    let mut open = false;

    for raw_line in text.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') {
            open = false;
            continue;
        }
        if let Some((term, meaning)) = bold_definition(line) {
            entries.push(GlossaryEntry {
                term: term.to_owned(),
                meaning: meaning.to_owned(),
            });
            open = true;
            continue;
        }
        if line.starts_with('|') && line.ends_with('|') {
            open = false;
            let cells: Vec<&str> = line.trim_matches('|').split('|').map(str::trim).collect();
            if cells.len() >= 2 {
                let term = cells[0].trim_matches('`').trim_matches('*').trim();
                let meaning = cells[1].trim();
                if !term.is_empty()
                    && !meaning.is_empty()
                    && !term.eq_ignore_ascii_case("term")
                    && !term.eq_ignore_ascii_case("word")
                    && !term.chars().all(|c| c == '-' || c == ':')
                {
                    entries.push(GlossaryEntry {
                        term: term.to_owned(),
                        meaning: meaning.to_owned(),
                    });
                }
            }
            continue;
        }
        if open && let Some(last) = entries.last_mut() {
            if !last.meaning.is_empty() {
                last.meaning.push(' ');
            }
            last.meaning.push_str(line);
        }
    }

    entries.retain(|e| !e.meaning.is_empty());
    entries
}

fn add_phrase(skill: &mut SkillContext, text: &str) {
    let trimmed = text.trim();
    if !trimmed.is_empty()
        && trimmed.len() <= 120
        && !skill
            .phrases
            .iter()
            .any(|p| p.eq_ignore_ascii_case(trimmed))
    {
        skill.phrases.push(trimmed.to_owned());
    }
}

fn read_open_work(github: &GitHubFleets) -> Option<OpenWork> {
    let deadline = Instant::now() + RECORDS_READ_BUDGET;
    let listed = github.issues(deadline).ok()?;
    Some(open_work_from_issues(&listed.rows))
}

fn open_work_from_issues(rows: &[IssueRow]) -> OpenWork {
    let mut specs = Vec::new();
    let mut tickets = Vec::new();
    let mut grills = Vec::new();

    for row in rows {
        if row.state != IssueState::Open {
            continue;
        }
        let number = row.number.get();
        let title = row.title.trim();
        if title.is_empty() {
            continue;
        }
        extract_grills(&row.body, &mut grills);

        let is_spec = row.sub_issues.total > 0 || title.to_ascii_lowercase().contains("spec:");
        if is_spec {
            specs.push(SpecEntry {
                number,
                title: title.to_owned(),
            });
        } else {
            let action = format!("approve #{number} and merge");
            tickets.push(TicketEntry {
                number,
                title: title.to_owned(),
                action,
            });
        }
    }

    OpenWork {
        specs,
        tickets,
        grills,
    }
}

fn extract_grills(body: &str, out: &mut Vec<GrillEntry>) {
    for raw_line in body.lines() {
        let line = raw_line.trim();

        if line.starts_with('|') && line.ends_with('|') {
            let cells: Vec<&str> = line.trim_matches('|').split('|').map(str::trim).collect();
            if cells.len() >= 3 {
                let code = cells[0].trim_matches('`').trim_matches('*').trim();
                let question = cells[1].trim();
                let recommended = cells[2].trim_matches('`').trim();
                if is_grill_code(code) && !question.is_empty() && !recommended.is_empty() {
                    push_unique_grill(out, code, question, recommended);
                }
            }
        }
    }
}

fn is_grill_code(code: &str) -> bool {
    let mut chars = code.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    first.is_ascii_uppercase()
        && code.len() >= 2
        && code.len() <= 8
        && chars.all(|c| c.is_ascii_digit())
}

fn push_unique_grill(out: &mut Vec<GrillEntry>, code: &str, question: &str, recommended: &str) {
    if !out.iter().any(|g| g.code == code) {
        out.push(GrillEntry {
            code: code.to_owned(),
            question: question.to_owned(),
            recommended: recommended.to_owned(),
        });
    }
}
