use std::fmt;
use std::fs::{self, File};
use std::io::{self, ErrorKind, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use crate::loops::actions::HarnessRow;
use crate::loops::marker::is_id;
use crate::loops::starter::Starter;
use crate::messaging::sha256_hex;

pub const SCHEMA: &str = "openwiz.loop-binding.v1";
pub const PROJECT_STATE: &str = ".openwiz/loops/cron";
pub const HOME_STATE: &str = ".openwiz/home";
const FILE: &str = "binding.json";
const FIELDS: [&str; 5] = ["schema", "id", "loop_file", "loop_sha256", "starter"];
const MAX_BYTES: u64 = 64 * 1024;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum BindingError {
    LoopId,
    ProjectPath,
    HomeFolder,
    Malformed,
    UnknownField(String),
    MissingField(&'static str),
    DuplicateField(&'static str),
    Invalid(&'static str),
    Version,
    OtherLoop,
    LoopChanged,
    HarnessMissing,
    HarnessAmbiguous,
    HarnessCommand,
    Io(ErrorKind),
}

impl fmt::Display for BindingError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::LoopId => f.write_str("loop id is not a valid loop id"),
            Self::ProjectPath => f.write_str("project directory must be an absolute path"),
            Self::HomeFolder => write!(f, "{HOME_STATE} is not a real directory"),
            Self::Malformed => f.write_str("binding is not one JSON object of string fields"),
            Self::UnknownField(name) => write!(f, "binding has unknown field {name:?}"),
            Self::MissingField(name) => write!(f, "binding is missing field {name:?}"),
            Self::DuplicateField(name) => write!(f, "binding repeats field {name:?}"),
            Self::Invalid(name) => write!(f, "binding field {name:?} is invalid"),
            Self::Version => write!(f, "binding field \"schema\" is not {SCHEMA}"),
            Self::OtherLoop => f.write_str("binding field \"id\" names another loop"),
            Self::LoopChanged => {
                f.write_str("binding field \"loop_sha256\" does not match the loop file")
            }
            Self::HarnessMissing => f.write_str("no local harness row has the starter's name"),
            Self::HarnessAmbiguous => {
                f.write_str("more than one local harness row has the starter's name")
            }
            Self::HarnessCommand => f.write_str("the harness row has no headless command"),
            Self::Io(kind) => write!(f, "binding file access failed: {kind}"),
        }
    }
}

impl std::error::Error for BindingError {}

impl From<io::Error> for BindingError {
    fn from(e: io::Error) -> Self {
        Self::Io(e.kind())
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Location {
    pub id: String,
    pub state: PathBuf,
    pub binding: PathBuf,
}

impl Location {
    pub fn ok_log(&self) -> PathBuf {
        self.state.join("ok.log")
    }
}

pub fn locate(project: &Path, id: &str) -> Result<Location, BindingError> {
    if !is_id(id) {
        return Err(BindingError::LoopId);
    }
    if !project.is_absolute() {
        return Err(BindingError::ProjectPath);
    }
    let home = match fs::symlink_metadata(project.join(HOME_STATE)) {
        Ok(meta) if meta.is_dir() => true,
        Ok(_) => return Err(BindingError::HomeFolder),
        Err(e) if e.kind() == ErrorKind::NotFound => false,
        Err(e) => return Err(e.into()),
    };
    let state = project
        .join(if home { HOME_STATE } else { PROJECT_STATE })
        .join(id);
    Ok(Location {
        id: id.to_owned(),
        binding: state.join(FILE),
        state,
    })
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Binding {
    id: String,
    loop_file: String,
    loop_sha256: String,
    starter: String,
}

impl Binding {
    pub fn new(
        id: &str,
        loop_file: &str,
        loop_bytes: &[u8],
        starter: Starter<'_>,
    ) -> Result<Self, BindingError> {
        let starter = match starter {
            Starter::T3 => "t3".to_owned(),
            Starter::Harness(name) => format!("harness:{name}"),
        };
        Self::checked(id, loop_file, sha256_hex(loop_bytes), starter)
    }

    fn checked(
        id: &str,
        loop_file: &str,
        loop_sha256: String,
        starter: String,
    ) -> Result<Self, BindingError> {
        if !is_id(id) {
            return Err(BindingError::Invalid("id"));
        }
        if loop_file.is_empty() || loop_file.chars().any(char::is_control) {
            return Err(BindingError::Invalid("loop_file"));
        }
        let hex = |c: u8| c.is_ascii_digit() || (b'a'..=b'f').contains(&c);
        if loop_sha256.len() != 64 || !loop_sha256.bytes().all(hex) {
            return Err(BindingError::Invalid("loop_sha256"));
        }
        if Starter::parse(Some(&starter)).is_err() {
            return Err(BindingError::Invalid("starter"));
        }
        Ok(Self {
            id: id.to_owned(),
            loop_file: loop_file.to_owned(),
            loop_sha256,
            starter,
        })
    }

    pub fn id(&self) -> &str {
        &self.id
    }

    pub fn loop_file(&self) -> &str {
        &self.loop_file
    }

    pub fn loop_sha256(&self) -> &str {
        &self.loop_sha256
    }

    pub fn starter(&self) -> Starter<'_> {
        Starter::parse(Some(&self.starter)).expect("checked when built")
    }

    pub fn verify_loop(&self, loop_bytes: &[u8]) -> Result<(), BindingError> {
        if sha256_hex(loop_bytes) == self.loop_sha256 {
            Ok(())
        } else {
            Err(BindingError::LoopChanged)
        }
    }

    pub fn to_json(&self) -> String {
        let values = [
            SCHEMA,
            &self.id,
            &self.loop_file,
            &self.loop_sha256,
            &self.starter,
        ];
        let mut out = String::from("{\n");
        for (i, (key, value)) in FIELDS.iter().zip(values).enumerate() {
            let comma = if i + 1 < FIELDS.len() { "," } else { "" };
            out.push_str(&format!("  \"{key}\": {}{comma}\n", quote(value)));
        }
        out.push_str("}\n");
        out
    }

    pub fn from_json(text: &str, id: &str) -> Result<Self, BindingError> {
        let mut values: [Option<String>; 5] = Default::default();
        for (key, value) in parse_object(text)? {
            let Some(at) = FIELDS.iter().position(|f| *f == key) else {
                return Err(BindingError::UnknownField(key));
            };
            let value = value.ok_or(BindingError::Invalid(FIELDS[at]))?;
            if values[at].replace(value).is_some() {
                return Err(BindingError::DuplicateField(FIELDS[at]));
            }
        }
        let [schema, got_id, loop_file, loop_sha256, starter] = values;
        let field = |v: Option<String>, name| v.ok_or(BindingError::MissingField(name));
        let (schema, got_id, loop_file, loop_sha256, starter) = (
            field(schema, "schema")?,
            field(got_id, "id")?,
            field(loop_file, "loop_file")?,
            field(loop_sha256, "loop_sha256")?,
            field(starter, "starter")?,
        );
        if schema != SCHEMA {
            return Err(BindingError::Version);
        }
        let binding = Self::checked(&got_id, &loop_file, loop_sha256, starter)?;
        if binding.id != id {
            return Err(BindingError::OtherLoop);
        }
        Ok(binding)
    }
}

pub fn read(at: &Location) -> Result<Binding, BindingError> {
    let mut text = String::new();
    File::open(&at.binding)?
        .take(MAX_BYTES + 1)
        .read_to_string(&mut text)
        .map_err(|e| match e.kind() {
            ErrorKind::InvalidData => BindingError::Malformed,
            kind => BindingError::Io(kind),
        })?;
    if text.len() as u64 > MAX_BYTES {
        return Err(BindingError::Malformed);
    }
    Binding::from_json(&text, &at.id)
}

pub fn write(at: &Location, binding: &Binding) -> Result<(), BindingError> {
    replace(at, binding, |file, bytes| file.write_all(bytes))
}

fn replace(
    at: &Location,
    binding: &Binding,
    fill: impl FnOnce(&mut File, &[u8]) -> io::Result<()>,
) -> Result<(), BindingError> {
    static SEQ: AtomicU64 = AtomicU64::new(0);
    if binding.id != at.id {
        return Err(BindingError::OtherLoop);
    }
    fs::create_dir_all(&at.state)?;
    let tmp = at.state.join(format!(
        ".{FILE}.{}.{}.tmp",
        std::process::id(),
        SEQ.fetch_add(1, Ordering::Relaxed)
    ));
    let mut file = File::options().write(true).create_new(true).open(&tmp)?;
    let done = fill(&mut file, binding.to_json().as_bytes())
        .and_then(|()| file.sync_all())
        .and_then(|()| fs::rename(&tmp, &at.binding));
    if let Err(e) = done {
        let _ = fs::remove_file(&tmp);
        return Err(e.into());
    }
    Ok(())
}

pub fn harness_row<'a>(
    starter: Starter<'_>,
    rows: impl IntoIterator<Item = (&'a str, &'a HarnessRow)>,
) -> Result<Option<&'a HarnessRow>, BindingError> {
    let Starter::Harness(name) = starter else {
        return Ok(None);
    };
    let mut found = rows.into_iter().filter(|(n, _)| *n == name).map(|r| r.1);
    let row = found.next().ok_or(BindingError::HarnessMissing)?;
    if found.next().is_some() {
        return Err(BindingError::HarnessAmbiguous);
    }
    if row.command.first().is_none_or(String::is_empty) {
        return Err(BindingError::HarnessCommand);
    }
    Ok(Some(row))
}

fn quote(value: &str) -> String {
    let mut out = String::from("\"");
    for c in value.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if u32::from(c) < 0x20 => out.push_str(&format!("\\u{:04x}", u32::from(c))),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn parse_object(text: &str) -> Result<Vec<(String, Option<String>)>, BindingError> {
    let mut p = Parser {
        s: text.as_bytes(),
        at: 0,
    };
    let mut out = Vec::new();
    p.ws();
    p.eat(b'{')?;
    p.ws();
    if p.peek() == Some(b'}') {
        p.at += 1;
    } else {
        loop {
            p.ws();
            let key = p.string()?;
            p.ws();
            p.eat(b':')?;
            p.ws();
            if p.peek() != Some(b'"') {
                out.push((key, None));
                return Ok(out);
            }
            let value = p.string()?;
            out.push((key, Some(value)));
            p.ws();
            match p.next()? {
                b',' => {}
                b'}' => break,
                _ => return Err(BindingError::Malformed),
            }
        }
    }
    p.ws();
    if p.at != p.s.len() {
        return Err(BindingError::Malformed);
    }
    Ok(out)
}

struct Parser<'a> {
    s: &'a [u8],
    at: usize,
}

impl Parser<'_> {
    fn peek(&self) -> Option<u8> {
        self.s.get(self.at).copied()
    }

    fn next(&mut self) -> Result<u8, BindingError> {
        let c = self.peek().ok_or(BindingError::Malformed)?;
        self.at += 1;
        Ok(c)
    }

    fn eat(&mut self, want: u8) -> Result<(), BindingError> {
        if self.next()? == want {
            Ok(())
        } else {
            Err(BindingError::Malformed)
        }
    }

    fn ws(&mut self) {
        while matches!(self.peek(), Some(b' ' | b'\t' | b'\n' | b'\r')) {
            self.at += 1;
        }
    }

    fn hex4(&mut self) -> Result<u32, BindingError> {
        let mut v = 0;
        for _ in 0..4 {
            let d = char::from(self.next()?)
                .to_digit(16)
                .ok_or(BindingError::Malformed)?;
            v = v * 16 + d;
        }
        Ok(v)
    }

    fn string(&mut self) -> Result<String, BindingError> {
        self.eat(b'"')?;
        let mut out = Vec::new();
        loop {
            match self.next()? {
                b'"' => return String::from_utf8(out).map_err(|_| BindingError::Malformed),
                b'\\' => {
                    let c = match self.next()? {
                        b'"' => '"',
                        b'\\' => '\\',
                        b'/' => '/',
                        b'b' => '\u{8}',
                        b'f' => '\u{c}',
                        b'n' => '\n',
                        b'r' => '\r',
                        b't' => '\t',
                        b'u' => {
                            let hi = self.hex4()?;
                            let code = if (0xD800..0xDC00).contains(&hi) {
                                self.eat(b'\\')?;
                                self.eat(b'u')?;
                                let lo = self.hex4()?;
                                if !(0xDC00..0xE000).contains(&lo) {
                                    return Err(BindingError::Malformed);
                                }
                                0x10000 + ((hi - 0xD800) << 10) + (lo - 0xDC00)
                            } else {
                                hi
                            };
                            char::from_u32(code).ok_or(BindingError::Malformed)?
                        }
                        _ => return Err(BindingError::Malformed),
                    };
                    let mut buf = [0; 4];
                    out.extend_from_slice(c.encode_utf8(&mut buf).as_bytes());
                }
                c if c < 0x20 => return Err(BindingError::Malformed),
                c => out.push(c),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;
    use std::fs;
    use std::io::{self, ErrorKind, Write};
    use std::path::{Path, PathBuf};

    use super::{
        Binding, BindingError, HOME_STATE, Location, harness_row, locate, read, replace, write,
    };
    use crate::loops::actions::{Agent, HarnessRow};
    use crate::loops::starter::Starter;

    const ID: &str = "synthetic-loop";
    const FIXTURES: &str = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../contracts/fixtures/wizloops/binding"
    );

    struct Project(PathBuf);

    impl Project {
        fn new(name: &str) -> Self {
            let dir =
                std::env::temp_dir().join(format!("openwiz-binding-{}-{name}", std::process::id()));
            let _ = fs::remove_dir_all(&dir);
            fs::create_dir_all(&dir).unwrap();
            Self(dir)
        }
    }

    impl Drop for Project {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn fixture(name: &str) -> Vec<u8> {
        fs::read(Path::new(FIXTURES).join(name)).unwrap()
    }

    fn binding(starter: Starter<'_>) -> Binding {
        Binding::new(ID, "loops/synthetic-loop.md", &fixture("loop.md"), starter).unwrap()
    }

    fn files(dir: &Path) -> Vec<String> {
        let mut names: Vec<String> = fs::read_dir(dir)
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .collect();
        names.sort();
        names
    }

    #[test]
    fn apply_and_fire_get_one_binding_path_and_one_state_folder() {
        let project = Project::new("locate");
        let root = &project.0;
        let at = locate(root, ID).unwrap();
        let state = root.join(".openwiz/loops/cron/synthetic-loop");
        assert_eq!(at.state, state);
        assert_eq!(at.binding, state.join("binding.json"));
        assert_eq!(at.ok_log(), state.join("ok.log"));
        assert_eq!(locate(root, ID).unwrap(), at, "fire maps the same as apply");

        fs::create_dir_all(root.join(HOME_STATE)).unwrap();
        let home = locate(root, ID).unwrap();
        assert_eq!(home.state, root.join(".openwiz/home/synthetic-loop"));
        assert_eq!(home.binding, home.state.join("binding.json"));
    }

    #[test]
    fn locate_refuses_bad_ids_relative_projects_and_a_home_that_is_no_folder() {
        let project = Project::new("refuse");
        let longest = "a".repeat(64);
        assert!(locate(&project.0, &longest).is_ok());
        for id in ["", "../escape", "a/b", "Upper", &"a".repeat(65)] {
            assert_eq!(locate(&project.0, id), Err(BindingError::LoopId), "{id:?}");
        }
        assert_eq!(
            locate(Path::new("relative/project"), ID),
            Err(BindingError::ProjectPath)
        );
        fs::create_dir_all(project.0.join(".openwiz")).unwrap();
        fs::write(project.0.join(HOME_STATE), "synthetic").unwrap();
        let refused = locate(&project.0, ID).unwrap_err();
        assert_eq!(refused, BindingError::HomeFolder);
        assert_eq!(refused.to_string(), ".openwiz/home is not a real directory");
        #[cfg(unix)]
        {
            fs::remove_file(project.0.join(HOME_STATE)).unwrap();
            fs::create_dir_all(project.0.join("elsewhere")).unwrap();
            std::os::unix::fs::symlink(project.0.join("elsewhere"), project.0.join(HOME_STATE))
                .unwrap();
            assert_eq!(locate(&project.0, ID), Err(BindingError::HomeFolder));
        }
    }

    #[test]
    fn every_fixture_reads_back_or_is_refused_by_name() {
        let cases: BTreeMap<String, Option<String>> = cases_table();
        let on_disk: Vec<String> = files(Path::new(FIXTURES))
            .into_iter()
            .filter(|n| n.ends_with(".json") && n != "cases.json")
            .collect();
        assert_eq!(on_disk, cases.keys().cloned().collect::<Vec<_>>());
        let loop_bytes = fixture("loop.md");
        for (name, expected) in cases {
            let text = String::from_utf8(fixture(&name)).unwrap();
            match (Binding::from_json(&text, ID), expected) {
                (Ok(b), None) => {
                    assert_eq!(b.verify_loop(&loop_bytes), Ok(()), "{name}");
                    assert_eq!(Binding::from_json(&b.to_json(), ID), Ok(b), "{name}");
                }
                (Err(e), Some(message)) => assert_eq!(e.to_string(), message, "{name}"),
                (got, want) => panic!("{name}: got {got:?}, want {want:?}"),
            }
        }
    }

    fn cases_table() -> BTreeMap<String, Option<String>> {
        let text = String::from_utf8(fixture("cases.json")).unwrap();
        let mut cases = BTreeMap::new();
        for line in text.lines().map(str::trim) {
            let Some((key, value)) = line.split_once("\": ") else {
                continue;
            };
            let key = key.trim_start_matches('"').to_owned();
            let value = value.trim_end_matches(',');
            let value = (value != "null").then(|| {
                let quoted = value.strip_prefix('"').and_then(|v| v.strip_suffix('"'));
                quoted.unwrap().replace("\\\"", "\"")
            });
            assert!(cases.insert(key, value).is_none());
        }
        assert_eq!(cases.len(), 15);
        cases
    }

    #[test]
    fn fixture_fields_are_the_exact_values_written() {
        let text = String::from_utf8(fixture("valid.json")).unwrap();
        let b = Binding::from_json(&text, ID).unwrap();
        assert_eq!(b.loop_file, "loops/synthetic-loop.md");
        assert_eq!(
            b.loop_sha256,
            "548e0a49744eabe59379a30ea4fd77f3d011c860b34cfac5493540d329857dc5"
        );
        assert_eq!(b.starter(), Starter::Harness("synthetic-harness"));
        assert_eq!(b, binding(Starter::Harness("synthetic-harness")));
        let escaped = String::from_utf8(fixture("escaped.json")).unwrap();
        let b = Binding::from_json(&escaped, ID).unwrap();
        assert_eq!(b.loop_file, "loops/café \"q\".md");
        assert_eq!(b.starter(), Starter::T3);
        let pair = text.replace("loops/synthetic-loop.md", "loops/\\ud83d\\ude00.md");
        let b = Binding::from_json(&pair, ID).unwrap();
        assert_eq!(b.loop_file, "loops/\u{1f600}.md");
        for bad in ["\\ud83d.md", "\\ude00.md", "\\u12.md", "\\q.md", "\t.md"] {
            let text = text.replace("synthetic-loop.md", bad);
            assert_eq!(
                Binding::from_json(&text, ID),
                Err(BindingError::Malformed),
                "{bad:?}"
            );
        }
    }

    #[test]
    fn a_changed_loop_file_is_refused_by_name() {
        let b = binding(Starter::T3);
        let mut changed = fixture("loop.md");
        changed.push(b'\n');
        let refused = b.verify_loop(&changed).unwrap_err();
        assert_eq!(refused, BindingError::LoopChanged);
        assert_eq!(
            refused.to_string(),
            "binding field \"loop_sha256\" does not match the loop file"
        );
        assert_eq!(b.verify_loop(b""), Err(BindingError::LoopChanged));
    }

    #[test]
    fn new_refuses_values_it_could_not_read_back() {
        let bytes = fixture("loop.md");
        assert_eq!(
            Binding::new("Bad", "loops/x.md", &bytes, Starter::T3),
            Err(BindingError::Invalid("id"))
        );
        for file in ["", "loops/x\n.md", "loops/\u{0085}.md"] {
            assert_eq!(
                Binding::new(ID, file, &bytes, Starter::T3),
                Err(BindingError::Invalid("loop_file")),
                "{file:?}"
            );
        }
        let odd = Binding::new(ID, "x.md", &bytes, Starter::Harness(" Odd:Name é ")).unwrap();
        let back = Binding::from_json(&odd.to_json(), ID).unwrap();
        assert_eq!(back.starter(), Starter::Harness(" Odd:Name é "));
    }

    #[test]
    fn a_written_binding_reads_back_equal_and_replaces_only_the_binding() {
        let project = Project::new("write");
        let at = locate(&project.0, ID).unwrap();
        assert_eq!(read(&at), Err(BindingError::Io(ErrorKind::NotFound)));

        let first = binding(Starter::T3);
        write(&at, &first).unwrap();
        assert_eq!(read(&at), Ok(first.clone()));
        assert_eq!(fs::read_to_string(&at.binding).unwrap(), first.to_json());

        fs::write(at.ok_log(), "synthetic ok line\n").unwrap();
        let second = binding(Starter::Harness("synthetic-harness"));
        write(&at, &second).unwrap();
        assert_eq!(read(&at), Ok(second));
        assert_eq!(
            fs::read_to_string(at.ok_log()).unwrap(),
            "synthetic ok line\n"
        );
        assert_eq!(files(&at.state), ["binding.json", "ok.log"]);
    }

    #[test]
    fn an_interrupted_write_leaves_the_old_file_and_a_retry_succeeds() {
        let project = Project::new("interrupt");
        let at = locate(&project.0, ID).unwrap();
        let old = binding(Starter::T3);
        write(&at, &old).unwrap();
        let before = fs::read(&at.binding).unwrap();

        let new = binding(Starter::Harness("synthetic-harness"));
        let cut = replace(&at, &new, |file, bytes| {
            file.write_all(&bytes[..bytes.len() / 2])?;
            Err(io::Error::new(ErrorKind::Interrupted, "synthetic cut"))
        });
        assert_eq!(cut, Err(BindingError::Io(ErrorKind::Interrupted)));
        assert_eq!(fs::read(&at.binding).unwrap(), before);
        assert_eq!(files(&at.state), ["binding.json"], "no partial file left");

        write(&at, &new).unwrap();
        assert_eq!(read(&at), Ok(new));
    }

    #[test]
    fn writes_that_cannot_start_change_nothing() {
        let project = Project::new("blocked");
        fs::create_dir_all(project.0.join(".openwiz/loops")).unwrap();
        fs::write(project.0.join(".openwiz/loops/cron"), "synthetic").unwrap();
        let at = locate(&project.0, ID).unwrap();
        assert!(matches!(
            write(&at, &binding(Starter::T3)),
            Err(BindingError::Io(_))
        ));
        assert_eq!(
            fs::read_to_string(project.0.join(".openwiz/loops/cron")).unwrap(),
            "synthetic"
        );

        let other = Location {
            id: "synthetic-other".into(),
            state: project.0.join("other"),
            binding: project.0.join("other/binding.json"),
        };
        assert_eq!(
            write(&other, &binding(Starter::T3)),
            Err(BindingError::OtherLoop)
        );
        assert!(!project.0.join("other").exists());
    }

    #[test]
    fn a_large_or_non_utf8_file_is_refused() {
        let project = Project::new("large");
        let at = locate(&project.0, ID).unwrap();
        fs::create_dir_all(&at.state).unwrap();
        let mut big = String::from_utf8(fixture("valid.json")).unwrap();
        big.push_str(&" ".repeat(64 * 1024));
        fs::write(&at.binding, big).unwrap();
        assert_eq!(read(&at), Err(BindingError::Malformed));
        fs::write(&at.binding, b"{\"schema\":\"\xff\"}").unwrap();
        assert_eq!(read(&at), Err(BindingError::Malformed));
    }

    fn row(command: &[&str]) -> HarnessRow {
        HarnessRow {
            command: command.iter().map(|s| (*s).to_owned()).collect(),
            login: vec!["SYNTHETIC_LOGIN".into()],
            agent: Agent {
                provider: "example-provider".into(),
                model: "example-model".into(),
                reasoning: "medium".into(),
            },
        }
    }

    #[test]
    fn a_harness_starter_finds_exactly_its_local_row() {
        let wanted = row(&["synthetic-cli", "--headless"]);
        let other = row(&["other-cli"]);
        let empty = row(&[]);
        let rows = [("other", &other), ("synthetic", &wanted)];
        let found = harness_row(Starter::Harness("synthetic"), rows).unwrap();
        assert_eq!(found, Some(&wanted));
        assert_eq!(found.unwrap().command, ["synthetic-cli", "--headless"]);
        assert_eq!(harness_row(Starter::T3, []), Ok(None), "t3 needs no row");
        assert_eq!(harness_row(Starter::T3, rows), Ok(None));

        let cases = [
            (
                "missing",
                vec![("other", &other)],
                BindingError::HarnessMissing,
                "no local harness row has the starter's name",
            ),
            (
                "case",
                vec![("Synthetic", &wanted)],
                BindingError::HarnessMissing,
                "no local harness row has the starter's name",
            ),
            (
                "ambiguous",
                vec![
                    ("synthetic", &wanted),
                    ("other", &other),
                    ("synthetic", &other),
                ],
                BindingError::HarnessAmbiguous,
                "more than one local harness row has the starter's name",
            ),
            (
                "no command",
                vec![("synthetic", &empty)],
                BindingError::HarnessCommand,
                "the harness row has no headless command",
            ),
        ];
        for (case, rows, error, message) in cases {
            let refused = harness_row(Starter::Harness("synthetic"), rows).unwrap_err();
            assert_eq!(refused, error, "{case}");
            assert_eq!(refused.to_string(), message, "{case}");
        }
        let blank = row(&[""]);
        assert_eq!(
            harness_row(Starter::Harness("synthetic"), [("synthetic", &blank)]),
            Err(BindingError::HarnessCommand)
        );
    }

    #[test]
    fn the_module_touches_no_scheduler_agent_start_or_secret_value() {
        let source = include_str!("binding.rs");
        let code = source.split("#[cfg(test)]").next().unwrap();
        for word in [
            ["Command", "::new"].concat(),
            [".spa", "wn("].concat(),
            ["cron", "tab -"].concat(),
            ["system", "ctl"].concat(),
            ["env", "::var"].concat(),
            ".login".to_owned(),
        ] {
            assert!(!code.contains(&word), "{word}");
        }
    }
}
