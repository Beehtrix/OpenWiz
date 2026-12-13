use std::num::NonZeroU64;

use crate::{fleets, tick, tickets};

#[derive(Clone, Copy, Debug)]
pub struct Module {
    pub name: &'static str,
    pub allows: fn(&[&str]) -> bool,
}

fn allows_repository_privacy(argv: &[&str]) -> bool {
    argv == ["repo", "view", "--json", "nameWithOwner,isPrivate"]
}

const REPOSITORY_PRIVACY: Module = Module {
    name: "repository_privacy",
    allows: allows_repository_privacy,
};

fn is_positive_number(arg: &str) -> bool {
    arg.bytes().all(|b| b.is_ascii_digit())
        && !arg.starts_with('0')
        && arg.parse::<NonZeroU64>().is_ok()
}

fn allows_issue_comments(argv: &[&str]) -> bool {
    match argv {
        ["issue", "view", n, "--json", "comments"] => is_positive_number(n),
        _ => false,
    }
}

const ISSUE_COMMENTS: Module = Module {
    name: "issue_comments",
    allows: allows_issue_comments,
};

pub const MODULES: &[Module] = &[
    fleets::ALLOWLIST,
    tickets::ALLOWLIST,
    tick::ALLOWLIST,
    REPOSITORY_PRIVACY,
    ISSUE_COMMENTS,
];

pub fn allowed(argv: &[&str]) -> bool {
    allowed_by(MODULES, argv)
}

fn allowed_by(modules: &[Module], argv: &[&str]) -> bool {
    modules.iter().any(|module| (module.allows)(argv))
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Invocation(Vec<String>);

impl Invocation {
    pub fn new(argv: &[&str]) -> Option<Self> {
        Self::from_modules(MODULES, argv)
    }

    fn from_modules(modules: &[Module], argv: &[&str]) -> Option<Self> {
        allowed_by(modules, argv).then(|| Self(argv.iter().map(|&a| a.to_owned()).collect()))
    }

    pub fn argv(&self) -> &[String] {
        &self.0
    }
}

#[cfg(test)]
impl Invocation {
    pub(crate) fn for_test(argv: &[&str]) -> Self {
        Self(argv.iter().map(|&a| a.to_owned()).collect())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn planted(argv: &[&str]) -> bool {
        argv == ["synthetic", "read"]
    }

    const PLANTED: Module = Module {
        name: "planted",
        allows: planted,
    };

    fn never(_argv: &[&str]) -> bool {
        false
    }

    const EMPTY: Module = Module {
        name: "empty",
        allows: never,
    };

    #[test]
    fn an_invocation_is_built_only_from_an_argv_a_module_allows_exactly() {
        let built = Invocation::from_modules(&[EMPTY, PLANTED], &["synthetic", "read"]);
        assert_eq!(
            built.as_ref().map(Invocation::argv),
            Some(&["synthetic".to_owned(), "read".to_owned()][..])
        );
        for refused in [
            &[][..],
            &["synthetic"],
            &["synthetic", "read", "--extra"],
            &["read", "synthetic"],
            &["Synthetic", "read"],
            &["synthetic", "read "],
        ] {
            assert_eq!(
                Invocation::from_modules(&[EMPTY, PLANTED], refused),
                None,
                "{refused:?}"
            );
        }
        assert_eq!(Invocation::from_modules(&[], &["synthetic", "read"]), None);
        assert_eq!(
            Invocation::from_modules(&[EMPTY], &["synthetic", "read"]),
            None
        );
    }

    #[test]
    fn the_registry_allows_exactly_what_its_modules_allow() {
        for argv in [
            &[][..],
            &["--version"],
            &["issue", "view", "1", "--json", "title"],
            &["issue", "view", "901", "--json", "comments"],
            &["synthetic", "read"],
        ] {
            let any = MODULES.iter().any(|m| (m.allows)(argv));
            assert_eq!(allowed(argv), any, "{argv:?}");
            assert_eq!(Invocation::new(argv).is_some(), any, "{argv:?}");
        }
    }

    #[test]
    fn issue_comments_allowlist_requires_positive_issue_number() {
        assert!(allowed(&["issue", "view", "1", "--json", "comments"]));
        assert!(allowed(&["issue", "view", "901", "--json", "comments"]));
        for refused in [
            &["issue", "view", "0", "--json", "comments"][..],
            &["issue", "view", "0901", "--json", "comments"],
            &["issue", "view", "-1", "--json", "comments"],
            &["issue", "view", "+901", "--json", "comments"],
            &[
                "issue",
                "view",
                "18446744073709551616",
                "--json",
                "comments",
            ],
            &["issue", "view", "901", "--json", "title"],
            &["pr", "view", "901", "--json", "comments"],
        ] {
            assert!(!allowed(refused), "{refused:?}");
        }
    }
}
