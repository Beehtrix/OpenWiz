use serde::Serialize;

pub const SCHEMA: &str = "openwiz.context-window.v1";
pub const WINDOW_DAYS: u32 = 14;

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Report {
    pub schema: &'static str,
    pub kind: &'static str,
    pub read_at: String,
    pub project: Project,
    pub window: Window,
    pub estimate: Estimate,
    pub agents: Vec<AgentEntry>,
    pub recommendations: Vec<Recommendation>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Project {
    pub folder: String,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Window {
    pub days: u32,
    pub from: String,
    pub to: String,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Estimate {
    pub method: &'static str,
    pub label: &'static str,
    pub margins: Margins,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Margins {
    pub claude: Margin,
    pub gpt: Margin,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
#[serde(tag = "status", rename_all = "kebab-case")]
pub enum Margin {
    Unmeasured,
    Measured {
        low_percent: i64,
        high_percent: i64,
        measured_on: String,
        counter: String,
    },
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "kebab-case")]
pub enum AgentName {
    ClaudeCode,
    Codex,
}

impl AgentName {
    pub const ALL: [AgentName; 2] = [AgentName::ClaudeCode, AgentName::Codex];

    pub fn id(self) -> &'static str {
        match self {
            AgentName::ClaudeCode => "claude-code",
            AgentName::Codex => "codex",
        }
    }

    pub fn display(self) -> &'static str {
        match self {
            AgentName::ClaudeCode => "Claude Code",
            AgentName::Codex => "Codex",
        }
    }
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct AgentEntry {
    pub agent: AgentName,
    #[serde(flatten)]
    pub state: AgentState,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
#[serde(tag = "status", rename_all = "kebab-case")]
pub enum AgentState {
    Installed {
        config_folder: ConfigFolder,
        items: Vec<Item>,
        totals: Totals,
    },
    NotInstalled,
    Unknown {
        reason: AgentUnknown,
    },
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum ConfigFolder {
    Default,
    Moved,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum AgentUnknown {
    NotRead,
    Unreadable,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Item {
    pub kind: Kind,
    pub name: String,
    pub origin: Origin,
    pub loads: Loads,
    pub tokens: Tokens,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub triggers: Option<Triggers>,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "kebab-case")]
pub enum Kind {
    Skill,
    InstructionFile,
    ToolServer,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "kebab-case")]
pub enum Origin {
    User,
    Project,
    Plugin,
    Openwiz,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "kebab-case")]
pub enum Loads {
    Launch,
    OnDemand,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(tag = "state", rename_all = "kebab-case")]
pub enum Tokens {
    Estimate { value: u64 },
    Unknown { reason: TokensUnknown },
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum TokensUnknown {
    NotStarted,
    Unreadable,
    NotRead,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(tag = "state", rename_all = "kebab-case")]
pub enum Triggers {
    Count { value: u64 },
    Unknown { reason: TriggersUnknown },
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum TriggersUnknown {
    UnparseableLog,
    Unreadable,
    NotRead,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
pub struct Totals {
    pub known_tokens: u64,
    pub unknown_items: u64,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Recommendation {
    pub id: String,
    pub agent: AgentName,
    pub action: Action,
    pub skills: Vec<String>,
    pub tokens_saved: u64,
    pub reason: String,
    pub apply: Applicability,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum Action {
    TurnOffForProject,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
#[serde(tag = "state", rename_all = "kebab-case")]
pub enum Applicability {
    CanApply { setting: Setting },
    CantApply { reason: String },
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
pub struct Setting {
    pub file: &'static str,
    pub key: &'static str,
}

pub const CLAUDE_SETTING: Setting = Setting {
    file: ".claude/settings.local.json",
    key: "skillOverrides",
};

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Answer {
    pub schema: &'static str,
    pub kind: AnswerKind,
    pub id: String,
    #[serde(flatten)]
    pub outcome: Outcome,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum AnswerKind {
    Apply,
    Undo,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
#[serde(tag = "outcome", rename_all = "kebab-case")]
pub enum Outcome {
    Preview {
        agent: AgentName,
        setting: Setting,
        changes: Vec<Change>,
    },
    Applied {
        agent: AgentName,
        setting: Setting,
        changes: Vec<Change>,
        undo_id: String,
    },
    Restored {
        agent: AgentName,
        setting: Setting,
        changes: Vec<Change>,
    },
    Refused {
        reason: Refusal,
        message: String,
    },
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum Refusal {
    NotBuilt,
    UnknownId,
    CantApply,
    ChangedSinceApply,
    UnreadableSetting,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Change {
    pub skill: String,
    pub from: SettingValue,
    pub to: SettingValue,
}

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum SettingValue {
    Absent,
    On,
    NameOnly,
    UserInvocableOnly,
    Off,
}
