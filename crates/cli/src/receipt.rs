use std::collections::BTreeMap;
use std::ffi::OsString;
use std::fmt::Write as _;
use std::io::Write;
use std::time::Duration;

use openwiz_adapter_github::allowlist::Invocation;
use openwiz_adapter_github::tick::{Comment, TickReads, document};
use openwiz_adapter_github::tickets::{TESTED_VERSION, Tickets};
use openwiz_core::fleet::model::{
    ListOutcome, Number, PullRequest, ReadKind, SourceName, State, TicketState, View,
};
use openwiz_core::fleet::receipt::{
    self, Agent, Approved, Input, Metric, Outcome, Receipt, Record, Role, TicketInput,
};
use openwiz_core::fleet::tickets::{
    self, FleetRequest, GitHub, MAX_CONCURRENT_READS, NotRead, Records, TestedVersions,
};
use openwiz_core::limits::RUN_BUDGET;
use openwiz_core::ops::Clock;
use openwiz_core::usage::parse_utc;

use crate::fleet::tick::records;
use crate::{EXIT_OK, EXIT_READ_FAILED, EXIT_USAGE, SystemClock, clean};

pub const USAGE: &str = "  openwiz receipt <spec> [--json]\n";

pub const HELP: &str = "receipt <spec>
  What one fleet's agents did, from the records the fleet already wrote on GitHub. Each
  agent's status note gives its ticket, harness, model, elapsed time between records
  and outcome; then come duplicate starts, agents outside the approved plan, problems
  a reviewer caught before merge, agents left running and starts that were refused.
  Only comments by the project's record authors count. Spend is credits where a cost
  record gives a figure, and unmetered with its reason otherwise: an unread figure is
  unknown, never zero, and no token count is shown. It reads only: fleet <spec>'s gh
  reads, and gh api for the record authors and each ticket's and pull request's
  comments; never room-cli. --json prints openwiz.receipt.v1.
";

pub const EXIT_CODES: &str = "  0  receipt: the receipt was printed, complete or partial
  1  receipt: the spec, its ticket list or the record authors couldn't be read;
     stdout is empty, or with --json holds one openwiz.cli-error.v1 document
  1  receipt: the receipt could not be written; some of it may already be on
     stdout, and no JSON error follows
";

pub fn parse(args: &[OsString]) -> Result<crate::fleet::FleetArgs, String> {
    crate::fleet::parse(args).map_err(|why| why.replace("fleet", "receipt"))
}

pub fn run(args: &[OsString], stdout: &mut dyn Write, stderr: &mut dyn Write) -> i32 {
    let (github, reads) = (Tickets::from_path(), TickReads::from_path());
    run_with(
        &github,
        &reads,
        &SystemClock,
        RUN_BUDGET,
        args,
        stdout,
        stderr,
    )
}

pub fn run_with(
    github: &dyn GitHub,
    reads: &TickReads,
    clock: &dyn Clock,
    budget: Duration,
    args: &[OsString],
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> i32 {
    let args = match parse(args) {
        Ok(args) => args,
        Err(why) => {
            let _ = writeln!(stderr, "openwiz: {why} (see openwiz --help)");
            return EXIT_USAGE;
        }
    };
    let spec = args.spec;
    let mut unread = |why: String| {
        let _ = writeln!(
            stderr,
            "openwiz: receipt: {}; nothing was printed",
            clean(&why)
        );
        EXIT_READ_FAILED
    };
    let deadline = clock.monotonic() + budget;
    let tested = TestedVersions {
        github: TESTED_VERSION,
        cloudroom: "",
    };
    let envelope = tickets::fleet(
        FleetRequest { spec },
        github,
        &NotRead,
        tested,
        clock,
        budget,
    );
    if let Some(why) = tickets::fleet_unreadable(&envelope) {
        let why = why.reason.as_str();
        return unread(format!("#{spec}'s tickets couldn't be read: {why}"));
    }
    let View::Fleet(view) = &envelope.data else {
        return unread(format!("#{spec} wasn't read as a fleet"));
    };
    let settings = reads.repository(deadline).and_then(|repository| {
        let head = reads.branch(repository.default.as_str(), deadline)?;
        let authors = records::record_authors(&reads.rules(&head, deadline)?)?;
        Ok((repository, authors))
    });
    let (repository, authors) = match settings {
        Ok(found) => found,
        Err(why) => return unread(format!("the record authors couldn't be read ({why})")),
    };
    let legacy = Invocation::new(&["repo", "view", "--json", "nameWithOwner,isPrivate"])
        .and_then(|call| reads.executor().run(&call, deadline).ok())
        .and_then(|bytes| document(&bytes).ok())
        .is_some_and(|metadata| records::private_repository(&repository.name, &metadata));

    let read = Records::new(&envelope.reads);
    let mut jobs = vec![spec];
    let (mut facts, mut unplaced) = (Vec::new(), Vec::new());
    for ticket in &view.tickets {
        let t = &ticket.core;
        let pull = read.pull_request(t.pr).map(|found| match found {
            Some(PullRequest::Open(pr)) => Ok(Some(pr.number)),
            Some(PullRequest::Merged(pr)) => Ok(Some(pr.fields.number)),
            Some(PullRequest::Several { .. }) => Err(()),
            None => Ok(None),
        });
        match &pull {
            Some(Ok(_)) => {}
            Some(Err(())) => unplaced.push(format!(
                "ticket #{} has several pull requests and none is its own: their comments weren't read",
                t.number
            )),
            None => unplaced.push(format!(
                "ticket #{}'s pull request wasn't read, so neither were its comments",
                t.number
            )),
        }
        let pull = pull.and_then(Result::ok);
        let (outcome, reason) = match &t.state {
            State::Known(TicketState::Merged) => (Outcome::Merged, None),
            State::Known(TicketState::InReview) => (Outcome::InReview, None),
            State::Known(TicketState::ChangesRequested) => (Outcome::ChangesRequested, None),
            State::Known(TicketState::Building) => (Outcome::Building, None),
            State::Known(TicketState::Ready) => (Outcome::NotStarted, Some("no start yet")),
            State::Known(TicketState::Held) => (Outcome::NotStarted, Some("held")),
            State::Known(TicketState::Blocked) => (Outcome::NotStarted, Some("blocked")),
            State::Unknown(why) => (Outcome::Unknown, Some(why.as_str())),
            State::Unread(_) => (Outcome::Unknown, Some("a GitHub read was incomplete")),
        };
        jobs.push(t.number);
        jobs.extend(pull.flatten());
        facts.push((t.number, outcome, reason.map(str::to_owned), pull));
    }
    let mut comments: BTreeMap<Number, Result<Vec<Comment>, &'static str>> = BTreeMap::new();
    for chunk in jobs.chunks(MAX_CONCURRENT_READS) {
        std::thread::scope(|scope| {
            let read = |n| {
                if clock.monotonic() >= deadline {
                    return Err("the run's time ran out first");
                }
                reads.comments(n, deadline)
            };
            let workers: Vec<_> = chunk
                .iter()
                .map(|&n| (n, scope.spawn(move || read(n))))
                .collect();
            for (n, worker) in workers {
                comments.insert(n, worker.join().unwrap_or(Err("the read stopped")));
            }
        });
    }

    let mut gaps: Vec<String> = envelope
        .reads
        .iter()
        .filter(|read| match &read.kind {
            ReadKind::Version { source, .. } => *source == SourceName::Github,
            ReadKind::Projects { .. } | ReadKind::Threads { .. } => false,
            ReadKind::Workspace { .. } => false,
            _ => true,
        })
        .filter_map(crate::fleet::incomplete)
        .chain(unplaced)
        .collect();
    let mut authored = |n: Number, what: &str| match &comments[&n] {
        Ok(found) => Some(records::factory(found.clone(), &authors)),
        Err(why) => {
            gaps.push(format!("{what} #{n}'s comments couldn't be read: {why}"));
            None
        }
    };
    let approved = match authored(spec, "spec").map(|c| records::approval(&c, legacy)) {
        Some(Ok(Some(plan))) => Approved::Plan {
            tickets: plan.rows.keys().copied().collect(),
            at: plan.approved_at / 1000,
        },
        Some(Ok(None)) => Approved::None,
        Some(Err(why)) => Approved::Unread(format!("the plan approval wasn't read: {why}")),
        None => Approved::Unread("the spec's comments couldn't be read".to_owned()),
    };
    let mut records = |n: Number, what: &str| {
        let record = |c: Comment| Record {
            id: c.id.get(),
            created: c.created / 1000,
            body: c.body,
        };
        authored(n, what).map(|found| found.into_iter().map(record).collect::<Vec<_>>())
    };
    let tickets = facts
        .into_iter()
        .map(|(number, outcome, reason, pull)| TicketInput {
            number,
            outcome,
            reason,
            pull_request: pull.flatten(),
            records: records(number, "ticket"),
            pr_records: match pull {
                Some(Some(pr)) => records(pr, "pull request"),
                Some(None) => Some(Vec::new()),
                None => None,
            },
        })
        .collect();
    let receipt = receipt::project(&Input {
        as_of: u64::try_from(clock.now().0 / 1000).unwrap_or(0),
        repository: repository.name,
        spec,
        approved,
        tickets,
        ticket_list_partial: envelope.reads.iter().any(|read| {
            matches!(&read.kind, ReadKind::SubIssues { spec: s, outcome }
                if *s == spec && !matches!(outcome, ListOutcome::Complete { .. }))
        }),
        gaps: gaps
            .iter()
            .map(|gap| gap.chars().take(300).collect())
            .collect(),
    });
    let text = if args.json {
        let mut text = serde_json::to_string_pretty(&receipt)
            .unwrap_or_else(|e| format!("{{\"error\": \"{e}\"}}"));
        text.push('\n');
        text
    } else {
        render(&receipt)
    };
    if stdout.write_all(text.as_bytes()).is_err() {
        return EXIT_READ_FAILED;
    }
    EXIT_OK
}

fn span(secs: u64) -> String {
    match (secs / 86_400, secs % 86_400 / 3_600, secs % 3_600 / 60) {
        (0, 0, 0) => "<1m".to_owned(),
        (0, 0, m) => format!("{m}m"),
        (0, h, m) => format!("{h}h {m}m"),
        (d, h, _) => format!("{d}d {h}h"),
    }
}

fn credits(amount: f64) -> String {
    format!("{amount:.2}")
}

fn outcome(agent: &Agent) -> String {
    let pull = agent
        .pull_request
        .map_or(String::new(), |p| format!(" #{p}"));
    let reviewer = agent.role == Role::Reviewer;
    match agent.outcome {
        Outcome::Merged => format!("merged{pull}"),
        Outcome::InReview => format!("in review{pull}"),
        Outcome::ChangesRequested if reviewer => "changes requested".to_owned(),
        Outcome::ChangesRequested => format!("changes requested{pull}"),
        Outcome::Building | Outcome::NotStarted => format!("building{pull}"),
        Outcome::Stopped => match &agent.stopped_why {
            Some(why) => format!("stopped ({})", clean(why)),
            None => "stopped".to_owned(),
        },
        Outcome::Approved => "approved".to_owned(),
        Outcome::Caught => "caught, then approved".to_owned(),
        Outcome::Reviewing => "reviewing".to_owned(),
        Outcome::GivenUp => "given up".to_owned(),
        Outcome::Unknown => "unknown".to_owned(),
    }
}

pub fn render(r: &Receipt) -> String {
    let mut out = String::new();
    let when = |at: &Option<String>| at.as_deref().and_then(|t| parse_utc(t).ok());
    let window = match (&r.window.started_at, &r.window.last_record_at) {
        (Some(from), Some(to)) => {
            let day = if from[..10] == to[..10] {
                ""
            } else {
                &to[..11]
            };
            let took = when(&r.window.last_record_at)
                .zip(when(&r.window.started_at))
                .map_or(0, |(to, from)| u64::try_from(to - from).unwrap_or(0));
            let (from, to) = (from.replace('T', " "), to.replace('T', " "));
            let day = day.replace('T', " ");
            format!(
                "{} → {day}{} UTC ({})",
                &from[..16],
                &to[11..16],
                span(took)
            )
        }
        _ => "no agent record yet".to_owned(),
    };
    let _ = writeln!(
        out,
        "receipt: fleet #{} · {} tickets · {window}",
        r.spec,
        r.tickets.len()
    );

    let known = |m: &Metric| m.value.filter(|_| m.state == "known");
    let all = r.agents.len();
    let plan = match known(&r.proof.unapproved_agents) {
        Some(0) if all > 0 => format!(", all {all} on a ticket of the approved plan"),
        Some(0) => String::new(),
        Some(n) => format!(", {n} not on a ticket of an approved plan"),
        None => ", the approved plan unknown".to_owned(),
    };
    let least = if r.coverage.gaps.is_empty() {
        ""
    } else {
        "at least "
    };
    let _ = writeln!(out, "\nagents: {least}{all} started{plan}");
    let rows: Vec<[String; 6]> = r
        .agents
        .iter()
        .map(|a| {
            let role = serde_json::to_value(a.role).ok();
            let who = match (&a.harness, &a.model) {
                (Some(harness), Some(model)) => format!("{} · {}", clean(harness), clean(model)),
                _ => "unknown".to_owned(),
            };
            [
                format!("#{}", a.ticket),
                role.as_ref()
                    .and_then(|v| v.as_str())
                    .unwrap_or_default()
                    .to_owned(),
                who,
                a.elapsed_seconds.map_or("?".to_owned(), span),
                a.spend
                    .credits
                    .map_or("unmetered".to_owned(), |c| format!("{} cr", credits(c))),
                outcome(a),
            ]
        })
        .collect();
    let width = |i: usize| rows.iter().map(|r| r[i].chars().count()).max().unwrap_or(0);
    let w: Vec<usize> = (0..5).map(width).collect();
    for [ticket, role, who, took, spend, outcome] in &rows {
        let _ = writeln!(
            out,
            "  {ticket:<a$}  {role:<b$}  {who:<c$}  {took:>d$}  {spend:>e$}  {outcome}",
            a = w[0],
            b = w[1],
            c = w[2],
            d = w[3],
            e = w[4],
        );
    }
    let _ = writeln!(
        out,
        "  not counted: the fleet's own check-ins (not recorded one by one)"
    );

    let merged = r.tickets.iter().filter(|t| t.outcome == Outcome::Merged);
    let merged = merged.count();
    let metered: Vec<f64> = r.tickets.iter().filter_map(|t| t.cost.credits).collect();
    let _ = writeln!(out, "\nspend");
    let _ = if metered.is_empty() {
        writeln!(
            out,
            "  per agent  unmetered: no cost record gives a figure for any of the {merged} merged tickets"
        )
    } else {
        writeln!(
            out,
            "  metered    {} credits over {} of {merged} merged tickets; {} unknown, never counted as zero",
            credits(metered.iter().sum()),
            metered.len(),
            merged.saturating_sub(metered.len())
        )
    };

    let p = &r.proof;
    let waste = [&p.duplicate_starts, &p.unapproved_agents, &p.left_running];
    let _ = writeln!(
        out,
        "\n{}",
        if waste.iter().all(|m| known(m) == Some(0)) {
            "nothing wasted"
        } else if waste.iter().any(|m| known(m).is_some_and(|n| n > 0)) {
            "look at these"
        } else {
            "not all proven"
        }
    );
    let lines = [
        (&p.duplicate_starts, "duplicate start", "duplicate starts"),
        (
            &p.unapproved_agents,
            "unapproved agent",
            "unapproved agents",
        ),
        (
            &p.caught_before_merge,
            "caught before merge",
            "caught before merge",
        ),
        (&p.left_running, "left running", "left running"),
        (&p.refused_starts, "start refused", "starts refused"),
    ]
    .map(|(metric, one, many)| {
        let label = match known(metric) {
            Some(1) => format!("1 {one}"),
            Some(n) => format!("{n} {many}"),
            None => format!("unknown {many}"),
        };
        (label, clean(&metric.detail))
    });
    let wide = lines.iter().map(|l| l.0.len()).max().unwrap_or(0);
    for (label, detail) in lines {
        let _ = writeln!(out, "  {label:<wide$}   {detail}");
    }

    match r.coverage.gaps.as_slice() {
        [] => {
            let _ = writeln!(out, "\ncomplete: every read was complete");
        }
        gaps => {
            let reads = if gaps.len() == 1 { "read" } else { "reads" };
            let _ = writeln!(out, "\npartial: {} {reads} incomplete", gaps.len());
            for gap in gaps {
                let _ = writeln!(out, "  {}", clean(gap));
            }
        }
    }
    out
}
