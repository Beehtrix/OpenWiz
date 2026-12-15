use std::collections::HashSet;
use std::ffi::OsStr;
use std::fmt;
use std::fs::File;
use std::io::{self, Read, Write};
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use rustix::fs::{self as at, AtFlags, CWD, FileType, Mode, OFlags};
use rustix::io::Errno;
use serde::{Deserialize, Serialize};

pub const RELATIVE_PATH: &str = ".openwiz/usage/history.v1.jsonl";
pub const RETENTION_DAYS: i64 = 14;
pub const RETENTION_SECS: i64 = RETENTION_DAYS * 86_400;

const MAX_HISTORY_BYTES: usize = 16 * 1024 * 1024;
const SAFE_OPEN: OFlags = OFlags::NOFOLLOW
    .union(OFlags::NONBLOCK)
    .union(OFlags::CLOEXEC);
static TEMP_COUNTER: AtomicU64 = AtomicU64::new(0);

pub fn history_path(home_checkout: &Path) -> PathBuf {
    home_checkout.join(RELATIVE_PATH)
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HistoryError(pub String);

impl fmt::Display for HistoryError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for HistoryError {}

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

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum TargetUnit {
    Percent,
    Seconds,
    Credits,
    Dollars,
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

pub fn load(path: &Path) -> Result<Vec<LaneReading>, HistoryError> {
    let name = history_name(path)?;
    match history_directory(path, false)? {
        Some(directory) => load_at(&directory, name),
        None => Ok(Vec::new()),
    }
}

fn load_at(directory: &File, name: &OsStr) -> Result<Vec<LaneReading>, HistoryError> {
    if !history_exists(directory, name)? {
        return Ok(Vec::new());
    }
    let fd = match at::openat(directory, name, SAFE_OPEN | OFlags::RDONLY, Mode::empty()) {
        Ok(fd) => fd,
        Err(Errno::NOENT) => return Ok(Vec::new()),
        Err(err) => return Err(io_error("open", err.into())),
    };
    let file = File::from(fd);
    let metadata = file.metadata().map_err(|e| io_error("inspect", e))?;
    if !metadata.is_file() {
        return Err(not_regular());
    }
    if metadata.len() > MAX_HISTORY_BYTES as u64 {
        return Err(too_large());
    }
    let mut bytes = Vec::new();
    file.take(MAX_HISTORY_BYTES as u64 + 1)
        .read_to_end(&mut bytes)
        .map_err(|e| io_error("read", e))?;
    if bytes.len() > MAX_HISTORY_BYTES {
        return Err(too_large());
    }
    let text = std::str::from_utf8(&bytes)
        .map_err(|_| HistoryError("Usage history is not UTF-8.".to_owned()))?;
    if text.is_empty() {
        return Ok(Vec::new());
    }
    let trimmed = text.strip_suffix('\n').unwrap_or(text);
    let mut entries = Vec::new();
    for (idx, line) in trimmed.split('\n').enumerate() {
        let line = line.strip_suffix('\r').unwrap_or(line);
        let value = crate::json_once::parse(line.as_bytes(), false).map_err(|_| {
            HistoryError(format!("Usage history line {} is not valid JSON.", idx + 1))
        })?;
        let reading: LaneReading = serde_json::from_value(value).map_err(|_| {
            HistoryError(format!(
                "Usage history line {} does not match usage v1 lane shape.",
                idx + 1
            ))
        })?;
        validate_reading(&reading)
            .map_err(|e| HistoryError(format!("Usage history line {}: {}", idx + 1, e.0)))?;
        entries.push(reading);
    }
    Ok(entries)
}

pub fn record(
    path: &Path,
    now_utc: &str,
    readings: &[LaneReading],
) -> Result<Vec<LaneReading>, HistoryError> {
    let now_secs = parse_utc(now_utc)?;
    let cutoff = now_secs
        .checked_sub(RETENTION_SECS)
        .ok_or_else(|| HistoryError("retention timestamp underflow".to_owned()))?;
    for reading in readings {
        validate_reading(reading)?;
    }
    let name = history_name(path)?;
    let directory = history_directory(path, true)?
        .ok_or_else(|| HistoryError("Usage history directory is missing.".to_owned()))?;
    // DATA LOSS: Lock across the read and replacement so concurrent writers keep both updates.
    directory
        .lock()
        .map_err(|e| io_error("lock directory for", e))?;
    let existing = load_at(&directory, name)?;
    let mut kept = Vec::with_capacity(existing.len() + readings.len());
    for entry in existing.into_iter().chain(readings.iter().cloned()) {
        if parse_utc(&entry.checked_at)? >= cutoff {
            kept.push(entry);
        }
    }
    let mut body = Vec::new();
    for entry in &kept {
        let line = serde_json::to_vec(entry)
            .map_err(|_| HistoryError("Could not serialize usage history.".to_owned()))?;
        if body.len() + line.len() + 1 > MAX_HISTORY_BYTES {
            return Err(too_large());
        }
        body.extend_from_slice(&line);
        body.push(b'\n');
    }
    write_atomic(&directory, name, &body)?;
    Ok(kept)
}

pub fn parse_utc(text: &str) -> Result<i64, HistoryError> {
    let b = text.as_bytes();
    if b.len() != 20
        || b[4] != b'-'
        || b[7] != b'-'
        || b[10] != b'T'
        || b[13] != b':'
        || b[16] != b':'
        || b[19] != b'Z'
    {
        return Err(HistoryError(
            "timestamp must be UTC YYYY-MM-DDTHH:MM:SSZ".to_owned(),
        ));
    }
    let year = parse_digits(&b[0..4])?;
    let month = parse_digits(&b[5..7])?;
    let day = parse_digits(&b[8..10])?;
    let hour = parse_digits(&b[11..13])?;
    let minute = parse_digits(&b[14..16])?;
    let second = parse_digits(&b[17..19])?;
    if !(1..=12).contains(&month)
        || day < 1
        || day > days_in_month(year, month)
        || hour > 23
        || minute > 59
        || second > 59
    {
        return Err(HistoryError(
            "timestamp has an out-of-range calendar field".to_owned(),
        ));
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

fn parse_digits(bytes: &[u8]) -> Result<i64, HistoryError> {
    let mut value = 0i64;
    for &ch in bytes {
        if !ch.is_ascii_digit() {
            return Err(HistoryError(
                "timestamp must be UTC YYYY-MM-DDTHH:MM:SSZ".to_owned(),
            ));
        }
        value = value * 10 + i64::from(ch - b'0');
    }
    Ok(value)
}

fn days_in_month(year: i64, month: i64) -> i64 {
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => {
            if (year % 4 == 0 && year % 100 != 0) || year % 400 == 0 {
                29
            } else {
                28
            }
        }
        _ => 0,
    }
}

fn validate_reading(reading: &LaneReading) -> Result<i64, HistoryError> {
    if !is_driver_name(&reading.driver) {
        return Err(HistoryError("invalid driver name".to_owned()));
    }
    let is_plan = validate_lane_id(&reading.lane, &reading.driver)?;
    if !is_public_text(&reading.label) || !is_public_text(&reading.source) {
        return Err(HistoryError(
            "label and source must be public text".to_owned(),
        ));
    }
    let checked_at = parse_utc(&reading.checked_at)?;
    let mut window_labels = HashSet::with_capacity(reading.windows.len());
    for window in &reading.windows {
        if !is_public_text(&window.label) || !window_labels.insert(window.label.as_str()) {
            return Err(HistoryError(
                "window labels must be unique public text".to_owned(),
            ));
        }
        if !window.used_percent.is_finite() || !(0.0..=100.0).contains(&window.used_percent) {
            return Err(HistoryError(
                "used_percent must be between 0 and 100".to_owned(),
            ));
        }
        if let Some(resets_at) = &window.resets_at {
            parse_utc(resets_at)?;
        }
    }
    match reading.status {
        LaneStatus::SignedIn => {
            if reading.windows.is_empty() {
                return Err(HistoryError(
                    "signed-in lane needs at least one window".to_owned(),
                ));
            }
            if reading.reason.is_some() || reading.message.is_some() {
                return Err(HistoryError(
                    "signed-in lane must not set reason or message".to_owned(),
                ));
            }
        }
        LaneStatus::SignedOut => {
            if !reading.windows.is_empty()
                || reading.reason.is_some()
                || reading.message.is_some()
                || reading.left.is_some()
                || reading.pace.is_some()
            {
                return Err(HistoryError(
                    "signed-out lane must omit windows, reason, message, left and pace".to_owned(),
                ));
            }
        }
        LaneStatus::Unavailable => {
            let reason = reading
                .reason
                .ok_or_else(|| HistoryError("unavailable lane requires reason".to_owned()))?;
            if !reading.windows.is_empty() || reading.left.is_some() || reading.pace.is_some() {
                return Err(HistoryError(
                    "unavailable lane must omit windows, left and pace".to_owned(),
                ));
            }
            if let Some(message) = &reading.message
                && message != reason.fixed_message()
            {
                return Err(HistoryError(
                    "unavailable message must match fixed reason text".to_owned(),
                ));
            }
        }
    }
    if let Some(left) = &reading.left
        && (!is_plan || !left.amount.is_finite() || left.amount < 0.0)
    {
        return Err(HistoryError(
            "left requires a plan lane and nonnegative amount".to_owned(),
        ));
    }
    if reading.target.is_some() != reading.margin.is_some() {
        return Err(HistoryError(
            "target and margin must appear together".to_owned(),
        ));
    }
    if let Some(target) = &reading.target {
        if !target.amount.is_finite()
            || target.amount <= 0.0
            || (target.unit == TargetUnit::Percent && target.amount > 100.0)
        {
            return Err(HistoryError("target amount is out of range".to_owned()));
        }
        parse_utc(&target.by)?;
    }
    if let Some(margin) = reading.margin
        && (!margin.is_finite() || margin < 0.0)
    {
        return Err(HistoryError("margin must be nonnegative".to_owned()));
    }
    if reading.pace.is_some() && reading.target.is_none() {
        return Err(HistoryError("pace requires target".to_owned()));
    }
    Ok(checked_at)
}

fn validate_lane_id(lane: &str, driver: &str) -> Result<bool, HistoryError> {
    if lane.len() > 120 || !is_public_text(lane) {
        return Err(HistoryError("invalid lane id".to_owned()));
    }
    let mut parts = lane.split(':');
    let (Some(drv), Some(kind), Some(account), None) =
        (parts.next(), parts.next(), parts.next(), parts.next())
    else {
        return Err(HistoryError(
            "lane id must have three colon-separated parts".to_owned(),
        ));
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
        return Err(HistoryError(
            "lane id does not match usage v1 format".to_owned(),
        ));
    }
    Ok(kind == "plan")
}

fn is_driver_name(text: &str) -> bool {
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

fn is_public_text(text: &str) -> bool {
    if text.is_empty() || text.bytes().any(|b| b < 0x20 || b == 0x7f || b == b'@') {
        return false;
    }
    let mut token_run = 0usize;
    for b in text.bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'+' | b'=' | b'_' | b'-') {
            token_run += 1;
            if token_run >= 40 {
                return false;
            }
        } else {
            token_run = 0;
        }
    }
    for bad in ["github_pat_", "glpat-", "-----BEGIN"] {
        if text.contains(bad) {
            return false;
        }
    }
    let bytes = text.as_bytes();
    for (i, _) in text.char_indices() {
        let at_boundary = i == 0 || !bytes[i - 1].is_ascii_alphanumeric();
        let rest = &text[i..];
        if at_boundary {
            for prefix in [
                "acct_", "org_", "usr_", "mch_", "prj_", "proj_", "thr_", "auto_",
            ] {
                if let Some(tail) = rest.strip_prefix(prefix)
                    && tail
                        .bytes()
                        .next()
                        .is_some_and(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
                {
                    return false;
                }
            }
        }
        if let Some(tail) = rest.strip_prefix("sk-")
            && tail
                .bytes()
                .take(16)
                .filter(|b| b.is_ascii_alphanumeric() || *b == b'_' || *b == b'-')
                .count()
                == 16
        {
            return false;
        }
        if rest.len() >= 20
            && matches!(
                &rest.as_bytes()[..4],
                b"ghp_" | b"gho_" | b"ghu_" | b"ghs_" | b"ghr_"
            )
            && rest.as_bytes()[4..20].iter().all(u8::is_ascii_alphanumeric)
        {
            return false;
        }
        if rest.len() >= 5
            && rest.starts_with("xox")
            && matches!(rest.as_bytes()[3], b'a' | b'b' | b'p' | b'r' | b's')
            && rest.as_bytes()[4] == b'-'
        {
            return false;
        }
        if let Some(tail) = rest.strip_prefix("AKIA")
            && tail.len() >= 16
            && tail.as_bytes()[..16]
                .iter()
                .all(|b| b.is_ascii_digit() || b.is_ascii_uppercase())
        {
            return false;
        }
        if let Some(tail) = rest.strip_prefix("AIza")
            && tail.len() >= 20
            && tail.as_bytes()[..20]
                .iter()
                .all(|b| b.is_ascii_alphanumeric() || *b == b'_' || *b == b'-')
        {
            return false;
        }
        if let Some(tail) = rest.strip_prefix("eyJ")
            && let Some(dot) = tail.find('.')
            && dot >= 8
            && tail.as_bytes()[..dot]
                .iter()
                .all(|b| b.is_ascii_alphanumeric() || *b == b'_' || *b == b'-')
        {
            return false;
        }
    }
    true
}

fn history_name(path: &Path) -> Result<&OsStr, HistoryError> {
    if path.components().any(|part| part == Component::ParentDir) {
        return Err(HistoryError("Usage history path contains '..'.".to_owned()));
    }
    path.file_name()
        .ok_or_else(|| HistoryError("Usage history path has no file name.".to_owned()))
}

fn history_directory(path: &Path, create: bool) -> Result<Option<File>, HistoryError> {
    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    let flags = SAFE_OPEN | OFlags::RDONLY | OFlags::DIRECTORY;
    let start = if parent.is_absolute() { "/" } else { "." };
    let mut dir = at::openat(CWD, start, flags, Mode::empty())
        .map_err(|e| io_error("open directory for", e.into()))?;
    for part in parent.components() {
        let Component::Normal(name) = part else {
            continue;
        };
        let next = match at::openat(&dir, name, flags, Mode::empty()) {
            Err(Errno::NOENT) if !create => return Ok(None),
            Err(Errno::NOENT) => {
                match at::mkdirat(&dir, name, Mode::RWXU) {
                    Ok(()) | Err(Errno::EXIST) => {}
                    Err(e) => return Err(io_error("create directory for", e.into())),
                }
                at::openat(&dir, name, flags, Mode::empty())
            }
            result => result,
        };
        dir = next.map_err(|e| io_error("open directory for", e.into()))?;
    }
    Ok(Some(File::from(dir)))
}

fn history_exists(directory: &File, name: &OsStr) -> Result<bool, HistoryError> {
    match at::statat(directory, name, AtFlags::SYMLINK_NOFOLLOW) {
        Ok(stat) if FileType::from_raw_mode(stat.st_mode).is_file() => Ok(true),
        Ok(_) => Err(not_regular()),
        Err(Errno::NOENT) => Ok(false),
        Err(e) => Err(io_error("inspect", e.into())),
    }
}

fn write_atomic(directory: &File, name: &OsStr, body: &[u8]) -> Result<(), HistoryError> {
    let seq = TEMP_COUNTER.fetch_add(1, Ordering::Relaxed);
    let temp = format!(".history.{}.{seq}.tmp", std::process::id());
    let fd = at::openat(
        directory,
        temp.as_str(),
        SAFE_OPEN | OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL,
        Mode::RUSR | Mode::WUSR,
    )
    .map_err(|e| io_error("create temporary file for", e.into()))?;
    let mut file = File::from(fd);
    let synced = file.write_all(body).and_then(|()| file.sync_all());
    drop(file);
    let replacement = synced.map_err(|e| io_error("write", e)).and_then(|()| {
        history_exists(directory, name)?;
        at::renameat(directory, temp.as_str(), directory, name)
            .map_err(|e| io_error("replace", e.into()))
    });
    if let Err(error) = replacement {
        let _ = at::unlinkat(directory, temp.as_str(), AtFlags::empty());
        return Err(error);
    }
    directory.sync_all().map_err(|e| io_error("sync", e))
}

fn not_regular() -> HistoryError {
    HistoryError("Usage history must be a regular file and must not be a symlink.".to_owned())
}

fn too_large() -> HistoryError {
    HistoryError(format!("Usage history exceeds {MAX_HISTORY_BYTES} bytes."))
}

fn io_error(what: &str, e: io::Error) -> HistoryError {
    HistoryError(format!("Could not {what} usage history ({}).", e.kind()))
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::os::unix::fs::PermissionsExt;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicU64, Ordering};

    use super::*;

    fn temp_dir(tag: &str) -> PathBuf {
        static COUNTER: AtomicU64 = AtomicU64::new(0);
        let id = COUNTER.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().canonicalize().unwrap().join(format!(
            "openwiz-usage-history-{tag}-{}-{id}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).expect("create temp dir");
        dir
    }

    fn signed_in(lane: &str, label: &str, used_percent: f64, checked_at: &str) -> LaneReading {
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
                used_percent,
                resets_at: Some("2030-01-31T00:00:00Z".to_owned()),
            }],
            checked_at: checked_at.to_owned(),
            left: None,
            target: None,
            pace: None,
            margin: None,
        }
    }

    #[test]
    fn missing_history_returns_empty_without_writing() {
        let dir = temp_dir("missing");
        let path = history_path(&dir);

        let entries = load(&path).expect("missing history should load empty");
        assert!(entries.is_empty());
        assert!(!path.exists(), "load must not create the history file");
        assert!(
            !dir.join(".openwiz").exists(),
            "load must not create parent directories"
        );

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn reading_leaves_existing_file_untouched() {
        let dir = temp_dir("readonly");
        let path = history_path(&dir);
        fs::create_dir_all(path.parent().expect("parent")).expect("mkdir");
        let line = r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":"2030-01-13T00:00:00Z"}],"checked_at":"2030-01-10T00:00:00Z"}"#;
        let initial = format!("{line}\n");
        fs::write(&path, &initial).expect("write fixture");

        let entries = load(&path).expect("load existing");
        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0].lane, "local:claude:demo");
        assert_eq!(entries[0].windows[0].used_percent, 20.0);
        assert_eq!(fs::read_to_string(&path).expect("re-read"), initial);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn history_read_accepts_the_byte_limit_and_refuses_one_byte_over() {
        let dir = temp_dir("size-boundary");
        let path = history_path(&dir);
        let reading = signed_in("local:claude:demo", "demo", 15.0, "2030-01-20T00:00:00Z");
        record(
            &path,
            "2030-01-20T00:00:00Z",
            std::slice::from_ref(&reading),
        )
        .unwrap();
        let mut line = fs::read(&path).unwrap();
        assert_eq!(line.pop(), Some(b'\n'));
        line.resize(MAX_HISTORY_BYTES - 1, b' ');
        line.push(b'\n');
        fs::write(&path, &line).unwrap();
        assert_eq!(load(&path).unwrap(), vec![reading]);
        line.push(b'\n');
        fs::write(&path, &line).unwrap();
        assert_eq!(load(&path), Err(too_large()));
        assert_eq!(record(&path, "2030-01-20T00:00:00Z", &[]), Err(too_large()));
        assert_eq!(fs::read(&path).unwrap(), line);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn record_preserves_fresh_appends_new_and_trims_at_14_day_boundary() {
        let dir = temp_dir("retention");
        let path = history_path(&dir);

        let too_old = signed_in("local:claude:demo", "demo", 10.0, "2030-01-09T23:59:59Z");
        let exact_edge = signed_in("local:claude:demo", "demo", 20.0, "2030-01-10T00:00:00Z");
        let fresh = signed_in("local:codex:work", "work", 35.5, "2030-01-20T12:00:00Z");

        record(
            &path,
            "2030-01-20T12:00:00Z",
            &[too_old, exact_edge.clone(), fresh.clone()],
        )
        .expect("seed history");

        let new_a = signed_in("local:claude:demo", "demo", 42.0, "2030-01-24T00:00:00Z");
        let new_b = LaneReading {
            lane: "boat:plan:demo".to_owned(),
            label: "demo".to_owned(),
            driver: "boat".to_owned(),
            source: "boat limits".to_owned(),
            status: LaneStatus::SignedIn,
            reason: None,
            message: None,
            windows: vec![UsageWindow {
                label: "Period".to_owned(),
                used_percent: 55.0,
                resets_at: Some("2030-02-01T00:00:00Z".to_owned()),
            }],
            checked_at: "2030-01-24T00:00:00Z".to_owned(),
            left: Some(PlanBalance {
                amount: 5400.0,
                unit: BalanceUnit::Seconds,
            }),
            target: None,
            pace: None,
            margin: None,
        };

        let kept = record(
            &path,
            "2030-01-24T00:00:00Z",
            &[new_a.clone(), new_b.clone()],
        )
        .expect("record at retention boundary");
        assert_eq!(kept, vec![exact_edge, fresh, new_a, new_b]);

        let raw = fs::read_to_string(&path).expect("read jsonl");
        let lines: Vec<&str> = raw.lines().collect();
        assert_eq!(lines.len(), 4);
        assert!(raw.ends_with('\n'));
        assert_eq!(load(&path).expect("reload"), kept);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn failed_update_preserves_prior_history() {
        let dir = temp_dir("failed-update");
        let path = history_path(&dir);
        let initial = signed_in("local:claude:demo", "demo", 15.0, "2030-01-20T00:00:00Z");
        record(
            &path,
            "2030-01-20T00:00:00Z",
            std::slice::from_ref(&initial),
        )
        .expect("seed");
        let before = fs::read_to_string(&path).expect("before bytes");

        let mut invalid = signed_in("local:claude:demo", "demo", 101.0, "2030-01-21T00:00:00Z");
        assert!(record(&path, "2030-01-21T00:00:00Z", &[invalid.clone()]).is_err());
        assert_eq!(fs::read_to_string(&path).expect("after invalid"), before);
        assert_eq!(
            load(&path).expect("reload after invalid"),
            vec![initial.clone()]
        );

        invalid.windows[0].used_percent = 50.0;
        let permissions = fs::metadata(&path).expect("history metadata").permissions();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o000)).expect("hide history");
        let read_result = record(
            &path,
            "2030-01-21T00:00:00Z",
            std::slice::from_ref(&invalid),
        );
        fs::set_permissions(&path, permissions).expect("restore history permissions");
        assert!(
            read_result.is_err(),
            "unreadable history must fail recording"
        );
        assert_eq!(fs::read_to_string(&path).expect("after read error"), before);

        let parent = path.parent().expect("parent");
        fs::set_permissions(parent, fs::Permissions::from_mode(0o500)).expect("chmod 0500");
        let io_result = record(
            &path,
            "2030-01-21T00:00:00Z",
            std::slice::from_ref(&invalid),
        );
        fs::set_permissions(parent, fs::Permissions::from_mode(0o700)).expect("restore 0700");
        assert!(io_result.is_err(), "read-only dir must fail recording");
        assert_eq!(fs::read_to_string(&path).expect("after io error"), before);
        assert_eq!(
            load(&path).expect("reload after io error"),
            vec![initial.clone()]
        );

        let expected = vec![initial, invalid.clone()];
        assert_eq!(
            record(&path, "2030-01-21T00:00:00Z", &[invalid]).expect("retry recording"),
            expected
        );
        assert_eq!(load(&path).expect("reload after retry"), expected);
        assert!(
            fs::read_to_string(&path)
                .expect("after retry")
                .starts_with(&before)
        );

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn rejects_invalid_and_duplicate_key_records() {
        let dir = temp_dir("invalid");
        let path = history_path(&dir);
        fs::create_dir_all(path.parent().expect("parent")).expect("mkdir");

        let bad_cases = [
            r#"{"lane":"local:claude:demo","lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":null}],"checked_at":"2030-01-10T00:00:00Z"}"#,
            r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":null}],"checked_at":"2030-01-10T00:00:00Z","email":"synthetic"}"#,
            r#"{"lane":"local:claude:demo","label":"demo","driver":"boat","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":null}],"checked_at":"2030-01-10T00:00:00Z"}"#,
            r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"openwiz usage","status":"unavailable","windows":[],"checked_at":"2030-01-10T00:00:00Z","reason":"no-usage-command","message":"raw text"}"#,
            r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"openwiz usage","status":"unavailable","windows":[{"label":"Weekly","used_percent":0,"resets_at":null}],"checked_at":"2030-01-10T00:00:00Z","reason":"no-usage-command"}"#,
            r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":null}],"checked_at":"2030-02-30T00:00:00Z"}"#,
            r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":null}],"checked_at":"2030-01-10T00:00:00Z","left":{"amount":10,"unit":"seconds"}}"#,
            r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":null}],"checked_at":"2030-01-10T00:00:00Z","target":{"amount":60,"unit":"percent","by":"2030-01-11T00:00:00Z"}}"#,
            r#"{"lane":"local:claude:demo","label":"demo","driver":"local","source":"claude /usage","status":"signed-in","windows":[{"label":"Weekly","used_percent":20,"resets_at":null}],"checked_at":"2030-01-10T00:00:00Z","pace":"behind"}"#,
        ];

        for (idx, line) in bad_cases.iter().enumerate() {
            fs::write(&path, format!("{line}\n")).expect("write bad case");
            assert!(
                load(&path).is_err(),
                "bad case {idx} should be rejected: {line}"
            );
        }

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn leap_year_utf8_and_directory_paths_behave_safely() {
        assert_eq!(parse_utc("1970-01-01T00:00:00Z").expect("epoch"), 0);
        assert!(parse_utc("2028-02-29T12:00:00Z").is_ok());
        assert!(parse_utc("2029-02-29T12:00:00Z").is_err());

        let dir = temp_dir("dir-refusal");
        assert!(load(&dir).is_err());

        let path = history_path(&dir);
        let utf8_reading = signed_in("local:claude:demo", "café", 25.0, "2030-01-24T00:00:00Z");
        let kept = record(
            &path,
            "2030-01-24T00:00:00Z",
            std::slice::from_ref(&utf8_reading),
        )
        .expect("utf8 label");
        assert_eq!(kept, vec![utf8_reading]);

        let _ = fs::remove_dir_all(&dir);
    }
}
