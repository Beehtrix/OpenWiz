use std::fmt;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Starter<'a> {
    T3,
    Harness(&'a str),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StarterError {
    Missing,
    Invalid,
}

impl fmt::Display for StarterError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Missing => "starter is required",
            Self::Invalid => "starter must be t3 or harness:<name>",
        })
    }
}

impl std::error::Error for StarterError {}

impl<'a> Starter<'a> {
    pub fn parse(value: Option<&'a str>) -> Result<Self, StarterError> {
        let value = value.ok_or(StarterError::Missing)?;
        if value == "t3" {
            return Ok(Self::T3);
        }
        value
            .strip_prefix("harness:")
            .filter(|name| !name.is_empty() && !name.chars().any(char::is_control))
            .map(Self::Harness)
            .ok_or(StarterError::Invalid)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum DraftTrigger {
    Cron { cron: String, timezone: String },
    In(String),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LoopDraft {
    pub id: String,
    pub name: String,
    pub trigger: DraftTrigger,
    pub body: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DraftError(pub String);

impl fmt::Display for DraftError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for DraftError {}

impl LoopDraft {
    pub fn render_markdown(&self) -> String {
        let trigger_json = match &self.trigger {
            DraftTrigger::Cron { cron, timezone } => {
                format!(
                    "{{\"cron\": {}, \"timezone\": {}}}",
                    json_quote(cron),
                    json_quote(timezone)
                )
            }
            DraftTrigger::In(delay) => format!("{{\"in\": {}}}", json_quote(delay)),
        };
        format!(
            "---\nid: {}\nname: {}\ntrigger: {}\nthread: \"new\"\nsecrets: []\npriority: 3\n---\n{}\n",
            json_quote(&self.id),
            json_quote(&self.name),
            trigger_json,
            self.body.trim_end_matches('\n')
        )
    }
}

fn json_quote(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                use fmt::Write as _;
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn is_valid_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 64
        && id.as_bytes()[0]
            .is_ascii_lowercase()
            .then_some(())
            .is_some()
            | id.as_bytes()[0].is_ascii_digit()
        && id
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

fn is_valid_timezone(tz: &str) -> bool {
    if tz == "UTC" {
        return true;
    }
    let mut parts = tz.split('/');
    let Some(first) = parts.next() else {
        return false;
    };
    let rest: Vec<&str> = parts.collect();
    !rest.is_empty()
        && first
            .as_bytes()
            .first()
            .is_some_and(u8::is_ascii_alphabetic)
        && first
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'+' | b'-'))
        && rest.iter().all(|p| {
            !p.is_empty()
                && p.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'+' | b'-'))
        })
}

fn slugify(text: &str) -> String {
    let mut out = String::new();
    let mut prev_dash = true;
    for ch in text.chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_lowercase());
            prev_dash = false;
        } else if !prev_dash && !out.is_empty() {
            out.push('-');
            prev_dash = true;
        }
        if out.len() >= 64 {
            break;
        }
    }
    while out.ends_with('-') {
        out.pop();
    }
    if out.is_empty() {
        "custom-loop".to_owned()
    } else {
        out
    }
}

fn parse_clock_time(raw: &str, prefer_pm: bool) -> Option<(u8, u8)> {
    let cleaned = raw
        .trim_end_matches([',', '.', ';', ':'])
        .to_ascii_lowercase();
    let (body, ampm) = if let Some(b) = cleaned.strip_suffix("am") {
        (b, Some(false))
    } else if let Some(b) = cleaned.strip_suffix("pm") {
        (b, Some(true))
    } else {
        (cleaned.as_str(), None)
    };
    let (h_str, m_str) = match body.split_once(':') {
        Some((h, m)) => (h, m),
        None => (body, "0"),
    };
    let mut hour: u8 = h_str.parse().ok()?;
    let minute: u8 = m_str.parse().ok()?;
    if minute > 59 {
        return None;
    }
    match ampm {
        Some(false) => {
            if hour == 0 || hour > 12 {
                return None;
            }
            if hour == 12 {
                hour = 0;
            }
        }
        Some(true) => {
            if hour == 0 || hour > 12 {
                return None;
            }
            if hour < 12 {
                hour += 12;
            }
        }
        None => {
            if hour > 23 {
                return None;
            }
            if prefer_pm && (1..=11).contains(&hour) {
                hour += 12;
            }
        }
    }
    Some((hour, minute))
}

fn weekday_num(word: &str) -> Option<&'static str> {
    match word.trim_end_matches([',', '.']) {
        "sunday" | "sundays" => Some("0"),
        "monday" | "mondays" => Some("1"),
        "tuesday" | "tuesdays" => Some("2"),
        "wednesday" | "wednesdays" => Some("3"),
        "thursday" | "thursdays" => Some("4"),
        "friday" | "fridays" => Some("5"),
        "saturday" | "saturdays" => Some("6"),
        "weekday" | "weekdays" => Some("1-5"),
        _ => None,
    }
}

fn parse_schedule_phrase(description: &str, timezone: &str) -> Option<DraftTrigger> {
    let lower = description.to_ascii_lowercase();
    let words: Vec<&str> = lower.split_whitespace().collect();

    for i in 0..words.len() {
        let w = words[i].trim_end_matches([',', '.']);
        if w == "in"
            && let Some(next) = words.get(i + 1)
        {
            let token = next.trim_end_matches([',', '.']);
            if let Some(unit) = token
                .bytes()
                .last()
                .filter(|b| matches!(b, b'm' | b'h' | b'd'))
                && let Ok(n) = token[..token.len() - 1].parse::<u32>()
                && n >= 1
            {
                return Some(DraftTrigger::In(format!("{n}{}", unit as char)));
            }
        }
        if w == "every" {
            if let Some(num_raw) = words.get(i + 1)
                && let Ok(n) = num_raw.parse::<u32>()
                && let Some(unit_raw) = words.get(i + 2)
            {
                let unit = unit_raw.trim_end_matches([',', '.']);
                if matches!(unit, "minute" | "minutes" | "min" | "mins") && (1..=59).contains(&n) {
                    let cron = if n == 1 {
                        "* * * * *".to_owned()
                    } else {
                        format!("*/{n} * * * *")
                    };
                    return Some(DraftTrigger::Cron {
                        cron,
                        timezone: timezone.to_owned(),
                    });
                }
                if matches!(unit, "hour" | "hours" | "hr" | "hrs") && (1..=23).contains(&n) {
                    let cron = if n == 1 {
                        "0 * * * *".to_owned()
                    } else {
                        format!("0 */{n} * * *")
                    };
                    return Some(DraftTrigger::Cron {
                        cron,
                        timezone: timezone.to_owned(),
                    });
                }
            }
            if let Some(next_raw) = words.get(i + 1) {
                let next = next_raw.trim_end_matches([',', '.']);
                if next == "hour" {
                    return Some(DraftTrigger::Cron {
                        cron: "0 * * * *".to_owned(),
                        timezone: timezone.to_owned(),
                    });
                }
                let at_time = |idx: usize, prefer_pm: bool| -> Option<(u8, u8)> {
                    if words.get(idx).copied() == Some("at") {
                        let raw = words.get(idx + 1)?;
                        if let Some(ampm) = words
                            .get(idx + 2)
                            .map(|s| s.trim_end_matches([',', '.']))
                            .filter(|s| matches!(*s, "am" | "pm"))
                        {
                            return parse_clock_time(&format!("{raw}{ampm}"), prefer_pm);
                        }
                        return parse_clock_time(raw, prefer_pm);
                    }
                    None
                };
                if let Some(dow) = weekday_num(next) {
                    let (h, m) = at_time(i + 2, false).unwrap_or((9, 0));
                    return Some(DraftTrigger::Cron {
                        cron: format!("{m} {h} * * {dow}"),
                        timezone: timezone.to_owned(),
                    });
                }
                if matches!(next, "morning" | "evening" | "night" | "day") {
                    let prefer_pm = next == "evening";
                    let default_hm = match next {
                        "morning" => (8, 0),
                        "evening" => (18, 0),
                        "night" => (2, 0),
                        _ => (9, 0),
                    };
                    let (h, m) = at_time(i + 2, prefer_pm).unwrap_or(default_hm);
                    return Some(DraftTrigger::Cron {
                        cron: format!("{m} {h} * * *"),
                        timezone: timezone.to_owned(),
                    });
                }
            }
        }
        if w == "hourly" {
            return Some(DraftTrigger::Cron {
                cron: "0 * * * *".to_owned(),
                timezone: timezone.to_owned(),
            });
        }
        if w == "nightly" {
            return Some(DraftTrigger::Cron {
                cron: "0 2 * * *".to_owned(),
                timezone: timezone.to_owned(),
            });
        }
        if w == "daily" {
            let (h, m) = if words.get(i + 1).copied() == Some("at") {
                words
                    .get(i + 2)
                    .and_then(|t| parse_clock_time(t, false))
                    .unwrap_or((9, 0))
            } else {
                (9, 0)
            };
            return Some(DraftTrigger::Cron {
                cron: format!("{m} {h} * * *"),
                timezone: timezone.to_owned(),
            });
        }
    }
    None
}

pub fn draft_from_description(
    description: &str,
    id_override: Option<&str>,
    name_override: Option<&str>,
    timezone: &str,
    cron_override: Option<&str>,
) -> Result<LoopDraft, DraftError> {
    let trimmed = description.trim();
    if trimmed.is_empty()
        || trimmed
            .bytes()
            .any(|b| b < 0x20 && b != b'\n' && b != b'\t' || b == 0x7f)
    {
        return Err(DraftError(
            "description must be non-empty text without control characters".to_owned(),
        ));
    }
    if !is_valid_timezone(timezone) {
        return Err(DraftError(format!("invalid timezone {timezone}")));
    }
    let trigger = if let Some(cron) = cron_override {
        let cron = cron.trim();
        if cron.split(' ').count() != 5 {
            return Err(DraftError("cron expression must have 5 fields".to_owned()));
        }
        DraftTrigger::Cron {
            cron: cron.to_owned(),
            timezone: timezone.to_owned(),
        }
    } else {
        parse_schedule_phrase(trimmed, timezone).ok_or_else(|| {
            DraftError(
                "could not infer a schedule from the description; include a cadence such as \"every morning at 8\" or pass --cron"
                    .to_owned(),
            )
        })?
    };

    let task_part = trimmed
        .split_once(',')
        .map(|(_, rest)| rest.trim())
        .filter(|s| !s.is_empty())
        .unwrap_or(trimmed);

    let id = match id_override {
        Some(raw) => {
            if !is_valid_id(raw) {
                return Err(DraftError(
                    "id must be 1..=64 lowercase letters, digits or hyphens".to_owned(),
                ));
            }
            raw.to_owned()
        }
        None => slugify(task_part),
    };

    let name = match name_override {
        Some(raw) => {
            let n = raw.trim();
            if n.is_empty() || n.len() > 100 || n.bytes().any(|b| b < 0x20 || b == 0x7f) {
                return Err(DraftError(
                    "name must be 1..=100 printable characters".to_owned(),
                ));
            }
            n.to_owned()
        }
        None => {
            let mut chars = task_part.chars();
            let mut title = String::new();
            if let Some(first) = chars.next() {
                for up in first.to_uppercase() {
                    title.push(up);
                }
                for ch in chars {
                    if ch == '\n' || ch == '\r' || ch.is_control() {
                        title.push(' ');
                    } else {
                        title.push(ch);
                    }
                    if title.len() >= 96 {
                        break;
                    }
                }
            }
            let title = title.trim().to_owned();
            if title.is_empty() { id.clone() } else { title }
        }
    };

    Ok(LoopDraft {
        id,
        name,
        trigger,
        body: trimmed.to_owned(),
    })
}

#[cfg(test)]
mod tests {
    use super::{Starter, StarterError};

    #[test]
    fn explicit_starters_preserve_the_exact_harness_name() {
        let cases = [
            ("t3", Starter::T3),
            (
                "harness:synthetic-harness",
                Starter::Harness("synthetic-harness"),
            ),
            (
                "harness: Synthetic:Harness é ",
                Starter::Harness(" Synthetic:Harness é "),
            ),
        ];

        for (value, expected) in cases {
            assert_eq!(Starter::parse(Some(value)), Ok(expected));
        }
    }

    #[test]
    fn missing_and_malformed_starters_are_refused() {
        let cases = [
            (None, StarterError::Missing),
            (Some(""), StarterError::Invalid),
            (Some("T3"), StarterError::Invalid),
            (Some(" t3 "), StarterError::Invalid),
            (Some("t3:synthetic"), StarterError::Invalid),
            (Some("harness"), StarterError::Invalid),
            (Some("harness:"), StarterError::Invalid),
            (Some("harness:synthetic\nname"), StarterError::Invalid),
            (Some("harness:synthetic\0name"), StarterError::Invalid),
            (Some("harness:synthetic\u{0085}name"), StarterError::Invalid),
        ];

        for (value, expected) in cases {
            assert_eq!(Starter::parse(value), Err(expected), "{value:?}");
        }
    }

    #[test]
    fn refusals_use_fixed_diagnostics() {
        let cases = [
            (None, "starter is required", "Missing"),
            (
                Some("synthetic-unrecognised"),
                "starter must be t3 or harness:<name>",
                "Invalid",
            ),
            (
                Some("harness:synthetic\nname"),
                "starter must be t3 or harness:<name>",
                "Invalid",
            ),
        ];

        for (value, display, debug) in cases {
            let error = Starter::parse(value).unwrap_err();
            assert_eq!(error.to_string(), display);
            assert_eq!(format!("{error:?}"), debug);
        }
    }
}
