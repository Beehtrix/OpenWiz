use openwiz_core::fleet::model::{IssueState, Number};
use openwiz_core::fleet::tick::Observed;
use serde::Serialize;
use std::collections::BTreeSet;

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct WidthCollision {
    pub path: String,
    pub tickets: Vec<Number>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Width {
    pub startable: u64,
    pub total: u64,
    pub share: f64,
    pub collisions: Vec<WidthCollision>,
}

pub fn preview(world: &super::graph::World) -> Option<Width> {
    if std::env::var_os("OPENWIZ_FLEET_TICK_WIDTH").as_deref() == Some("0".as_ref()) {
        return None;
    }
    let Observed::Complete(fleets) = &world.snapshot.fleets else {
        return None;
    };
    if fleets.is_empty() {
        return None;
    }
    let mut tickets = BTreeSet::new();
    for fleet in fleets {
        let Observed::Complete(facts) = &fleet.facts else {
            return None;
        };
        if facts.issue.state == IssueState::Closed {
            continue;
        }
        if let Some(plan) = &facts.approval {
            for ticket in &facts.tickets {
                if plan.rows.contains_key(&ticket.number)
                    && world.issues[&ticket.number].state == IssueState::Open
                {
                    tickets.insert(ticket.number);
                }
            }
        }
    }
    let total = tickets.len() as u64;
    let mut startable = 0;
    let mut claims = Vec::new();
    let mut collisions = BTreeSet::new();
    for number in tickets {
        let row = &world.issues[&number];
        if row
            .blocked_by
            .nodes
            .iter()
            .all(|link| world.issues[&link.number].state == IssueState::Closed)
        {
            startable += 1;
        }
        let paths = owned(&row.body, &world.repository.name);
        for path in &paths {
            for (other, prior) in &claims {
                if let Some(common) = path.collision(prior) {
                    collisions.insert((*other, number, common.to_owned()));
                }
            }
        }
        claims.extend(paths.into_iter().map(|path| (number, path)));
    }
    Some(Width {
        startable,
        total,
        share: if total == 0 {
            0.0
        } else {
            format!("{:.4}", startable as f64 / total as f64)
                .parse()
                .ok()?
        },
        collisions: collisions
            .into_iter()
            .map(|(a, b, path)| WidthCollision {
                path,
                tickets: vec![a, b],
            })
            .collect(),
    })
}

#[derive(Eq, PartialEq, Ord, PartialOrd)]
struct Claim {
    repo: String,
    path: String,
    shared: bool,
}

impl Claim {
    fn collision<'a>(&'a self, other: &'a Self) -> Option<&'a str> {
        if self.shared && other.shared || self.repo != other.repo {
            return None;
        }
        let (a, b) = (&self.path, &other.path);
        for (x, y) in a
            .trim_end_matches('/')
            .split('/')
            .zip(b.trim_end_matches('/').split('/'))
        {
            if x == "**" || y == "**" {
                break;
            }
            if !segments_overlap(x, y) {
                return None;
            }
        }
        let rank = |p: &str, other: &str| {
            let folder =
                p.ends_with('/') || other.strip_prefix(p).is_some_and(|s| s.starts_with('/'));
            (
                !folder && !p.contains(['*', '?', '[']),
                p.trim_end_matches('/').split('/').count(),
                !p.ends_with('/'),
                p.len(),
            )
        };
        Some(if (rank(a, b), a) > (rank(b, a), b) {
            a
        } else {
            b
        })
    }
}

fn segments_overlap(a: &str, b: &str) -> bool {
    if a == b || a.contains('[') || b.contains('[') {
        return true;
    }
    if !a.contains(['*', '?']) && !b.contains(['*', '?']) {
        return false;
    }
    let compatible = |(x, y)| x == y || x == '?' || y == '?';
    if a.contains('*') && b.contains('*') {
        let before_star = |&(x, y): &(char, char)| x != '*' && y != '*';
        return a
            .chars()
            .zip(b.chars())
            .take_while(before_star)
            .all(compatible)
            && a.chars()
                .rev()
                .zip(b.chars().rev())
                .take_while(before_star)
                .all(compatible);
    }
    let (pattern, text) = if b.contains('*') { (b, a) } else { (a, b) };
    let mut pattern = pattern.chars();
    let mut text = text.chars();
    let mut star = None;
    while !text.as_str().is_empty() {
        let before = text.clone();
        match (pattern.next(), text.next()) {
            (Some('*'), _) => {
                text = before;
                star = Some((pattern.clone(), text.clone()));
            }
            (Some(x), Some(y)) if compatible((x, y)) => {}
            _ => {
                let Some((resume, consumed)) = &mut star else {
                    return false;
                };
                if consumed.next().is_none() {
                    return false;
                }
                pattern = resume.clone();
                text = consumed.clone();
            }
        }
    }
    pattern.all(|c| c == '*')
}

fn owned(body: &str, default_repo: &str) -> BTreeSet<Claim> {
    let mut claims = BTreeSet::new();
    let mut section = false;
    let mut fence = None;
    let mut comment = false;
    for line in body.lines() {
        let trimmed = line.trim();
        if let Some((marker, length)) = fence {
            if trimmed.len() >= length && trimmed.trim_matches(marker).is_empty() {
                fence = None;
            }
            continue;
        }
        if !comment && let Some(marker @ ('`' | '~')) = trimmed.chars().next() {
            let tail = trimmed.trim_start_matches(marker);
            let length = trimmed.len() - tail.len();
            if length >= 3 && (marker == '~' || !tail.contains('`')) {
                fence = Some((marker, length));
                continue;
            }
        }
        let mut rest = line;
        let mut visible = String::new();
        while let Some((before, after)) = rest.split_once(if comment { "-->" } else { "<!--" }) {
            if !comment {
                visible.push_str(before);
            }
            comment = !comment;
            rest = after;
        }
        if !comment {
            visible.push_str(rest);
        }
        if visible.starts_with("## ") {
            if section {
                break;
            }
            section = visible.trim_end() == "## Owned paths";
            continue;
        }
        let Some(bullet) = visible.strip_prefix(if section { "- " } else { "**Owned paths:**" })
        else {
            continue;
        };
        let repo = bullet
            .split_once(" in `")
            .and_then(|(_, s)| s.split_once('`'))
            .map_or(default_repo, |(r, _)| r);
        let mut parts = bullet.split('`');
        let mut depth = 0usize;
        while let (Some(text), Some(path)) = (parts.next(), parts.next()) {
            for c in text.chars() {
                match c {
                    '(' => depth += 1,
                    ')' => depth = depth.saturating_sub(1),
                    _ => {}
                }
            }
            if depth == 0
                && path != repo
                && !path.contains(' ')
                && !path
                    .trim_end_matches('/')
                    .split('/')
                    .any(|p| matches!(p, "" | "." | ".."))
            {
                claims.insert(Claim {
                    repo: repo.to_ascii_lowercase(),
                    path: path.to_owned(),
                    shared: bullet.contains("(shared"),
                });
            }
        }
    }
    claims
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn empty_width_preview_omits_width_key() {
        let before = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        let mut doc = before.clone();
        super::super::attach_preview_fields(
            &mut doc,
            super::super::leases::Preview::default(),
            None,
        )
        .unwrap();
        assert_eq!(doc, before);
    }

    #[test]
    fn populated_width_serializes_with_contract_names_and_rejects_non_finite_share() {
        let width = Width {
            startable: 2,
            total: 3,
            share: 0.6667,
            collisions: vec![WidthCollision {
                path: "crates/cli/src/fleet_tick.rs".into(),
                tickets: vec![Number::new(961).unwrap(), Number::new(962).unwrap()],
            }],
        };
        let mut doc = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        super::super::attach_preview_fields(
            &mut doc,
            super::super::leases::Preview::default(),
            Some(width),
        )
        .unwrap();
        assert_eq!(
            doc["width"],
            json!({
                "startable": 2,
                "total": 3,
                "share": 0.6667,
                "collisions": [{"path": "crates/cli/src/fleet_tick.rs", "tickets": [961, 962]}]
            })
        );

        let before = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        let mut failed = before.clone();
        let bad_width = Width {
            startable: 1,
            total: 1,
            share: f64::NAN,
            collisions: vec![],
        };
        assert!(
            super::super::attach_preview_fields(
                &mut failed,
                super::super::leases::Preview::default(),
                Some(bad_width),
            )
            .is_err()
        );
        assert_eq!(failed, before);
    }
}
