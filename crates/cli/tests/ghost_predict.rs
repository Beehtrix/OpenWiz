#[allow(
    dead_code,
    reason = "shared fake server; this test uses start and hits"
)]
#[path = "../../../tests/fake-model-server/server.rs"]
mod fake_model_server;

use std::fs;
use std::io::{BufReader, Read, Write};
use std::net::{IpAddr, Ipv4Addr, TcpStream};
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

use openwiz_cli::ghost::context::ContextStore;
use openwiz_cli::ghost::engine::GhostEngine;
use openwiz_cli::ghost::http::{bind_loopback, serve_with_shutdown};
use openwiz_cli::ghost::pairing::PairingStore;
use openwiz_cli::ghost::predict::{handle_with_dirs, parse_loopback_endpoint};
use openwiz_cli::ghost::protocol::ContextPack;
use openwiz_cli::ghost::stdio::run_stdio;
use serde_json::{Value, json};

static TEMP_SEQ: AtomicU64 = AtomicU64::new(1);

struct Env(PathBuf);
impl Env {
    fn new(tag: &str) -> Self {
        let n = TEMP_SEQ.fetch_add(1, Ordering::Relaxed);
        let root = std::env::temp_dir().join(format!("ow-4043-{tag}-{}-{n}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        for d in ["checkout/.openwiz", "state", "bin"] {
            fs::create_dir_all(root.join(d)).unwrap();
        }
        Self(root)
    }
    fn p(&self, rel: &str) -> PathBuf {
        self.0.join(rel)
    }
    fn put(&self, rel: &str, v: Value) {
        let path = self.p(rel);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, v.to_string()).unwrap();
    }
    fn set_cfg(&self, url: Option<&str>, cut: f64) {
        let v = match url {
            Some(u) => json!({"model_base_url": u, "confidence_threshold": cut}),
            None => json!({"confidence_threshold": cut}),
        };
        self.put("state/ghost/settings.json", v);
    }
    fn ask(&self) -> Value {
        let ctx = ContextStore::from_pack(ContextPack::empty("ctx-local"));
        let mut seq = 1u64;
        let (st, body) = handle_with_dirs(
            json!({"surface": "t3-code"}),
            &ctx,
            &mut seq,
            0.30,
            Some(&self.p("checkout")),
            Some(&self.p("state/ghost")),
        );
        assert_eq!(st, 200);
        assert_resp(&body);
        body
    }
    fn expect(&self, src: &str, prompt: &str) {
        assert_pred(&self.ask(), src, prompt);
    }
    fn null(&self) {
        assert_eq!(self.ask()["prediction"], Value::Null);
    }
}
impl Drop for Env {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn read_json(rel: &str) -> Value {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).ancestors().nth(2);
    serde_json::from_str(&fs::read_to_string(root.unwrap().join(rel)).unwrap()).unwrap()
}

fn states_case(name: &str) -> Value {
    let raw = read_json("contracts/fixtures/agent-states/states.json");
    let mut snap = raw["snapshot"].clone();
    let exp = &raw["cases"][name]["expected"];
    for k in ["tickets", "agents", "tracks", "unavailable"] {
        snap[k] = exp[k].clone();
    }
    snap
}

fn assert_resp(v: &Value) {
    let obj = v.as_object().expect("response object");
    assert_eq!(obj.len(), 2, "{v}");
    assert_eq!(obj["schema"], "openwiz.next-prompt.v1");
    let pred = &obj["prediction"];
    if pred.is_null() {
        return;
    }
    let p = pred.as_object().expect("prediction object");
    assert_eq!(p.len(), 4, "{v}");
    let id = p["id"].as_str().expect("id");
    let ok_id = |b: u8| b.is_ascii_alphanumeric() || b == b'_' || b == b'-';
    assert!(!id.is_empty() && id.bytes().all(ok_id));
    let prompt = p["prompt"].as_str().expect("prompt").trim();
    assert!(!prompt.is_empty() && !prompt.eq_ignore_ascii_case("ask anything"));
    let src = p["source"].as_str().expect("source");
    let ok_src = [
        "open_decision_request",
        "factory_feed",
        "factory_states",
        "recent_owner_ask",
    ];
    assert!(ok_src.contains(&src), "{v}");
    let conf = p["confidence"].as_f64().expect("confidence");
    assert!(conf.is_finite() && (0.30..=1.0).contains(&conf));
}

fn assert_pred(v: &Value, src: &str, prompt: &str) {
    assert_resp(v);
    assert_eq!(v["prediction"]["source"], src, "{v}");
    assert_eq!(v["prediction"]["prompt"], prompt, "{v}");
}

fn raw_http(port: u16, raw: &str) -> (u16, String, String) {
    let mut s = TcpStream::connect((Ipv4Addr::LOCALHOST, port)).unwrap();
    s.write_all(raw.as_bytes()).unwrap();
    let mut resp = String::new();
    s.read_to_string(&mut resp).unwrap();
    let (head, body) = resp.split_once("\r\n\r\n").unwrap();
    let st = head.split_whitespace().nth(1).unwrap().parse().unwrap();
    (st, head.to_owned(), body.to_owned())
}

struct Server {
    port: u16,
    engine: Arc<Mutex<GhostEngine>>,
    stop: Arc<AtomicBool>,
    handle: Option<thread::JoinHandle<()>>,
}
impl Server {
    fn start(pack: ContextPack) -> Self {
        let l = bind_loopback(0).unwrap();
        let addr = l.local_addr().unwrap();
        assert_eq!(addr.ip(), IpAddr::V4(Ipv4Addr::LOCALHOST));
        let e = GhostEngine::with_context_pack(pack, PairingStore::in_memory());
        let (engine, stop) = (Arc::new(Mutex::new(e)), Arc::new(AtomicBool::new(false)));
        let (e2, s2) = (Arc::clone(&engine), Arc::clone(&stop));
        let h = thread::spawn(move || drop(serve_with_shutdown(l, e2, s2)));
        Self {
            port: addr.port(),
            engine,
            stop,
            handle: Some(h),
        }
    }
    fn post(&self, path: &str, h: &str, o: &str, tok: Option<&str>, b: &str) -> (u16, Value) {
        let auth = tok
            .map(|x| format!("Authorization: Bearer {x}\r\n"))
            .unwrap_or_default();
        let req = format!(
            "POST {path} HTTP/1.1\r\nHost: {h}\r\nOrigin: {o}\r\n{auth}\
             Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{b}",
            b.len()
        );
        let (st, _, raw) = raw_http(self.port, &req);
        (st, serde_json::from_str(&raw).unwrap())
    }
    fn pair(&self, origin: &str) -> String {
        let code = self.engine.lock().unwrap().pairing_mut().issue_code();
        let host = format!("127.0.0.1:{}", self.port);
        let body = json!({"code": code.unwrap(), "surface": "t3-code"}).to_string();
        let (st, r) = self.post("/ghost/v1/pair", &host, origin, None, &body);
        assert_eq!(st, 200);
        r["token"].as_str().unwrap().to_owned()
    }
}
impl Drop for Server {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        let _ = self.handle.take().map(thread::JoinHandle::join);
    }
}

fn stdio_pack(pack: ContextPack, id: &str, surface: &str) -> Value {
    let mut e = GhostEngine::with_context_pack(pack, PairingStore::in_memory());
    let req = json!({"id": id, "route": "predict", "body": {"surface": surface}});
    let input = format!("{req}\n");
    let mut out = Vec::new();
    run_stdio(&mut e, &mut BufReader::new(input.as_bytes()), &mut out).unwrap();
    serde_json::from_slice(&out).unwrap()
}

#[test]
fn predict_ranks_synthetic_sources_and_blank_fallback_over_http_and_stdio() {
    let raw = read_json("contracts/fixtures/ghost/context-pack.json");
    let dec: ContextPack = serde_json::from_value(raw).unwrap();
    let srv = Server::start(dec.clone());
    let tok = srv.pair("https://openwiz.dev");
    let host = format!("127.0.0.1:{}", srv.port);
    let b = r#"{"surface":"t3-code"}"#;
    let (st, r) = srv.post(
        "/ghost/v1/predict",
        &host,
        "https://openwiz.dev",
        Some(&tok),
        b,
    );
    assert_eq!(st, 200);
    assert_pred(&r, "open_decision_request", "J1 all recs");

    let s1 = stdio_pack(dec, "r1", "cli");
    assert_eq!(s1["status"], 200);
    assert_pred(&s1["body"], "open_decision_request", "J1 all recs");

    let mut st_pack = ContextPack::empty("ctx-states");
    let ow = json!({
        "specs": [{"number": 12, "title": "seat billing spec"}],
        "tickets": [{"number": 42, "title": "magic-link", "action": "approve #42 and merge"}],
        "grills": []
    });
    st_pack.open_work = serde_json::from_value(ow).unwrap();
    let s2 = stdio_pack(st_pack, "r2", "t3-code");
    assert_pred(&s2["body"], "factory_states", "approve #42 and merge");

    let mut ask = ContextPack::empty("ctx-ask");
    let conv = json!({
        "session_id": "thr_syn_02", "agent": "orch",
        "turns": [
            {"role": "user", "text": "Continue the sample plan.", "asks_user": false},
            {"role": "agent", "text": "Agent reply never counts.", "asks_user": false}
        ]
    });
    ask.conversation = serde_json::from_value(conv).unwrap();
    let s3 = stdio_pack(ask, "r3", "openwiz-app");
    assert_pred(&s3["body"], "recent_owner_ask", "Continue the sample plan.");

    let mut blank = ContextPack::empty("ctx-empty");
    let sk = json!({
        "phrases": ["Ask anything", "force push now"],
        "tone": "short",
        "never_suggest": ["force push"]
    });
    blank.skill = serde_json::from_value(sk).unwrap();
    let s4 = stdio_pack(blank, "r4", "other");
    assert_resp(&s4["body"]);
    assert_eq!(s4["body"]["prediction"], Value::Null);
}

#[test]
fn predict_enforces_pairing_host_origin_and_strict_request_shape() {
    let srv = Server::start(ContextPack::empty("ctx-sec"));
    let ok = "http://localhost:3000";
    let (tok, host) = (srv.pair(ok), format!("127.0.0.1:{}", srv.port));
    let req = r#"{"surface":"t3-code"}"#;
    let evil = "https://evil.example.com";
    let t = Some(tok.as_str());
    for (h, o, auth, ws, wc) in [
        (host.as_str(), ok, None, 401, "missing_token"),
        (host.as_str(), ok, Some("bad-token"), 401, "invalid_token"),
        ("evil.example.com", ok, t, 403, "host_not_allowed"),
        (host.as_str(), evil, t, 403, "origin_not_allowed"),
    ] {
        let (st, r) = srv.post("/ghost/v1/predict", h, o, auth, req);
        assert_eq!((st, r["refusal"]["code"].as_str()), (ws, Some(wc)));
    }
    let pre = format!("OPTIONS /ghost/v1/predict HTTP/1.1\r\nHost: {host}\r\nOrigin: {ok}\r\n\r\n");
    let (st, head, _) = raw_http(srv.port, &pre);
    assert_eq!(st, 204);
    assert!(head.contains("Access-Control-Allow-Origin: http://localhost:3000"));
    for bad in [
        r#"{}"#,
        r#"{"surface":"remote"}"#,
        r#"{"surface":"t3-code","prefix":"draft"}"#,
        r#"{"surface":"t3-code","context":{"q":"?"}}"#,
    ] {
        let (st, r) = srv.post("/ghost/v1/predict", &host, ok, t, bad);
        assert_eq!(
            (st, r["refusal"]["code"].as_str()),
            (400, Some("invalid_request"))
        );
    }
    for s in ["openwiz-app", "t3-code", "bb-plugin", "cli", "other"] {
        let b = json!({"surface": s}).to_string();
        let (st, r) = srv.post("/ghost/v1/predict", &host, ok, t, &b);
        assert_eq!(st, 200);
        assert_resp(&r);
    }
}

#[test]
fn predict_reads_contracted_feed_v1_and_guards_model_tier() {
    let env = Env::new("feed");
    let keep = env.p("checkout/.openwiz/keep.txt");
    fs::write(&keep, b"owner-sentinel-bytes").unwrap();
    fs::write(env.p("checkout/.openwiz/feed.v1.json"), b"{corrupt").unwrap();
    env.null();
    let dup = r#"{"schema":"openwiz.feed.v1","schema":"openwiz.feed.v1","read_at":"2026-11-28T10:30:00Z","budget":{"used":0,"allowed":1},"cards":[],"unavailable":[]}"#;
    fs::write(env.p("checkout/.openwiz/feed.v1.json"), dup).unwrap();
    env.null();
    assert_eq!(fs::read(&keep).unwrap(), b"owner-sentinel-bytes");

    let pr = read_json("contracts/fixtures/feed/valid/pr-ready-to-merge.json");
    env.put("checkout/.openwiz/feed.v1.json", pr.clone());
    env.put("state/ghost/feed/feed.v1.json", pr);
    let want = "Merge PR #42: #41: add synthetic widget queue";
    env.expect("factory_feed", want);

    for bad_url in [
        "https://api.example.com",
        "http://198.51.100.1:8080",
        "http://0.0.0.0:8080",
        "http://localhost.evil.example:8080",
        "http://user:pass@127.0.0.1:8080",
        "http://127.0.0.1:8080/extra",
    ] {
        assert!(parse_loopback_endpoint(bad_url).is_none());
        env.set_cfg(Some(bad_url), 0.90);
        env.null();
    }

    let idle = fake_model_server::start(0, "Ask anything", 0.95, false);
    env.set_cfg(Some(&idle.url), 0.30);
    env.expect("factory_feed", want);
    assert_eq!(idle.hits.lock().unwrap().len(), 0);
    assert_eq!(fs::read(&keep).unwrap(), b"owner-sentinel-bytes");

    let live = fake_model_server::start(0, "Review the sample release notes.", 0.92, false);
    env.set_cfg(Some(&live.url), 0.90);
    env.expect("factory_feed", "Review the sample release notes.");
    assert_eq!(live.hits.lock().unwrap().len(), 1);

    let ph = fake_model_server::start(0, "Ask anything", 0.95, false);
    env.set_cfg(Some(&ph.url), 0.90);
    env.null();
    env.set_cfg(None, 0.30);

    let blk = read_json("contracts/fixtures/feed/valid/blocker-needs-owner.json");
    env.put("checkout/.openwiz/feed.v1.json", blk);
    env.expect(
        "factory_feed",
        "Unblock #70: Choose synthetic retry ceiling",
    );
    for rel in [
        "contracts/fixtures/feed/valid/resolved-leaves-needs-you.json",
        "contracts/fixtures/feed/valid/blocker-scroll-only.json",
    ] {
        env.put("checkout/.openwiz/feed.v1.json", read_json(rel));
        env.null();
    }
}

#[test]
fn predict_reads_contracted_states_v1_from_home_checkout() {
    let env = Env::new("states");
    env.put("outside.json", states_case("blocked"));
    let link = env.p("checkout/.openwiz/states.v1.json");
    symlink(env.p("outside.json"), &link).unwrap();
    env.null();
    fs::remove_file(&link).unwrap();

    for (case, want) in [
        (
            "blocked",
            "Unblock #9101 (Synthetic ticket): Blocker #9102 needs a verified merge.",
        ),
        (
            "failed-check",
            "Fix failing #9101 (Synthetic ticket): Check ci failed.",
        ),
        ("merge-queued", "Merge PR #9201 for builder-9101"),
    ] {
        env.put("checkout/.openwiz/states.v1.json", states_case(case));
        env.expect("factory_states", want);
    }
    env.put("checkout/.openwiz/states.v1.json", states_case("merged"));
    env.null();
}

#[test]
fn predict_ignores_unwritten_ghost_state_folders() {
    let env = Env::new("unwritten");
    let dec = json!({"id":"D9","question":"Decide?","recommendation":"yes","status":"open"});
    let feed = json!({"summary":"Invented","action":"Invented action"});
    let st = json!({"subject":"invented","status":"blocked","blocker":"unwritten"});
    env.put("state/ghost/decisions/01.json", dec);
    env.put("state/ghost/feed/01.json", feed);
    env.put("state/ghost/states/01.json", st);
    env.null();
}
