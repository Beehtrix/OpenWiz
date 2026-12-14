# Proof v1 (`openwiz.proof.v1`)

`tools/install/proof/proof.py` reads back the merges the owner's own fleet made
in one repository and prints two cards: a full card the owner can check on
GitHub, and a redacted card that can be shown to anyone. It runs from a source
checkout:

```text
OPENWIZ_STATE_DIR=<state> python3 -I -B <checkout>/tools/install/proof/proof.py --repo <owner>/<repo> --state-dir <state>
```

`--state-dir` wins over `OPENWIZ_STATE_DIR`; one of them must give an absolute
path. `--limit N` (1 to 100000, default 1000) reads only the oldest `N` merged
pull requests.

| Exit | Meaning |
| --- | --- |
| `0` | Both cards were printed and saved |
| `1` | The first read failed, the signed-in login can't push to the repository, `gh` is missing, or the cards could not be saved. Nothing is counted or written, and saved cards are kept |
| `2` | Bad arguments. No request is made |

One rule governs every figure: **unknown is never zero.** The count is `0` only
when every merged pull request was read and none counted.

## What it reads

One request shape and nothing else: `gh api graphql` with one read-only query,
repeated once per page. The query has no mutation. Each page asks for:

- `repository(owner, name).viewerPermission`;
- `docs/agents/fleet.md` at the default branch's head, on the first page only;
- 25 merged pull requests, oldest created first, each with its number, title,
  merge time, head commit, its last 100 comments, and the first 10 issues it
  closes, each with its parent issue and first 100 comments.

It continues only when `viewerPermission` is `ADMIN`, `MAINTAIN` or `WRITE`:
GitHub says the signed-in login can push there. Otherwise, or when GitHub
returns no repository, it counts nothing and exits `1`. A pull request read
twice (pages can shift) counts once.

The record authors are the logins in backticks on the `Record authors` row of
`fleet.md`'s `## GitHub identity` table, compared case-insensitively, as the
[agent status contract](https://github.com/openwizdev/WizSkills/blob/603b7eb0a48f5e1411ddfd14efafba0f5b4a9396/contracts/agent-status.v1.md)
defines them.

## The four rules

A merged pull request is a **fleet merge** when all four hold:

1. It closes a ticket of a spec: an issue it closes has a parent issue.
2. That ticket has a builder status note from a record author, created no
   later than the merge: a comment that reads as a whole note under the agent
   status contract, with `agent: builder`. Its first line is exactly
   `<!-- openwiz:status v1 -->`, then one `key: value` line per field, each key
   once, only the contract's keys, every required field present and each value
   in the contract's form: one line of plain text with no quote mark, no
   leading `>`, and no machine path, credential, thread or CloudRoom id. A note
   the pinned status reader would show as unknown (a missing or repeated field,
   an unknown key, a quoted or private value, another marker version) does not
   count.
3. A record author posted a comment on the pull request, created no later than
   the merge, whose first line is `VERDICT: APPROVE at <commit>`, where
   `<commit>` is the full 40-character head commit. A verdict or note dated
   after the merge, or with no readable time, is not evidence the merge went
   through the fleet. Its current text must also date from the merge or
   earlier: a comment last edited after the merge, or whose edit time GitHub
   did not return, does not count, and one edited before the merge counts from
   its last edit time, printed `at or before` that time.
4. GitHub shows it merged at that head: it is in the merged list and its head
   commit is that `<commit>`.

## Incomplete reads

The read is **incomplete** when any of these happens, each with its reason:

| Reason | When |
| --- | --- |
| `the --limit was reached` | More merged pull requests remain past the limit |
| `a later page could not be read` | A page after the first failed, timed out, or came back without the repository or its page of merged pull requests |
| `the time budget was spent` | The whole read took over 600 seconds (each call has 60) |
| `a pull request has more comments than one read` | No counting verdict was found and comments were left unread |
| `a pull request closes more tickets than one read` | No counting ticket was found and tickets were left unread |
| `a ticket has more comments than one read` | No builder note was found and a ticket's comments were left unread |
| `no record authors in docs/agents/fleet.md` | The file or its row is missing; nothing can count. The redacted card says `no record authors in the fleet settings` |

An incomplete read prints `at least <n>` when `n` fleet merges were found, and
`unknown` when none were, always followed by the reasons in parentheses. It
never prints `0`.

## The cards

The **full card**:

```text
OpenWiz proof v1: <owner>/<repo>
install: <YYYY-MM-DD, the oldest file in <state>/setup/ other than proof/, or unknown>
first start: <the earliest counted builder note's time> (ticket #<n>)
first review: <the earliest counted approving verdict's time> (#<pr>)
first merge: <the earliest counted merge's time> (#<pr>)
fleet merges: <count>
read: <complete|incomplete> (<n> merged pull requests read)
strength: <level>
check it: gh pr view <first merge's pr> --repo <owner>/<repo>
```

With no fleet merge the three `first` lines are `unknown` and the last line is
`check it: gh pr list --repo <owner>/<repo> --state merged`.

A `first` time is printed bare only when the read can establish it: the whole
read was complete (no reason above; pages are ordered by creation, not merge,
so an unread or undecided pull request could hold an earlier event) and, for
every counted merge, its own value was read in full. A counted pull request's
earliest review is established only when all its comments were read (the read
keeps the last 100), and its earliest start only when all the tickets it closes
were read and every comment of a ticket without a note. Otherwise the line
reads `at or before <time>`: the earliest one read, an upper bound. The count
and the `first` lines are tracked apart, so a complete count can sit beside an
`at or before` time.

The **redacted card** is built only from closed lists and numbers. It holds no
repository, login, pull request or issue number, title, date or path:

```text
OpenWiz proof v1 (redacted)
fleet merges: <count>
read: <complete|incomplete>
strength: <level>
days from install to first merge: <whole days or unknown>
days from first start to first merge: <whole days or unknown>
```

The count is a number, `at least <n>` or `unknown`, followed on an incomplete
read by the reasons from the table above, in their path-free redacted form. A
`days` line is `unknown` when either end is unknown or only `at or before`.

## Strength

Three levels, from the count of fleet merges:

| Level | Fleet merges |
| --- | --- |
| `none` | 0, on a complete read |
| `started` | 1 to 4 |
| `strong` | 5 or more |

An incomplete read prints `at least <level>` when it found some, and `unknown`
when it found none.

## It sends nothing

Both cards are printed to standard output and saved as `card.txt` and
`redacted.txt`, mode `0600`, in `<state>/setup/proof/`, mode `0700` (a looser
existing folder is tightened). The two cards are published as a pair:
each is written to a temporary file, the saved cards are kept as hard links,
and each temporary file is renamed into place; when a rename fails, the cards
already replaced are put back from the kept links, so a failed or interrupted
save leaves the previous pair as it was and exits `1`. The save is published
once both renames succeed; a failure or interrupt after that, while the kept
links are removed, still prints both cards and exits `0`, naming any kept link
left behind (it holds a previous card and can be deleted). Other files in
the folder are kept. A symlinked or non-folder `<state>`, `setup` or `proof`
is refused. There is no report, counter, endpoint or automatic share: sharing
a card is the owner's own copy and paste.
