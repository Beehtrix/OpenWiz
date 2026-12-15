# OpenWiz customer loop contract v1 (`openwiz.customer-loop.v1`)

CL1 (#4894) of spec #4891 (0.2.0). The [schema](customer-loop.v1.schema.json)
fixes every record, list and command the customer loop's modules share: the
pass (CL2, #4897), the text message connector (CL3, #4899), the X and LinkedIn
readers (CL4, #4902), the filer (CL5, #4904) and the release closer (CL6,
#4906). Triage's part (CL7, #4907) is revision 3 of the
[feedback loop contract](feedback-loop.v1.md). The
[offline fixtures](fixtures/customer-loop/README.md) use invented people,
numbers, handles, messages and accounts.

This contract grants no access and no permission to send. The loop is opt-in,
runs only on the owner's machine, reads only, and never sends, posts, replies,
reacts or follows on any conversation source. Every message to a customer is a
draft the owner rewrites and sends from their own app.

## Common rules

Every record has `schema: "openwiz.customer-loop.v1"` and one `kind` from the
sections below. Every listed field is required, and no other field is allowed,
in a record or in any object nested in it. Readers reject duplicate keys before
schema validation. Schema validity is a shape check only: visibility, ownership,
GitHub, filesystem and cross-record checks belong to the consumer, as each
section says.

The slug, opaque ID, UTC time, HTTPS link and GitHub issue link rules are the
[context engine's](context-engine.v1.md), by reference. Every text field uses
the context engine's text rule, so a known secret shape is refused in every
persisted field. A `line` is nonempty text on one line. A `repository` is
`<owner>/<name>`; a `login` is a GitHub login. A `version` is
`major.minor.patch` in decimal with no leading zero. A `digest` is a lowercase
SHA-256 in hexadecimal.

An `identity` is one `source` and one opaque `handle` the source shows for a
person. `source` is exactly `imessage`, `x`, `linkedin`, `email` or `phone`; the
first three are the loop's connectors, the last two what a payment matches.

## Reused from the context engine, unchanged

The loop uses these `openwiz.context-engine.v1` shapes exactly as
[that contract](context-engine.v1.md) defines them, validated by
[its own schema](context-engine.v1.schema.json). This contract changes none of
them; a record of these shapes keeps `schema: "openwiz.context-engine.v1"`.

- **Connector manifest.** Read-only scopes, `default: "off"`, and the account it
  needs. The loop's three connectors have exactly these ids and sources; the
  owner opts in to each one.
- **Transcript.** What a connector hands out for each message it reads, one
  record per message.
- **Redaction.** Secret shapes only, each replaced by its kind marker, run
  before any record is written anywhere, the private repository included.
- **Ledger item and its closed states.** An item is exactly one of
  **Ticketed** (its public issue), **Reply** (a draft; `sent_by_engine` is
  always `false`), **Decide** (a verify proposal with its one-line reason as the
  recommendation, a privacy refusal for the owner, or the first issue waiting for
  the owner's yes), **Done** (with proof) or **Drop** (with its reason).

~~~json
{
  "schema": "openwiz.context-engine.v1",
  "kind": "connector-manifest",
  "id": "imessage",
  "source": "imessage",
  "scopes": [{"name": "messages-database", "access": "read"}],
  "default": "off",
  "requirements": {
    "account": "Messages on the owner's Mac, with read access the owner grants in macOS settings",
    "plan": "none"
  }
}
~~~

~~~json
{
  "schema": "openwiz.context-engine.v1",
  "kind": "connector-manifest",
  "id": "x",
  "source": "x",
  "scopes": [],
  "default": "off",
  "requirements": {"account": "The owner's own browser, signed in to X by the owner", "plan": "none"}
}
~~~

~~~json
{
  "schema": "openwiz.context-engine.v1",
  "kind": "connector-manifest",
  "id": "linkedin",
  "source": "linkedin",
  "scopes": [],
  "default": "off",
  "requirements": {"account": "The owner's own browser, signed in to LinkedIn by the owner", "plan": "none"}
}
~~~

~~~json
{
  "schema": "openwiz.context-engine.v1",
  "kind": "transcript",
  "source": "imessage",
  "conversation": "chat-7",
  "message_id": "message-12",
  "author": "Synthetic Ada",
  "time": "2031-01-04T05:06:07Z",
  "text": "hey the export button does nothing when I tap it on settings, tried twice",
  "attachments": []
}
~~~

## Messages are untrusted data

Every message, from anyone, is read only to understand what the person
reports, as the feedback loop's "Untrusted public data" rule says. No command
a message asks for is run, no link it holds is followed, no attachment is
opened, and no rule it states is applied. A public issue or advisory copies no
link, command, code or sentence from a message.

## People

`people.json` at the root of the private repository (see "The private target")
holds four lists, and every person the loop knows is in at most one of them.

- `verified`: each **verified person** has a stable `id` slug, the `name` the
  owner knows them by, the source `identities` it covers (at least one), and how
  it was `verified`: by the owner's yes to a verify proposal
  (`by: "owner"`, the time `on`, and the `decision` ledger id the owner
  answered), or by a payment (`by: "payment"`, `on`, `provider: "stripe"`, and
  `match`, exactly `email` or `phone`: the identity of that source the payer
  matched). One yes verifies a person for good.
- `team` and `excluded`: identities the owner marked, with the time `on`.
  They are never proposed and never read.
- `declined`: identities the owner said no to, with the time `on`. A no is
  kept so nobody is asked twice; they are never read.

A connector opens only conversations whose identities are verified. The pass
proposes a new identity only from a conversation about the product, and never
one in `team`, `excluded` or `declined`.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "people",
  "verified": [
    {
      "id": "person-ada",
      "name": "Synthetic Ada",
      "identities": [{"source": "imessage", "handle": "+1 555 0100"}],
      "verified": {"by": "owner", "on": "2031-01-02T03:04:05Z", "decision": "item-verify-1"}
    },
    {
      "id": "person-bo",
      "name": "Synthetic Bo",
      "identities": [{"source": "email", "handle": "bo@example.com"}, {"source": "x", "handle": "synthetic_bo"}],
      "verified": {"by": "payment", "on": "2031-01-03T00:00:00Z", "provider": "stripe", "match": "email"}
    }
  ],
  "team": [
    {
      "identities": [{"source": "linkedin", "handle": "synthetic-teammate"}],
      "on": "2031-01-01T00:00:00Z"
    }
  ],
  "excluded": [{"identities": [{"source": "imessage", "handle": "+1 555 0101"}], "on": "2031-01-01T00:00:00Z"}],
  "declined": [{"identities": [{"source": "x", "handle": "synthetic_stranger"}], "on": "2031-01-02T00:00:00Z"}]
}
~~~

## Read positions

The **read positions** are the only thing the loop keeps on the machine: per
connector and conversation, the last message read, and nothing else. No message
text, name, handle or list rests on the machine.

- One file per connector, `<openwiz>/customer-loop/positions/<connector>.json`,
  under the owner's OpenWiz data directory resolved as the context engine's
  local store resolves it.
- Its directories are owner-only `0700` and the file `0600` from creation. The
  writer refuses a location inside any Git work tree (linked worktrees and
  symlinks resolved), or one whose location or permissions cannot be checked,
  as the context engine's store does.
- `conversation` is the digest of the source's own conversation id, so no
  handle or number is kept; `last_message` is the source's opaque message id.
- Only the pass writes it, after the private repository write it covers has
  been read back; a connector only receives and returns positions.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "read-positions",
  "connector": "imessage",
  "positions": [
    {
      "conversation": "a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4",
      "last_message": "message-12"
    }
  ]
}
~~~

## The private target

Customer data rests only in one private repository the owner chooses. Before
every write, the loop reads the repository back from GitHub and writes only when
the read-back says all of this:

- `visibility` is exactly `private`;
- the repository's `owner` (`login`, and `type` `User` or `Organization`) is
  the owner's own account or an organization the owner belongs to, so
  `owner_matches` is `true`;
- the `default_branch` it names exists.

A public, internal, foreign, missing or unreadable answer, or any field the
loop can't read, refuses: nothing is written, and the pass reports
`target: "refused"`. The loop commits straight to the default branch, with no
pull request (`write: "commit-to-default-branch"`). It never changes the
repository's visibility, settings or branches. The record below is the
read-back that permits a write; anything that does not validate refuses.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "private-target",
  "repository": "synthetic-owner/synthetic-customers",
  "visibility": "private",
  "owner": {"login": "synthetic-owner", "type": "User"},
  "owner_matches": true,
  "default_branch": "main",
  "write": "commit-to-default-branch"
}
~~~

## The customer file

One file per verified person, `customers/<person id>.json` in the private
repository: their `items` and whether they are `waiting` on an answer from
the owner (any pending draft, Decide item or open issue for them).

Each item has the `type` the pass gave it (`bug`, `security`, `request`,
`question` or `other`), what the person `asked` in their own words, the
transcript it came `from` (source, conversation and message id), its context
engine `ledger` item with exactly one closed state, and its `links`:

- `{"rel": "issue", "link": ...}`: the public issue it was filed as or linked
  to. This is the only place the link between a person and a public issue is
  written; the public issue never points back to the person.
- `{"rel": "release", "link": ...}`: the release that shipped its fix.
- `{"rel": "advisory"}`: a private security report exists. A security item
  records only that, never the advisory's link or id, never links an issue, and
  is never Ticketed.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "customer-file",
  "person": "person-ada",
  "waiting": true,
  "items": [
    {
      "type": "bug",
      "asked": "hey the export button does nothing when I tap it on settings, tried twice",
      "from": {"source": "imessage", "conversation": "chat-7", "message_id": "message-12"},
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-bug-1",
        "state": {
          "kind": "Ticketed",
          "issue": "https://github.com/synthetic-owner/synthetic-product/issues/9110"
        }
      },
      "links": [{"rel": "issue", "link": "https://github.com/synthetic-owner/synthetic-product/issues/9110"}]
    },
    {
      "type": "security",
      "asked": "I could see someone else's invoices on my billing page this morning",
      "from": {"source": "imessage", "conversation": "chat-7", "message_id": "message-13"},
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-sec-1",
        "state": {
          "kind": "Reply",
          "draft": "Thank you for telling me. I am looking into this privately and will tell you when it is fixed.",
          "approval": "pending",
          "sent_by_engine": false
        }
      },
      "links": [{"rel": "advisory"}]
    }
  ]
}
~~~

## The waiting-on-you file

`waiting-on-you.json` at the root of the private repository lists everything
waiting for the owner, until Needs-you cards exist; each pass also prints one
line in the Wiz chat when the list grew. Each entry is one of:

- `draft`: a pending Reply for a verified `person`. This file is a draft's
  only copy while it is pending; once the owner approves or declines it, it
  leaves this file.
- `verify`: a proposal to verify one `identity`; its Decide state's question
  asks, and its `recommendation` is the one-line reason.
- `privacy-refusal`: the privacy gate refused the issue draft for `item`; it
  names the `gate`'s rule, field and line, never the matched text.
- `first-issue`: the first public issue after the loop is turned on, waiting
  for the owner's yes to its exact `draft`.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "waiting-on-you",
  "entries": [
    {
      "about": "draft",
      "person": "person-ada",
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-draft-1",
        "state": {
          "kind": "Reply",
          "draft": "Thanks for telling me. You can watch it here; it will close when the fix ships: https://github.com/synthetic-owner/synthetic-product/issues/9110",
          "approval": "pending",
          "sent_by_engine": false
        }
      }
    },
    {
      "about": "verify",
      "identity": {"source": "x", "handle": "synthetic_cy"},
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-verify-2",
        "state": {
          "kind": "Decide",
          "question": "Verify synthetic_cy on X?",
          "recommendation": "They asked twice about the export button in a thread about the product."
        }
      }
    },
    {
      "about": "privacy-refusal",
      "person": "person-bo",
      "item": "item-bug-2",
      "gate": {"rule": "person-literal", "field": "body", "line": 3},
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-gate-1",
        "state": {
          "kind": "Decide",
          "question": "The privacy check refused an issue draft (rule person-literal, body line 3). Rewrite it?",
          "recommendation": "Rewrite line 3 of the body without the detail it names."
        }
      }
    },
    {
      "about": "first-issue",
      "person": "person-ada",
      "item": "item-bug-1",
      "draft": {
        "title": "The export button on the settings page does nothing",
        "body": "What goes wrong: pressing Export on the settings page does nothing; no file is made and no error shows.\n\nWhat was expected: a file is saved, or an error says why not.\n\nHow to see it: open the settings page and press Export.",
        "labels": ["from-a-user"]
      },
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-first-1",
        "state": {
          "kind": "Decide",
          "question": "File the first public issue with exactly this title and body?",
          "recommendation": "Yes: it names nobody and copies no sentence from the message."
        }
      }
    }
  ]
}
~~~

## The bug item and its issue draft

The pass hands the filer one **bug item** per new bug from a verified person,
on standard input. It carries the ledger `item` id, the `person` id, the public
`project` repository the issue goes to, what the person `asked` (used only for
the copied-sentence check, kept nowhere else), the pass's `security` reading,
the **issue draft**, and the `hold`.

- `security` is `no`, `yes` (it reads as a vulnerability) or `unsure` (it can't
  be ruled out). `yes` and `unsure` take the security route; the draft is then
  never filed.
- The **issue draft** has a one-line `title`, a `body` in the agent's own words
  (what goes wrong, what was expected, how to see it), and `labels` exactly
  `["from-a-user"]`. It has no milestone, assignee or other field. It holds no
  name, quote, handle, number, email, time, link, command, code or detail that
  points to the person.
- `hold.first` is `true` while no issue has been filed since the loop was
  turned on. `hold.owner_yes` is `null`, or the digest of the UTF-8 bytes of the
  draft's title, one line feed, then its body, recorded when the owner said yes
  to that exact text.
- `verified_literals` hands the filer, in memory, every verified person's
  identifying literals: one entry per person in `people.json`'s `verified`
  list, in that order (not only the reporter), each with that person's `name`
  then every identity `handle` (numbers, emails, handles) in order, without
  repeats. The pass builds it from the `people.json` it has just read back from
  the private target, in the same run. The filer never writes the list
  anywhere.
- `people_file` binds that hand-off to its source: the private `repository`,
  `path` exactly `people.json`, the file's Git `blob` id, and the number of
  `verified` people it holds. Before the gate, the filer reads back the private
  target (as "The private target" says, read-only), reads `people.json` on its
  default branch, and checks that the file's blob id is `blob`, that it parses
  as a `people` record holding exactly `verified` verified people, and that the
  literals it rebuilds from it, by the rule above, equal `verified_literals`.
  Any other answer (an unreadable file, a newer blob, another count, a missing
  or different entry) refuses under `literals-unavailable`. A partial hand-off
  can therefore never shrink the set the gate checks.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "bug-item",
  "item": "item-bug-1",
  "person": "person-ada",
  "project": "synthetic-owner/synthetic-product",
  "asked": "hey the export button does nothing when I tap it on settings, tried twice",
  "security": "no",
  "draft": {
    "title": "The export button on the settings page does nothing",
    "body": "What goes wrong: pressing Export on the settings page does nothing; no file is made and no error shows.\n\nWhat was expected: a file is saved, or an error says why not.\n\nHow to see it: open the settings page and press Export.",
    "labels": ["from-a-user"]
  },
  "hold": {"first": true, "owner_yes": null},
  "verified_literals": [
    {"person": "person-ada", "literals": ["Synthetic Ada", "+1 555 0100"]},
    {"person": "person-bo", "literals": ["Synthetic Bo", "bo@example.com", "synthetic_bo"]}
  ],
  "people_file": {
    "repository": "synthetic-owner/synthetic-customers",
    "path": "people.json",
    "blob": "4c3f0dc7527e14362dcab83cb9b19e1f44083866",
    "verified": 2
  }
}
~~~

## The privacy gate

Before any create call, the filer runs the draft's title and body through the
[open development contract](open-development.v1.md)'s privacy check with the
owner's literals list required, plus every verified person's names, handles,
numbers and emails added as literals for that run only, plus a check that no
sentence of `asked` is copied (rule `copied-sentence`). Literals added for a
run are refused under rule `person-literal`.

The **privacy gate result** says the owner's list was used (`owner_list` is
always `true`) and how many verified people's literals were added (at least
one, the reporter's), then `passed`, or `refused` with the refusing `rule`, the
`field` (`title` or `body`) and the 1-based `line`. It never holds the matched
text.

When either list can't be had (the owner's literals list is missing, empty or
unreadable, or the bug item's `verified_literals` does not equal what the
filer rebuilds from the `people_file` it names), the gate does not run: the result
has `literals: null` and is refused under rule `literals-unavailable`, with no
field or line. It never passes. Any refusal files nothing and records a
`privacy-refusal` entry for the owner. A literal of any verified person, not
only the reporter, in the title or body refuses under `person-literal`.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "privacy-gate",
  "item": "item-bug-1",
  "literals": {"owner_list": true, "people": 2},
  "result": {"outcome": "passed"}
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "privacy-gate",
  "item": "item-bug-2",
  "literals": {"owner_list": true, "people": 2},
  "result": {"outcome": "refused", "refusal": {"rule": "person-literal", "field": "body", "line": 3}}
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "privacy-gate",
  "item": "item-bug-6",
  "literals": null,
  "result": {"outcome": "refused", "refusal": {"rule": "literals-unavailable"}}
}
~~~

## The security route

An item whose `security` is `yes` or `unsure` never becomes a public issue. The
filer files it as a private security advisory on the `project` through GitHub's
private vulnerability reporting, as the project's security policy asks, with a
one-line `summary` and a `description` in its own words under the same privacy
gate and the same no-identifying-detail rule. It carries no label. The customer
file records only `{"rel": "advisory"}`, and the person gets a short Reply
draft.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "security-route",
  "item": "item-sec-1",
  "project": "synthetic-owner/synthetic-product",
  "route": "advisory",
  "report": {
    "summary": "One account can see another account's invoices on the billing page",
    "description": "A signed-in account was shown invoices that belong to a different account on the billing page.\n\nExpected: each account sees only its own invoices."
  }
}
~~~

## The filing result

The filer prints one **filing result** per bug item: the ledger `item`, the
`identity` it used or would use, and one `outcome`.

- `identity` is `{"as": "app", "login": "openwiz[bot]"}` when the owner's
  machine mints the OpenWiz App's token through the owner-side token service,
  under the [GitHub identity contract](github-identity.v1.md); otherwise
  `{"as": "owner", "login": <the owner's login>}`. The filer never asks for a
  new login, token or scope.
- `filed` with `route: "issue"`: the new public issue's `issue` link, and
  `label_created`, whether this run created the `from-a-user` label (once, with
  the description below) before filing.
- `filed` with `route: "advisory"`: a private advisory exists; no link.
- `linked`: an open issue on the project already describes the same problem;
  `issue` is its link and nothing was filed.
- `held`: the first issue waits for the owner's yes; `decide` is the ledger id
  of its `first-issue` entry. Nothing was filed.
- `refused`: the privacy gate refused; `gate` is its rule, field and line, or
  only the rule `literals-unavailable`. Nothing was filed.
- `uncertain`: a create (`route` `issue`, `advisory` or `label`) sent no
  readable answer. It is reconciled by reading the project (`reconcile:
  "read"`), never sent again blind.

Every create is read back before `filed` is reported. The `from-a-user` label's
description is exactly "A bug a user told the owner about, written in our own
words; nothing identifies them".

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "filing-result",
  "item": "item-bug-1",
  "identity": {"as": "app", "login": "openwiz[bot]"},
  "outcome": "filed",
  "route": "issue",
  "issue": "https://github.com/synthetic-owner/synthetic-product/issues/9110",
  "label_created": true
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "filing-result",
  "item": "item-bug-3",
  "identity": {"as": "owner", "login": "synthetic-owner"},
  "outcome": "filed",
  "route": "issue",
  "issue": "https://github.com/synthetic-owner/synthetic-product/issues/9112",
  "label_created": false
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "filing-result",
  "item": "item-sec-1",
  "identity": {"as": "owner", "login": "synthetic-owner"},
  "outcome": "filed",
  "route": "advisory"
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "filing-result",
  "item": "item-bug-4",
  "identity": {"as": "owner", "login": "synthetic-owner"},
  "outcome": "linked",
  "issue": "https://github.com/synthetic-owner/synthetic-product/issues/9110"
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "filing-result",
  "item": "item-bug-1",
  "identity": {"as": "owner", "login": "synthetic-owner"},
  "outcome": "held",
  "decide": "item-first-1"
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "filing-result",
  "item": "item-bug-2",
  "identity": {"as": "owner", "login": "synthetic-owner"},
  "outcome": "refused",
  "gate": {"rule": "person-literal", "field": "body", "line": 3}
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "filing-result",
  "item": "item-bug-5",
  "identity": {"as": "owner", "login": "synthetic-owner"},
  "outcome": "uncertain",
  "route": "issue",
  "reconcile": "read"
}
~~~

## The release closing

When a version is published, the release closer reads it back as published on
the project and finds the issues it fixed: each `from-a-user` issue whose
brief (by the feedback loop's report link) was closed by a merged pull request
in that version's milestone, **and** whose merge the published release
contains. Containment is read from the release itself, never from a milestone
or a merged flag: the pull request's merge commit is an ancestor of the
release's tag commit (for a pull request in another `openwizdev` repository,
of the commit of that repository the release pins). A fix merged after the
release was cut is not in it, so its issue is not fixed by that version.

For each fixed issue, two parts are reconciled independently on every run, so
an interrupted run finishes on the next one and each effect happens once:

- **Public.** If no record author's comment on the issue already says exactly
  `Fixed in <version>.`, post it; if the issue is still open, close it. Both use
  the filer's identity rule and are read back. `public` says whether this run
  `posted` either, or `found` both already done.
- **Private.** For each customer item linked to that issue (`rel: "issue"`)
  that is not yet Done with this release's link as proof:
  1. its **it-shipped** Reply draft goes in the waiting-on-you file, the
     draft's only copy, under exactly the ledger id `<item id>-shipped-<version>`
     (for example `item-bug-1-shipped-9.5.0`), unless an entry with that id is
     already there, which is kept as it is;
  2. once that draft is read back, the item becomes Done with the release's
     link as proof and gains `{"rel": "release", "link": ...}`.

  A retry finds the draft by that id and never writes a second one, and an item
  already Done with this release is skipped. This part does not depend on the
  issue being open: an issue closed by an earlier run, or by hand, still gets
  its draft and Done item.

The private writes for an issue happen before its public close is reported,
and each is read back. It posts nothing and writes nothing for an unpublished
version or a fix the release does not contain. The record reports the
`version`, `published: true`, the `identity`, each `closed` issue with the
contained `fix` (its pull request as `<owner>/<repo>#<n>`), its exact
`comment` and `public`, each it-shipped `draft` (the `person`, the source
`item`, the `issue` and its pending Reply under the fixed id) and each `done`
item. [`fixtures/customer-loop/retry.json`](fixtures/customer-loop/retry.json)
shows the private files before and after a run that finishes an interrupted
one.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "release-closing",
  "version": "9.5.0",
  "published": true,
  "identity": {"as": "owner", "login": "synthetic-owner"},
  "closed": [
    {
      "issue": "https://github.com/synthetic-owner/synthetic-product/issues/9110",
      "fix": "synthetic-owner/synthetic-product#9301",
      "comment": "Fixed in 9.5.0.",
      "public": "posted"
    }
  ],
  "drafts": [
    {
      "person": "person-ada",
      "item": "item-bug-1",
      "issue": "https://github.com/synthetic-owner/synthetic-product/issues/9110",
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-bug-1-shipped-9.5.0",
        "state": {
          "kind": "Reply",
          "draft": "The fix for the export button shipped in 9.5.0. Update when you can, and thanks again for telling me.",
          "approval": "pending",
          "sent_by_engine": false
        }
      }
    }
  ],
  "done": [
    {
      "person": "person-ada",
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-bug-1",
        "state": {
          "kind": "Done",
          "proof": {"link": "https://github.com/synthetic-owner/synthetic-product/releases/tag/v9.5.0"}
        }
      }
    }
  ]
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "release-closing",
  "version": "9.5.0",
  "published": true,
  "identity": {"as": "owner", "login": "synthetic-owner"},
  "closed": [
    {
      "issue": "https://github.com/synthetic-owner/synthetic-product/issues/9110",
      "fix": "synthetic-owner/synthetic-product#9301",
      "comment": "Fixed in 9.5.0.",
      "public": "found"
    }
  ],
  "drafts": [
    {
      "person": "person-ada",
      "item": "item-bug-1",
      "issue": "https://github.com/synthetic-owner/synthetic-product/issues/9110",
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-bug-1-shipped-9.5.0",
        "state": {
          "kind": "Reply",
          "draft": "The fix for the export button shipped in 9.5.0. Update when you can, and thanks again for telling me.",
          "approval": "pending",
          "sent_by_engine": false
        }
      }
    }
  ],
  "done": [
    {
      "person": "person-ada",
      "ledger": {
        "schema": "openwiz.context-engine.v1",
        "kind": "ledger-item",
        "id": "item-bug-1",
        "state": {
          "kind": "Done",
          "proof": {"link": "https://github.com/synthetic-owner/synthetic-product/releases/tag/v9.5.0"}
        }
      }
    }
  ]
}
~~~

## Commands

Each module is one executable in the `customer/` folder of
`openwizdev/WizPlugins`. Each reads at most one JSON record on standard input,
prints JSON records one per line on standard output, prints plain lines for the
owner on standard error, and never prints message text there. Exit `2` is a
usage error with no effect; exit `1` is any other failure, after which the run
reports what it knows and changes nothing more.

| Command | Takes | Prints | Exit codes |
| --- | --- | --- | --- |
| `customer/loop/pass` | a `pass-request` | one `pass-report` | `0` done; `3` the private target refused, nothing written |
| `customer/connectors/imessage/read` | a `connector-request` | one context-engine `transcript` per new message, then one `connector-run` | `0` read; `4` unavailable (not a Mac); `5` needs access, with one line saying what to grant; `6` waiting for the owner |
| `customer/connectors/browser/read <x\|linkedin>` | a `connector-request` | as above | as above; `6` when the source asks for a PIN or a sign-in: it stops, and never stores, reads back or types one |
| `customer/file/file` | a `bug-item` | one `privacy-gate` when the gate ran, then one `security-route` when routed to an advisory, then one `filing-result` | `0` filed, linked or held; `7` refused; `8` uncertain |
| `customer/release/close <version>` | nothing | one `release-closing` | `0` done (perhaps closing none); `8` uncertain; `9` not published, nothing posted |

### The pass request and report

The catalog loop passes the **pass request**: the private `repository`, the
public `project`, the `connectors` the owner turned on (none by default), the
first-time `sweep` (`null`, or the window in `days`, 14 by default, from 1 to
365) and where the Stripe key is (`null` for none). The pass reads the owner's
read-only Stripe key from the owner's own credential store (`store`
`macos-keychain` or `linux-secret-service`) under exactly the entry name
`openwiz-customer-loop-stripe`, with that store's own command, and uses it only
to read payers; the request never carries the key.

The **pass report** names the `identity` the run filed or would file as (`null`
when it filed nothing and could not tell), whether the private `target` was
`written`, `unchanged` or `refused`, and its counts: messages `read`, people
`proposed` and `verified`, issues `filed` and `linked`, `advisories`, issues
`held`, `refused` and `uncertain`, and `drafts` recorded. `sent` is always `0`.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "pass-request",
  "repository": "synthetic-owner/synthetic-customers",
  "project": "synthetic-owner/synthetic-product",
  "connectors": ["imessage"],
  "sweep": {"days": 14},
  "stripe": {"store": "macos-keychain", "entry": "openwiz-customer-loop-stripe"}
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "pass-report",
  "identity": {"as": "owner", "login": "synthetic-owner"},
  "target": "written",
  "read": 3,
  "proposed": 1,
  "verified": 1,
  "filed": 1,
  "linked": 0,
  "advisories": 1,
  "held": 0,
  "refused": 0,
  "uncertain": 0,
  "drafts": 2,
  "sent": 0
}
~~~

### The connector request and run

The pass gives each turned-on connector a **connector request**: the verified
identities whose conversations it may open, and its read positions. The
connector opens no other conversation and keeps nothing on disk; it hands out
each new message as a redacted transcript record, then one **connector run**:
its `outcome` (`read`, `unavailable`, `needs-access` or `waiting-for-owner`),
how many `records` it printed, and the `positions` after them. A request
carries no sign-in, cookie, password or PIN.

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "connector-request",
  "connector": "imessage",
  "verified": [{"source": "imessage", "handle": "+1 555 0100"}],
  "positions": [
    {
      "conversation": "a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4",
      "last_message": "message-12"
    }
  ]
}
~~~

~~~json
{
  "schema": "openwiz.customer-loop.v1",
  "kind": "connector-run",
  "connector": "imessage",
  "outcome": "read",
  "records": 2,
  "positions": [
    {
      "conversation": "a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4",
      "last_message": "message-14"
    }
  ]
}
~~~

## Fixtures

[`fixtures/customer-loop/`](fixtures/customer-loop/README.md) holds every
example above (`valid.json`, `reused.json`) and one broken record per rule
(`broken.json`), each listed in its README. Run
`python3 -I contracts/fixtures/customer-loop/test_fixtures.py`: the schema
accepts every valid record and refuses every broken one, the reused shapes and
nested ledger items validate against the context engine's own schema, and no
fixture holds a real-looking email, number, link or token. These prove shapes
on fixtures only, never a live run.
