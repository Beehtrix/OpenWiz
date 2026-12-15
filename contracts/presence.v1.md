# OpenWiz presence contract, version 1 (`openwiz:run-card v1`)

A person running a fleet should be able to see that OpenWiz is doing the work, and a person who is only chatting with their coding agent should be able to see that it is not. This contract fixes the two signals that make that visible, and the five rules that keep them honest: a **presence line** in the output of the fleet's session, and a **run card** on each pull request the fleet sends to review.

Both are written by a script, from facts it read. Neither changes what any model is told.

Writer: `launch-fleet` (`scripts/card.py`, called by `scripts/session.py`). Consent: `setup` (the `Run card` row and its check). Readers: people, and any tool that counts or shows run cards. Driver v1, records v1 and the status contract (`openwiz:status v1`) are unchanged by this contract.

## The five rules

Each rule has a check that fails when a later change breaks it.

| Rule | Statement | Check |
| --- | --- | --- |
| P1 | **Prompts are untouched.** What a driver hands a harness stays byte for byte what it was. No presence, branding or reporting text enters a prompt, a system prompt, a driver request, a reviewer brief, a skill instruction that tells a model to mention OpenWiz, or a memory or instructions file | A test pins the bytes of every start request the session hands a driver and of the reviewer brief, and shows they are the same with the run card on, off and absent. The local driver's two prompt strings are pinned by its own test in OpenWiz |
| P2 | **Code speaks, models don't.** Every signal is printed or posted by a deterministic script from facts it read. No signal depends on a model choosing to write it | Tests run the scripts on the fake `gh` with no harness installed and compare exact output; the same facts give the same bytes |
| P3 | **Nothing hidden.** No new HTML comment, zero-width character or other invisible marker. The card's version marker is visible text | The card writer refuses a body with `<!--`, `-->`, or a Unicode format or control character; a test plants each |
| P4 | **The person's tools stay theirs.** Nothing is written to a harness's settings: no status line, hook, settings file or shell profile | A test runs a whole session with a recording home folder and finds no file created or changed under any harness's settings folder |
| P5 | **No commit rewriting.** No trailer, no author change, no message edit. Git history is the person's | A test finds no Git write command in the presence code, and a session leaves every commit of the checkout byte for byte as it was |

A value the script cannot read prints `unknown`. It is never guessed, and never left blank to look tidy.

## The presence line

The first line a fleet session prints:

```text
OpenWiz 0.1.3 · fleet #12 in example/site · driver local · Claude Code builds, Codex reviews
```

and the last:

```text
OpenWiz 0.1.3 ran this session: 3 started, 2 review starts, 1 merged. See openwiz.dev/app
```

| Part | Read from |
| --- | --- |
| Version | The verified build's `openwiz --build-identity` (`schema` `openwiz.product.v1`, its `version`) |
| Fleet and repository | The session's own spec number and repository |
| Driver | The project's host setting, `docs/agents/host.md`; else the Roster's driver when it names exactly one |
| Who builds and reviews | The `Builder` and `Reviewer` rows' Harness cells of the Models table in `docs/agents/fleet.md` |
| The three counts | What this session itself recorded: builds started (`started`), review starts (`review starts`, counted when the session records a review start), and pull requests merged (`merged`) |

- **Lines are added, none are changed.** Every existing `session:`, `launch-fleet:` and `carry on:` line keeps its exact text. A tool that reads them by prefix reads them as before.
- The line is ordinary output. In a terminal, a chat or an agentic development environment it appears wherever the session's output appears.
- **Positive evidence, not a guarantee of absence.** A chat with no presence line was not a fleet session. On a pull request, a present run card is positive evidence that a fleet ran; a missing run card does not prove no fleet ran, because the project may have opted out (`Run card` off or absent) or the card write may have failed.
- A session that was refused before it ran (another session already runs the spec) prints neither line.
- While it posts or edits a run card, the session also prints `OpenWiz run card: #<pull request> posted <id>`, `edited <id>` or `not written: <why>`. A card that cannot be written never stops a review or a merge.

## The run card

One comment on each fleet pull request, posted when its review starts and edited in place as steps complete. There is never a second one.

```markdown
**Orchestrated by OpenWiz 0.1.3** · ticket #7 of spec #3 · [what is this?](https://openwiz.dev/docs/run-card)

<details><summary>Run card</summary>

| Step | Agent | Through |
| --- | --- | --- |
| Built | Claude Code · Opus 5.5 | driver `local` · build-ticket@0.3.0 |
| Reviewed | Codex · Sol 6.2 · other family | driver `local` · review-ticket@0.5.1 |
| Merged | by the fleet at 9f2c1ab | |

Written by OpenWiz's fleet step, not by a model. The repository's owner turns it off with the `Run card` row in `docs/agents/fleet.md`.
openwiz:run-card v1
</details>
```

| Row | Read from | Before it can be read |
| --- | --- | --- |
| Built | The newest builder status note on the ticket: its `harness`, `model` and `skills` | `unknown` |
| Reviewed | The one reviewer status note for this pull request posted since the current `launch-fleet: review started` record, and that record's `Driver review:` family | `in review`, with the family |
| Merged | What the session itself did | `waiting`; `left to you: this fleet run merges nothing` under `--no-merge`; `by the fleet at <commit>` once it merged; `outside this fleet session` when it sees the pull request merged and did not merge it |

- **A comment, never an edit of the pull request.** The pull request's title and body are the builder's own text and are never touched.
- **By a record author.** The card is read back and edited only as a comment by one of the project's `Record authors`. A look-alike comment by anyone else is never edited and never counts.
- **One card.** The writer reads the pull request first. If a card is there it edits that one, and only when its text would change. A write whose answer was lost is found by that same read on the next step, so a retry edits and never posts again.
- **Every field already exists on that repository**, in the status notes and fleet records. The card moves nothing new onto GitHub except OpenWiz's own version, and nothing off the repository.
- **Each cell is plain text.** A value that is not short plain words (letters, digits, spaces and `. _ : @ + ( ) / , -`) prints `unknown`, so no status note can put markup or a link into the card.
- **Searchable on purpose.** `Orchestrated by OpenWiz` is the phrase. On a public repository the card is public like any other comment.
- The marker line is exactly `openwiz:run-card v1`, visible, on a line of its own.
- **It instructs no one.** Any agent that reads the pull request can read the card, like every other comment. Its fixed words state facts and ask nothing of a reader.

## Consent

The card is on only when the default branch's `docs/agents/fleet.md` has:

```markdown
## Presence

| Setting | Value |
| --- | --- |
| Run card | on |
```

| The file has | Reads as | Cards |
| --- | --- | --- |
| No `Run card` row | none | No card. A missing row grants nothing |
| `\| Run card \| off \|` | off | No new card. Old cards are left exactly as they are |
| One visible `\| Run card \| on \|` row in the one `## Presence` table | on | Posted and edited |
| Anything else: another value, a second row, the row outside that table, or inside a code fence or an HTML comment | refused | No card, and `settings.py check` names it |

Setup's template carries the row as `on`, in the one setup pull request the person reads and merges. Nothing turns it on later without an edit to that file.

## What this contract does not do

- It sends nothing to anyone. The card is a comment in the person's own repository, written with the person's own `gh`, in a fleet the person started.
- It adds no label, status check, badge image, commit trailer or line inside another tool's interface.
- It does not change the status note, the `launch-fleet:` records or driver v1.
