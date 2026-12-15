# Run card

When an OpenWiz fleet runs on a repository with run cards turned on, each fleet pull request gets one visible, collapsible **Orchestrated by OpenWiz** comment. It opens when review starts and updates in place as review and merge finish.

OpenWiz never posts a second run card on the same pull request, and it never edits the pull request's title or body.

## What the comment looks like

```markdown
**Orchestrated by OpenWiz 0.1.3** · ticket #7 of spec #3 · [what is this?](https://openwiz.dev/docs/run-card)

<details>
<summary>Run card</summary>

| Step | Agent | Through |
| --- | --- | --- |
| Built | Claude Code · claude-opus-4-6 | local · build-ticket@0.3.0 |
| Reviewed | Codex · gpt-5.4 (other family) | local · review-pr@0.3.0 |
| Merged | by the fleet at `a1b2c3d` | |

openwiz:run-card v1

</details>
```

## Who writes it

The fleet's own script writes and updates the comment (`launch-fleet` calls `scripts/card.py` from `scripts/session.py`), **not a model**. Every value comes from facts already recorded on the repository in ticket status notes and fleet records.

The run card follows the five rules of the [presence contract](https://github.com/openwizdev/WizSkills/blob/main/contracts/presence.v1.md):

- **Prompts stay untouched.** Nothing in the run card changes what a coding model is told.
- **Code speaks; models do not.** Deterministic fleet code writes the card, never an agent.
- **Nothing hidden.** Everything in the card is visible plain text.
- **Your tools stay yours.** OpenWiz writes nothing into your coding harness's settings.
- **No commit rewriting.** Commits and branches keep their original authorship and history.

When updating a card, the fleet script reads and edits only a comment authored by one of the repository's `Record authors` listed in `docs/agents/fleet.md` on your repository's default branch.

## What it shows

Each run card has a three-row table (`Step`, `Agent`, `Through`) showing who built the change, who reviewed it, through which driver and skill version, and what happened at merge:

| Step | Agent | Through |
| --- | --- | --- |
| `Built` | Builder harness and model, read from the newest builder status note on the ticket | Driver and `skill@version` |
| `Reviewed` | Reviewer harness, model and `(other family)`, read from the reviewer status note posted since `launch-fleet: review started` (shows `in review` with the reviewer family before completion) | Driver and `skill@version` |
| `Merged` | What this fleet session did: `waiting`, `left to you: this fleet run merges nothing` under `--no-merge`, `by the fleet at <commit>`, or `outside this fleet session` | Blank |

Every cell is plain text. If a source field is missing, unreadable, or not plain text, the card prints `unknown` instead of guessing or leaving a cell blank.

## Visible `openwiz:run-card v1` marker

Inside the collapsible `<details>` block, the card includes `openwiz:run-card v1` as visible plain text on a line of its own.

There are no HTML comments (`<!--` or `-->`), zero-width characters, or control and format characters. The fleet script finds its own card on a pull request by reading that visible `openwiz:run-card v1` line.

## Public visibility

On a public repository, the comment is public like any other comment on GitHub.

- The phrase `Orchestrated by OpenWiz` is searchable on purpose.
- Every field in the card already exists on that repository in ticket status notes and fleet records.
- The card moves nothing off the repository and sends nothing to anyone.

## Turn it off

Run cards are controlled by the `## Presence` table in `docs/agents/fleet.md` on your repository's default branch.

To turn the run card off, edit `docs/agents/fleet.md` on your repository's default branch and set `| Run card | off |` in that table (or `| Run card | on |` to turn it on):

```markdown
## Presence

| Setting | Value |
| --- | --- |
| Run card | off |
```

| `Run card` row in `## Presence` | Behavior |
| --- | --- |
| `off` | No new card is posted. Existing cards are left as they are. |
| Missing row (or no `## Presence` table) | Reads as `none`: no card is posted. A missing row grants nothing. |
| `on` | One visible row in the one `## Presence` table posts the card at review start and edits it in place. OpenWiz setup's template proposes `on` in the setup pull request that you read and merge; nothing turns it on later without an edit to that file. |
| Any other value, a duplicate row, or a row outside that table (including inside a code fence or HTML comment) | Refused: no card is posted, and `settings.py check` names the error. |

For the full specification and test cases, see the [presence contract](https://github.com/openwizdev/WizSkills/blob/main/contracts/presence.v1.md) and [OpenWiz docs](../README.md).
