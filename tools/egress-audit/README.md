# Offline egress audit

Run `python3 -I tools/egress-audit/audit.py` from this checkout. The
`egress_audit` Rust check runs the fixture suite and the production comparison
during CI. Neither command imports or executes the source it reads.

The [telemetry contract](../../contracts/telemetry.v1.md) defines the two
permission reasons and the settings rows they can cite. Audit findings that
need a fix link their own needs-triage issue as `breach: #N`. The command
prints each of those records and fails on unlisted, stale, malformed or
duplicate rows. A failed read stops the comparison and writes nothing.

Each inventory row identifies a call by repository path, operation and a
fingerprint of its source plus an occurrence number. Line numbers in diagnostics
locate today's call. An insertion elsewhere in a file preserves the identity.
Review the source and its authorization before adding or replacing a row.

`tools/egress-audit/allowed.json` is a protected path in `docs/agents/fleet.md`. Outside a ticket's own `## Owned paths`, a protected grant is the bot's exact grant comment plus the owner's live 👍 reaction (with no edit to the comment after the reaction), and nothing else counts.

The scan covers Rust, Python and shell source in the shipped source roots,
including executable scripts without extensions. It skips test-only files
and fixture directories. Detection is static. It recognizes network APIs,
literal commands, and the existing GitHub and CloudRoom transport boundaries.
For Python functions that forward positional arguments to a literal `git`
or `gh` command, inventory entries name the call to the wrapper. Computed
program names and other opaque wrappers require explicit recognition when
introduced. The offline ledger does not measure runtime traffic.

Run the synthetic ledger and failed-read retry checks with
`python3 -I tools/egress-audit/test_audit.py`.
