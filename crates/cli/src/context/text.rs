use super::report::{
    AgentState, AgentUnknown, Answer, Loads, Margin, Outcome, Report, Tokens, TokensUnknown,
};

pub fn report(report: &Report) -> String {
    let margin = |m: &Margin| match m {
        Margin::Unmeasured => "unmeasured".to_owned(),
        Margin::Measured {
            low_percent,
            high_percent,
            ..
        } => format!("{low_percent:+}% to {high_percent:+}%"),
    };
    let mut out = format!(
        "openwiz context · project {} · read {} · skill use over {} days\n\
         Counts are estimates, about one token for every 4 bytes; margin: Claude {}, GPT {}.\n",
        report.project.folder,
        report.read_at,
        report.window.days,
        margin(&report.estimate.margins.claude),
        margin(&report.estimate.margins.gpt),
    );
    for entry in &report.agents {
        let name = entry.agent.display();
        match &entry.state {
            AgentState::Unknown { reason } => {
                let why = match reason {
                    AgentUnknown::NotRead => "this OpenWiz build does not read agent folders yet",
                    AgentUnknown::Unreadable => "config folder is unreadable",
                };
                out.push_str(&format!("{name}: unknown ({why})\n"));
            }
            AgentState::NotInstalled => out.push_str(&format!("{name}: not installed\n")),
            AgentState::Installed { items, totals, .. } => {
                if totals.unknown_items > 0 {
                    out.push_str(&format!(
                        "{name}: about {} tokens at launch, plus {} unknown\n",
                        totals.known_tokens, totals.unknown_items
                    ));
                } else {
                    out.push_str(&format!(
                        "{name}: about {} tokens at launch\n",
                        totals.known_tokens
                    ));
                }
                for item in items {
                    let tokens = match item.tokens {
                        Tokens::Estimate { value } => format!("about {value} tokens"),
                        Tokens::Unknown { reason } => {
                            let why = match reason {
                                TokensUnknown::NotStarted => "not started",
                                TokensUnknown::Unreadable => "unreadable",
                                TokensUnknown::NotRead => "not read",
                            };
                            format!("unknown ({why})")
                        }
                    };
                    let suffix = if item.loads == Loads::OnDemand {
                        " (on-demand)"
                    } else {
                        ""
                    };
                    out.push_str(&format!(
                        "  {} · {tokens}{suffix}\n",
                        crate::clean(&item.name)
                    ));
                }
            }
        }
    }
    if report.recommendations.is_empty() {
        out.push_str("No recommendations.\n");
    }
    for rec in &report.recommendations {
        out.push_str(&format!("{} · {}\n", rec.id, crate::clean(&rec.reason)));
    }
    out
}

pub fn answer(answer: &Answer) -> String {
    match &answer.outcome {
        Outcome::Refused { message, .. } => format!("{message}\n"),
        Outcome::Preview { changes, .. }
        | Outcome::Applied { changes, .. }
        | Outcome::Restored { changes, .. } => format!(
            "openwiz context {} {}: {} skill setting(s)\n",
            answer.kind.word(),
            answer.id,
            changes.len()
        ),
    }
}
