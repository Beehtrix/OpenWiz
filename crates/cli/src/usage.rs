use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::{self, Read, Write};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Component, Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use openwiz_core::ops::Clock;
use openwiz_core::settings;
use openwiz_core::usage::{
    BalanceUnit, BudgetPace, BudgetRevision, BudgetTarget, LaneReading, LaneStatus, PlanBalance,
    SCHEMA, TargetUnit, UnavailableReason, UsageResponse, UsageWindow, attach_budgets_and_pace,
    format_human, is_driver_name, merge_lanes, parse_lane_id, unavailable_lane, validate_lane,
};
use serde_json::{Value, json};

use crate::response::{self, Request};
use crate::usage_history;
use crate::{EXIT_NOT_FOUND, EXIT_OK, EXIT_READ_FAILED, EXIT_USAGE, SystemClock, usage_args};

const SETTINGS_FILE: &str = ".openwiz/settings.json";
const DEFAULT_DRIVER_TIMEOUT: Duration = Duration::from_secs(95);
const MAX_DRIVER_STDOUT: usize = 1_048_576;
// PRIVACY: Copy only the inputs used to find signed-in tools and profiles.
const DRIVER_USAGE_ENV: &[&str] = &[
    "PATH",
    "HOME",
    "TMPDIR",
    "TZ",
    "XDG_CONFIG_HOME",
    "CLAUDE_CONFIG_DIR",
    "CODEX_HOME",
];

enum Failure {
    Missing,
    Read(String),
}

struct AccountEntry {
    label: String,
    harness: String,
    host: String,
    profile: Option<(String, String)>,
}

struct SettingsUsage {
    drivers: BTreeMap<String, bool>,
    accounts: Vec<AccountEntry>,
    revisions: Vec<BudgetRevision>,
}

pub fn run(args: &[String], stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let home = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
    let adapters = adapter_directory();
    run_in(
        &home,
        adapters.as_deref(),
        args,
        DEFAULT_DRIVER_TIMEOUT,
        &SystemClock,
        stdout,
        stderr,
    )
}

pub fn run_in(
    home: &Path,
    adapter_root: Option<&Path>,
    args: &[String],
    timeout: Duration,
    clock: &dyn Clock,
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> i32 {
    let request = Request {
        json: args.iter().any(|arg| arg == "--json"),
        command: "usage",
    };
    response::run(&request, stdout, stderr, |stdout, stderr| {
        let parsed = match usage_args::parse(args) {
            Ok(parsed) => parsed,
            Err(err) => {
                let _ = writeln!(stderr, "openwiz: {}", err.0);
                return EXIT_USAGE;
            }
        };
        let answer = match execute(home, adapter_root, parsed.record, timeout, clock) {
            Ok(answer) => answer,
            Err(failure) => {
                let (reason, code) = match failure {
                    Failure::Missing => ("Settings file is missing.".to_owned(), EXIT_NOT_FOUND),
                    Failure::Read(reason) => (reason, EXIT_READ_FAILED),
                };
                let _ = writeln!(stderr, "openwiz: {reason}");
                return code;
            }
        };
        let rendered = if parsed.json {
            match serde_json::to_string(&answer) {
                Ok(mut text) => {
                    text.push('\n');
                    text
                }
                Err(_) => {
                    let _ = writeln!(stderr, "openwiz: could not serialize usage answer");
                    return EXIT_READ_FAILED;
                }
            }
        } else {
            format_human(&answer)
        };
        if stdout
            .write_all(rendered.as_bytes())
            .and_then(|()| stdout.flush())
            .is_err()
        {
            return EXIT_READ_FAILED;
        }
        EXIT_OK
    })
}

fn execute(
    home: &Path,
    adapter_root: Option<&Path>,
    record: bool,
    timeout: Duration,
    clock: &dyn Clock,
) -> Result<UsageResponse, Failure> {
    let settings = load_settings(home)?;
    let hist_path = usage_history::history_path(home);
    let history: Vec<LaneReading> = usage_history::load(&hist_path)
        .map_err(|e| Failure::Read(e.0))?
        .iter()
        .map(from_history)
        .collect();
    let now_utc = crate::utc(clock.now());
    let current_budgets = settings
        .revisions
        .last()
        .map(|rev| &rev.budgets)
        .cloned()
        .unwrap_or_default();

    let mut collected = Vec::new();
    for (driver, &enabled) in &settings.drivers {
        let accounts: Vec<&AccountEntry> = settings
            .accounts
            .iter()
            .filter(|a| a.host == *driver)
            .collect();
        if !enabled {
            collected.extend(off_lanes(driver, &accounts, &current_budgets, &now_utc));
            continue;
        }
        let driver_lanes = read_enabled_driver(
            adapter_root,
            driver,
            &accounts,
            &current_budgets,
            timeout,
            &now_utc,
        );
        collected.extend(driver_lanes);
    }

    let mut lanes = merge_lanes(collected, Vec::new());
    attach_budgets_and_pace(&mut lanes, &settings.revisions, &history);

    if record {
        let to_store: Vec<usage_history::LaneReading> = lanes.iter().map(to_history).collect();
        usage_history::record(&hist_path, &now_utc, &to_store).map_err(|e| Failure::Read(e.0))?;
    }

    Ok(UsageResponse {
        schema: SCHEMA.to_owned(),
        lanes,
    })
}

fn load_settings(home: &Path) -> Result<SettingsUsage, Failure> {
    let bytes = match fs::read(home.join(SETTINGS_FILE)) {
        Ok(bytes) => bytes,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Err(Failure::Missing),
        Err(_) => return Err(Failure::Read("Cannot read settings file.".to_owned())),
    };
    let doc = crate::json_once::parse(&bytes, false)
        .map_err(|_| Failure::Read("Invalid settings JSON.".to_owned()))?;
    settings::read(&doc).map_err(|e| Failure::Read(e.to_owned()))?;

    let drivers = doc["drivers"]
        .as_object()
        .ok_or_else(|| Failure::Read("Invalid settings drivers.".to_owned()))?
        .iter()
        .map(|(k, v)| Ok::<_, &str>((k.clone(), v.as_bool().ok_or("bad driver flag")?)))
        .collect::<Result<BTreeMap<_, _>, _>>()
        .map_err(|_| Failure::Read("Invalid settings drivers.".to_owned()))?;

    let mut accounts = Vec::new();
    for (label, row) in doc["accounts"]
        .as_object()
        .ok_or_else(|| Failure::Read("Invalid settings accounts.".to_owned()))?
    {
        let harness = row["harness"]
            .as_str()
            .ok_or_else(|| Failure::Read("Invalid settings account.".to_owned()))?
            .to_owned();
        let host = row["host"]
            .as_str()
            .ok_or_else(|| Failure::Read("Invalid settings account.".to_owned()))?
            .to_owned();
        let profile = row.get("profile").and_then(Value::as_object).and_then(|p| {
            Some((
                p.get("variable")?.as_str()?.to_owned(),
                p.get("folder")?.as_str()?.to_owned(),
            ))
        });
        accounts.push(AccountEntry {
            label: label.clone(),
            harness,
            host,
            profile,
        });
    }

    let mut revisions = Vec::new();
    for snap in doc["history"]
        .as_array()
        .ok_or_else(|| Failure::Read("Invalid settings history.".to_owned()))?
    {
        revisions.push(parse_revision(snap)?);
    }
    revisions.push(parse_revision(&doc)?);

    Ok(SettingsUsage {
        drivers,
        accounts,
        revisions,
    })
}

fn parse_revision(snap: &Value) -> Result<BudgetRevision, Failure> {
    let version = snap["version"]
        .as_u64()
        .ok_or_else(|| Failure::Read("Invalid settings version.".to_owned()))?;
    let changed_at = snap["changed_at"]
        .as_str()
        .ok_or_else(|| Failure::Read("Invalid settings changed_at.".to_owned()))?
        .to_owned();
    let mut budgets = BTreeMap::new();
    for (lane, row) in snap["budgets"]
        .as_object()
        .ok_or_else(|| Failure::Read("Invalid settings budgets.".to_owned()))?
    {
        let target: BudgetTarget = serde_json::from_value(row.clone())
            .map_err(|_| Failure::Read("Invalid settings budget.".to_owned()))?;
        budgets.insert(lane.clone(), target);
    }
    Ok(BudgetRevision {
        version,
        changed_at,
        budgets,
    })
}

fn off_lanes(
    driver: &str,
    accounts: &[&AccountEntry],
    budgets: &BTreeMap<String, BudgetTarget>,
    now_utc: &str,
) -> Vec<LaneReading> {
    let mut seen = BTreeSet::new();
    let mut out = Vec::new();
    for account in accounts {
        let lane = format!("{driver}:{}:{}", account.harness, account.label);
        if seen.insert(lane.clone()) {
            out.push(unavailable_lane(
                lane,
                account.label.clone(),
                driver.to_owned(),
                UnavailableReason::DriverOff,
                now_utc.to_owned(),
            ));
        }
    }
    for lane_id in budgets.keys() {
        if let Ok((_, account)) = parse_lane_id(lane_id, driver)
            && seen.insert(lane_id.clone())
        {
            out.push(unavailable_lane(
                lane_id.clone(),
                account.to_owned(),
                driver.to_owned(),
                UnavailableReason::DriverOff,
                now_utc.to_owned(),
            ));
        }
    }
    out
}

fn failed_lanes(
    driver: &str,
    accounts: &[&AccountEntry],
    budgets: &BTreeMap<String, BudgetTarget>,
    reason: UnavailableReason,
    now_utc: &str,
) -> Vec<LaneReading> {
    let mut seen = BTreeSet::new();
    let mut out = Vec::new();
    for account in accounts {
        let lane = format!("{driver}:{}:{}", account.harness, account.label);
        if seen.insert(lane.clone()) {
            out.push(unavailable_lane(
                lane,
                account.label.clone(),
                driver.to_owned(),
                reason,
                now_utc.to_owned(),
            ));
        }
    }
    for lane_id in budgets.keys() {
        if let Ok((kind, account)) = parse_lane_id(lane_id, driver)
            && kind == "plan"
            && seen.insert(lane_id.clone())
        {
            out.push(unavailable_lane(
                lane_id.clone(),
                account.to_owned(),
                driver.to_owned(),
                reason,
                now_utc.to_owned(),
            ));
        }
    }
    if out.is_empty() {
        let label = if driver.len() <= 32 {
            driver
        } else {
            "default"
        };
        out.push(unavailable_lane(
            format!("{driver}:plan:{label}"),
            label.to_owned(),
            driver.to_owned(),
            reason,
            now_utc.to_owned(),
        ));
    }
    out
}

fn read_enabled_driver(
    adapter_root: Option<&Path>,
    driver: &str,
    accounts: &[&AccountEntry],
    budgets: &BTreeMap<String, BudgetTarget>,
    timeout: Duration,
    now_utc: &str,
) -> Vec<LaneReading> {
    let Some(driver_path) = adapter_root.and_then(|root| locate_driver(root, driver)) else {
        return failed_lanes(
            driver,
            accounts,
            budgets,
            UnavailableReason::ProbeFailed,
            now_utc,
        );
    };
    let request = build_driver_request(accounts);
    let Some((code, stdout)) = run_driver_usage(&driver_path, &request, timeout) else {
        return failed_lanes(
            driver,
            accounts,
            budgets,
            UnavailableReason::ProbeFailed,
            now_utc,
        );
    };
    if code != Some(0) {
        let reason = if code == Some(1) && is_unknown_command_error(&stdout) {
            UnavailableReason::NoUsageCommand
        } else {
            UnavailableReason::ProbeFailed
        };
        return failed_lanes(driver, accounts, budgets, reason, now_utc);
    }
    match parse_driver_reply(driver, accounts, &stdout, now_utc) {
        Some(lanes) => lanes,
        None => failed_lanes(
            driver,
            accounts,
            budgets,
            UnavailableReason::ProbeFailed,
            now_utc,
        ),
    }
}

fn build_driver_request(accounts: &[&AccountEntry]) -> Vec<u8> {
    let entries: Vec<Value> = accounts
        .iter()
        .map(|account| match &account.profile {
            Some((variable, folder)) => json!({
                "label": account.label,
                "harness": account.harness,
                "profile": { "variable": variable, "folder": folder }
            }),
            None => json!({
                "label": account.label,
                "harness": account.harness
            }),
        })
        .collect();
    serde_json::to_vec(&json!({ "accounts": entries })).unwrap_or_default()
}

fn is_unknown_command_error(stdout: &[u8]) -> bool {
    let Ok(Value::Object(map)) = crate::json_once::parse(stdout, false) else {
        return false;
    };
    if map.len() != 2 {
        return false;
    }
    let Some(error) = map.get("error").and_then(Value::as_str) else {
        return false;
    };
    let Some(next) = map.get("next").and_then(Value::as_str) else {
        return false;
    };
    error == "unknown command"
        && (1..=300).contains(&next.len())
        && !next.contains('\n')
        && !next.contains('\r')
}

fn parse_driver_reply(
    driver: &str,
    accounts: &[&AccountEntry],
    stdout: &[u8],
    now_utc: &str,
) -> Option<Vec<LaneReading>> {
    let value = crate::json_once::parse(stdout, false).ok()?;
    let response: UsageResponse = serde_json::from_value(value).ok()?;
    if response.schema != SCHEMA {
        return None;
    }
    let known: BTreeSet<(&str, &str)> = accounts
        .iter()
        .map(|a| (a.harness.as_str(), a.label.as_str()))
        .collect();
    let mut seen_lanes = BTreeSet::new();
    let mut covered_accounts = BTreeSet::new();
    let mut out = Vec::with_capacity(response.lanes.len());
    for mut lane in response.lanes {
        if lane.driver != driver {
            return None;
        }
        let (kind, account_label) = validate_lane(&lane).ok()?;
        if !seen_lanes.insert(lane.lane.clone()) {
            return None;
        }
        if kind != "plan" {
            if !known.contains(&(kind.as_str(), account_label.as_str()))
                || lane.label != account_label
            {
                return None;
            }
            covered_accounts.insert((kind, account_label));
        }
        lane.target = None;
        lane.margin = None;
        lane.pace = None;
        out.push(lane);
    }
    for account in accounts {
        if !covered_accounts.contains(&(account.harness.clone(), account.label.clone())) {
            out.push(unavailable_lane(
                format!("{driver}:{}:{}", account.harness, account.label),
                account.label.clone(),
                driver.to_owned(),
                UnavailableReason::ProbeFailed,
                now_utc.to_owned(),
            ));
        }
    }
    Some(out)
}

fn adapter_directory() -> Option<PathBuf> {
    if let Some(directory) = std::env::var_os("OPENWIZ_ADAPTERS").map(PathBuf::from) {
        return selected_adapters(directory);
    }
    if let Some(folder) = std::env::var_os("HOME")
        .map(PathBuf::from)
        .filter(|home| home.is_absolute())
        .map(|home| home.join(".local/lib/openwiz/drivers"))
        .filter(|path| {
            !matches!(fs::symlink_metadata(path), Err(e) if e.kind() == io::ErrorKind::NotFound)
        })
    {
        return Some(folder);
    }
    selected_adapters(
        std::env::current_exe()
            .ok()?
            .parent()?
            .join("runtime/adapters"),
    )
}

fn selected_adapters(directory: PathBuf) -> Option<PathBuf> {
    if !directory.is_absolute() || directory.components().any(|c| c == Component::ParentDir) {
        return None;
    }
    if !directory.ends_with("current/runtime/adapters") {
        return Some(directory);
    }
    // SECURITY: Read only the install selector, after checking the path to its parent.
    let uid = usage_owner()?;
    let current = directory.parent()?.parent()?;
    let install_root = current.parent()?;
    if !driver_root_is_trusted(install_root, uid) {
        return None;
    }
    let link = fs::symlink_metadata(current).ok()?;
    if !link.is_symlink() {
        return Some(directory);
    }
    if link.uid() != uid || fs::symlink_metadata(install_root).ok()?.mode() & 0o077 != 0 {
        return None;
    }
    let build = fs::read_link(current).ok()?;
    let source = build.file_name()?.to_str()?;
    let builds = build.parent()?;
    if !build.is_absolute()
        || build.components().any(|c| c == Component::ParentDir)
        || !builds.ends_with("service/builds")
        || source.len() != 40
        || !source
            .bytes()
            .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
    {
        return None;
    }
    let state = builds.parent()?.parent()?;
    if state != install_root.join("state")
        && state
            != crate::state::default_state_dir_for_exe(&|key| std::env::var_os(key), None).ok()?
    {
        return None;
    }
    if !driver_root_is_trusted(&build, uid) {
        return None;
    }
    for path in [state, &build] {
        let meta = fs::symlink_metadata(path).ok()?;
        if meta.uid() != uid || meta.mode() & 0o077 != 0 {
            return None;
        }
    }
    Some(build.join("runtime/adapters"))
}

fn locate_driver(root: &Path, driver: &str) -> Option<PathBuf> {
    if !is_driver_name(driver)
        || !root.is_absolute()
        || root.components().any(|part| part == Component::ParentDir)
    {
        return None;
    }
    let uid = usage_owner()?;
    if !driver_root_is_trusted(root, uid) {
        return None;
    }
    let dir = root.join(driver);
    let dir_meta = fs::symlink_metadata(&dir).ok()?;
    if !dir_meta.is_dir() || !owned_driver_entry(&dir_meta, uid) {
        return None;
    }
    let path = dir.join("driver");
    let meta = fs::symlink_metadata(&path).ok()?;
    if !meta.is_file() || !owned_driver_entry(&meta, uid) || meta.permissions().mode() & 0o111 == 0
    {
        return None;
    }
    Some(path)
}

fn usage_owner() -> Option<u32> {
    // External: A pipe's stat reports the filesystem UID on Linux and the effective UID on macOS.
    // https://github.com/torvalds/linux/blob/15e8f9651c2027eaee7a0db01a8a219876f47287/fs/pipe.c#L865-L892
    // https://github.com/apple-oss-distributions/xnu/blob/f6217f891ac0bb64f3d375211650a4c1ff8ca1ea/bsd/kern/sys_pipe.c#L469-L479
    if !cfg!(any(target_os = "linux", target_os = "macos")) {
        return None;
    }
    let (reader, _writer) = io::pipe().ok()?;
    Some(rustix::fs::fstat(&reader).ok()?.st_uid)
}

fn driver_root_is_trusted(root: &Path, uid: u32) -> bool {
    // SECURITY: Check each prefix from the filesystem root before crossing it.
    let ancestors: Vec<_> = root.ancestors().collect();
    for path in ancestors.into_iter().rev() {
        let Ok(meta) = fs::symlink_metadata(path) else {
            return false;
        };
        if !meta.is_dir() {
            return false;
        }
        if path == root {
            return owned_driver_entry(&meta, uid);
        }
        // SECURITY: Root-owned system prefixes are allowed. A sticky system directory
        // such as /tmp protects the next component, whose owner we also check.
        if (meta.uid() != uid && meta.uid() != 0)
            || (meta.mode() & 0o022 != 0 && (meta.uid() != 0 || meta.mode() & 0o1000 == 0))
        {
            return false;
        }
    }
    false
}

fn owned_driver_entry(meta: &fs::Metadata, uid: u32) -> bool {
    meta.uid() == uid && meta.mode() & 0o022 == 0
}

fn spawn_driver_usage(driver_path: &Path) -> io::Result<Child> {
    Command::new(driver_path)
        .arg("usage")
        .env_clear()
        .envs(
            DRIVER_USAGE_ENV
                .iter()
                .filter_map(|name| std::env::var_os(name).map(|value| (*name, value))),
        )
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
}

fn run_driver_usage(
    driver_path: &Path,
    stdin_json: &[u8],
    timeout: Duration,
) -> Option<(Option<i32>, Vec<u8>)> {
    let mut child = spawn_driver_usage(driver_path).ok()?;
    let stdout_pipe = child.stdout.take()?;
    let reader = thread::spawn(move || {
        let mut buf = Vec::new();
        let _ = stdout_pipe
            .take((MAX_DRIVER_STDOUT + 1) as u64)
            .read_to_end(&mut buf);
        buf
    });
    if let Some(mut stdin) = child.stdin.take() {
        let _ = stdin.write_all(stdin_json);
    }
    let deadline = Instant::now() + timeout;
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return None;
                }
                thread::sleep(Duration::from_millis(10));
            }
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
        }
    };
    let buf = reader.join().ok()?;
    if buf.len() > MAX_DRIVER_STDOUT {
        return None;
    }
    Some((status.code(), buf))
}

fn from_history(h: &usage_history::LaneReading) -> LaneReading {
    LaneReading {
        lane: h.lane.clone(),
        label: h.label.clone(),
        driver: h.driver.clone(),
        source: h.source.clone(),
        status: match h.status {
            usage_history::LaneStatus::SignedIn => LaneStatus::SignedIn,
            usage_history::LaneStatus::SignedOut => LaneStatus::SignedOut,
            usage_history::LaneStatus::Unavailable => LaneStatus::Unavailable,
        },
        reason: h.reason.map(|r| match r {
            usage_history::UnavailableReason::NoUsageCommand => UnavailableReason::NoUsageCommand,
            usage_history::UnavailableReason::NoMeter => UnavailableReason::NoMeter,
            usage_history::UnavailableReason::ProbeFailed => UnavailableReason::ProbeFailed,
            usage_history::UnavailableReason::DriverOff => UnavailableReason::DriverOff,
        }),
        message: h.message.clone(),
        windows: h
            .windows
            .iter()
            .map(|w| UsageWindow {
                label: w.label.clone(),
                used_percent: w.used_percent,
                resets_at: w.resets_at.clone(),
            })
            .collect(),
        checked_at: h.checked_at.clone(),
        left: h.left.as_ref().map(|l| PlanBalance {
            amount: l.amount,
            unit: match l.unit {
                usage_history::BalanceUnit::Seconds => BalanceUnit::Seconds,
                usage_history::BalanceUnit::Credits => BalanceUnit::Credits,
                usage_history::BalanceUnit::Dollars => BalanceUnit::Dollars,
            },
        }),
        target: h.target.as_ref().map(|t| BudgetTarget {
            amount: t.amount,
            unit: match t.unit {
                usage_history::TargetUnit::Percent => TargetUnit::Percent,
                usage_history::TargetUnit::Seconds => TargetUnit::Seconds,
                usage_history::TargetUnit::Credits => TargetUnit::Credits,
                usage_history::TargetUnit::Dollars => TargetUnit::Dollars,
            },
            by: t.by.clone(),
        }),
        pace: h.pace.map(|p| match p {
            usage_history::BudgetPace::OnPace => BudgetPace::OnPace,
            usage_history::BudgetPace::Ahead => BudgetPace::Ahead,
            usage_history::BudgetPace::Behind => BudgetPace::Behind,
        }),
        margin: h.margin,
    }
}

fn to_history(r: &LaneReading) -> usage_history::LaneReading {
    usage_history::LaneReading {
        lane: r.lane.clone(),
        label: r.label.clone(),
        driver: r.driver.clone(),
        source: r.source.clone(),
        status: match r.status {
            LaneStatus::SignedIn => usage_history::LaneStatus::SignedIn,
            LaneStatus::SignedOut => usage_history::LaneStatus::SignedOut,
            LaneStatus::Unavailable => usage_history::LaneStatus::Unavailable,
        },
        reason: r.reason.map(|x| match x {
            UnavailableReason::NoUsageCommand => usage_history::UnavailableReason::NoUsageCommand,
            UnavailableReason::NoMeter => usage_history::UnavailableReason::NoMeter,
            UnavailableReason::ProbeFailed => usage_history::UnavailableReason::ProbeFailed,
            UnavailableReason::DriverOff => usage_history::UnavailableReason::DriverOff,
        }),
        message: r.message.clone(),
        windows: r
            .windows
            .iter()
            .map(|w| usage_history::UsageWindow {
                label: w.label.clone(),
                used_percent: w.used_percent,
                resets_at: w.resets_at.clone(),
            })
            .collect(),
        checked_at: r.checked_at.clone(),
        left: r.left.as_ref().map(|l| usage_history::PlanBalance {
            amount: l.amount,
            unit: match l.unit {
                BalanceUnit::Seconds => usage_history::BalanceUnit::Seconds,
                BalanceUnit::Credits => usage_history::BalanceUnit::Credits,
                BalanceUnit::Dollars => usage_history::BalanceUnit::Dollars,
            },
        }),
        target: r.target.as_ref().map(|t| usage_history::BudgetTarget {
            amount: t.amount,
            unit: match t.unit {
                TargetUnit::Percent => usage_history::TargetUnit::Percent,
                TargetUnit::Seconds => usage_history::TargetUnit::Seconds,
                TargetUnit::Credits => usage_history::TargetUnit::Credits,
                TargetUnit::Dollars => usage_history::TargetUnit::Dollars,
            },
            by: t.by.clone(),
        }),
        pace: r.pace.map(|p| match p {
            BudgetPace::OnPace => usage_history::BudgetPace::OnPace,
            BudgetPace::Ahead => usage_history::BudgetPace::Ahead,
            BudgetPace::Behind => usage_history::BudgetPace::Behind,
        }),
        margin: r.margin,
    }
}
