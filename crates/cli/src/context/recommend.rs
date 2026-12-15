use std::collections::BTreeSet;

use super::Context;
use super::report::{AgentEntry, Recommendation};

pub fn recommend(
    _context: &Context,
    _agents: &[AgentEntry],
    _words: Option<&BTreeSet<String>>,
) -> Vec<Recommendation> {
    Vec::new()
}
