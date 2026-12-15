use super::{ROOT, Sandbox, schema};
use openwiz_adapter_github::tick::{COMMENTS, REF, REPOSITORY_FIELDS, TickReads};
use openwiz_adapter_github::tickets::{
    CHECK_FIELDS, COMPARE_JQ, ISSUE_FIELDS, PR_FIELDS, Tickets, VERDICTS_JQ,
};
use openwiz_core::messaging::sha256_hex;
use openwiz_core::model::Timestamp;
use openwiz_core::ops::Clock;
use openwiz_core::usage::parse_utc;
use serde_json::{Value, json};
use std::ffi::OsString;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

const NAME: &str = "synthetic-owner/example-repo";
const URL: &str = "https://example.invalid/synthetic-owner/example-repo";
const BOT: &str = "openwiz[bot]";
const BUILDER: (&str, &str, &str) = ("Claude Code", "Opus 5.5 Medium", "build-ticket@1.0.1");
const REVIEWER: (&str, &str, &str) = ("Codex", "Sol 6.2 Medium", "review-ticket@1.0.1");

struct At;
impl Clock for At {
    fn now(&self) -> Timestamp {
        Timestamp(ms("11:50:02") as i64)
    }
    fn monotonic(&self) -> Instant {
        Instant::now()
    }
}

fn ms(time: &str) -> u64 {
    parse_utc(&format!("2030-01-14T{time}Z")).unwrap() as u64 * 1000
}

fn oid(digit: char) -> String {
    std::iter::repeat_n(digit, 40).collect()
}

fn said(time: &str, author: &str, body: &str) -> Value {
    json!({"id": ms(time) / 1000 % 86_400, "author": author, "body": body, "created": ms(time), "updated": ms(time)})
}

fn record(time: &str, line: &str) -> Value {
    said(time, BOT, &format!("launch-fleet: {line}"))
}

fn note(from: &str, to: &str, role: &str, state: &str, who: (&str, &str, &str)) -> Value {
    let (harness, model, skill) = who;
    said(
        from,
        BOT,
        &format!(
            "<!-- openwiz:status v1 -->\nagent: {role}\nstate: {state}\nharness: {harness}\nmodel: {model}\nskills: {skill}\nstep: Synthetic step.\ntime: 2030-01-14T{to}Z"
        ),
    )
}

fn linked(mut note: Value, pr: &str) -> Value {
    let body = format!("{}\npr: {pr}", note["body"].as_str().unwrap());
    note["body"] = json!(body);
    note
}

struct Ticket {
    number: u64,
    pull: u64,
    merged: bool,
    comments: Vec<Value>,
    pull_comments: Vec<Value>,
}

struct World {
    tickets: Vec<Ticket>,
    approved: Vec<u64>,
    broken: Vec<Vec<String>>,
    twin: Option<u64>,
    hidden: usize,
}

fn argv(words: &[&str]) -> Vec<String> {
    words.iter().map(|w| (*w).to_owned()).collect()
}

fn api(path: &str) -> String {
    format!("repos/{{owner}}/{{repo}}/{path}")
}

fn comments_argv(n: u64) -> Vec<String> {
    let path = api(&format!("issues/{n}/comments?per_page=100"));
    argv(&["api", &path, "--paginate", "--jq", COMMENTS])
}

fn node(n: u64, kind: &str) -> Value {
    json!({"id": format!("synthetic-ref-{n}"), "number": n, "url": format!("{URL}/{kind}/{n}"),
        "repository": {"id": "synthetic-repo", "name": "synthetic", "owner": {"id": "synthetic-owner", "login": "synthetic-owner"}}})
}

fn sub(n: u64) -> Value {
    json!({"id": format!("synthetic-node-{n}"), "number": n, "state": "OPEN", "title": "Synthetic node", "url": format!("{URL}/issues/{n}")})
}

fn issue(title: &str, closed: bool, subs: &[u64], closed_by: &[u64]) -> String {
    let nodes: Vec<Value> = subs.iter().map(|&n| sub(n)).collect();
    json!({
        "blockedBy": {"nodes": [], "totalCount": 0},
        "body": "Synthetic body.\n**Owned paths:** `crates/example/src/lib.rs`\n**Relies on:** nothing\n",
        "closedByPullRequestsReferences": closed_by.iter().map(|&n| node(n, "pull")).collect::<Vec<_>>(),
        "comments": [],
        "labels": [{"color": "ededed", "description": "Synthetic label", "id": "synthetic-label", "name": "ready-for-agent"}],
        "milestone": null,
        "state": if closed { "CLOSED" } else { "OPEN" },
        "subIssues": {"totalCount": nodes.len(), "nodes": nodes},
        "title": title,
    })
    .to_string()
}

impl World {
    fn fleet(costs: [&str; 3]) -> Self {
        let (h1, h2) = (format!("3f9c2d1{}", &oid('1')[7..]), oid('2'));
        let review =
            |from: &str, to: &str, state: &str| note(from, to, "reviewer", state, REVIEWER);
        let build = |from: &str, to: &str| note(from, to, "builder", "done", BUILDER);
        let started = |time: &str, head: &str| record(time, &format!("review started {head}"));
        let verdict = |time: &str, word: &str, head: &str| {
            said(
                time,
                BOT,
                &format!("VERDICT: {word} at {head}\n\nSynthetic report."),
            )
        };
        let merged = |number, pull, comments: Vec<Value>, pull_comments| Ticket {
            number,
            pull,
            merged: true,
            comments,
            pull_comments,
        };
        let tickets = vec![
            merged(
                413,
                421,
                vec![
                    record("09:02:01", "started"),
                    build("09:02:11", "09:43:02"),
                    review("09:44:00", "09:56:10", "done"),
                    record("09:58:00", costs[0]),
                    record("09:59:00", "archived"),
                ],
                vec![
                    started("09:43:50", &oid('3')),
                    verdict("09:56:00", "APPROVE", &oid('3')),
                ],
            ),
            merged(
                414,
                422,
                vec![
                    record("09:03:01", "started"),
                    build("09:03:11", "10:01:20"),
                    review("09:30:00", "09:49:05", "done"),
                    record("10:20:00", costs[1]),
                    record("10:21:00", "archived"),
                ],
                vec![
                    started("09:29:50", &h1),
                    verdict("09:41:00", "CHANGES", &h1),
                    record("09:41:30", &format!("findings sent {h1}")),
                    record("10:02:00", &format!("re-check sent {h2}")),
                    verdict("10:10:00", "APPROVE", &h2),
                ],
            ),
            merged(
                415,
                423,
                vec![
                    record("10:00:01", "started"),
                    build("10:00:11", "10:37:40"),
                    review("10:38:30", "10:47:55", "done"),
                    record("10:50:00", costs[2]),
                    record("10:51:00", "archived"),
                ],
                vec![
                    started("10:38:20", &oid('4')),
                    verdict("10:47:50", "APPROVE", &oid('4')),
                ],
            ),
            Ticket {
                number: 416,
                pull: 424,
                merged: false,
                comments: vec![
                    record("10:40:00", "start refused: synthetic account limit"),
                    record("10:43:01", "started"),
                    build("10:43:11", "11:35:20"),
                    review("11:36:10", "11:47:40", "working"),
                ],
                pull_comments: vec![started("11:36:00", &oid('5'))],
            },
        ];
        Self {
            tickets,
            approved: vec![413, 414, 415, 416],
            broken: vec![],
            twin: None,
            hidden: 0,
        }
    }

    fn local() -> Self {
        let unknown = |pull| format!("cost unknown (PR #{pull}): no cost command");
        let costs = [unknown(421), unknown(422), unknown(423)];
        Self::fleet([&costs[0], &costs[1], &costs[2]])
    }

    fn metered() -> Self {
        let known = |n, pull, builder: &str, reviewer: &str, total: &str| {
            format!(
                "cost: Ticket #{n} cost (PR #{pull}): builder {builder} credits, unknown tokens; reviewer {reviewer} credits, unknown tokens; CI unknown; total {total} credits, unknown tokens, unknown runner minutes"
            )
        };
        let costs = [
            known(413, 421, "12.10", "6.30", "18.40"),
            known(414, 422, "20.00", "11.05", "31.05"),
            "cost unknown (PR #423): the cost command failed".to_owned(),
        ];
        Self::fleet([&costs[0], &costs[1], &costs[2]])
    }

    fn approval(&self) -> Value {
        let hash = oid('e') + &oid('e')[..24];
        let mut rows = String::new();
        let mut text = format!("plan-graph revision v2\nspec #412 body sha256 {hash}\n");
        for n in &self.approved {
            rows += &format!("| #{n} | Synthetic ticket {n} | none | ready-for-agent |\n");
            text += &format!(
                "ticket #{n} blocked-by none body sha256 {hash} title Synthetic ticket {n}\n"
            );
        }
        said(
            "08:55:00",
            "syn-owner",
            &format!(
                "**Plan graph approved by Syn, 2030-01-14, revision 1:** \"approved\"\n\n| Ticket | Title | Blocked by | Label |\n| --- | --- | --- | --- |\n{rows}\nFingerprint: `{}`\n\n```text\n{text}```\n",
                sha256_hex(text.as_bytes())
            ),
        )
    }

    fn scenario(&self) -> Value {
        let numbers: Vec<u64> = self.tickets.iter().map(|t| t.number).collect();
        let fleet_md = "## GitHub identity\n| Setting | Value |\n| --- | --- |\n| Record authors | `openwiz[bot]`, `syn-owner` |\n";
        let rules = api(&format!("contents/docs/agents/fleet.md?ref={}", oid('a')));
        let mut responses = vec![
            (
                argv(&["--version"]),
                "gh version 2.100.0 (2026-09-03)\nhttps://example.invalid/synthetic/release\n"
                    .to_owned(),
            ),
            (
                argv(&["repo", "view", "--json", "nameWithOwner,url"]),
                json!({"nameWithOwner": NAME, "url": URL}).to_string(),
            ),
            (
                argv(&["repo", "view", "--json", REPOSITORY_FIELDS]),
                json!({"defaultBranchRef": {"name": "main"}, "nameWithOwner": NAME, "url": URL})
                    .to_string(),
            ),
            (
                argv(&["repo", "view", "--json", "nameWithOwner,isPrivate"]),
                json!({"nameWithOwner": NAME, "isPrivate": true}).to_string(),
            ),
            (
                argv(&["api", &api("git/ref/heads/main"), "--jq", REF]),
                json!({"sha": oid('a')}).to_string(),
            ),
            (
                argv(&[
                    "api",
                    &rules,
                    "--header",
                    "Accept: application/vnd.github.raw+json",
                ]),
                fleet_md.to_owned(),
            ),
            (argv(&["issue", "view", "412", "--json", ISSUE_FIELDS]), {
                let mut spec: Value =
                    serde_json::from_str(&issue("Synthetic spec", false, &numbers, &[])).unwrap();
                spec["subIssues"]["totalCount"] = json!(numbers.len() + self.hidden);
                spec.to_string()
            }),
            (comments_argv(412), json!([self.approval()]).to_string()),
        ];
        for t in &self.tickets {
            let (n, p) = (t.number.to_string(), t.pull.to_string());
            let twin = self.twin.filter(|_| !t.merged);
            let pulls: Vec<u64> = [Some(t.pull), twin].into_iter().flatten().collect();
            let open = |pull: u64| {
                json!({
                "baseRefName": "main", "closingIssuesReferences": [node(t.number, "issues")], "headRefName": format!("room/syn-{pull}"),
                "headRefOid": oid('7'), "isDraft": false, "number": pull, "mergeCommit": null, "mergedAt": null, "state": "OPEN",
            }).to_string()
            };
            if let Some(twin) = twin {
                let w = twin.to_string();
                responses.extend([
                    (argv(&["pr", "view", &w, "--json", PR_FIELDS]), open(twin)),
                    (
                        argv(&["pr", "checks", &w, "--json", CHECK_FIELDS]),
                        json!([{"bucket": "pass", "name": "build"}]).to_string(),
                    ),
                    (
                        argv(&["pr", "view", &w, "--json", "comments", "--jq", VERDICTS_JQ]),
                        "[]".to_owned(),
                    ),
                ]);
            }
            let merge = oid('9');
            let verdicts: Vec<&Value> = t
                .pull_comments
                .iter()
                .map(|c| &c["body"])
                .filter(|b| b.as_str().unwrap().starts_with("VERDICT: "))
                .collect();
            responses.extend([
                (argv(&["issue", "view", &n, "--json", ISSUE_FIELDS]), issue(&format!("Synthetic ticket {n}"), t.merged, &[], &pulls)),
                (argv(&["pr", "view", &p, "--json", PR_FIELDS]), json!({
                    "baseRefName": "main", "closingIssuesReferences": [node(t.number, "issues")], "headRefName": format!("room/syn-{n}"),
                    "headRefOid": oid('7'), "isDraft": false, "number": t.pull,
                    "mergeCommit": t.merged.then(|| json!({"oid": merge})), "mergedAt": t.merged.then_some("2030-01-14T10:00:00Z"),
                    "state": if t.merged { "MERGED" } else { "OPEN" },
                }).to_string()),
                (argv(&["pr", "checks", &p, "--json", CHECK_FIELDS]), json!([{"bucket": "pass", "name": "build"}]).to_string()),
                (argv(&["pr", "view", &p, "--json", "comments", "--jq", VERDICTS_JQ]), json!(verdicts).to_string()),
                (argv(&["api", &api(&format!("compare/main...{merge}")), "--jq", COMPARE_JQ]), json!({"ahead_by": 0}).to_string()),
                (comments_argv(t.number), json!(t.comments).to_string()),
                (comments_argv(t.pull), json!(t.pull_comments).to_string()),
            ]);
        }
        let responses: Vec<Value> = responses
            .into_iter()
            .map(|(argv, stdout)| match self.broken.contains(&argv) {
                true => json!({"argv": argv, "stderr": "synthetic failure", "exit": 1}),
                false => json!({"argv": argv, "stdout": stdout}),
            })
            .collect();
        json!({
            "scenario": "receipt",
            "description": "A synthetic four-ticket fleet for openwiz receipt",
            "synthetic_assumptions": ["Every record is written as the launch-fleet skill and the agent status contract describe it; no live fleet was read"],
            "responses": responses,
        })
    }

    fn run(&self, test: &str, args: &[&str]) -> (i32, String, String, PathBuf) {
        let dir = Path::new(env!("CARGO_TARGET_TMPDIR"))
            .join("receipt")
            .join(test);
        let _ = fs::remove_dir_all(&dir);
        super::dirs::private_dir_all(&dir).unwrap();
        fs::write(dir.join("scenario.json"), self.scenario().to_string()).unwrap();
        fs::write(
            dir.join("fake-gh.scenario"),
            dir.join("scenario.json").to_str().unwrap(),
        )
        .unwrap();
        std::os::unix::fs::symlink(env!("CARGO_BIN_EXE_fake-gh"), dir.join("gh")).unwrap();
        let args: Vec<OsString> = args.iter().map(OsString::from).collect();
        let (mut out, mut err) = (Vec::new(), Vec::new());
        let code = openwiz_cli::receipt::run_with(
            &Tickets::new(dir.join("gh")),
            &TickReads::new(dir.join("gh")),
            &At,
            Duration::from_secs(30),
            &args,
            &mut out,
            &mut err,
        );
        (
            code,
            String::from_utf8(out).unwrap(),
            String::from_utf8(err).unwrap(),
            dir,
        )
    }

    fn json(&self, test: &str) -> Value {
        let (code, out, err, _) = self.run(test, &["412", "--json"]);
        assert_eq!((code, err.as_str()), (0, ""), "{out}");
        let receipt: Value = serde_json::from_str(&out).unwrap();
        assert_eq!(
            schema::validate(&contract(), &receipt),
            Vec::<String>::new()
        );
        receipt
    }
}

fn fixture(name: &str) -> String {
    fs::read_to_string(
        Path::new(ROOT)
            .join("contracts/fixtures/receipt")
            .join(name),
    )
    .unwrap()
}

fn contract() -> Value {
    serde_json::from_str(
        &fs::read_to_string(Path::new(ROOT).join("contracts/receipt.v1.schema.json")).unwrap(),
    )
    .unwrap()
}

fn metric(receipt: &Value, name: &str) -> (String, Value) {
    let m = &receipt["proof"][name];
    (m["state"].as_str().unwrap().to_owned(), m["value"].clone())
}

#[test]
fn receipt_a_four_ticket_fleet_with_one_caught_review_matches_its_fixture() {
    let world = World::local();
    let receipt = world.json("local-json");
    let expected: Value = serde_json::from_str(&fixture("valid/local-fleet.json")).unwrap();
    assert_eq!(receipt, expected);
    assert_eq!(
        metric(&receipt, "caught_before_merge"),
        ("known".to_owned(), json!(1))
    );
    assert_eq!(
        metric(&receipt, "orchestration_wakes"),
        ("unknown".to_owned(), Value::Null)
    );
    let (code, text, err, dir) = world.run("local-text", &["412"]);
    assert_eq!((code, err.as_str()), (0, ""));
    assert_eq!(text, fixture("local-fleet.txt"));
    let calls = fs::read_to_string(dir.join("gh-invocations.log")).unwrap();
    for call in calls.lines() {
        let call: Vec<String> = serde_json::from_str(call).unwrap();
        assert!(
            ["--version", "repo", "issue", "pr", "api"].contains(&call[0].as_str()),
            "{call:?}"
        );
        assert!(
            !call
                .iter()
                .any(|a| ["--method", "-X", "-f", "-F", "--input"].contains(&a.as_str())),
            "{call:?}"
        );
    }
}

#[test]
fn receipt_ignores_records_from_an_account_that_is_not_a_record_author() {
    let mut world = World::local();
    let forged = note(
        "11:00:00",
        "11:20:00",
        "builder",
        "working",
        ("Forged", "Forged", "forged@9.9.9"),
    );
    world.tickets[3].comments.extend([
        said("11:00:00", "syn-stranger", forged["body"].as_str().unwrap()),
        said("11:01:00", "syn-stranger", "launch-fleet: cost: Ticket #416 cost (PR #424): builder 1 credits, unknown tokens; reviewer 1 credits, unknown tokens; CI unknown; total 2 credits, unknown tokens, unknown runner minutes"),
    ]);
    world.tickets[3].pull_comments.push(said(
        "11:02:00",
        "syn-stranger",
        &format!("VERDICT: APPROVE at {}", oid('5')),
    ));
    let (_, text, _, _) = world.run("forged-text", &["412"]);
    assert_eq!(text, fixture("local-fleet.txt"));
    let expected: Value = serde_json::from_str(&fixture("valid/local-fleet.json")).unwrap();
    assert_eq!(world.json("forged-json"), expected);
}

#[test]
fn receipt_an_unreadable_ticket_is_partial_and_turns_its_proof_lines_unknown() {
    let mut world = World::local();
    world.broken.push(comments_argv(415));
    let receipt = world.json("unread-json");
    assert_eq!(receipt["coverage"]["state"], "partial");
    let gaps = receipt["coverage"]["gaps"].as_array().unwrap();
    assert_eq!(gaps.len(), 1);
    assert!(
        gaps[0]
            .as_str()
            .unwrap()
            .starts_with("ticket #415's comments couldn't be read"),
        "{gaps:?}"
    );
    for name in [
        "duplicate_starts",
        "unapproved_agents",
        "left_running",
        "refused_starts",
    ] {
        assert_eq!(
            metric(&receipt, name),
            ("unknown".to_owned(), Value::Null),
            "{name}"
        );
    }
    assert_eq!(receipt["proof"]["left_running"]["known_count"], 2);
    assert_eq!(receipt["proof"]["left_running"]["total_count"], 3);
    assert_eq!(
        metric(&receipt, "caught_before_merge"),
        ("known".to_owned(), json!(1))
    );
    assert_eq!(
        receipt["tickets"][2]["cost"]["reason"],
        "its records could not be read"
    );
    let (code, text, _, _) = world.run("unread-text", &["412"]);
    assert_eq!(code, 0);
    assert!(
        text.contains("\nnot all proven\n  unknown duplicate starts "),
        "{text}"
    );
    assert!(
        text.contains("\npartial: 1 read incomplete\n  ticket #415's comments couldn't be read"),
        "{text}"
    );
    assert!(
        text.contains("\nagents: at least 6 started, the approved plan unknown\n"),
        "{text}"
    );
    assert!(!text.contains("nothing wasted"), "{text}");
    let mut world = World::local();
    world.twin = Some(425);
    let receipt = world.json("twin");
    assert_eq!(receipt["coverage"]["state"], "partial");
    assert_eq!(
        receipt["coverage"]["gaps"],
        json!([
            "ticket #416 has several pull requests and none is its own: their comments weren't read"
        ])
    );
    assert_eq!(metric(&receipt, "duplicate_starts").0, "unknown");
    assert_eq!(metric(&receipt, "caught_before_merge").0, "unknown");
    let dir = Path::new(env!("CARGO_TARGET_TMPDIR")).join("receipt/twin");
    let calls = fs::read_to_string(dir.join("gh-invocations.log")).unwrap();
    assert!(
        !calls.contains("issues/424/") && !calls.contains("issues/425/"),
        "{calls}"
    );
}

#[test]
fn receipt_an_unknown_cost_record_never_becomes_zero() {
    let world = World::metered();
    let receipt = world.json("metered-json");
    let expected: Value = serde_json::from_str(&fixture("valid/metered-fleet.json")).unwrap();
    assert_eq!(receipt, expected);
    let costs: Vec<&Value> = receipt["tickets"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| &t["cost"])
        .collect();
    assert_eq!(costs[0]["credits"], json!(18.4));
    assert_eq!(costs[1]["credits"], json!(31.05));
    assert_eq!(
        *costs[2],
        json!({"state": "unmetered", "credits": null, "tokens": null, "reason": "the cost record says unknown"})
    );
    assert_eq!(costs[3]["reason"], "not merged yet");
    let agents = receipt["agents"].as_array().unwrap();
    assert_eq!(agents[0]["spend"]["credits"], json!(12.1));
    assert_eq!(agents[1]["spend"]["credits"], json!(6.3));
    assert!(agents.iter().all(|a| a["spend"]["tokens"].is_null()));
    let (_, text, _, _) = world.run("metered-text", &["412"]);
    assert!(text.contains("\n  metered    49.45 credits over 2 of 3 merged tickets; 1 unknown, never counted as zero\n"), "{text}");
    assert!(
        text.contains(
            "  #413  builder   Claude Code · Opus 5.5 Medium  40m   12.10 cr  merged #421\n"
        ),
        "{text}"
    );
    assert!(!text.contains("token"), "{text}");
    let mut odd = World::metered();
    odd.tickets[0]
        .comments
        .push(record("11:00:00", "cost: something else"));
    let receipt = odd.json("odd-cost");
    assert_eq!(
        receipt["tickets"][0]["cost"]["reason"],
        "the cost record could not be read"
    );
    assert_eq!(receipt["tickets"][0]["cost"]["credits"], Value::Null);
}

#[test]
fn receipt_a_third_builder_note_on_one_ticket_is_one_duplicate_start() {
    let mut world = World::local();
    let again = |from: &str, to: &str, state: &str| note(from, to, "builder", state, BUILDER);
    world.tickets[3].comments.extend([
        again("11:00:00", "11:05:00", "done"),
        again("11:10:00", "11:15:00", "working"),
    ]);
    let receipt = world.json("duplicate");
    assert_eq!(
        metric(&receipt, "duplicate_starts"),
        ("known".to_owned(), json!(1))
    );
    assert_eq!(receipt["agents"].as_array().unwrap().len(), 10);
    let (_, text, _, _) = world.run("duplicate-text", &["412"]);
    assert!(
        text.contains("\nlook at these\n  1 duplicate start       #416: 1 beyond the bound\n"),
        "{text}"
    );
    world.tickets[3].comments[4] = again("11:00:00", "11:05:00", "stopped (asked a question)");
    let receipt = world.json("replaced");
    assert_eq!(
        metric(&receipt, "duplicate_starts"),
        ("known".to_owned(), json!(0))
    );
    assert_eq!(receipt["agents"][7]["outcome"], "stopped");
    world.tickets[3].comments.push(said(
        "11:20:00",
        BOT,
        "<!-- openwiz:status v1 -->\nagent: builder\nstate: resting",
    ));
    let receipt = world.json("unreadable-note");
    let agents = receipt["agents"].as_array().unwrap();
    let odd: Vec<_> = agents.iter().filter(|a| a["role"] == "unknown").collect();
    assert_eq!(odd.len(), 1, "{agents:?}");
    assert_eq!(
        (&odd[0]["ticket"], &odd[0]["state"], &odd[0]["model"]),
        (&json!(416), &json!("unknown"), &Value::Null)
    );
}

#[test]
fn receipt_counts_agents_outside_the_approved_plan_and_agents_left_running() {
    let mut world = World::local();
    world.approved = vec![413, 414, 415];
    world.tickets[2]
        .comments
        .retain(|c| c["body"] != "launch-fleet: archived");
    world.tickets[0]
        .comments
        .retain(|c| c["body"] != "launch-fleet: archived");
    world.tickets[0].comments[2] = note("09:44:00", "09:56:10", "reviewer", "working", REVIEWER);
    let receipt = world.json("outside");
    assert_eq!(
        metric(&receipt, "unapproved_agents"),
        ("known".to_owned(), json!(2))
    );
    assert_eq!(
        metric(&receipt, "left_running"),
        ("known".to_owned(), json!(1))
    );
    let (_, text, _, _) = world.run("outside-text", &["412"]);
    assert!(
        text.contains("agents: 8 started, 2 not on a ticket of an approved plan\n"),
        "{text}"
    );
    assert!(
        text.contains("  1 left running          #413: merged, not archived, an agent not ended\n"),
        "{text}"
    );
}

#[test]
fn receipt_prints_nothing_when_the_spec_or_the_record_authors_cannot_be_read() {
    let mut world = World::local();
    world
        .broken
        .push(argv(&["issue", "view", "412", "--json", ISSUE_FIELDS]));
    let (code, out, err, _) = world.run("no-spec", &["412", "--json"]);
    assert_eq!((code, out.as_str()), (1, ""));
    assert!(
        err.starts_with("openwiz: receipt: #412's tickets couldn't be read"),
        "{err}"
    );
    let mut world = World::local();
    world
        .broken
        .push(argv(&["api", &api("git/ref/heads/main"), "--jq", REF]));
    let (code, out, err, _) = world.run("no-authors", &["412"]);
    assert_eq!((code, out.as_str()), (1, ""));
    assert!(
        err.starts_with("openwiz: receipt: the record authors couldn't be read"),
        "{err}"
    );
    let sandbox = Sandbox::new();
    for (args, code) in [
        (vec!["receipt"], 2),
        (vec!["receipt", "0"], 2),
        (vec!["receipt", "412", "--card"], 2),
        (vec!["receipt", "412"], 1),
    ] {
        let output = sandbox.run(&args);
        assert_eq!(output.status.code(), Some(code), "{args:?}");
        assert!(
            output.stdout.is_empty() && output.stderr.starts_with(b"openwiz: receipt"),
            "{args:?}"
        );
    }
    let output = sandbox.run(&["receipt", "412", "--json"]);
    let error: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(
        (output.status.code(), &error["schema"]),
        (Some(1), &json!("openwiz.cli-error.v1"))
    );
    assert!(!sandbox.0.join("state").exists() && !sandbox.0.join("home").exists());
}

#[test]
fn receipt_contract_fixtures_validate_and_each_invalid_one_is_refused_for_its_reason() {
    let contract = contract();
    assert_eq!(schema::lint(&contract), Vec::<String>::new());
    for name in ["valid/local-fleet.json", "valid/metered-fleet.json"] {
        let document: Value = serde_json::from_str(&fixture(name)).unwrap();
        assert_eq!(
            schema::validate(&contract, &document),
            Vec::<String>::new(),
            "{name}"
        );
    }
    let cases: Value = serde_json::from_str(&fixture("invalid/cases.json")).unwrap();
    let cases = cases.as_array().unwrap();
    assert!(cases.len() >= 6);
    for case in cases {
        let mut document: Value =
            serde_json::from_str(&fixture(case["from"].as_str().unwrap())).unwrap();
        *document.pointer_mut(case["set"].as_str().unwrap()).unwrap() = case["to"].clone();
        let errors = schema::validate(&contract, &document);
        let at = case["refused_at"].as_str().unwrap();
        assert!(
            errors.iter().any(|e| e.starts_with(at)),
            "{}: {errors:?}",
            case["case"]
        );
    }
}

#[test]
fn receipt_reads_grouped_credit_totals_and_role_figures_with_a_token_count() {
    let mut world = World::metered();
    world.tickets[0].comments.push(record(
        "11:00:00",
        "cost: Ticket #413 cost (PR #421): builder 1,000.00 credits, 120,000 tokens; reviewer 234.5 credits, unknown tokens; CI 4.2 runner minutes; total 1,234.50 credits, 120,000 tokens, 4.2 runner minutes",
    ));
    world.tickets[1].comments.push(record(
        "11:00:00",
        "cost: Ticket #414 cost (PR #422): builder 12.10 credits, 98000 tokens; reviewer 2 credits, 1,500 tokens; CI unknown; total 14.10 credits, unknown tokens, unknown runner minutes",
    ));
    let receipt = world.json("grouped-cost");
    let tickets = receipt["tickets"].as_array().unwrap();
    assert_eq!(tickets[0]["cost"]["credits"], json!(1234.5));
    assert_eq!(tickets[1]["cost"]["credits"], json!(14.1));
    let agents = receipt["agents"].as_array().unwrap();
    let credits: Vec<&Value> = agents[..4].iter().map(|a| &a["spend"]["credits"]).collect();
    assert_eq!(
        credits,
        [&json!(1000.0), &json!(234.5), &json!(12.1), &json!(2.0)]
    );
    assert!(agents.iter().all(|a| a["spend"]["tokens"].is_null()));
    assert!(tickets.iter().all(|t| t["cost"]["tokens"].is_null()));
}

#[test]
fn receipt_a_ticket_list_read_in_part_leaves_every_counted_proof_line_unknown() {
    let mut world = World::local();
    world.hidden = 1;
    let receipt = world.json("hidden-ticket");
    assert_eq!(receipt["coverage"]["state"], "partial");
    for name in [
        "duplicate_starts",
        "unapproved_agents",
        "caught_before_merge",
        "left_running",
        "refused_starts",
    ] {
        assert_eq!(
            metric(&receipt, name),
            ("unknown".to_owned(), Value::Null),
            "{name}"
        );
        assert_eq!(
            receipt["proof"][name]["reason"], "the spec's ticket list was read only in part",
            "{name}"
        );
    }
    let (code, text, _, _) = world.run("hidden-ticket-text", &["412"]);
    assert_eq!(code, 0);
    assert!(text.contains("\nnot all proven\n"), "{text}");
    assert!(!text.contains("0 duplicate starts"), "{text}");
}

#[test]
fn receipt_a_note_linked_to_another_pull_request_takes_neither_its_outcome_nor_its_cost() {
    let link = |n: u64| format!("https://github.com/synthetic-owner/example-repo/pull/{n}");
    let review = |pr: &str| {
        linked(
            note("09:44:00", "09:56:10", "reviewer", "done", REVIEWER),
            pr,
        )
    };
    let mut world = World::metered();
    world.tickets[0].comments[2] = review(&link(420));
    let receipt = world.json("linked-elsewhere");
    let reviewer = &receipt["agents"][1];
    assert_eq!(reviewer["role"], "reviewer");
    assert_eq!(reviewer["pull_request"], 420);
    assert_eq!(reviewer["purpose"], "review PR #420");
    assert_eq!(reviewer["outcome"], "unknown");
    assert_eq!(reviewer["spend"]["credits"], Value::Null);
    assert_eq!(
        reviewer["spend"]["reason"],
        "its status note names PR #420; the cost record covers PR #421"
    );
    assert_eq!(receipt["agents"][0]["spend"]["credits"], json!(12.1));
    assert_eq!(receipt["tickets"][0]["cost"]["credits"], json!(18.4));
    let mut other = World::metered();
    other.tickets[0].comments[2] = review("https://github.com/synthetic-owner/other-repo/pull/421");
    let reviewer = &other.json("linked-other-repo")["agents"][1];
    assert_eq!(reviewer["pull_request"], Value::Null);
    assert_eq!(reviewer["outcome"], "unknown");
    assert_eq!(reviewer["spend"]["credits"], Value::Null);
    let mut same = World::metered();
    same.tickets[0].comments[2] = review(&link(421));
    let reviewer = &same.json("linked-same")["agents"][1];
    assert_eq!(reviewer["pull_request"], 421);
    assert_eq!(reviewer["outcome"], "approved");
    assert_eq!(reviewer["spend"]["credits"], json!(6.3));
}

#[test]
fn receipt_a_role_cost_goes_to_one_agent_only_when_all_its_notes_were_read() {
    let mut world = World::metered();
    world.broken.push(comments_argv(421));
    let receipt = world.json("unread-pull-cost");
    assert_eq!(receipt["coverage"]["state"], "partial");
    assert_eq!(receipt["tickets"][0]["cost"]["credits"], json!(18.4));
    for agent in &receipt["agents"].as_array().unwrap()[..2] {
        assert_eq!(agent["ticket"], 413);
        assert_eq!(agent["spend"]["state"], "unmetered", "{agent}");
        assert_eq!(agent["spend"]["credits"], Value::Null, "{agent}");
        assert_eq!(
            agent["spend"]["reason"],
            "not every record of its ticket was read, so another agent may share this role's cost",
            "{agent}"
        );
    }
    assert_eq!(receipt["agents"][2]["spend"]["credits"], json!(20.0));
}

#[test]
fn receipt_a_status_note_of_an_unsupported_version_is_an_unknown_row_with_its_reason() {
    let mut world = World::metered();
    let body = note("11:00:00", "11:20:00", "builder", "working", BUILDER)["body"]
        .as_str()
        .unwrap()
        .to_owned();
    let marked = |version: &str| body.replacen(" v1 -->", &format!(" {version} -->"), 1);
    world.tickets[0].comments.extend([
        said("11:00:00", BOT, &marked("v2")),
        said("11:01:00", BOT, &marked("v10")),
        said("11:01:30", BOT, &marked("v1234567")),
        said("11:02:00", "syn-stranger", &marked("v3")),
        said("11:03:00", BOT, &marked("v")),
        said("11:04:00", BOT, &marked("v2x")),
        said("11:05:00", BOT, &marked("v1 extra")),
    ]);
    let receipt = world.json("unsupported-version");
    let agents = receipt["agents"].as_array().unwrap();
    let odd: Vec<_> = agents.iter().filter(|a| a["role"] == "unknown").collect();
    assert_eq!((agents.len(), odd.len()), (11, 3), "{agents:?}");
    let why =
        |v: &str| format!("its status note is version {v}, which this reader does not support");
    let reasons = [
        why("2"),
        why("10"),
        "its status note is of a version this reader does not support".to_owned(),
    ];
    for (row, reason) in odd.iter().zip(reasons) {
        assert_eq!(
            (&row["ticket"], &row["state"], &row["outcome"]),
            (&json!(413), &json!("unknown"), &json!("unknown")),
            "{row}"
        );
        assert_eq!(
            (&row["harness"], &row["model"]),
            (&Value::Null, &Value::Null)
        );
        assert_eq!(row["skills"], json!([]));
        assert_eq!(row["last_step_at"], Value::Null);
        assert_eq!(row["spend"]["credits"], Value::Null);
        assert_eq!(row["spend"]["reason"], reason);
    }
    assert_eq!(receipt["agents"][0]["spend"]["credits"], json!(12.1));
    assert_eq!(
        metric(&receipt, "duplicate_starts"),
        ("known".to_owned(), json!(0))
    );
    let (_, text, _, _) = world.run("unsupported-version-text", &["412"]);
    assert!(text.contains("\nagents: 11 started"), "{text}");

    world.tickets[0].comments.push(said(
        "11:06:00",
        BOT,
        "<!-- openwiz:status v1 -->\nagent: builder\nstate: resting",
    ));
    let receipt = world.json("malformed-v1");
    let odd: Vec<_> = receipt["agents"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|a| a["role"] == "unknown")
        .cloned()
        .collect();
    assert_eq!(odd.len(), 4);
    assert_eq!(
        (
            &odd[3]["state"],
            &odd[3]["model"],
            &odd[3]["spend"]["reason"]
        ),
        (
            &json!("unknown"),
            &Value::Null,
            &json!("the cost record has no figure for this agent")
        )
    );
}

#[test]
fn receipt_a_cost_record_for_another_pull_request_gives_no_agent_its_credits() {
    let cost = |pull: &str, builder: &str| {
        format!(
            "cost: Ticket #413 cost (PR {pull}): builder {builder} credits, unknown tokens; reviewer 6.30 credits, unknown tokens; CI unknown; total 18.40 credits, unknown tokens, unknown runner minutes"
        )
    };
    let spends = |world: &World, test: &str| {
        let receipt = world.json(test);
        let agents = receipt["agents"].as_array().unwrap()[..2].to_vec();
        assert_eq!(
            receipt["tickets"][0]["cost"]["credits"],
            json!(18.4),
            "{test}"
        );
        assert_eq!(
            receipt["agents"][2]["spend"]["credits"],
            json!(20.0),
            "{test}"
        );
        agents
            .iter()
            .map(|a| (a["spend"]["credits"].clone(), a["spend"]["reason"].clone()))
            .collect::<Vec<_>>()
    };
    let unpaid = |covers: &str| {
        let why = json!(format!(
            "the cost record covers PR {covers}, not this agent's PR #421"
        ));
        vec![(Value::Null, why.clone()), (Value::Null, why)]
    };
    for (test, pull, covers) in [
        (
            "cost-other-repo",
            "synthetic-owner/other-repo#421",
            "synthetic-owner/other-repo#421",
        ),
        ("cost-other-pull", "#499", "#499"),
        ("cost-pull-zero", "#0", "#0"),
        (
            "cost-other-pull-named",
            "synthetic-owner/example-repo#499",
            "#499",
        ),
    ] {
        let mut world = World::metered();
        world.tickets[0].comments[3] = record("09:58:00", &cost(pull, "12.10"));
        assert_eq!(spends(&world, test), unpaid(covers), "{test}");
    }
    let paid = vec![(json!(12.1), Value::Null), (json!(6.3), Value::Null)];
    for (test, pull) in [
        ("cost-own-pull", "#421"),
        ("cost-own-pull-padded", "#0421"),
        ("cost-own-pull-named", "Synthetic-Owner/Example-Repo#421"),
    ] {
        let mut world = World::metered();
        world.tickets[0].comments[3] = record("09:58:00", &cost(pull, "12.10"));
        assert_eq!(spends(&world, test), paid, "{test}");
    }
    let mut newest = World::metered();
    newest.tickets[0].comments[3] = record("09:58:00", &cost("#421", "12.10"));
    newest.tickets[0].comments.push(record(
        "10:30:00",
        &cost("synthetic-owner/other-repo#421", "12.10"),
    ));
    assert_eq!(
        spends(&newest, "cost-newest-elsewhere"),
        unpaid("synthetic-owner/other-repo#421")
    );
}
