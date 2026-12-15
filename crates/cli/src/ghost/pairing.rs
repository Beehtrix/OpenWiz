use std::fs::File;
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use rustix::fs::{AtFlags, CWD, FileType, Mode, OFlags, Stat};
use rustix::io::Errno;
use serde::{Deserialize, Serialize};

use super::protocol::Surface;
use crate::state::{Area, Store};

const CODE_TTL_SECS: u64 = 600;
const STORE_FILE: &str = "pairing.json";
const LOCK_FILE: &str = "pairing.lock";
const SYSTEM_ENTROPY: &str = "/dev/urandom";
static TMP_COUNTER: AtomicU64 = AtomicU64::new(1);

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PendingCode {
    code: String,
    expires_at: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct ActiveToken {
    token: String,
    surface: Surface,
    created_at: u64,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PairingState {
    pending_codes: Vec<PendingCode>,
    tokens: Vec<ActiveToken>,
}

struct GhostPairing;

impl Area for GhostPairing {
    const DIR: &'static str = "ghost";
    const WHAT: &'static str = "ghost pairing store";
}

#[derive(Debug)]
enum Backing {
    Memory(PairingState),
    File(BoundDir),
}

#[derive(Debug)]
struct BoundDir {
    dir: File,
    path: PathBuf,
    uid: u32,
}

#[derive(Debug)]
pub struct PairingStore {
    backing: Backing,
    entropy: PathBuf,
}

struct HeldLock(File);

impl Drop for HeldLock {
    fn drop(&mut self) {
        let _ = self.0.unlock();
    }
}

impl PairingStore {
    pub fn in_memory() -> Self {
        Self {
            backing: Backing::Memory(PairingState::default()),
            entropy: PathBuf::from(SYSTEM_ENTROPY),
        }
    }

    pub fn open(state_dir: &Path) -> io::Result<Self> {
        let store = Store::<GhostPairing>::open(state_dir).map_err(|e| io::Error::other(e.0))?;
        let dir = BoundDir::open(store.dir())?;
        let _lock = dir.lock(false)?;
        dir.read_state()?;
        drop(_lock);
        Ok(Self {
            backing: Backing::File(dir),
            entropy: PathBuf::from(SYSTEM_ENTROPY),
        })
    }

    pub fn with_entropy_source(mut self, source: PathBuf) -> Self {
        self.entropy = source;
        self
    }

    pub fn issue_code(&mut self) -> io::Result<String> {
        let raw = random_hex(&self.entropy, 6)?;
        let code = format!(
            "GW-{}-{}-{}",
            raw[0..4].to_ascii_uppercase(),
            raw[4..8].to_ascii_uppercase(),
            raw[8..12].to_ascii_uppercase(),
        );
        let now = now_secs();
        self.transact(|state| {
            state.pending_codes.retain(|c| c.expires_at > now);
            state.pending_codes.push(PendingCode {
                code: code.clone(),
                expires_at: now.saturating_add(CODE_TTL_SECS),
            });
            Ok((code.clone(), true))
        })
    }

    pub fn exchange_code(&mut self, code: &str, surface: Surface) -> io::Result<Option<String>> {
        let token = format!("tok_{}", random_hex(&self.entropy, 16)?);
        let now = now_secs();
        self.transact(|state| {
            let before = state.pending_codes.len();
            state.pending_codes.retain(|c| c.expires_at > now);
            let pruned = state.pending_codes.len() < before;
            let mut matched = None;
            for (i, entry) in state.pending_codes.iter().enumerate() {
                if ct_eq(entry.code.as_bytes(), code.as_bytes()) && matched.is_none() {
                    matched = Some(i);
                }
            }
            let Some(idx) = matched else {
                return Ok((None, pruned));
            };
            state.pending_codes.remove(idx);
            state.tokens.push(ActiveToken {
                token: token.clone(),
                surface,
                created_at: now,
            });
            Ok((Some(token.clone()), true))
        })
    }

    pub fn verify_token(&mut self, candidate: &str) -> bool {
        let check = |state: &PairingState| {
            let mut ok = false;
            for entry in &state.tokens {
                if ct_eq(entry.token.as_bytes(), candidate.as_bytes()) {
                    ok = true;
                }
            }
            ok
        };
        match &self.backing {
            Backing::Memory(state) => check(state),
            Backing::File(dir) => {
                let Ok(_lock) = dir.lock(false) else {
                    return false;
                };
                match dir.read_state() {
                    Ok(Some(state)) => check(&state),
                    Ok(None) | Err(_) => false,
                }
            }
        }
    }

    pub fn revoke_token(&mut self, candidate: &str) -> io::Result<bool> {
        self.transact(|state| {
            let before = state.tokens.len();
            state
                .tokens
                .retain(|entry| !ct_eq(entry.token.as_bytes(), candidate.as_bytes()));
            let removed = state.tokens.len() < before;
            Ok((removed, removed))
        })
    }

    fn transact<T>(
        &mut self,
        change: impl FnOnce(&mut PairingState) -> io::Result<(T, bool)>,
    ) -> io::Result<T> {
        match &mut self.backing {
            Backing::Memory(state) => change(state).map(|(out, _)| out),
            Backing::File(dir) => {
                let _lock = dir.lock(true)?;
                let mut state = dir.read_state()?.unwrap_or_default();
                let (out, changed) = change(&mut state)?;
                if changed {
                    dir.write_state(&state)?;
                }
                Ok(out)
            }
        }
    }
}

pub fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    let max_len = a.len().max(b.len());
    let mut diff: u8 = if a.len() == b.len() { 0 } else { 1 };
    for i in 0..max_len {
        let x = a.get(i).copied().unwrap_or(0);
        let y = b.get(i).copied().unwrap_or(0);
        diff |= x ^ y;
    }
    diff == 0
}

fn refuse(path: &Path, why: &str) -> io::Error {
    io::Error::other(format!(
        "{} {why}; the ghost pairing store must stay in a private directory of this user",
        path.display()
    ))
}

fn private_to(stat: &Stat, kind: FileType, uid: u32) -> Result<(), &'static str> {
    if FileType::from_raw_mode(stat.st_mode) != kind {
        return Err("is not the expected kind of file");
    }
    if Mode::from_raw_mode(stat.st_mode).intersects(Mode::RWXG | Mode::RWXO) {
        return Err("is open to other users");
    }
    if stat.st_uid != uid {
        return Err("is not owned by the user running the engine");
    }
    Ok(())
}

impl BoundDir {
    fn open(path: &Path) -> io::Result<Self> {
        let flags = OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW;
        let flags = flags | OFlags::NONBLOCK | OFlags::CLOEXEC;
        let dir = File::from(rustix::fs::openat(CWD, path, flags, Mode::empty())?);
        let probe = format!(
            ".owner.{}.{}",
            std::process::id(),
            TMP_COUNTER.fetch_add(1, Ordering::Relaxed)
        );
        let made = OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::NOFOLLOW;
        let made = rustix::fs::openat(&dir, probe.as_str(), made | OFlags::CLOEXEC, Mode::RUSR)?;
        let uid = rustix::fs::fstat(&made)?.st_uid;
        rustix::fs::unlinkat(&dir, probe.as_str(), AtFlags::empty())?;
        let bound = Self {
            dir,
            path: path.to_path_buf(),
            uid,
        };
        bound.check()?;
        Ok(bound)
    }

    fn check(&self) -> io::Result<()> {
        let held = rustix::fs::fstat(&self.dir)?;
        private_to(&held, FileType::Directory, self.uid).map_err(|why| refuse(&self.path, why))?;
        let named = rustix::fs::statat(CWD, &self.path, AtFlags::SYMLINK_NOFOLLOW)
            .map_err(|_| refuse(&self.path, "is gone"))?;
        if (named.st_dev, named.st_ino) != (held.st_dev, held.st_ino) {
            return Err(refuse(&self.path, "was replaced after the store opened"));
        }
        Ok(())
    }

    fn open_file(&self, name: &str, flags: OFlags) -> io::Result<Option<File>> {
        let flags = flags | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC;
        let path = self.path.join(name);
        let fd = match rustix::fs::openat(&self.dir, name, flags, Mode::RUSR | Mode::WUSR) {
            Ok(fd) => fd,
            Err(Errno::NOENT) => return Ok(None),
            Err(Errno::LOOP) => return Err(refuse(&path, "is a symlink")),
            Err(e) => return Err(e.into()),
        };
        let stat = rustix::fs::fstat(&fd)?;
        private_to(&stat, FileType::RegularFile, self.uid).map_err(|why| refuse(&path, why))?;
        let flags = rustix::fs::fcntl_getfl(&fd)?;
        rustix::fs::fcntl_setfl(&fd, flags - OFlags::NONBLOCK)?;
        Ok(Some(File::from(fd)))
    }

    fn lock(&self, exclusive: bool) -> io::Result<HeldLock> {
        self.check()?;
        let file = self
            .open_file(LOCK_FILE, OFlags::RDWR | OFlags::CREATE)?
            .ok_or_else(|| refuse(&self.path.join(LOCK_FILE), "is gone"))?;
        if exclusive {
            file.lock()?;
        } else {
            file.lock_shared()?;
        }
        self.check()?;
        Ok(HeldLock(file))
    }

    fn read_state(&self) -> io::Result<Option<PairingState>> {
        let Some(mut file) = self.open_file(STORE_FILE, OFlags::RDONLY)? else {
            return Ok(None);
        };
        let mut text = String::new();
        file.read_to_string(&mut text)?;
        serde_json::from_str(&text).map(Some).map_err(|e| {
            let path = self.path.join(STORE_FILE);
            io::Error::other(format!("{} cannot be read: {e}", path.display()))
        })
    }

    fn write_state(&self, state: &PairingState) -> io::Result<()> {
        let tmp = format!(
            "{STORE_FILE}.tmp.{}.{}",
            std::process::id(),
            TMP_COUNTER.fetch_add(1, Ordering::Relaxed)
        );
        let json = serde_json::to_vec_pretty(state).map_err(io::Error::other)?;
        let flags = OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL;
        let written = self
            .open_file(&tmp, flags)
            .and_then(|f| f.ok_or_else(|| refuse(&self.path.join(&tmp), "is gone")))
            .and_then(|mut f| {
                f.write_all(&json)?;
                f.sync_all()
            })
            .and_then(|()| self.check())
            .and_then(|()| {
                Ok(rustix::fs::renameat(
                    &self.dir, &tmp, &self.dir, STORE_FILE,
                )?)
            })
            .and_then(|()| Ok(rustix::fs::fsync(&self.dir)?));
        if written.is_err() {
            let _ = rustix::fs::unlinkat(&self.dir, tmp.as_str(), AtFlags::empty());
        }
        written
    }
}

fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn random_hex(source: &Path, num_bytes: usize) -> io::Result<String> {
    let mut buf = vec![0u8; num_bytes];
    File::open(source)
        .and_then(|mut f| f.read_exact(&mut buf))
        .map_err(|e| io::Error::other(format!("no secure random source: {e}")))?;
    Ok(buf.iter().map(|b| format!("{b:02x}")).collect())
}
