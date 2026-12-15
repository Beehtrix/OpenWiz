#[allow(
    dead_code,
    reason = "shared with other test targets; this one uses only part of it"
)]
#[path = "../../../tests/support/schema.rs"]
mod schema;

use std::ffi::OsString;
use std::fs;
use std::io::{BufReader, Read, Write};
use std::net::{IpAddr, Ipv4Addr, TcpStream};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Barrier, Mutex};
use std::thread;
use std::time::Instant;

use openwiz_adapter_github::fleets::GitHubFleets;
use openwiz_adapter_github::process::Executor;
use openwiz_cli::ghost::context::ContextStore;
use openwiz_cli::ghost::engine::GhostEngine;
use openwiz_cli::ghost::http::{bind_loopback, serve_with_shutdown};
use openwiz_cli::ghost::pairing::PairingStore;
use openwiz_cli::ghost::protocol::{ContextPack, Outcome, Surface};
use openwiz_cli::ghost::stdio::run_stdio;
use openwiz_cli::ghost::{Sources, run_with_sources};
use serde_json::{Value, json};

fn read_json(rel: &str) -> Value {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(Path::parent)
        .expect("workspace root");
    let path: PathBuf = root.join(rel);
    serde_json::from_str(&fs::read_to_string(&path).expect("read fixture")).expect("valid JSON")
}

fn assert_valid(root: &Value, def_name: &str, value: &Value) {
    let mut wrapped = root.clone();
    wrapped.as_object_mut().unwrap().insert(
        "$ref".to_owned(),
        Value::String(format!("#/$defs/{def_name}")),
    );
    let errs = schema::validate(&wrapped, value);
    assert!(
        errs.is_empty(),
        "{def_name} invalid:\n{}\nvalue: {value}",
        errs.join("\n")
    );
}

fn send_raw_http(port: u16, raw: &str) -> (u16, String, String) {
    let mut stream = TcpStream::connect((Ipv4Addr::LOCALHOST, port)).expect("connect loopback");
    stream.write_all(raw.as_bytes()).expect("write request");
    stream.flush().expect("flush request");
    let mut resp = String::new();
    stream.read_to_string(&mut resp).expect("read response");
    let (head, body) = resp.split_once("\r\n\r\n").expect("HTTP head/body split");
    let status: u16 = head
        .lines()
        .next()
        .and_then(|l| l.split_whitespace().nth(1))
        .and_then(|s| s.parse().ok())
        .expect("HTTP status code");
    (status, head.to_owned(), body.to_owned())
}

fn post_json(
    port: u16,
    path: &str,
    host: &str,
    origin: Option<&str>,
    token: Option<&str>,
    body: &str,
) -> (u16, String, Value) {
    let mut req =
        format!("POST {path} HTTP/1.1\r\nHost: {host}\r\nContent-Type: application/json\r\n");
    if let Some(o) = origin {
        req.push_str(&format!("Origin: {o}\r\n"));
    }
    if let Some(t) = token {
        req.push_str(&format!("Authorization: Bearer {t}\r\n"));
    }
    req.push_str(&format!("Content-Length: {}\r\n\r\n{body}", body.len()));
    let (status, head, raw_body) = send_raw_http(port, &req);
    let parsed: Value = serde_json::from_str(&raw_body)
        .unwrap_or_else(|e| panic!("non-JSON body ({status}): {e}: {raw_body}"));
    (status, head, parsed)
}

struct TestServer {
    port: u16,
    engine: Arc<Mutex<GhostEngine>>,
    shutdown: Arc<AtomicBool>,
    handle: Option<thread::JoinHandle<()>>,
}

impl TestServer {
    fn start(engine: GhostEngine) -> Self {
        let listener = bind_loopback(0).expect("bind 127.0.0.1:0");
        let addr = listener.local_addr().expect("local_addr");
        assert_eq!(addr.ip(), IpAddr::V4(Ipv4Addr::LOCALHOST));
        let engine = Arc::new(Mutex::new(engine));
        let shutdown = Arc::new(AtomicBool::new(false));
        let (e2, s2) = (Arc::clone(&engine), Arc::clone(&shutdown));
        let handle = thread::spawn(move || {
            let _ = serve_with_shutdown(listener, e2, s2);
        });
        Self {
            port: addr.port(),
            engine,
            shutdown,
            handle: Some(handle),
        }
    }

    fn issue_and_pair(&self, origin: Option<&str>) -> String {
        let code = self
            .engine
            .lock()
            .unwrap()
            .pairing_mut()
            .issue_code()
            .unwrap();
        let body = json!({"code": code, "surface": "openwiz-app"}).to_string();
        let (st, _, resp) = post_json(
            self.port,
            "/ghost/v1/pair",
            &format!("127.0.0.1:{}", self.port),
            origin,
            None,
            &body,
        );
        assert_eq!(st, 200, "pair failed: {resp}");
        resp["token"].as_str().expect("token").to_owned()
    }
}

impl Drop for TestServer {
    fn drop(&mut self) {
        self.shutdown.store(true, Ordering::Relaxed);
        if let Some(h) = self.handle.take() {
            let _ = h.join();
        }
    }
}

#[test]
fn golden_recall_cases_pass_over_http_and_stdio() {
    let s = read_json("contracts/ghost.v1.schema.json");
    let pack: ContextPack =
        serde_json::from_value(read_json("contracts/fixtures/ghost/context-pack.json")).unwrap();
    let recall_set = read_json("contracts/fixtures/ghost/recall-cases.json");
    let srv = TestServer::start(GhostEngine::with_context_pack(
        pack.clone(),
        PairingStore::in_memory(),
    ));
    let token = srv.issue_and_pair(Some("https://openwiz.dev"));
    let host = format!("127.0.0.1:{}", srv.port);
    let mut stdio_engine = GhostEngine::with_context_pack(pack, PairingStore::in_memory());
    let mut seq = 1u64;

    for case in recall_set["cases"].as_array().unwrap() {
        let case_name = case["name"].as_str().unwrap();
        for step in case["steps"].as_array().unwrap() {
            if step["expected_request"] != true {
                continue;
            }
            let prefix = step["expected_text"].as_str().unwrap();
            let expected_ghost = step["expected_ghost"].as_str();
            let req_body = json!({"session_id": "thr_syn_demo_01", "surface": "openwiz-app", "prefix": prefix, "seq": seq});

            let (status, head, http_resp) = post_json(
                srv.port,
                "/ghost/v1/complete",
                &host,
                Some("https://openwiz.dev"),
                Some(&token),
                &req_body.to_string(),
            );
            assert_eq!(status, 200, "case {case_name} HTTP status");
            assert!(head.contains("Access-Control-Allow-Origin: https://openwiz.dev"));
            assert_valid(&s, "complete_response", &http_resp);

            let line = format!(
                "{}\n",
                json!({"id": format!("req-{seq}"), "route": "complete", "body": req_body})
            );
            let mut out = Vec::new();
            run_stdio(
                &mut stdio_engine,
                &mut BufReader::new(line.as_bytes()),
                &mut out,
            )
            .unwrap();
            let stdio_resp: Value = serde_json::from_slice(&out).unwrap();
            assert_valid(&s, "stdio_response", &stdio_resp);
            assert_eq!(stdio_resp["status"], 200);
            assert_valid(&s, "complete_response", &stdio_resp["body"]);

            for (transport, resp) in [("http", &http_resp), ("stdio", &stdio_resp["body"])] {
                match expected_ghost {
                    Some(exp) => {
                        let sug = resp["suggestion"].as_object().unwrap_or_else(|| {
                            panic!("{case_name} ({transport}): expected {exp:?}, got null")
                        });
                        assert_eq!(sug["text"].as_str(), Some(exp), "{case_name} ({transport})");
                        assert_eq!(
                            sug["full_text"].as_str(),
                            Some(format!("{prefix}{exp}").as_str())
                        );
                        assert_eq!(sug["tier"].as_str(), Some("recall"));
                    }
                    None => assert!(
                        resp["suggestion"].is_null(),
                        "{case_name} ({transport}): {resp}"
                    ),
                }
            }
            seq += 1;
        }
    }

    let event = read_json("contracts/fixtures/ghost/messages.json")["feedback_request"].clone();
    let (status, _, fb_resp) = post_json(
        srv.port,
        "/ghost/v1/feedback",
        &host,
        Some("https://openwiz.dev"),
        Some(&token),
        &event.to_string(),
    );
    assert_eq!(status, 200);
    assert_valid(&s, "feedback_response", &fb_resp);
    assert_eq!(fb_resp["recorded"], true);
    assert_eq!(fb_resp["logged"], false);
    let eng = srv.engine.lock().unwrap();
    assert_eq!(eng.counters().total, 1);
    assert_eq!(eng.counters().outcome_count(Outcome::AcceptedAll), 1);
}

#[test]
fn http_enforces_host_origin_cors_token_and_loopback_only() {
    let s = read_json("contracts/ghost.v1.schema.json");
    let args: Vec<OsString> = ["serve", "--host", "0.0.0.0"]
        .iter()
        .map(OsString::from)
        .collect();
    assert_eq!(
        openwiz_cli::ghost::run(&args, &mut Vec::new(), &mut Vec::new()),
        2
    );

    let srv = TestServer::start(GhostEngine::with_context_pack(
        ContextPack::empty("ctx-0001"),
        PairingStore::in_memory(),
    ));
    let host = format!("127.0.0.1:{}", srv.port);

    let (st, _, body) = post_json(
        srv.port,
        "/ghost/v1/health",
        "evil.example:17417",
        None,
        None,
        "{}",
    );
    assert_eq!(
        (st, body["refusal"]["code"].as_str()),
        (403, Some("host_not_allowed"))
    );
    assert_valid(&s, "refusal", &body);

    for bad_origin in [
        "https://evil.example",
        "https://a.b.wizsite.pages.dev",
        "https://openwiz.dev.evil.example",
    ] {
        let (st, head, body) = post_json(
            srv.port,
            "/ghost/v1/health",
            &host,
            Some(bad_origin),
            None,
            "{}",
        );
        assert_eq!(
            (st, body["refusal"]["code"].as_str()),
            (403, Some("origin_not_allowed"))
        );
        assert!(!head.contains("Access-Control-Allow-Origin"));
    }

    for ok_origin in [
        "https://openwiz.dev",
        "https://preview-1.wizsite.pages.dev",
        "http://localhost:3000",
        "http://127.0.0.1:8080",
    ] {
        let raw = format!(
            "OPTIONS /ghost/v1/complete HTTP/1.1\r\nHost: {host}\r\nOrigin: {ok_origin}\r\n\r\n"
        );
        let (st, head, _) = send_raw_http(srv.port, &raw);
        assert_eq!(st, 204, "preflight {ok_origin}");
        assert!(head.contains(&format!("Access-Control-Allow-Origin: {ok_origin}")));
        assert!(head.contains("Access-Control-Allow-Private-Network: true"));
        assert!(head.contains("Vary: Origin"));
    }
    let (st, _, _) = send_raw_http(
        srv.port,
        &format!("OPTIONS /ghost/v1/complete HTTP/1.1\r\nHost: {host}\r\n\r\n"),
    );
    assert_eq!(st, 403);

    let (st, _, b1) = post_json(srv.port, "/ghost/v1/health", &host, None, None, "{}");
    assert_eq!(
        (st, b1["refusal"]["code"].as_str()),
        (401, Some("missing_token"))
    );
    let (st, _, b2) = post_json(
        srv.port,
        "/ghost/v1/health",
        &host,
        None,
        Some("tok_wrong"),
        "{}",
    );
    assert_eq!(
        (st, b2["refusal"]["code"].as_str()),
        (401, Some("invalid_token"))
    );

    let code = srv
        .engine
        .lock()
        .unwrap()
        .pairing_mut()
        .issue_code()
        .unwrap();
    let pair_body = json!({"code": code, "surface": "cli"}).to_string();
    let (st, _, resp) = post_json(srv.port, "/ghost/v1/pair", &host, None, None, &pair_body);
    assert_eq!(st, 200);
    assert_valid(&s, "pair_response", &resp);
    let token = resp["token"].as_str().unwrap().to_owned();
    let (st, _, replay) = post_json(srv.port, "/ghost/v1/pair", &host, None, None, &pair_body);
    assert_eq!(
        (st, replay["refusal"]["code"].as_str()),
        (401, Some("invalid_pairing_code"))
    );

    let (st, _, health) = post_json(
        srv.port,
        "/ghost/v1/health",
        &host,
        None,
        Some(&token),
        "{}",
    );
    assert_eq!(st, 200);
    assert_valid(&s, "health_response", &health);

    let (st, _, _) = send_raw_http(
        srv.port,
        &format!(
            "GET /ghost/v1/health HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {token}\r\n\r\n"
        ),
    );
    assert_eq!(st, 405);
    let (st, _, unk) = post_json(
        srv.port,
        "/ghost/v1/unknown",
        &host,
        None,
        Some(&token),
        "{}",
    );
    assert_eq!(
        (st, unk["refusal"]["code"].as_str()),
        (404, Some("unknown_route"))
    );
    let (st, _, bad_bench) = post_json(
        srv.port,
        "/ghost/v1/bench",
        &host,
        None,
        Some(&token),
        &json!({"source": "fixtures", "surface": "cli", "replay_path": "/tmp/x"}).to_string(),
    );
    assert_eq!(
        (st, bad_bench["refusal"]["code"].as_str()),
        (400, Some("invalid_request"))
    );

    let mut stdio_eng =
        GhostEngine::with_context_pack(ContextPack::empty("ctx-0001"), PairingStore::in_memory());
    let input = "{\"id\":\"r1\",\"route\":\"pair\",\"body\":{\"code\":\"X\",\"surface\":\"cli\"}}\nnot-json\n";
    let mut out = Vec::new();
    run_stdio(
        &mut stdio_eng,
        &mut BufReader::new(input.as_bytes()),
        &mut out,
    )
    .unwrap();
    let lines: Vec<Value> = String::from_utf8(out)
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert_eq!(
        (
            lines[0]["status"].as_u64(),
            lines[0]["body"]["refusal"]["code"].as_str()
        ),
        (Some(404), Some("unknown_route"))
    );
    assert!(lines[1]["id"].is_null());
    assert_eq!(lines[1]["status"], 400);
}

#[test]
fn context_pack_from_gh_matches_contract_and_rebuilds_only_on_events() {
    let s = read_json("contracts/ghost.v1.schema.json");
    let gh_calls = Arc::new(AtomicUsize::new(0));
    let gh_calls_clone = Arc::clone(&gh_calls);

    let executor = Executor::supplied(Arc::new(move |inv, _deadline| {
        gh_calls_clone.fetch_add(1, Ordering::SeqCst);
        assert_eq!(inv.argv().first().map(String::as_str), Some("issue"));
        Ok(json!([
            {
                "number": 100, "id": "I_spec_100", "title": "0.2.0 spec: ghost billing", "state": "OPEN",
                "milestone": null, "labels": [], "body": "| J7 | Use fast recall? | all recs |",
                "subIssues": {"nodes": [{"number": 101, "id": "I_t_101", "state": "OPEN", "title": "magic-link sign-in", "url": "https://example.invalid/synthetic/issues/101"}], "totalCount": 1},
                "blockedBy": {"nodes": [], "totalCount": 0}
            },
            {
                "number": 101, "id": "I_t_101", "title": "magic-link sign-in", "state": "OPEN",
                "milestone": null, "labels": [], "body": "Implement ticket 101.",
                "subIssues": {"nodes": [], "totalCount": 0}, "blockedBy": {"nodes": [], "totalCount": 0}
            }
        ])
        .to_string()
        .into_bytes())
    }));

    let store = ContextStore::from_sources(
        Some(GitHubFleets::with_executor(executor)),
        None,
        None,
        vec!["looks good, merge it".to_owned()],
    );
    assert_eq!(gh_calls.load(Ordering::SeqCst), 1);

    let mut engine = GhostEngine::new(store, PairingStore::in_memory());
    let (st, ctx1) = engine.dispatch("context", json!({}), false);
    assert_eq!(st, 200);
    assert_valid(&s, "context_response", &ctx1);
    assert_valid(&s, "context_pack", &ctx1["pack"]);
    let rev1 = ctx1["revision"].as_str().unwrap().to_owned();

    let (st, ctx2) = engine.dispatch("context", json!({"if_revision": rev1}), false);
    assert_eq!(
        (st, ctx2["unchanged"].as_bool(), ctx2["pack"].is_null()),
        (200, Some(true), true)
    );

    let (st, comp) = engine.dispatch(
        "complete",
        json!({"session_id": "s1", "surface": "cli", "prefix": "J7", "seq": 1}),
        false,
    );
    assert_eq!(
        (st, comp["suggestion"]["text"].as_str()),
        (200, Some(" all recs"))
    );
    assert_eq!(
        gh_calls.load(Ordering::SeqCst),
        1,
        "gh must not be called per keystroke"
    );

    let rev2 = engine.context_mut().refresh_records().to_owned();
    assert_ne!(rev1, rev2);
    assert_eq!(gh_calls.load(Ordering::SeqCst), 2);
}

#[test]
fn recall_answers_under_5ms_per_call_on_fixtures() {
    let pack: ContextPack =
        serde_json::from_value(read_json("contracts/fixtures/ghost/context-pack.json")).unwrap();
    let mut engine = GhostEngine::with_context_pack(pack, PairingStore::in_memory());
    for (i, prefix) in [
        "J1",
        "approve #4",
        "ship magic",
        "all r",
        "the seat bil",
        "zzq",
    ]
    .iter()
    .enumerate()
    {
        let start = Instant::now();
        let (st, resp) = engine.dispatch(
            "complete",
            json!({"session_id": "perf", "surface": "cli", "prefix": prefix, "seq": i as u64 + 1}),
            false,
        );
        let elapsed_ms = start.elapsed().as_secs_f64() * 1000.0;
        assert_eq!(st, 200);
        assert!(
            elapsed_ms < 5.0,
            "recall for {prefix:?} took {elapsed_ms:.3} ms"
        );
        if let Some(lat) = resp["suggestion"]["latency_ms"].as_f64() {
            assert!(lat < 5.0, "reported latency_ms {lat:.3} >= 5 ms");
        }
    }
}

struct Scratch(PathBuf);

impl Scratch {
    fn new(tag: &str) -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let dir = std::env::temp_dir().join(format!(
            "openwiz-ghost-engine-{tag}-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::SeqCst)
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).expect("make scratch dir");
        Self(dir)
    }

    fn path(&self) -> &Path {
        &self.0
    }

    fn private_dir(&self, rel: &str) -> PathBuf {
        let dir = self.0.join(rel);
        fs::create_dir_all(&dir).expect("make private dir");
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).expect("chmod 0700");
        dir
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn synthetic_issue(number: u64, title: &str) -> Value {
    json!({
        "number": number, "id": format!("I_t_{number}"), "title": title, "state": "OPEN",
        "milestone": null, "labels": [], "body": "Synthetic ticket.",
        "subIssues": {"nodes": [], "totalCount": 0}, "blockedBy": {"nodes": [], "totalCount": 0}
    })
}

enum Step {
    Send(String),
    Do(Box<dyn FnMut()>),
}

struct Script {
    steps: std::collections::VecDeque<Step>,
    pending: Vec<u8>,
}

impl Read for Script {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        while self.pending.is_empty() {
            match self.steps.pop_front() {
                None => return Ok(0),
                Some(Step::Do(mut action)) => action(),
                Some(Step::Send(line)) => self.pending = format!("{line}\n").into_bytes(),
            }
        }
        let n = buf.len().min(self.pending.len());
        buf[..n].copy_from_slice(&self.pending[..n]);
        self.pending.drain(..n);
        Ok(n)
    }
}

struct CliHome {
    sources: Sources,
    steps: Vec<Step>,
}

impl CliHome {
    fn new(home: &Scratch, glossary: Option<&str>, issues: &[Value]) -> Self {
        let checkout = home.private_dir("checkout");
        let state = home.private_dir("state");
        fs::write(
            home.path().join("issues.json"),
            Value::from(issues.to_vec()).to_string(),
        )
        .expect("write issues");
        let gh = home.path().join("gh");
        fs::write(
            &gh,
            format!(
                "#!/bin/sh\necho \"$*\" >> '{root}/gh-calls.log'\nexec cat '{root}/issues.json'\n",
                root = home.path().display()
            ),
        )
        .expect("write fake gh");
        fs::set_permissions(&gh, fs::Permissions::from_mode(0o700)).expect("chmod gh");
        if let Some(text) = glossary {
            fs::write(checkout.join("GLOSSARY.md"), text).expect("write glossary");
        }
        Self {
            sources: Sources {
                state_dir: Some(state),
                checkout,
                gh,
            },
            steps: Vec::new(),
        }
    }

    fn call(&mut self, route: &str, body: Value) {
        let id = format!("r{}", self.steps.len() + 1);
        self.steps.push(Step::Send(
            json!({"id": id, "route": route, "body": body}).to_string(),
        ));
    }

    fn then(&mut self, action: impl FnMut() + 'static) {
        self.steps.push(Step::Do(Box::new(action)));
    }

    fn run(self) -> Vec<Value> {
        let mut input = BufReader::new(Script {
            steps: self.steps.into_iter().collect(),
            pending: Vec::new(),
        });
        let (mut out, mut err) = (Vec::new(), Vec::new());
        let args: Vec<OsString> = vec!["--stdio".into()];
        let code = run_with_sources(&args, &self.sources, &mut input, &mut out, &mut err);
        assert_eq!(code, 0, "stderr={}", String::from_utf8_lossy(&err));
        String::from_utf8(out)
            .expect("UTF-8 output")
            .lines()
            .map(|line| {
                let reply: Value = serde_json::from_str(line).expect("stdio reply is JSON");
                assert_eq!(reply["status"], json!(200), "reply {reply}");
                reply["body"].clone()
            })
            .collect()
    }
}

fn gh_calls(root: &Path) -> usize {
    fs::read_to_string(root.join("gh-calls.log"))
        .map(|t| t.lines().count())
        .unwrap_or(0)
}

fn ticket_numbers(ctx: &Value) -> Vec<u64> {
    ctx["pack"]["open_work"]["tickets"]
        .as_array()
        .expect("tickets array")
        .iter()
        .map(|t| t["number"].as_u64().expect("ticket number"))
        .collect()
}

fn turn(role: &str, text: &str) -> Value {
    json!({"role": role, "text": text, "asks_user": false})
}

#[test]
fn cli_stdio_rereads_records_on_a_conversation_event_not_per_complete() {
    let home = Scratch::new("records");
    let mut cli = CliHome::new(&home, None, &[synthetic_issue(101, "magic-link sign-in")]);
    cli.call("context", json!({}));
    let calls = Arc::new(Mutex::new(Vec::new()));
    let (root, seen) = (home.path().to_path_buf(), Arc::clone(&calls));
    cli.then(move || {
        seen.lock().unwrap().push(gh_calls(&root));
        fs::write(
            root.join("issues.json"),
            Value::from(vec![synthetic_issue(102, "seat billing export")]).to_string(),
        )
        .unwrap();
    });
    for seq in 1..=3 {
        cli.call(
            "complete",
            json!({"session_id": "s1", "surface": "cli", "prefix": "ship ma", "seq": seq}),
        );
    }
    let (root, seen) = (home.path().to_path_buf(), Arc::clone(&calls));
    cli.then(move || seen.lock().unwrap().push(gh_calls(&root)));
    cli.call(
        "turns",
        json!({"session_id": "s1", "agent": "builder", "turns": [turn("agent", "Ticket 101 merged.")]}),
    );
    cli.call("context", json!({}));
    cli.call(
        "complete",
        json!({"session_id": "s1", "surface": "cli", "prefix": "ship seat", "seq": 4}),
    );
    let replies = cli.run();

    assert_eq!(ticket_numbers(&replies[0]), vec![101]);
    let calls = calls.lock().unwrap().clone();
    assert_eq!(calls[0], calls[1], "complete must not read GitHub");
    assert_eq!(
        ticket_numbers(&replies[5]),
        vec![102],
        "records were not re-read"
    );
    assert_eq!(
        replies[6]["suggestion"]["full_text"].as_str(),
        Some("ship seat billing export")
    );
}

#[test]
fn cli_stdio_learns_sent_user_turns_once_and_keeps_them_past_the_window() {
    let home = Scratch::new("sent");
    let mut cli = CliHome::new(&home, None, &[]);
    let phrase = "rebase the quokka branch onto main";
    let first = json!({"session_id": "s1", "agent": "builder", "turns": [
        turn("agent", "Anything else?"),
        turn("user", phrase),
    ]});
    cli.call("turns", first.clone());
    cli.call("turns", first);
    for n in 1..=3 {
        cli.call(
            "turns",
            json!({"session_id": "s1", "agent": "builder", "turns": [
                turn("agent", &format!("Step {n} done.")),
                turn("user", &format!("next step {n}")),
                turn("agent", &format!("Working on {n}.")),
            ]}),
        );
    }
    cli.call("context", json!({}));
    cli.call(
        "complete",
        json!({"session_id": "s1", "surface": "cli", "prefix": "rebase the quo", "seq": 1}),
    );
    let replies = cli.run();

    let ctx = &replies[5];
    let turns = ctx["pack"]["conversation"]["turns"].as_array().unwrap();
    assert!(
        turns.iter().all(|t| t["text"] != json!(phrase)),
        "phrase is still in the window: {turns:?}"
    );
    let phrases = ctx["pack"]["skill"]["phrases"].as_array().unwrap();
    assert_eq!(
        phrases.iter().filter(|p| **p == json!(phrase)).count(),
        1,
        "repeat snapshots must count the sent message once: {phrases:?}"
    );
    assert_eq!(replies[6]["suggestion"]["full_text"].as_str(), Some(phrase));
}

#[test]
fn cli_stdio_reads_bold_glossary_terms_not_section_headings() {
    let home = Scratch::new("glossary");
    let glossary = "# Project\n\nWords mean only what they say here.\n\n## Work\n\n\
                    **Fleet**: the agents building one approved plan graph. _Avoid_: swarm.\n\n\
                    **Owned paths**: the files a ticket may change.\n\n## People\n\n\
                    **Builder**: the agent that takes a ticket to a merge.\n";
    let mut cli = CliHome::new(&home, Some(glossary), &[]);
    cli.call("context", json!({}));
    let replies = cli.run();
    assert_eq!(
        replies[0]["pack"]["glossary"],
        json!([
            {"term": "Fleet", "meaning": "the agents building one approved plan graph. _Avoid_: swarm."},
            {"term": "Owned paths", "meaning": "the files a ticket may change."},
            {"term": "Builder", "meaning": "the agent that takes a ticket to a merge."}
        ])
    );
}

fn raw_status_and_code(port: u16, raw: &[u8]) -> (u16, Value) {
    let mut stream = TcpStream::connect((Ipv4Addr::LOCALHOST, port)).expect("connect loopback");
    stream.write_all(raw).expect("write request");
    stream.flush().expect("flush request");
    let mut resp = String::new();
    stream.read_to_string(&mut resp).expect("read response");
    let (head, body) = resp.split_once("\r\n\r\n").expect("HTTP head/body split");
    let status = head
        .lines()
        .next()
        .and_then(|l| l.split_whitespace().nth(1))
        .and_then(|s| s.parse().ok())
        .expect("HTTP status code");
    (
        status,
        serde_json::from_str(body).unwrap_or_else(|e| panic!("non-JSON body: {e}: {body}")),
    )
}

#[test]
fn http_reads_chunked_json_and_refuses_bad_media_type_or_framing() {
    let srv = TestServer::start(GhostEngine::with_context_pack(
        ContextPack::empty("ctx-0001"),
        PairingStore::in_memory(),
    ));
    let token = srv.issue_and_pair(None);
    let head = |extra: &str| {
        format!(
            "POST /ghost/v1/health HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nAuthorization: Bearer {token}\r\n{extra}\r\n",
            srv.port
        )
    };
    let chunked = format!(
        "{}1\r\n{{\r\n1\r\n}}\r\n0\r\n\r\n",
        head("Content-Type: application/json\r\nTransfer-Encoding: chunked\r\n")
    );
    let (st, body) = raw_status_and_code(srv.port, chunked.as_bytes());
    assert_eq!((st, body["status"].as_str()), (200, Some("ok")), "{body}");

    let with_params = format!(
        "{}{{}}",
        head("Content-Type: application/json; charset=utf-8\r\nContent-Length: 2\r\n")
    );
    let (st, body) = raw_status_and_code(srv.port, with_params.as_bytes());
    assert_eq!(st, 200, "{body}");

    let refused = |raw: Vec<u8>, want: (u16, &str)| {
        let (st, body) = raw_status_and_code(srv.port, &raw);
        assert_eq!(
            (st, body["refusal"]["code"].as_str()),
            (want.0, Some(want.1)),
            "{body}"
        );
    };
    refused(
        format!(
            "{}{{}}",
            head("Content-Type: text/plain\r\nContent-Length: 2\r\n")
        )
        .into_bytes(),
        (400, "invalid_request"),
    );
    refused(
        format!("{}{{}}", head("Content-Length: 2\r\n")).into_bytes(),
        (400, "invalid_request"),
    );
    refused(
        format!(
            "{}1\r\n{{\r\n1\r\n}}\r\n0\r\n\r\n",
            head("Content-Type: application/json\r\nTransfer-Encoding: chunked\r\nContent-Length: 2\r\n")
        )
        .into_bytes(),
        (400, "invalid_request"),
    );
    refused(
        format!(
            "{}{{}}",
            head("Content-Type: application/json\r\nTransfer-Encoding: gzip\r\n")
        )
        .into_bytes(),
        (400, "invalid_request"),
    );
    refused(
        format!(
            "{}zz\r\n{{}}\r\n0\r\n\r\n",
            head("Content-Type: application/json\r\nTransfer-Encoding: chunked\r\n")
        )
        .into_bytes(),
        (400, "invalid_request"),
    );
    let mut big =
        head("Content-Type: application/json\r\nTransfer-Encoding: chunked\r\n").into_bytes();
    let piece = vec![b' '; 64 * 1024];
    for _ in 0..17 {
        big.extend_from_slice(format!("{:x}\r\n", piece.len()).as_bytes());
        big.extend_from_slice(&piece);
        big.extend_from_slice(b"\r\n");
    }
    big.extend_from_slice(b"0\r\n\r\n");
    refused(big, (413, "payload_too_large"));
}

#[test]
fn pairing_store_transactions_hold_across_separate_store_handles() {
    let home = Scratch::new("pair-lock");
    let state = home.private_dir("state");
    let codes = Arc::new(Mutex::new(Vec::new()));
    let workers: Vec<_> = (0..8)
        .map(|_| {
            let (state, codes) = (state.clone(), Arc::clone(&codes));
            thread::spawn(move || {
                for _ in 0..15 {
                    let mut store = PairingStore::open(&state).expect("open store");
                    let code = store.issue_code().expect("issue code");
                    codes.lock().unwrap().push(code);
                }
            })
        })
        .collect();
    for w in workers {
        w.join().unwrap();
    }
    let codes = codes.lock().unwrap().clone();
    assert_eq!(codes.len(), 120);

    let tokens = Arc::new(Mutex::new(Vec::new()));
    let workers: Vec<_> = codes
        .chunks(15)
        .map(|chunk| {
            let (state, tokens, chunk) = (state.clone(), Arc::clone(&tokens), chunk.to_vec());
            thread::spawn(move || {
                for code in chunk {
                    let mut store = PairingStore::open(&state).expect("open store");
                    let token = store
                        .exchange_code(&code, Surface::Cli)
                        .expect("exchange")
                        .unwrap_or_else(|| panic!("issued code {code} was lost"));
                    tokens.lock().unwrap().push(token);
                }
            })
        })
        .collect();
    for w in workers {
        w.join().unwrap();
    }
    let mut check = PairingStore::open(&state).expect("open store");
    for token in tokens.lock().unwrap().iter() {
        assert!(check.verify_token(token), "issued credential was discarded");
    }

    let code = check.issue_code().expect("issue code");
    let gate = Arc::new(Barrier::new(8));
    let winners: Vec<Option<String>> = (0..8)
        .map(|_| {
            let (state, gate, code) = (state.clone(), Arc::clone(&gate), code.clone());
            thread::spawn(move || {
                let mut store = PairingStore::open(&state).expect("open store");
                gate.wait();
                store.exchange_code(&code, Surface::Cli).expect("exchange")
            })
        })
        .collect::<Vec<_>>()
        .into_iter()
        .map(|w| w.join().unwrap())
        .collect();
    assert_eq!(
        winners.iter().filter(|t| t.is_some()).count(),
        1,
        "a one-time code was exchanged more than once"
    );
}

#[test]
fn pairing_verification_refuses_when_the_store_is_gone_or_untrusted() {
    let home = Scratch::new("pair-verify");
    let state = home.private_dir("state");
    let mut store = PairingStore::open(&state).expect("open store");
    let code = store.issue_code().unwrap();
    let token = store.exchange_code(&code, Surface::Cli).unwrap().unwrap();
    assert!(store.verify_token(&token));
    let file = state.join("ghost").join("pairing.json");
    let saved = fs::read(&file).unwrap();

    fs::remove_file(&file).unwrap();
    assert!(!store.verify_token(&token), "removed store still verifies");

    fs::write(&file, &saved).unwrap();
    fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
    assert!(store.verify_token(&token), "restored store should verify");

    fs::write(&file, b"{not json").unwrap();
    assert!(
        !store.verify_token(&token),
        "unparseable store still verifies"
    );

    fs::remove_file(&file).unwrap();
    fs::create_dir(&file).unwrap();
    assert!(
        !store.verify_token(&token),
        "unreadable store still verifies"
    );
}

#[test]
fn pairing_refuses_to_issue_without_secure_randomness() {
    let home = Scratch::new("pair-entropy");
    let state = home.private_dir("state");
    let missing = home.path().join("no-random-source");
    let mut broken = PairingStore::open(&state)
        .expect("open store")
        .with_entropy_source(missing.clone());
    assert!(
        broken.issue_code().is_err(),
        "issued a code without entropy"
    );

    let mut good = PairingStore::open(&state).expect("open store");
    let code = good.issue_code().unwrap();
    let mut broken = PairingStore::open(&state)
        .expect("open store")
        .with_entropy_source(missing);
    assert!(
        broken.exchange_code(&code, Surface::Cli).is_err(),
        "issued a credential without entropy"
    );
    assert!(
        good.exchange_code(&code, Surface::Cli).unwrap().is_some(),
        "a failed exchange consumed the code"
    );
}

fn cli_pair(state: &Path) -> (i32, String) {
    let sources = Sources {
        state_dir: Some(state.to_path_buf()),
        checkout: state.to_path_buf(),
        gh: state.join("no-gh"),
    };
    let args: Vec<OsString> = vec!["pair".into(), "--json".into()];
    let (mut out, mut err) = (Vec::new(), Vec::new());
    let code = run_with_sources(&args, &sources, &mut std::io::empty(), &mut out, &mut err);
    (code, String::from_utf8_lossy(&out).into_owned())
}

#[test]
fn pair_cli_writes_a_private_store_and_its_code_exchanges_once() {
    let home = Scratch::new("pair-cli");
    let state = home.private_dir("state");
    let (code, stdout) = cli_pair(&state);
    assert_eq!(code, 0, "stdout={stdout}");
    let parsed: Value = serde_json::from_str(&stdout).expect("valid JSON");
    let issued = parsed["code"].as_str().expect("code").to_owned();
    let file = state.join("ghost").join("pairing.json");
    let mode = fs::metadata(&file).unwrap().permissions().mode() & 0o777;
    assert_eq!(mode, 0o600);
    let mut store = PairingStore::open(&state).unwrap();
    assert!(
        store
            .exchange_code(&issued, Surface::Cli)
            .unwrap()
            .is_some()
    );
    assert!(
        store
            .exchange_code(&issued, Surface::Cli)
            .unwrap()
            .is_none()
    );
}

#[test]
fn pair_cli_refuses_repository_and_open_state_paths() {
    let home = Scratch::new("pair-guard");
    let repo = home.private_dir("repo");
    fs::create_dir(repo.join(".git")).unwrap();
    let in_repo = home.private_dir("repo/state");
    let (code, _) = cli_pair(&in_repo);
    assert_ne!(code, 0, "paired into a repository");
    assert!(!in_repo.join("ghost").join("pairing.json").exists());

    let open_dir = home.private_dir("open");
    fs::create_dir(open_dir.join("ghost")).unwrap();
    fs::set_permissions(open_dir.join("ghost"), fs::Permissions::from_mode(0o755)).unwrap();
    let (code, _) = cli_pair(&open_dir);
    assert_ne!(code, 0, "paired into a directory other users can read");
    assert!(!open_dir.join("ghost").join("pairing.json").exists());

    let open_file = home.private_dir("file");
    let ghost = home.private_dir("file/ghost");
    fs::write(
        ghost.join("pairing.json"),
        b"{\"pending_codes\":[],\"tokens\":[]}",
    )
    .unwrap();
    fs::set_permissions(
        ghost.join("pairing.json"),
        fs::Permissions::from_mode(0o644),
    )
    .unwrap();
    let (code, _) = cli_pair(&open_file);
    assert_ne!(code, 0, "paired into a file other users can read");
    assert_eq!(
        fs::read(ghost.join("pairing.json")).unwrap(),
        b"{\"pending_codes\":[],\"tokens\":[]}"
    );

    let linked = home.private_dir("linked");
    let ghost = home.private_dir("linked/ghost");
    let target = home.path().join("elsewhere.json");
    fs::write(&target, b"{\"pending_codes\":[],\"tokens\":[]}").unwrap();
    fs::set_permissions(&target, fs::Permissions::from_mode(0o600)).unwrap();
    std::os::unix::fs::symlink(&target, ghost.join("pairing.json")).unwrap();
    let (code, _) = cli_pair(&linked);
    assert_ne!(code, 0, "paired through a symlink");
    assert_eq!(
        fs::read(&target).unwrap(),
        b"{\"pending_codes\":[],\"tokens\":[]}"
    );
}

#[test]
fn pairing_store_refuses_once_its_directory_is_opened_or_replaced() {
    let home = Scratch::new("pair-bound");
    let state = home.private_dir("state");
    let mut store = PairingStore::open(&state).expect("open store");
    let code = store.issue_code().unwrap();
    let token = store.exchange_code(&code, Surface::Cli).unwrap().unwrap();
    let (ghost, moved) = (state.join("ghost"), state.join("ghost-moved"));
    let saved = fs::read(ghost.join("pairing.json")).unwrap();

    fs::set_permissions(&ghost, fs::Permissions::from_mode(0o755)).unwrap();
    assert!(store.issue_code().is_err(), "wrote into an open directory");
    assert!(!store.verify_token(&token), "verified in an open directory");
    fs::set_permissions(&ghost, fs::Permissions::from_mode(0o700)).unwrap();
    assert!(
        store.verify_token(&token),
        "a restored directory should verify"
    );

    fs::rename(&ghost, &moved).unwrap();
    let swapped = home.private_dir("state/ghost");
    assert!(store.issue_code().is_err(), "wrote after a directory swap");
    assert!(
        !store.verify_token(&token),
        "verified after a directory swap"
    );
    assert_eq!(fs::read_dir(&swapped).unwrap().count(), 0, "wrote the swap");
    fs::remove_dir(&swapped).unwrap();
    std::os::unix::fs::symlink(&moved, &ghost).unwrap();
    assert!(
        store.issue_code().is_err(),
        "wrote through a symlinked directory"
    );
    fs::remove_file(&ghost).unwrap();
    fs::rename(&moved, &ghost).unwrap();

    fs::write(ghost.join("pairing.json"), b"{torn").unwrap();
    assert!(store.issue_code().is_err(), "issued over a torn store");
    assert_eq!(fs::read(ghost.join("pairing.json")).unwrap(), b"{torn");
    fs::write(ghost.join("pairing.json"), &saved).unwrap();
    assert!(
        store.verify_token(&token),
        "the retry lost the saved credential"
    );
    assert!(store.issue_code().is_ok(), "the retry should issue");
    assert!(store.verify_token(&token), "issuing dropped the credential");
}

#[cfg(target_os = "linux")]
fn finishes_within<T: Send + 'static>(work: impl FnOnce() -> T + Send + 'static) -> Option<T> {
    let (tx, rx) = std::sync::mpsc::channel();
    thread::spawn(move || {
        let _ = tx.send(work());
    });
    rx.recv_timeout(std::time::Duration::from_secs(5)).ok()
}

#[cfg(target_os = "linux")]
#[test]
fn pairing_store_refuses_a_named_pipe_without_blocking() {
    use std::os::unix::fs::FileTypeExt;

    let home = Scratch::new("pair-fifo");
    let state = home.private_dir("state");
    let mut store = PairingStore::open(&state).expect("open store");
    let code = store.issue_code().unwrap();
    let token = store.exchange_code(&code, Surface::Cli).unwrap().unwrap();
    let ghost = state.join("ghost");
    for name in ["pairing.json", "pairing.lock"] {
        let entry = ghost.join(name);
        let saved = fs::read(&entry).unwrap();
        fs::remove_file(&entry).unwrap();
        rustix::fs::mkfifoat(
            rustix::fs::CWD,
            &entry,
            rustix::fs::Mode::RUSR | rustix::fs::Mode::WUSR,
        )
        .unwrap_or_else(|err| panic!("create pipe at {name}: {err}"));

        let (tok, mut held) = (token.clone(), store);
        let (verified, back) = finishes_within(move || (held.verify_token(&tok), held))
            .unwrap_or_else(|| panic!("verify blocked on a pipe at {name}"));
        assert!(!verified, "verified through a pipe at {name}");
        store = back;
        let issued = finishes_within(move || {
            let r = store.issue_code().is_ok();
            (r, store)
        })
        .unwrap_or_else(|| panic!("issue blocked on a pipe at {name}"));
        assert!(!issued.0, "issued through a pipe at {name}");
        store = issued.1;
        let dir = state.clone();
        let reopened = finishes_within(move || PairingStore::open(&dir).is_ok())
            .unwrap_or_else(|| panic!("open blocked on a pipe at {name}"));
        assert!(!reopened, "opened a store with a pipe at {name}");
        assert!(fs::symlink_metadata(&entry).unwrap().file_type().is_fifo());

        fs::remove_file(&entry).unwrap();
        fs::write(&entry, &saved).unwrap();
        fs::set_permissions(&entry, fs::Permissions::from_mode(0o600)).unwrap();
        assert!(store.verify_token(&token), "restored {name} should verify");
        let retry = store.issue_code().expect("issue after restoring the entry");
        assert!(store.exchange_code(&retry, Surface::Cli).unwrap().is_some());
        assert!(store.verify_token(&token), "retry lost the original token");
    }
}

fn held_by_a_trickle(port: u16, first: Vec<u8>, stop: Arc<AtomicBool>) -> thread::JoinHandle<()> {
    let mut stream = TcpStream::connect((Ipv4Addr::LOCALHOST, port)).expect("connect loopback");
    thread::spawn(move || {
        let _ = stream.write_all(&first);
        for _ in 0..400 {
            if stop.load(Ordering::Relaxed) || stream.write_all(b"a").is_err() {
                return;
            }
            thread::sleep(std::time::Duration::from_millis(50));
        }
    })
}

fn answered_while_held(srv: &TestServer, token: &str, first: String) -> bool {
    let stop = Arc::new(AtomicBool::new(false));
    let trickle = held_by_a_trickle(srv.port, first.into_bytes(), Arc::clone(&stop));
    let mut stream = TcpStream::connect((Ipv4Addr::LOCALHOST, srv.port)).expect("connect");
    stream
        .set_read_timeout(Some(std::time::Duration::from_secs(15)))
        .unwrap();
    let req = format!(
        "POST /ghost/v1/health HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{{}}",
        srv.port
    );
    stream.write_all(req.as_bytes()).unwrap();
    let mut resp = String::new();
    let answered = stream.read_to_string(&mut resp).is_ok() && resp.starts_with("HTTP/1.1 200");
    stop.store(true, Ordering::Relaxed);
    trickle.join().unwrap();
    answered
}

#[test]
fn http_bounds_each_connection_by_a_deadline_and_caps_chunk_framing() {
    let srv = TestServer::start(GhostEngine::with_context_pack(
        ContextPack::empty("ctx-0001"),
        PairingStore::in_memory(),
    ));
    let token = srv.issue_and_pair(None);
    let host = format!("Host: 127.0.0.1:{}\r\n", srv.port);
    assert!(
        answered_while_held(
            &srv,
            &token,
            format!("POST /ghost/v1/health HTTP/1.1\r\n{host}X-Slow: ")
        ),
        "a trickled request head held the listener"
    );
    let refused = format!(
        "POST /ghost/v1/health HTTP/1.1\r\n{host}Authorization: Bearer {token}\r\nContent-Type: application/json\r\nContent-Length: 9999999\r\n\r\n"
    );
    assert!(
        answered_while_held(&srv, &token, refused),
        "draining a refused body held the listener"
    );
    let mut trailers = format!(
        "POST /ghost/v1/health HTTP/1.1\r\n{host}Authorization: Bearer {token}\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{{}}\r\n0\r\n"
    );
    for i in 0..8000 {
        trailers.push_str(&format!("X-T{i}: a\r\n"));
    }
    trailers.push_str("\r\n");
    let (st, body) = raw_status_and_code(srv.port, trailers.as_bytes());
    assert_eq!(
        (st, body["refusal"]["code"].as_str()),
        (400, Some("invalid_request")),
        "{body}"
    );
}
