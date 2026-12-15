# Usage driver and history checks

The static usage proof failed at the earlier checkpoint because the approved runner assertions still described the old input handling. The matching proof update passes with the same rejection coverage and the new synthetic cases.

The four source and test paths were verified together on Rust 1.99.1 with locked offline dependencies. The fixtures use synthetic profiles, credentials and history files.

| Check | Result |
| --- | --- |
| `cargo test -p openwiz-tests --test proof p08a_allowlist_static` | 4 passed |
| `cargo test -p openwiz-tests --test cli-agent usage_hardening_` | 3 passed |
| `cargo test -p openwiz-tests --test cli-agent usage` | 16 passed |
| `cargo test -p openwiz-tests --test proof` | 111 passed |
| `cargo test -p openwiz-cli` | 113 passed |
| `cargo fmt --all -- --check` | Passed |
| `cargo clippy --workspace --all-targets --locked -- -D warnings` | Passed |

The fixtures cover child environment isolation, refusal of unsafe driver locations, and guarded history reads and writes.
