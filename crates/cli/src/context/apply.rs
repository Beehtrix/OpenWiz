use super::report::{Answer, AnswerKind, Outcome, Refusal, SCHEMA};
use super::{Context, EXIT_REFUSED};

pub fn apply(_context: &Context, id: &str, _yes: bool) -> (i32, Answer) {
    not_built(AnswerKind::Apply, id)
}

pub fn undo(_context: &Context, id: &str) -> (i32, Answer) {
    not_built(AnswerKind::Undo, id)
}

fn not_built(kind: AnswerKind, id: &str) -> (i32, Answer) {
    let what = match kind {
        AnswerKind::Apply => "Apply",
        AnswerKind::Undo => "Undo",
    };
    (
        EXIT_REFUSED,
        Answer {
            schema: SCHEMA,
            kind,
            id: id.to_owned(),
            outcome: Outcome::Refused {
                reason: Refusal::NotBuilt,
                message: format!(
                    "{what} isn't built in this OpenWiz version yet; nothing was changed."
                ),
            },
        },
    )
}
