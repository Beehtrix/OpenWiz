use std::collections::{BTreeMap, HashSet};
use std::fmt::Write as _;

use serde::{Deserialize, Serialize};

use crate::usage_pace::{Pace, classify_pace};

pub const SCHEMA: &str = "openwiz.usage.v1";
pub const READER_SOURCE: &str = "openwiz usage";

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct UsageResponse {
    pub schema: String,
    pub lanes: Vec<LaneReading>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum LaneStatus {
    #[serde(rename = "signed-in")]
    SignedIn,
    #[serde(rename = "signed-out")]
    SignedOut,
    #[serde(rename = "unavailable")]
    Unavailable,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum UnavailableReason {
    #[serde(rename = "no-usage-command")]
    NoUsageCommand,
    #[serde(rename = "no-meter")]
    NoMeter,
    #[serde(rename = "probe-failed")]
    ProbeFailed,
    #[serde(rename = "driver-off")]
    DriverOff,
}

impl UnavailableReason {
    pub fn fixed_message(self) -> &'static str {
        match self {
            Self::NoUsageCommand => "the driver has no usage command",
            Self::NoMeter => "this harness has no meter command",
            Self::ProbeFailed => "probe failed",
            Self::DriverOff => "driver off",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum BalanceUnit {
    Seconds,
    Credits,
    Dollars,
}

impl BalanceUnit {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Seconds => "seconds",
            Self::Credits => "credits",
            Self::Dollars => "dollars",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum TargetUnit {
    Percent,
    Seconds,
    Credits,
    Dollars,
}

impl TargetUnit {
    pub fn matches_balance(self, unit: BalanceUnit) -> bool {
        matches!(
            (self, unit),
            (Self::Seconds, BalanceUnit::Seconds)
                | (Self::Credits, BalanceUnit::Credits)
                | (Self::Dollars, BalanceUnit::Dollars)
        )
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum BudgetPace {
    #[serde(rename = "on pace")]
    OnPace,
    #[serde(rename = "ahead")]
    Ahead,
    #[serde(rename = "behind")]
    Behind,
}

impl BudgetPace {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::OnPace => "on pace",
            Self::Ahead => "ahead",
            Self::Behind => "behind",
        }
    }
}

impl From<Pace> for BudgetPace {
    fn from(pace: Pace) -> Self {
        match pace {
            Pace::OnPace => Self::OnPace,
            Pace::Ahead => Self::Ahead,
            Pace::Behind => Self::Behind,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct UsageWindow {
    pub label: String,
    pub used_percent: f64,
    pub resets_at: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PlanBalance {
    pub amount: f64,
    pub unit: BalanceUnit,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BudgetTarget {
    pub amount: f64,
    pub unit: TargetUnit,
    pub by: String,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LaneReading {
    pub lane: String,
    pub label: String,
    pub driver: String,
    pub source: String,
    pub status: LaneStatus,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<UnavailableReason>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub message: Option<String>,
    pub windows: Vec<UsageWindow>,
    pub checked_at: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub left: Option<PlanBalance>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub target: Option<BudgetTarget>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pace: Option<BudgetPace>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub margin: Option<f64>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct BudgetRevision {
    pub version: u64,
    pub changed_at: String,
    pub budgets: BTreeMap<String, BudgetTarget>,
}

pub fn unavailable_lane(
    lane: String,
    label: String,
    driver: String,
    reason: UnavailableReason,
    checked_at: String,
) -> LaneReading {
    LaneReading {
        lane,
        label,
        driver,
        source: READER_SOURCE.to_owned(),
        status: LaneStatus::Unavailable,
        reason: Some(reason),
        message: Some(reason.fixed_message().to_owned()),
        windows: Vec::new(),
        checked_at,
        left: None,
        target: None,
        pace: None,
        margin: None,
    }
}

pub fn merge_lanes(primary: Vec<LaneReading>, secondary: Vec<LaneReading>) -> Vec<LaneReading> {
    let mut by_id: BTreeMap<String, LaneReading> = BTreeMap::new();
    for lane in primary {
        insert_newer(&mut by_id, lane, false);
    }
    for lane in secondary {
        insert_newer(&mut by_id, lane, true);
    }
    let mut lanes: Vec<LaneReading> = by_id.into_values().collect();
    lanes.sort_by(|a, b| a.label.cmp(&b.label).then_with(|| a.lane.cmp(&b.lane)));
    lanes
}

fn insert_newer(by_id: &mut BTreeMap<String, LaneReading>, incoming: LaneReading, strict: bool) {
    let incoming_at = parse_utc(&incoming.checked_at).unwrap_or(i64::MIN);
    match by_id.get(&incoming.lane) {
        Some(existing) => {
            let existing_at = parse_utc(&existing.checked_at).unwrap_or(i64::MIN);
            let replace = if strict {
                incoming_at > existing_at
            } else {
                incoming_at >= existing_at
            };
            if replace {
                by_id.insert(incoming.lane.clone(), incoming);
            }
        }
        None => {
            by_id.insert(incoming.lane.clone(), incoming);
        }
    }
}

pub fn default_margin(target: &BudgetTarget) -> f64 {
    match target.unit {
        TargetUnit::Percent => 5.0,
        TargetUnit::Seconds | TargetUnit::Credits | TargetUnit::Dollars => 0.05 * target.amount,
    }
}

pub fn target_set_at(
    revisions: &[BudgetRevision],
    lane: &str,
    current: &BudgetTarget,
) -> Option<i64> {
    if revisions.is_empty() {
        return None;
    }
    let mut idx = revisions.len() - 1;
    if revisions[idx].budgets.get(lane) != Some(current) {
        return None;
    }
    while idx > 0 && revisions[idx - 1].budgets.get(lane) == Some(current) {
        idx -= 1;
    }
    if idx == 0 && revisions[0].version > 1 {
        return None;
    }
    parse_utc(&revisions[idx].changed_at).ok()
}

pub fn attach_budgets_and_pace(
    lanes: &mut [LaneReading],
    revisions: &[BudgetRevision],
    history: &[LaneReading],
) {
    let current_budgets = revisions.last().map(|rev| &rev.budgets);
    for lane in lanes {
        lane.target = None;
        lane.margin = None;
        lane.pace = None;
        let Some(target) = current_budgets.and_then(|b| b.get(&lane.lane)) else {
            continue;
        };
        let margin = default_margin(target);
        lane.target = Some(target.clone());
        lane.margin = Some(margin);
        if lane.status == LaneStatus::SignedIn {
            lane.pace = compute_pace(lane, target, margin, revisions, history);
        }
    }
}

fn compute_pace(
    lane: &LaneReading,
    target: &BudgetTarget,
    margin: f64,
    revisions: &[BudgetRevision],
    history: &[LaneReading],
) -> Option<BudgetPace> {
    let set_secs = target_set_at(revisions, &lane.lane, target)?;
    let by_secs = parse_utc(&target.by).ok()?;
    let curr_secs = parse_utc(&lane.checked_at).ok()?;
    if set_secs >= by_secs {
        return None;
    }
    let mut candidates: Vec<(i64, usize, &LaneReading)> = history
        .iter()
        .enumerate()
        .filter(|(_, entry)| entry.lane == lane.lane && entry.status == LaneStatus::SignedIn)
        .filter_map(|(idx, entry)| {
            let secs = parse_utc(&entry.checked_at).ok()?;
            (secs <= set_secs).then_some((secs, idx, entry))
        })
        .collect();
    candidates.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| b.1.cmp(&a.1)));

    let ctx = PaceContext {
        target,
        set_secs,
        by_secs,
        margin,
    };
    for (base_secs, _, baseline) in candidates {
        if let Some(pace) = compare_reading(baseline, base_secs, lane, curr_secs, &ctx) {
            return Some(pace);
        }
    }
    None
}

struct PaceContext<'a> {
    target: &'a BudgetTarget,
    set_secs: i64,
    by_secs: i64,
    margin: f64,
}

fn compare_reading(
    baseline: &LaneReading,
    base_secs: i64,
    current: &LaneReading,
    curr_secs: i64,
    ctx: &PaceContext<'_>,
) -> Option<BudgetPace> {
    let target = ctx.target;
    if target.unit == TargetUnit::Percent {
        let mut best: Option<(i64, &str, f64, f64)> = None;
        for cw in &current.windows {
            let Some(resets) = cw.resets_at.as_deref() else {
                continue;
            };
            let Ok(reset_secs) = parse_utc(resets) else {
                continue;
            };
            if reset_secs < ctx.by_secs || base_secs >= reset_secs || curr_secs >= reset_secs {
                continue;
            }
            let Some(bw) = baseline
                .windows
                .iter()
                .find(|w| w.label == cw.label && w.resets_at.as_deref() == Some(resets))
            else {
                continue;
            };
            let replace = match best {
                None => true,
                Some((best_reset, best_label, ..)) => {
                    (reset_secs, cw.label.as_str()) < (best_reset, best_label)
                }
            };
            if replace {
                best = Some((
                    reset_secs,
                    cw.label.as_str(),
                    bw.used_percent,
                    cw.used_percent,
                ));
            }
        }
        let (_, _, base_pct, curr_pct) = best?;
        return Some(
            classify_pace(
                (base_pct, ctx.set_secs),
                (curr_pct, curr_secs),
                (target.amount, ctx.by_secs),
                ctx.margin,
            )
            .into(),
        );
    }

    let curr_left = current.left.as_ref()?;
    let base_left = baseline.left.as_ref()?;
    if !target.unit.matches_balance(curr_left.unit) || !target.unit.matches_balance(base_left.unit)
    {
        return None;
    }
    if base_left.amount < curr_left.amount {
        return None;
    }
    let comparable_period = current.windows.iter().any(|cw| {
        let Some(resets) = cw.resets_at.as_deref() else {
            return false;
        };
        let Ok(reset_secs) = parse_utc(resets) else {
            return false;
        };
        base_secs < reset_secs
            && curr_secs < reset_secs
            && baseline
                .windows
                .iter()
                .any(|bw| bw.label == cw.label && bw.resets_at.as_deref() == Some(resets))
    });
    if !comparable_period {
        return None;
    }
    let spent = base_left.amount - curr_left.amount;
    Some(
        classify_pace(
            (0.0, ctx.set_secs),
            (spent, curr_secs),
            (target.amount, ctx.by_secs),
            ctx.margin,
        )
        .into(),
    )
}

pub fn format_human(response: &UsageResponse) -> String {
    if response.lanes.is_empty() {
        return "no usage lanes\n".to_owned();
    }
    let mut out = String::new();
    for lane in &response.lanes {
        let label = clean_inline(&lane.label);
        match lane.status {
            LaneStatus::SignedIn => {
                out.push_str(&label);
                for window in &lane.windows {
                    let resets = window
                        .resets_at
                        .as_deref()
                        .map(clean_inline)
                        .unwrap_or_else(|| "none".to_owned());
                    let _ = write!(
                        out,
                        " · {}% of {} · resets {resets}",
                        format_number(window.used_percent),
                        clean_inline(&window.label),
                    );
                }
                if let Some(left) = &lane.left {
                    let _ = write!(
                        out,
                        " · {} {} left",
                        format_number(left.amount),
                        left.unit.as_str()
                    );
                }
                if let Some(pace) = lane.pace {
                    let _ = write!(out, " · {}", pace.as_str());
                }
                out.push('\n');
            }
            LaneStatus::SignedOut => {
                let _ = writeln!(out, "{label} · signed-out");
            }
            LaneStatus::Unavailable => {
                let msg = lane
                    .message
                    .as_deref()
                    .or_else(|| lane.reason.map(UnavailableReason::fixed_message))
                    .unwrap_or("probe failed");
                let _ = writeln!(out, "{label} · unavailable: {}", clean_inline(msg));
            }
        }
    }
    out
}

fn format_number(value: f64) -> String {
    if value == 0.0 {
        "0".to_owned()
    } else if value.fract() == 0.0 {
        format!("{value:.0}")
    } else {
        format!("{value}")
    }
}

fn clean_inline(text: &str) -> String {
    text.chars()
        .map(|c| if c.is_control() { '?' } else { c })
        .collect()
}

pub fn validate_lane(reading: &LaneReading) -> Result<(String, String), &'static str> {
    if !is_driver_name(&reading.driver) {
        return Err("invalid driver name");
    }
    let (kind, account) = parse_lane_id(&reading.lane, &reading.driver)?;
    if !is_public_text(&reading.label) || !is_public_text(&reading.source) {
        return Err("label and source must be public text");
    }
    parse_utc(&reading.checked_at)?;
    let mut labels = HashSet::with_capacity(reading.windows.len());
    for window in &reading.windows {
        if !is_public_text(&window.label) || !labels.insert(window.label.as_str()) {
            return Err("window labels must be unique public text");
        }
        if !window.used_percent.is_finite() || !(0.0..=100.0).contains(&window.used_percent) {
            return Err("used_percent must be between 0 and 100");
        }
        if let Some(resets_at) = &window.resets_at {
            parse_utc(resets_at)?;
        }
    }
    match reading.status {
        LaneStatus::SignedIn => {
            if reading.windows.is_empty() || reading.reason.is_some() || reading.message.is_some() {
                return Err("invalid signed-in lane");
            }
        }
        LaneStatus::SignedOut => {
            if !reading.windows.is_empty()
                || reading.reason.is_some()
                || reading.message.is_some()
                || reading.left.is_some()
                || reading.pace.is_some()
            {
                return Err("invalid signed-out lane");
            }
        }
        LaneStatus::Unavailable => {
            let reason = reading.reason.ok_or("unavailable lane requires reason")?;
            if !reading.windows.is_empty() || reading.left.is_some() || reading.pace.is_some() {
                return Err("invalid unavailable lane");
            }
            if let Some(message) = &reading.message
                && message != reason.fixed_message()
            {
                return Err("unavailable message must match fixed reason text");
            }
        }
    }
    if let Some(left) = &reading.left
        && (kind != "plan" || !left.amount.is_finite() || left.amount < 0.0)
    {
        return Err("left requires a plan lane and nonnegative amount");
    }
    if reading.target.is_some() != reading.margin.is_some() {
        return Err("target and margin must appear together");
    }
    if let Some(target) = &reading.target {
        if !target.amount.is_finite()
            || target.amount <= 0.0
            || (target.unit == TargetUnit::Percent && target.amount > 100.0)
        {
            return Err("target amount is out of range");
        }
        parse_utc(&target.by)?;
    }
    if let Some(margin) = reading.margin
        && (!margin.is_finite() || margin < 0.0)
    {
        return Err("margin must be nonnegative");
    }
    if reading.pace.is_some() && reading.target.is_none() {
        return Err("pace requires target");
    }
    Ok((kind.to_owned(), account.to_owned()))
}

pub fn parse_lane_id<'a>(lane: &'a str, driver: &str) -> Result<(&'a str, &'a str), &'static str> {
    if lane.len() > 120 || !is_public_text(lane) {
        return Err("invalid lane id");
    }
    let mut parts = lane.split(':');
    let (Some(drv), Some(kind), Some(account), None) =
        (parts.next(), parts.next(), parts.next(), parts.next())
    else {
        return Err("lane id must have three colon-separated parts");
    };
    if drv != driver
        || kind.is_empty()
        || !kind
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
        || account.is_empty()
        || account.len() > 32
        || !account
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
    {
        return Err("lane id does not match usage v1 format");
    }
    Ok((kind, account))
}

pub fn is_driver_name(text: &str) -> bool {
    !text.is_empty()
        && text.len() <= 40
        && is_public_text(text)
        && text.split('-').all(|part| {
            !part.is_empty()
                && part
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        })
}

pub fn is_public_text(text: &str) -> bool {
    if text.is_empty() || text.bytes().any(|b| b < 0x20 || b == 0x7f || b == b'@') {
        return false;
    }
    let mut run = 0usize;
    for b in text.bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'+' | b'=' | b'_' | b'-') {
            run += 1;
            if run >= 40 {
                return false;
            }
        } else {
            run = 0;
        }
    }
    if ["github_pat_", "glpat-", "-----BEGIN"]
        .iter()
        .any(|bad| text.contains(bad))
    {
        return false;
    }
    let bytes = text.as_bytes();
    for (i, _) in text.char_indices() {
        let rest = &text[i..];
        if (i == 0 || !bytes[i - 1].is_ascii_alphanumeric())
            && [
                "acct_", "org_", "usr_", "mch_", "prj_", "proj_", "thr_", "auto_",
            ]
            .iter()
            .any(|p| {
                rest.strip_prefix(p).is_some_and(|t| {
                    t.bytes()
                        .next()
                        .is_some_and(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
                })
            })
        {
            return false;
        }
        if rest.strip_prefix("sk-").is_some_and(|t| {
            t.bytes()
                .take(16)
                .filter(|b| b.is_ascii_alphanumeric() || *b == b'_' || *b == b'-')
                .count()
                == 16
        }) || (rest.len() >= 20
            && matches!(
                &rest.as_bytes()[..4],
                b"ghp_" | b"gho_" | b"ghu_" | b"ghs_" | b"ghr_"
            )
            && rest.as_bytes()[4..20].iter().all(u8::is_ascii_alphanumeric))
            || (rest.len() >= 5
                && rest.starts_with("xox")
                && matches!(rest.as_bytes()[3], b'a' | b'b' | b'p' | b'r' | b's')
                && rest.as_bytes()[4] == b'-')
            || rest.strip_prefix("AKIA").is_some_and(|t| {
                t.len() >= 16
                    && t.as_bytes()[..16]
                        .iter()
                        .all(|b| b.is_ascii_digit() || b.is_ascii_uppercase())
            })
            || rest.strip_prefix("AIza").is_some_and(|t| {
                t.len() >= 20
                    && t.as_bytes()[..20]
                        .iter()
                        .all(|b| b.is_ascii_alphanumeric() || *b == b'_' || *b == b'-')
            })
            || rest.strip_prefix("eyJ").is_some_and(|t| {
                t.find('.').is_some_and(|dot| {
                    dot >= 8
                        && t.as_bytes()[..dot]
                            .iter()
                            .all(|b| b.is_ascii_alphanumeric() || *b == b'_' || *b == b'-')
                })
            })
        {
            return false;
        }
    }
    true
}

pub fn parse_utc(text: &str) -> Result<i64, &'static str> {
    let b = text.as_bytes();
    if b.len() != 20
        || b[4] != b'-'
        || b[7] != b'-'
        || b[10] != b'T'
        || b[13] != b':'
        || b[16] != b':'
        || b[19] != b'Z'
    {
        return Err("timestamp must be UTC YYYY-MM-DDTHH:MM:SSZ");
    }
    let digits = |slice: &[u8]| -> Result<i64, &'static str> {
        let mut val = 0i64;
        for &ch in slice {
            if !ch.is_ascii_digit() {
                return Err("timestamp must be UTC YYYY-MM-DDTHH:MM:SSZ");
            }
            val = val * 10 + i64::from(ch - b'0');
        }
        Ok(val)
    };
    let (year, month, day, hour, minute, second) = (
        digits(&b[0..4])?,
        digits(&b[5..7])?,
        digits(&b[8..10])?,
        digits(&b[11..13])?,
        digits(&b[14..16])?,
        digits(&b[17..19])?,
    );
    let max_day = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if (year % 4 == 0 && year % 100 != 0) || year % 400 == 0 => 29,
        2 => 28,
        _ => return Err("timestamp has an out-of-range calendar field"),
    };
    if day < 1 || day > max_day || hour > 23 || minute > 59 || second > 59 {
        return Err("timestamp has an out-of-range calendar field");
    }
    let y = year - i64::from(month <= 2);
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let m = month + if month > 2 { -3 } else { 9 };
    let doy = (153 * m + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146_097 + doe - 719_468;
    Ok(days * 86_400 + hour * 3_600 + minute * 60 + second)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample(lane: &str, label: &str, checked_at: &str, used: f64) -> LaneReading {
        LaneReading {
            lane: lane.to_owned(),
            label: label.to_owned(),
            driver: lane.split(':').next().unwrap_or("local").to_owned(),
            source: "claude /usage".to_owned(),
            status: LaneStatus::SignedIn,
            reason: None,
            message: None,
            windows: vec![UsageWindow {
                label: "Weekly".to_owned(),
                used_percent: used,
                resets_at: Some("2030-01-13T00:00:00Z".to_owned()),
            }],
            checked_at: checked_at.to_owned(),
            left: None,
            target: None,
            pace: None,
            margin: None,
        }
    }

    #[test]
    fn merge_prefers_driver_on_equal_or_newer_and_secondary_when_strictly_newer() {
        let driver = vec![sample(
            "local:claude:demo",
            "demo",
            "2030-01-10T12:00:00Z",
            40.0,
        )];
        let older_extra = vec![sample(
            "local:claude:demo",
            "demo",
            "2030-01-10T12:00:00Z",
            90.0,
        )];
        assert_eq!(
            merge_lanes(driver.clone(), older_extra)[0].windows[0].used_percent,
            40.0
        );

        let newer_extra = vec![sample(
            "local:claude:demo",
            "demo",
            "2030-01-10T12:05:00Z",
            55.0,
        )];
        assert_eq!(
            merge_lanes(driver, newer_extra)[0].windows[0].used_percent,
            55.0
        );
    }

    #[test]
    fn target_set_at_omits_pace_when_budget_predates_retained_history() {
        let target = BudgetTarget {
            amount: 60.0,
            unit: TargetUnit::Percent,
            by: "2030-01-11T00:00:00Z".to_owned(),
        };
        let mut budgets = BTreeMap::new();
        budgets.insert("local:claude:demo".to_owned(), target.clone());
        let revisions = vec![
            BudgetRevision {
                version: 2,
                changed_at: "2030-01-10T00:00:00Z".to_owned(),
                budgets: budgets.clone(),
            },
            BudgetRevision {
                version: 3,
                changed_at: "2030-01-10T01:00:00Z".to_owned(),
                budgets: budgets.clone(),
            },
        ];
        assert_eq!(
            target_set_at(&revisions, "local:claude:demo", &target),
            None
        );

        let introduced_v2 = vec![
            BudgetRevision {
                version: 1,
                changed_at: "2030-01-09T00:00:00Z".to_owned(),
                budgets: BTreeMap::new(),
            },
            BudgetRevision {
                version: 2,
                changed_at: "2030-01-10T00:00:00Z".to_owned(),
                budgets: budgets.clone(),
            },
            BudgetRevision {
                version: 3,
                changed_at: "2030-01-10T06:00:00Z".to_owned(),
                budgets,
            },
        ];
        assert_eq!(
            target_set_at(&introduced_v2, "local:claude:demo", &target),
            parse_utc("2030-01-10T00:00:00Z").ok()
        );
    }

    #[test]
    fn pace_picks_earliest_matching_reset_and_omits_when_set_after_deadline_or_signed_out() {
        let target = BudgetTarget {
            amount: 60.0,
            unit: TargetUnit::Percent,
            by: "2030-01-11T00:00:00Z".to_owned(),
        };
        let mut budgets = BTreeMap::new();
        budgets.insert("local:claude:demo".to_owned(), target);
        let revisions = vec![BudgetRevision {
            version: 1,
            changed_at: "2030-01-10T00:00:00Z".to_owned(),
            budgets: budgets.clone(),
        }];
        let mut base = sample("local:claude:demo", "demo", "2030-01-10T00:00:00Z", 20.0);
        base.windows.push(UsageWindow {
            label: "Monthly".to_owned(),
            used_percent: 5.0,
            resets_at: Some("2030-02-01T00:00:00Z".to_owned()),
        });
        let mut curr = sample("local:claude:demo", "demo", "2030-01-10T12:00:00Z", 45.01);
        curr.windows.push(UsageWindow {
            label: "Monthly".to_owned(),
            used_percent: 5.0,
            resets_at: Some("2030-02-01T00:00:00Z".to_owned()),
        });
        let mut lanes = vec![curr];
        attach_budgets_and_pace(&mut lanes, &revisions, &[base.clone()]);
        assert_eq!(lanes[0].pace, Some(BudgetPace::Ahead));

        let late_revisions = vec![BudgetRevision {
            version: 1,
            changed_at: "2030-01-11T00:00:00Z".to_owned(),
            budgets,
        }];
        attach_budgets_and_pace(&mut lanes, &late_revisions, &[base.clone()]);
        assert!(
            lanes[0].target.is_some() && lanes[0].margin == Some(5.0) && lanes[0].pace.is_none()
        );

        let mut signed_out = vec![LaneReading {
            lane: "local:claude:demo".to_owned(),
            label: "demo".to_owned(),
            driver: "local".to_owned(),
            source: "claude /usage".to_owned(),
            status: LaneStatus::SignedOut,
            reason: None,
            message: None,
            windows: Vec::new(),
            checked_at: "2030-01-10T12:00:00Z".to_owned(),
            left: None,
            target: None,
            pace: None,
            margin: None,
        }];
        attach_budgets_and_pace(&mut signed_out, &revisions, &[base]);
        assert!(
            signed_out[0].target.is_some()
                && signed_out[0].margin == Some(5.0)
                && signed_out[0].pace.is_none()
        );
        assert_eq!(
            format_human(&UsageResponse {
                schema: SCHEMA.to_owned(),
                lanes: signed_out,
            }),
            "demo · signed-out\n"
        );
        assert_eq!(
            format_human(&UsageResponse {
                schema: SCHEMA.to_owned(),
                lanes: Vec::new(),
            }),
            "no usage lanes\n"
        );
    }
}
