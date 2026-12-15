use std::collections::HashMap;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, Shutdown, SocketAddr, TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::Value;

use super::engine::GhostEngine;
use super::protocol::{
    MAX_BODY_BYTES, RefusalCode, RefusalEnvelope, validate_host, validate_origin,
};

const MAX_HEADER_BYTES: usize = 64 * 1024;
const MAX_FRAMING_BYTES: usize = 64 * 1024;
const REQUEST_DEADLINE: Duration = Duration::from_secs(5);
const DRAIN_DEADLINE: Duration = Duration::from_millis(200);
const KNOWN_ROUTES: &[&str] = &[
    "pair", "health", "context", "turns", "complete", "draft", "feedback", "bench", "predict",
];

pub fn bind_loopback(port: u16) -> io::Result<TcpListener> {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    TcpListener::bind(addr)
}

pub fn serve(listener: TcpListener, engine: Arc<Mutex<GhostEngine>>) -> io::Result<()> {
    for incoming in listener.incoming() {
        let Ok(stream) = incoming else {
            continue;
        };
        let _ = handle_connection(stream, &engine);
    }
    Ok(())
}

pub fn serve_with_shutdown(
    listener: TcpListener,
    engine: Arc<Mutex<GhostEngine>>,
    shutdown: Arc<AtomicBool>,
) -> io::Result<()> {
    listener.set_nonblocking(true)?;
    while !shutdown.load(Ordering::Relaxed) {
        match listener.accept() {
            Ok((stream, _)) => {
                let _ = stream.set_nonblocking(false);
                let _ = handle_connection(stream, &engine);
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(5));
            }
            Err(_) => break,
        }
    }
    Ok(())
}

struct ParsedHead {
    method: String,
    target: String,
    headers: HashMap<String, String>,
    repeated: Vec<String>,
}

const MAX_CHUNK_LINE: u64 = 1024;

fn invalid(message: &str) -> RefusalEnvelope {
    RefusalEnvelope::new(RefusalCode::InvalidRequest, message)
}

fn too_large() -> RefusalEnvelope {
    RefusalEnvelope::new(RefusalCode::PayloadTooLarge, "Request body exceeds 1 MiB.")
}

fn read_body<R: BufRead>(head: &ParsedHead, reader: &mut R) -> Result<Vec<u8>, RefusalEnvelope> {
    let framing = ["content-length", "transfer-encoding"];
    if head
        .repeated
        .iter()
        .any(|name| framing.contains(&name.as_str()))
    {
        return Err(invalid(
            "Repeated Content-Length or Transfer-Encoding header.",
        ));
    }
    let length = head.headers.get("content-length");
    match head.headers.get("transfer-encoding") {
        Some(_) if length.is_some() => Err(invalid(
            "Content-Length and Transfer-Encoding must not both be sent.",
        )),
        Some(coding) if coding.trim().eq_ignore_ascii_case("chunked") => read_chunked(reader),
        Some(_) => Err(invalid("Transfer-Encoding must be chunked.")),
        None => {
            let length = match length {
                None => 0usize,
                Some(raw) => raw
                    .trim()
                    .parse::<usize>()
                    .map_err(|_| invalid("Invalid Content-Length header."))?,
            };
            if length > MAX_BODY_BYTES {
                return Err(too_large());
            }
            let mut body = vec![0u8; length];
            reader
                .read_exact(&mut body)
                .map_err(|_| invalid("Incomplete request body."))?;
            Ok(body)
        }
    }
}

fn read_chunk_line<R: BufRead>(
    reader: &mut R,
    framing: &mut usize,
) -> Result<String, RefusalEnvelope> {
    let mut line = Vec::new();
    reader
        .by_ref()
        .take(MAX_CHUNK_LINE)
        .read_until(b'\n', &mut line)
        .map_err(|_| invalid("Incomplete chunked body."))?;
    *framing += line.len();
    if *framing > MAX_FRAMING_BYTES {
        return Err(invalid("Chunk sizes and trailers exceed 64 KiB."));
    }
    let Some(line) = line.strip_suffix(b"\n") else {
        return Err(invalid("Malformed chunked body."));
    };
    let line = line.strip_suffix(b"\r").unwrap_or(line);
    String::from_utf8(line.to_vec()).map_err(|_| invalid("Malformed chunked body."))
}

fn read_chunked<R: BufRead>(reader: &mut R) -> Result<Vec<u8>, RefusalEnvelope> {
    let mut body = Vec::new();
    let mut framing = 0usize;
    loop {
        let line = read_chunk_line(reader, &mut framing)?;
        let size_text = line.split(';').next().unwrap_or("").trim();
        if size_text.is_empty() || !size_text.chars().all(|c| c.is_ascii_hexdigit()) {
            return Err(invalid("Malformed chunk size."));
        }
        let size = usize::from_str_radix(size_text, 16).map_err(|_| too_large())?;
        if size == 0 {
            while !read_chunk_line(reader, &mut framing)?.is_empty() {}
            return Ok(body);
        }
        if size > MAX_BODY_BYTES - body.len() {
            return Err(too_large());
        }
        let start = body.len();
        body.resize(start + size, 0);
        reader
            .read_exact(&mut body[start..])
            .map_err(|_| invalid("Incomplete chunked body."))?;
        if !read_chunk_line(reader, &mut framing)?.is_empty() {
            return Err(invalid("Malformed chunked body."));
        }
    }
}

fn is_json_media_type(value: Option<&str>) -> bool {
    let Some(value) = value else {
        return false;
    };
    let mut parts = value.split(';');
    let media = parts.next().unwrap_or("").trim();
    if !media.eq_ignore_ascii_case("application/json") {
        return false;
    }
    parts.all(|param| match param.split_once('=') {
        Some((name, value)) if name.trim().eq_ignore_ascii_case("charset") => {
            value.trim().trim_matches('"').eq_ignore_ascii_case("utf-8")
        }
        Some(_) => true,
        None => param.trim().is_empty(),
    })
}

const DRAIN_LIMIT: u64 = 2 * MAX_BODY_BYTES as u64;

struct Deadline {
    stream: TcpStream,
    until: Instant,
}

impl Read for Deadline {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let left = self.until.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(io::ErrorKind::TimedOut.into());
        }
        self.stream.set_read_timeout(Some(left))?;
        self.stream.read(buf)
    }
}

fn handle_connection(stream: TcpStream, engine: &Arc<Mutex<GhostEngine>>) -> io::Result<()> {
    let _ = stream.set_write_timeout(Some(Duration::from_secs(5)));

    let mut reader = BufReader::new(Deadline {
        stream: stream.try_clone()?,
        until: Instant::now() + REQUEST_DEADLINE,
    });
    let answered = answer(&mut reader, stream.try_clone()?, engine);
    let _ = stream.shutdown(Shutdown::Write);
    reader.get_mut().until = Instant::now() + DRAIN_DEADLINE;
    let _ = io::copy(&mut reader.take(DRAIN_LIMIT), &mut io::sink());
    answered
}

fn answer(
    reader: &mut BufReader<Deadline>,
    mut writer: TcpStream,
    engine: &Arc<Mutex<GhostEngine>>,
) -> io::Result<()> {
    let Some(head) = read_head(reader)? else {
        return Ok(());
    };

    let host_ok = head.headers.get("host").is_some_and(|h| validate_host(h));
    if !host_ok {
        let (status, body) = RefusalEnvelope::new(
            RefusalCode::HostNotAllowed,
            "Host header must be 127.0.0.1 or localhost.",
        )
        .into_response();
        return write_json_response(&mut writer, status, &body, None);
    }

    let origin = head.headers.get("origin").map(String::as_str);
    if head.method == "OPTIONS" {
        match origin {
            Some(o) if validate_origin(o) => {
                return write_cors_preflight(&mut writer, o);
            }
            _ => {
                let (status, body) = RefusalEnvelope::new(
                    RefusalCode::OriginNotAllowed,
                    "Origin is missing or not on the ghost.v1 allowlist.",
                )
                .into_response();
                return write_json_response(&mut writer, status, &body, None);
            }
        }
    }

    let allowed_origin = match origin {
        Some(o) if validate_origin(o) => Some(o),
        Some(_) => {
            let (status, body) = RefusalEnvelope::new(
                RefusalCode::OriginNotAllowed,
                "Origin is not on the ghost.v1 allowlist.",
            )
            .into_response();
            return write_json_response(&mut writer, status, &body, None);
        }
        None => None,
    };

    let is_pair_route = head.method == "POST" && head.target == "/ghost/v1/pair";
    if !is_pair_route {
        let bearer = head
            .headers
            .get("authorization")
            .and_then(|v| v.strip_prefix("Bearer "))
            .filter(|t| !t.is_empty());
        let Some(token) = bearer else {
            let (status, body) = RefusalEnvelope::new(
                RefusalCode::MissingToken,
                "Missing Authorization header, or not a Bearer token.",
            )
            .into_response();
            return write_json_response(&mut writer, status, &body, allowed_origin);
        };
        let valid = {
            let mut guard = engine.lock().unwrap_or_else(|e| e.into_inner());
            guard.pairing_mut().verify_token(token)
        };
        if !valid {
            let (status, body) = RefusalEnvelope::new(
                RefusalCode::InvalidToken,
                "Pairing token is unknown or revoked.",
            )
            .into_response();
            return write_json_response(&mut writer, status, &body, allowed_origin);
        }
    }

    if head.method != "POST" {
        let (status, body) = RefusalEnvelope::new(
            RefusalCode::MethodNotAllowed,
            "Only POST (and OPTIONS for CORS preflight) are allowed.",
        )
        .into_response();
        return write_json_response(&mut writer, status, &body, allowed_origin);
    }

    let route = head
        .target
        .strip_prefix("/ghost/v1/")
        .filter(|r| KNOWN_ROUTES.contains(r));
    let Some(route) = route else {
        let (status, body) = RefusalEnvelope::new(
            RefusalCode::UnknownRoute,
            format!("Unknown ghost.v1 route {:?}.", head.target),
        )
        .into_response();
        return write_json_response(&mut writer, status, &body, allowed_origin);
    };

    let raw_body = match read_body(&head, reader) {
        Ok(body) => body,
        Err(refusal) => {
            let (status, body) = refusal.into_response();
            return write_json_response(&mut writer, status, &body, allowed_origin);
        }
    };
    if !is_json_media_type(head.headers.get("content-type").map(String::as_str)) {
        let (status, body) = RefusalEnvelope::new(
            RefusalCode::InvalidRequest,
            "Content-Type must be application/json.",
        )
        .into_response();
        return write_json_response(&mut writer, status, &body, allowed_origin);
    }

    let body_value: Value = match serde_json::from_slice(&raw_body) {
        Ok(v) => v,
        Err(e) => {
            let (status, body) = RefusalEnvelope::new(
                RefusalCode::InvalidRequest,
                format!("Invalid JSON body: {e}"),
            )
            .into_response();
            return write_json_response(&mut writer, status, &body, allowed_origin);
        }
    };

    let (status, resp_body) = {
        let mut guard = engine.lock().unwrap_or_else(|e| e.into_inner());
        guard.dispatch(route, body_value, true)
    };
    write_json_response(&mut writer, status, &resp_body, allowed_origin)
}

fn read_head<R: BufRead>(reader: &mut R) -> io::Result<Option<ParsedHead>> {
    let mut first_line = String::new();
    let n = reader
        .by_ref()
        .take(MAX_HEADER_BYTES as u64 + 1)
        .read_line(&mut first_line)?;
    if n == 0 {
        return Ok(None);
    }
    let mut total = n;
    let mut parts = first_line.trim_end_matches(['\r', '\n']).split_whitespace();
    let Some(method) = parts.next().map(str::to_owned) else {
        return Ok(None);
    };
    let Some(target) = parts.next().map(str::to_owned) else {
        return Ok(None);
    };

    let mut headers = HashMap::new();
    let mut repeated = Vec::new();
    loop {
        let mut line = String::new();
        let left = MAX_HEADER_BYTES.saturating_sub(total) as u64 + 1;
        let bytes = reader.by_ref().take(left).read_line(&mut line)?;
        if bytes == 0 {
            break;
        }
        total += bytes;
        if total > MAX_HEADER_BYTES {
            return Ok(None);
        }
        let trimmed = line.trim_end_matches(['\r', '\n']);
        if trimmed.is_empty() {
            break;
        }
        if let Some((name, value)) = trimmed.split_once(':') {
            let name = name.trim().to_ascii_lowercase();
            if headers
                .insert(name.clone(), value.trim().to_owned())
                .is_some()
            {
                repeated.push(name);
            }
        }
    }

    Ok(Some(ParsedHead {
        method,
        target,
        headers,
        repeated,
    }))
}

fn write_cors_preflight(writer: &mut TcpStream, origin: &str) -> io::Result<()> {
    let response = format!(
        "HTTP/1.1 204 No Content\r\n\
         Access-Control-Allow-Origin: {origin}\r\n\
         Access-Control-Allow-Methods: POST, OPTIONS\r\n\
         Access-Control-Allow-Headers: Authorization, Content-Type\r\n\
         Access-Control-Allow-Private-Network: true\r\n\
         Vary: Origin\r\n\
         Content-Length: 0\r\n\
         Connection: close\r\n\
         \r\n"
    );
    writer.write_all(response.as_bytes())?;
    writer.flush()
}

fn write_json_response(
    writer: &mut TcpStream,
    status: u16,
    body: &Value,
    allowed_origin: Option<&str>,
) -> io::Result<()> {
    let payload = serde_json::to_vec(body).map_err(io::Error::other)?;
    let reason = reason_phrase(status);
    let cors = match allowed_origin {
        Some(origin) => format!("Access-Control-Allow-Origin: {origin}\r\nVary: Origin\r\n"),
        None => String::new(),
    };
    let head = format!(
        "HTTP/1.1 {status} {reason}\r\n\
         Content-Type: application/json\r\n\
         {cors}Content-Length: {}\r\n\
         Connection: close\r\n\
         \r\n",
        payload.len()
    );
    writer.write_all(head.as_bytes())?;
    writer.write_all(&payload)?;
    writer.flush()
}

fn reason_phrase(status: u16) -> &'static str {
    match status {
        200 => "OK",
        204 => "No Content",
        400 => "Bad Request",
        401 => "Unauthorized",
        403 => "Forbidden",
        404 => "Not Found",
        405 => "Method Not Allowed",
        413 => "Payload Too Large",
        501 => "Not Implemented",
        503 => "Service Unavailable",
        _ => "Error",
    }
}
