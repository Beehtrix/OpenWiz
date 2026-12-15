use std::collections::{BTreeMap, BTreeSet};

pub use crate::loops::actions::Action;
use crate::loops::actions::{Agent, HarnessRow, LoopInput, Refusal, Secrets, Trigger};
use crate::loops::marker::marker;
use crate::loops::starter::Starter;

const BOUNDS: [(u32, u32); 5] = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 6)];
const DAYS: [&str; 7] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTH_DAYS: [u32; 12] = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
const MAX_UNIX_SECONDS: i64 = 253_402_300_799;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Runner {
    Cron,
    Systemd,
}

pub fn service_name(id: &str) -> String {
    format!("wizloop-{id}.service")
}

pub fn timer_name(id: &str) -> String {
    format!("wizloop-{id}.timer")
}

fn refuse(code: &'static str, field: &str, message: &str) -> Refusal {
    Refusal::new(code, field, message)
}

pub fn starter<'a>(
    lp: &LoopInput,
    starter: Option<&'a str>,
    harnesses: &BTreeMap<String, HarnessRow>,
) -> Result<&'a str, Refusal> {
    let bad_starter = || {
        refuse(
            "cron-starter",
            "starter",
            "choose t3 or a named harness starter",
        )
    };
    let parsed = Starter::parse(starter).map_err(|_| bad_starter())?;
    let text = starter.unwrap_or_default();
    if !text
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || b"._:-".contains(&b))
    {
        return Err(bad_starter());
    }
    let row = match parsed {
        Starter::T3 => None,
        Starter::Harness(name) => Some(harnesses.get(name).ok_or_else(bad_starter)?),
    };
    if !lp.new_thread {
        return Err(refuse(
            "cron-thread",
            "thread",
            "this runner starts a fresh thread or session",
        ));
    }
    if let Some(agent) = &lp.agent
        && row.map(|r| &r.agent) != Some::<&Agent>(agent)
    {
        return Err(refuse(
            "cron-agent",
            "agent",
            "the starter cannot honor this agent choice",
        ));
    }
    let named = matches!(&lp.secrets, Secrets::List(items) if !items.iter().any(|i| i == ".env"));
    if !named {
        return Err(refuse(
            "cron-secrets",
            "secrets",
            "the starter or check cannot receive exactly these grants",
        ));
    }
    Ok(text)
}

fn text_ok(lp: &LoopInput, project: &str, runner: Runner) -> Result<(), Refusal> {
    let bad = |field: &str| {
        refuse(
            "cron-text",
            field,
            "this field cannot be written safely in the scheduler",
        )
    };
    let percent = runner == Runner::Cron;
    if lp.name.chars().any(char::is_control) || (percent && lp.name.contains('%')) {
        return Err(bad("name"));
    }
    if project.chars().any(char::is_control) || (percent && project.contains('%')) {
        return Err(bad("project"));
    }
    Ok(())
}

fn webhook(lp: &LoopInput) -> Result<(), Refusal> {
    if lp.trigger == Trigger::Webhook {
        return Err(refuse(
            "no-webhook",
            "trigger.webhook",
            "this runner has no webhook trigger",
        ));
    }
    Ok(())
}

fn posix_quote(value: &str) -> String {
    format!("'{}'", value.replace('\'', "'\\''"))
}

fn unit_quote(value: &str) -> String {
    let mut out = String::from("\"");
    for c in value.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '$' => out.push_str("$$"),
            '%' => out.push_str("%%"),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

pub fn cron_line(lp: &LoopInput, project: &str, starter: &str) -> Result<String, Refusal> {
    webhook(lp)?;
    let cron = match &lp.trigger {
        Trigger::Cron { cron, .. } => cron,
        Trigger::At(_) => {
            return Err(refuse(
                "cron-once",
                "trigger.at",
                "cron has no one-shot trigger",
            ));
        }
        _ => {
            return Err(refuse(
                "cron-once",
                "trigger.in",
                "cron has no one-shot trigger",
            ));
        }
    };
    text_ok(lp, project, Runner::Cron)?;
    let fields = cron_fields(cron)?;
    Ok(format!(
        "{} openwiz loop fire {} --project {} --starter {starter} # {} {}",
        fields.join(" "),
        lp.id,
        posix_quote(project),
        lp.name,
        marker(&lp.id)
    ))
}

pub fn cron_zone(lp: &LoopInput, machine_zone: Option<&str>, crontab: &str) -> Result<(), Refusal> {
    let Trigger::Cron { timezone, .. } = &lp.trigger else {
        return Ok(());
    };
    let canonical = |zone: &str| match zone {
        "Etc/UTC" | "Etc/Universal" | "Etc/Zulu" | "UTC" => "UTC".to_owned(),
        other => other.to_owned(),
    };
    let assigns_zone = crontab.lines().any(|line| {
        let line = line.trim_start();
        line.starts_with("CRON_TZ") || line.starts_with("TZ")
    });
    match machine_zone {
        Some(zone) if !assigns_zone && canonical(zone) == canonical(timezone) => Ok(()),
        _ => Err(refuse(
            "cron-timezone",
            "trigger.timezone",
            "this crontab cannot scope the requested timezone",
        )),
    }
}

pub fn merge_crontab(before: &str, id: &str, line: &str) -> Result<(String, Action), Refusal> {
    let suffix = format!(" {}", marker(id));
    let owned: Vec<usize> = before
        .lines()
        .enumerate()
        .filter(|(_, l)| {
            !l.trim_start().starts_with('#') && l.ends_with(&suffix) && l.contains(" # ")
        })
        .map(|(n, _)| n)
        .collect();
    let lines: Vec<&str> = before.lines().collect();
    match owned.as_slice() {
        [] => {
            let mut after = before.to_owned();
            if !after.is_empty() && !after.ends_with('\n') {
                after.push('\n');
            }
            after.push_str(line);
            after.push('\n');
            Ok((after, Action::Create))
        }
        [n] if lines[*n] == line => Ok((before.to_owned(), Action::Unchanged)),
        [n] => {
            let mut after = String::with_capacity(before.len() + line.len());
            for (i, l) in lines.iter().enumerate() {
                after.push_str(if i == *n { line } else { l });
                after.push('\n');
            }
            if !before.ends_with('\n') {
                after.pop();
            }
            Ok((after, Action::Update))
        }
        _ => Err(refuse(
            "cron-marker",
            "id",
            "the scheduler marker is ambiguous or the unit name is already owned",
        )),
    }
}

pub fn service_unit(lp: &LoopInput, project: &str, starter: &str) -> Result<String, Refusal> {
    webhook(lp)?;
    text_ok(lp, project, Runner::Systemd)?;
    Ok(format!(
        "[Unit]\nDescription={} {}\n\n[Service]\nType=oneshot\nExecStart=openwiz loop fire {} --project {} --starter {starter}\n",
        lp.name.replace('%', "%%"),
        marker(&lp.id),
        lp.id,
        unit_quote(project)
    ))
}

pub fn timer_unit(
    lp: &LoopInput,
    now_unix: i64,
    kept_deadline: Option<&str>,
) -> Result<String, Refusal> {
    webhook(lp)?;
    let calendar = match &lp.trigger {
        Trigger::Cron { cron, timezone } => systemd_calendar(cron, timezone)?,
        Trigger::At(at) => {
            let (secs, micros) = parse_rfc3339(at).ok_or_else(|| calendar_refusal("trigger.at"))?;
            if secs < now_unix {
                return Err(calendar_refusal("trigger.at"));
            }
            vec![format_utc(secs, micros).ok_or_else(|| calendar_refusal("trigger.at"))?]
        }
        Trigger::In(delay) => match kept_deadline {
            Some(kept) => vec![kept.to_owned()],
            None => {
                let secs = delay_seconds(delay)
                    .and_then(|d| now_unix.checked_add(d))
                    .ok_or_else(|| calendar_refusal("trigger.in"))?;
                vec![format_utc(secs, 0).ok_or_else(|| calendar_refusal("trigger.in"))?]
            }
        },
        Trigger::Webhook => unreachable!("refused above"),
    };
    let mut out = format!(
        "[Unit]\nDescription={} {}\n\n[Timer]\n",
        lp.name.replace('%', "%%"),
        marker(&lp.id)
    );
    for entry in calendar {
        out.push_str(&format!("OnCalendar={entry}\n"));
    }
    out.push_str(&format!(
        "AccuracySec=1us\nUnit={}\n\n[Install]\nWantedBy=timers.target\n",
        service_name(&lp.id)
    ));
    Ok(out)
}

pub fn kept_deadline(timer: &str) -> Option<String> {
    let mut entries = timer.lines().filter_map(|l| l.strip_prefix("OnCalendar="));
    let entry = entries.next()?;
    let absolute = entry.ends_with(" UTC")
        && entry.as_bytes().first().is_some_and(u8::is_ascii_digit)
        && !entry.contains('*');
    (absolute && entries.next().is_none()).then(|| entry.to_owned())
}

fn calendar_refusal(field: &str) -> Refusal {
    refuse(
        "systemd-calendar",
        field,
        "no exact calendar event is available",
    )
}

fn expression_refusal() -> Refusal {
    refuse(
        "cron-expression",
        "trigger.cron",
        "this cron cannot express the schedule exactly",
    )
}

fn field_values(field: &str, (lo, hi): (u32, u32)) -> Option<BTreeSet<u32>> {
    let mut out = BTreeSet::new();
    for item in field.split(',') {
        let (range, step) = match item.split_once('/') {
            Some((r, s)) => (r, s.parse::<u32>().ok().filter(|s| *s >= 1)?),
            None => (item, 1),
        };
        let (a, b) = if range == "*" {
            (lo, hi)
        } else if let Some((a, b)) = range.split_once('-') {
            (a.parse().ok()?, b.parse().ok()?)
        } else {
            let a: u32 = range.parse().ok()?;
            (a, if item.contains('/') { hi } else { a })
        };
        if a < lo || b > hi || a > b {
            return None;
        }
        out.extend((a..=b).step_by(step as usize));
    }
    Some(out)
}

fn single_number_step(field: &str) -> bool {
    field.split(',').any(|item| {
        item.split_once('/')
            .is_some_and(|(r, _)| r != "*" && !r.contains('-'))
            || item
                .split(['-', '/'])
                .any(|n| n.len() >= 3 && n.bytes().all(|b| b.is_ascii_digit()))
    })
}

fn wildcard_step(field: &str) -> bool {
    field.split(',').any(|item| item.starts_with("*/"))
}

fn join(values: &BTreeSet<u32>, width: usize) -> String {
    values
        .iter()
        .map(|v| format!("{v:0width$}"))
        .collect::<Vec<_>>()
        .join(",")
}

fn parse_cron(cron: &str) -> Option<(Vec<&str>, Vec<BTreeSet<u32>>)> {
    let fields: Vec<&str> = cron.split(' ').collect();
    if fields.len() != 5 {
        return None;
    }
    let values = fields
        .iter()
        .zip(BOUNDS)
        .map(|(f, b)| field_values(f, b))
        .collect::<Option<Vec<_>>>()?;
    Some((fields, values))
}

pub fn cron_fields(cron: &str) -> Result<Vec<String>, Refusal> {
    let (fields, values) = parse_cron(cron).ok_or_else(expression_refusal)?;
    let both_days = fields[2] != "*" && fields[4] != "*";
    Ok(fields
        .iter()
        .enumerate()
        .map(|(i, f)| {
            let day_or = both_days && (i == 2 || i == 4) && wildcard_step(f);
            if single_number_step(f) || day_or {
                join(&values[i], 0)
            } else {
                (*f).to_owned()
            }
        })
        .collect())
}

pub fn systemd_calendar(cron: &str, timezone: &str) -> Result<Vec<String>, Refusal> {
    let (fields, values) = parse_cron(cron).ok_or_else(|| calendar_refusal("trigger.cron"))?;
    let part = |i: usize| {
        if fields[i] == "*" {
            "*".to_owned()
        } else {
            join(&values[i], 2)
        }
    };
    let time = format!("{}:{}:00 {timezone}", part(1), part(0));
    let month = part(3);
    let dom_restricted = fields[2] != "*";
    let dow_restricted = fields[4] != "*";
    let months: Vec<u32> = values[3].iter().copied().collect();
    let has_date = values[2]
        .iter()
        .any(|d| months.iter().any(|m| *d <= MONTH_DAYS[*m as usize - 1]));
    let mut out = Vec::new();
    if (dom_restricted || !dow_restricted) && has_date {
        out.push(format!("*-{month}-{} {time}", part(2)));
    }
    if dow_restricted {
        let names: Vec<&str> = (1..=7)
            .filter(|d| values[4].contains(&(d % 7)))
            .map(|d| DAYS[d as usize - 1])
            .collect();
        let day = if dom_restricted {
            "*".to_owned()
        } else {
            part(2)
        };
        out.push(format!("{} *-{month}-{day} {time}", names.join(",")));
    }
    if out.is_empty() {
        return Err(calendar_refusal("trigger.cron"));
    }
    Ok(out)
}

fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let doy = (153 * (m + if m > 2 { -3 } else { 9 }) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + i64::from(m <= 2), m, d)
}

fn num(s: &str) -> Option<i64> {
    s.bytes()
        .all(|b| b.is_ascii_digit())
        .then(|| s.parse().ok())
        .flatten()
}

pub fn parse_rfc3339(at: &str) -> Option<(i64, u32)> {
    let (date, rest) = at.split_once('T')?;
    let mut d = date.split('-');
    let (y, mo, da) = (num(d.next()?)?, num(d.next()?)?, num(d.next()?)?);
    let (clock, offset) = match rest.strip_suffix('Z') {
        Some(clock) => (clock, 0),
        None => {
            let at = rest.rfind(['+', '-'])?;
            let (h, m) = rest[at + 1..].split_once(':')?;
            let sign = if &rest[at..=at] == "-" { -1 } else { 1 };
            (&rest[..at], sign * (num(h)? * 3600 + num(m)? * 60))
        }
    };
    let (whole, frac) = clock.split_once('.').unwrap_or((clock, ""));
    let mut c = whole.split(':');
    let (h, mi, s) = (num(c.next()?)?, num(c.next()?)?, num(c.next()?)?);
    if !(1..=12).contains(&mo) || !(1..=31).contains(&da) || h > 23 || mi > 59 || s > 59 {
        return None;
    }
    if frac.len() > 6 && frac[6..].bytes().any(|b| b != b'0') {
        return None;
    }
    if !frac.bytes().all(|b| b.is_ascii_digit()) || (clock.contains('.') && frac.is_empty()) {
        return None;
    }
    let micros = format!("{:0<6}", &frac[..frac.len().min(6)]).parse().ok()?;
    let secs = days_from_civil(y, mo, da) * 86_400 + h * 3600 + mi * 60 + s - offset;
    Some((secs, micros))
}

fn delay_seconds(delay: &str) -> Option<i64> {
    let unit = match delay.as_bytes().last()? {
        b'm' => 60,
        b'h' => 3600,
        b'd' => 86_400,
        _ => return None,
    };
    num(&delay[..delay.len() - 1])?.checked_mul(unit)
}

pub fn format_utc(secs: i64, micros: u32) -> Option<String> {
    if !(0..=MAX_UNIX_SECONDS).contains(&secs) {
        return None;
    }
    let (y, m, d) = civil_from_days(secs.div_euclid(86_400));
    let t = secs.rem_euclid(86_400);
    let mut out = format!(
        "{y:04}-{m:02}-{d:02} {:02}:{:02}:{:02}",
        t / 3600,
        t % 3600 / 60,
        t % 60
    );
    if micros > 0 {
        out.push_str(format!(".{micros:06}").trim_end_matches('0'));
    }
    out.push_str(" UTC");
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn digest(trigger: Trigger) -> LoopInput {
        LoopInput {
            id: "syn-digest".into(),
            name: "Synthetic digest".into(),
            trigger,
            check: None,
            new_thread: true,
            agent: None,
            secrets: Secrets::List(Vec::new()),
            params: Vec::new(),
            body: String::new(),
        }
    }

    fn cron(expr: &str, zone: &str) -> LoopInput {
        digest(Trigger::Cron {
            cron: expr.into(),
            timezone: zone.into(),
        })
    }

    #[test]
    fn retry_replaces_only_the_marked_line_and_refuses_a_duplicate_marker() {
        let line = cron_line(&cron("15 9 * * 1-5", "UTC"), "/tmp/syn", "t3").unwrap();
        let old = line.replacen("15 9 * * 1-5", "*/15 8 * * *", 1);
        let before =
            format!("SHELL=/bin/sh\n5 8 * * * /usr/bin/true\n{old}\n17 10 * * * /usr/bin/true");
        let (after, action) = merge_crontab(&before, "syn-digest", &line).unwrap();
        assert_eq!(action, Action::Update);
        assert_eq!(after, before.replace(&old, &line));
        assert_eq!(
            merge_crontab(&after, "syn-digest", &line).unwrap(),
            (after.clone(), Action::Unchanged)
        );
        let r = merge_crontab(&format!("{after}\n{line}\n"), "syn-digest", &line).unwrap_err();
        assert_eq!([r.code, r.field.as_str()], ["cron-marker", "id"]);
        let (created, action) =
            merge_crontab("5 8 * * * /usr/bin/true", "syn-digest", &line).unwrap();
        assert_eq!(
            (created, action),
            (format!("5 8 * * * /usr/bin/true\n{line}\n"), Action::Create)
        );
    }

    #[test]
    fn a_commented_marker_line_is_user_text_and_never_the_managed_job() {
        let line = cron_line(&cron("15 9 * * 1-5", "UTC"), "/tmp/syn", "t3").unwrap();
        let old = line.replacen("15 9 * * 1-5", "*/15 8 * * *", 1);
        for paused in [format!("# {line}"), format!("#{old}"), format!("  # {old}")] {
            let before = format!("SHELL=/bin/sh\n{paused}\n5 8 * * * /usr/bin/true\n");
            let (created, action) = merge_crontab(&before, "syn-digest", &line).unwrap();
            assert_eq!(
                (created.as_str(), action),
                (format!("{before}{line}\n").as_str(), Action::Create),
                "{paused}"
            );
            let active = format!("{before}{old}\n");
            let (updated, action) = merge_crontab(&active, "syn-digest", &line).unwrap();
            assert_eq!(
                (updated, action),
                (format!("{before}{line}\n"), Action::Update),
                "{paused}"
            );
        }
    }

    #[test]
    fn named_secrets_and_harness_login_are_granted_but_env_and_all_are_refused() {
        let row = HarnessRow {
            command: vec!["syn-harness".into()],
            login: vec!["SYN_LOGIN".into()],
            agent: Agent {
                provider: "example-provider".into(),
                model: "example-model".into(),
                reasoning: "medium".into(),
            },
        };
        let harnesses = BTreeMap::from([("syn".to_owned(), row)]);
        let mut lp = cron("15 9 * * 1-5", "UTC");
        lp.secrets = Secrets::List(vec!["SYN_TOKEN".into()]);
        assert_eq!(starter(&lp, Some("t3"), &harnesses), Ok("t3"));
        assert_eq!(
            starter(&lp, Some("harness:syn"), &harnesses),
            Ok("harness:syn")
        );
        for bad in [
            Secrets::All,
            Secrets::List(vec![".env".into()]),
            Secrets::List(vec!["SYN_TOKEN".into(), ".env".into()]),
        ] {
            lp.secrets = bad;
            let r = starter(&lp, Some("harness:syn"), &harnesses).unwrap_err();
            assert_eq!([r.code, r.field.as_str()], ["cron-secrets", "secrets"]);
        }
    }

    #[test]
    fn a_crontab_zone_assignment_or_unknown_machine_zone_refuses_the_cron_runner() {
        let lp = cron("15 9 * * 1-5", "UTC");
        assert!(cron_zone(&lp, Some("Etc/UTC"), "SHELL=/bin/sh\n").is_ok());
        for (machine, tab) in [
            (None, ""),
            (Some("Asia/Tokyo"), ""),
            (Some("UTC"), "CRON_TZ=Asia/Tokyo\n"),
        ] {
            assert_eq!(
                cron_zone(&lp, machine, tab).unwrap_err().code,
                "cron-timezone"
            );
        }
    }

    #[test]
    fn units_escape_percent_dollar_and_quotes() {
        let mut lp = cron("15 9 * * 1-5", "UTC");
        lp.name = "Synthetic 100% digest".into();
        let unit = service_unit(&lp, "/tmp/a \"b\" $c\\d%", "harness:syn-h").unwrap();
        assert!(unit.contains("Description=Synthetic 100%% digest [wizloop:syn-digest]\n"));
        assert!(
            unit.contains("--project \"/tmp/a \\\"b\\\" $$c\\\\d%%\" --starter harness:syn-h\n")
        );
        assert_eq!(cron_line(&lp, "/tmp/syn", "t3").unwrap_err().field, "name");
        lp.name = "Synthetic digest".into();
        let line = cron_line(&lp, "/tmp/it's $HOME", "t3").unwrap();
        assert!(
            line.contains(" --project '/tmp/it'\\''s $HOME' --starter t3 # "),
            "{line}"
        );
        assert_eq!(
            cron_line(&lp, "/tmp/a\nb", "t3").unwrap_err().field,
            "project"
        );
    }

    #[test]
    fn one_shot_deadlines_are_kept_bounded_and_never_in_the_past() {
        let timer = "[Timer]\nOnCalendar=2030-01-02 03:10:00 UTC\n";
        assert_eq!(
            kept_deadline(timer).as_deref(),
            Some("2030-01-02 03:10:00 UTC")
        );
        assert_eq!(kept_deadline("OnCalendar=*-*-* 09:15:00 UTC\n"), None);
        assert_eq!(format_utc(0, 0).as_deref(), Some("1970-01-01 00:00:00 UTC"));
        assert_eq!(
            parse_rfc3339("2030-01-01T22:04:05.125-05:00"),
            Some((1_893_553_445, 125_000))
        );
        let now = parse_rfc3339("2030-01-02T03:00:00Z").unwrap().0;
        let past = digest(Trigger::At("2030-01-02T02:59:59Z".into()));
        assert_eq!(
            timer_unit(&past, now, None).unwrap_err().code,
            "systemd-calendar"
        );
        let far = digest(Trigger::In("999999999d".into()));
        assert_eq!(timer_unit(&far, now, None).unwrap_err().field, "trigger.in");
    }

    #[test]
    fn starters_need_a_known_harness_and_shell_safe_text() {
        let lp = cron("15 9 * * 1-5", "UTC");
        let none = BTreeMap::new();
        for bad in [
            None,
            Some("harness:"),
            Some("harness:missing"),
            Some("harness:a b"),
            Some("x"),
        ] {
            assert_eq!(
                starter(&lp, bad, &none).unwrap_err().code,
                "cron-starter",
                "{bad:?}"
            );
        }
        assert_eq!(starter(&lp, Some("t3"), &none).unwrap(), "t3");
    }
}
