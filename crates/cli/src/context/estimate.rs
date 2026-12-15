use super::report::{Item, Loads, Margin, Margins, Tokens, Totals};

pub const METHOD: &str = "utf8-bytes-div-4-ceil";

pub fn tokens(text: &[u8]) -> Tokens {
    Tokens::Estimate {
        value: (text.len() as u64).div_ceil(4),
    }
}

pub fn totals(items: &[Item]) -> Totals {
    let mut known_tokens = 0u64;
    let mut unknown_items = 0u64;
    for item in items {
        if item.loads != Loads::Launch {
            continue;
        }
        match item.tokens {
            Tokens::Estimate { value } => known_tokens = known_tokens.saturating_add(value),
            Tokens::Unknown { .. } => unknown_items = unknown_items.saturating_add(1),
        }
    }
    Totals {
        known_tokens,
        unknown_items,
    }
}

pub fn margins() -> Margins {
    Margins {
        claude: Margin::Unmeasured,
        gpt: Margin::Unmeasured,
    }
}
