use openwiz_adapter_github::tick::Comment;
use openwiz_core::fleet::fleets::PrRow;
use openwiz_core::fleet::model::{IssueState, Number};
use openwiz_core::usage::parse_utc;
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum LeaseKind {
    Bot,
    Human,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Lease {
    pub ticket: Number,
    pub pr: Option<Number>,
    pub builder_login: String,
    pub kind: LeaseKind,
    pub last_beat_at: u64,
    pub expires_at: u64,
}

#[allow(
    dead_code,
    reason = "requeue is the leases-and-reaper ticket's action; the preview proposes only comment-close"
)]
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum ReapAction {
    CommentClose,
    Requeue,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct ReapEntry {
    pub pr: Number,
    pub reason: String,
    pub action: ReapAction,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Preview {
    pub leases: Vec<Lease>,
    pub reap: Vec<ReapEntry>,
}

const LEASE: &str = "launch-fleet: lease ";
const REAP: &str = "launch-fleet: reap ";

pub fn preview(world: &super::graph::World, now: u64) -> Preview {
    let open_tickets = world
        .issues
        .values()
        .filter(|i| i.state == IssueState::Open)
        .map(|i| i.number)
        .collect();
    let open_prs = world
        .prs
        .iter()
        .filter_map(|p| match p {
            PrRow::Open(f) => Some((f.number, f.closes.iter().map(|l| l.number).collect())),
            _ => None,
        })
        .collect::<Vec<_>>();
    from_records(
        &open_tickets,
        &open_prs,
        &world.comments,
        &world.authors,
        now,
    )
}

fn from_records(
    open_tickets: &BTreeSet<Number>,
    open_prs: &[(Number, Vec<Number>)],
    comments: &BTreeMap<Number, Vec<Comment>>,
    authors: &BTreeSet<String>,
    now: u64,
) -> Preview {
    let records = |n: Number| {
        comments
            .get(&n)
            .into_iter()
            .flatten()
            .filter(|c| super::records::authored(c, authors))
    };
    let mut leases = Vec::new();
    let mut candidates = BTreeSet::new();
    let mut live = BTreeSet::new();
    for &ticket in open_tickets {
        let Some(newest) = records(ticket)
            .filter(|c| first_line(&c.body).starts_with(LEASE))
            .max_by_key(|c| (c.created, c.id))
        else {
            continue;
        };
        let closing = open_prs
            .iter()
            .filter(|(_, closes)| closes.contains(&ticket))
            .map(|(pr, _)| *pr);
        let Some(lease) = parse_lease(ticket, newest, open_prs) else {
            live.extend(closing);
            continue;
        };
        let expired_bot = lease.kind == LeaseKind::Bot && now > lease.expires_at;
        let reaped = |pr: Number| {
            records(pr).any(|c| {
                first_line(&c.body)
                    .strip_prefix(REAP)
                    .is_some_and(|r| !r.trim().is_empty())
                    && c.created >= newest.updated
            })
        };
        match lease.pr {
            Some(pr) if expired_bot && !reaped(pr) => {
                candidates.insert(pr);
            }
            None if expired_bot => {}
            _ => live.extend(closing),
        }
        leases.push(lease);
    }
    let reap = candidates
        .difference(&live)
        .map(|&pr| ReapEntry {
            pr,
            reason: "lease expired".into(),
            action: ReapAction::CommentClose,
        })
        .collect();
    Preview { leases, reap }
}

fn parse_lease(
    ticket: Number,
    record: &Comment,
    open_prs: &[(Number, Vec<Number>)],
) -> Option<Lease> {
    let rest = first_line(&record.body).strip_prefix(LEASE)?;
    let (login, until) = rest.split_once(" until ")?;
    if !is_login(login) {
        return None;
    }
    let expires_at = u64::try_from(parse_utc(until).ok()?)
        .ok()?
        .checked_mul(1000)?;
    let last_beat_at = record.updated.max(record.created);
    if expires_at < last_beat_at {
        return None;
    }
    let mut prs = open_prs
        .iter()
        .filter(|(_, closes)| closes.contains(&ticket))
        .map(|(pr, _)| *pr);
    let pr = match (prs.next(), prs.next()) {
        (Some(pr), None) => Some(pr),
        _ => None,
    };
    Some(Lease {
        ticket,
        pr,
        builder_login: login.to_owned(),
        kind: if login.ends_with("[bot]") {
            LeaseKind::Bot
        } else {
            LeaseKind::Human
        },
        last_beat_at,
        expires_at,
    })
}

fn first_line(body: &str) -> &str {
    body.lines().next().unwrap_or("")
}

fn is_login(login: &str) -> bool {
    let name = login.strip_suffix("[bot]").unwrap_or(login);
    !name.is_empty()
        && name.len() <= 39
        && !name.starts_with('-')
        && !name.ends_with('-')
        && !name.contains("--")
        && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const NOW_2026_10_30_0000Z: u64 = 1_793_318_400_000;
    const AUTHOR: &str = "syn-owner";

    fn n(v: u64) -> Number {
        Number::new(v).unwrap()
    }

    fn record(id: u64, body: &str, created: u64, updated: u64) -> Comment {
        Comment {
            id: n(id),
            author: Some(AUTHOR.into()),
            body: body.into(),
            created,
            updated,
        }
    }

    fn run(
        tickets: &[u64],
        prs: &[(u64, &[u64])],
        comments: Vec<(u64, Vec<Comment>)>,
        now: u64,
    ) -> Preview {
        let open_tickets = tickets.iter().map(|&t| n(t)).collect();
        let open_prs = prs
            .iter()
            .map(|(pr, closes)| (n(*pr), closes.iter().map(|&t| n(t)).collect()))
            .collect::<Vec<_>>();
        let comments = comments
            .into_iter()
            .map(|(k, v)| (n(k), v))
            .collect::<BTreeMap<_, _>>();
        let authors = BTreeSet::from([AUTHOR.to_owned()]);
        from_records(&open_tickets, &open_prs, &comments, &authors, now)
    }

    const BEAT_2026_10_29_2200Z: u64 = 1_793_311_200_000;
    const PAST: &str = "2026-10-29T23:00:00Z";
    const FUTURE: &str = "2026-10-30T01:00:00Z";
    const PAST_MS: u64 = 1_793_314_800_000;
    const FUTURE_MS: u64 = 1_793_322_000_000;

    #[test]
    fn fresh_expired_bot_and_expired_human_leases_preview_only_the_bot_pr_for_reaping() {
        let p = run(
            &[961, 962, 963],
            &[(1961, &[961]), (1962, &[962]), (1963, &[963])],
            vec![
                (
                    961,
                    vec![record(
                        1,
                        &format!("launch-fleet: lease syn-bot[bot] until {FUTURE}"),
                        BEAT_2026_10_29_2200Z,
                        BEAT_2026_10_29_2200Z,
                    )],
                ),
                (
                    962,
                    vec![record(
                        2,
                        &format!("launch-fleet: lease syn-bot[bot] until {PAST}"),
                        BEAT_2026_10_29_2200Z,
                        BEAT_2026_10_29_2200Z,
                    )],
                ),
                (
                    963,
                    vec![record(
                        3,
                        &format!("launch-fleet: lease syn-human until {PAST}"),
                        BEAT_2026_10_29_2200Z,
                        BEAT_2026_10_29_2200Z,
                    )],
                ),
            ],
            NOW_2026_10_30_0000Z,
        );
        let tickets: Vec<_> = p
            .leases
            .iter()
            .map(|l| (l.ticket.get(), l.pr.map(|n| n.get()), l.kind))
            .collect();
        assert_eq!(
            tickets,
            vec![
                (961, Some(1961), LeaseKind::Bot),
                (962, Some(1962), LeaseKind::Bot),
                (963, Some(1963), LeaseKind::Human),
            ]
        );
        assert_eq!(p.leases[1].expires_at, PAST_MS);
        assert_eq!(p.leases[0].expires_at, FUTURE_MS);
        assert_eq!(p.leases[1].last_beat_at, BEAT_2026_10_29_2200Z);
        assert_eq!(
            p.reap,
            vec![ReapEntry {
                pr: n(1962),
                reason: "lease expired".into(),
                action: ReapAction::CommentClose,
            }]
        );
    }

    #[test]
    fn no_lease_records_give_an_empty_preview() {
        let p = run(
            &[961, 962, 963],
            &[(1961, &[961])],
            vec![
                (
                    961,
                    vec![record(
                        1,
                        "launch-fleet: started",
                        BEAT_2026_10_29_2200Z,
                        BEAT_2026_10_29_2200Z,
                    )],
                ),
                (962, vec![]),
            ],
            NOW_2026_10_30_0000Z,
        );
        assert_eq!(p, Preview::default());
        assert_eq!(
            run(&[], &[], vec![], NOW_2026_10_30_0000Z),
            Preview::default()
        );
    }

    #[test]
    fn a_lease_expires_only_after_its_until_time() {
        let body = format!("launch-fleet: lease syn-bot[bot] until {PAST}");
        let at = |now| {
            run(
                &[962],
                &[(1962, &[962])],
                vec![(
                    962,
                    vec![record(
                        2,
                        &body,
                        BEAT_2026_10_29_2200Z,
                        BEAT_2026_10_29_2200Z,
                    )],
                )],
                now,
            )
        };
        assert!(at(PAST_MS).reap.is_empty());
        assert_eq!(at(PAST_MS + 1).reap.len(), 1);
    }

    #[test]
    fn the_newest_lease_record_decides_and_a_malformed_newest_one_shows_nothing() {
        let old = record(
            1,
            &format!("launch-fleet: lease syn-bot[bot] until {PAST}"),
            BEAT_2026_10_29_2200Z - 10,
            BEAT_2026_10_29_2200Z - 10,
        );
        let renewed = record(
            2,
            &format!("launch-fleet: lease syn-bot[bot] until {FUTURE}"),
            BEAT_2026_10_29_2200Z,
            BEAT_2026_10_29_2200Z,
        );
        let p = run(
            &[962],
            &[(1962, &[962])],
            vec![(962, vec![renewed, old.clone()])],
            NOW_2026_10_30_0000Z,
        );
        assert_eq!(p.leases.len(), 1);
        assert_eq!(p.leases[0].expires_at, FUTURE_MS);
        assert!(p.reap.is_empty());
        let same_time = [
            record(
                7,
                &format!("launch-fleet: lease syn-bot[bot] until {FUTURE}"),
                BEAT_2026_10_29_2200Z,
                BEAT_2026_10_29_2200Z,
            ),
            record(
                8,
                &format!("launch-fleet: lease syn-bot[bot] until {PAST}"),
                BEAT_2026_10_29_2200Z,
                BEAT_2026_10_29_2200Z,
            ),
        ];
        let p = run(
            &[962],
            &[(1962, &[962])],
            vec![(962, same_time.to_vec())],
            NOW_2026_10_30_0000Z,
        );
        assert_eq!(p.leases[0].expires_at, PAST_MS);
        assert_eq!(p.reap.len(), 1);

        for bad in [
            "launch-fleet: lease syn-bot[bot] until 2026-10-29 23:00:00",
            "launch-fleet: lease syn-bot[bot] until 2026-02-30T00:00:00Z",
            "launch-fleet: lease syn-bot[bot]",
            "launch-fleet: lease -bad- until 2026-10-29T23:00:00Z",
            "launch-fleet: lease syn bot until 2026-10-29T23:00:00Z",
            "launch-fleet: lease  until 2026-10-29T23:00:00Z",
            "launch-fleet: lease syn-bot[bot] until 2026-10-29T21:00:00Z",
        ] {
            let newest = record(3, bad, BEAT_2026_10_29_2200Z, BEAT_2026_10_29_2200Z);
            let p = run(
                &[962],
                &[(1962, &[962])],
                vec![(962, vec![old.clone(), newest])],
                NOW_2026_10_30_0000Z,
            );
            assert_eq!(p, Preview::default(), "accepted: {bad}");
        }
    }

    #[test]
    fn two_open_prs_for_one_ticket_or_a_pr_shared_with_a_live_lease_are_not_reaped() {
        let expired = format!("launch-fleet: lease syn-bot[bot] until {PAST}");
        let p = run(
            &[962],
            &[(1962, &[962]), (1972, &[962])],
            vec![(
                962,
                vec![record(
                    2,
                    &expired,
                    BEAT_2026_10_29_2200Z,
                    BEAT_2026_10_29_2200Z,
                )],
            )],
            NOW_2026_10_30_0000Z,
        );
        assert_eq!(p.leases[0].pr, None);
        assert!(p.reap.is_empty());

        let fresh = format!("launch-fleet: lease syn-bot[bot] until {FUTURE}");
        let p = run(
            &[961, 962, 964],
            &[(1962, &[961, 962]), (1964, &[964, 962])],
            vec![
                (
                    961,
                    vec![record(
                        1,
                        &fresh,
                        BEAT_2026_10_29_2200Z,
                        BEAT_2026_10_29_2200Z,
                    )],
                ),
                (
                    962,
                    vec![record(
                        2,
                        &expired,
                        BEAT_2026_10_29_2200Z,
                        BEAT_2026_10_29_2200Z,
                    )],
                ),
                (
                    964,
                    vec![record(
                        4,
                        &expired,
                        BEAT_2026_10_29_2200Z,
                        BEAT_2026_10_29_2200Z,
                    )],
                ),
            ],
            NOW_2026_10_30_0000Z,
        );
        assert_eq!(p.leases.len(), 3);
        assert_eq!(
            p.reap.iter().map(|r| r.pr.get()).collect::<Vec<_>>(),
            vec![1964]
        );
    }

    #[test]
    fn a_reap_record_newer_than_the_lease_stops_a_second_reap() {
        let expired = format!("launch-fleet: lease syn-bot[bot] until {PAST}");
        let reaped = |at| {
            run(
                &[962],
                &[(1962, &[962])],
                vec![
                    (
                        962,
                        vec![record(
                            2,
                            &expired,
                            BEAT_2026_10_29_2200Z,
                            BEAT_2026_10_29_2200Z,
                        )],
                    ),
                    (
                        1962,
                        vec![record(5, "launch-fleet: reap lease expired", at, at)],
                    ),
                ],
                NOW_2026_10_30_0000Z,
            )
        };
        assert!(reaped(BEAT_2026_10_29_2200Z + 1).reap.is_empty());
        assert_eq!(reaped(BEAT_2026_10_29_2200Z - 1).reap.len(), 1);
        assert_eq!(reaped(BEAT_2026_10_29_2200Z + 1).leases.len(), 1);
    }

    #[test]
    fn only_record_authors_and_open_tickets_count() {
        let expired = format!("launch-fleet: lease syn-bot[bot] until {PAST}");
        let mut stranger = record(2, &expired, BEAT_2026_10_29_2200Z, BEAT_2026_10_29_2200Z);
        stranger.author = Some("syn-stranger".into());
        let mut ghost = record(2, &expired, BEAT_2026_10_29_2200Z, BEAT_2026_10_29_2200Z);
        ghost.author = None;
        for c in [stranger, ghost] {
            assert_eq!(
                run(
                    &[962],
                    &[(1962, &[962])],
                    vec![(962, vec![c])],
                    NOW_2026_10_30_0000Z
                ),
                Preview::default()
            );
        }
        let closed = run(
            &[],
            &[(1962, &[962])],
            vec![(
                962,
                vec![record(
                    2,
                    &expired,
                    BEAT_2026_10_29_2200Z,
                    BEAT_2026_10_29_2200Z,
                )],
            )],
            NOW_2026_10_30_0000Z,
        );
        assert_eq!(closed, Preview::default());
    }

    // catches: the preview re-filtering record authors case-sensitively, so a
    // record author's capitalised login loses its leases and reap records (R3).
    #[test]
    fn a_record_author_with_a_capitalised_login_still_counts() {
        let expired = format!("launch-fleet: lease syn-bot[bot] until {PAST}");
        let mut lease = record(2, &expired, BEAT_2026_10_29_2200Z, BEAT_2026_10_29_2200Z);
        lease.author = Some("Syn-Owner".into());
        let p = run(
            &[962],
            &[(1962, &[962])],
            vec![(962, vec![lease.clone()])],
            NOW_2026_10_30_0000Z,
        );
        assert_eq!(p.leases.len(), 1);
        assert_eq!(
            p.reap.iter().map(|r| r.pr.get()).collect::<Vec<_>>(),
            vec![1962]
        );

        let mut reap = record(
            5,
            "launch-fleet: reap lease expired",
            BEAT_2026_10_29_2200Z + 1,
            BEAT_2026_10_29_2200Z + 1,
        );
        reap.author = Some("SYN-OWNER".into());
        let p = run(
            &[962],
            &[(1962, &[962])],
            vec![(962, vec![lease]), (1962, vec![reap])],
            NOW_2026_10_30_0000Z,
        );
        assert_eq!(p.leases.len(), 1);
        assert!(p.reap.is_empty());
    }

    // catches: a lease whose ticket has several open pull requests (pr: null), or
    // whose newest record is unreadable, leaving a shared pull request
    // unprotected, so another ticket's expired bot lease lists it for closing (R4).
    #[test]
    fn a_pr_shared_with_an_ambiguous_or_unresolved_lease_is_not_reaped() {
        let expired_bot = format!("launch-fleet: lease syn-bot[bot] until {PAST}");
        let holders = [
            format!("launch-fleet: lease syn-human until {PAST}"),
            format!("launch-fleet: lease syn-human until {FUTURE}"),
            format!("launch-fleet: lease syn-bot[bot] until {FUTURE}"),
            "launch-fleet: lease syn-human until 2026-02-30T00:00:00Z".to_owned(),
        ];
        for other in holders {
            let p = run(
                &[962, 963],
                &[(1962, &[962, 963]), (1963, &[963])],
                vec![
                    (
                        962,
                        vec![record(
                            2,
                            &expired_bot,
                            BEAT_2026_10_29_2200Z,
                            BEAT_2026_10_29_2200Z,
                        )],
                    ),
                    (
                        963,
                        vec![record(
                            3,
                            &other,
                            BEAT_2026_10_29_2200Z,
                            BEAT_2026_10_29_2200Z,
                        )],
                    ),
                ],
                NOW_2026_10_30_0000Z,
            );
            assert_eq!(p.leases[0].pr, Some(n(1962)), "{other}");
            assert!(p.leases.get(1).is_none_or(|l| l.pr.is_none()), "{other}");
            assert!(p.reap.is_empty(), "reaped beside: {other}");
        }

        let p = run(
            &[962, 963],
            &[(1962, &[962, 963])],
            vec![(
                962,
                vec![record(
                    2,
                    &expired_bot,
                    BEAT_2026_10_29_2200Z,
                    BEAT_2026_10_29_2200Z,
                )],
            )],
            NOW_2026_10_30_0000Z,
        );
        assert_eq!(
            p.reap.iter().map(|r| r.pr.get()).collect::<Vec<_>>(),
            vec![1962]
        );
    }

    #[test]
    fn empty_lease_preview_leaves_envelope_unchanged() {
        let before = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        let mut doc = before.clone();
        super::super::attach_preview_fields(&mut doc, Preview::default(), None).unwrap();
        assert_eq!(doc, before);
    }

    #[test]
    fn populated_leases_and_reap_serialize_with_contract_names() {
        let preview = Preview {
            leases: vec![
                Lease {
                    ticket: Number::new(961).unwrap(),
                    pr: Some(Number::new(1961).unwrap()),
                    builder_login: "syn-bot[bot]".into(),
                    kind: LeaseKind::Bot,
                    last_beat_at: 1_793_399_700_000,
                    expires_at: 1_793_400_600_000,
                },
                Lease {
                    ticket: Number::new(962).unwrap(),
                    pr: None,
                    builder_login: "syn-human".into(),
                    kind: LeaseKind::Human,
                    last_beat_at: 1_793_399_800_000,
                    expires_at: 1_793_401_600_000,
                },
            ],
            reap: vec![
                ReapEntry {
                    pr: Number::new(1963).unwrap(),
                    reason: "lease expired".into(),
                    action: ReapAction::CommentClose,
                },
                ReapEntry {
                    pr: Number::new(1964).unwrap(),
                    reason: "builder stopped".into(),
                    action: ReapAction::Requeue,
                },
            ],
        };
        let mut doc = json!({"schema": "openwiz.fleet-tick.v1", "actions": []});
        super::super::attach_preview_fields(&mut doc, preview.clone(), None).unwrap();
        assert_eq!(doc["leases"][0]["kind"], "bot");
        assert_eq!(doc["leases"][0]["pr"], 1961);
        assert_eq!(doc["leases"][1]["kind"], "human");
        assert_eq!(doc["leases"][1]["pr"], serde_json::Value::Null);
        assert_eq!(doc["reap"][0]["action"], "comment-close");
        assert_eq!(doc["reap"][1]["action"], "requeue");

        let mut not_object = json!([]);
        assert!(super::super::attach_preview_fields(&mut not_object, preview, None).is_err());
        assert_eq!(not_object, json!([]));
    }
}
