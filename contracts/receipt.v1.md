# Receipt v1 (`openwiz.receipt.v1`)

`openwiz receipt <spec> [--json]` says what one fleet's agents did: which agents
started, on which ticket, with which harness and model, for how long, with what
outcome, what they cost where a cost was recorded, and what the fleet did not
waste. It is a projection of records the fleet already wrote on GitHub. It
writes nothing, starts nothing and reads no other source. The
[JSON Schema](receipt.v1.schema.json) checks the `--json` document through its
`receipt` definition; the text form prints the same facts.

One rule governs every figure: **an unread figure is unknown, never zero.** A
count is a number only when every record it depends on was read. A cost is
credits only when a cost record gives the figure. Everything else is `unknown`
or `unmetered` with its reason.

## What it reads

| Read | Why |
| --- | --- |
| The reads of `openwiz fleet <spec>` on GitHub | The spec's tickets, each ticket's state and its pull request |
| The project's settings on the default branch | The record authors |
| The comments of the spec, of each ticket and of each ticket's pull request | The records below |

It never calls `room-cli`. Only comments by the project's record authors count
([fleet settings](../docs/agents/fleet.md)); a comment by any other account is
ignored, whatever it says.

| Record | Where | Gives |
| --- | --- | --- |
| Status note (first line `<!-- openwiz:status v1 -->`) | Ticket or pull request | One agent: role, harness, model, skills, state, last step time |
| `launch-fleet: cost: …` and `launch-fleet: cost unknown …` | Ticket | The ticket's cost, read as the fleet's own cost ledger reads it |
| `VERDICT: APPROVE at <commit>` and `VERDICT: CHANGES at <commit>` | Pull request | Review outcomes |
| `launch-fleet: review started …`, `review given up …`, `review failed …`, `review refused …`, `review withdrawn …` | Pull request | Review starts and the ones that did not run |
| `launch-fleet: start refused: …`, `start failed: …`, `start withdrawn` | Ticket | Builder starts that did not run |
| `launch-fleet: archived` | Ticket | The ticket's agents were closed after merge |
| The plan approval | Spec | The tickets of the approved plan |

## Document

| Field | Meaning |
| --- | --- |
| `schema`, `kind` | `openwiz.receipt.v1`, `receipt` |
| `as_of` | When the receipt was read |
| `repository`, `spec` | The repository and the fleet's spec number |
| `coverage` | `state` is `complete` or `partial`; `gaps` names each read that was incomplete or could not be made, such as the comments of a ticket that has several pull requests and none its own |
| `window` | `started_at` is the first agent record, `last_record_at` the latest record or agent step; `open` is true while a ticket is not merged |
| `agents` | One row per agent, below |
| `tickets` | One row per ticket of the fleet: `outcome`, `reason`, `pull_request`, `cost` |
| `quota` | Account quota windows. This version reads none, so it is always empty |
| `proof` | The proof lines, below |

Times are UTC at whole-second precision (`YYYY-MM-DDTHH:MM:SSZ`). Every object
is closed.

### Agents

A status note by a record author is one agent row. A note for the fleet itself
(`agent: fleet`) is not a row: the fleet's own check-ins are not agents the
fleet started. A marked note that is not a valid version 1 note is still a row,
with role and state `unknown` and no harness, model or times beyond its start.

| Field | Meaning |
| --- | --- |
| `ticket`, `pull_request` | The ticket the agent worked on, and its pull request: the one its note's `pr` links in this repository, else the ticket's own; null for a link to another repository or a ticket with no pull request |
| `role` | `builder`, `reviewer` or `unknown` |
| `purpose` | A fixed phrase from the role and numbers, such as `build #413` |
| `harness`, `model`, `skills` | Copied from the note as the agent wrote them |
| `started_at` | When the note was first posted |
| `last_step_at` | The note's own `time` |
| `elapsed_seconds` | `last_step_at` minus `started_at`: wall time between two records, not compute time. Null when either is unknown |
| `state` | The note's state: `working`, `asking`, `done`, `stopped`, or `unknown` |
| `outcome` | Below |
| `spend` | Below |

A builder's outcome is `stopped` when its note says so, otherwise its ticket's:
`merged`, `in_review`, `changes_requested` or `building`. A reviewer's outcome
comes from the pull request's verdicts: `approved`, `caught` (changes asked at
one commit, a later commit approved), `changes_requested`, `given_up`,
`reviewing`, or `stopped` when its note stopped before any verdict. `unknown`
means the records that decide it were not read. An agent whose note links a
pull request other than its ticket's own is `stopped` when its note says so and
`unknown` otherwise: the ticket's records do not decide that pull request.

### Spend

`spend` on an agent and `cost` on a ticket share one shape.

| `state` | `credits` | `reason` |
| --- | --- | --- |
| `metered` | The figure from the cost record | null |
| `unmetered` | null | Why there is no figure |

`tokens` is always null: this version shows no token count, even when a cost
record carries one. A ticket's cost is the total of its newest cost record,
grouped figures (`1,234.50 credits`) included. An agent's spend is that
record's figure for its role, and only when every record of the ticket and its
pull request was read and exactly one agent of that role worked the ticket;
one figure is never split across several agents. An agent whose note links
another pull request takes no figure from the ticket's cost record.
A record that says `unknown`, a record that cannot be read, a merged ticket
with no cost record, a ticket not merged yet and a ticket whose records were
not read are each `unmetered` with that reason. Totals add metered tickets
only and say how many were left out.

### Proof

Each line is `{"state","value","known_count","total_count","reason"}`.
`known` carries a `value` and a null `reason`; `unknown` carries a null `value`
and its `reason`. `known_count` of `total_count` is how many of the things the
line depends on were read. A line is `known` only when all of them were. When
the spec's ticket list itself was read only in part, every counted line below
is `unknown` with the reason `the spec's ticket list was read only in part`.

| Line | Counts | Depends on |
| --- | --- | --- |
| `duplicate_starts` | Builder notes on a ticket beyond two plus one for each builder that stopped, and review starts on its pull request beyond two plus one for each review given up, failed or refused | Every ticket's records |
| `unapproved_agents` | Agents on a ticket that is not in the approved plan; every agent when the spec carries no plan approval | Every ticket's records and the plan approval |
| `caught_before_merge` | Pull requests where a reviewer asked for changes at one commit and a later commit was approved | Every pull request's records, counting one for a ticket whose pull request was not read |
| `left_running` | Merged tickets with no `archived` record and an agent whose note is neither `done` nor `stopped` | Every merged ticket's records |
| `refused_starts` | Builder and review starts that were refused, failed or withdrawn, so no agent ran | Every ticket's records |
| `orchestration_wakes` | Always `unknown` in this version: the fleet's own check-ins are not recorded one by one | — |

The bound in `duplicate_starts` allows the normal second start after a review
asks for changes, and one replacement for each agent that stopped. A count
above it is a start the records do not explain.

## Text form

The text form prints a header with the fleet's window, one aligned row per
agent, one spend line, the five counted proof lines under `nothing wasted`
(duplicate starts, unapproved agents and left running are all zero),
`look at these` (one of them is above zero) or `not all proven` (one is
unknown and none is above zero), and a final `complete` or `partial` line that
lists each gap. An unknown line prints the word `unknown`, never a number. A
partial receipt says `at least` before its agent count, since the rows are
only the agents whose records were read. Elapsed time is shown in whole
minutes, rounded down.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | The receipt was printed, complete or partial |
| 1 | The spec, its ticket list or the record authors could not be read, or the receipt could not be written |
| 2 | Usage error |

What exit 1 leaves on standard output depends on the failure and the form:

| Exit 1 after | Text form | With `--json` |
| --- | --- | --- |
| A failed read | Standard output is empty | Standard output holds one `openwiz.cli-error.v1` document, with `exit_code` 1 and `error.kind` `read_failed` |
| A failed write of the receipt | Some of the receipt may already be on standard output | Some of the receipt may already be on standard output, and no error document follows it |

A failed read also says why in one line on standard error, in both forms. The
write row is the [CLI contract](cli.v1.md)'s broken-output limitation: a
stream that failed cannot carry an error document. The command reports only a
failed write it sees: one that fails as the last buffered part is flushed at
exit keeps exit 0 and leaves a receipt that is cut short. A caller checks that
the output is whole as well as the exit code.

## Fixtures

[`fixtures/receipt/`](fixtures/receipt/) holds synthetic receipts.
`valid/local-fleet.json` is a four-ticket fleet with no cost figures and
`local-fleet.txt` is its text form; `valid/metered-fleet.json` is the same
fleet with cost records. `invalid/cases.json` lists one change to a valid
receipt per rule above that the schema must refuse, with the place it is
refused at.
